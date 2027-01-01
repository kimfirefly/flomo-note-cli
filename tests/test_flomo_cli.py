"""Offline tests for flomo_cli.

Every network test targets a local http.server.ThreadingHTTPServer bound to
127.0.0.1 on an ephemeral port. No test contacts flomo or any external host.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import flomo_cli  # noqa: E402

MOCK_TOKEN = "mocktoken123"
MOCK_PATH = f"/i/{MOCK_TOKEN}"


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        host = self.headers.get("Host", "")
        if not host.startswith("127.0.0.1:"):
            self.server.errors.append(f"unexpected Host header: {host}")
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = None
        self.server.requests.append(
            {
                "method": self.command,
                "path": self.path,
                "content_type": self.headers.get("Content-Type"),
                "raw": raw,
                "json": parsed,
            }
        )

        if self.server.delay_event is not None:
            self.server.delay_event.wait(5.0)

        status = self.server.status
        payload = self.server.response_body
        if payload is None:
            payload = json.dumps(
                {
                    "code": 0,
                    "message": "success",
                    "memo": {"slug": "slugABC", "creator_id": "creator-1"},
                }
            ).encode("utf-8")
        elif isinstance(payload, (dict, list)):
            payload = json.dumps(payload).encode("utf-8")
        elif isinstance(payload, str):
            payload = payload.encode("utf-8")

        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr):
        super().__init__(addr, _Handler)
        self.requests = []
        self.errors = []
        self.status = 200
        self.response_body = None
        self.delay_event = None


class MockFlomoContext:
    def __init__(self):
        self.httpd = None
        self.thread = None
        self.url = ""

    @property
    def requests(self):
        return self.httpd.requests

    @property
    def errors(self):
        return self.httpd.errors

    @property
    def status(self):
        return self.httpd.status

    @status.setter
    def status(self, value):
        self.httpd.status = value

    @property
    def response_body(self):
        return self.httpd.response_body

    @response_body.setter
    def response_body(self, value):
        self.httpd.response_body = value

    @property
    def delay_event(self):
        return self.httpd.delay_event

    @delay_event.setter
    def delay_event(self, value):
        self.httpd.delay_event = value

    def __enter__(self):
        self.httpd = _Server(("127.0.0.1", 0))
        host, port = self.httpd.server_address[:2]
        assert host == "127.0.0.1", host
        self.url = f"http://127.0.0.1:{port}{MOCK_PATH}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.httpd.delay_event is not None:
            self.httpd.delay_event.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


def closed_local_url() -> str:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}{MOCK_PATH}"


class FlomoCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.log_path = self.tmp / "history" / "flomo_log.md"

    def run_cli(self, *args, api=None, env_extra=None, stdin_text=None):
        env = os.environ.copy()
        env.pop("FLOMO_API", None)
        env.pop("FLOMO_LOG", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if api is not None:
            env["FLOMO_API"] = api
        if env_extra:
            for k, v in env_extra.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "flomo_cli.py"), *args],
            cwd=str(self.tmp),
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        return proc

    def assert_no_token(self, *texts):
        for t in texts:
            self.assertNotIn(MOCK_TOKEN, t)

    def test_write_success_protocol_and_log(self):
        with MockFlomoContext() as srv:
            p = self.run_cli(
                "First memo #life", "--log", str(self.log_path), api=srv.url
            )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("slug=slugABC", p.stdout)
        self.assertIn("creator_id=creator-1", p.stdout)
        self.assertEqual(len(srv.requests), 1)
        req = srv.requests[0]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["path"], MOCK_PATH)
        self.assertEqual(req["content_type"], "application/json")
        self.assertEqual(
            req["json"], {"content": "First memo #life", "content_type": "markdown"}
        )
        self.assertEqual(srv.errors, [])
        entries = flomo_cli.parse_log(self.log_path)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["slug"], "slugABC")
        self.assertEqual(entries[0]["cid"], "creator-1")
        self.assertEqual(entries[0]["content"], "First memo #life")

    def test_tags_type_stdin_and_log_flag_combinations(self):
        with MockFlomoContext() as srv:
            custom_log = self.tmp / "custom" / "notes.md"
            p1 = self.run_cli(
                "-", "-t", "html", "--log", str(custom_log), stdin_text="  <p>hi</p> #工作/日报  ", api=srv.url
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(srv.requests[0]["json"]["content"], "<p>hi</p> #工作/日报")
            self.assertEqual(srv.requests[0]["json"]["content_type"], "html")
            self.assertTrue(custom_log.exists())
            self.assertFalse(self.log_path.exists())

            p2 = self.run_cli("quiet memo #tag2", "--no-log", "--state-dir", str(self.tmp / "st"), api=srv.url)
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertFalse((self.tmp / "st" / "flomo_log.md").exists())

            state_dir = self.tmp / "st2"
            p3 = self.run_cli("memo three", "--state-dir", str(state_dir), api=srv.url)
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertTrue((state_dir / "flomo_log.md").exists())
            self.assertEqual(len(srv.requests), 3)

    def test_explicit_api_url_overrides_env(self):
        with MockFlomoContext() as srv:
            bad_env_url = closed_local_url()
            p = self.run_cli("override ok", "--api-url", srv.url, api=bad_env_url)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(len(srv.requests), 1)
            self.assert_no_token(p.stdout, p.stderr)

    def test_http_500_exit_2_and_error_redaction(self):
        with MockFlomoContext() as srv:
            srv.status = 500
            srv.response_body = (
                f'{{"error":"boom at {srv.url} token={MOCK_TOKEN}"}}'
            )
            p = self.run_cli("will fail", "--log", str(self.log_path), api=srv.url)
            self.assertEqual(p.returncode, 2)
            self.assert_no_token(p.stdout, p.stderr)
            self.assertNotIn(srv.url, p.stderr)
            self.assertNotIn("Traceback", p.stderr)
            self.assertFalse(self.log_path.exists(), "failed POST must not be logged")
            self.assertEqual(len(srv.requests), 1)

    def test_api_nonzero_code_and_bad_json_nonzero_exit(self):
        with MockFlomoContext() as srv:
            srv.status = 200
            srv.response_body = {"code": 9001, "message": f"rejected {srv.url}"}
            p = self.run_cli("api error", api=srv.url)
            self.assertEqual(p.returncode, 2)
            self.assert_no_token(p.stdout, p.stderr)
            self.assertIn("9001", p.stderr)

            srv.response_body = "not-json-response"
            p2 = self.run_cli("bad json", api=srv.url)
            self.assertEqual(p2.returncode, 3)
            self.assert_no_token(p2.stdout, p2.stderr)
            self.assertNotIn("Traceback", p2.stderr)

    def test_timeout_returns_nonzero_without_hanging(self):
        with MockFlomoContext() as srv:
            srv.delay_event = threading.Event()
            start = time.monotonic()
            p = self.run_cli("slow memo", "--timeout", "0.4", api=srv.url)
            elapsed = time.monotonic() - start
            self.assertEqual(p.returncode, 3, p.stderr)
            self.assertLess(elapsed, 6.0)
            self.assert_no_token(p.stdout, p.stderr)
            self.assertNotIn("Traceback", p.stderr)

    def test_connection_refused_returns_exit_3(self):
        url = closed_local_url()
        p = self.run_cli("nobody listening", "--timeout", "2", api=url)
        self.assertEqual(p.returncode, 3)
        self.assert_no_token(p.stdout, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_missing_api_env_exits_4_without_traceback_or_request(self):
        with MockFlomoContext() as srv:
            p = self.run_cli("no key", "--log", str(self.log_path))
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(p.returncode, 4)
            self.assertIn("FLOMO_API", p.stderr)
            self.assertNotIn("Traceback", p.stderr)
            self.assertEqual(srv.requests, [])
            self.assertFalse(self.log_path.exists())

    def test_empty_or_whitespace_content_rejected(self):
        with MockFlomoContext() as srv:
            p1 = self.run_cli("   ", api=srv.url)
            self.assertEqual(p1.returncode, 1)
            p2 = self.run_cli("-", stdin_text="\n\t  \n", api=srv.url)
            self.assertEqual(p2.returncode, 1)
            self.assertEqual(srv.requests, [])
            self.assertFalse(self.log_path.exists())

    def test_dry_run_and_show_api_never_leak_token_or_send(self):
        with MockFlomoContext() as srv:
            p = self.run_cli("draft text #idea", "--dry", api=srv.url)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("draft text #idea", p.stdout)
            self.assert_no_token(p.stdout, p.stderr)
            self.assertIn("/i/***/...", p.stdout)
            self.assertFalse(self.log_path.exists())

            p2 = self.run_cli("--show-api", api=srv.url)
            self.assertEqual(p2.returncode, 0)
            self.assertIn("127.0.0.1", p2.stdout)
            self.assert_no_token(p2.stdout, p2.stderr)
            self.assertEqual(srv.requests, [])

    def test_local_list_search_stats_on_synthetic_data_without_network(self):
        log_path = self.tmp / "synthetic.md"
        for content, slug in [
            ("Alpha first #work", "s1"),
            ("beta line1\nsecond line #life #work", "s2"),
            ("Gamma #work", "s3"),
            ("delta note", "s4"),
        ]:
            flomo_cli.append_log(
                content,
                {"code": 0, "memo": {"slug": slug, "creator_id": "42"}},
                log_path,
            )

        entries = flomo_cli.parse_log(log_path)
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[1]["content"], "beta line1\nsecond line #life #work")

        p_list = self.run_cli("--list", "2", "--log", str(log_path))
        self.assertEqual(p_list.returncode, 0)
        self.assertIn("slug=`s4`", p_list.stdout)
        self.assertIn("slug=`s3`", p_list.stdout)
        self.assertNotIn("slug=`s1`", p_list.stdout)

        p_search = self.run_cli("--search", "ALPHA", "--log", str(log_path))
        self.assertEqual(p_search.returncode, 0)
        self.assertIn("hits=1/4", p_search.stdout)
        self.assertIn("slug=`s1`", p_search.stdout)

        p_stats = self.run_cli("--stats", "--log", str(log_path))
        self.assertEqual(p_stats.returncode, 0)
        self.assertIn("entries=4", p_stats.stdout)
        self.assertIn("#work", p_stats.stdout)

    def test_read_only_commands_do_not_need_api_or_write(self):
        with MockFlomoContext() as srv:
            missing_log = self.tmp / "none.md"
            for flag in (["--list"], ["--search", "x"], ["--stats"]):
                p = self.run_cli(*flag, "--log", str(missing_log))
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("[empty]", p.stdout)
            self.assertEqual(srv.requests, [])
            self.assertFalse(missing_log.exists())

    def test_module_main_restores_and_preserves_environment(self):
        before = os.environ.get("FLOMO_API")
        env_before = dict(os.environ)
        with MockFlomoContext() as srv:
            import contextlib
            import io

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"FLOMO_API": srv.url}):
                with contextlib.redirect_stdout(buf):
                    rc = flomo_cli.main(["in process memo", "--no-log"])
                self.assertEqual(rc, 0)
            self.assertEqual(os.environ.get("FLOMO_API"), before)
            self.assertEqual(dict(os.environ), env_before)

    def test_redact_unit_masks_tokens_and_urls(self):
        secret = "http://example.invalid/i/supersecret987?key=abc"
        text = f'failed to connect to {secret} via supersecret987'
        cleaned = flomo_cli.redact(text, secret)
        self.assertNotIn("supersecret987", cleaned)
        self.assertNotIn("key=abc", cleaned)
        self.assertIn("/i/***/...", cleaned)


if __name__ == "__main__":
    unittest.main()

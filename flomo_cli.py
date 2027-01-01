#!/usr/bin/env python3
"""Command-line client for writing flomo memos via an incoming webhook.

Configuration:
  The webhook URL is read only from --api-url or the FLOMO_API environment
  variable. No secret files or .env files are read.

Exit codes:
  0  success (or read-only / dry-run / help completed)
  1  empty content rejected (nothing sent)
  2  HTTP 4xx/5xx or flomo API error response
  3  network error, timeout, or invalid response payload
  4  missing webhook URL (nothing sent)

Local search (--list, --search, --stats) reads only the local log file and
never calls a flomo search API.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

EXIT_OK = 0
EXIT_EMPTY = 1
EXIT_HTTP = 2
EXIT_NETWORK = 3
EXIT_MISSING_API = 4
DEFAULT_LOG_NAME = "flomo_log.md"
DEFAULT_TIMEOUT = 15.0


def mask_url(url: str) -> str:
    """Return a display form of a webhook URL with path/query credentials removed."""
    try:
        u = urllib.parse.urlsplit(url)
        port = f":{u.port}" if u.port is not None else ""
    except ValueError:
        return "<redacted-url>"
    if not u.scheme or not u.hostname:
        return "<redacted-url>"
    origin = f"{u.scheme}://{u.hostname}{port}"
    if u.path.startswith("/i/"):
        return f"{origin}/i/***/..."
    return f"{origin}/<redacted>"


def redact(text: object, api_url: str = "") -> str:
    """Remove the webhook URL, its secret path segments, and URL paths from text."""
    s = str(text)
    if api_url:
        masked = mask_url(api_url)
        for variant in {api_url, api_url.rstrip("/"), api_url.rstrip("/") + "/"}:
            if variant:
                s = s.replace(variant, masked)
        try:
            u = urllib.parse.urlsplit(api_url)
            for seg in u.path.split("/"):
                if seg and seg.lower() not in ("i", "api") and len(seg) >= 3:
                    s = s.replace(seg, "***")
                    unq = urllib.parse.unquote(seg)
                    if unq != seg and len(unq) >= 3:
                        s = s.replace(unq, "***")
        except ValueError:
            pass

    def _sub_url(match: "re.Match[str]") -> str:
        raw = match.group(0)
        trailing = ""
        while raw and raw[-1] in ".,;)]}\"'":
            trailing = raw[-1] + trailing
            raw = raw[:-1]
        return mask_url(raw) + trailing

    return re.sub(r"https?://[^\s<>\"']+", _sub_url, s)


def _print(text: str = "", stream=None) -> None:
    out = stream if stream is not None else sys.stdout
    try:
        out.write(text + "\n")
        out.flush()
    except UnicodeEncodeError:
        enc = getattr(out, "encoding", None) or "utf-8"
        out.buffer.write((text + "\n").encode(enc, errors="replace"))
        out.buffer.flush()


def missing_api_message() -> str:
    return (
        "[missing] Webhook URL is not configured.\n"
        "Set the FLOMO_API environment variable to your private flomo incoming "
        "webhook URL, or pass --api-url. Never commit this URL to version control."
    )


def resolve_api_url(args: argparse.Namespace) -> str:
    if args.api_url is not None:
        return args.api_url.strip()
    return os.environ.get("FLOMO_API", "").strip()


def resolve_log_path(args: argparse.Namespace) -> Path:
    if args.log is not None:
        return Path(args.log)
    if args.state_dir is not None:
        return Path(args.state_dir) / DEFAULT_LOG_NAME
    env_log = os.environ.get("FLOMO_LOG", "").strip()
    if env_log:
        return Path(env_log)
    return Path(DEFAULT_LOG_NAME)


def post(
    content: str,
    content_type: str = "markdown",
    api_url: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """POST a memo to the webhook. Tags written as #tag are parsed by flomo."""
    body = json.dumps(
        {"content": content, "content_type": content_type}
    ).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def extract_meta(resp: dict) -> tuple[str, str]:
    """Extract slug and creator_id from v3 (nested memo) or legacy responses."""
    if not isinstance(resp, dict):
        return "?", "?"
    memo = resp.get("memo") or {}
    if not isinstance(memo, dict):
        memo = {}
    slug = memo.get("slug") or resp.get("slug") or "?"
    cid = str(memo.get("creator_id") or resp.get("creator_id") or "?")
    return str(slug), cid


def append_log(content: str, response: dict, log_path: Path) -> None:
    """Append a backup entry to the local Markdown log after a successful POST."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    slug, cid = extract_meta(response)
    block = (
        f"\n## {ts}\n"
        f"slug: `{slug}`  creator_id: {cid}\n\n"
        f"{content}\n\n---\n"
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(block)


def parse_log(log_path: Path) -> list[dict]:
    """Parse local log blocks into {time, slug, cid, content}. Missing file -> []."""
    if not log_path.exists() or not log_path.is_file():
        return []
    text = log_path.read_text(encoding="utf-8")
    if not text.strip():
        return []
    entries: list[dict] = []
    for block in text.split("\n## "):
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        ts = lines[0].strip() if lines else "?"
        slug, cid = "?", "?"
        body_lines: list[str] = []
        head_done = False
        for ln in lines[1:]:
            if not head_done:
                if ln.startswith("slug:"):
                    parts = ln.split("creator_id:")
                    slug = parts[0].replace("slug:", "", 1).strip().strip("`")
                    if len(parts) > 1:
                        cid = parts[1].strip()
                    continue
                if ln.strip() == "":
                    head_done = True
                    continue
                head_done = True
                body_lines.append(ln)
            else:
                if ln.strip() == "---":
                    break
                body_lines.append(ln)
        entries.append(
            {
                "time": ts,
                "slug": slug,
                "cid": cid,
                "content": "\n".join(body_lines).strip(),
            }
        )
    return entries


def cmd_list(n: int, log_path: Path) -> int:
    entries = parse_log(log_path)
    if not entries:
        _print(f"[empty] no entries in {log_path}")
        return EXIT_OK
    selected = list(reversed(entries))[: max(1, n)]
    _print(f"[list] {len(selected)}/{len(entries)} entries from {log_path}")
    for i, e in enumerate(selected, 1):
        first = e["content"].splitlines()[0] if e["content"] else ""
        if len(first) > 80:
            first = first[:77] + "..."
        _print(f"  {i:>3}. {e['time']}  slug=`{e['slug']}` cid={e['cid']}")
        _print(f"       {first}")
    return EXIT_OK


def cmd_search(keyword: str, log_path: Path) -> int:
    entries = parse_log(log_path)
    if not entries:
        _print(f"[empty] no entries in {log_path}")
        return EXIT_OK
    kw = keyword.lower()
    hits = [e for e in entries if kw in e["content"].lower()]
    _print(f"[search] keyword={keyword!r}  hits={len(hits)}/{len(entries)}")
    for i, e in enumerate(hits, 1):
        hit_line = ""
        for ln in e["content"].splitlines():
            if kw in ln.lower():
                hit_line = ln
                break
        if len(hit_line) > 100:
            hit_line = hit_line[:97] + "..."
        _print(f"  {i:>3}. {e['time']}  slug=`{e['slug']}`")
        _print(f"       {hit_line}")
    return EXIT_OK


def cmd_stats(log_path: Path) -> int:
    entries = parse_log(log_path)
    if not entries:
        _print(f"[empty] no entries in {log_path}")
        return EXIT_OK
    times = [e["time"] for e in entries]
    tag_counter: dict[str, int] = {}
    for e in entries:
        for tag in e["content"].split():
            if tag.startswith("#") and len(tag) > 1:
                t = tag.rstrip(",.;:!?，。；：！？")
                if t:
                    tag_counter[t] = tag_counter.get(t, 0) + 1
    top = sorted(tag_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    _print(f"[stats] entries={len(entries)}  path={log_path}")
    _print(f"  time:   {times[0]}  ->  {times[-1]}")
    _print("  top tags:")
    for tag, count in top:
        _print(f"    {count:>3}  {tag}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="flomo_cli",
        description="Write memos to flomo via webhook and query local write history.",
    )
    ap.add_argument(
        "content",
        nargs="?",
        help="Memo content; use '-' to read stdin explicitly. Tags: write #tag inline.",
    )
    ap.add_argument(
        "-t",
        "--type",
        default="markdown",
        dest="content_type",
        help="content_type sent to flomo (default: markdown)",
    )
    ap.add_argument(
        "--api-url",
        default=None,
        help="Webhook URL override (default: FLOMO_API environment variable)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Request timeout in seconds (default: {DEFAULT_TIMEOUT:g})",
    )
    ap.add_argument(
        "--dry",
        action="store_true",
        help="Print what would be sent without sending any network request",
    )
    ap.add_argument(
        "--no-log",
        action="store_true",
        help="Do not append a local backup entry after a successful send",
    )
    ap.add_argument(
        "--log",
        type=Path,
        default=None,
        help=f"Local log file path (overrides FLOMO_LOG and --state-dir; default: ./{DEFAULT_LOG_NAME})",
    )
    ap.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help=f"Directory for the local log file ({DEFAULT_LOG_NAME} inside it)",
    )
    ap.add_argument(
        "--show-api",
        action="store_true",
        help="Print the configured webhook endpoint with its secret path masked",
    )
    ap.add_argument(
        "--list",
        type=int,
        nargs="?",
        const=10,
        default=0,
        metavar="N",
        help="List the latest N local log entries (default: 10); never sends POST",
    )
    ap.add_argument(
        "--search",
        metavar="KEYWORD",
        default=None,
        help="Case-insensitive substring search in local log content only",
    )
    ap.add_argument(
        "--stats",
        action="store_true",
        help="Show local log count, time range, and top 5 tags",
    )
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    log_target = resolve_log_path(args)

    if args.stats:
        return cmd_stats(log_target)
    if args.list:
        return cmd_list(args.list, log_target)
    if args.search is not None:
        return cmd_search(args.search, log_target)

    api_url = resolve_api_url(args)

    if args.show_api:
        if not api_url:
            _print(missing_api_message(), sys.stderr)
            return EXIT_MISSING_API
        _print(f"endpoint={mask_url(api_url)}")
        return EXIT_OK

    def _read_stdin() -> str:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            return buf.read().decode("utf-8-sig", errors="replace")
        return sys.stdin.read()

    if args.content == "-":
        content = _read_stdin()
    elif args.content is not None:
        content = args.content
    elif not sys.stdin.isatty():
        content = _read_stdin()
    else:
        build_parser().print_help()
        return EXIT_OK

    content = content.strip()
    if not content:
        _print("[empty] no content provided; nothing sent", sys.stderr)
        return EXIT_EMPTY

    if args.dry:
        _print(f"[dry] endpoint = {mask_url(api_url) if api_url else '<not configured>'}")
        _print(f"[dry] type     = {args.content_type}")
        _print(f"[dry] log      = {log_target if not args.no_log else '<disabled>'}")
        _print(f"[dry] len      = {len(content)} chars")
        _print("[dry] content  =")
        _print(content)
        return EXIT_OK

    if not api_url:
        _print(missing_api_message(), sys.stderr)
        return EXIT_MISSING_API

    if args.timeout <= 0:
        _print("[err] --timeout must be greater than 0", sys.stderr)
        return EXIT_EMPTY

    try:
        resp = post(content, args.content_type, api_url, args.timeout)
    except urllib.error.HTTPError as e:
        reason = redact(e.reason, api_url)
        _print(f"[http {e.code}] {reason}", sys.stderr)
        try:
            detail = e.read().decode("utf-8", "replace")
            if detail:
                _print(redact(detail[:500], api_url), sys.stderr)
        except Exception:
            pass
        return EXIT_HTTP
    except urllib.error.URLError as e:
        _print(f"[net] {redact(e.reason, api_url)}", sys.stderr)
        return EXIT_NETWORK
    except (TimeoutError, OSError) as e:
        _print(f"[net] {type(e).__name__}: {redact(e, api_url)}", sys.stderr)
        return EXIT_NETWORK
    except ValueError as e:
        _print(f"[err] invalid response: {redact(e, api_url)}", sys.stderr)
        return EXIT_NETWORK
    except Exception as e:
        _print(f"[err] {type(e).__name__}: {redact(e, api_url)}", sys.stderr)
        return EXIT_NETWORK

    if isinstance(resp, dict) and resp.get("code") not in (0, None):
        msg = redact(resp.get("message", ""), api_url)
        _print(f"[api-error] code={resp.get('code')} message={msg}", sys.stderr)
        return EXIT_HTTP

    slug, cid = extract_meta(resp)
    _print(f"[ok] slug={slug}  creator_id={cid}")
    _print(f"[ok] https://flomoapp.com/mine/?memo_id={urllib.parse.quote(slug, safe='')}")

    if not args.no_log:
        try:
            append_log(content, resp, log_target)
            _print(f"[log] {log_target}")
        except UnicodeEncodeError as e:
            _print(f"[log-skip] encoding error: {e}", sys.stderr)
        except Exception as e:
            _print(f"[log-warn] {type(e).__name__}: {redact(e, api_url)}", sys.stderr)

    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

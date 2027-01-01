# flomo-note-cli

A small, dependency-free Python command-line tool that sends memos to a [flomo](https://flomoapp.com/) incoming webhook and keeps a local Markdown backup log that you can list, search, and summarize offline.

Pure Python standard library (Python 3.9+). No third-party packages are required.

## Features

- Send memos via HTTP `POST` with a JSON body `{"content": ..., "content_type": ...}`.
- Tags work the way flomo webhooks handle them: write `#tag` inline in the memo text and flomo parses it on receipt (e.g. `Buy milk #life`).
- Read memo content from an argument, standard input (`-` or a pipe), or your shell.
- Automatic local backup to a Markdown log after a successful send only.
- Local read-only commands: `--list`, `--search`, `--stats`.
- `--dry` preview and `--show-api` that never print your webhook secret token.
- Webhook secret masking in all network and HTTP error messages.

## Configuration

The webhook URL is read **only** from (in order of precedence):

1. The explicit `--api-url` command-line flag.
2. The `FLOMO_API` environment variable.

The tool never reads `.env`, `.local`, or any other local secret/credential files, and contains no built-in webhook URL.

```bash
# POSIX shells (bash, zsh, etc.) — session only
export FLOMO_API="https://flomoapp.com/i/your-secret-token"
```

```powershell
# PowerShell — session only
$env:FLOMO_API = "https://flomoapp.com/i/your-secret-token"
```

Keep your webhook URL private. Anyone who has it can post memos to your flomo account. If you have previously configured your webhook secret in plaintext locally, it is good practice to reset/regenerate the webhook URL in your flomo account settings.

## Usage

Write a memo:

```bash
python flomo_cli.py "Idea: offline-first notes #idea"
echo "Memo from a pipe #stdin" | python flomo_cli.py -
python flomo_cli.py "Format override" -t markdown --timeout 10
```

Preview without sending anything (network-free, also works without `FLOMO_API`):

```bash
python flomo_cli.py --dry "Draft note #draft"
```

Choose where the local backup log is stored:

```bash
# Explicit file path
python flomo_cli.py "Logged memo" --log ./notes/my_flomo_log.md

# Or a directory containing flomo_log.md
python flomo_cli.py "Logged memo" --state-dir ./state

# Or skip the local backup entirely
python flomo_cli.py "No backup" --no-log
```

Log path resolution order: `--log` > `--state-dir` > `FLOMO_LOG` environment variable > `./flomo_log.md` (in the current working directory). `--state-dir` is only for log placement; no other state is written.

Read-only local queries (**these never make network requests and do not require `FLOMO_API`**):

```bash
python flomo_cli.py --list          # latest 10 local entries, newest first
python flomo_cli.py --list 25       # latest 25 local entries
python flomo_cli.py --search "idea" # case-insensitive substring search in local log
python flomo_cli.py --stats         # entry count, time range, top 5 tags in local log
```

**Important boundary:** local search (`--list`, `--search`, `--stats`) only reads the local log file produced by this tool on successful sends. It does **not** call any flomo server-side search API and cannot find memos written from other devices or other tools.

Inspect the configured endpoint safely:

```bash
python flomo_cli.py --show-api
# Prints endpoint=https://flomoapp.com/i/***/... (token hidden)
```

### Local log format

Successful sends append blocks like this to the log (UTF-8, LF line endings):

```text
## 2027-01-01 12:00:00
slug: `exampleSlug`  creator_id: 12345

Memo text #tag

---
```

### Exit codes

| Code | Meaning |
| ---- | ------- |
| `0` | Success, or read-only / dry-run / help completed |
| `1` | Empty or whitespace-only content rejected (nothing sent); also invalid `--timeout <= 0` |
| `2` | HTTP 4xx/5xx response, or flomo API response with non-zero `code` |
| `3` | Network error, connection refused, timeout, or invalid/non-JSON response |
| `4` | Missing webhook URL (`FLOMO_API` and `--api-url` both unset; nothing sent) |

## Error redaction and local data boundary

- Error messages printed to `stderr` pass through a redactor that removes the configured webhook URL, its secret path segments, and any HTTP(S) URL paths/queries. A webhook URL such as `https://flomoapp.com/i/<secret>` is displayed only as `https://flomoapp.com/i/***/...`.
- Redaction also covers HTTP error response bodies (up to the first 500 characters), in case a server or proxy echoes the request URL back.
- Standard stdout on success prints only the returned memo slug, creator ID, and memo link — not the memo body. (`--dry` intentionally prints your draft input so you can inspect it before sending.)
- No data leaves your machine except the `POST` to the webhook URL you configured. No telemetry or third-party endpoints are used.

## Running tests (offline)

From the repository root:

```bash
python -B -m unittest discover -s tests -v
```

All tests spin up a local `http.server.ThreadingHTTPServer` bound to `127.0.0.1` on a random port and assert that requests only arrive at `127.0.0.1`. Temporary files are written to `tempfile` directories, and environment variables are restored so tests do not pollute your shell or leave cache files behind.

## Continuous integration

A GitHub Actions workflow template is provided at `ci/test.yml` (with `permissions: contents: read` and a Python version matrix). To enable it in your GitHub repository, copy it into `.github/workflows/` (for example `.github/workflows/test.yml`). It is kept under `ci/` here so it does not activate automatically until you choose to move it.

## Testing scope & limitations

- The test suite runs **only** against a local mock HTTP server bound to `127.0.0.1`; it has **not** sent any request to the real flomo service, and real service behavior is not verified by these tests.
- Real-world concerns such as flomo server-side rate limits, production payload validation rules, server outages, and account-level webhook settings are outside the scope of the offline tests.
- Tag counting in `--stats` is a simple whitespace-split heuristic over local log text; flomo's own tag parsing rules on the server may differ (for example for multi-level tags without spaces).
- The local log is an append-only text backup, not a transactional database: concurrent writers to the same log file are not serialized, and entries are keyed by timestamps with second precision.
- flomo is a product of its respective owner. The flomo name and trademarks belong to their respective rights holders. This project is an independent, unofficial client and is not affiliated with or endorsed by flomo.

## License

MIT — see [LICENSE](LICENSE).

# Contributing

Thanks for looking. This is a small fork with a narrow goal: **running a personal WhatsApp account behind a
remote MCP client without leaking it**. Read [HARDENING.md](HARDENING.md) first; it explains what the fork
adds and why.

## Where a change belongs

- **Hardening** (authentication, guards, logging, container, deployment docs): here.
- **Everything else** (new tools, whatsmeow behaviour, desktop setup, macOS launchd…): upstream,
  [verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp). This fork merges upstream
  after reading the diff, so a fix there reaches here too.
- **Security issues**: never in a public issue, see [SECURITY.md](SECURITY.md).

Open an issue before a large change, so we can agree on the approach first.

## Setup

You need Go 1.26+, Python 3.11+ and [uv](https://docs.astral.sh/uv/), or only Docker.

```bash
git clone https://github.com/mpaugam/whatsapp-mcp-hardened.git
cd whatsapp-mcp-hardened

# Python MCP server
cd whatsapp-mcp-server
uv sync --extra dev
uv run pytest -q
uv run ruff check . && uv run ruff format --check .

# Go bridge (needs a C compiler for SQLite)
cd ../whatsapp-bridge
go test ./...
golangci-lint run

# Or without a Go toolchain:
docker run --rm -v "$PWD:/src" -w /src golang:1.26-bookworm go test ./...

# The image
cd .. && docker build -t whatsapp-mcp-local .
```

## Rules for a pull request

1. **One concern per PR**, with a [Conventional Commits](https://www.conventionalcommits.org/) title
   (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`, `refactor:`).
2. **Tests** for every change to `guards.py`, `security.py` or the bridge's auth and logging. A guard
   without a test that tries to get around it is not finished.
3. **Fail closed.** When a check cannot decide (database error, unreadable file, unknown identifier),
   the answer is "no".
4. **Nothing private in logs**: no message text, names, full phone numbers, file paths or tokens.
   `TestNoContentInLogCalls` (`whatsapp-bridge/privacy_test.go`) enforces part of this; keep it green.
5. **Docs in the same PR**: HARDENING.md for behaviour and configuration, README.md if a user would notice,
   `.env.example` for a new variable.
6. **No real data** in code, tests or issues: use fictional numbers (`15145550000`), `example.com`,
   and documentation IP ranges (`192.0.2.0/24`).

CI runs lint, tests, the Docker build, CodeQL, `pip-audit`, `govulncheck` and `bandit` on every pull request.

# Security policy

This fork exists to make a personal WhatsApp account safe(r) to expose to a remote MCP client, so security
reports are the most useful contribution there is. The threat model, what is protected and what is not,
is in [HARDENING.md](HARDENING.md).

## Supported versions

Only the latest commit on `main` and the latest release are supported. Fixes are not backported.

## Reporting a vulnerability

**Do not open a public issue, pull request or discussion.**

Use GitHub's [private vulnerability reporting](https://github.com/mpaugam/whatsapp-mcp-hardened/security/advisories/new).
It opens a draft advisory that only you and the maintainer can see.

Please include, where you can:

- what an attacker can do, and from where (Internet, the MCP client, a WhatsApp contact, the LAN, another container);
- the version or commit;
- steps to reproduce or a proof of concept, **without real phone numbers, names, message content or tokens**;
- a suggested fix, if you have one.

What to expect: this is maintained by one person on their own time. You will get an answer, usually within
a week. Confirmed issues are fixed on `main`, released, then disclosed in a GitHub Security Advisory that
credits you (unless you prefer not to be named).

## Where to report instead

| The problem is in… | Report it to |
|---|---|
| code this fork added (`guards.py`, `security.py`, token handling, logging, Docker files, edit/revoke) | here |
| code inherited unchanged from upstream | [verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp/security) (and here too if this fork's defaults make it worse) |
| whatsmeow or the WhatsApp protocol | [tulir/whatsmeow](https://github.com/tulir/whatsmeow) |
| your MCP client (claude.ai, Claude Desktop, Cursor…) | its vendor |

## In scope

- Getting past the bearer token, the Host/Origin checks or the IP restrictions described in HARDENING.md.
- Making a write reach a recipient the allow-list should refuse, getting past read-only mode or the daily cap,
  or writing without a journal entry.
- Message content, names, full numbers or tokens ending up in logs, error responses or `docker inspect`.
- Reading or sending files outside the allowed folders.
- Container escapes or privilege gains from the provided `Dockerfile` and `docker-compose.example.yml`.

## Out of scope

- Prompt injection *as such*: it is the known, structural risk of any tool that reads messages written by
  others (see HARDENING.md). A way to make it bypass a server-side guard is in scope.
- Anything that requires one of the tokens, a shell in a container, or root on the host.
- Denial of service by request volume.
- Meta banning the account for using an unofficial client.

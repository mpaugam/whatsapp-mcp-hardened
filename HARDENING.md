# Hardened deployment

This fork of [verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp) is meant
for one situation: **a personal WhatsApp account exposed over HTTP to a remote MCP client** (for example a
claude.ai custom connector), from a home server, behind a reverse proxy or tunnel. Upstream targets a
local, single-user desktop; exposing it as-is would leak message content to logs and accept unauthenticated
requests. Everything below is on top of upstream, which is merged regularly.

## Threat model

| Who | Wants | Through | What stops it here |
|---|---|---|---|
| Anyone on the Internet | read or send on your WhatsApp | the public URL | bearer token on every request; IP allow-list at the proxy (recommended) |
| A contact, or a hacked contact | make the AI act for them | **prompt injection** in a message the AI reads | write approval in the MCP client, recipient allow-list, daily cap, read-only mode, journal |
| Someone on your LAN | read your conversations | log viewers, backups | no content, names or numbers in logs; keep `store/` out of plain-text backups |
| A compromised dependency | exfiltrate | the MCP container | non-root, read-only root FS, no capabilities, bridge on its own network, no ffmpeg by default |
| Meta | ban the number | unofficial client | allow-list and daily cap keep traffic human-sized |

Prompt injection is the structural risk: the server combines private data, text written by strangers and
the ability to act. No filter removes it. The defences are on the server and with the human.

## What this fork adds

**MCP server (Python)**

- `WHATSAPP_MCP_TOKEN`: `Authorization: Bearer <token>` required on every HTTP request (constant-time
  compare, at least 32 chars). The server refuses to listen beyond loopback without one.
- `WHATSAPP_MCP_ALLOWED_HOSTS` / `WHATSAPP_MCP_ALLOWED_ORIGINS`: DNS-rebinding protection that works behind
  a proxy. Upstream's FastMCP instance freezes a loopback-only allow-list, so a proxied hostname got 421.
- One gate for every write (`guards.py`): read-only mode, recipient allow-list (**empty means nobody**,
  `*` means everyone, `contacts` means every contact saved in the phone's address book plus yourself;
  `@lid` identifiers are matched by phone number), files only from allowed folders,
  daily cap, and a JSONL journal of every attempt, allowed or blocked, without the text. A configured
  journal that cannot be written blocks the write.
- Read receipts (`mark_messages_read`) follow the same read-only switch and allow-list as writes.
- `edit_message` (15 minutes) and `revoke_message` (delete for everyone, about 2.5 days), own messages
  only, checked against the store so an out-of-window edit fails loudly instead of being silently ignored.
- `request_history`: ask the phone for older messages of one chat.
- Server instructions telling the model that message text is untrusted and that blocked actions must be
  reported, not retried.
- `GET /health` (token required): server and WhatsApp link status, for monitoring.
- Timeouts on every bridge call; transcription can be turned off (`WHATSAPP_TRANSCRIPTION_PROVIDER=none`).

**Bridge (Go)**

- No message content, contact or group names, full phone numbers or media paths in logs. JIDs are masked
  (`…34@s.whatsapp.net`). whatsmeow logs at `WHATSAPP_LOG_LEVEL` (default `INFO`, upstream `DEBUG`).
  A test fails if a log call takes content, a name or a path.
- `WHATSAPP_BRIDGE_HOST` and `WHATSAPP_BRIDGE_ALLOWED_HOSTS` to run the bridge in its own container.
  The bearer token stays mandatory.
- `POST /api/edit`, `POST /api/revoke`; `/api/send` returns the sent message ID.
- `whatsapp-bridge -healthcheck` (and `-healthcheck-connected`) for container probes.

**Container** (`Dockerfile`, `docker-compose.example.yml`)

- One image, two containers, uid 10001, read-only root filesystem, `no-new-privileges`, all capabilities
  dropped. The bridge has no published port and sits on its own network with the MCP server only.
- Safe defaults in the image: read-only mode, webhooks off, transcription off, no media auto-download.
- ffmpeg is **not** installed unless you build with `--build-arg WITH_FFMPEG=1`: it would parse media sent
  by anyone, in the container that holds the bridge token. Without it, `view_media` returns images under
  4 MB unscaled and cannot show video frames.
- The MCP server reads `messages.db` from a read-only mount while the bridge writes (tested under
  concurrent writes with both rollback-journal and WAL modes).

## Configuration

| Variable | Container | Default in image | Purpose |
|---|---|---|---|
| `WHATSAPP_MCP_TOKEN` | mcp | none | bearer token for clients (`openssl rand -hex 32`) |
| `WHATSAPP_MCP_TOKEN_FILE` | mcp | none | file holding that token instead (mounted secret); keeps it out of `docker inspect`. Not both |
| `WHATSAPP_MCP_ALLOWED_HOSTS` | mcp | loopback | public hostname(s) and the service name, comma-separated |
| `WHATSAPP_MCP_ALLOWED_ORIGINS` | mcp | loopback | extra `Origin` values to accept |
| `WHATSAPP_MCP_READ_ONLY` | mcp | `1` | `1` blocks every write, read receipts included |
| `WHATSAPP_MCP_ALLOWED_RECIPIENTS` | mcp | empty = nobody | numbers (international, no `+`) and group JIDs; `contacts` = saved contacts + yourself; `*` = everyone |
| `WHATSAPP_MCP_ALLOWED_MEDIA_DIRS` | mcp | `WHATSAPP_MEDIA_ROOTS` | folders files may be sent from |
| `WHATSAPP_MCP_DAILY_SEND_LIMIT` | mcp | `30` | successful writes per local day, `0` = no cap |
| `WHATSAPP_MCP_AUDIT_LOG` | mcp | `/data/audit/sends.jsonl` | write journal |
| `WHATSAPP_BRIDGE_TOKEN` | both | none | token between the two containers (a different one). Unset: both read `store/.bridge-token`, which keeps it out of `docker inspect` (create the file beforehand: a token the bridge generates itself is printed only on a terminal) |
| `WHATSAPP_BRIDGE_HOST` | bridge | `127.0.0.1` (compose: `0.0.0.0`) | bind address |
| `WHATSAPP_BRIDGE_ALLOWED_HOSTS` | bridge | none | e.g. `whatsapp-bridge:8080` |
| `WHATSAPP_LOG_LEVEL` | bridge | `INFO` | whatsmeow log level |
| `WHATSAPP_TRANSCRIPTION_PROVIDER` | mcp | `none` | `whisper_cpp`, `openai_compatible` or `none` |

Upstream variables (`WEBHOOK_ENABLED`, `WHATSAPP_MEDIA_ROOTS`, …) still apply; see `AGENTS.md`.

## Deploying

1. Build: `docker build -t whatsapp-mcp-local .`
2. Create `data/store`, `data/outbox`, `data/audit` owned by 10001, mode 700. **Exclude `data/store` from
   plain-text backups**: it holds the linked-device keys. Losing it costs a QR scan; leaking it gives
   away the account until you unlink the device.
3. `.env` with two different tokens, then follow `docker-compose.example.yml`.
4. Pair: `docker compose up -d whatsapp-bridge`, scan the QR from `docker compose logs -f whatsapp-bridge`
   (WhatsApp → Linked devices). Clear any log viewer afterwards.
5. Start `whatsapp-mcp` in read-only mode, test, then set the allow-list and turn read-only off.
6. In the MCP client, set every write tool (`send_*`, `edit_message`, `revoke_message`) to **ask** before
   running.
7. At the proxy, allow only your MCP client's egress IP ranges if they are published, and keep the token:
   shared egress ranges are not authentication.

**Emergency stop**: on the phone, WhatsApp → Linked devices → log out the device. Everything stops at once.

## What is not protected

- Your MCP client's provider sees the messages the model reads.
- Anyone holding the MCP token can read everything and send within the guards. Anyone holding the bridge
  token (or a shell in either container) bypasses the guards entirely. The MCP container can read the
  whatsmeow database (session keys) because it reads contacts and the LID map from it.
- Anything that can read a container's environment (`docker inspect`, a Docker socket proxy that allows
  `GET /containers/*/json`) sees tokens passed as variables: prefer the file forms. A socket proxy that
  allows `/containers/*/archive` or `/export` reads the files too, the session keys included: deny them.
- With `contacts`, "saved" means WhatsApp synced an address-book name for that number; a display name a
  stranger chose does not count. Anyone you saved, even long ago, is allowed: list numbers instead if that
  is too wide. Groups always need their JID listed.
- The allow-list limits *who* receives a write, not *what* is written: an approved message to an allowed
  contact can still carry injected text. Read what you approve.
- Media and databases are stored unencrypted on disk.

## Credits

[lharries/whatsapp-mcp](https://github.com/lharries/whatsapp-mcp) (original),
[verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp) (upstream of this fork),
[Kmo187/whatsapp-mcp](https://github.com/Kmo187/whatsapp-mcp) (guards and the untrusted-content
instructions, MIT), [whatsmeow](https://github.com/tulir/whatsmeow). MIT licensed, see `LICENSE`.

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
- Tool annotations: the 13 reading tools are marked `readOnlyHint`, the 7 tools whose effect someone else
  can see are marked as writes (`edit_message` and `revoke_message` as destructive). Clients that group
  tools by these hints can then ask before every write. A test keeps them in step with the guards.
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
| `WHATSAPP_BRIDGE_TOKEN` | both | none | token between the two containers. **Leave unset with Docker**: the bridge then generates `store/.bridge-token` (0600) on first start and the MCP server reads it from its read-only mount, which keeps it out of `docker inspect`. A generated token is printed only when stdout is a terminal, never to container logs |
| `WHATSAPP_BRIDGE_HOST` | bridge | `127.0.0.1` (compose: `0.0.0.0`) | bind address |
| `WHATSAPP_BRIDGE_ALLOWED_HOSTS` | bridge | none | e.g. `whatsapp-bridge:8080` |
| `WHATSAPP_LOG_LEVEL` | bridge | `INFO` | whatsmeow log level |
| `WHATSAPP_TRANSCRIPTION_PROVIDER` | mcp | `none` | `whisper_cpp`, `openai_compatible` or `none` |

Upstream variables (`WEBHOOK_ENABLED`, `WHATSAPP_MEDIA_ROOTS`, …) still apply; see `AGENTS.md`.

## Deploying

The steps below use `docker-compose.example.yml`. Adapt the paths; keep the order (read-only first).

1. **Build** the image: `docker build -t whatsapp-mcp-local:latest .`
   (add `--build-arg WITH_FFMPEG=1` only if you accept ffmpeg parsing media sent by anyone).
2. **Create the data folders**, owned by uid 10001, mode 700, and the client token file:

   ```bash
   mkdir -p data/store data/outbox data/audit data/secrets
   openssl rand -hex 32 > data/secrets/mcp_token
   sudo chown -R 10001:10001 data && sudo chmod 700 data/* && sudo chmod 400 data/secrets/mcp_token
   ```

   **Keep `data/store` out of plain-text backups**: it holds the linked-device keys and every message.
   Losing it costs a QR scan; leaking it gives the account away until you unlink the device.
3. **Copy** `docker-compose.example.yml` to `docker-compose.yml`. Set `WHATSAPP_MCP_ALLOWED_HOSTS` to your
   public hostname plus the name your proxy uses (`mcp.example.com,whatsapp-mcp:8000`), and attach your
   proxy or tunnel container to the `edge` network.
4. **Pair**. The QR code is drawn only on a terminal, never in `docker compose logs`, so run the bridge in
   the foreground once:

   ```bash
   docker compose run --rm whatsapp-bridge
   ```

   On the phone: WhatsApp → Settings → Linked devices → Link a device, scan, wait for the history sync
   messages, then Ctrl+C. The session is now in `data/store`.
5. **Start** both containers in read-only mode: `docker compose up -d`, and wait for `healthy` in
   `docker compose ps`. Check from the proxy side: no token → 401, the token → 200 on `/health`.
6. **Connect your MCP client** to `https://<your hostname>/mcp` with the header
   `Authorization: Bearer <content of data/secrets/mcp_token>`. In claude.ai: Settings → Connectors →
   Add custom connector. Then set every write tool (`send_*`, `send_reaction`, `mark_messages_read`,
   `edit_message`, `revoke_message`) to **ask** before running.
7. **Open writes** once reading works: set `WHATSAPP_MCP_ALLOWED_RECIPIENTS` (for example `contacts`) and
   `WHATSAPP_MCP_READ_ONLY=0`, then `docker compose up -d whatsapp-mcp`. Send yourself a test message and
   check the journal.
8. **Restrict at the proxy**: allow only your MCP client's published egress IP ranges, if it publishes them,
   and keep the token anyway: shared egress ranges are not authentication. With Cloudflare, a WAF custom
   rule such as `(http.host eq "mcp.example.com" and not ip.src in {<client ranges>})` → Block.

**Emergency stop**: on the phone, WhatsApp → Linked devices → log out the device. Everything stops at once.

## Operating

**Change the allow-list or the read-only switch**: edit the variable, then `docker compose up -d whatsapp-mcp`
(the policy is read at start-up). Check what is loaded, without printing anything private:

```bash
docker exec -w /app whatsapp-mcp python -c "import guards; p=guards.get_policy(); print('read_only', p.read_only, '| contacts', p.allow_saved_contacts, '| everyone', p.allow_all_recipients, '| listed', len(p.allowed_recipients), '| cap', p.daily_send_limit)"
```

**Read the journal** (every attempt, allowed or blocked, without the text):

```bash
docker exec whatsapp-mcp tail -n 20 /data/audit/sends.jsonl
```

**Rotate the client token**: write a new value to `data/secrets/mcp_token` (keep owner 10001, mode 400),
`docker compose restart whatsapp-mcp`, then update the header in your MCP client. (`up -d` would do nothing:
the compose file did not change. `restart` also re-binds the file if an editor replaced it.)
**Rotate the bridge token**: delete `data/store/.bridge-token`, then
`docker compose restart whatsapp-bridge whatsapp-mcp`: the bridge generates a new one and the MCP server
reads it at start-up.

**Update**: pull this repository, read the changes, rebuild the image, `docker compose up -d`. The session
survives (it is in `data/store`). Rebuild regularly even without changes here: the base images carry the
Debian, Python and Go security fixes.

**Monitor**: both containers have health checks; `/health` (token required) reports whether WhatsApp is
connected. Alert on a container staying unhealthy rather than polling WhatsApp yourself.

**Docker socket proxies**: if a monitoring tool reaches Docker through a socket proxy, deny
`/containers/*/archive`, `/export`, `/attach` and `/changes` and `/images/*/get`. With
`tecnativa/docker-socket-proxy`, `CONTAINERS=1` allows them: anything that can reach the proxy could then
copy `data/store` out of the bridge container.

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

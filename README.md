# WhatsApp MCP, hardened

[![CI](https://github.com/mpaugam/whatsapp-mcp-hardened/actions/workflows/ci.yml/badge.svg)](https://github.com/mpaugam/whatsapp-mcp-hardened/actions/workflows/ci.yml)
[![Security](https://github.com/mpaugam/whatsapp-mcp-hardened/actions/workflows/security.yml/badge.svg)](https://github.com/mpaugam/whatsapp-mcp-hardened/actions/workflows/security.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Give a remote AI assistant (claude.ai, Claude mobile, any MCP client that speaks HTTP) access to **your own
WhatsApp account**, from a server you run, without handing it the keys to everything.

This is a fork of [verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp), which
is built for a local desktop: the assistant and WhatsApp on the same machine. Put that on the Internet as it
is and you get unauthenticated requests, message content in the logs and an assistant that can write to
anyone. This fork adds what it takes to run it remotely, and documents what it still does not protect.

## What you get

- **Authentication**: a bearer token on every request, Host and Origin checks that work behind a proxy.
  The server refuses to listen on a network without a token.
- **Write guards on the server**, whatever the assistant decides:
  - a read-only switch, on by default;
  - a recipient allow-list: nobody by default, a list of numbers and groups, or `contacts` (everyone saved
    in your phone's address book, plus yourself);
  - a daily cap on writes (30 by default);
  - a journal of every attempted write, allowed or blocked, without the message text.
- **Edit and delete** your own messages (`edit_message`, `revoke_message`), under the same guards.
- **Clean logs**: no message text, names, full phone numbers or file paths. A test enforces it.
- **A hardened container**: one image, two containers (the WhatsApp bridge and the MCP server), non-root,
  read-only file system, no capabilities, the bridge on a private network, tokens in files rather than in
  the environment.
- **Tool annotations** so clients can tell reading tools from writing ones and ask before each write.

Everything upstream does still works: search, read, reactions, media, voice notes, history requests.

## How it fits together

```
 MCP client (claude.ai…)
        │  HTTPS + "Authorization: Bearer <token>"
        ▼
 reverse proxy / tunnel          ← restrict to the client's IP ranges if it publishes them
        │  private network "edge"
        ▼
 whatsapp-mcp  (Python)          ← token, Host/Origin checks, guards, journal
        │  private network "whatsapp", its own token
        ▼
 whatsapp-bridge  (Go)           ← whatsmeow, linked device, no published port
        │
        ▼
 WhatsApp
```

The bridge is a WhatsApp linked device, like WhatsApp Web: your phone stays the main device, and logging
the device out from the phone stops everything at once.

## Quick start

You need Docker, a host that can reach the Internet, and a reverse proxy or tunnel that serves HTTPS
(Caddy, Traefik, Cloudflare Tunnel…).

```bash
git clone https://github.com/mpaugam/whatsapp-mcp-hardened.git && cd whatsapp-mcp-hardened
docker build -t whatsapp-mcp-local:latest .
cp docker-compose.example.yml docker-compose.yml        # then set your hostname in it
mkdir -p data/store data/outbox data/audit data/secrets
openssl rand -hex 32 > data/secrets/mcp_token
sudo chown -R 10001:10001 data && sudo chmod 700 data/* && sudo chmod 400 data/secrets/mcp_token
docker compose run --rm whatsapp-bridge                  # scan the QR with your phone, then Ctrl+C
docker compose up -d                                     # starts read-only
```

Then add `https://<your hostname>/mcp` as a custom connector in your MCP client, with the header
`Authorization: Bearer <content of data/secrets/mcp_token>`.

[HARDENING.md](HARDENING.md) walks through every step (proxy, client settings, opening writes, backups)
and the day-to-day operations. Read it before you open writes.

## Tools

| Tool | What it does | Kind |
|---|---|---|
| `search_contacts` | search contacts by name or number | read |
| `get_contact` | look up one contact by number, LID or JID | read |
| `list_chats`, `get_chat` | list chats, or one chat's details | read |
| `get_direct_chat_by_contact`, `get_contact_chats` | find the chats with a contact | read |
| `list_messages` | search messages by chat, sender, text, date | read |
| `get_message_context`, `get_last_interaction` | messages around one, or the latest with a contact | read |
| `download_media`, `view_media` | fetch a message's media, or see it as an image | read |
| `transcribe_audio` | transcribe a voice note (off in the image) | read |
| `request_history` | ask the phone for older messages of one chat | read |
| `send_message`, `send_file`, `send_audio_message` | send text, a file or a voice message | **write** |
| `send_reaction` | react to a message, or remove a reaction | **write** |
| `mark_messages_read` | mark messages as read (blue ticks) | **write** |
| `edit_message` | edit a message you sent (15 minutes) | **write**, destructive |
| `revoke_message` | delete a message you sent, for everyone | **write**, destructive |

Every **write** goes through the guards: read-only switch, allow-list, daily cap, journal. Reading has no
limit: the assistant can read every chat. Details of each tool:
[docs/UPSTREAM-README.md](docs/UPSTREAM-README.md#tools).

## Safe defaults

| Setting | Default in the image | Why |
|---|---|---|
| Read-only | on | nothing leaves until you decide |
| Allowed recipients | nobody | an empty list means nobody, never everyone |
| Daily cap | 30 writes | keeps traffic human-sized, limits damage |
| Webhooks | off | no message leaves the server by another route |
| Transcription | off | voice notes are not sent anywhere |
| Media auto-download | off | less untrusted data on disk |
| ffmpeg | not installed | it would parse media sent by anyone |

## What this does not protect

The structural risk is **prompt injection**: the assistant reads messages written by other people, and a
message can try to make it act. The guards limit *who* can receive a write and *how many*, the client asks
you before each write, and the server tells the model to treat message text as data. None of that makes
injection impossible: read what you approve.

Also: your MCP client's provider sees the messages the assistant reads; anyone holding a token can do what
that token allows; the databases are not encrypted on disk. The full list is in
[HARDENING.md](HARDENING.md#what-is-not-protected).

This uses an unofficial WhatsApp client library. Meta can ban numbers that use one, and its terms do not
allow it. Use it on your own account, for yourself, at human volume.

## Documentation

| File | For |
|---|---|
| [HARDENING.md](HARDENING.md) | threat model, configuration, deployment, operations, limits |
| [docker-compose.example.yml](docker-compose.example.yml) | the two-container setup, commented |
| [.env.example](.env.example) | every variable, upstream's and this fork's |
| [SECURITY.md](SECURITY.md) | how to report a vulnerability (privately) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | development setup and rules for pull requests |
| [CHANGELOG.md](CHANGELOG.md) | what changed, this fork first, then upstream |
| [docs/UPSTREAM-README.md](docs/UPSTREAM-README.md) | upstream's README: tools in detail, local desktop setup, troubleshooting |
| [AGENTS.md](AGENTS.md) | architecture and conventions, for people and coding agents |

## Credits

Built on [lharries/whatsapp-mcp](https://github.com/lharries/whatsapp-mcp) (the original),
[verygoodplugins/whatsapp-mcp](https://github.com/verygoodplugins/whatsapp-mcp) (the upstream of this fork)
and [whatsmeow](https://github.com/tulir/whatsmeow). The write guards and the untrusted-content
instructions started from [Kmo187/whatsapp-mcp](https://github.com/Kmo187/whatsapp-mcp).

MIT licensed, see [LICENSE](LICENSE). Not affiliated with WhatsApp or Meta.

---
name: jike
description: >
  Interact with Jike (即刻) social network: QR login, following feed, single-post
  lookup, posting, commenting, searching, profile/follower/following lookup,
  notifications, and full-history Markdown export. Use when an agent needs to
  log into Jike via QR scan, read the following feed, create/read/delete posts,
  add/remove comments, search posts, inspect profiles/followers/following, check
  notifications, or export Jike history.
  Triggers on: "jike", "即刻", "刷即刻", "发即刻", "jike feed", "jike post".
---

# Jike Skill

Canonical skill guide for interacting with Jike (即刻). When packaged as a
Google Antigravity, Codex, or Claude Code plugin, the packaged skill entrypoint
lives at [skills/jike/SKILL.md](skills/jike/SKILL.md); for human installation
across Antigravity, Codex, Claude Code, and `pip`, see [README.md](README.md).

## Prerequisites & Path Resolution

- Requires **Python 3.10+** and `requests` (plus `qrcode` for HTML/ASCII QR
  rendering, with `Pillow>=13.0` on Python 3.11+ or the built-in stdlib PNG
  fallback on Python 3.10): `pip install "jike-skill[qr]"`.
- When running from a repository or `~/.claude/skills/jike` checkout without
  `jike` on `PATH`, always resolve `scripts/{auth,client,export}.py` relative to
  the directory containing this `SKILL.md` (not the user's current working
  directory).

## 1. Authenticate (Async / Background Required for AI Agents)

Skip this step if `~/.jike/tokens.json` already exists: the user is logged in,
and a new login would replace the saved one.

**IMPORTANT**: `jike auth` / `scripts/auth.py` blocks up to `180s` polling for
scan confirmation and **deletes its temporary `0600` QR HTML file as soon as the
process exits** (including on `SIGTERM`). Never call it as a blocking foreground
tool command that withholds `stderr`:

1. Start `jike auth --out ~/.jike/tokens.json` (or
   `python3 <skill_dir>/scripts/auth.py --out ~/.jike/tokens.json`) in the
   **background** (`--out` writes owner-only `0600` JSON on POSIX and prints
   nothing to `stdout`). Keep the login in the home folder: inside the user's
   project, one `git add -A` would publish it. If that folder is not writable,
   the command exits `2` before the scan; ask the user for access to it.
2. Read `stderr` while the process is alive and share the `file://.../jike_qr_*.html`
   link (or ASCII QR / raw `jike://` URL) with the user to scan in the Jike app.
3. Wait for exit `0` (`[+] Ready`).

If a later command keeps failing with `HTTP 401`, the saved login has expired:
ask the user to scan again.

## 2. Stateless Credential Reuse (`--token-file`)

Prefer `--token-file ~/.jike/tokens.json` (or
`JIKE_TOKEN_FILE=~/.jike/tokens.json`) for all subsequent commands:

- Keeps raw tokens out of LLM context and out of `ps` process arguments.
- Automatically persists rotated tokens back to that file whenever an HTTP
  `401` triggers background token refresh. If the file cannot be written, the
  command still completes and `stderr` says that the new login was not saved.
- Interactive human terminals may alternatively set `JIKE_ACCESS_TOKEN` and
  `JIKE_REFRESH_TOKEN`.

## 3. Operations & JSON Contract

API subcommands (`jike <subcommand>`, `jike-api`, or `scripts/client.py`) output
UTF-8 JSON to `stdout` and `{"error": "..."}` JSON to `stderr` on API/runtime
failures (exit `1`). **Prefer `--compact`** (before or after the subcommand,
e.g. `jike --token-file ~/.jike/tokens.json feed --compact`) on read commands to
cut payload size by ~85–90% and exclude private self-profile PII while keeping
all IDs, content, picture URLs, video covers, stats, and `loadMoreKey` cursors.
Non-API commands and usage errors differ:
- `jike auth --out PATH` writes token JSON to `PATH` with no `stdout` (omitting
  `--out` prints token JSON to `stdout`; auth progress and auth failures use
  plain-text `stderr`).
- `jike export` writes Markdown to `--output` (or streams Markdown to `stdout`
  with `-o -`, and emits `{"error": "..."}` JSON to `stderr` on runtime errors).
- Invalid CLI flags, missing/unreadable `--token-file` paths, or missing
  required arguments emit plain-text `argparse` diagnostics to `stderr` and exit
  `2` (bare `jike` prints help and exits `1`; `130` on `SIGINT`). Note that
  passing `--access-token`/`--refresh-token` also prints a plain-text warning
  line to `stderr` before command execution.

| CLI (`jike ...`) | Script (`python3 <dir>/scripts/...`) | Key Flags |
|---|---|---|
| `jike feed` | `client.py feed` | `--limit`, `--load-more-key` |
| `jike get-post` | `client.py get-post` | `--post-id` |
| `jike post` | `client.py post` | `--content`, `--picture-keys`, `--topic-id`, `--link-url`, `--link-title` |
| `jike delete-post` | `client.py delete-post` | `--post-id` |
| `jike comment` | `client.py comment` | `--post-id`, `--content`, `--target-type ORIGINAL_POST\|REPOST` |
| `jike delete-comment` | `client.py delete-comment` | `--comment-id`, `--target-type ORIGINAL_POST\|REPOST` |
| `jike search` | `client.py search` | `--keyword`, `--limit`, `--load-more-key` |
| `jike profile` | `client.py profile` | `--username`, or only `--compact` for your own profile |
| `jike followers` | `client.py followers` | `--username`, `--limit`, `--load-more-key` |
| `jike following` | `client.py following` | `--username`, `--limit`, `--load-more-key` |
| `jike user-posts` | `client.py user-posts` | `--username`, `--limit`, `--load-more-key` |
| `jike notifications` | `client.py notifications` | `--load-more-key` (returns `{"unread": ..., "list": ...}`) |
| `jike export` | `export.py` | `--username`, `-o/--output`, `--download-images`, `--images-dir`, `--json-dump`, `--checkpoint`, `--resume` |

### Usernames and Pagination

- **`--username`**: All user-scoped commands (`profile`, `followers`,
  `following`, `user-posts`, `export`) take Jike's `user.username` UUID/handle.
  Run `jike profile --compact` with no `--username` to fetch your own
  `user.username`; without `--compact` it prints your phone number and linked
  accounts. In `feed`/`search` results it is `user.username`, or
  `author.username` with `--compact`.
- **Pagination**: Pass the previous response's `"loadMoreKey"` (string or JSON
  object such as `'{"lastId":"..."}'`) verbatim to `--load-more-key`; `null`
  marks the end. Note that `notifications` returns `{"unread": ..., "list": ...}`
  and nests its cursor at `list.loadMoreKey` rather than the top level.
- **Posting**: `--topic-id` takes one topic (圈子) id, the `id` of a
  `"type": "TOPIC"` search result; the post also goes to the user's own
  timeline. `--picture-keys` takes space-separated values (`--link-title`
  requires `--link-url`).

## 4. Full-History Export

```bash
jike --token-file ~/.jike/tokens.json export --username USERNAME \
  --output posts.md --download-images --json-dump --checkpoint posts.checkpoint.json
```

- Defaults: `--output` → `<safe_stem>_jike_export.md` (`-o -` writes to
  `stdout`), `--images-dir` → `<safe_stem>_images` alongside `--output` (or in
  the working directory when `-o -`), `--json-dump` → `<stem>.json` alongside
  `.md`/`.markdown` outputs (`<safe_stem>_jike_export.json` for `-o -`, or
  `<filename>.json` for other names). `<safe_stem>` percent-encodes uppercase,
  non-NFC, and punctuation characters (preserving lowercase letters, digits,
  `_`, and non-leading `-`).
- Resume interrupted runs by passing `--checkpoint PATH --resume` with the same
  `--username` and output flags. The checkpoint is retained on completion.
  Resuming never fetches posts newer than the checkpoint; for those, run without
  `--resume`.
- An export that finds no posts leaves an existing archive unchanged (exit `1`).
  Any other export replaces it, even with fewer posts; use a new `--output` to
  keep the old one.
- Post times are local time with their UTC offset.
- Trusted HTTPS image hosts (`okjike.com`, `ruguoapp.com`, `jellow.site`, plus
  comma-separated `JIKE_EXPORT_IMAGE_HOSTS`) are checked on every redirect hop;
  untrusted hosts degrade to `[External image](...)` links. A picture of an
  unsupported type or size stays as an `[Image not saved](...)` link; after a
  network error the remote `![img](...)` stays.

## API Reference & Security

- Full endpoint reference, timeouts, and `401`/`429` retry rules:
  [references/api.md](references/api.md).
- Never commit `tokens.json`, `*.checkpoint.json`, or Jike credentials.

---
name: jike
description: >
  Interact with Jike (即刻) social network: QR login, following feed, single-post
  lookup, posting, commenting, searching, profile/follower/following lookup,
  notifications, and full-history Markdown export. Use when the user mentions
  Jike, 即刻, 刷即刻, 发即刻, jike feed, jike post, or exporting Jike history.
---

# Jike

## Task

Interact with the Jike (即刻) social network using the installed `jike` CLI
(`pip install "jike-skill[qr]"`) or the bundled repository wrappers.
Authentication is QR scan only — never ask for or store passwords.

## Prerequisites & Path Resolution

- Requires **Python 3.10+** and `requests` (plus `qrcode` for HTML/ASCII QR
  rendering, with `Pillow>=13.0` on Python 3.11+ or the built-in stdlib PNG
  fallback on Python 3.10). Install via `pip install "jike-skill[qr]"`.
- If running from a plugin checkout without `jike` on `PATH`, resolve scripts
  relative to the plugin root (two levels above `skills/jike/SKILL.md`, i.e.,
  `../../scripts/{auth,client,export}.py` and `../../references/api.md`). For
  plugin installation instructions across Antigravity, Codex, and Claude Code,
  see `../../README.md`.

## 1. Authenticate (Async / Background Required for AI Agents)

**IMPORTANT FOR AI AGENTS**: `jike auth` blocks for up to `180s` waiting for the
user's scan and **deletes its temporary QR HTML file immediately upon exit**
(including on `SIGTERM`). Do **NOT** run it as a blocking foreground command
that hides `stderr` until timeout:

1. Launch `jike auth --out tokens.json` (or `python3 <plugin_root>/scripts/auth.py --out tokens.json`)
   as a **background/async command** (with `--out`, nothing is printed to
   `stdout`; tokens are written atomically to `tokens.json` with `0600` mode on
   POSIX).
2. Read `stderr` promptly while the process is running, and show the user the
   printed `file://.../jike_qr_*.html` URI (or ASCII QR / raw `jike://` URL) so
   they can scan it in the Jike app.
3. Wait for the background task to exit `0` (`[+] Ready`).

## 2. Stateless Credential Reuse (`--token-file`)

In stateless agent tool shells, **prefer `--token-file tokens.json` (or
`JIKE_TOKEN_FILE=tokens.json`)** over reading secrets into LLM context or passing
`--access-token` on the command line:

- Zero secret exposure in LLM context or `ps` arguments.
- Whenever an HTTP `401` triggers automatic token refresh, `jike` and
  `jike export` **atomically persist the rotated tokens back to `--token-file`**.
- Interactive human shells may alternatively export `JIKE_ACCESS_TOKEN` and
  `JIKE_REFRESH_TOKEN`.

## 3. Operations & JSON Output Contract

API subcommands (`jike <subcommand>`, `jike-api`, or `scripts/client.py`) print
raw UTF-8 JSON responses to `stdout` and structured `{"error": "..."}` JSON to
`stderr` on API/runtime errors (exit `1`). **Prefer `--compact`** on read
commands (`feed`, `get-post`, `search`, `profile`, `followers`, `following`,
`user-posts`, `notifications`) to drop mobile UI bloat and private self-profile
PII (~85–90% smaller payloads while preserving all IDs, content, links, media
URLs, stats, and `loadMoreKey` cursors). Exceptions:
- `jike auth --out PATH` writes token JSON to `PATH` with empty `stdout`
  (without `--out`, token JSON is printed to `stdout`; auth status and failures
  use plain-text `stderr`).
- `jike export` writes Markdown to `--output` (or `stdout` when `-o -`) and
  emits `{"error": "..."}` JSON to `stderr` on runtime errors.
- CLI usage/argument errors and invalid/unreadable `--token-file` paths print
  plain-text `argparse` diagnostics to `stderr` and exit `2` (bare `jike` prints
  help and exits `1`; `130` on `SIGINT`). Passing `--access-token` or
  `--refresh-token` also emits a plain-text warning line to `stderr`.

```bash
jike --token-file tokens.json feed --limit 20 --compact
jike --token-file tokens.json get-post --post-id "POST_ID" --compact
jike --token-file tokens.json search --keyword "AI" --limit 20 --compact
jike --token-file tokens.json post --content "Hello"
jike --token-file tokens.json post --content "Link post" --topic-ids T1 T2 --link-url "https://example.com" --link-title "Example"
jike --token-file tokens.json delete-post --post-id "POST_ID"
jike --token-file tokens.json comment --post-id "POST_ID" --content "Nice!" --target-type ORIGINAL_POST
jike --token-file tokens.json delete-comment --comment-id "COMMENT_ID" --target-type ORIGINAL_POST
jike --token-file tokens.json profile --compact          # own profile & username (strips private PII)
jike --token-file tokens.json profile --username "USERNAME" --compact
jike --token-file tokens.json followers --username "USERNAME" --limit 20 --compact
jike --token-file tokens.json following --username "USERNAME" --limit 20 --compact
jike --token-file tokens.json user-posts --username "USERNAME" --limit 20 --compact
jike --token-file tokens.json notifications --compact
```

*(Script equivalents: `python3 <root>/scripts/client.py --token-file tokens.json <subcommand> ...`)*

### Usernames and Pagination (`--load-more-key`)

- **`--username`**: All user-scoped commands (`profile`, `followers`,
  `following`, `user-posts`, `export`) use Jike's `user.username` handle/UUID.
  Run `jike --token-file tokens.json profile` with no `--username` to look up
  the logged-in user's own profile and `user.username` directly, or read
  `user.username` from `feed` / `search` payloads.
- **`--target-type`**: Accepts `ORIGINAL_POST` (default) or `REPOST` on
  `comment` and `delete-comment`. Post/comment IDs come from `data.id` /
  `data[i].id` in prior responses. `--picture-keys` and `--topic-ids` accept
  space-separated IDs (`--picture-keys` requires pre-existing Jike media keys;
  image upload is not part of this client).
- **Pagination**: Paginated responses (`feed`, `search`, `followers`,
  `following`, `user-posts`) include a top-level `"loadMoreKey"`, while
  `notifications` wraps its list payload under `list` and stores its cursor at
  `list.loadMoreKey` (either a string or a JSON object like `{"lastId": "..."}`,
  or `null` on the final page). Pass that cursor value verbatim — e.g.
  `--load-more-key '{"lastId":"..."}'` — to fetch the next page.

## 4. Full-History Export (`jike export`)

Export any accessible user's post history chronologically (oldest first) to
Markdown:

```bash
jike --token-file tokens.json export --username USERNAME \
  --output posts.md --download-images --images-dir posts_images \
  --json-dump --checkpoint posts.checkpoint.json
```

*(Script equivalent: `python3 <root>/scripts/export.py --token-file tokens.json --username USERNAME ...`)*

- **Defaults**: `--output` (`-o`) defaults to `<safe_stem>_jike_export.md` (pass
  `-o -` to stream Markdown to `stdout`); `--images-dir` defaults to
  `<safe_stem>_images` beside `--output` (or in CWD for `-o -`); `--json-dump`
  writes `<stem>.json` beside `.md`/`.markdown` outputs
  (`<safe_stem>_jike_export.json` for `-o -`, or `<filename>.json` otherwise).
  `<safe_stem>` percent-encodes uppercase, non-NFC, and special characters so
  distinct accounts never collide on case-insensitive disks.
- **Checkpoints (`--resume`)**: Saves pagination state after each page (retained
  on completion); pass the same `--username`, `--checkpoint PATH`, and output
  flags alongside `--resume` to continue an interrupted export.
- **Image host policy**: Trusted hosts default to `okjike.com`, `ruguoapp.com`,
  and `jellow.site` (HTTPS only, max 3 validated redirect hops, max `20 MB`,
  `jpeg`/`png`/`gif`/`webp`/`avif`). Extend trusted suffixes with
  comma-separated `JIKE_EXPORT_IMAGE_HOSTS`. Untrusted third-party image hosts
  render as `[External image](...)` links; transient network failures on trusted
  hosts fall back to remote `![img](...)` URLs.

## Safety & Reference

- Never commit `tokens.json`, `*.checkpoint.json`, or raw Jike tokens.
- Endpoint schemas, timeouts, and `401`/`429` retry rules: see `../../references/api.md`.

# Security & Privacy Policy

## Reporting Vulnerabilities

Please report security issues through GitHub Security Advisories for this
repository:

https://github.com/MidnightDarling/jike-skill/security/advisories/new

Do not post Jike tokens, QR payloads, phone numbers/WeChat IDs, exported
private histories, or proof of exploitation in public issues.

---

## 1. Credential & Session Hygiene

- **Passwordless QR login**: `jike-skill` never asks for, accepts, or stores
  Jike passwords. Sessions are created solely via QR scan (`jike auth`).
- **Owner-only token persistence (`--out`)**: Use `jike auth --out PATH` (for
  example `~/.jike/tokens.json`) when saving credentials to disk. The CLI
  rejects empty `--out ""`, directories, symlinks, and folders it cannot write
  to *before* starting the QR scan, then stages writes through an unpredictable
  `NamedTemporaryFile`, applies `0600` permissions on POSIX, calls `fsync`, and
  atomically replaces the destination. On non-POSIX systems (such as Windows),
  restrict the destination directory or file ACL to your user account before
  storing tokens.
- **Zero-secret AI agent execution (`--token-file`)**: Prefer
  `--token-file PATH` (or `JIKE_TOKEN_FILE=PATH`) over `--access-token` /
  `--refresh-token` CLI flags. Keeping tokens in a file prevents secrets from
  entering LLM prompts, chat transcripts, or OS process lists (`ps`). When an
  HTTP `401` triggers token refresh, rotated tokens are atomically persisted
  back to the same file (`0600` on POSIX). If the file cannot be written, the
  command still completes and warns on `stderr`.
- **Single-source account isolation**: CLI credential flags override
  environment variables as a tier, and mixing `--token-file` with raw token
  flags (or mixing `JIKE_TOKEN_FILE` with `JIKE_ACCESS_TOKEN` /
  `JIKE_REFRESH_TOKEN`) exits `2` rather than combining credentials across
  accounts. Token file paths are preserved literally (including spaces), except
  that a leading `~/` always means the home folder, even when it was quoted.
- **Misplaced tokens stay hidden**: Unknown or misplaced options are reported by
  name only, so `jike feed --access-token ...` does not print the token.
- **Ephemeral QR HTML cleanup**: Browser QR pages are created with
  unpredictable filenames and `0600` mode on POSIX, HTML-escape captions, and
  are unlinked automatically on normal exit, error, `SIGINT`, and `SIGTERM`.

---

## 2. Privacy & PII Minimization for AI Agents (`--compact`)

When querying your own authenticated profile (`jike profile` without
`--username`), Jike's raw `/1.0/users/profile` response (~28 KB) includes
sensitive personal identifiers that are rarely needed by AI agents—including
`mobilePhoneNumber`, `wechatOpenId`, `wechatUnionId`, `wechatUserInfo`,
`weiboUid`, `weiboUserInfo`, and `birthday`.

- **Always prefer `--compact` in AI agent sessions** (for example
  `jike --token-file ~/.jike/tokens.json profile --compact`,
  `jike --token-file ~/.jike/tokens.json feed --compact`, and
  `jike --token-file ~/.jike/tokens.json notifications --compact`).
- `--compact` (and Python SDK `jike.compact_response(...)`) uses an explicit
  public-field allowlist that strips private self-profile PII, client tracking
  blobs (`readTrackInfo`, `rollouts`), and mobile UI chrome while preserving
  post/comment IDs, text, links, picture URLs, video covers, counts, repost
  targets, and `loadMoreKey` cursors (typically cutting payload size by
  **85–98%**).
- **Scope of redaction**: `--compact` removes private account-metadata fields
  from profile/user objects, but intentionally preserves public/visible post
  text, comments, usernames, and notification text so you or your agent can
  read them. Treat exported archives (`*.md`, `*.json`, `*.checkpoint.json`)
  and raw API outputs as private personal data and never commit them to public
  repositories.

---

## 3. Network, SSRF & Markdown Export Defenses

- **Canonical HTTPS allowlist for image downloads**: `jike export --download-images`
  only fetches `https://` URLs on standard port `443` whose hostname matches
  `IMAGE_HOST_SUFFIXES` (`okjike.com`, `ruguoapp.com`, `jellow.site`,
  extensible via comma-separated `JIKE_EXPORT_IMAGE_HOSTS`). Raw backslashes
  are rejected and initial URLs plus every redirect hop (up to 3 hops) are
  verified consistently across `urllib.parse`, `requests.PreparedRequest`, and
  `urllib3.util.parse_url`.
- **Bounded streaming & default-deny MIME**: Image downloads enforce
  default-deny `Content-Type` (`jpeg`/`png`/`gif`/`webp`/`avif`), a `20 MB`
  size cap, and a shared `60s` wall-clock deadline that cancels slow trickle
  sockets without leaving partial `.tmp` files. A trusted picture of another
  type or over the size cap stays in the archive as a plain
  `[Image not saved](...)` link; after a timeout or network error the remote
  image stays embedded.
- **Tracking-pixel & Markdown injection protection**: Untrusted third-party
  image hosts degrade to explicit `[External image](...)` links instead of
  auto-loading `![img](...)` embeds. Post text, bios, labels, remote URLs, and
  local percent-encoded image paths are escaped against HTML/script/link
  injection, and no post's text can change how the entries after it render.

---

## 4. Local Filesystem Integrity

- **Symlink guards**: Token reads/writes, checkpoint reads/writes, atomic
  export outputs, and intermediate `--images-dir` paths reject symlinks (while
  allowing a user-chosen symlinked output parent directory such as `~/cloud`).
- **Preflight collision & permission protection**: `jike export` checks
  `--token-file`, `--output`, `--json-dump`, `--checkpoint`, and `--images-dir`
  for collisions (including hardlinks and case-insensitive aliases) before
  network or file I/O. Default export stems escape uppercase, non-NFC, and
  special characters within `NAME_MAX`, and POSIX non-token atomic writes
  intersect `0o666 & ~umask` with existing file modes so permissions are never
  widened.

---

## 5. Known Boundaries & Non-Goals

- **Same-user local compromise**: Any process running under your OS user
  account can read `0600` token files or shell environment variables.
- **Raw mode (`without --compact`)**: Running `jike profile` without
  `--compact` intentionally outputs the full upstream JSON response (including
  private account fields returned by Jike); avoid pasting raw `jike profile`
  output into shared logs or third-party prompts.
- **Upstream API changes**: Jike's unofficial web API endpoints and response
  fields may change without notice; always verify write commands (`post`,
  `comment`, `delete-*`) before automating them.

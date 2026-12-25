# Changelog

All notable changes to jike-skill will be documented in this file.

## [Unreleased]

### Security

- The skill files and README no longer tell agents to look up the user's own
  username with a raw `jike profile`, which printed the phone number, linked
  accounts, and birthday into the conversation. They use `--compact`.
- The documented login path is `~/.jike/tokens.json` instead of a bare
  `tokens.json` in the working folder. A quoted `~/` in a login path is now
  expanded, so it can no longer create a `~` folder inside a project.
- `profile` with an empty username is an error. It used to return the logged-in
  user's own private profile.
- Unknown or misplaced options are reported by name only. `jike feed
  --access-token ...` used to print the token in the error message.

### Fixed

- Pictures no longer disappear from `--download-images` exports. iPhone photos
  (`.heic` addresses that the CDN serves as JPEG) are saved by their
  `Content-Type`, and pictures that cannot be saved keep a link.
- A post's text can no longer change how the entries after it render. A line
  starting with `~~~` turned the rest of an archive into a code block; `$$` and
  `%%` did the same in the VS Code and Obsidian previews.
- An export that finds no posts no longer replaces an existing archive, and an
  empty answer never overwrites a checkpoint.
- `--resume` says that posts newer than the checkpoint are not fetched, and a
  checkpoint without posts is no longer treated as finished.
- Post times in exports are local time with their UTC offset instead of
  unlabelled UTC.
- Video posts show a marker and their cover in exports, and `--compact` keeps
  the cover and duration.
- Posting into a topic sends `submitToTopic`, and `syncToPersonalUpdate` so that
  the post is on your own timeline too. Other open-source clients report that
  Jike refuses the previous `topicIds` field.
- Output is UTF-8 on Windows pipes. A published post could be reported as a
  failure when its text did not fit the system code page.
- Half an emoji in a post no longer blocks the whole export or cuts off output.
- A refreshed login that cannot be saved no longer fails the command, and
  `jike auth --out` checks that it can save the login before asking for a scan.

### Changed

- `jike post --topic-ids` and `create_post(topic_ids=...)` are now `--topic-id`
  and `topic_id`, because `submitToTopic` takes a single topic.
- `--compact` reports `stats.featuredPosts` instead of `stats.posts`; the number
  was always the count of featured (精选) posts.

## [0.5.2] - 2026-12-21

### Added

- **LLM-friendly `--compact` output mode (`src/jike/compact.py`)**: added
  `--compact` (accepted before or after any API subcommand, and exported as
  `jike.compact_response` in the Python SDK) to strip mobile UI chrome,
  tracking/rollout metadata, and private self-profile PII (`mobilePhoneNumber`,
  `wechatOpenId`, `wechatUnionId`, `weiboUid`, `birthday`), reducing live feed,
  search, profile, and notification JSON payloads by ~85–90% while preserving
  post/comment IDs, content, media URLs, links, counts, repost targets, and
  `loadMoreKey` pagination cursors.

## [0.5.1] - 2026-12-21

### Fixed

- **Live Jike user-posts & export endpoint**: migrated `JikeClient.user_posts`
  (used by `jike user-posts` and `jike export`) from the retired
  `/1.0/userPost/listMore` (`404 Not Found`) back to the live
  `POST /1.0/personalUpdate/single` endpoint.
- **Live followers & following payload**: updated `JikeClient.followers`,
  `JikeClient.following`, and the `jike followers` / `jike following` CLI
  subcommands to send `{"username": ...}` (with optional `--limit` and
  `--load-more-key`), resolving live `401 {"message":"No Valid User"}` errors
  caused by `userId`.

### Added

- **Self-profile lookup**: `jike profile` (and `JikeClient.profile()`) now make
  `--username` optional — omitting it calls `GET /1.0/users/profile` and returns
  the authenticated user's own profile and `username`.

## [0.5.0] - 2026-12-20

### Added

- **Google Antigravity plugin packaging**: added root `plugin.json` validated
  with `agy plugin validate . --strict`, enabling native installation via
  `agy plugin install` alongside Claude Code, Codex, and `pip install`.
- **Redesigned app icon (`assets/app-icon.png`)**: new high-contrast `512x512`
  RGBA squircle icon designed with Nano Banana 3, replacing `assets/app-icon.svg`
  across Antigravity, Codex, and wheel metadata.
- **Expanded CLI surface & `--token-file`**: exposed `jike get-post`,
  `jike followers`, and `jike following`, added `--token-file` /
  `JIKE_TOKEN_FILE` (atomically persisting rotated tokens on HTTP `401` so
  stateless AI agent shells never pass secrets in LLM context or `ps` argv),
  and applied automatic JSON object cursor parsing across all `--load-more-key`
  flags.
- **Connection pooling**: `JikeClient` now accepts an optional
  `requests.Session`, used by a single shared `JikeClient` instance throughout
  `jike export`.

### Security

- **SSRF-safe HTTPS image redirects**: `download_image` enforces HTTPS on
  standard ports, disables automatic redirects, validates every redirect hop
  (up to 3 hops) against `IMAGE_HOST_SUFFIXES`, enforces a `60s` total transfer
  deadline, and suffixes cached filenames with a URL SHA-256 digest.
- **Markdown injection & malformed payload defenses**: escaped Markdown link,
  image, code-span, and block-header characters in untrusted post text, bios,
  and labels; guarded `safe_url` against malformed IPv6 `urlparse` exceptions
  and embedded credentials; handled `createdAt: null` during chronological sort.
- **Default-deny image `Content-Type`**: missing or non-image `Content-Type`
  headers are now rejected, while extensionless Qiniu CDN keys resolve a safe
  file extension from verified MIME types.
- **Tracking-pixel protection with zero data loss**: untrusted third-party image
  hosts are rendered as explicit `[External image](...)` links instead of
  auto-loading `![img](...)` embeds, while transient network failures on trusted
  Jike CDNs gracefully fall back to remote URLs instead of dropping images.
- **Unpredictable atomic writes & symlink guards**: `_write_token_file`,
  `atomic_write`, and image downloads stage through `NamedTemporaryFile` with
  `fsync`, reject symlink targets, check intermediate `--images-dir` symlinks,
  and enforce `0600` even when overwriting pre-existing token files.
- **Equals-style token flag warning**: CLI warnings now detect
  `--access-token=...` and `--refresh-token=...` in addition to split arguments.
- **Dependency, Python 3.10 QR & CI hardening**: added a pure-stdlib PNG QR
  encoder fallback alongside `Pillow>=13.0,<15; python_version >= '3.11'` so
  `pip install "jike-skill[qr]"` installs cleanly with zero CVEs across Python
  3.10–3.13+, set `permissions: contents: read` and `persist-credentials: false`
  in CI, tracked `main` in `.agents/plugins/marketplace.json`, validated nested
  manifest versions, and verified wheel-bundled `scripts/*.py` execution.

### Fixed

- Fixed concurrent `401` refresh race in `JikeClient._request` by snapshotting
  the sent token before dispatch so `_refresh_lock` deduplicates parallel
  refreshes reliably; guarded `_retry_after` against `NaN`/`Inf`.
- Preserved both `retry_on_401` and `retry_on_429` budgets across recursive
  retries in `JikeClient._request`, and converged `jike.export` onto a single
  `JikeClient` instance and `auth.refresh_tokens`.
- Fixed wheel-bundled `jike_skill/scripts/*.py` crashing when `src/` is absent
  by falling back cleanly to the installed `jike` package, and registered a
  `SIGTERM` handler during QR polling so agent timeouts still unlink temporary
  QR HTML files.
- Unified token extraction across `poll_confirmation`, `refresh_tokens`, and
  `JikeClient._refresh` so refreshed tokens in either headers or JSON bodies are
  honored.
- Enforced all-or-nothing single-source credential selection (CLI credentials
  override environment variables, while mixing `--token-file` with
  `--access-token`/`--refresh-token` or mixing `JIKE_TOKEN_FILE` with
  `JIKE_ACCESS_TOKEN`/`JIKE_REFRESH_TOKEN` in the same tier is rejected with
  exit `2`) so explicit `--token-file` never mixes with ambient env vars or
  overwrites another account's file; preserved literal whitespace in token file
  paths; rejected empty `--out ""` and unsupported leading auth flags on
  `jike auth`.
- Hardened export integrity: strictly validated profile and paginated
  `user_posts` payloads, cursor types, and checkpoints before mutating state so
  malformed pages never overwrite existing archives or mark checkpoints
  complete; checked output, JSON sidecar, checkpoint, image-directory, and token
  paths (including case-insensitive and hardlink aliases) for collisions before
  running; intersected `0o666 & ~umask` with existing file modes on POSIX atomic
  writes (while enforcing `0600` on token files); used bounded case- and
  NFD-safe percent-encoding for default export stems; and resolved relative
  image links accurately from subdirectory and symlinked-parent Markdown outputs.
- Preserved non-`REPOST` `target` quote blocks (`*Quoted from @...*`) and
  multi-paragraph blank lines in Markdown exports.
- Fixed `json_path_for` to append `.json` on non-Markdown paths (e.g.
  `notes.md.backup -> notes.md.backup.json`, `.posts -> .posts.json`).
- Added non-advancing pagination cursor detection, non-dict checkpoint
  validation, `SRC.is_dir()` wrapper guards, and clean `KeyboardInterrupt`
  (`exit 130`) handling across CLIs.

## [0.4.2] - 2026-05-23

### Security

- Hardened Markdown export against raw HTML/script injection, unsafe link
  schemes, unsafe image schemes, disallowed image extensions, non-image content
  types, and oversized image downloads.
- Restricted local image downloads to known Jike-related host suffixes by
  default, with `JIKE_EXPORT_IMAGE_HOSTS` for explicit CDN additions.
- Added username validation for default export paths to block path traversal.
- Added `jike auth --out PATH` / `scripts/auth.py --out PATH`, writing token
  JSON with owner-only `0600` permissions.
- Added PNG magic-byte validation for generated QR images and bounded repeated
  auth polling server errors.
- Changed the Codex marketplace entry from `INSTALLED_BY_DEFAULT` on `main` to
  opt-in installation pinned to `v0.4.2`.

### Fixed

- Added URL encoding for `get_post`, `profile`, and export profile lookups.
- Added `--target-type` support to the packaged `jike comment` and
  `jike delete-comment` commands, matching the repository script behaviour.
- Replaced `scripts/*.py` duplicate implementations with thin wrappers around
  package entry points, reducing drift between plugin and pip usage.
- Added `jike export` / `jike-export` package entry points and included scripts,
  references, skills, and assets in the wheel.
- Fixed JSON sidecar naming with `Path.with_suffix(".json")` and atomic writes.
- Updated `references/api.md`, root and packaged skills, README, and plugin
  manifests to match current endpoints and entry points.
- Added typed response envelopes for public client methods and one-shot
  `Retry-After` handling for API `429` responses.
- Added optional `topicIds` / `linkInfo` support to post creation and
  `--checkpoint` / `--resume` support for long exports.
- Added GitHub Actions CI covering ruff, tracked-file compilation, bandit,
  pip-audit, pytest, wheel build, and wheel content checks.
- Raised the optional QR Pillow floor to a non-vulnerable `12.2+` release.

## [0.4.1] - 2026-05-07

### Added

- Codex plugin packaging via `.codex-plugin/plugin.json`,
  `.agents/plugins/marketplace.json`, and `skills/jike/SKILL.md`, so the public
  repository can be added as a Codex plugin marketplace. The Codex marketplace
  entry is marked `INSTALLED_BY_DEFAULT` for direct use after the marketplace is
  added.
- Square SVG app icon for Codex plugin directory and composer surfaces.

### Changed

- README now documents the Codex marketplace install flow separately from the
  Claude Code plugin flow.
- `SKILL.md` and `skills/jike/SKILL.md` now tell agents how to install and
  verify this repository as a Codex plugin.
- `.claude-plugin/marketplace.json` now uses a `./`-prefixed source path for
  compatibility with Codex marketplace path rules.
- `.agents/plugins/marketplace.json` now uses a Git-backed root source for
  Codex, avoiding the empty local-path resolution produced by `./`.

## [0.4.0] - 2026-04-25

### Added

- **Browser-friendly QR login**: when `qrcode[pil]` is installed, a
  self-contained HTML page (PNG embedded as base64) is written and its
  `file://` URI is printed — useful when terminal width truncates the
  ASCII QR. ASCII output remains available as a fallback.
- **`QRRender` dataclass**: `render_qr()` now returns a structured
  result describing which channel(s) succeeded (`html_path`,
  `ascii_printed`).
- New unit tests covering QR HTML mode bits, HTML cleanup on success
  and timeout, caption HTML-escaping, and channel independence
  (HTML failure does not block ASCII and vice versa).

### Security

- **QR HTML uses an unpredictable tempfile path** via
  `tempfile.NamedTemporaryFile`, eliminating the symlink/TOCTOU window
  that a fixed `/tmp/jike_qr_login.html` would expose on multi-user
  hosts.
- **Tempfile is created with `0o600`** mode on POSIX so other local
  users cannot read the live login QR during the scan window.
- **`try / finally` cleanup**: the QR HTML file is unlinked when the
  auth flow returns (success, timeout, or exception).
- **HTML-escape user-controlled caption** before interpolation, so a
  malformed UUID cannot break out of the HTML page.

### Fixed

- **Robust error handling in `render_qr`**: `OSError`,
  `UnicodeEncodeError`, and other I/O failures are caught per-channel
  and downgraded to a structured fallback instead of crashing the
  entire auth flow.
- **Cross-platform tempdir**: HTML page now respects
  `tempfile.gettempdir()` instead of hard-coding `/tmp`, so the auth
  flow no longer breaks on Windows.
- **Single QR matrix**: HTML and ASCII reuse a single `QRCode`
  instance instead of building two with mismatched `box_size` settings.

### Changed

- Plugin metadata (`.claude-plugin/plugin.json`,
  `.claude-plugin/marketplace.json`) bumped from `0.1.0` to `0.4.0`,
  closing the long-standing drift behind `pyproject.toml`.
- Package `__version__` and `__all__` updated to expose `render_qr`
  and `QRRender`.
- `.gitignore` now excludes macOS `._*` resource forks that appear when
  the working tree lives on an exFAT/SMB volume.

## [0.3.0] - 2026-03-28

### Added

- **Environment variable tokens**: `JIKE_ACCESS_TOKEN` and `JIKE_REFRESH_TOKEN` — CLI flags become optional when env vars are set
- **Request timeouts**: all HTTP calls enforce `REQUEST_TIMEOUT_SEC = 15` to prevent indefinite hangs
- **Long-poll timeout**: QR scan polling uses dedicated `POLL_REQUEST_TIMEOUT_SEC = 60` to accommodate server hold behavior
- **User posts command**: `user-posts` subcommand with `--username`, `--limit`, `--load-more-key`

### Fixed

- **API endpoint**: restored `/1.0/userPost/listMore` across all modules (previous `personalUpdate/single` workaround no longer needed)
- **Token refresh fallback**: standalone scripts now fall back to previous token on missing headers (was empty string)
- **CLI error handling**: all entry points catch `requests.RequestException` instead of only `HTTPError`, covering timeouts and connection errors
- **Test isolation**: `test_missing_*_token_raises` now clears env vars via `monkeypatch.delenv` to prevent false passes in CI

### Changed

- Updated README with env-var-first workflow and revised examples
- Updated SKILL.md with timeout and environment variable documentation
- Added export artifact patterns to `.gitignore`

## [0.2.1] - 2026-02-26

### Fixed

- **API migration**: `/1.0/userPost/listMore` endpoint removed by Jike (returns 404)
  - Migrated to `/1.0/personalUpdate/single` for user post listing
  - `loadMoreKey` format changed from string to `{"lastId": "<id>"}`
  - Removed unused `limit` parameter (new endpoint returns ~25 posts per page)
- Updated `scripts/export.py`, `scripts/client.py`, and `references/api.md`

### Verified

- Full export tested: 924 posts, pagination working correctly

## [0.2.0] - 2026-02-26

### Added

- **Export**: `scripts/export.py` — export a user's entire post history to Markdown
  - Automatic pagination through all posts
  - Image support (inline URLs or local download via `--download-images`)
  - Repost/share content preserved with original author attribution
  - Topic tags and link attachments included
  - Chronological sort (oldest first)
  - Optional raw JSON dump (`--json-dump`) for backup
- **User posts**: `user-posts` command in both standalone and package clients
- **API**: documented `POST /1.0/userPost/listMore` endpoint in `references/api.md`

### Changed

- Updated README with export section and revised project tree
- Updated SKILL.md with export workflow documentation

## [0.1.0] - 2026-02-01

### Added

- Initial release
- QR code authentication (no passwords)
- Following feed reader
- Post creation and deletion
- Comment creation and deletion
- Content search
- User profile lookup
- Notification checking
- Dual-mode distribution: `pip install` package + Claude Code skill
- Automatic token refresh on 401
- Complete API reference in `references/api.md`

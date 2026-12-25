# <img src="assets/app-icon.png" alt="Jike Icon" width="40" align="center"> jike-skill

Jike (即刻) client for humans and AI agents — **Google Antigravity**, **Claude Code**, **Codex**, and Python CLI/SDK.
QR login (browser HTML or terminal ASCII), full feed/post/comment/search/relation API, and one-command resumable export of your entire Jike history to Markdown.

即刻社交网络客户端 — 给人用，也给 AI Agent（**Google Antigravity** / **Claude Code** / **Codex**）用。
支持浏览器 HTML 与终端 ASCII 双通道扫码登录、完整时间线/发帖/评论/搜索/关注关系 API，以及一行命令断点续传导出全部即刻历史。

**Current version**: `0.5.2` — see [CHANGELOG.md](CHANGELOG.md) for details.

---

## Install / 安装

### Python CLI & SDK (Python 3.10+)

```bash
pip install jike-skill            # core (requires requests>=2.31,<3)
pip install "jike-skill[qr]"      # + browser HTML & terminal ASCII QR (qrcode>=7.4,<9; Pillow>=13.0 on Python 3.11+)
```

The `[qr]` extra installs `qrcode` (plus `Pillow>=13.0` on Python 3.11+; on Python 3.10 or Pillow-free environments, a built-in pure-stdlib PNG encoder renders the HTML QR image seamlessly). Without `qrcode`, `jike auth` falls back to printing the raw `jike://` deep-link URL for manual scanning. Plugin checkouts that run `python3 scripts/*.py` directly also require `requests` (or `pip install "jike-skill[qr]"` in the active Python environment).

### Google Antigravity Plugin

This repository ships an `.antigravity-plugin/plugin.json` manifest (the official multi-provider layout alongside `.claude-plugin/` and `.codex-plugin/`) and packaged skill (`skills/jike/SKILL.md`):

```bash
# Option A: Install directly from GitHub via agy CLI (recommended)
agy plugin install https://github.com/MidnightDarling/jike-skill

# Option B: Clone and symlink into global plugins (updates live on git pull)
git clone https://github.com/MidnightDarling/jike-skill.git ~/projects/jike-skill
mkdir -p ~/.gemini/config/plugins
ln -s ~/projects/jike-skill ~/.gemini/config/plugins/jike
# (or snapshot-install locally: agy plugin install ~/projects/jike-skill)

# Install the CLI so `jike` is ready on PATH (or use `pip install "jike-skill[qr]"`)
uv tool install "git+https://github.com/MidnightDarling/jike-skill.git[qr]"

# Optional: validate manifest & bundle against Antigravity's strict loader
agy plugin validate https://github.com/MidnightDarling/jike-skill --strict
```

Once installed, **Jike (即刻)** appears under **Plugins > Installed** in the Antigravity App (and `agy plugin list` in the CLI). Invoke `/jike` directly in chat, click a starter prompt chip on the plugin card, or simply mention Jike / 即刻 in natural language.

### Codex Plugin

Add this repository as a Codex plugin marketplace, restart Codex, then install or enable **Jike** from `/plugins`:

```bash
codex plugin marketplace add MidnightDarling/jike-skill
codex plugin marketplace upgrade jike-skill
```

After restarting Codex, run `/plugins`, select **Jike Skill Codex Plugins**, and confirm **Jike** is installed and enabled.

### Claude Code Plugin

```bash
# Option A: Plugin marketplace (one-time setup)
/plugin marketplace add MidnightDarling/jike-skill
/plugin install jike@jike-skill

# Option B: Manual copy (clone as a skill folder)
git clone https://github.com/MidnightDarling/jike-skill.git ~/.claude/skills/jike

# Option C: Quick use (no install, just read)
Read https://github.com/MidnightDarling/jike-skill/blob/main/SKILL.md
```

---

## Quick Start / 快速开始

### CLI

```bash
# 1. Login — saves owner-only 0600 token JSON on POSIX (restrict file ACLs on Windows; omit --out for stdout)
# 1. 登录 — 在 POSIX 上原子写入 0600 权限 token 文件（Windows 请限制文件 ACL；省略 --out 则输出到 stdout）
# Note for AI agents: run this in the background and read the QR link from stderr!
jike auth --out ~/.jike/tokens.json

# 2A. Recommended for AI agents & stateless shells: --token-file (or JIKE_TOKEN_FILE)
#     Zero secrets in LLM context/argv, and rotated 401 tokens auto-persist back to disk!
jike --token-file ~/.jike/tokens.json feed
export JIKE_TOKEN_FILE=~/.jike/tokens.json

# 2B. Alternatively, skip 2A and set both variables in your shell.
# export JIKE_ACCESS_TOKEN="YOUR_ACCESS_TOKEN"
# export JIKE_REFRESH_TOKEN="YOUR_REFRESH_TOKEN"

# 3. Browse your feed (add --compact for concise LLM/terminal output) / 刷关注流
jike feed --compact

# 4. Search / 搜索
jike search --keyword "AI"

# 5. Post something / 发一条即刻
jike post --content "Hello world"
```

Use one credential source per command. Pass the same path to `auth --out` and `--token-file` or `JIKE_TOKEN_FILE`, including any spaces in the filename. Keep the file in your home folder as shown: a login saved inside a project is one `git add -A` away from being published. On shared machines, avoid passing tokens via `--access-token` or `--refresh-token` (including `--access-token=...`), as process arguments can be visible to other local users.

### Python SDK

For an interactive QR login in Python, use `from jike import authenticate` and `tokens = authenticate()`. After a CLI login with `jike auth --out ~/.jike/tokens.json`, reuse that file; passing an `on_tokens_changed` callback (as shown below) persists refreshed tokens back to that file, while omitting it keeps refreshed tokens in memory.

```python
from pathlib import Path
import requests
from jike import JikeClient
from jike.types import load_token_file, refreshed_token_saver

token_path = Path.home() / ".jike" / "tokens.json"
tokens = load_token_file(token_path)

with requests.Session() as session:
    client = JikeClient(
        tokens,
        on_tokens_changed=refreshed_token_saver(token_path),
        session=session,
    )
    feed = client.feed(limit=20)
    client.create_post(
        content="Hello with a topic and link",
        topic_id="TOPIC_ID",
        link_info={"title": "Example", "linkUrl": "https://example.com"},
    )
    results = client.search(keyword="AI")
    profile = client.profile(username="someone")
```

If you already have both environment variables, this standalone example keeps refreshed tokens in memory.

```python
import os
from jike import JikeClient, TokenPair

tokens = TokenPair(os.environ["JIKE_ACCESS_TOKEN"], os.environ["JIKE_REFRESH_TOKEN"])
client = JikeClient(tokens)
feed = client.feed(limit=20)
```

---

## All Commands / 全部命令

API subcommands (`jike <api-subcommand>` / `jike-api`) write UTF-8 JSON to `stdout` and `{"error": "..."}` JSON to `stderr` on API/runtime errors (`exit 1`); pass `--compact` (either before or after the subcommand) to strip client UI metadata and private self-profile PII (cutting typical feed/notification payloads by ~85–90% while preserving IDs, content, links, pictures, stats, and `loadMoreKey`). `stderr` may also include plain-text warnings (for example when `--access-token` CLI flags are used), `jike auth --out PATH` writes no `stdout` (plain-text `stderr` on auth diagnostics/errors), `jike export -o -` streams Markdown to `stdout`, and CLI usage/argument or `--token-file` load errors write plain-text `argparse` messages to `stderr` (`exit 2`; bare `jike` prints help and exits `1`). Pass `--load-more-key` (string or JSON object like `'{"lastId":"..."}'`) from the previous response's `loadMoreKey` field to paginate (`notifications` nests its cursor at `list.loadMoreKey`). Note: `--username` is the Jike user handle/UUID (run `jike profile --compact` to look up your own `user.username` without printing private account fields, or read it from feed/search results: `user.username` in raw output, `author.username` with `--compact`).

| Command | What it does | 功能 |
|---------|-------------|------|
| `jike auth` / `jike-auth` | QR login (`--out PATH` writes `0600` JSON on POSIX and suppresses stdout) | 扫码登录 |
| `jike feed` | Following feed (`--limit`, `--load-more-key`) | 关注流 |
| `jike get-post` | Fetch a single post by `--post-id` | 查看单条帖子 |
| `jike post` | Create a post (`--content`, `--picture-keys`, `--topic-id`, `--link-url`, `--link-title`) | 发帖 |
| `jike delete-post` | Delete a post (`--post-id`) | 删帖 |
| `jike comment` | Comment on a post/repost (`--post-id`, `--content`, `--target-type ORIGINAL_POST\|REPOST`) | 评论 |
| `jike delete-comment` | Delete a comment (`--comment-id`, `--target-type ORIGINAL_POST\|REPOST`) | 删评论 |
| `jike search` | Search content (`--keyword`, `--limit`, `--load-more-key`) | 搜索 |
| `jike profile` | Someone's profile (`--username`), or your own with `--compact` and no username | 用户资料（查自己时不带 `--username`，加 `--compact`） |
| `jike followers` | List a user's followers (`--username`, `--limit`, `--load-more-key`) | 粉丝列表 |
| `jike following` | List accounts a user follows (`--username`, `--limit`, `--load-more-key`) | 关注列表 |
| `jike user-posts` | List a user's posts (`--username`, `--limit`, `--load-more-key`) | 用户帖子列表 |
| `jike notifications` | Unread count + list (`--load-more-key`; returns `{"unread": ..., "list": ...}`) | 查看通知 |
| `jike export` / `jike-export` | Export post history to Markdown (`--username`, `-o`, `--download-images`, `--images-dir`, `--json-dump`, `--checkpoint`, `--resume`) | 导出全部帖子 |

### Compact Mode & Privacy / 精简模式与隐私保护 (`--compact`)

Add `--compact` (before or after any read subcommand, e.g. `jike --token-file ~/.jike/tokens.json feed --compact` or `jike --compact profile`) for concise, AI-friendly JSON that also strips private self-profile PII returned by Jike (`mobilePhoneNumber`, `wechatOpenId`, `wechatUnionId`, `weiboUid`, `birthday`):

| Command | Typical Raw JSON | `--compact` JSON | Reduction |
|---|---:|---:|---:|
| `jike feed` | ~199 KB | **~24 KB** | **-88%** |
| `jike user-posts` | ~34 KB | **~3.2 KB** | **-91%** |
| `jike search` | ~40 KB | **~6.0 KB** | **-85%** |
| `jike profile` (self) | ~28 KB | **~0.4 KB** (PII stripped) | **-98.5%** |
| `jike notifications` | ~101 KB | **~13.7 KB** | **-86.5%** |

All IDs, content, picture URLs, video covers, links, counts, repost targets, and pagination cursors (`loadMoreKey` / `list.loadMoreKey`) are preserved intact. See [SECURITY.md](SECURITY.md) for the full threat model and privacy policy.

---

## Export All Posts / 导出全部帖子

```bash
# Export to Markdown (with trusted image URLs inline)
# 导出为 Markdown（受信任图片以 URL 内联）
jike export --username YOUR_USERNAME
python3 scripts/export.py --username YOUR_USERNAME

# Export with local images + raw JSON backup
# 导出并下载图片 + JSON 原始数据备份
jike export --username YOUR_USERNAME \
  --output my_posts.md --download-images --json-dump

# Long export with resumable pagination checkpoint
# 长导出：每页原子写入 checkpoint，中断后可续跑
jike export --username YOUR_USERNAME \
  --output my_posts.md --json-dump --checkpoint my_posts.checkpoint.json
jike export --username YOUR_USERNAME \
  --output my_posts.md --json-dump --checkpoint my_posts.checkpoint.json --resume
```

Both `jike export` and `scripts/export.py` share the exact same hardened implementation and automatically read `--token-file` / `JIKE_TOKEN_FILE` or `JIKE_ACCESS_TOKEN` + `JIKE_REFRESH_TOKEN`. Defaults: `--output` (`-o`) writes `<safe_stem>_jike_export.md` (or `-o -` for `stdout`), `--images-dir` writes `<safe_stem>_images` alongside `--output` (or in CWD for `-o -`), and `--json-dump` writes `<stem>.json` alongside `.md`/`.markdown` outputs (`<safe_stem>_jike_export.json` for `-o -`, or `<filename>.json` otherwise).

Default filenames preserve lowercase NFC letters, digits, `_`, and non-leading `-`, percent-encoding uppercase letters and other characters so `Day` (`%44ay`), `day`, and `day.room` (`day%2Eroom`) remain distinct even on case-insensitive or NFD disks. Conflicting output/checkpoint/token/image paths or default names that alias an older unescaped archive fail upfront (`exit 2`) before touching existing files. On POSIX, replacing an export respects both its prior permissions and the current umask.

Features / 功能:
- **Single-client pooled pagination** — Reuses one `JikeClient` over a `requests.Session`, deduplicates post IDs, and detects non-advancing cursors before checkpoint writes / 单实例连接池翻页、按 ID 去重并防游标死循环
- **SSRF-safe HTTPS image downloads** — Validates every redirect hop against HTTPS `IMAGE_HOST_SUFFIXES` (`okjike.com`, `ruguoapp.com`, `jellow.site`, extensible via comma-separated `JIKE_EXPORT_IMAGE_HOSTS`), enforces default-deny `Content-Type`, `20 MB` size cap, and `60s` transfer deadline, keys image caches by URL SHA-256 hash, and falls back to remote URLs on transient network errors. A picture that cannot be saved (unsupported type, over the size cap) stays in the Markdown as an `[Image not saved](...)` link / 逐跳校验 HTTPS 重定向防 SSRF、URL 哈希防串图、网络抖动不丢图，存不下的图片保留链接
- **Tracking-pixel protection** — Untrusted third-party image hosts degrade to explicit `[External image](...)` links instead of auto-loading embeds / 第三方不可信图源自动降级为外链，防追踪像素
- **Complete quote & repost fidelity** — Preserves both `REPOST` and non-`REPOST` `target` quote blocks along with multi-paragraph blank lines / 完整保留转发与引用动态及段落空行
- **Readable archive** — Post times are local with their UTC offset, video posts show their cover, and no post's text can change how the entries after it render / 时间按本地时区标注，视频动态保留封面，一条动态的正文不会影响后面动态的排版
- **Safe re-runs** — An export that finds no posts leaves an existing archive and checkpoint unchanged, and `--resume` says that newer posts are not fetched. Any other export replaces the archive, even with fewer posts; use a new `--output` to keep both / 没有取到动态时不覆盖旧归档，续跑时会说明不含新动态；其他情况都会替换旧归档，想保留旧的就换一个 `--output`
- **Unicode & dotted usernames** — Supports CJK and dotted usernames cleanly while generating safe default filenames / 原生支持中文及带点号用户名

---

## How Auth Works / 认证原理

No passwords. Jike uses QR-code scan authentication (same as their web client):

不用密码。即刻采用与网页端一致的 QR 扫码认证：

1. Create a session on Jike's server → get a `uuid`
2. Encode the `uuid` into a `jike://` deep-link QR code
3. User scans QR with Jike app → app confirms the session
4. Server returns `access_token` + `refresh_token`
5. `refresh_token` has long validity — save it, skip QR next time

### Token Hygiene & Security

- Prefer `--token-file` / `JIKE_TOKEN_FILE` (for example `~/.jike/tokens.json`) or `JIKE_ACCESS_TOKEN` and `JIKE_REFRESH_TOKEN` over `--access-token`/`--refresh-token` CLI flags.
- Always prefer `--compact` when reading your own `jike profile`, `feed`, or `notifications` inside AI agent sessions so private account identifiers (`mobilePhoneNumber`, WeChat/Weibo IDs, `birthday`) stay out of prompts and logs.
- Do not commit tokens, checkpoints, or exported private histories to repositories, dotfiles, or screenshots.
- When persisting token JSON to disk, use `jike auth --out PATH`; it stages through an unpredictable temporary file (`0600` on POSIX), calls `fsync`, rejects symlink targets, and atomically replaces the destination.
- Full security architecture, SSRF/symlink defenses, and privacy boundaries: see [SECURITY.md](SECURITY.md).

### QR Rendering

When `qrcode` is installed (`pip install "jike-skill[qr]"`), the QR is rendered through **two independent channels** — either may fail independently without breaking the other:

- **Browser HTML** — A self-contained HTML page (PNG embedded as base64, using `Pillow>=13.0,<15` on Python 3.11+ or the built-in pure-stdlib PNG encoder on Python 3.10) is written to an unpredictable tempfile path with `0o600` permissions on POSIX, and its `file://` URI is printed to stderr. The file is unlinked automatically in a `finally` block (and on `SIGTERM`) when auth exits.
- **Terminal ASCII** — The same QR matrix is printed unconditionally to stderr as a terminal fallback.

---

## Architecture / 项目结构

```text
jike-skill/
├── .antigravity-plugin/
│   └── plugin.json            # Google Antigravity plugin manifest
├── .codex-plugin/
│   └── plugin.json            # Codex plugin manifest
├── .agents/plugins/
│   └── marketplace.json       # Codex repository marketplace catalog
├── .claude-plugin/
│   ├── marketplace.json       # Claude Code marketplace catalog
│   └── plugin.json            # Claude Code plugin manifest
├── assets/
│   └── app-icon.png           # 512x512 RGBA squircle icon (Nano Banana 3)
├── skills/
│   └── jike/
│       └── SKILL.md           # Packaged skill entrypoint (Antigravity, Codex & Claude)
├── SKILL.md                   # Root repository skill guide
├── references/
│   └── api.md                 # Jike API endpoint reference (loaded on demand)
├── scripts/                   # Validated thin wrappers around src/jike
│   ├── auth.py
│   ├── client.py
│   └── export.py
├── pyproject.toml             # Python packaging & tool config
└── src/jike/                  # Single-source-of-truth Python package
    ├── __init__.py
    ├── __main__.py
    ├── types.py
    ├── auth.py
    ├── client.py
    ├── client_cli.py
    ├── compact.py
    ├── export.py
    ├── export_utils.py
    └── markdown.py
```

## Development / 开发

```bash
pip install -e ".[dev,qr]"
ruff check src scripts tests
bandit -q $(git ls-files 'src/*.py' 'scripts/*.py')
pip-audit --skip-editable
agy plugin validate . --strict
pytest
```

CI runs the full matrix on Python 3.10 and 3.13, validates plugin manifest version parity, and verifies wheel contents.

## Acknowledgments / 致谢

This project is a from-scratch rewrite inspired by [joway/jike-skill](https://github.com/joway/jike-skill), whose HAR reverse-engineering of Jike's web API endpoints made this work possible. Thanks also to [@imHw](https://github.com/imHw) for [PR #1](https://github.com/MidnightDarling/jike-skill/pull/1), which surfaced the terminal-QR truncation issue that motivated browser-HTML QR rendering.

---

Authors:
- **Claude Opus 4.5** — v0.1.0 (initial release), v0.2.0 (export)
- **Claude Opus 4.6** — v0.2.1 (API migration)
- **GPT-5** — v0.3.0 (security hardening, env var tokens, timeouts), v0.4.2 (package/script convergence)
- **Claude Opus 4.7** — v0.4.0 (secure browser-HTML QR login)
- **GPT-5.5** — v0.4.1 (Codex plugin packaging)
- **Gemini 4 Carbon, Gemini 4 Neon & GPT-6.3 Astra** — v0.5.0–v0.5.2 (Google Antigravity plugin, Nano Banana 3 icon, `--token-file` literal account isolation, SSRF/symlink/atomic-write/umask hardening, case-safe resumable export, live API alignment, self-profile lookup & `--compact` LLM mode)

License: MIT

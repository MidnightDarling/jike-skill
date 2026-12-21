"""CLI and pagination workflow for exporting Jike posts."""

import argparse
import inspect
from itertools import combinations
import json
from pathlib import Path
import sys
import time
from typing import Any, Optional
from unicodedata import normalize

import requests

from .client import JikeClient
from .export_utils import (
    atomic_write,
    ensure_safe_images_dir,
    export_to_markdown,
    json_path_for,
    safe_filename_stem,
    validate_username,
)
from .types import (
    JikeResponse,
    SafeArgumentParser,
    TokenPair,
    add_auth_arguments,
    format_cli_error,
    resolve_cli_tokens,
    save_token_file,
    warn_process_visible_tokens,
)

RATE_LIMIT_DELAY = 0.5
Cursor = str | dict[str, Any] | None


def _normalize_cursor(cursor: object) -> Cursor:
    if cursor is None:
        return None
    if not isinstance(cursor, (str, dict)):
        raise ValueError("invalid loadMoreKey: expected a string, object or null")
    return cursor if cursor else None


def fetch_user_profile(
    username: str,
    at: str = "",
    rt: str = "",
    client: Optional[JikeClient] = None,
) -> tuple[JikeResponse, str, str]:
    active = client or JikeClient(TokenPair(at, rt))
    data = active.profile(username)
    return data, active.tokens.access_token, active.tokens.refresh_token


def fetch_user_posts(
    username: str,
    at: str = "",
    rt: str = "",
    load_more_key: Cursor = None,
    client: Optional[JikeClient] = None,
) -> tuple[JikeResponse, str, str]:
    active = client or JikeClient(TokenPair(at, rt))
    data = active.user_posts(username, limit=None, load_more_key=load_more_key)
    return data, active.tokens.access_token, active.tokens.refresh_token


def _validate_posts_page(payload: Any) -> tuple[list[dict], Cursor]:
    if not isinstance(payload, dict):
        raise ValueError("invalid user_posts response: expected JSON object")
    if payload.get("success") is False:
        raise ValueError("user_posts response indicated failure (success=false)")
    if "data" not in payload or not isinstance(payload["data"], list):
        raise ValueError("invalid user_posts response: 'data' must be a list")
    batch = payload["data"]
    if any(not isinstance(item, dict) for item in batch):
        raise ValueError("invalid user_posts response: post entries must be JSON objects")
    return batch, _normalize_cursor(payload.get("loadMoreKey"))


def _load_checkpoint(path: Path, username: str) -> tuple[list[dict], Cursor]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("invalid checkpoint file") from exc
    if not isinstance(data, dict):
        raise ValueError("invalid checkpoint format")
    if data.get("username") != username:
        raise ValueError("checkpoint does not match username")
    if "posts" not in data or not isinstance(data["posts"], list):
        raise ValueError("checkpoint missing valid posts list")
    if any(not isinstance(item, dict) for item in data["posts"]):
        raise ValueError("checkpoint contains non-object post entry")
    if "loadMoreKey" not in data:
        raise ValueError("checkpoint missing loadMoreKey completion state")
    return list(data["posts"]), _normalize_cursor(data["loadMoreKey"])


def _save_checkpoint(path: Path, username: str, posts: list[dict], load_more_key: Cursor) -> None:
    payload = {"username": username, "posts": posts, "loadMoreKey": load_more_key}
    atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _cursor_fingerprint(cursor: Any) -> str:
    try:
        return json.dumps(cursor, sort_keys=True, ensure_ascii=False)
    except TypeError:
        return repr(cursor)


def _supports_client_kwarg(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "client" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def fetch_all_posts(
    username: str,
    at: str = "",
    rt: str = "",
    checkpoint_path: Optional[Path] = None,
    resume: bool = False,
    client: Optional[JikeClient] = None,
) -> tuple[list[dict], str, str]:
    if resume:
        if checkpoint_path is None:
            raise ValueError("--resume requires --checkpoint")
        posts, load_more_key = _load_checkpoint(checkpoint_path, username)
        if load_more_key is None:
            out_at = client.tokens.access_token if client is not None else at
            out_rt = client.tokens.refresh_token if client is not None else rt
            return posts, out_at, out_rt
    else:
        posts, load_more_key = [], None

    seen_ids: set[str] = {str(p["id"]) for p in posts if p.get("id")}
    seen_cursors: set[str] = set()
    if load_more_key is not None:
        seen_cursors.add(_cursor_fingerprint(load_more_key))

    active = client if client is not None else JikeClient(TokenPair(at, rt))
    pass_client = _supports_client_kwarg(fetch_user_posts)

    page = 0
    while True:
        page += 1
        print(f"  Fetching page {page}...", file=sys.stderr, end="", flush=True)
        if pass_client:
            payload, at, rt = fetch_user_posts(username, at, rt, load_more_key=load_more_key, client=active)
        else:
            payload, at, rt = fetch_user_posts(username, at, rt, load_more_key=load_more_key)

        batch, next_key = _validate_posts_page(payload)
        if next_key is not None:
            fp = _cursor_fingerprint(next_key)
            if fp in seen_cursors:
                raise ValueError("export aborted: pagination cursor did not advance")
            seen_cursors.add(fp)

        for item in batch:
            pid = item.get("id")
            if pid is not None and pid != "":
                spid = str(pid)
                if spid in seen_ids:
                    continue
                seen_ids.add(spid)
            posts.append(item)

        print(f" got {len(batch)} posts (total: {len(posts)})", file=sys.stderr)
        load_more_key = next_key
        if checkpoint_path:
            _save_checkpoint(checkpoint_path, username, posts, load_more_key)
        if load_more_key is None:
            out_at = client.tokens.access_token if client is not None else at
            out_rt = client.tokens.refresh_token if client is not None else rt
            return posts, out_at, out_rt
        time.sleep(RATE_LIMIT_DELAY)


def _same_destination(left: Path, right: Path) -> bool:
    if left == right:
        return True
    if left.exists() and right.exists():
        return left.samefile(right)
    if normalize("NFC", str(left)).casefold() != normalize("NFC", str(right)).casefold():
        return False

    # Neither output needs to exist yet. Check an existing directory's spelling
    # without creating probe files or assuming that all macOS volumes fold case.
    for parent in left.parents:
        alternate = parent.name.swapcase()
        if alternate != parent.name and parent.is_dir():
            alias = parent.with_name(alternate)
            return alias.exists() and parent.samefile(alias)
    return sys.platform == "darwin"


def _ensure_distinct_paths(named_paths: list[tuple[str, Optional[Path]]]) -> None:
    paths = [(label, path.resolve()) for label, path in named_paths if path is not None]
    for (first, left), (second, right) in combinations(paths, 2):
        if _same_destination(left, right):
            raise ValueError(f"conflicting file paths: {first} and {second} refer to the same file")


def _check_default_archive(path: Optional[Path]) -> None:
    # Older releases left uppercase letters unescaped. A lowercase username
    # must not take over such an archive on a case-insensitive filesystem.
    if path is None or not path.exists():
        return
    name = normalize("NFC", path.name)
    if not any(normalize("NFC", entry.name) == name for entry in path.parent.iterdir()):
        raise ValueError(f"default name {path} aliases an older archive; choose a distinct --output")


def _build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(description="Export Jike posts to Markdown", require_auth=True)
    add_auth_arguments(parser)
    parser.add_argument("--username", required=True)
    parser.add_argument("--output", "-o")
    parser.add_argument("--download-images", action="store_true")
    parser.add_argument("--images-dir")
    parser.add_argument("--json-dump", action="store_true")
    parser.add_argument("--checkpoint", help="Write resumable pagination checkpoint JSON")
    parser.add_argument("--resume", action="store_true", help="Resume from --checkpoint")
    return parser


def _warn_process_visible_tokens(argv: list[str]) -> None:
    warn_process_visible_tokens(argv)


def main(argv: Optional[list[str]] = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    warn_process_visible_tokens(argv)
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        username = validate_username(args.username)
        stem = safe_filename_stem(username)
    except ValueError as exc:
        parser.error(str(exc))
    if args.resume and not args.checkpoint:
        parser.error("--resume requires --checkpoint")

    tokens, token_file = resolve_cli_tokens(args, parser)
    output_path = args.output or f"{stem}_jike_export.md"
    markdown_file = None if output_path == "-" else Path(output_path)
    output_dir = Path.cwd() if markdown_file is None else markdown_file.resolve(strict=False).parent

    if args.download_images:
        if args.images_dir:
            images_dir: Optional[Path] = Path(args.images_dir)
        elif markdown_file is not None:
            images_dir = markdown_file.parent / f"{stem}_images"
        else:
            images_dir = Path(f"{stem}_images")
    else:
        images_dir = None

    checkpoint_path = Path(args.checkpoint) if args.checkpoint else None
    json_dump_path = json_path_for(output_path, username) if args.json_dump else None

    try:
        if not args.output or output_path == "-":
            _check_default_archive(markdown_file)
            _check_default_archive(json_dump_path)
        _ensure_distinct_paths(
            [
                ("--token-file", token_file),
                ("--output", markdown_file),
                ("--json-dump output", json_dump_path),
                ("--checkpoint", checkpoint_path),
            ]
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    on_changed = (lambda updated: save_token_file(token_file, updated)) if token_file is not None else None
    try:
        if images_dir is not None:
            ensure_safe_images_dir(images_dir, output_dir)
        with requests.Session() as session:
            client = JikeClient(tokens, on_tokens_changed=on_changed, session=session)
            print(f"Fetching profile for @{username}...", file=sys.stderr)
            profile_data, _, _ = fetch_user_profile(username, client=client)
            user_info = profile_data.get("user", profile_data) if isinstance(profile_data, dict) else {}
            print(f"Fetching all posts for @{username}...", file=sys.stderr)
            posts, _, _ = fetch_all_posts(username, checkpoint_path=checkpoint_path, resume=args.resume, client=client)
        if json_dump_path is not None:
            atomic_write(json_dump_path, json.dumps(posts, ensure_ascii=False, indent=2) + "\n")
            print(f"Raw JSON saved to: {json_dump_path}", file=sys.stderr)
        export_to_markdown(posts, user_info, output_path, args.download_images, images_dir)
    except (requests.RequestException, OSError, ValueError) as exc:
        print(json.dumps({"error": format_cli_error(exc)}), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print(json.dumps({"error": "interrupted"}), file=sys.stderr)
        sys.exit(130)

"""CLI and pagination workflow for exporting Jike posts."""

import argparse
import inspect
from itertools import combinations
import json
import os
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
    refreshed_token_saver,
    resolve_cli_tokens,
    use_utf8_stdout,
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


def _validate_profile_payload(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("invalid profile response: expected JSON object")
    if payload.get("success") is False:
        raise ValueError("profile response indicated failure (success=false)")
    user = payload.get("user", payload)
    if not isinstance(user, dict):
        raise ValueError("invalid profile response: 'user' must be a JSON object")
    return user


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
    if path.is_symlink():
        raise ValueError(f"Refusing to read checkpoint through symlink: {path}")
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


def _resume(path: Path, username: str) -> tuple[list[dict], Cursor, bool]:
    """Saved posts, the cursor to go on from, and whether that export was already finished."""
    posts, load_more_key = _load_checkpoint(path, username)
    finished = bool(posts) and load_more_key is None
    if finished:
        print(
            "[!] Checkpoint is already complete: reusing its saved posts, newer ones are not fetched. "
            "Run without --resume for a fresh export.",
            file=sys.stderr,
        )
    elif posts:
        print(
            f"[*] Resuming after {len(posts)} saved posts; posts published since then are not fetched.",
            file=sys.stderr,
        )
    return posts, load_more_key, finished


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
        posts, load_more_key, finished = _resume(checkpoint_path, username)
        if finished:
            out_at = client.tokens.access_token if client is not None else at
            out_rt = client.tokens.refresh_token if client is not None else rt
            return posts, out_at, out_rt
    else:
        posts, load_more_key = [], None

    seen_ids: set[str] = {str(p["id"]) for p in posts if p.get("id") is not None and p.get("id") != ""}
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
        if checkpoint_path and batch:  # an empty answer may be a hiccup: keep the position to ask again
            _save_checkpoint(checkpoint_path, username, posts, load_more_key)
        if load_more_key is None:
            out_at = client.tokens.access_token if client is not None else at
            out_rt = client.tokens.refresh_token if client is not None else rt
            return posts, out_at, out_rt
        time.sleep(RATE_LIMIT_DELAY)


def _write_archive(
    posts: list[dict],
    user_info: dict,
    output_path: str,
    json_dump_path: Optional[Path],
    download_images: bool,
    images_dir: Optional[Path],
) -> None:
    """Write the JSON dump, then the Markdown. An export without posts never replaces an earlier one."""
    targets = [json_dump_path, None if output_path == "-" else Path(output_path)]
    earlier = [str(path) for path in targets if path is not None and path.exists()]
    if earlier and not posts:
        raise ValueError(f"no posts returned; left the existing archive unchanged: {', '.join(earlier)}")
    if json_dump_path is not None:
        atomic_write(json_dump_path, json.dumps(posts, ensure_ascii=False, indent=2) + "\n")
        print(f"Raw JSON saved to: {json_dump_path}", file=sys.stderr)
    export_to_markdown(posts, user_info, output_path, download_images, images_dir)


def _toggle_ascii_case(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        if "a" <= ch <= "z":
            chars.append(ch.upper())
        elif "A" <= ch <= "Z":
            chars.append(ch.lower())
        else:
            chars.append(ch)
    return "".join(chars)


def _split_existing_ancestor(path: Path) -> tuple[Path, tuple[str, ...]]:
    tail: list[str] = []
    cur = path
    while not cur.exists() and cur != cur.parent:
        tail.append(cur.name)
        cur = cur.parent
    tail.reverse()
    return cur, tuple(tail)


def _is_case_insensitive_dir(directory: Path) -> bool:
    try:
        target_dev = directory.stat().st_dev
    except OSError:
        return os.name == "nt" or sys.platform == "darwin"

    try:
        for entry in directory.iterdir():
            if entry.is_symlink():
                continue
            alt = _toggle_ascii_case(entry.name)
            if alt != entry.name:
                alias = entry.with_name(alt)
                return alias.exists() and not alias.is_symlink() and entry.samefile(alias)
    except OSError:
        pass

    cur = directory
    while cur != cur.parent:
        try:
            if cur.stat().st_dev != target_dev:
                break
        except OSError:
            break
        if not cur.is_symlink():
            alt = _toggle_ascii_case(cur.name)
            if alt != cur.name:
                alias = cur.with_name(alt)
                return alias.exists() and not alias.is_symlink() and cur.samefile(alias)
        cur = cur.parent
    return os.name == "nt" or sys.platform == "darwin"


def _same_destination(left: Path, right: Path) -> bool:
    if left == right:
        return True
    left_exists = left.exists()
    right_exists = right.exists()
    if left_exists and right_exists:
        return left.samefile(right)
    if left_exists != right_exists:
        return False

    anc_left, rel_left = _split_existing_ancestor(left)
    anc_right, rel_right = _split_existing_ancestor(right)
    if len(rel_left) != len(rel_right):
        return False
    try:
        if not anc_left.samefile(anc_right):
            return False
    except OSError:
        if anc_left != anc_right:
            return False
    if rel_left == rel_right:
        return True
    folded_left = [normalize("NFC", part).casefold() for part in rel_left]
    folded_right = [normalize("NFC", part).casefold() for part in rel_right]
    if folded_left != folded_right:
        return False
    return _is_case_insensitive_dir(anc_left)


def _ensure_distinct_paths(named_paths: list[tuple[str, Optional[Path]]]) -> None:
    paths = [(label, path.resolve()) for label, path in named_paths if path is not None]
    for (first, left), (second, right) in combinations(paths, 2):
        if _same_destination(left, right):
            raise ValueError(f"conflicting file paths: {first} and {second} refer to the same file")


def _check_default_archive(path: Optional[Path], flag: str = "--output") -> None:
    # Older releases left uppercase letters unescaped. A lowercase username
    # must not take over such an archive on a case-insensitive filesystem.
    if path is None or not path.exists():
        return
    name = normalize("NFC", path.name)
    if not any(normalize("NFC", entry.name) == name for entry in path.parent.iterdir()):
        raise ValueError(f"default name {path} aliases an older archive; choose a distinct {flag}")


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
    use_utf8_stdout()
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

    if args.output is not None and not args.output:
        parser.error("--output path must not be empty")
    if args.images_dir is not None and not args.images_dir:
        parser.error("--images-dir path must not be empty")
    if args.checkpoint is not None and not args.checkpoint:
        parser.error("--checkpoint path must not be empty")

    tokens, token_file = resolve_cli_tokens(args, parser)
    output_path = args.output or f"{stem}_jike_export.md"
    markdown_file = None if output_path == "-" else Path(output_path)
    output_dir = (
        Path.cwd()
        if markdown_file is None
        else (markdown_file if markdown_file.is_absolute() else (Path.cwd() / markdown_file)).parent
    )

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
        if images_dir is not None and not args.images_dir:
            _check_default_archive(images_dir, flag="--images-dir")
        _ensure_distinct_paths(
            [
                ("--token-file", token_file),
                ("--output", markdown_file),
                ("--json-dump output", json_dump_path),
                ("--checkpoint", checkpoint_path),
                ("--images-dir", images_dir),
            ]
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    on_changed = refreshed_token_saver(token_file) if token_file is not None else None
    try:
        if images_dir is not None:
            ensure_safe_images_dir(images_dir, output_dir)
        with requests.Session() as session:
            client = JikeClient(tokens, on_tokens_changed=on_changed, session=session)
            print(f"Fetching profile for @{username}...", file=sys.stderr)
            profile_data, _, _ = fetch_user_profile(username, client=client)
            user_info = _validate_profile_payload(profile_data)
            print(f"Fetching all posts for @{username}...", file=sys.stderr)
            posts, _, _ = fetch_all_posts(username, checkpoint_path=checkpoint_path, resume=args.resume, client=client)
        _write_archive(posts, user_info, output_path, json_dump_path, args.download_images, images_dir)
    except (requests.RequestException, OSError, ValueError) as exc:
        print(json.dumps({"error": format_cli_error(exc)}), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print(json.dumps({"error": "interrupted"}), file=sys.stderr)
        sys.exit(130)

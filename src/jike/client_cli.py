"""Command-line interface for Jike API operations."""

import argparse
import json
import sys
from typing import Any

import requests

from .client import JikeClient
from .compact import compact_response
from .types import (
    SafeArgumentParser,
    add_auth_arguments,
    format_cli_error,
    refreshed_token_saver,
    resolve_cli_tokens,
    use_utf8_stdout,
    warn_process_visible_tokens,
)

TARGET_TYPES = ("ORIGINAL_POST", "REPOST")


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("limit must be positive")
    return parsed


def _parse_cursor(value: str | None) -> Any:
    if not value:
        return None
    stripped = value.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return value


def _add_compact_flag(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--compact",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Return concise JSON without UI metadata or private profile fields",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(description="Jike API client", require_auth=True)
    add_auth_arguments(parser)
    parser.add_argument(
        "--compact",
        action="store_true",
        default=False,
        help="Return concise JSON without UI metadata or private profile fields",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("feed", allow_abbrev=False)
    p.add_argument("--limit", type=_positive_int, default=20)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    p = sub.add_parser("get-post", allow_abbrev=False)
    p.add_argument("--post-id", required=True)
    _add_compact_flag(p)
    p = sub.add_parser("post", allow_abbrev=False)
    p.add_argument("--content", required=True)
    p.add_argument("--picture-keys", nargs="*", default=[])
    p.add_argument(
        "--topic-id",
        help="Post into this topic (圈子) and on your own timeline; search results of type TOPIC carry the id",
    )
    p.add_argument("--link-title")
    p.add_argument("--link-url")
    _add_compact_flag(p)
    p = sub.add_parser("delete-post", allow_abbrev=False)
    p.add_argument("--post-id", required=True)
    _add_compact_flag(p)
    p = sub.add_parser("comment", allow_abbrev=False)
    p.add_argument("--post-id", required=True)
    p.add_argument("--content", required=True)
    p.add_argument("--target-type", default="ORIGINAL_POST", choices=TARGET_TYPES)
    _add_compact_flag(p)
    p = sub.add_parser("delete-comment", allow_abbrev=False)
    p.add_argument("--comment-id", required=True)
    p.add_argument("--target-type", default="ORIGINAL_POST", choices=TARGET_TYPES)
    _add_compact_flag(p)
    p = sub.add_parser("search", allow_abbrev=False)
    p.add_argument("--keyword", required=True)
    p.add_argument("--limit", type=_positive_int, default=20)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    p = sub.add_parser("profile", allow_abbrev=False)
    p.add_argument("--username", default=None, help="Target username (omit for your own profile, and add --compact)")
    _add_compact_flag(p)
    p = sub.add_parser("followers", allow_abbrev=False)
    p.add_argument("--username", required=True)
    p.add_argument("--limit", type=_positive_int, default=None)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    p = sub.add_parser("following", allow_abbrev=False)
    p.add_argument("--username", required=True)
    p.add_argument("--limit", type=_positive_int, default=None)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    p = sub.add_parser("user-posts", allow_abbrev=False)
    p.add_argument("--username", required=True)
    p.add_argument("--limit", type=_positive_int, default=20)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    p = sub.add_parser("notifications", allow_abbrev=False)
    p.add_argument("--load-more-key", type=_parse_cursor)
    _add_compact_flag(p)
    return parser


def _link_info(args: argparse.Namespace, parser: argparse.ArgumentParser) -> dict[str, str] | None:
    if args.link_title and not args.link_url:
        parser.error("--link-title requires --link-url")
    if not args.link_url:
        return None
    return {"title": args.link_title or args.link_url, "linkUrl": args.link_url}


_DISPATCH = {
    "feed": lambda c, a, _p: c.feed(a.limit, a.load_more_key),
    "get-post": lambda c, a, _p: c.get_post(a.post_id),
    "post": lambda c, a, p: c.create_post(a.content, a.picture_keys, a.topic_id, _link_info(a, p)),
    "delete-post": lambda c, a, _p: c.delete_post(a.post_id),
    "comment": lambda c, a, _p: c.add_comment(a.post_id, a.content, a.target_type),
    "delete-comment": lambda c, a, _p: c.delete_comment(a.comment_id, a.target_type),
    "search": lambda c, a, _p: c.search(a.keyword, a.limit, a.load_more_key),
    "profile": lambda c, a, _p: c.profile(a.username),
    "followers": lambda c, a, _p: c.followers(a.username, a.load_more_key, limit=a.limit),
    "following": lambda c, a, _p: c.following(a.username, a.load_more_key, limit=a.limit),
    "user-posts": lambda c, a, _p: c.user_posts(a.username, a.limit, a.load_more_key),
    "notifications": lambda c, a, _p: {
        "unread": c.unread_notifications(),
        "list": c.list_notifications(a.load_more_key),
    },
}


def _warn_process_visible_tokens(argv: list[str]) -> None:
    warn_process_visible_tokens(argv)


def main(argv: list[str] | None = None) -> None:
    """CLI entry point for API operations."""
    use_utf8_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    warn_process_visible_tokens(argv)
    parser = _build_parser()
    args = parser.parse_args(argv)
    tokens, token_file = resolve_cli_tokens(args, parser)
    on_changed = refreshed_token_saver(token_file) if token_file is not None else None
    client = JikeClient(tokens, on_tokens_changed=on_changed)
    try:
        result = _DISPATCH[args.command](client, args, parser)
        if args.compact:
            result = compact_response(args.command, result)
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
        print()
    except (requests.RequestException, OSError, ValueError) as exc:
        print(json.dumps({"error": format_cli_error(exc)}), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print(json.dumps({"error": "interrupted"}), file=sys.stderr)
        sys.exit(130)

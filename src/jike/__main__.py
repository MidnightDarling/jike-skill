"""Unified CLI dispatcher for `jike` / `python -m jike`."""

import sys

USAGE = (
    "Usage: jike [--token-file PATH] [--compact] <command> [options]\n"
    "\n"
    "Commands:\n"
    "  auth             QR login; print JSON or save 0600 file via --out\n"
    "  feed             Following feed\n"
    "  get-post         Fetch a single post by ID\n"
    "  post             Create a post\n"
    "  delete-post      Delete a post\n"
    "  comment          Comment on a post or repost\n"
    "  delete-comment   Delete a comment\n"
    "  search           Search content\n"
    "  profile          User profile (omit --username for your own, and add --compact)\n"
    "  followers        List a user's followers\n"
    "  following        List accounts a user follows\n"
    "  user-posts       List a user's posts\n"
    "  notifications    Unread + notification list\n"
    "  export           Export a user's post history to Markdown\n"
    "\n"
    "Run 'jike <command> --help' for command-specific options."
)

_LEADING_AUTH_FLAGS = {"--token-file", "--access-token", "--refresh-token"}


def _split_leading_auth(argv: list[str]) -> tuple[list[str], list[str]]:
    """Extract leading auth flags before a subcommand so `jike --token-file f export ...` works."""
    leading: list[str] = []
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg in _LEADING_AUTH_FLAGS and idx + 1 < len(argv):
            leading.extend([arg, argv[idx + 1]])
            idx += 2
            continue
        if any(arg.startswith(flag + "=") for flag in _LEADING_AUTH_FLAGS):
            leading.append(arg)
            idx += 1
            continue
        break
    return leading, argv[idx:]


def main() -> None:
    raw = sys.argv[1:]
    if not raw:
        print(USAGE, file=sys.stderr)
        sys.exit(1)

    if raw[0] in ("-h", "--help"):
        print(USAGE)
        return

    leading_auth, rest = _split_leading_auth(raw)
    if rest and rest[0] == "auth":
        if leading_auth:
            print(
                "error: 'jike auth' does not accept leading --token-file/--access-token/--refresh-token flags; "
                "use 'jike auth --out PATH' to save login tokens.",
                file=sys.stderr,
            )
            sys.exit(2)
        from .auth import main as auth_main

        auth_main(rest[1:])
        return

    if rest and rest[0] == "export":
        from .export import main as export_main

        export_main([*leading_auth, *rest[1:]])
        return

    from .client_cli import main as client_main

    client_main(raw)


if __name__ == "__main__":
    main()

"""Shared types, credential selection, atomic umask-aware file I/O, and CLI helpers."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from threading import Lock
from typing import Any, Callable, Optional, TypedDict, Union

import requests

API_BASE = "https://api.ruguoapp.com"
REQUEST_TIMEOUT_SEC = 15

DEFAULT_HEADERS = {
    "Origin": "https://web.okjike.com",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 "
        "Mobile/15E148 Safari/604.1"
    ),
    "Accept": "application/json, text/plain, */*",
    "DNT": "1",
}
IMAGE_HOST_SUFFIXES = ("okjike.com", "ruguoapp.com", "jellow.site")
PathLike = Union[str, os.PathLike[str]]
_UMASK_LOCK = Lock()


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str

    def to_dict(self) -> dict[str, str]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
        }


class JikeResponse(TypedDict, total=False):
    success: bool
    data: Any
    user: dict[str, Any]
    loadMoreKey: Any
    error: str


def host_matches(hostname: str, suffixes: tuple[str, ...]) -> bool:
    host = hostname.lower().strip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


def warn_process_visible_tokens(argv: list[str]) -> None:
    if any(
        arg == "--access-token"
        or arg.startswith("--access-token=")
        or arg == "--refresh-token"
        or arg.startswith("--refresh-token=")
        for arg in argv
    ):
        print(
            "[!] Token flags may be visible to other local users; prefer --token-file or env vars.",
            file=sys.stderr,
        )


def use_utf8_stdout() -> None:
    """Keep the documented UTF-8 output on Windows, where Python writes pipes in the ANSI code page."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="backslashreplace")


def current_umask() -> int:
    if os.name != "posix":
        return 0
    with _UMASK_LOCK:
        mask = os.umask(0o077)
        os.umask(mask)
    return mask


def resolve_target_mode(path: Path, explicit_mode: Optional[int] = None) -> Optional[int]:
    if os.name != "posix":
        return None
    if explicit_mode is not None:
        return explicit_mode
    # A replacement must respect both the original file and this run's umask.
    mode = 0o666 & ~current_umask()
    if path.exists():
        mode &= stat.S_IMODE(path.stat().st_mode)
    return mode


def safe_temp_prefix(name: str, max_bytes: int = 180) -> str:
    encoded = name.encode("utf-8")
    if len(encoded) > max_bytes:
        name = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return f".{name}."


def atomic_write_text(
    path: PathLike,
    content: str,
    mode: Optional[int] = None,
) -> None:
    target = Path(path)
    if target.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {target}")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    target_mode = resolve_target_mode(target, explicit_mode=mode)
    tmp = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        errors="backslashreplace",  # half an emoji becomes \ud83d, which JSON reads back unchanged
        dir=parent,
        prefix=safe_temp_prefix(target.name),
        suffix=".tmp",
        delete=False,
    )
    tmp_path = Path(tmp.name)
    try:
        if target_mode is not None:
            os.chmod(tmp_path, target_mode)
        with tmp:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def save_token_file(path: PathLike, tokens: TokenPair) -> None:
    payload = json.dumps(tokens.to_dict(), indent=2) + "\n"
    atomic_write_text(Path(path), payload, mode=0o600)


def refreshed_token_saver(path: PathLike) -> Callable[[TokenPair], None]:
    """Callback that stores a refreshed login. A failed save must not fail the request behind it."""

    def save(tokens: TokenPair) -> None:
        try:
            save_token_file(path, tokens)
        except (OSError, ValueError) as exc:
            print(
                f"[!] The refreshed login could not be saved to {path} ({exc.__class__.__name__}). "
                f'Make its folder writable. If later commands are refused, run: jike auth --out "{path}"',
                file=sys.stderr,
            )

    return save


def token_file_path(raw: str) -> Path:
    """Paths are literal, except that a leading ``~/`` is the home folder even when it was quoted."""
    in_home = raw.startswith("~/") or (os.name == "nt" and raw.startswith("~\\"))
    return Path(raw).expanduser() if in_home else Path(raw)


def load_token_file(path: PathLike) -> TokenPair:
    target = Path(path)
    if target.is_symlink():
        raise ValueError(f"Refusing to read token file through symlink: {target}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read token file {target}: {exc.__class__.__name__}") from exc
    if not isinstance(data, dict):
        raise ValueError("Token file must contain a JSON object")
    raw_access = data.get("access_token") if "access_token" in data else data.get("x-jike-access-token")
    raw_refresh = data.get("refresh_token") if "refresh_token" in data else data.get("x-jike-refresh-token")
    access = raw_access.strip() if isinstance(raw_access, str) else ""
    refresh = raw_refresh.strip() if isinstance(raw_refresh, str) else ""
    if not access or not refresh:
        raise ValueError("Token file must contain non-empty access_token and refresh_token")
    return TokenPair(access_token=access, refresh_token=refresh)


def add_auth_arguments(parser: argparse.ArgumentParser) -> None:
    # Defaults stay None so explicit CLI flags are always distinguishable from environment variables.
    parser.add_argument(
        "--token-file",
        default=None,
        help="Path to 0600 JSON token file (or set JIKE_TOKEN_FILE); updated automatically on 401 refresh.",
    )
    parser.add_argument(
        "--access-token",
        default=None,
        help="Access token (must be paired with --refresh-token, or set JIKE_ACCESS_TOKEN + JIKE_REFRESH_TOKEN).",
    )
    parser.add_argument(
        "--refresh-token",
        default=None,
        help="Refresh token (must be paired with --access-token, or set JIKE_ACCESS_TOKEN + JIKE_REFRESH_TOKEN).",
    )


def _clean_opt(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or ""


def resolve_cli_tokens(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> tuple[TokenPair, Optional[Path]]:
    """Select credentials atomically from a single source (never mixing accounts)."""
    cached = getattr(args, "_resolved_auth", None)
    if cached is not None:
        return cached

    # Paths must match the literal filename used by auth --out, including spaces.
    cli_file = args.token_file
    cli_acc = _clean_opt(getattr(args, "access_token", None))
    cli_ref = _clean_opt(getattr(args, "refresh_token", None))

    has_cli_file = cli_file is not None
    has_cli_pair_any = cli_acc is not None or cli_ref is not None

    if has_cli_file and has_cli_pair_any:
        parser.error("conflicting credential flags: do not combine --token-file with --access-token/--refresh-token")

    if has_cli_file:
        if not cli_file:
            parser.error("--token-file path must not be empty")
        token_path = token_file_path(cli_file)
        try:
            tokens = load_token_file(token_path)
        except ValueError as exc:
            parser.error(str(exc))
        args.access_token = tokens.access_token
        args.refresh_token = tokens.refresh_token
        resolved = (tokens, token_path)
        args._resolved_auth = resolved
        return resolved

    if has_cli_pair_any:
        if not cli_acc or not cli_ref:
            parser.error("both --access-token and --refresh-token must be provided and non-empty")
        tokens = TokenPair(access_token=cli_acc, refresh_token=cli_ref)
        args.access_token = cli_acc
        args.refresh_token = cli_ref
        resolved = (tokens, None)
        args._resolved_auth = resolved
        return resolved

    # Fall back to environment sources (also all-or-nothing, never mixed)
    env_file = os.getenv("JIKE_TOKEN_FILE")
    env_acc = (os.getenv("JIKE_ACCESS_TOKEN") or "").strip()
    env_ref = (os.getenv("JIKE_REFRESH_TOKEN") or "").strip()

    if env_file and (env_acc or env_ref):
        parser.error(
            "conflicting environment credentials: set either JIKE_TOKEN_FILE or "
            "JIKE_ACCESS_TOKEN + JIKE_REFRESH_TOKEN, not both"
        )

    if env_file:
        token_path = token_file_path(env_file)
        try:
            tokens = load_token_file(token_path)
        except ValueError as exc:
            parser.error(str(exc))
        args.access_token = tokens.access_token
        args.refresh_token = tokens.refresh_token
        resolved = (tokens, token_path)
        args._resolved_auth = resolved
        return resolved

    if env_acc or env_ref:
        if not env_acc or not env_ref:
            parser.error("incomplete environment credentials: set both JIKE_ACCESS_TOKEN and JIKE_REFRESH_TOKEN")
        tokens = TokenPair(access_token=env_acc, refresh_token=env_ref)
        args.access_token = env_acc
        args.refresh_token = env_ref
        resolved = (tokens, None)
        args._resolved_auth = resolved
        return resolved

    parser.error(
        "missing credentials: provide --token-file, or --access-token + --refresh-token "
        "(or set JIKE_TOKEN_FILE / JIKE_ACCESS_TOKEN + JIKE_REFRESH_TOKEN)"
    )


# The part of an unknown option that may be shown. Whatever follows the name can be a token.
_OPTION_NAME = re.compile(r"--[a-z][a-z_-]{0,30}(?![\w-])")


class SafeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser with allow_abbrev disabled, atomic auth validation, and redacted errors."""

    def __init__(self, *args: Any, require_auth: bool = False, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        self._require_auth = require_auth
        super().__init__(*args, **kwargs)

    def parse_args(self, args: Any = None, namespace: Any = None) -> argparse.Namespace:
        ns, extra = self.parse_known_args(args, namespace)
        if extra:
            # Values stay out of the message: a misplaced --access-token would print the token.
            names = [found[0] for arg in extra if (found := _OPTION_NAME.match(arg))]
            self.error(f"unrecognized arguments: {' '.join(names) or '(value hidden)'}")
        if self._require_auth:
            resolve_cli_tokens(ns, self)
        return ns

    def error(self, message: str) -> None:
        if "invalid choice:" in message and len(message) > 96:
            message = "invalid command choice (input redacted)"
        super().error(message)


def format_cli_error(exc: Exception) -> str:
    if isinstance(exc, requests.RequestException):
        response = getattr(exc, "response", None)
        if response is not None:
            return f"{exc.__class__.__name__}: HTTP {response.status_code}"
        return exc.__class__.__name__
    msg = str(exc).strip()
    return f"{exc.__class__.__name__}: {msg}" if msg else exc.__class__.__name__

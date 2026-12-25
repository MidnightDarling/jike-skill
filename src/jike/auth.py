"""Jike QR scan-to-login authentication."""

import base64
from dataclasses import dataclass
import html
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
import threading
import time
from typing import Optional
import urllib.parse
import zlib

import requests

from .types import (
    API_BASE,
    DEFAULT_HEADERS,
    REQUEST_TIMEOUT_SEC,
    SafeArgumentParser,
    TokenPair,
    save_token_file,
    token_file_path,
)

POLL_INTERVAL_SEC, POLL_TIMEOUT_SEC, POLL_REQUEST_TIMEOUT_SEC, SERVER_ERROR_LIMIT = 1, 180, 60, 3
QR_VERSION, QR_BOX_SIZE, QR_BORDER = 1, 10, 2
_HTML_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Jike Login QR</title>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;display:flex;flex-direction:column;align-items:center;padding:32px;background:#fafafa;color:#222}}img{{width:320px;height:320px;image-rendering:pixelated;border:1px solid #eee}}p{{margin:12px 0;font-size:14px;color:#666}}code{{background:#eee;padding:2px 6px;border-radius:3px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}}</style>
</head><body><h2>Scan with Jike app</h2>
<img alt="Jike login QR" src="data:image/png;base64,{png_b64}">
<p>Session: <code>{caption}</code></p>
<p>This page is only valid until the auth flow completes.</p></body></html>
"""


@dataclass(frozen=True)
class QRRender:
    html_path: Optional[Path]
    ascii_printed: bool

    @property
    def any_visible(self) -> bool:
        return self.html_path is not None or self.ascii_printed


def _post(
    path: str,
    headers: Optional[dict] = None,
    session: Optional[requests.Session] = None,
    **kwargs,
) -> requests.Response:
    merged = {**DEFAULT_HEADERS, "Content-Type": "application/json"}
    if headers:
        merged.update(headers)
    poster = session.post if session is not None else requests.post
    return poster(f"{API_BASE}{path}", headers=merged, timeout=REQUEST_TIMEOUT_SEC, **kwargs)


def _get(path: str, timeout: float = REQUEST_TIMEOUT_SEC) -> requests.Response:
    return requests.get(f"{API_BASE}{path}", headers=DEFAULT_HEADERS, timeout=timeout)


def create_session() -> str:
    resp = _post("/sessions.create")
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or not isinstance(data.get("uuid"), str) or not data["uuid"]:
        raise ValueError("Invalid session creation payload")
    return data["uuid"]


def build_qr_payload(uuid: str) -> str:
    scan_url = f"https://www.okjike.com/account/scan?uuid={uuid}"
    return (
        "jike://page.jk/web?url="
        + urllib.parse.quote(scan_url, safe="")
        + "&displayHeader=false&displayFooter=false"
    )


def _build_qr(data: str):
    import qrcode

    qr = qrcode.QRCode(version=QR_VERSION, box_size=QR_BOX_SIZE, border=QR_BORDER)
    qr.add_data(data)
    qr.make(fit=True)
    return qr


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _matrix_to_png_bytes(matrix: list[list[bool]], box_size: int = QR_BOX_SIZE) -> bytes:
    """Pure-stdlib 8-bit grayscale PNG encoder for QR boolean matrices (Pillow-free fallback)."""
    if not matrix or not matrix[0]:
        raise ValueError("empty QR matrix")
    scale = max(1, int(box_size))
    height = len(matrix) * scale
    width = len(matrix[0]) * scale
    rows = bytearray()
    for row in matrix:
        scaled_line = b"\x00" + b"".join((b"\x00" if cell else b"\xff") * scale for cell in row)
        rows.extend(scaled_line * scale)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _qr_to_png_base64(qr) -> str:
    png: Optional[bytes] = None
    try:
        buf = BytesIO()
        qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
        png = buf.getvalue()
    except (ImportError, TypeError, AttributeError):
        png = _matrix_to_png_bytes(qr.get_matrix(), box_size=QR_BOX_SIZE)
    if not png or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("QR image renderer did not produce PNG bytes")
    return base64.b64encode(png).decode("ascii")


def _write_qr_html(png_b64: str, caption: str = "") -> Path:
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="jike_qr_", suffix=".html", delete=False)
    path = Path(f.name)
    try:
        with f:
            f.write(_HTML_TEMPLATE.format(png_b64=png_b64, caption=html.escape(caption)))
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


def render_qr(data: str, caption: str = "") -> QRRender:
    try:
        qr = _build_qr(data)
    except ImportError:
        return QRRender(html_path=None, ascii_printed=False)
    html_path: Optional[Path] = None
    try:
        html_path = _write_qr_html(_qr_to_png_base64(qr), caption=caption)
    except (ImportError, OSError, TypeError, ValueError, RuntimeError) as exc:
        print(f"[!] QR HTML generation skipped: {exc}", file=sys.stderr)
    ascii_printed = False
    try:
        qr.print_ascii(out=sys.stderr)
        ascii_printed = True
    except (OSError, UnicodeEncodeError) as exc:
        print(f"[!] QR ASCII rendering skipped: {exc}", file=sys.stderr)
    return QRRender(html_path=html_path, ascii_printed=ascii_printed)


def _clean_token_val(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _extract_tokens(
    resp: requests.Response,
    fallback: Optional[TokenPair] = None,
) -> Optional[TokenPair]:
    body: dict = {}
    try:
        data = resp.json()
        body = data if isinstance(data, dict) else {}
    except (ValueError, AttributeError):
        pass
    access = (
        _clean_token_val(body.get("x-jike-access-token"))
        or _clean_token_val(body.get("access_token"))
        or _clean_token_val(resp.headers.get("x-jike-access-token"))
        or (_clean_token_val(fallback.access_token) if fallback else None)
    )
    refresh = (
        _clean_token_val(body.get("x-jike-refresh-token"))
        or _clean_token_val(body.get("refresh_token"))
        or _clean_token_val(resp.headers.get("x-jike-refresh-token"))
        or (_clean_token_val(fallback.refresh_token) if fallback else None)
    )
    return TokenPair(access_token=access, refresh_token=refresh) if access and refresh else None


def poll_confirmation(uuid: str) -> Optional[TokenPair]:
    attempts = max(1, POLL_TIMEOUT_SEC // POLL_INTERVAL_SEC)
    deadline, server_errors = time.monotonic() + POLL_TIMEOUT_SEC, 0
    path = "/sessions.wait_for_confirmation?uuid=" + urllib.parse.quote(uuid, safe="")
    for _ in range(attempts):
        if time.monotonic() >= deadline:
            break
        remaining = max(0.1, deadline - time.monotonic())
        try:
            resp = _get(path, timeout=min(POLL_REQUEST_TIMEOUT_SEC, remaining))
        except requests.RequestException:
            resp = None
        if resp is not None:
            server_errors = server_errors + 1 if resp.status_code >= 500 else 0
            if server_errors >= SERVER_ERROR_LIMIT:
                return None
            if resp.status_code in {403, 404, 410}:
                return None
            if resp.status_code == 200:
                return _extract_tokens(resp)
        sleep_for = min(POLL_INTERVAL_SEC, max(0, deadline - time.monotonic()))
        if sleep_for:
            time.sleep(sleep_for)
    return None


def refresh_tokens(
    token_pair: TokenPair,
    session: Optional[requests.Session] = None,
) -> TokenPair:
    resp = _post(
        "/app_auth_tokens.refresh",
        headers={"x-jike-refresh-token": token_pair.refresh_token},
        session=session,
        json={},
    )
    resp.raise_for_status()
    refreshed = _extract_tokens(resp, fallback=token_pair)
    return refreshed if refreshed is not None else token_pair


def _cleanup_qr_html(path: Optional[Path]) -> None:
    try:
        if path is not None:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def authenticate() -> TokenPair:
    try:
        uuid = create_session()
    except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
        print(f"[!] Could not create auth session: {exc.__class__.__name__}", file=sys.stderr)
        sys.exit(1)
    print(f"[+] Session: {uuid}", file=sys.stderr)
    qr_payload = build_qr_payload(uuid)
    rendered = render_qr(qr_payload, caption=uuid)
    if rendered.html_path is not None:
        print(f"[+] QR HTML (open in browser): {rendered.html_path.as_uri()}", file=sys.stderr)
    if not rendered.any_visible:
        print("[*] Install 'jike-skill[qr]' for QR rendering, or scan manually:", file=sys.stderr)
        print(f"    {qr_payload}", file=sys.stderr)
    print("[*] Waiting for scan...", file=sys.stderr)

    prev_sigterm = None
    in_main_thread = threading.current_thread() is threading.main_thread()
    if rendered.html_path is not None and in_main_thread and hasattr(signal, "SIGTERM"):
        def _on_sigterm(signum: int, _frame: object) -> None:
            _cleanup_qr_html(rendered.html_path)
            raise SystemExit(128 + signum)

        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _on_sigterm)

    try:
        tokens = poll_confirmation(uuid)
    finally:
        _cleanup_qr_html(rendered.html_path)
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)

    if not tokens:
        print("[!] Timeout or invalid confirmation response", file=sys.stderr)
        sys.exit(1)
    print("[+] Scan confirmed, refreshing tokens...", file=sys.stderr)
    try:
        tokens = refresh_tokens(tokens)
    except requests.RequestException as exc:
        print(f"[!] Token refresh failed: {exc.__class__.__name__}", file=sys.stderr)
        sys.exit(1)
    print("[+] Ready", file=sys.stderr)
    return tokens


def _write_token_file(path: Path, tokens: TokenPair) -> None:
    save_token_file(path, tokens)


def _check_login_folder(folder: Path) -> None:
    """Fail before the scan, not after it, when the login could not be kept."""
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=folder):
        pass


def main(argv: Optional[list[str]] = None) -> None:
    parser = SafeArgumentParser(description="Authenticate with Jike by QR scan")
    parser.add_argument("--out", default=None, help="Write token JSON atomically (0600 on POSIX)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    out_target: Optional[Path] = None
    if args.out is not None:
        if not args.out:
            parser.error("--out path must not be empty")
        out_target = token_file_path(args.out)
        if out_target.is_symlink():
            parser.error(f"Refusing to write through symlink: {out_target}")
        if out_target.exists() and out_target.is_dir():
            parser.error(f"--out path is a directory: {out_target}")
        try:
            _check_login_folder(out_target.parent)
        except OSError as exc:
            parser.error(f"Cannot save a login in {out_target.parent}: {exc.__class__.__name__}")
    try:
        tokens = authenticate()
        if out_target is not None:
            _write_token_file(out_target, tokens)
            mode_note = " with mode 0600" if os.name == "posix" else ""
            print(f"[+] Tokens written to {out_target}{mode_note}", file=sys.stderr)
            return
    except KeyboardInterrupt:
        print("\n[!] Authentication interrupted", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError) as exc:
        print(f"[!] Failed to write token file: {exc}", file=sys.stderr)
        sys.exit(1)
    json.dump(tokens.to_dict(), sys.stdout, indent=2)
    print()

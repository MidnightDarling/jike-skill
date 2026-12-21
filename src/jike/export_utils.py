"""Markdown, URL, and image download helpers for Jike exports."""

from datetime import datetime
import hashlib
import html
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Iterator, Optional
from unicodedata import normalize
from urllib.parse import quote, urljoin, urlparse

import requests
import urllib3

from .types import IMAGE_HOST_SUFFIXES, atomic_write_text, host_matches, resolve_target_mode, safe_temp_prefix

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_REDIRECTS = 3
IMAGE_DOWNLOAD_DEADLINE_SEC = 60.0
MAX_SAFE_STEM_BYTES = 160
CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif"}
IMAGE_TYPES = set(CONTENT_TYPE_EXTENSIONS)
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def validate_username(username: str) -> str:
    if (
        not isinstance(username, str)
        or not username
        or not username.strip()
        or username in {".", ".."}
        or "/" in username
        or "\\" in username
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in username)
    ):
        raise ValueError("username must be non-empty and free of path separators or control characters")
    return username


def safe_filename_stem(username: str) -> str:
    """Escape characters that would lose their identity on case-insensitive or NFD volumes."""
    valid = validate_username(username)
    parts: list[str] = []
    for idx, ch in enumerate(valid):
        if (
            (ch.isalpha() and ch.casefold() == ch and normalize("NFC", ch) == ch)
            or ch.isdigit()
            or ch == "_"
            or (ch == "-" and idx > 0)
        ):
            parts.append(ch)
        else:
            parts.extend(f"%{byte:02X}" for byte in ch.encode("utf-8"))
    stem = "".join(parts)
    raw = stem.encode("utf-8")
    if len(raw) <= MAX_SAFE_STEM_BYTES:
        return stem
    digest = hashlib.sha256(valid.encode("utf-8")).hexdigest()[:16]
    prefix = raw[: MAX_SAFE_STEM_BYTES - 17].decode("utf-8", errors="ignore")
    return f"{prefix}~{digest}"


def json_path_for(output_path: str, username: str) -> Path:
    if output_path == "-":
        return Path(f"{safe_filename_stem(username)}_jike_export.json")
    path = Path(output_path)
    if path.suffix.lower() in {".md", ".markdown"} and path.stem and not path.stem.startswith("."):
        return path.with_suffix(".json")
    return path.with_name(path.name + ".json")


def clean(value: object) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in text)


def md_text(value: object) -> str:
    escaped = html.escape(clean(value), quote=False)
    for ch in ("\\", "|", "[", "]", "`"):
        escaped = escaped.replace(ch, "\\" + ch)
    return escaped


def md_inline(value: object) -> str:
    single_line = " ".join(clean(value).split())
    escaped = html.escape(single_line, quote=False)
    for ch in ("\\", "|", "[", "]", "(", ")", "`", "#"):
        escaped = escaped.replace(ch, "\\" + ch)
    return escaped


def md_label(value: object) -> str:
    text = html.escape(clean(value).replace("\n", " "), quote=False)
    for char in "\\[]()`":
        text = text.replace(char, "\\" + char)
    return text


def safe_url(url: object) -> Optional[str]:
    text = clean(url).strip()
    if not text or "\\" in text or any(ch.isspace() for ch in text):
        return None
    try:
        parsed = urlparse(text)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return text


def md_url(url: str) -> str:
    return (
        url.replace("\\", "%5C")
        .replace(" ", "%20")
        .replace("(", "%28")
        .replace(")", "%29")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )


def md_local_path(local_path: str) -> str:
    if len(local_path) >= 2 and local_path[1] == ":" and local_path[0].isalpha():
        return local_path[:2] + quote(local_path[2:], safe="/")
    return quote(local_path, safe="/")


def _image_host_suffixes() -> tuple[str, ...]:
    configured = os.getenv("JIKE_EXPORT_IMAGE_HOSTS", "")
    extra = tuple(host.strip().lower().strip(".") for host in configured.split(",") if host.strip())
    return IMAGE_HOST_SUFFIXES + extra


def _canonical_trusted_image_url(url: object) -> Optional[str]:
    safe = safe_url(url)
    if not safe:
        return None
    try:
        prep = requests.Request("GET", safe).prepare()
        canonical = prep.url
        if not canonical or "\\" in canonical:
            return None
        parsed_safe = urlparse(safe)
        parsed_canon = urlparse(canonical)
        u3 = urllib3.util.parse_url(canonical)
        safe_port = parsed_safe.port
        canon_port = parsed_canon.port
    except (ValueError, requests.RequestException, urllib3.exceptions.LocationValueError):
        return None
    if (
        parsed_safe.scheme != "https"
        or parsed_canon.scheme != "https"
        or u3.scheme != "https"
        or safe_port not in (None, 443)
        or canon_port not in (None, 443)
        or u3.port not in (None, 443)
        or parsed_canon.username is not None
        or parsed_canon.password is not None
        or u3.auth is not None
    ):
        return None
    safe_host = (parsed_safe.hostname or "").lower()
    canon_host = (parsed_canon.hostname or "").lower()
    u3_host = (u3.host or "").lower()
    if not canon_host or safe_host != canon_host or u3_host != canon_host:
        return None
    if not all(ch.isascii() and (ch.isalnum() or ch in ".-") for ch in canon_host):
        return None
    return canonical if host_matches(canon_host, _image_host_suffixes()) else None


def is_trusted_image_url(url: object) -> bool:
    return _canonical_trusted_image_url(url) is not None


def extract_pictures(post: dict) -> list[str]:
    urls = []
    for pic in post.get("pictures", []) or []:
        if not isinstance(pic, dict):
            continue
        url = safe_url(pic.get("picUrl") or pic.get("middlePicUrl") or pic.get("thumbnailUrl") or "")
        if url:
            urls.append(url)
    return urls


def extract_link(post: dict) -> Optional[dict]:
    link = post.get("linkInfo")
    if not isinstance(link, dict) or not link:
        return None
    url = safe_url(link.get("linkUrl", ""))
    return {"title": link.get("title", "") or url, "url": url} if url else None


def _relative(path: Path, output_dir: Path) -> str:
    abs_path = path.resolve(strict=False)
    abs_base = output_dir.resolve(strict=False)
    try:
        return Path(os.path.relpath(abs_path, abs_base)).as_posix()
    except ValueError:
        return abs_path.as_posix()


def _download_warning(post_index: int, image_key: str, exc: Exception) -> None:
    print(f"  Warning: skipped image {post_index}/{image_key}: {exc.__class__.__name__}", file=sys.stderr)


def ensure_safe_images_dir(images_dir: Path, output_dir: Optional[Path] = None) -> None:
    stop_roots: set[Path] = set()
    for root in (output_dir, Path.cwd()):
        if root is not None:
            stop_roots.add(root)
            stop_roots.add(root.resolve())
    cur = images_dir if images_dir.is_absolute() else (Path.cwd() / images_dir)
    # Stop before OS root-level symlinks (e.g. macOS /tmp -> /private/tmp, /var -> /private/var)
    while cur != cur.parent and cur.parent != Path(cur.anchor) and cur not in stop_roots:
        if cur.is_symlink():
            raise ValueError("images directory path must not traverse symlinks")
        cur = cur.parent
    images_dir.mkdir(parents=True, exist_ok=True)
    if images_dir.is_symlink():
        raise ValueError("images directory must not be a symlink")


def _find_cached_image(images_dir: Path, stem: str, raw_ext: str) -> Optional[Path]:
    exts = (raw_ext,) if raw_ext else tuple(sorted(IMAGE_EXTENSIONS))
    for ext in exts:
        candidate = images_dir / f"{stem}{ext}"
        if candidate.exists() and not candidate.is_symlink():
            return candidate
    return None


def _set_raw_socket_timeout(raw: object, timeout_sec: float) -> None:
    fp = getattr(raw, "_fp", None)
    raw_sock = getattr(getattr(fp, "fp", None), "raw", None)
    sock = getattr(raw_sock, "_sock", None)
    if sock is not None and hasattr(sock, "settimeout"):
        sock.settimeout(max(0.001, timeout_sec))


def _iter_response_chunks(
    resp: requests.Response,
    deadline: float,
    cancel_event: threading.Event,
) -> Iterator[bytes]:
    raw = getattr(resp, "raw", None) if isinstance(resp, requests.Response) else None
    read1 = getattr(raw, "read1", None)
    if callable(read1):
        while True:
            remaining = deadline - time.monotonic()
            if cancel_event.is_set() or remaining <= 0:
                raise requests.Timeout("image transfer deadline exceeded")
            _set_raw_socket_timeout(raw, min(30.0, remaining))
            try:
                chunk = read1(65536, decode_content=True)
            except (TimeoutError, urllib3.exceptions.ReadTimeoutError, urllib3.exceptions.TimeoutError) as exc:
                raise requests.Timeout("image transfer deadline exceeded") from exc
            except urllib3.exceptions.HTTPError as exc:
                raise requests.ConnectionError(str(exc)) from exc
            if not chunk:
                break
            if cancel_event.is_set() or time.monotonic() > deadline:
                raise requests.Timeout("image transfer deadline exceeded")
            yield chunk
        return

    for chunk in resp.iter_content(chunk_size=65536):
        if cancel_event.is_set() or time.monotonic() > deadline:
            raise requests.Timeout("image transfer deadline exceeded")
        if chunk:
            yield chunk


def _fetch_image_payload(
    initial_url: str,
    raw_ext: str,
    deadline: float,
    cancel_event: threading.Event,
) -> tuple[str, bytes]:
    current_url = initial_url
    for hop in range(MAX_IMAGE_REDIRECTS + 1):
        remaining = deadline - time.monotonic()
        if cancel_event.is_set() or remaining <= 0:
            raise requests.Timeout("image transfer deadline exceeded")
        hop_timeout = min(30.0, remaining)
        with requests.get(current_url, timeout=hop_timeout, stream=True, allow_redirects=False) as resp:
            if isinstance(resp.status_code, int) and resp.status_code in _REDIRECT_STATUSES:
                if hop >= MAX_IMAGE_REDIRECTS:
                    raise ValueError("too many image redirects")
                location = resp.headers.get("Location", "")
                next_url = _canonical_trusted_image_url(urljoin(current_url, location))
                if not next_url:
                    raise ValueError("redirect to untrusted image host")
                current_url = next_url
                continue

            resp.raise_for_status()
            ctype = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if ctype not in IMAGE_TYPES:
                raise ValueError("unexpected image content type")
            try:
                size = int(resp.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid image content length") from exc
            if size < 0 or size > MAX_IMAGE_BYTES:
                raise ValueError("image exceeds max size")

            ext = raw_ext or CONTENT_TYPE_EXTENSIONS[ctype]
            buf = bytearray()
            for chunk in _iter_response_chunks(resp, deadline, cancel_event):
                buf.extend(chunk)
                if len(buf) > MAX_IMAGE_BYTES:
                    raise ValueError("image exceeds max size")
            if cancel_event.is_set() or time.monotonic() > deadline:
                raise requests.Timeout("image transfer deadline exceeded")
            return ext, bytes(buf)
    raise ValueError("too many image redirects")


def _download_image_detailed(
    url: str,
    images_dir: Path,
    output_dir: Path,
    post_index: int,
    image_key: str,
) -> tuple[Optional[str], bool]:
    """Download image safely. Returns (local_relative_path, allow_remote_fallback)."""
    canonical = _canonical_trusted_image_url(url)
    if not canonical:
        return None, False
    parsed = urlparse(canonical)
    raw_ext = Path(parsed.path).suffix.lower()
    if raw_ext and raw_ext not in IMAGE_EXTENSIONS:
        return None, False
    stem = f"post_{post_index:04d}_{image_key}"
    try:
        ensure_safe_images_dir(images_dir, output_dir)
        cached = _find_cached_image(images_dir, stem, raw_ext)
        if cached is not None:
            return _relative(cached, output_dir), True

        deadline = time.monotonic() + IMAGE_DOWNLOAD_DEADLINE_SEC
        cancel_event = threading.Event()
        outcome: dict[str, object] = {}

        def _worker() -> None:
            try:
                outcome["result"] = _fetch_image_payload(canonical, raw_ext, deadline, cancel_event)
            except BaseException as exc:  # pragma: no cover - re-raised on caller thread
                outcome["error"] = exc

        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()
        worker.join(timeout=max(0.0, deadline - time.monotonic()))
        if worker.is_alive():
            cancel_event.set()
            raise requests.Timeout("image transfer deadline exceeded")
        if "error" in outcome:
            err = outcome["error"]
            assert isinstance(err, BaseException)  # nosec B101
            raise err
        ext, payload = outcome["result"]  # type: ignore[misc]

        filepath = images_dir / f"{stem}{ext}"
        if filepath.is_symlink():
            raise ValueError("refusing to overwrite symlinked image path")

        target_mode = resolve_target_mode(filepath, explicit_mode=None)
        tmp = tempfile.NamedTemporaryFile(
            mode="wb",
            dir=images_dir,
            prefix=safe_temp_prefix(filepath.name),
            suffix=".tmp",
            delete=False,
        )
        tmp_path = Path(tmp.name)
        try:
            if target_mode is not None:
                os.chmod(tmp_path, target_mode)
            with tmp:
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, filepath)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return _relative(filepath, output_dir), True
    except ValueError as exc:
        _download_warning(post_index, image_key, exc)
        return None, False
    except (OSError, requests.RequestException) as exc:
        _download_warning(post_index, image_key, exc)
        return None, True


def download_image(url: str, images_dir: Path, output_dir: Path, post_index: int, image_key: str) -> Optional[str]:
    result, _ = _download_image_detailed(url, images_dir, output_dir, post_index, image_key)
    return result


def format_timestamp(iso_str: object) -> str:
    try:
        return datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, AttributeError):
        return md_label(iso_str)


def image_line(
    url: str,
    images: bool,
    images_dir: Optional[Path],
    output_dir: Path,
    index: int,
    key: str,
) -> Optional[str]:
    safe = safe_url(url)
    if not safe:
        return None
    if not is_trusted_image_url(safe):
        return f"[External image]({md_url(safe)})"
    if images and images_dir is not None:
        local_src, allow_fallback = _download_image_detailed(safe, images_dir, output_dir, index, key)
        if local_src:
            return f"![img]({md_local_path(local_src)})"
        return f"![img]({md_url(safe)})" if allow_fallback else None
    return f"![img]({md_url(safe)})"


def _repost_author(repost: dict) -> str:
    user = repost.get("user") if isinstance(repost.get("user"), dict) else {}
    return user.get("screenName") or user.get("username") or "unknown"


def _url_hash8(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]


def post_to_markdown(
    post: dict,
    index: int,
    download_images: bool = False,
    images_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> str:
    output_dir = output_dir or Path.cwd()
    lines = [f"### {index}. {format_timestamp(post.get('createdAt', ''))}", ""]
    topic = (post.get("topic") or {}).get("content") if isinstance(post.get("topic"), dict) else None
    if topic:
        lines += [f"> Topic: **{md_label(topic)}**", ""]
    raw_target = post.get("target")
    target = raw_target if isinstance(raw_target, dict) and raw_target else None
    if target:
        prefix = "Repost" if post.get("type") == "REPOST" else "Quoted"
        lines += [f"*{prefix} from @{md_label(_repost_author(target))}*", ""]
    if post.get("content"):
        lines += [md_text(post.get("content")), ""]
    for i, url in enumerate(extract_pictures(post), 1):
        line = image_line(url, download_images, images_dir, output_dir, index, f"orig_{i}_{_url_hash8(url)}")
        if line:
            lines.append(line)
    link = extract_link(post)
    if link:
        lines += ["", f"[{md_label(link['title'])}]({md_url(link['url'])})"]
    if target:
        lines += ["", f"> **@{md_label(_repost_author(target))}**:"]
        target_content = clean(target.get("content"))
        if target_content:
            lines += ["> " + md_text(line) if line else ">" for line in target_content.split("\n")]
        for i, url in enumerate(extract_pictures(target), 1):
            line = image_line(url, download_images, images_dir, output_dir, index, f"repost_{i}_{_url_hash8(url)}")
            if line:
                lines.append("> " + line)
        r_link = extract_link(target)
        if r_link:
            lines.append(f"> [{md_label(r_link['title'])}]({md_url(r_link['url'])})")
    lines += ["", f"`ID: {md_label(post.get('id', ''))}`", "", "---", ""]
    return "\n".join(lines)


def atomic_write(path: Path, content: str) -> None:
    atomic_write_text(path, content, mode=None)


def export_to_markdown(
    posts: list[dict],
    user_info: dict,
    output_path: str,
    download_images: bool = False,
    images_dir: Optional[Path] = None,
) -> None:
    dict_posts = [p for p in posts if isinstance(p, dict)]
    sorted_posts = sorted(dict_posts, key=lambda p: str(p.get("createdAt") or ""))
    out_file = Path(output_path)
    output_dir = (
        Path.cwd()
        if output_path == "-"
        else (out_file if out_file.is_absolute() else (Path.cwd() / out_file)).parent
    )
    info = user_info if isinstance(user_info, dict) else {}
    lines = [
        f"# {md_inline(info.get('screenName', ''))} (@{md_label(info.get('username', ''))}) - Jike Posts Export",
        "",
        f"**Bio**: {md_inline(info.get('bio', ''))}",
        f"**Total posts**: {len(sorted_posts)}",
        f"**Exported at**: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %z')}",
        "",
        "---",
        "",
    ]
    lines += [post_to_markdown(p, i, download_images, images_dir, output_dir) for i, p in enumerate(sorted_posts, 1)]
    content = "\n".join(lines)
    if output_path == "-":
        sys.stdout.write(content)
    else:
        atomic_write(Path(output_path), content)
        print(f"Exported {len(sorted_posts)} posts to {output_path}", file=sys.stderr)

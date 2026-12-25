"""Escaping and formatting of untrusted post content for Markdown exports."""

from datetime import datetime
import html
import re
from urllib.parse import quote

# Control characters become spaces. A lone surrogate is half an emoji, which UTF-8 cannot encode.
_UNPRINTABLE = {code: " " for code in range(32) if chr(code) not in "\n\t"}
_UNPRINTABLE.update(dict.fromkeys(range(0xD800, 0xE000), "\ufffd"))

# Line starts that Markdown reads as structure: headings, `~~~` fences, heading underlines and
# rules, plus the `$$` math and `%%` comment blocks of VS Code and Obsidian. Left alone, one post
# can swallow every entry after it. From four spaces on a line is code, where a backslash would show.
_BLOCK_MARKER = re.compile(
    r"^( {0,3})(#{1,6}(?=[ \t]|$)|~{3,}|[$]{2,}|%{2,}|=+(?=[ \t]*$)|-+(?=[ \t]*$)"
    r"|([-*_])(?=(?:[ \t]*\3){2,}[ \t]*$))",
    re.MULTILINE,
)


def clean(value: object) -> str:
    text = "" if value is None else str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_UNPRINTABLE)


def md_text(value: object) -> str:
    escaped = html.escape(clean(value), quote=False)
    for ch in ("\\", "|", "[", "]", "`"):
        escaped = escaped.replace(ch, "\\" + ch)
    return _BLOCK_MARKER.sub(lambda found: found[1] + "".join("\\" + ch for ch in found[2]), escaped)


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


def format_timestamp(iso_str: object) -> str:
    """Local time with its UTC offset. Anything unreadable is printed as received."""
    try:
        moment = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    except (ValueError, OverflowError, OSError):
        return md_label(iso_str)

"""
Tests for Jike export hardening.
"""

import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from jike.export import _load_checkpoint, fetch_all_posts, fetch_user_profile
from jike.export_utils import (
    MAX_IMAGE_BYTES,
    atomic_write,
    download_image,
    export_to_markdown,
    image_line,
    json_path_for,
    post_to_markdown,
    safe_filename_stem,
    safe_url,
    validate_username,
)


def test_validate_username_rejects_path_traversal():
    with pytest.raises(ValueError):
        validate_username("../../etc/passwd")
    with pytest.raises(ValueError):
        validate_username("alice\nbob")


def test_validate_username_allows_unicode_and_dots():
    assert validate_username("alice.doe") == "alice.doe"
    assert validate_username("即刻小助手") == "即刻小助手"
    stems = {
        safe_filename_stem("day"),
        safe_filename_stem("day_"),
        safe_filename_stem("day.room"),
        safe_filename_stem("day_room"),
        safe_filename_stem("即刻小助手"),
    }
    assert len(stems) == 5


def test_json_path_preserves_non_markdown_suffixes():
    assert json_path_for("notes.md", "alice") == Path("notes.json")
    assert json_path_for("notes.md.backup", "alice") == Path("notes.md.backup.json")
    assert json_path_for(".posts", "alice") == Path(".posts.json")
    assert json_path_for("-", "alice.doe") != json_path_for("-", "alice_doe")


@patch("jike.export.requests.request")
def test_fetch_user_profile_quotes_username(mock_request):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b'{"user": {}}'
    mock_resp.json.return_value = {"user": {}}
    mock_request.return_value = mock_resp

    fetch_user_profile("alice&admin=true", "a", "r")

    url = mock_request.call_args[0][1]
    assert "username=alice%26admin%3Dtrue" in url


@patch("jike.export.time.sleep")
@patch("jike.export.requests.request")
def test_fetch_user_profile_retries_once_on_429(mock_request, mock_sleep):
    mock_429 = MagicMock()
    mock_429.status_code = 429
    mock_429.headers = {"Retry-After": "3"}
    mock_200 = MagicMock()
    mock_200.status_code = 200
    mock_200.content = b'{"user": {}}'
    mock_200.json.return_value = {"user": {}}
    mock_request.side_effect = [mock_429, mock_200]

    result, _, _ = fetch_user_profile("alice", "a", "r")

    assert result == {"user": {}}
    mock_sleep.assert_called_once_with(3.0)
    assert mock_request.call_count == 2


def test_post_to_markdown_escapes_html_and_filters_bad_links():
    post = {
        "id": "</sub><script>x</script>",
        "createdAt": "not-a-date<script>",
        "content": "<script>alert(1)</script>|pipe",
        "linkInfo": {"title": "bad", "linkUrl": "javascript:alert(1)"},
        "pictures": [{"picUrl": "data:text/html,evil"}],
    }

    markdown = post_to_markdown(post, 1)

    assert "<script>" not in markdown
    assert "&lt;script&gt;" in markdown
    assert "\\|pipe" in markdown
    assert "javascript:" not in markdown
    assert "data:text" not in markdown


def test_export_to_markdown_writes_atomically(tmp_path):
    output = tmp_path / "posts.txt"

    export_to_markdown([], {"screenName": "Alice", "username": "alice"}, str(output))

    assert output.exists()
    assert not (tmp_path / "posts.txt.partial").exists()
    assert "Jike Posts Export" in output.read_text(encoding="utf-8")


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_disallowed_extension(mock_get, tmp_path):
    result = download_image(
        "https://cdn.example.com/payload.svg",
        tmp_path / "images",
        tmp_path,
        1,
        "orig_1",
    )

    assert result is None
    mock_get.assert_not_called()


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_disallowed_host(mock_get, tmp_path):
    result = download_image(
        "https://evil.example.com/payload.png",
        tmp_path / "images",
        tmp_path,
        1,
        "orig_1",
    )

    assert result is None
    mock_get.assert_not_called()


@patch("jike.export_utils.requests.get")
def test_download_image_allows_jike_cdn_host(mock_get, tmp_path):
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mock_resp.headers = {"Content-Type": "image/png", "Content-Length": "3"}
    mock_resp.iter_content.return_value = [b"abc"]
    mock_resp.raise_for_status.return_value = None
    mock_get.return_value = mock_resp

    result = download_image(
        "https://cdn.ruguoapp.com/payload.png",
        tmp_path / "images",
        tmp_path,
        1,
        "orig_1",
    )

    assert result == "images/post_0001_orig_1.png"
    assert (tmp_path / result).read_bytes() == b"abc"


@patch("jike.export.fetch_user_posts")
def test_fetch_all_posts_writes_checkpoint(mock_fetch, tmp_path):
    checkpoint = tmp_path / "checkpoint.json"
    mock_fetch.side_effect = [
        ({"data": [{"id": "1"}], "loadMoreKey": {"lastId": "1"}}, "a", "r"),
        ({"data": [{"id": "2"}]}, "a", "r"),
    ]

    posts, _, _ = fetch_all_posts("alice", "a", "r", checkpoint_path=checkpoint)

    assert [post["id"] for post in posts] == ["1", "2"]
    saved = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert saved["username"] == "alice"
    assert saved["posts"] == posts
    assert saved["loadMoreKey"] is None


def test_safe_url_rejects_whitespace_and_newlines():
    assert safe_url("https://good.example.com/path") == "https://good.example.com/path"
    assert safe_url("https://ok.example.com/has space") is None
    assert safe_url("https://e.example.com/a\n[c](javascript:alert(1))") is None


def test_post_to_markdown_drops_url_with_embedded_newline():
    post = {
        "id": "1",
        "createdAt": "2026-01-01T00:00:00Z",
        "content": "body",
        "linkInfo": {"title": "t", "linkUrl": "https://e.example.com\n[c](javascript:alert(1))"},
    }
    markdown = post_to_markdown(post, 1)
    assert "javascript:" not in markdown
    assert "](https://e.example.com" not in markdown


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_oversize_content_length(mock_get, tmp_path):
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mock_resp.headers = {"Content-Type": "image/png", "Content-Length": str(MAX_IMAGE_BYTES + 1)}
    mock_resp.iter_content.return_value = [b"abc"]
    mock_resp.raise_for_status.return_value = None
    mock_get.return_value = mock_resp

    result = download_image("https://cdn.ruguoapp.com/big.png", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result is None
    assert not (tmp_path / "images" / "post_0001_orig_1.png").exists()


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_streamed_oversize(mock_get, tmp_path):
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    # No Content-Length header; oversize is only detectable while streaming.
    mock_resp.headers = {"Content-Type": "image/png"}
    mock_resp.iter_content.return_value = [b"x" * (MAX_IMAGE_BYTES + 1)]
    mock_resp.raise_for_status.return_value = None
    mock_get.return_value = mock_resp

    result = download_image("https://cdn.ruguoapp.com/big.png", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result is None
    assert not (tmp_path / "images" / "post_0001_orig_1.png").exists()


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_non_image_content_type(mock_get, tmp_path):
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mock_resp.headers = {"Content-Type": "text/html", "Content-Length": "3"}
    mock_resp.iter_content.return_value = [b"abc"]
    mock_resp.raise_for_status.return_value = None
    mock_get.return_value = mock_resp

    result = download_image("https://cdn.ruguoapp.com/evil.png", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result is None


@patch("jike.export.fetch_user_posts")
def test_fetch_all_posts_resumes_from_checkpoint(mock_fetch, tmp_path):
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps({"username": "alice", "posts": [{"id": "1"}], "loadMoreKey": {"lastId": "1"}}),
        encoding="utf-8",
    )
    mock_fetch.return_value = ({"data": [{"id": "2"}]}, "a", "r")

    posts, _, _ = fetch_all_posts("alice", "a", "r", checkpoint_path=checkpoint, resume=True)

    assert [post["id"] for post in posts] == ["1", "2"]
    assert mock_fetch.call_args.kwargs["load_more_key"] == {"lastId": "1"}


@patch("jike.export_utils.requests.get")
def test_download_image_blocks_ssrf_redirect_to_untrusted_host(mock_get, tmp_path):
    redirect_resp = MagicMock()
    redirect_resp.__enter__.return_value = redirect_resp
    redirect_resp.__exit__.return_value = None
    redirect_resp.status_code = 302
    redirect_resp.headers = {"Location": "http://169.254.169.254/latest/meta-data/"}
    mock_get.return_value = redirect_resp

    result = download_image("https://cdn.ruguoapp.com/img.png", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result is None
    assert mock_get.call_count == 1


@patch("jike.export_utils.requests.get")
def test_download_image_follows_trusted_cdn_redirect_and_extensionless_url(mock_get, tmp_path):
    redirect_resp = MagicMock()
    redirect_resp.__enter__.return_value = redirect_resp
    redirect_resp.__exit__.return_value = None
    redirect_resp.status_code = 302
    redirect_resp.headers = {"Location": "https://pic.okjike.com/FpQiniuHashWithoutExt"}

    final_resp = MagicMock()
    final_resp.__enter__.return_value = final_resp
    final_resp.__exit__.return_value = None
    final_resp.status_code = 200
    final_resp.headers = {"Content-Type": "image/webp", "Content-Length": "4"}
    final_resp.iter_content.return_value = [b"webp"]
    final_resp.raise_for_status.return_value = None

    mock_get.side_effect = [redirect_resp, final_resp]

    result = download_image("https://cdn.ruguoapp.com/FpStart", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result == "images/post_0001_orig_1.webp"
    assert (tmp_path / result).read_bytes() == b"webp"


@patch("jike.export_utils.requests.get")
def test_download_image_rejects_missing_content_type(mock_get, tmp_path):
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None
    mock_resp.status_code = 200
    mock_resp.headers = {"Content-Length": "3"}
    mock_resp.iter_content.return_value = [b"abc"]
    mock_resp.raise_for_status.return_value = None
    mock_get.return_value = mock_resp

    result = download_image("https://cdn.ruguoapp.com/noheader.png", tmp_path / "images", tmp_path, 1, "orig_1")

    assert result is None


@patch("jike.export_utils.requests.get", side_effect=requests.ConnectionError("timeout"))
def test_image_line_falls_back_to_trusted_url_on_network_error(mock_get, tmp_path):
    url = "https://cdn.ruguoapp.com/transient.jpg"
    line = image_line(url, True, tmp_path / "images", tmp_path, 1, "orig_1")
    assert line == f"![img]({url})"


def test_image_line_demotes_untrusted_host_to_external_link(tmp_path):
    url = "https://tracker.evil.example/pixel.png"
    line = image_line(url, False, None, tmp_path, 1, "orig_1")
    assert line == f"[External image]({url})"


def test_post_to_markdown_preserves_non_repost_target_and_blank_lines():
    post = {
        "id": "p1",
        "type": "ORIGINAL_POST",
        "createdAt": "2026-01-01T00:00:00Z",
        "content": "My thoughts",
        "target": {
            "user": {"screenName": "Bob"},
            "content": "Para 1\n\nPara 2",
        },
    }
    md = post_to_markdown(post, 1)
    assert "*Quoted from @Bob*" in md
    assert "> Para 1\n>\n> Para 2" in md


@patch("jike.export.fetch_user_posts")
def test_fetch_all_posts_aborts_on_non_advancing_cursor(mock_fetch):
    mock_fetch.side_effect = [
        ({"data": [{"id": "1"}], "loadMoreKey": {"lastId": "same"}}, "a", "r"),
        ({"data": [{"id": "1"}], "loadMoreKey": {"lastId": "same"}}, "a", "r"),
    ]
    with pytest.raises(ValueError, match="cursor did not advance"):
        fetch_all_posts("alice", "a", "r")


def test_load_checkpoint_rejects_non_dict_top_level(tmp_path):
    cp = tmp_path / "bad.json"
    cp.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid checkpoint format"):
        _load_checkpoint(cp, "alice")


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink test")
def test_atomic_write_creates_parents_and_rejects_symlink(tmp_path):
    nested = tmp_path / "a" / "b" / "out.md"
    atomic_write(nested, "hello")
    assert nested.read_text(encoding="utf-8") == "hello"

    victim = tmp_path / "victim.md"
    victim.write_text("safe", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(victim)
    with pytest.raises(ValueError, match="symlink"):
        atomic_write(link, "clobber")
    assert victim.read_text(encoding="utf-8") == "safe"


def test_markdown_escapes_inline_links_images_backticks_and_null_dates(tmp_path):
    posts = [
        {
            "id": "id`break",
            "createdAt": None,
            "content": "Click [evil](javascript:alert(1)) or ![px](https://evil.example/p.png)",
        },
        {
            "id": "id2",
            "createdAt": "2026-01-02T00:00:00Z",
            "content": "Normal",
            "linkInfo": {"title": "bad ipv6", "linkUrl": "http://[malformed/path"},
        },
    ]
    out = tmp_path / "export.md"
    export_to_markdown(posts, {"screenName": "Alice\n# Injected", "username": "alice", "bio": "Bio\n[x](javascript:1)"}, str(out))
    text = out.read_text(encoding="utf-8")

    assert "\\[evil\\](javascript:alert(1))" in text
    assert "!\\[px\\]" in text
    assert "\\`break" in text
    assert "\n# Injected" not in text
    assert "malformed" not in text


def test_ensure_safe_images_dir_allows_tmp_and_blocks_symlink(tmp_path):
    from jike.export_utils import ensure_safe_images_dir

    # Even when output_dir is cwd (distinct from /tmp on macOS), /tmp subdirs work
    safe_sub = Path("/tmp") / f"jike_test_imgs_{os.getpid()}"
    try:
        ensure_safe_images_dir(safe_sub, Path.cwd())
        assert safe_sub.is_dir()
    finally:
        if safe_sub.exists():
            safe_sub.rmdir()

    if os.name == "posix":
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        sym_dir = tmp_path / "sym_images"
        sym_dir.symlink_to(real_dir)
        with pytest.raises(ValueError, match="symlink"):
            ensure_safe_images_dir(sym_dir / "nested", tmp_path)


@patch("jike.export.fetch_all_posts")
@patch("jike.export.fetch_user_profile")
def test_export_main_with_token_file_and_json_dump(mock_prof, mock_all, tmp_path):
    from jike.export import main as export_main

    tf = tmp_path / "tokens.json"
    tf.write_text('{"access_token": "a", "refresh_token": "r"}', encoding="utf-8")
    out_md = tmp_path / "alice.md"
    mock_prof.return_value = ({"user": {"screenName": "Alice", "username": "alice"}}, "a", "r")
    mock_all.return_value = ([{"id": "1", "createdAt": "2026-01-01T00:00:00Z", "content": "hi"}], "a", "r")

    export_main(["--token-file", str(tf), "--username", "alice", "-o", str(out_md), "--json-dump"])

    assert out_md.exists()
    assert (tmp_path / "alice.json").exists()

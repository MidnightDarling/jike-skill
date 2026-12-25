"""An export keeps everything the account posted and never destroys an earlier archive."""

import json
from pathlib import Path
import re
import time
from unittest.mock import MagicMock, patch

import pytest

from jike.export import main as export_main
from jike.export_utils import MAX_IMAGE_BYTES, format_timestamp, image_line, md_text, post_to_markdown

CDN = "https://cdn.jellow.site"
# Shape of a real iPhone photo URL: a `.heic` key that the CDN converts and serves as JPEG.
HEIC_URL = f"{CDN}/Fop-X_873qXR.heic?imageMogr2/auto-orient/heic-exif/1/format/jpeg/thumbnail/1500x2000%3E"
# CommonMark's line starts, plus the `$$` math and `%%` comment blocks of VS Code and Obsidian.
BLOCK_START = re.compile(r"^ {0,3}(#{1,6}(\s|$)|~{3,}|\${2,}|%{2,}|=+\s*$|-+\s*$|([-*_])(\s*\3){2,}\s*$)")


def _api_response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {}
    resp.content = b"x"
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def _image_response(content_type="image/jpeg", size=4):
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = None
    resp.status_code = 200
    resp.headers = {"Content-Type": content_type, "Content-Length": str(size)}
    resp.iter_content.return_value = [b"data"]
    resp.raise_for_status.return_value = None
    return resp


@pytest.fixture
def run_export(tmp_path, monkeypatch, capsys):
    """Run `jike export` in an empty folder on canned pages; returns (exit code, API requests, stderr)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("jike.export.RATE_LIMIT_DELAY", 0)
    for name in ("JIKE_TOKEN_FILE", "JIKE_ACCESS_TOKEN", "JIKE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    def run(pages, *args):
        code = 0
        with patch("jike.export.requests.Session") as session:
            request = session.return_value.__enter__.return_value.request
            request.side_effect = [_api_response({"user": {"username": "demo"}}), *map(_api_response, pages)]
            try:
                export_main(["--access-token", "a", "--refresh-token", "r", "--username", "demo", *args])
            except SystemExit as exc:
                code = exc.code
        return code, request.call_count, capsys.readouterr().err

    return run


# ── Pictures ─────────────────────────────────────────────────────────────


def test_heic_photo_is_saved_by_the_type_the_cdn_serves(tmp_path):
    with patch("jike.export_utils.requests.get", return_value=_image_response("image/jpeg")):
        line = image_line(HEIC_URL, True, tmp_path / "imgs", tmp_path, 1, "orig_1")

    assert line == "![img](imgs/post_0001_orig_1.jpg)"
    assert (tmp_path / "imgs" / "post_0001_orig_1.jpg").read_bytes() == b"data"


@pytest.mark.parametrize(
    ("content_type", "size"),
    [("application/octet-stream", 4), ("image/heic", 4), ("image/gif", MAX_IMAGE_BYTES + 1)],
)
def test_picture_that_cannot_be_saved_leaves_a_link(tmp_path, content_type, size):
    with patch("jike.export_utils.requests.get", return_value=_image_response(content_type, size)):
        line = image_line(HEIC_URL, True, tmp_path / "imgs", tmp_path, 1, "orig_1")

    assert line == f"[Image not saved]({HEIC_URL})"


# ── Post text ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "content",
    [
        "~~~下班啦~~~\n今晚吃火锅",
        "标题\n---",
        "标题\n===",
        "标题\n-",
        "# 不是标题",
        "  ### 99. 2020-01-01 00:00:00",
        "分隔\n\n* * *\n\n___",
        "$$$ 冲冲冲",
        "%%%% 分割线",
    ],
)
def test_post_text_cannot_open_markdown_blocks(content):
    quoted = {"type": "REPOST", "target": {"user": {"screenName": "Bob"}, "content": content}}
    markdown = post_to_markdown({"id": "1", "createdAt": "x", "content": content, **quoted}, 1)

    opened = [line for line in markdown.splitlines() if BLOCK_START.match(line.removeprefix("> "))]
    assert opened == ["### 1. x", "---"]


@pytest.mark.parametrize(
    "text",
    [
        "#即刻 真好用",
        "- 第一\n- 第二",
        "-5 度",
        "1 = 1",
        "好耶~~~",
        "~~划掉~~",
        "**重点**",
        "1. 早起\n2. 跑步",
        "-_-",
        "$5 一杯，便宜 $$",
        "100% 棉",
        "def f():\n    x = 1\n\n    # 缩进的代码里，反斜杠会显示出来\n\t---",
    ],
)
def test_ordinary_text_is_not_escaped(text):
    assert md_text(text) == text


def test_a_tab_cannot_open_a_code_block_inside_a_quote():
    # After "> " a tab is two columns wide: too narrow for the line to count as indented code.
    repost = {"id": "1", "createdAt": "x", "type": "REPOST", "target": {"content": "看\n\n\t~~~"}}

    assert "\n>     ~~~\n" in post_to_markdown(repost, 1)


# ── Times ────────────────────────────────────────────────────────────────


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_post_times_are_local_and_say_so(monkeypatch):
    monkeypatch.setenv("TZ", "CST-8")
    time.tzset()
    try:
        assert format_timestamp("2025-12-31T16:30:00.000Z") == "2026-01-01 00:30:00 +0800"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_time_outside_the_supported_range_is_printed_as_received():
    assert format_timestamp("0001-01-01T00:00:00+14:00") == "0001-01-01T00:00:00+14:00"


# ── Video ────────────────────────────────────────────────────────────────


def test_video_posts_and_reposts_show_the_video():
    video = {"type": "VIDEO", "image": {"picUrl": f"{CDN}/cover.jpg"}, "duration": 42000}
    original = post_to_markdown({"id": "1", "createdAt": "x", "video": video}, 1)
    repost = post_to_markdown({"id": "2", "createdAt": "x", "type": "REPOST", "target": {"video": video}}, 2)

    assert f"*Video*\n![img]({CDN}/cover.jpg)" in original
    assert f"> *Video*\n> ![img]({CDN}/cover.jpg)" in repost


def test_video_without_a_usable_cover_is_still_mentioned():
    markdown = post_to_markdown({"id": "1", "createdAt": "x", "video": {"type": "VIDEO", "image": None}}, 1)

    assert "*Video*" in markdown
    assert "![img]" not in markdown


# ── Half an emoji ────────────────────────────────────────────────────────


def test_half_an_emoji_does_not_block_the_export(run_export):
    posts = json.loads(r'[{"id": "1", "createdAt": "2026-01-01T00:00:00Z", "content": "cut \ud83d"}]')

    code, _, err = run_export(
        [{"data": posts, "loadMoreKey": None}], "-o", "p.md", "--json-dump", "--checkpoint", "c.json"
    )

    assert code == 0, err
    assert json.loads(Path("p.json").read_text(encoding="utf-8")) == posts
    assert json.loads(Path("c.json").read_text(encoding="utf-8"))["posts"] == posts
    assert "cut \ufffd" in Path("p.md").read_text(encoding="utf-8")


# ── Earlier archives and checkpoints ─────────────────────────────────────

EMPTY = {"success": True, "data": [], "loadMoreKey": None}


@pytest.mark.parametrize("pages", [[EMPTY], [{"data": [], "loadMoreKey": {"lastId": "1"}}, EMPTY]])
@pytest.mark.parametrize(
    ("archive", "args"),
    [
        (["p.md", "p.json"], ["-o", "p.md", "--json-dump"]),
        (["p.md"], ["-o", "p.md", "--json-dump"]),
        (["p.md"], ["-o", "p.md"]),
        (["demo_jike_export.json"], ["-o", "-", "--json-dump"]),
    ],
)
def test_an_empty_answer_never_replaces_an_archive(run_export, archive, args, pages):
    saved = {name: f"earlier {name}" for name in [*archive, "c.json"]}
    for name, content in saved.items():
        Path(name).write_text(content, encoding="utf-8")

    code, _, err = run_export(pages, *args, "--checkpoint", "c.json")

    assert code == 1
    assert "no posts" in err
    assert {path.name: path.read_text(encoding="utf-8") for path in Path().iterdir()} == saved


def test_an_empty_account_can_still_be_exported_for_the_first_time(run_export):
    code, _, _ = run_export([EMPTY], "-o", "p.md", "--json-dump")

    assert code == 0
    assert "**Total posts**: 0" in Path("p.md").read_text(encoding="utf-8")
    assert json.loads(Path("p.json").read_text(encoding="utf-8")) == []


def _write_checkpoint(posts, load_more_key=None):
    state = {"username": "demo", "posts": posts, "loadMoreKey": load_more_key}
    Path("c.json").write_text(json.dumps(state), encoding="utf-8")


def test_resuming_a_finished_checkpoint_says_nothing_new_was_fetched(run_export):
    _write_checkpoint([{"id": "old"}])

    code, requests_made, err = run_export([], "-o", "p.md", "--checkpoint", "c.json", "--resume")

    assert (code, requests_made) == (0, 1)
    assert "already complete" in err
    assert "without --resume" in err


def test_resuming_an_interrupted_export_says_newer_posts_are_missing(run_export):
    _write_checkpoint([{"id": "saved"}], {"lastId": "saved"})

    code, _, err = run_export(
        [{"data": [{"id": "older"}], "loadMoreKey": None}], "-o", "p.md", "--checkpoint", "c.json", "--resume"
    )

    assert code == 0, err
    assert "Resuming after 1 saved posts; posts published since then are not fetched." in err


def test_resuming_into_an_empty_answer_keeps_the_saved_position(run_export):
    _write_checkpoint([{"id": "saved"}], {"lastId": "saved"})
    before = Path("c.json").read_text(encoding="utf-8")

    code, _, err = run_export([EMPTY], "-o", "p.md", "--checkpoint", "c.json", "--resume")

    assert code == 0, err
    assert "ID: saved" in Path("p.md").read_text(encoding="utf-8")
    assert Path("c.json").read_text(encoding="utf-8") == before


def test_resuming_an_empty_checkpoint_asks_the_api_again(run_export):
    _write_checkpoint([])

    code, _, err = run_export(
        [{"data": [{"id": "new"}], "loadMoreKey": None}], "-o", "p.md", "--checkpoint", "c.json", "--resume"
    )

    assert code == 0, err
    assert "Resuming" not in err
    assert "ID: new" in Path("p.md").read_text(encoding="utf-8")

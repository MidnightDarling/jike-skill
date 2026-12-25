"""Commands report what really happened and keep credentials and private data out of sight."""

import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
from unittest.mock import MagicMock, patch

import pytest

from jike import JikeClient, TokenPair, compact_response
from jike.__main__ import main as jike_main
from jike.auth import main as auth_main
from jike.client_cli import main as client_main
from jike.export import main as export_main
from jike.types import load_token_file, save_token_file

LOGIN = ["--access-token", "a", "--refresh-token", "r"]


def _response(payload, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = {}
    resp.content = b"x"
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


@pytest.fixture(autouse=True)
def no_login_in_environment(monkeypatch):
    for name in ("JIKE_TOKEN_FILE", "JIKE_ACCESS_TOKEN", "JIKE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


# ── Output encoding ──────────────────────────────────────────────────────


legacy_encodings = pytest.mark.parametrize("encoding", ["cp936", "cp1252"])


def _run_on_legacy_pipe(encoding, command, argv):
    """Run a command on the pipe an agent gets on Windows, which Python opens in the ANSI code page."""
    stream = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
    with patch.object(sys, "stdout", stream):
        command(argv)
    stream.flush()
    return stream.buffer.getvalue().decode("utf-8")


@legacy_encodings
def test_a_published_post_is_not_reported_as_a_failure(encoding):
    payload = {"data": {"id": "new", "content": "晚安 🌙"}}
    with patch("jike.client.requests.request", return_value=_response(payload)) as request:
        output = _run_on_legacy_pipe(encoding, client_main, [*LOGIN, "post", "--content", "晚安 🌙"])

    request.assert_called_once()
    assert json.loads(output) == payload


@legacy_encodings
def test_markdown_streamed_to_stdout_is_utf8(encoding):
    posts = [{"id": "1", "createdAt": "2026-01-01T00:00:00Z", "content": "晚安 🌙"}]
    with patch("jike.export.requests.Session") as session:
        session.return_value.__enter__.return_value.request.side_effect = [
            _response({"user": {"username": "demo"}}),
            _response({"data": posts, "loadMoreKey": None}),
        ]
        output = _run_on_legacy_pipe(encoding, export_main, [*LOGIN, "--username", "demo", "-o", "-"])

    assert "晚安 🌙" in output


@pytest.mark.parametrize("encoding", ["cp936", "utf-8"])
def test_half_an_emoji_does_not_cut_off_the_output(encoding):
    payload = json.loads(r'{"data": [{"id": "1", "content": "cut \ud83d"}, {"id": "2", "content": "next"}]}')
    with patch("jike.client.requests.request", return_value=_response(payload)):
        output = _run_on_legacy_pipe(encoding, client_main, [*LOGIN, "feed"])

    assert json.loads(output) == payload


# ── Posting into a topic ─────────────────────────────────────────────────


def test_post_into_a_topic_uses_the_field_jike_accepts():
    with patch("jike.client.requests.request", return_value=_response({})) as request:
        client_main([*LOGIN, "post", "--content", "hi", "--topic-id", "T1"])

    assert request.call_args.kwargs["json"] == {
        "content": "hi",
        "pictureKeys": [],
        "submitToTopic": "T1",
        "syncToPersonalUpdate": True,
    }


def test_post_without_a_topic_sends_no_topic_fields():
    with patch("jike.client.requests.request", return_value=_response({})) as request:
        JikeClient(TokenPair("a", "r")).create_post("hi")

    assert request.call_args.kwargs["json"] == {"content": "hi", "pictureKeys": []}


@pytest.mark.parametrize("topic_id", ["", "  "])
def test_an_empty_topic_does_not_publish_the_post_elsewhere(topic_id, capsys):
    with patch("jike.client.requests.request") as request:
        with pytest.raises(SystemExit) as exc:
            client_main([*LOGIN, "post", "--content", "hi", "--topic-id", topic_id])

    assert exc.value.code == 1
    assert "topic_id must not be empty" in capsys.readouterr().err
    request.assert_not_called()


# ── Whose profile is it? ─────────────────────────────────────────────────


@pytest.mark.parametrize("username", ["", "   "])
def test_empty_username_is_an_error_not_your_own_profile(username, capsys):
    with patch("jike.client.requests.request") as request:
        with pytest.raises(SystemExit) as exc:
            client_main([*LOGIN, "profile", "--username", username])

    err = capsys.readouterr().err
    assert exc.value.code == 1
    assert "username must not be empty" in err
    assert "own profile" not in err
    request.assert_not_called()


# ── Compact output ───────────────────────────────────────────────────────


def test_compact_does_not_present_featured_posts_as_all_posts():
    profile = compact_response("profile", {"user": {"username": "u", "statsCount": {"highlightedPersonalUpdates": 7}}})

    assert profile["user"]["stats"] == {"featuredPosts": 7}


def test_compact_keeps_the_video_of_posts_and_reposts():
    video = {"type": "VIDEO", "image": {"picUrl": "https://cdn.jellow.site/cover.jpg"}, "duration": 42000, "width": 720}
    items = [
        {"id": "1", "type": "ORIGINAL_POST", "video": video},
        {"id": "2", "type": "REPOST", "target": {"id": "3", "video": video}},
        {"id": "4", "type": "ORIGINAL_POST", "video": {}},
    ]

    original, repost, without_video = compact_response("feed", {"data": items})["data"]

    kept = {"type": "VIDEO", "cover": "https://cdn.jellow.site/cover.jpg", "duration": 42000}
    assert original["video"] == kept
    assert repost["target"]["video"] == kept
    assert "video" not in without_video


# ── Saved logins ─────────────────────────────────────────────────────────


def _jike_with_an_expired_login(method, url, **kwargs):
    if url.endswith("/app_auth_tokens.refresh"):
        return _response({"access_token": "new", "refresh_token": "new-refresh"})
    if kwargs["headers"]["x-jike-access-token"] != "new":
        return _response({}, 401)
    if "/users/profile" in url:
        return _response({"user": {"username": "demo"}})
    return _response({"data": [{"id": "1", "content": "the post"}], "loadMoreKey": None})


@pytest.mark.parametrize(
    ("command", "argv"), [(client_main, ["feed"]), (export_main, ["--username", "demo", "-o", "-"])]
)
def test_a_login_that_cannot_be_saved_does_not_fail_the_command(tmp_path, capsys, command, argv):
    token_file = tmp_path / "tokens.json"
    save_token_file(token_file, TokenPair("old", "old-refresh"))
    with (
        patch("requests.Session.request", side_effect=_jike_with_an_expired_login),
        patch("jike.types.save_token_file", side_effect=PermissionError("read-only folder")),
    ):
        command(["--token-file", str(token_file), *argv])

    captured = capsys.readouterr()
    assert "the post" in captured.out
    assert "could not be saved" in captured.err
    # A bare `jike auth` would print the tokens and leave the refused login in the file.
    assert f'jike auth --out "{token_file}"' in captured.err
    assert "new-refresh" not in captured.err


@pytest.mark.parametrize("obstacle", ["a file in its place", "read-only"])
def test_a_folder_that_cannot_keep_the_login_is_reported_before_the_scan(tmp_path, capsys, obstacle):
    folder = tmp_path / "jike"
    if obstacle == "read-only":
        if os.name != "posix" or os.geteuid() == 0:
            pytest.skip("needs POSIX permissions and a normal user")
        folder.mkdir(mode=0o500)
    else:
        folder.write_text("", encoding="utf-8")

    with patch("jike.auth.authenticate") as authenticate, pytest.raises(SystemExit) as exc:
        auth_main(["--out", str(folder / "tokens.json")])

    assert exc.value.code == 2
    assert "Cannot save a login in" in capsys.readouterr().err
    authenticate.assert_not_called()


@pytest.mark.parametrize("source", ["flag", "environment"])
def test_home_folder_token_path_works_even_when_quoted(tmp_path, monkeypatch, source):
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    with patch("jike.auth.authenticate", return_value=TokenPair("acc", "ref")):
        auth_main(["--out", "~/.jike/tokens.json"])

    assert load_token_file(home / ".jike" / "tokens.json") == TokenPair("acc", "ref")
    assert list(work.iterdir()) == []

    args = ["--token-file", "~/.jike/tokens.json"]
    if source == "environment":
        monkeypatch.setenv("JIKE_TOKEN_FILE", "~/.jike/tokens.json")
        args = []
    with patch("jike.client.requests.request", return_value=_response({})) as request:
        client_main([*args, "feed"])
    assert request.call_args.kwargs["headers"]["x-jike-access-token"] == "acc"


# ── Credentials in error messages ────────────────────────────────────────


@pytest.mark.parametrize(
    ("argv", "shown"),
    [
        (["--access-token", "SECRET-A", "--refresh-token", "SECRET-R"], "--access-token --refresh-token"),
        (["--access-token=SECRET-A", "--refresh-token=SECRET-R"], "--access-token --refresh-token"),
        # zsh passes an unquoted $AUTH as one word.
        (["--access-token SECRET-A --refresh-token SECRET-R"], "--access-token"),
        (["--access-token:SECRET-A"], "--access-token"),
        (["--access-tokenSECRET-A"], "(value hidden)"),
        (["--acess_token", "SECRET-A"], "--acess_token"),
        (["SECRET-A"], "(value hidden)"),
    ],
)
def test_misplaced_login_options_never_echo_their_values(argv, shown, capsys):
    with pytest.raises(SystemExit) as exc:
        client_main(["feed", *argv])

    err = capsys.readouterr().err
    assert exc.value.code == 2
    assert "SECRET" not in err
    assert err.endswith(f"unrecognized arguments: {shown}\n")


# ── What the documents tell people and agents to run ─────────────────────

documents = pytest.mark.parametrize("name", ["README.md", "SKILL.md", "skills/jike/SKILL.md"])
ROOT = Path(__file__).resolve().parents[1]
# A command in a code block, or one a sentence says to run.
PROFILE_INSTRUCTION = re.compile(r"(?:^|[Rr]un\s+`)(jike[^`\n]* profile[^`\n]*)", re.MULTILINE)
PROFILE_TABLE_ROW = re.compile(r"^\|.*`jike profile`.*--username.*$", re.MULTILINE)
BARE_LOGIN_INSTRUCTION = re.compile(r"(?:run|start|launch|with) `jike auth`", re.IGNORECASE)


@documents
def test_documents_never_print_your_raw_profile(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    commands = PROFILE_INSTRUCTION.findall(text)

    assert commands
    assert [cmd for cmd in commands if "--username" not in cmd and "--compact" not in cmd] == []
    assert [row for row in PROFILE_TABLE_ROW.findall(text) if "--compact" not in row] == []


@pytest.mark.parametrize("argv", [["--help"], ["profile", "--help"]])
def test_help_never_suggests_printing_your_raw_profile(argv, capsys):
    with patch.object(sys, "argv", ["jike", *argv]), contextlib.suppress(SystemExit):
        jike_main()

    text = " ".join(capsys.readouterr().out.split())
    assert re.search(r"for your own[^)]*--compact", text)


@pytest.mark.parametrize(
    "name", ["README.md", "SKILL.md", "skills/jike/SKILL.md", "SECURITY.md", "references/api.md"]
)
def test_documents_never_tell_anyone_to_print_the_login(name):
    assert BARE_LOGIN_INSTRUCTION.findall((ROOT / name).read_text(encoding="utf-8")) == []


@documents
def test_documents_never_save_the_login_in_the_working_folder(name):
    text = (ROOT / name).read_text(encoding="utf-8")

    for option in ("--out ", "--token-file ", "JIKE_TOKEN_FILE="):
        assert option + "tokens.json" not in text
        assert option + '"tokens.json' not in text

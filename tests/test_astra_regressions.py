"""Regression tests for GPT-6.3 Astra's v0.5.0 review (P1-1..P1-5, P2-1..P2-4, and mutation gaps)."""

import base64
import json
import os
from pathlib import Path
import re
import stat
import sys
from unittest.mock import MagicMock, patch

import pytest

from jike import JikeClient, TokenPair
from jike.__main__ import main as jike_main
from jike.auth import _matrix_to_png_bytes, render_qr
from jike.export import fetch_all_posts
from jike.types import load_token_file, save_token_file


def _resp(status: int = 200, payload: object = None, headers: dict | None = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    if payload is None:
        r.content = b""
        r.json.side_effect = ValueError("no body")
    else:
        raw = json.dumps(payload).encode("utf-8")
        r.content = raw
        r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


# ── P1-1: Atomic credential source selection & isolation ─────────────────


@pytest.mark.parametrize(
    "env_vars",
    [
        {"JIKE_ACCESS_TOKEN": "A_acc", "JIKE_REFRESH_TOKEN": "A_ref"},
        {"JIKE_REFRESH_TOKEN": "A_ref"},
        {},
    ],
)
@patch("jike.auth.requests.post")
@patch("jike.client.requests.request")
def test_p1_1_explicit_token_file_overrides_env_and_persists_account_b(
    mock_request, mock_refresh_post, tmp_path, monkeypatch, env_vars
):
    monkeypatch.delenv("JIKE_TOKEN_FILE", raising=False)
    monkeypatch.delenv("JIKE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("JIKE_REFRESH_TOKEN", raising=False)
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)

    chosen = tmp_path / "chosen.json"
    save_token_file(chosen, TokenPair("B_acc", "B_ref"))

    seen_access_tokens: list[str] = []

    def handle_request(method, url, headers=None, **kwargs):
        tok = (headers or {}).get("x-jike-access-token", "")
        seen_access_tokens.append(tok)
        if tok == "B_acc":
            return _resp(401, {"error": "expired"})
        assert tok == "B_acc_2"
        return _resp(200, {"data": []})

    mock_request.side_effect = handle_request
    mock_refresh_post.return_value = _resp(
        200,
        {},
        headers={"x-jike-access-token": "B_acc_2", "x-jike-refresh-token": "B_ref_2"},
    )

    with patch.object(sys, "argv", ["jike", "--token-file", str(chosen), "feed"]):
        jike_main()

    assert seen_access_tokens == ["B_acc", "B_acc_2"]
    assert mock_refresh_post.call_args[1]["headers"]["x-jike-refresh-token"] == "B_ref"
    persisted = load_token_file(chosen)
    assert persisted == TokenPair("B_acc_2", "B_ref_2")


def test_p1_1_rejects_mixed_or_partial_credentials(tmp_path, monkeypatch):
    chosen = tmp_path / "chosen.json"
    save_token_file(chosen, TokenPair("B_acc", "B_ref"))
    monkeypatch.delenv("JIKE_TOKEN_FILE", raising=False)

    # Conflict: explicit --token-file + explicit --access-token
    with patch.object(
        sys, "argv", ["jike", "--token-file", str(chosen), "--access-token", "X", "--refresh-token", "Y", "feed"]
    ):
        with pytest.raises(SystemExit) as exc:
            jike_main()
        assert exc.value.code == 2

    # Partial env var alone without --token-file must fail (never half-empty)
    monkeypatch.setenv("JIKE_REFRESH_TOKEN", "only_ref")
    monkeypatch.delenv("JIKE_ACCESS_TOKEN", raising=False)
    with patch.object(sys, "argv", ["jike", "feed"]):
        with pytest.raises(SystemExit) as exc2:
            jike_main()
        assert exc2.value.code == 2


@pytest.mark.parametrize("source", ["flag", "environment"])
def test_token_filename_is_literal_through_login_and_refresh(tmp_path, monkeypatch, source):
    monkeypatch.chdir(tmp_path)
    other = Path("personal.json")
    chosen = Path(" personal.json")
    save_token_file(other, TokenPair("other", "other-refresh"))
    original = other.read_bytes()
    with patch("jike.auth.authenticate", return_value=TokenPair("chosen", "chosen-refresh")):
        with patch.object(sys, "argv", ["jike", "auth", "--out", chosen.name]):
            jike_main()

    monkeypatch.delenv("JIKE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("JIKE_REFRESH_TOKEN", raising=False)
    args = ["--token-file", chosen.name]
    if source == "environment":
        monkeypatch.setenv("JIKE_TOKEN_FILE", chosen.name)
        args = []
    with (
        patch.object(sys, "argv", ["jike", *args, "post", "--content", "offline"]),
        patch("jike.client.requests.request", side_effect=[_resp(401), _resp(200, {})]) as send,
        patch("jike.auth.requests.post", return_value=_resp(200, TokenPair("new", "new-ref").to_dict())) as refresh,
    ):
        jike_main()

    assert [c.kwargs["headers"]["x-jike-access-token"] for c in send.call_args_list] == ["chosen", "new"]
    assert refresh.call_args.kwargs["headers"]["x-jike-refresh-token"] == "chosen-refresh"
    assert load_token_file(chosen) == TokenPair("new", "new-ref")
    assert other.read_bytes() == original


# ── P1-2: Bad page rejection, intact artifacts/checkpoint, and resume ────


@pytest.mark.parametrize("bad_page", [
    {"success": False, "data": None},
    {"success": False, "data": []},
    {"data": [None]},
    {"data": [{"id": "p2"}], "loadMoreKey": False},
    {"data": [], "loadMoreKey": 0},
    {"data": [], "loadMoreKey": []},
])
def test_p1_2_bad_page_preserves_existing_archive_and_resumes_cleanly(tmp_path, monkeypatch, bad_page):
    monkeypatch.setattr("jike.export.RATE_LIMIT_DELAY", 0)
    tf = tmp_path / "tokens.json"
    save_token_file(tf, TokenPair("B_acc", "B_ref"))

    out_md = tmp_path / "copy.md"
    out_json = tmp_path / "copy.json"
    ckpt = tmp_path / "copy.checkpoint.json"
    out_md.write_text("EXISTING FULL ARCHIVE", encoding="utf-8")
    out_json.write_text('[{"id": "old_complete"}]', encoding="utf-8")

    # Run 1: page 1 succeeds with cursor "c1", page 2 has HTTP 200 but an invalid payload.
    with patch("jike.export.requests.Session") as mock_sess_cls:
        sess = MagicMock()
        mock_sess_cls.return_value.__enter__.return_value = sess
        sess.request.side_effect = [
            _resp(200, {"user": {"username": "demo", "screenName": "Demo"}}),
            _resp(200, {"data": [{"id": "p1", "createdAt": "2026-01-01T00:00:00Z", "content": "one"}], "loadMoreKey": "c1"}),
            _resp(200, bad_page),
        ]
        with patch.object(
            sys,
            "argv",
            [
                "jike",
                "--token-file",
                str(tf),
                "export",
                "--username",
                "demo",
                "-o",
                str(out_md),
                "--json-dump",
                "--checkpoint",
                str(ckpt),
            ],
        ):
            with pytest.raises(SystemExit) as exc:
                jike_main()
            assert exc.value.code == 1

    # Old artifacts MUST remain untouched, and checkpoint must still hold cursor "c1"
    assert out_md.read_text(encoding="utf-8") == "EXISTING FULL ARCHIVE"
    assert out_json.read_text(encoding="utf-8") == '[{"id": "old_complete"}]'
    saved_ckpt = json.loads(ckpt.read_text(encoding="utf-8"))
    assert saved_ckpt["loadMoreKey"] == "c1"
    assert [p["id"] for p in saved_ckpt["posts"]] == ["p1"]

    # Run 2: --resume from "c1", server returns duplicate p1 + new p2 (also tests ID dedup mutation gap!)
    with patch("jike.export.requests.Session") as mock_sess_cls2:
        sess2 = MagicMock()
        mock_sess_cls2.return_value.__enter__.return_value = sess2
        sess2.request.side_effect = [
            _resp(200, {"user": {"username": "demo", "screenName": "Demo"}}),
            _resp(
                200,
                {
                    "data": [
                        {"id": "p1", "createdAt": "2026-01-01T00:00:00Z", "content": "one"},
                        {"id": "p2", "createdAt": "2026-01-02T00:00:00Z", "content": "two"},
                    ],
                    "loadMoreKey": None,
                },
            ),
        ]
        with patch.object(
            sys,
            "argv",
            [
                "jike",
                "--token-file",
                str(tf),
                "export",
                "--username",
                "demo",
                "-o",
                str(out_md),
                "--json-dump",
                "--checkpoint",
                str(ckpt),
                "--resume",
            ],
        ):
            jike_main()

    assert sess2.request.call_args.kwargs["json"]["loadMoreKey"] == "c1"
    dumped = json.loads(out_json.read_text(encoding="utf-8"))
    assert [p["id"] for p in dumped] == ["p1", "p2"]
    final_ckpt = json.loads(ckpt.read_text(encoding="utf-8"))
    assert [p["id"] for p in final_ckpt["posts"]] == ["p1", "p2"]
    assert final_ckpt["loadMoreKey"] is None
    md_text = out_md.read_text(encoding="utf-8")
    assert md_text.count("`ID: p1`") == 1
    assert md_text.count("`ID: p2`") == 1


@pytest.mark.parametrize("cursor", [False, 0, [], True, 42, ["invalid"]])
def test_invalid_resume_cursor_preserves_all_artifacts(tmp_path, monkeypatch, cursor):
    monkeypatch.chdir(tmp_path)
    save_token_file("auth.json", TokenPair("acc", "ref"))
    checkpoint = {"username": "demo", "posts": [{"id": "p1"}], "loadMoreKey": cursor}
    originals = {"cp.json": json.dumps(checkpoint), "copy.md": "old archive", "copy.json": '[{"id":"old"}]'}
    for name, content in originals.items():
        Path(name).write_text(content, encoding="utf-8")
    args = ["jike", "--token-file", "auth.json", "export", "--username", "demo",
            "-o", "copy.md", "--json-dump", "--checkpoint", "cp.json", "--resume"]
    with patch.object(sys, "argv", args), patch("requests.Session.request") as send:
        send.side_effect = [_resp(200, {"user": {"username": "demo"}}), _resp(200, {"data": []})]
        with pytest.raises(SystemExit) as exc:
            jike_main()
    assert exc.value.code == 1
    assert all("personalUpdate/single" not in call.args[1] for call in send.call_args_list)
    for name, content in originals.items():
        assert Path(name).read_bytes() == content.encode()


def test_p1_2_empty_page_with_new_cursor_continues_and_bad_checkpoint_fails(tmp_path, monkeypatch):
    monkeypatch.setattr("jike.export.RATE_LIMIT_DELAY", 0)
    with patch("jike.export.fetch_user_posts") as mock_fetch:
        mock_fetch.side_effect = [
            ({"data": [], "loadMoreKey": "c1"}, "a", "r"),
            ({"data": [{"id": "p_after_empty"}], "loadMoreKey": None}, "a", "r"),
        ]
        posts, _, _ = fetch_all_posts("demo", "a", "r")
        assert [p["id"] for p in posts] == ["p_after_empty"]

    # Corrupt checkpoint missing loadMoreKey key must raise ValueError
    bad_ckpt = tmp_path / "missing_key.json"
    bad_ckpt.write_text('{"username": "demo", "posts": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="loadMoreKey"):
        fetch_all_posts("demo", "a", "r", checkpoint_path=bad_ckpt, resume=True)

    # Corrupt checkpoint with non-dict post entry must raise ValueError
    bad_ckpt2 = tmp_path / "bad_item.json"
    bad_ckpt2.write_text('{"username": "demo", "posts": ["oops"], "loadMoreKey": null}', encoding="utf-8")
    with pytest.raises(ValueError, match="non-object"):
        fetch_all_posts("demo", "a", "r", checkpoint_path=bad_ckpt2, resume=True)


# ── P1-3: Collision-free default filenames for distinct usernames ────────


@patch("jike.export_utils.requests.get")
def test_p1_3_four_similar_usernames_coexist_without_collision(mock_img_get, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tf = tmp_path / "auth.tokens.json"
    save_token_file(tf, TokenPair("acc", "ref"))

    img_resp = MagicMock()
    img_resp.__enter__.return_value = img_resp
    img_resp.__exit__.return_value = None
    img_resp.status_code = 200
    img_resp.headers = {"Content-Type": "image/png", "Content-Length": "4"}
    img_resp.iter_content.return_value = [b"PNG!"]
    img_resp.raise_for_status.return_value = None
    mock_img_get.return_value = img_resp

    accounts = ["day", "day_", "day.room", "day_room"]
    for idx, uname in enumerate(accounts, 1):
        with patch("jike.export.requests.Session") as mock_sess_cls:
            sess = MagicMock()
            mock_sess_cls.return_value.__enter__.return_value = sess
            sess.request.side_effect = [
                _resp(200, {"user": {"username": uname, "screenName": uname}}),
                _resp(
                    200,
                    {
                        "data": [
                            {
                                "id": f"pid-{idx}",
                                "createdAt": "2026-01-01T00:00:00Z",
                                "content": f"post-by-{uname}",
                                "pictures": [{"picUrl": f"https://cdn.ruguoapp.com/pic_{idx}.png"}],
                            }
                        ],
                        "loadMoreKey": None,
                    },
                ),
            ]
            with patch.object(
                sys,
                "argv",
                ["jike", "--token-file", str(tf), "export", "--username", uname, "--json-dump", "--download-images"],
            ):
                jike_main()

    md_files = sorted(tmp_path.glob("*_jike_export.md"))
    json_files = sorted(tmp_path.glob("*_jike_export.json"))
    assert len(md_files) == 4
    assert len(json_files) == 4

    seen_ids = set()
    for jf in json_files:
        items = json.loads(jf.read_text(encoding="utf-8"))
        assert len(items) == 1
        seen_ids.add(items[0]["id"])
    assert seen_ids == {"pid-1", "pid-2", "pid-3", "pid-4"}

    from urllib.parse import unquote

    for mf in md_files:
        match = re.search(r"!\[img\]\(([^)]+)\)", mf.read_text(encoding="utf-8"))
        assert match is not None
        assert (mf.parent / unquote(match.group(1))).is_file()


# ── P1-4: Respect umask 077 and preserve existing 0600 permissions ───────


@pytest.mark.skipif(os.name != "posix", reason="POSIX file mode & umask test")
@pytest.mark.parametrize("existing_mode", [None, 0o640, 0o644])
@patch("jike.export_utils.requests.get")
def test_p1_4_export_respects_umask_077_and_preserves_existing_0600(mock_img_get, tmp_path, existing_mode):
    tf = tmp_path / "cred.json"
    save_token_file(tf, TokenPair("acc", "ref"))
    assert stat.S_IMODE(tf.stat().st_mode) == 0o600

    img_resp = MagicMock()
    img_resp.__enter__.return_value = img_resp
    img_resp.__exit__.return_value = None
    img_resp.status_code = 200
    img_resp.headers = {"Content-Type": "image/png", "Content-Length": "4"}
    img_resp.iter_content.return_value = [b"data"]
    img_resp.raise_for_status.return_value = None
    mock_img_get.return_value = img_resp

    md_out = tmp_path / "u077.md"
    json_out = tmp_path / "u077.json"
    ckpt_out = tmp_path / "u077.ckpt.json"
    imgs_dir = tmp_path / "u077_imgs"
    if existing_mode is not None:
        for archive in (md_out, json_out, ckpt_out):
            archive.write_text("previous", encoding="utf-8")
            archive.chmod(existing_mode)

    old_umask = os.umask(0o077)
    try:
        with patch("jike.export.requests.Session") as mock_sess_cls:
            sess = MagicMock()
            mock_sess_cls.return_value.__enter__.return_value = sess
            sess.request.side_effect = [
                _resp(200, {"user": {"username": "demo", "screenName": "Demo"}}),
                _resp(
                    200,
                    {
                        "data": [
                            {
                                "id": "p1",
                                "createdAt": "2026-01-01T00:00:00Z",
                                "pictures": [{"picUrl": "https://cdn.ruguoapp.com/a.png"}],
                            }
                        ],
                        "loadMoreKey": None,
                    },
                ),
            ]
            with patch.object(
                sys,
                "argv",
                [
                    "jike",
                    "--token-file",
                    str(tf),
                    "export",
                    "--username",
                    "demo",
                    "-o",
                    str(md_out),
                    "--json-dump",
                    "--checkpoint",
                    str(ckpt_out),
                    "--download-images",
                    "--images-dir",
                    str(imgs_dir),
                ],
            ):
                jike_main()
    finally:
        os.umask(old_umask)

    downloaded_imgs = list(imgs_dir.glob("*.png"))
    assert len(downloaded_imgs) == 1
    for f in (md_out, json_out, ckpt_out, downloaded_imgs[0], tf):
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f"Expected 0600 on {f}"

    # Under standard umask 022, overwriting a pre-existing 0600 file MUST keep 0600
    pre_locked = tmp_path / "locked.md"
    pre_locked.write_text("old", encoding="utf-8")
    os.chmod(pre_locked, 0o600)
    old_umask2 = os.umask(0o022)
    try:
        from jike.export_utils import atomic_write

        atomic_write(pre_locked, "updated")
        save_token_file(tf, TokenPair("acc2", "ref2"))
    finally:
        os.umask(old_umask2)

    assert stat.S_IMODE(pre_locked.stat().st_mode) == 0o600
    assert stat.S_IMODE(tf.stat().st_mode) == 0o600


# ── P1-5: Pure-stdlib PNG QR fallback when Pillow is absent ──────────────


def test_p1_5_stdlib_png_qr_fallback_renders_valid_html_and_ascii():
    raw_png = _matrix_to_png_bytes([[True, False], [False, True]], box_size=4)
    assert raw_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in raw_png and b"IDAT" in raw_png and b"IEND" in raw_png

    # Simulate qrcode installed WITHOUT Pillow (make_image raises ImportError)
    fake_qr_mod = MagicMock()
    qr_obj = MagicMock()
    qr_obj.make_image.side_effect = ImportError("No module named 'PIL'")
    qr_obj.get_matrix.return_value = [
        [True, True, True],
        [True, False, True],
        [True, True, True],
    ]
    fake_qr_mod.QRCode.return_value = qr_obj

    with patch.dict(sys.modules, {"qrcode": fake_qr_mod}):
        rendered = render_qr("jike://page.jk/web?url=test", caption="uuid-310")

    assert rendered.ascii_printed is True
    assert rendered.html_path is not None
    try:
        html_text = rendered.html_path.read_text(encoding="utf-8")
        m = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", html_text)
        assert m is not None
        decoded = base64.b64decode(m.group(1))
        assert decoded.startswith(b"\x89PNG\r\n\x1a\n")
    finally:
        rendered.html_path.unlink(missing_ok=True)


# ── P2-1: Long exports (>5,000 pages and >200,000 checkpoint resume) ─────


def test_p2_1_long_export_5001_pages_and_200001_checkpoint_resume(tmp_path, monkeypatch):
    monkeypatch.setattr("jike.export.RATE_LIMIT_DELAY", 0)

    def page_gen():
        for i in range(1, 5002):
            nxt = f"c_{i}" if i < 5001 else None
            yield ({"data": [{"id": f"p_{i}"}], "loadMoreKey": nxt}, "a", "r")

    gen = page_gen()
    with patch("jike.export.fetch_user_posts", side_effect=lambda *a, **kw: next(gen)):
        posts, _, _ = fetch_all_posts("longuser", "a", "r")
    assert len(posts) == 5001
    assert posts[-1]["id"] == "p_5001"

    # Resume from a checkpoint holding 200,001 posts with a valid remaining cursor
    big_ckpt = tmp_path / "big.ckpt.json"
    initial_posts = [{"id": str(i)} for i in range(200_001)]
    big_ckpt.write_text(
        json.dumps({"username": "longuser", "posts": initial_posts, "loadMoreKey": "cursor_tail"}),
        encoding="utf-8",
    )
    with patch("jike.export.fetch_user_posts", return_value=({"data": [{"id": "200001"}], "loadMoreKey": None}, "a", "r")) as mf:
        resumed, _, _ = fetch_all_posts("longuser", "a", "r", checkpoint_path=big_ckpt, resume=True)
    assert mf.call_count == 1
    assert len(resumed) == 200_002
    assert resumed[-1]["id"] == "200001"


# ── P2-2: Output file path collision preflight ───────────────────────────


def test_p2_2_rejects_colliding_output_checkpoint_and_token_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chosen_tokens = tmp_path / "chosen.json"
    raw_token_bytes = b'{"access_token": "keep_a", "refresh_token": "keep_r"}\n'
    chosen_tokens.write_bytes(raw_token_bytes)

    # 1. --token-file chosen.json with -o chosen.md --json-dump (derives chosen.json!)
    with patch("jike.export.requests.Session") as mock_sess:
        with patch.object(
            sys,
            "argv",
            ["jike", "--token-file", "chosen.json", "export", "--username", "demo", "-o", "chosen.md", "--json-dump"],
        ):
            with pytest.raises(SystemExit) as exc1:
                jike_main()
            assert exc1.value.code == 2
        mock_sess.assert_not_called()
    assert chosen_tokens.read_bytes() == raw_token_bytes

    # 2. --checkpoint day.json (relative) vs -o <abs>/day.md --json-dump
    ckpt = tmp_path / "day.json"
    raw_ckpt_bytes = b'{"username": "demo", "posts": [], "loadMoreKey": "c1"}\n'
    ckpt.write_bytes(raw_ckpt_bytes)
    with patch("jike.export.requests.Session") as mock_sess2:
        with patch.object(
            sys,
            "argv",
            [
                "jike",
                "--token-file",
                str(chosen_tokens),
                "export",
                "--username",
                "demo",
                "--checkpoint",
                "./day.json",
                "-o",
                str(tmp_path / "day.md"),
                "--json-dump",
            ],
        ):
            with pytest.raises(SystemExit) as exc2:
                jike_main()
            assert exc2.value.code == 2
        mock_sess2.assert_not_called()
    assert ckpt.read_bytes() == raw_ckpt_bytes


# ── P2-3: Reject unsupported leading auth flags before `jike auth` ───────


def test_p2_3_leading_token_file_before_auth_errors_cleanly(tmp_path, capsys):
    selected = tmp_path / "selected.json"
    with patch("jike.auth.authenticate") as mock_auth:
        with patch.object(sys, "argv", ["jike", "--token-file", str(selected), "auth"]):
            with pytest.raises(SystemExit) as exc:
                jike_main()
            assert exc.value.code == 2
        mock_auth.assert_not_called()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "auth --out" in captured.err
    assert not selected.exists()


# ── P2-4 & Export 401 refresh persistence + Subdirectory image links ─────


@patch("jike.auth.requests.post")
def test_p2_4_sdk_str_and_path_token_helpers_and_export_http_401_writeback(mock_refresh_post, tmp_path):
    # Verify both str (os.path.expanduser style) and Path work seamlessly
    str_path = str(tmp_path / "sdk_tokens.json")
    save_token_file(str_path, TokenPair("init_a", "init_r"))
    loaded = load_token_file(str_path)
    assert loaded == TokenPair("init_a", "init_r")

    # End-to-end export HTTP 401 refresh write-back (no mocking fetch_all_posts!)
    out_md = tmp_path / "exported.md"
    with patch("jike.export.requests.Session") as mock_sess_cls:
        sess = MagicMock()
        mock_sess_cls.return_value.__enter__.return_value = sess

        def sess_req(method, url, headers=None, **kwargs):
            tok = (headers or {}).get("x-jike-access-token")
            if tok == "init_a":
                return _resp(401, {"error": "expired"})
            assert tok == "rotated_a"
            if "users/profile" in url:
                return _resp(200, {"user": {"username": "demo", "screenName": "Demo"}})
            return _resp(200, {"data": [{"id": "p1", "createdAt": "2026-01-01T00:00:00Z", "content": "ok"}], "loadMoreKey": None})

        sess.request.side_effect = sess_req
        sess.post.return_value = _resp(
            200,
            {},
            headers={"x-jike-access-token": "rotated_a", "x-jike-refresh-token": "rotated_r"},
        )

        with patch.object(
            sys,
            "argv",
            ["jike", "--token-file", str_path, "export", "--username", "demo", "-o", str(out_md)],
        ):
            jike_main()

    mock_refresh_post.assert_not_called()  # export used pooled session.post!
    sess.post.assert_called_once()
    reloaded = load_token_file(Path(str_path))
    assert reloaded == TokenPair("rotated_a", "rotated_r")

    # Subsequent fresh JikeClient initialized from that file uses rotated_a directly
    next_sess = MagicMock()
    next_sess.request.return_value = _resp(200, {"data": []})
    next_client = JikeClient(reloaded, session=next_sess)
    next_client.feed()
    assert next_sess.request.call_args[1]["headers"]["x-jike-access-token"] == "rotated_a"


@patch("jike.export_utils.requests.get")
def test_subdirectory_markdown_resolves_downloaded_images_accurately(mock_img_get, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tf = tmp_path / "t.json"
    save_token_file(tf, TokenPair("a", "r"))

    def make_img_resp(*_a, **_kw):
        r = MagicMock()
        r.__enter__.return_value = r
        r.__exit__.return_value = None
        r.status_code = 200
        r.headers = {"Content-Type": "image/png", "Content-Length": "3"}
        r.iter_content.return_value = [b"img"]
        r.raise_for_status.return_value = None
        return r

    mock_img_get.side_effect = make_img_resp

    for case_idx, extra_args in enumerate(([], ["--images-dir", "archive/images"]), 1):
        md_rel = Path("archive") / f"ok_{case_idx}.md"
        with patch("jike.export.requests.Session") as mock_sess_cls:
            sess = MagicMock()
            mock_sess_cls.return_value.__enter__.return_value = sess
            sess.request.side_effect = [
                _resp(200, {"user": {"username": "demo", "screenName": "Demo"}}),
                _resp(
                    200,
                    {
                        "data": [
                            {
                                "id": f"p{case_idx}",
                                "createdAt": "2026-01-01T00:00:00Z",
                                "pictures": [{"picUrl": f"https://cdn.ruguoapp.com/sub_{case_idx}.png"}],
                            }
                        ],
                        "loadMoreKey": None,
                    },
                ),
            ]
            with patch.object(
                sys,
                "argv",
                ["jike", "--token-file", str(tf), "export", "--username", "demo", "-o", str(md_rel), "--download-images", *extra_args],
            ):
                jike_main()

        md_content = (tmp_path / md_rel).read_text(encoding="utf-8")
        match = re.search(r"!\[img\]\(([^)]+)\)", md_content)
        assert match is not None, md_content
        linked_rel = match.group(1)
        resolved_img = (tmp_path / md_rel).parent / linked_rel
        assert resolved_img.is_file(), f"Broken relative image link {linked_rel!r} from {md_rel} -> {resolved_img}"
        assert resolved_img.read_bytes() == b"img"

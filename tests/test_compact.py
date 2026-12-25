"""Tests for concise --compact response projections and CLI wiring."""

import json
from unittest.mock import MagicMock, patch

from jike import compact_response
from jike.client_cli import main


def test_compact_profile_strips_private_pii_and_ui_bloat():
    raw = {
        "user": {
            "id": "u-1",
            "username": "UUID-1",
            "screenName": "Alice",
            "bio": "Builder",
            "isVerified": True,
            "verifyMessage": "Creator",
            "mobilePhoneNumber": "+8613800138000",
            "wechatOpenId": "wx-open",
            "wechatUnionId": "wx-union",
            "weiboUid": "wb-1",
            "birthday": "1999-01-01",
            "medals": [{"id": "m1"}],
            "decorations": {"frame": "gold"},
            "statsCount": {
                "followedCount": 120,
                "followingCount": 15,
                "liked": 900,
                "highlightedPersonalUpdates": 7,
                "topicSubscribed": 99,
            },
        }
    }

    result = compact_response("profile", raw)
    assert result == {
        "user": {
            "username": "UUID-1",
            "screenName": "Alice",
            "id": "u-1",
            "bio": "Builder",
            "verified": True,
            "verifyMessage": "Creator",
            "stats": {"followers": 120, "following": 15, "likes": 900, "featuredPosts": 7},
        }
    }
    text = json.dumps(result)
    for forbidden in ("mobilePhoneNumber", "wechatOpenId", "wechatUnionId", "weiboUid", "birthday", "medals"):
        assert forbidden not in text


def test_compact_feed_handles_posts_reposts_and_personal_updates():
    raw = {
        "data": [
            {
                "id": "p1",
                "type": "ORIGINAL_POST",
                "createdAt": "2026-12-21T00:00:00Z",
                "content": "Hello Jike",
                "likeCount": 10,
                "commentCount": 2,
                "repostCount": 1,
                "shareCount": 0,
                "readTrackInfo": {"huge": "blob"},
                "rollouts": {"x": 1},
                "user": {"username": "u1", "screenName": "Bob", "decorations": {}},
                "topic": {"id": "t1", "content": "AI", "subscribersCount": 5000, "tabs": ["a", "b"]},
                "pictures": [{"picUrl": "https://cdnv2.ruguoapp.com/a.png", "width": 1000, "cropperPosX": 0.5}],
                "linkInfo": {"title": "Site", "linkUrl": "https://example.com", "pictureUrl": "x"},
            },
            {
                "id": "r1",
                "type": "REPOST",
                "createdAt": "2026-12-21T01:00:00Z",
                "content": "Agreed",
                "user": {"username": "u2", "screenName": "Cara"},
                "target": {
                    "id": "orig1",
                    "type": "ORIGINAL_POST",
                    "content": "Original thought",
                    "user": {"username": "u1", "screenName": "Bob"},
                    "target": {"id": "too-deep"},
                },
            },
            {
                "id": "pu1",
                "type": "PERSONAL_UPDATE",
                "action": "FOLLOWED",
                "createdAt": "2026-12-21T02:00:00Z",
                "users": [{"username": "u1", "screenName": "Bob", "extra": 1}],
                "targetUsers": [{"username": "u3", "screenName": "Dan", "extra": 2}],
            },
        ],
        "loadMoreKey": {"lastId": "r1"},
    }

    result = compact_response("feed", raw)
    assert result["loadMoreKey"] == {"lastId": "r1"}
    assert len(result["data"]) == 3
    p1, r1, pu1 = result["data"]
    assert p1["author"] == {"username": "u1", "screenName": "Bob"}
    assert p1["topic"] == {"id": "t1", "content": "AI", "subscribersCount": 5000}
    assert p1["pictures"] == ["https://cdnv2.ruguoapp.com/a.png"]
    assert p1["link"] == {"title": "Site", "url": "https://example.com"}
    assert p1["stats"] == {"likes": 10, "comments": 2, "reposts": 1, "shares": 0}
    assert "readTrackInfo" not in p1
    assert r1["target"]["id"] == "orig1"
    assert "target" not in r1["target"]
    assert pu1["action"] == "FOLLOWED"
    assert pu1["targetUsers"] == [{"username": "u3", "screenName": "Dan"}]


def test_compact_search_drops_section_chrome_and_keeps_topics_and_users():
    raw = {
        "data": [
            {"type": "SECTION_HEADER", "title": "Users"},
            {"type": "USER_SECTION", "items": [{"username": "u1", "screenName": "Bob", "following": False}]},
            {"type": "SECTION_FOOTER", "content": "More"},
            {"type": "TOPIC", "id": "t1", "content": "AI", "briefIntro": "All about AI", "subscribersCount": 10},
        ],
        "loadMoreKey": {"skip": 3},
    }
    result = compact_response("search", raw)
    assert [item["type"] for item in result["data"]] == ["USER_SECTION", "TOPIC"]
    assert result["data"][0]["users"][0]["following"] is False
    assert result["data"][1] == {"type": "TOPIC", "id": "t1", "content": "AI", "subscribersCount": 10, "intro": "All about AI"}
    assert result["loadMoreKey"] == {"skip": 3}


def test_compact_notifications_preserves_nested_cursor_and_action_reference():
    raw = {
        "unread": {"unreadCount": 2},
        "list": {
            "data": [
                {
                    "id": "n1",
                    "type": "COMMENT_PERSONAL_UPDATE",
                    "actionType": "COMMENT",
                    "createdAt": "2026-12-21T03:00:00Z",
                    "stoppable": True,
                    "actionItem": {
                        "id": "c1",
                        "type": "COMMENT",
                        "content": "Nice!",
                        "targetId": "p1",
                        "targetType": "ORIGINAL_POST",
                        "users": [{"username": "u1", "screenName": "Bob", "medals": []}],
                        "usersCount": 1,
                    },
                    "referenceItem": {"id": "p1", "type": "ORIGINAL_POST", "content": "My post", "status": "NORMAL"},
                }
            ],
            "loadMoreKey": {"lastNotificationId": "n1"},
        },
    }
    result = compact_response("notifications", raw)
    assert result["unread"] == {"unreadCount": 2}
    assert result["list"]["loadMoreKey"] == {"lastNotificationId": "n1"}
    item = result["list"]["data"][0]
    assert item["action"]["content"] == "Nice!"
    assert item["action"]["users"] == [{"username": "u1", "screenName": "Bob"}]
    assert item["reference"] == {"id": "p1", "type": "ORIGINAL_POST", "content": "My post"}


@patch("jike.client.requests.request")
def test_cli_compact_works_before_and_after_subcommand(mock_request, capsys):
    payload = {
        "data": [{"id": "p1", "type": "ORIGINAL_POST", "content": "hi", "readTrackInfo": {"noise": 1}}],
        "loadMoreKey": None,
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = json.dumps(payload).encode("utf-8")
    mock_resp.json.return_value = payload
    mock_request.return_value = mock_resp

    for argv in (
        ["--access-token", "a", "--refresh-token", "r", "--compact", "feed"],
        ["--access-token", "a", "--refresh-token", "r", "feed", "--compact"],
    ):
        main(argv)
        out = json.loads(capsys.readouterr().out)
        assert out == {"data": [{"id": "p1", "type": "ORIGINAL_POST", "content": "hi"}], "loadMoreKey": None}

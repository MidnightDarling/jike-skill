"""Compact response projections for concise LLM and human consumption."""

from typing import Any, Optional

_UI_CHROME_TYPES = {"SECTION_HEADER", "SECTION_FOOTER"}


def _drop_empty(mapping: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mapping.items() if v is not None and v != "" and v != [] and v != {}}


def _compact_author(user: Any) -> Optional[dict[str, Any]]:
    if not isinstance(user, dict):
        return None
    out = _drop_empty(
        {
            "username": user.get("username"),
            "screenName": user.get("screenName"),
        }
    )
    return out or None


def _compact_stats_count(stats: Any) -> Optional[dict[str, Any]]:
    if not isinstance(stats, dict):
        return None
    out = _drop_empty(
        {
            "followers": stats.get("followedCount"),
            "following": stats.get("followingCount"),
            "likes": stats.get("liked"),
            "featuredPosts": stats.get("highlightedPersonalUpdates"),
        }
    )
    return out or None


def _compact_user(user: Any) -> Optional[dict[str, Any]]:
    """Project public profile/user fields while stripping private PII and UI metadata."""
    if not isinstance(user, dict):
        return None
    out = _drop_empty(
        {
            "username": user.get("username"),
            "screenName": user.get("screenName"),
            "id": user.get("id"),
            "bio": user.get("bio") or user.get("briefIntro"),
            "verified": True if user.get("isVerified") else None,
            "verifyMessage": user.get("verifyMessage"),
            "following": user.get("following") if isinstance(user.get("following"), bool) else None,
            "stats": _compact_stats_count(user.get("statsCount")),
        }
    )
    return out or None


def _compact_topic(topic: Any) -> Optional[dict[str, Any]]:
    if not isinstance(topic, dict):
        return None
    out = _drop_empty(
        {
            "id": topic.get("id") or topic.get("topicId"),
            "content": topic.get("content"),
            "subscribersCount": topic.get("subscribersCount"),
        }
    )
    return out or None


def _compact_pictures(pictures: Any) -> list[str]:
    if not isinstance(pictures, list):
        return []
    urls: list[str] = []
    for pic in pictures:
        if not isinstance(pic, dict):
            continue
        url = pic.get("picUrl") or pic.get("middlePicUrl") or pic.get("thumbnailUrl")
        if isinstance(url, str) and url:
            urls.append(url)
    return urls


def _compact_link(link_info: Any) -> Optional[dict[str, Any]]:
    if not isinstance(link_info, dict):
        return None
    url = link_info.get("linkUrl")
    if not isinstance(url, str) or not url:
        return None
    return _drop_empty({"title": link_info.get("title"), "url": url})


def _compact_video(video: Any) -> Optional[dict[str, Any]]:
    """Posts describe a video by its cover picture and length, without a playable address."""
    if not isinstance(video, dict) or not video:
        return None
    image = video.get("image") if isinstance(video.get("image"), dict) else {}
    return _drop_empty(
        {
            "type": video.get("type") or "VIDEO",
            "cover": image.get("picUrl") or image.get("thumbnailUrl"),
            "duration": video.get("duration"),
        }
    )


def _compact_post_stats(item: dict[str, Any]) -> Optional[dict[str, int]]:
    mapping = {
        "likes": item.get("likeCount"),
        "comments": item.get("commentCount"),
        "reposts": item.get("repostCount"),
        "shares": item.get("shareCount"),
    }
    stats = {k: v for k, v in mapping.items() if isinstance(v, int) and not isinstance(v, bool)}
    return stats or None


def _compact_item(item: Any, *, depth: int = 0) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    item_type = item.get("type")
    if item_type in _UI_CHROME_TYPES:
        return None
    if item_type == "TOPIC":
        out = _compact_topic(item) or {}
        out["type"] = "TOPIC"
        intro = item.get("briefIntro") or item.get("intro")
        if intro:
            out["intro"] = intro
        return out
    if item_type == "USER_SECTION":
        users = [_compact_user(u) for u in (item.get("items") or [])]
        clean_users = [u for u in users if u is not None]
        return {"type": "USER_SECTION", "users": clean_users} if clean_users else None
    if item_type == "PERSONAL_UPDATE" and "content" not in item:
        users = [a for u in (item.get("users") or []) if (a := _compact_author(u)) is not None]
        targets = [a for u in (item.get("targetUsers") or []) if (a := _compact_author(u)) is not None]
        return _drop_empty(
            {
                "id": item.get("id"),
                "type": item_type,
                "action": item.get("action"),
                "createdAt": item.get("createdAt"),
                "users": users,
                "targetUsers": targets,
            }
        )

    target_obj = None
    if depth < 1 and isinstance(item.get("target"), dict):
        target_obj = _compact_item(item["target"], depth=depth + 1)

    return _drop_empty(
        {
            "id": item.get("id"),
            "type": item_type,
            "createdAt": item.get("createdAt"),
            "author": _compact_author(item.get("user")),
            "topic": _compact_topic(item.get("topic")),
            "content": item.get("content"),
            "pictures": _compact_pictures(item.get("pictures")),
            "video": _compact_video(item.get("video")),
            "link": _compact_link(item.get("linkInfo")),
            "stats": _compact_post_stats(item),
            "target": target_obj,
        }
    )


def _compact_notification(item: Any) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    act = item.get("actionItem") if isinstance(item.get("actionItem"), dict) else {}
    ref = item.get("referenceItem") if isinstance(item.get("referenceItem"), dict) else {}
    users = [a for u in (act.get("users") or []) if (a := _compact_author(u)) is not None]
    action_out = _drop_empty(
        {
            "id": act.get("id"),
            "type": act.get("type"),
            "content": act.get("content"),
            "targetId": act.get("targetId"),
            "targetType": act.get("targetType"),
            "pictures": _compact_pictures(act.get("pictures")),
            "users": users,
            "usersCount": act.get("usersCount"),
        }
    )
    ref_out = _drop_empty(
        {
            "id": ref.get("id"),
            "type": ref.get("type"),
            "content": ref.get("content"),
        }
    )
    return _drop_empty(
        {
            "id": item.get("id"),
            "type": item.get("type"),
            "actionType": item.get("actionType"),
            "createdAt": item.get("createdAt"),
            "action": action_out,
            "reference": ref_out,
        }
    )


def compact_response(command: str, payload: Any) -> Any:
    """Return a concise, noise-free projection of a Jike CLI/API response."""
    if not isinstance(payload, dict):
        return payload

    if command in {"feed", "user-posts", "search"}:
        raw_items = payload.get("data")
        if not isinstance(raw_items, list):
            return payload
        items = [c for it in raw_items if (c := _compact_item(it)) is not None]
        return {"data": items, "loadMoreKey": payload.get("loadMoreKey")}

    if command == "get-post":
        data = payload.get("data")
        if isinstance(data, dict):
            return {"data": _compact_item(data)}
        return _compact_item(payload) or payload

    if command == "profile":
        user = payload.get("user")
        if isinstance(user, dict):
            return {"user": _compact_user(user)}
        return _compact_user(payload) or payload

    if command in {"followers", "following"}:
        raw_users = payload.get("data")
        if not isinstance(raw_users, list):
            return payload
        users = [u for raw in raw_users if (u := _compact_user(raw)) is not None]
        return {"data": users, "loadMoreKey": payload.get("loadMoreKey")}

    if command == "notifications":
        raw_list = payload.get("list")
        if not isinstance(raw_list, dict) or not isinstance(raw_list.get("data"), list):
            return payload
        items = [n for raw in raw_list["data"] if (n := _compact_notification(raw)) is not None]
        return {
            "unread": payload.get("unread"),
            "list": {"data": items, "loadMoreKey": raw_list.get("loadMoreKey")},
        }

    return payload

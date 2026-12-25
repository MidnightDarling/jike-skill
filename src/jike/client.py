"""Jike HTTP API client with thread-safe 401 refresh and 429 Retry-After handling."""

import math
from threading import Lock
import time
from typing import Any, Callable, Optional
from urllib.parse import quote

import requests

from .auth import refresh_tokens
from .types import API_BASE, DEFAULT_HEADERS, JikeResponse, REQUEST_TIMEOUT_SEC, TokenPair

TokenCallback = Callable[[TokenPair], None]


def _quoted(value: str) -> str:
    return quote(str(value), safe="")


def _retry_after(resp: requests.Response) -> float:
    try:
        parsed = float(resp.headers.get("Retry-After", "1"))
        if not math.isfinite(parsed):
            return 1.0
        return min(max(parsed, 0.0), 30.0)
    except ValueError:
        return 1.0


class JikeClient:
    """Jike API client.

    Note: ``_refresh_lock`` serializes token refreshes across threads, while an
    injected ``requests.Session`` should not be shared across threads without
    external synchronization (per ``requests`` library thread-safety rules).
    """

    def __init__(
        self,
        tokens: TokenPair,
        on_tokens_changed: Optional[TokenCallback] = None,
        session: Optional[requests.Session] = None,
    ):
        self._tokens = tokens
        self._on_tokens_changed = on_tokens_changed
        self._session = session
        self._refresh_lock = Lock()

    @property
    def tokens(self) -> TokenPair:
        return self._tokens

    def _headers(
        self,
        method: str = "POST",
        access_token: Optional[str] = None,
    ) -> dict[str, str]:
        token = self._tokens.access_token if access_token is None else access_token
        hdrs = {
            **DEFAULT_HEADERS,
            "x-jike-access-token": token,
        }
        if method.upper() != "GET":
            hdrs["Content-Type"] = "application/json"
        return hdrs

    def _request(
        self,
        method: str,
        path: str,
        retry_on_401: bool = True,
        retry_on_429: bool = True,
        **kwargs,
    ) -> JikeResponse:
        sent_tokens = self._tokens
        headers = self._headers(method=method, access_token=sent_tokens.access_token)
        extra_headers = kwargs.pop("headers", None)
        if extra_headers:
            headers.update(extra_headers)
        timeout = kwargs.pop("timeout", REQUEST_TIMEOUT_SEC)

        requester = self._session.request if self._session is not None else requests.request
        resp = requester(
            method,
            f"{API_BASE}{path}",
            headers=headers,
            timeout=timeout,
            **kwargs,
        )
        if resp.status_code == 401 and retry_on_401:
            self._refresh(previous_access_token=sent_tokens.access_token)
            return self._request(
                method,
                path,
                retry_on_401=False,
                retry_on_429=retry_on_429,
                headers=extra_headers,
                timeout=timeout,
                **kwargs,
            )
        if resp.status_code == 429 and retry_on_429:
            time.sleep(_retry_after(resp))
            return self._request(
                method,
                path,
                retry_on_401=retry_on_401,
                retry_on_429=False,
                headers=extra_headers,
                timeout=timeout,
                **kwargs,
            )
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    def _refresh(self, previous_access_token: Optional[str] = None) -> None:
        with self._refresh_lock:
            if previous_access_token is not None and self._tokens.access_token != previous_access_token:
                return
            before = self._tokens
            self._tokens = refresh_tokens(before, session=self._session)
            if self._on_tokens_changed and self._tokens != before:
                self._on_tokens_changed(self._tokens)

    def feed(self, limit: int = 20, load_more_key: Optional[Any] = None) -> JikeResponse:
        body: dict[str, object] = {"limit": limit}
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/personalUpdate/followingUpdates", json=body)

    def get_post(self, post_id: str) -> JikeResponse:
        return self._request("GET", f"/1.0/originalPosts/get?id={_quoted(post_id)}")

    def create_post(
        self,
        content: str,
        picture_keys: Optional[list[str]] = None,
        topic_id: Optional[str] = None,
        link_info: Optional[dict[str, str]] = None,
    ) -> JikeResponse:
        body: dict[str, object] = {"content": content, "pictureKeys": picture_keys or []}
        if topic_id is not None:
            if not topic_id.strip():
                raise ValueError("topic_id must not be empty (omit it to post outside any topic)")
            # Other clients found that `topicIds` is answered with HTTP 400 and this field works.
            body["submitToTopic"] = topic_id
            body["syncToPersonalUpdate"] = True
        if link_info:
            body["linkInfo"] = link_info
        return self._request("POST", "/1.0/originalPosts/create", json=body)

    def delete_post(self, post_id: str) -> JikeResponse:
        return self._request("POST", "/1.0/originalPosts/remove", json={"id": post_id})

    def add_comment(
        self,
        post_id: str,
        content: str,
        target_type: str = "ORIGINAL_POST",
    ) -> JikeResponse:
        return self._request(
            "POST",
            "/1.0/comments/add",
            json={
                "targetType": target_type,
                "targetId": post_id,
                "content": content,
                "syncToPersonalUpdates": False,
                "pictureKeys": [],
                "force": False,
            },
        )

    def delete_comment(
        self,
        comment_id: str,
        target_type: str = "ORIGINAL_POST",
    ) -> JikeResponse:
        return self._request(
            "POST",
            "/1.0/comments/remove",
            json={"id": comment_id, "targetType": target_type},
        )

    def search(
        self,
        keyword: str,
        limit: int = 20,
        load_more_key: Optional[Any] = None,
    ) -> JikeResponse:
        body: dict[str, object] = {"keyword": keyword, "limit": limit}
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/search/integrate", json=body)

    def user_posts(
        self,
        username: str,
        limit: Optional[int] = 20,
        load_more_key: Optional[Any] = None,
    ) -> JikeResponse:
        body: dict[str, object] = {"username": username}
        if limit is not None:
            body["limit"] = limit
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/personalUpdate/single", json=body)

    def profile(self, username: Optional[str] = None) -> JikeResponse:
        """Another user's profile, or your own private one when ``username`` is omitted."""
        if username is None:
            return self._request("GET", "/1.0/users/profile")
        if not username.strip():
            raise ValueError("username must not be empty")
        return self._request("GET", f"/1.0/users/profile?username={_quoted(username)}")

    def followers(
        self,
        username: Optional[str] = None,
        load_more_key: Optional[Any] = None,
        *,
        limit: Optional[int] = None,
        user_id: Optional[str] = None,
    ) -> JikeResponse:
        target = username if username is not None else user_id
        if not target:
            raise ValueError("username is required")
        body: dict[str, object] = {"username": target}
        if limit is not None:
            body["limit"] = limit
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/userRelation/getFollowerList", json=body)

    def following(
        self,
        username: Optional[str] = None,
        load_more_key: Optional[Any] = None,
        *,
        limit: Optional[int] = None,
        user_id: Optional[str] = None,
    ) -> JikeResponse:
        target = username if username is not None else user_id
        if not target:
            raise ValueError("username is required")
        body: dict[str, object] = {"username": target}
        if limit is not None:
            body["limit"] = limit
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/userRelation/getFollowingList", json=body)

    def unread_notifications(self) -> JikeResponse:
        return self._request("GET", "/1.0/notifications/unread")

    def list_notifications(self, load_more_key: Optional[Any] = None) -> JikeResponse:
        body: dict[str, object] = {}
        if load_more_key:
            body["loadMoreKey"] = load_more_key
        return self._request("POST", "/1.0/notifications/list", json=body)

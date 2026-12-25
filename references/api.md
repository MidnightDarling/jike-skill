# Jike API Reference

Base URL: `https://api.ruguoapp.com`

## Required Headers

All requests must include:

| Header | Value |
|--------|-------|
| `Origin` | `https://web.okjike.com` |
| `User-Agent` | Mobile Safari UA string |
| `Accept` | `application/json, text/plain, */*` |
| `DNT` | `1` |
| `Content-Type` | `application/json` (POST only) |

Authenticated requests add: `x-jike-access-token: <token>`

---

## Authentication

### Create Session

```
POST /sessions.create
```

Response:
```json
{ "uuid": "c075565c-3538-40c7-a714-a00bc3a7f6b5" }
```

### QR Code Payload Format

```
jike://page.jk/web?url=https%3A%2F%2Fwww.okjike.com%2Faccount%2Fscan%3Fuuid%3D<uuid>&displayHeader=false&displayFooter=false
```

### Poll Confirmation

```
GET /sessions.wait_for_confirmation?uuid=<uuid>
```

- `200` — Success. Body (or headers) contains `access_token` and `refresh_token`. `authenticate()` then immediately calls `/app_auth_tokens.refresh` once to normalize tokens before returning.
- `400` — `SESSION_IN_WRONG_STATUS`, keep polling (`1s` interval, `60s` per-poll timeout, `180s` overall deadline; aborts early on `403`/`404`/`410` or 3 consecutive `5xx` errors).

### Refresh Tokens

```
POST /app_auth_tokens.refresh
Header: x-jike-refresh-token: <refresh_token>
Body: {}
```

Response headers (or JSON body) contain refreshed `x-jike-access-token` and `x-jike-refresh-token`. The client checks JSON body keys (`x-jike-*-token`, then `*_token`) first, then response headers, falling back to the previous token if a field is omitted.

---

## Feed

### Following Feed

```
POST /1.0/personalUpdate/followingUpdates
Header: x-jike-access-token: <token>
Body: { "limit": 20, "loadMoreKey": "<optional>" }
```

### Single Post Detail (alternate)

```
POST /1.0/personalUpdate/single
Body: { "id": "<postId>" }
```

Note: `POST /1.0/personalUpdate/single` is the active endpoint for paginated
user post history (`user_posts` and `jike export`, using `{"username": ...}`).
Single-post detail lookup uses `GET /1.0/originalPosts/get?id=<postId>`.

---

## Posts

### Get Post

```
GET /1.0/originalPosts/get?id=<postId>
```

### Create Post

```
POST /1.0/originalPosts/create
Body: {
  "content": "Hello world",
  "pictureKeys": [],
  "submitToTopic": "<topicId>",
  "syncToPersonalUpdate": true,
  "linkInfo": {}
}
```

`pictureKeys`, `submitToTopic`, `syncToPersonalUpdate`, and `linkInfo` are
optional. `JikeClient.create_post(...)` and `jike post` take pictures, a topic,
and a link (`--picture-keys`, `--topic-id`, `--link-title`, `--link-url`), and
send `"syncToPersonalUpdate": true` with every topic post.

`submitToTopic` takes one topic (圈子) id, which is the `id` of a
`"type": "TOPIC"` search result. According to public clients that tested it,
`topicIds` and `topics` are answered with `400`, and `topicId` is ignored.

### Delete Post

```
POST /1.0/originalPosts/remove
Body: { "id": "<postId>" }
```

---

## Comments

### Add Comment

```
POST /1.0/comments/add
Body: {
  "targetType": "ORIGINAL_POST",  // or "REPOST"
  "targetId": "<postId>",
  "content": "Nice post!",
  "syncToPersonalUpdates": false,
  "pictureKeys": [],
  "force": false
}
```

### Remove Comment

```
POST /1.0/comments/remove
Body: {
  "id": "<commentId>",
  "targetType": "ORIGINAL_POST"  // or "REPOST"
}
```

---

## Search

### Integrated Search

```
POST /1.0/search/integrate
Body: {
  "keyword": "AI",
  "limit": 20,
  "loadMoreKey": "<optional>"
}
```

---

## User Posts

### List User Posts (Paginated)

```
POST /1.0/personalUpdate/single
Body: {
  "username": "<username>",
  "limit": 20,                              // optional
  "loadMoreKey": { "lastId": "<post_id>" }  // optional, from previous response
}
```

Response:
```json
{
  "success": true,
  "data": [ { "id": "...", "type": "ORIGINAL_POST", "content": "...", "createdAt": "...", "pictures": [...], "topic": {...}, "linkInfo": {...}, "target": {...} }, ... ],
  "loadMoreKey": { "lastId": "<next_page_cursor>" }
}
```

Notes:
- `JikeClient.user_posts()` sends `limit` by default (`20`), and omits `limit` when `limit=None` (used by `jike export` so the server returns its full default page size)
- `loadMoreKey` is `null`, empty, or absent when no more posts exist
- `loadMoreKey` is typically an object `{"lastId": "..."}` (accepted by `--load-more-key` as a JSON string across all paginated CLI commands)
- `type` is commonly `ORIGINAL_POST` or `REPOST`
- `target` field holds the referenced original post on `REPOST` items as well as quote-style `ORIGINAL_POST` items
- `pictures` is an array of objects with `picUrl`, `middlePicUrl`, `thumbnailUrl`. Photos taken on an iPhone have a `.heic` path that the CDN serves as JPEG
- `video` is present on video posts, with a cover in `image.picUrl` and a `duration`, but no playable address
- `createdAt` is UTC (`2026-01-01T00:00:00.000Z`)

---

## Users

### User Profile

```
GET /1.0/users/profile                    # authenticated user's own profile
GET /1.0/users/profile?username=<username>
```

### Followers

```
POST /1.0/userRelation/getFollowerList
Body: { "username": "<username>", "limit": 20, "loadMoreKey": "<optional>" }
```

### Following

```
POST /1.0/userRelation/getFollowingList
Body: { "username": "<username>", "limit": 20, "loadMoreKey": "<optional>" }
```

---

## Notifications

### Unread Count

```
GET /1.0/notifications/unread
```

### Notification List

```
POST /1.0/notifications/list
Body: { "loadMoreKey": "<optional>" }
```

---

## Error Handling

| Status | Meaning | Action |
|--------|---------|--------|
| `200` | Success | Process response |
| `400` | Bad request / polling | Retry during QR poll or check params |
| `401` | Token expired | Refresh via `app_auth_tokens.refresh`, retry once; if the refresh is refused too, log in again with `jike auth --out ~/.jike/tokens.json` |
| `403` | Forbidden | Check permissions |
| `404` | Not found | Verify resource ID |
| `429` | Rate limited | Sleep `Retry-After` seconds (clamped to `0..30s`, default `1s`), retry once |

Default timeouts: `15s` per API request, `60s` per QR long-poll request, and `30s` socket read / `60s` total transfer deadline per downloaded export image.

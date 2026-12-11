"""Social post pages: feed filters, cards, detail, comments and post editor.

Phase 2 builders work on plain backend dictionaries (Post / PostComment shaped)
and never touch the network.  Feed pagination is delegated to the runtime; the
builders only render the current page and expose a stable, index-based action
list so ``p open <id>`` can address rows.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .common import (
    MediaCollector,
    as_int,
    as_text,
    make_page,
    object_ref,
    page_location,
    page_status,
    text_block,
    truncate_display,
)

NAV = "Ayla   主页   语音   直播   [帖子]   桌游       搜索   我"

POST_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("hot", "热门"),
    ("public", "公开"),
    ("friends", "好友"),
    ("mine", "我的"),
)
_POST_FILTER_LABELS = dict(POST_FILTERS)


# ---------------------------------------------------------------------------
# Small helpers shared by the social pages
# ---------------------------------------------------------------------------


def format_when(value: Any) -> str:
    """Deterministic local timestamp (MM-DD HH:MM) for cards and comments."""
    if not value:
        return "--"
    raw = str(value)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.strftime("%m-%d %H:%M")
    except ValueError:
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", raw)
        if match:
            return f"{match.group(2)}-{match.group(3)} {match.group(4)}:{match.group(5)}"
        return raw[:16]


def format_date(value: Any) -> str:
    if not value:
        return "--"
    raw = str(value)
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        match = re.search(r"(\d{4}-\d{2}-\d{2})", raw)
        return match.group(1) if match else raw[:10]


def clean_line(value: Any) -> str:
    return re.sub(r"\s+", " ", as_text(value)).strip()


def display_name(user: Any, fallback: str = "未知用户") -> str:
    if not isinstance(user, dict):
        return fallback
    return (
        as_text(user.get("nickname")).strip()
        or as_text(user.get("username")).strip()
        or as_text(user.get("name")).strip()
        or as_text(user.get("display_name")).strip()
        or as_text(user.get("label")).strip()
        or fallback
    )


_GENERIC_OWNER_NAMES = {"用户", "未知用户", "匿名", "anonymous", "user"}


def owner_label(owner: Any) -> str:
    """Best available label for a user id or partial user dict."""
    if isinstance(owner, dict):
        name = display_name(owner, "")
        if name and name not in _GENERIC_OWNER_NAMES:
            return name
        for key in ("id", "user_id", "username"):
            value = as_text(owner.get(key)).strip()
            if value and value not in _GENERIC_OWNER_NAMES:
                return value
        if name:
            return name
    elif owner is not None:
        value = as_text(owner).strip()
        if value:
            return value
    return "用户"


def author_name(post: Any) -> str:
    post = dict(post or {})
    author = post.get("author")
    if isinstance(author, dict):
        name = display_name(author, "")
        if name:
            return name
    return as_text(post.get("author_nickname")).strip() or as_text(post.get("author_id")) or "未知用户"


def visibility_labels(item: Any) -> list[str]:
    """Mirror web/src/utils/visibility.ts labels."""
    if not isinstance(item, dict):
        return []
    visibility = as_text(item.get("visibility"))
    labels: list[str] = []
    if visibility == "public":
        labels.append("公开")
    elif visibility == "friends":
        labels.append("好友")
    names = item.get("allowed_group_names") or []
    if isinstance(names, list):
        labels.extend(as_text(name) for name in names if as_text(name).strip())
    elif names:
        labels.append(as_text(names))
    if not labels and visibility == "group":
        group_name = as_text(item.get("group_name")).strip()
        labels.append(group_name or "群可见")
    if not labels:
        return []
    return labels


def filter_tabs(options: Iterable[tuple[str, str]], active: str) -> str:
    parts: list[str] = []
    for key, label in options:
        parts.append(f"[{label}]" if key == active else label)
    return "   ".join(parts)


def post_media_markers(post: dict[str, Any], media: MediaCollector) -> str:
    pieces: list[str] = []
    for image in post.get("images") or []:
        image = dict(image or {})
        descriptor = image.get("media")
        if not isinstance(descriptor, dict):
            continue
        if as_text(descriptor.get("kind")) == "video":
            pieces.append("[视频]")
        else:
            pieces.append(media.image(descriptor.get("media_id"), descriptor))
    return " ".join(pieces)


def comment_media_markers(comment: dict[str, Any], media: MediaCollector) -> str:
    descriptors: list[dict[str, Any]] = []
    images = comment.get("images") or []
    if isinstance(images, list) and images:
        descriptors.extend(dict(item or {}) for item in images if isinstance(item, dict))
    if not descriptors and isinstance(comment.get("media"), dict):
        descriptors.append(dict(comment["media"]))
    pieces: list[str] = []
    for descriptor in descriptors:
        if as_text(descriptor.get("kind")) == "video":
            pieces.append("[视频]")
        else:
            pieces.append(media.image(descriptor.get("media_id"), descriptor))
    return " ".join(pieces)


def _stats_line(post: dict[str, Any]) -> str:
    parts: list[str] = []
    if post.get("comment_count") is not None:
        parts.append(f"评论 {as_int(post.get('comment_count'))}")
    if post.get("view_count") is not None:
        parts.append(f"浏览 {as_int(post.get('view_count'))}")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Posts hub / mine / user posts
# ---------------------------------------------------------------------------


def _post_row(index: int, post: dict[str, Any], width: int, media: MediaCollector) -> list[dict[str, Any]]:
    when = format_when(post.get("created_at"))
    tags = visibility_labels(post)
    key = as_text(post.get("id"))
    head = f"{object_ref('帖子', key, index)} {author_name(post)}  {when}"
    if tags:
        head += "  [" + "·".join(tags) + "]"
    lines = [text_block(head)]

    title = as_text(post.get("title")).strip()
    if title:
        lines.append(text_block(truncate_display(title, max(10, width - 8)), indent="    "))

    body = clean_line(post.get("body"))
    if body:
        lines.append(text_block(truncate_display(body, max(10, width - 8)), indent="    "))

    markers = post_media_markers(post, media)
    if markers:
        lines.append(text_block(markers, indent="    "))

    stats = _stats_line(post)
    if stats:
        lines.append(text_block(stats, indent="    "))
    return lines


def _resolve_hub_context(
    filter_name: str,
    scope: str | None,
    owner: dict[str, Any] | None,
    group: dict[str, Any] | None,
    title: str | None,
) -> tuple[str, str, str, bool]:
    """Return (route, page_title, header_title, dedicated)."""
    if isinstance(group, dict):
        group_id = as_text(group.get("id")) or "group"
        group_title = as_text(group.get("title")).strip() or "群"
        return f"/group/{group_id}/posts", "群帖子", f"群「{group_title}」› 帖子", True
    if owner is not None:
        if isinstance(owner, dict):
            owner_id = as_text(owner.get("id")) or as_text(owner.get("user_id")) or "user"
        else:
            owner_id = as_text(owner) or "user"
        owner_name = owner_label(owner)
        return f"/user/{owner_id}/posts", f"{owner_name}的帖子", f"{owner_name} 的帖子", True
    if scope == "mine" or filter_name == "mine":
        return "/posts/mine", "我的帖子", "我的帖子", True
    if title:
        return "/posts", title, title, False
    return "/posts", "帖子", "帖子", False


def build_posts_hub(
    posts: list[dict[str, Any]],
    badges: dict[str, Any],
    filter_name: str = "all",
    width: int = 100,
    *,
    scope: str | None = None,
    owner: dict[str, Any] | None = None,
    group: dict[str, Any] | None = None,
    title: str | None = None,
    total: int | None = None,
    has_more: bool = False,
    loading: bool = False,
    error: str | None = None,
    rev: int = 0,
) -> Page:
    """Posts feed with the web's all/hot/public/friends/mine filters.

    ``scope='mine'`` (or ``owner=``/``group=``) renders the dedicated
    my/user/group posts surface instead of the global feed tabs.
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    posts = [dict(item or {}) for item in (posts or [])]
    active = filter_name if filter_name in _POST_FILTER_LABELS else "all"
    route, page_title, header_title, dedicated = _resolve_hub_context(
        active, scope, owner, group, title
    )
    status = page_status(badges)
    media = MediaCollector()

    header: list[str] = []
    if dedicated:
        header.append(f"{header_title} · 共 {len(posts) if total is None else as_int(total)} 条")
    else:
        header.append(f"{header_title} · {filter_tabs(POST_FILTERS, active)}")
        header.append(f"共 {len(posts) if total is None else as_int(total)} 条帖子")

    blocks: list[dict[str, Any]] = []
    if posts:
        for index, post in enumerate(posts, start=1):
            blocks.extend(_post_row(index, post, width, media))
    else:
        if active != "all" and not dedicated:
            blocks.append(text_block("这个分类还没有帖子"))
            blocks.append(text_block("换个分类看看", indent="  "))
        else:
            blocks.append(text_block("还没有帖子" if not dedicated else "暂无帖子"))
            blocks.append(
                text_block(
                    "点右下角 + 发布第一条帖子" if not dedicated else "发布的帖子会显示在这里",
                    indent="  ",
                )
            )

    footer = [
        f"已显示 {len(posts)} 条 · " + ("n 下一页 · " if has_more else "") + "r 刷新",
        "筛选: p all|hot|public|friends|mine",
    ]

    actions: list[str] = [
        "p open <id>",
        "p create",
        "p all",
    ]
    if dedicated:
        actions.append("b 返回")
    else:
        actions.extend(["p mine", "p user <id>"])
    if has_more:
        actions.append("n 下一页")
    actions.extend(["r 刷新", "? 帮助"])

    data = {
        "posts": posts,
        "filter": active,
        "scope": scope or ("mine" if active == "mine" else "feed"),
        "total": len(posts) if total is None else as_int(total),
        "has_more": bool(has_more),
        "nav": NAV,
        "header": header,
        "footer": footer,
        "location": page_location("帖子", header_title),
        "_width": width,
    }
    page = make_page(
        route=route,
        title=page_title,
        status=status,
        actions=actions,
        data=data,
        blocks=blocks,
        media=media.media,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def build_my_posts(
    posts: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    **kwargs: Any,
) -> Page:
    return build_posts_hub(posts, badges, "mine", width, scope="mine", **kwargs)


def build_user_posts(
    user: dict[str, Any],
    posts: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    label: str | None = None,
    **kwargs: Any,
) -> Page:
    owner = dict(user or {})
    if label:
        owner["label"] = str(label)
    return build_posts_hub(posts, badges, "all", width, owner=owner, **kwargs)


# ---------------------------------------------------------------------------
# Post detail + comments
# ---------------------------------------------------------------------------


def _comment_can_delete(comment: dict[str, Any]) -> bool:
    return any(
        comment.get(key) is True
        for key in ("is_author", "is_mine", "mine", "can_delete")
    )


def _comment_row(
    index: int,
    comment: dict[str, Any],
    width: int,
    media: MediaCollector,
    by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    author = display_name(comment.get("author"), "未知用户")
    when = format_when(comment.get("created_at"))
    comment_id = as_text(comment.get("id") or comment.get("comment_id")).strip()
    id_label = f"#{comment_id}" if comment_id else f"第{index}条"
    head = f"{id_label} {author}  {when}"
    reply_to = comment.get("reply_to")
    if reply_to is not None:
        parent = by_id.get(str(reply_to))
        if parent is not None:
            head += f"  回复 @{display_name(parent.get('author'), '用户')}"
        else:
            head += f"  回复评论 #{as_text(reply_to)}（未在当前列表）"
    if _comment_can_delete(comment) and comment_id:
        head += "  [可删除]"
    lines = [text_block(head)]

    body = clean_line(comment.get("body"))
    if body:
        lines.append(text_block(truncate_display(body, max(10, width - 8)), indent="    "))

    markers = comment_media_markers(comment, media)
    if markers:
        lines.append(text_block(markers, indent="    "))
    return lines


def build_post_detail(
    post: dict[str, Any],
    comments: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    can_edit: bool | None = None,
    comment_total: int | None = None,
    comments_has_more: bool = False,
    loading: bool = False,
    error: str | None = None,
    rev: int = 0,
) -> Page:
    """Post detail page (body + images + comments) with author edit/delete hints."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    post = dict(post or {})
    comments = [dict(item or {}) for item in (comments or [])]
    media = MediaCollector()
    status = page_status(badges)

    author = author_name(post)
    tags = visibility_labels(post)
    head = f"{author}  {format_when(post.get('created_at'))}"
    if tags:
        head += "  [" + "·".join(tags) + "]"

    blocks: list[dict[str, Any]] = [text_block(head)]
    title = as_text(post.get("title")).strip()
    if title:
        blocks.append(text_block(f"「{title}」"))
    body = as_text(post.get("body"))
    if body:
        for line in body.split("\n"):
            blocks.append(text_block(line))
    markers = post_media_markers(post, media)
    if markers:
        blocks.append(text_block(markers))

    stats = _stats_line(post)
    if stats:
        blocks.append(text_block(stats))

    is_author = bool(post.get("is_author"))
    if can_edit is not None:
        is_author = bool(can_edit)
    if is_author:
        blocks.append(text_block("作者：你 · 可编辑/删除"))

    blocks.append(text_block(""))
    count = len(comments) if comment_total is None else as_int(comment_total)
    blocks.append(text_block(f"评论（{count}）"))
    if comments:
        by_id = {as_text(item.get("id")): item for item in comments if item.get("id") is not None}
        for index, comment in enumerate(comments, start=1):
            blocks.extend(_comment_row(index, comment, width, media, by_id))
        blocks.append(text_block("回复：p reply <评论ID> <内容>（行首 # 后的数字就是评论 ID）", indent="  "))
        blocks.append(text_block("删除：p del-comment <评论ID>（仅自己的评论）", indent="  "))
    else:
        blocks.append(text_block("还没有评论", indent="  "))

    actions: list[str] = ["p comment <内容>", "p reply <评论ID> <内容>"]
    deletable_comments = any(
        as_text(item.get("id") or item.get("comment_id")).strip() and _comment_can_delete(item)
        for item in comments
    )
    if deletable_comments:
        actions.append("p del-comment <评论ID>")
        actions.append("p del-comment <评论ID> --yes")
    if is_author:
        actions.extend(["p edit", "p delete", "p delete --yes"])
    actions.extend(["p share --to <用户id|群id>", "b 返回", "? 帮助"])

    post_id = as_text(post.get("id")) or "0"
    footer = f"评论 {count} 条"
    if comments_has_more:
        footer += " · 还有更多评论"
    footer += " · 分享：p share --to <用户id|群id>（例 p share --to u2 / p share --to g1）"
    if deletable_comments:
        footer += " · 删除需二次确认：p del-comment <评论ID> --yes"
    if is_author:
        footer += " · 删帖需二次确认：p delete --yes"
    data = {
        "post": post,
        "post_id": post_id,
        "comments": comments,
        "is_author": is_author,
        "comment_total": count,
        "nav": NAV,
        "header": [f"帖子详情 · {author}"],
        "footer": [footer],
        "location": page_location("帖子", f"#{post_id}"),
        "_width": width,
    }
    page = make_page(
        route=f"/posts/{post_id}",
        title="帖子详情",
        status=status,
        actions=actions,
        data=data,
        blocks=blocks,
        media=media.media,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


# ---------------------------------------------------------------------------
# Create / edit editor page
# ---------------------------------------------------------------------------


def build_post_editor(
    post: dict[str, Any] | None = None,
    badges: dict[str, Any] | None = None,
    width: int = 100,
    *,
    group: dict[str, Any] | None = None,
    error: str | None = None,
    rev: int = 0,
    values: dict[str, Any] | None = None,
) -> Page:
    """Create/edit form page with the real fields from PostEditor.tsx.

    ``values`` previews an unfinished draft without switching the page into
    edit mode (an empty create form stays a create form after a failed submit).
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    editing = isinstance(post, dict) and bool(post)
    post = dict(post or {})
    draft = dict(values or {})
    status = page_status(badges or {})
    media = MediaCollector()

    title_value = as_text(post.get("title") or draft.get("title"))
    body_value = as_text(
        post.get("body") or post.get("content") or draft.get("body") or draft.get("content")
    )
    visibility = as_text(post.get("visibility") or draft.get("visibility")) or "public"
    image_count = len(post.get("images") or [])
    group_name = as_text((group or {}).get("title")).strip() or as_text(post.get("group_name")).strip()

    header = ["编辑帖子" if editing else "发布帖子"]
    if group_name:
        header.append(f"归属群：{group_name}")

    blocks: list[dict[str, Any]] = [
        text_block("标题（必填）: " + (title_value or "未填写")),
        text_block("正文（必填）: " + (clean_line(body_value) or "未填写")),
        text_block("可见性: " + ("公开" if visibility == "public" else "好友" if visibility == "friends" else "群")),
        text_block(f"图片/视频: {image_count}/9"),
        text_block("字段：标题 / 正文 / 可见性。", indent="  "),
        text_block(
            "提交：p edit --title <标题> --content <正文> --image <路径>" if editing else "提交：p create --title <标题> --content <正文> --image <路径>",
            indent="  ",
        ),
        text_block("可选：--visibility public|friends|group · 可重复 --image（≤9）", indent="  "),
        text_block("说明：图片随帖子一起上传；图片段以媒体 metadata 展示。", indent="  "),
        text_block("提示：标题/正文含空格时请用引号包住（如 --content \"多词正文\"），否则只会读取第一个词。", indent="  "),
    ]
    if not editing:
        blocks.append(text_block("清空/取消后不保存草稿。", indent="  "))

    if editing:
        post_id = as_text(post.get("id")) or "0"
        actions = [
            "p edit",
            "p edit --title <标题> --content <正文>",
            "b 取消",
            "? 帮助",
        ]
        route = f"/posts/{post_id}/edit"
        page_title = "编辑帖子"
        location = page_location("帖子", f"#{post_id}", "编辑")
    else:
        actions = [
            "p create",
            "p create --title <标题> --content <正文>",
            "b 取消",
            "? 帮助",
        ]
        route = "/posts/new"
        page_title = "发布帖子"
        location = page_location("帖子", "发布")

    data = {
        "mode": "edit" if editing else "create",
        "post": post or None,
        "draft": draft,
        "group": group,
        "fields": {
            "title": title_value,
            "body": body_value,
            "visibility": visibility,
            "images": image_count,
        },
        "nav": NAV,
        "header": header,
        "footer": ["提交成功后返回帖子列表"],
        "location": location,
        "_width": width,
    }
    page = make_page(
        route=route,
        title=page_title,
        status=status,
        actions=actions,
        data=data,
        blocks=blocks,
        media=media.media,
        rev=rev,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


__all__ = [
    "NAV",
    "POST_FILTERS",
    "author_name",
    "build_my_posts",
    "build_post_detail",
    "build_post_editor",
    "build_posts_hub",
    "build_user_posts",
    "clean_line",
    "display_name",
    "filter_tabs",
    "owner_label",
    "format_date",
    "format_when",
    "visibility_labels",
]
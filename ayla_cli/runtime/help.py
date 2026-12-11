"""Help text for the Ayla CLI.

Phase 2 help is a plain data module: the runtime builds a Page around
help_text() so the renderer/layout stays in one place.  Every hint shown here
omits the leading slash (commands accept both forms).
"""
from __future__ import annotations

NAV = "Ayla   主页   语音   直播   帖子   桌游       搜索   我"

# (topic-key, heading, [(command, description), ...])
SECTIONS: list[tuple[str, str, list[tuple[str, str]]]] = [
    (
        "global",
        "全局",
        [
            ("h", "主页（最近群聊；无群时为空态）"),
            ("gr", "群列表"),
            ("v", "语音大厅"),
            ("l", "直播大厅"),
            ("p", "帖子"),
            ("g", "桌游"),
            ("m", "消息中心（私信/好友/认证）"),
            ("s", "搜索"),
            ("me", "我的主页"),
            ("fav", "收藏"),
        ],
    ),
    (
        "group",
        "群页（群列表、主页、群内 tab）",
        [
            ("gr open <群id> chat", "群聊（默认）"),
            ("gr open <群id> chat [text|image] <内容/路径>", "打开群聊并直接发言"),
            ("gr open <群id> voice", "群内语音房列表"),
            ("gr open <群id> live", "群内直播列表"),
            ("gr open <群id> posts", "群内帖子"),
            ("gr open <群id> games", "群内桌游室"),
            ("gr open <群id> info", "群资料/公告/成员"),
            ("gr create <名称> [--member <用户id>]", "创建群（可选邀请成员）"),
            ("gr edit <群id> [--name ...] [--description ...]", "编辑群资料"),
            ("gr edit <群id> --avatar <URL> | --avatar-image <路径>", "设置群头像"),
            ("gr members <群id>", "成员列表"),
            ("gr subgroups <群id>", "子群列表（群信息页）"),
            ("gr subgroup <子群id>", "打开子群聊天"),
            ("gr subgroup add <名称> / rename|mute|delete ...", "子群管理（群信息页）"),
            ("gr policy <群id> public|application", "群加入策略"),
            ("gr pin <群id> / gr unpin <群id>", "置顶 / 取消置顶群"),
            ("gr join <群id> [--message 说明]", "申请加入群"),
            ("gr requests <群id>", "入群申请列表"),
            ("gr approve <申请行号> / gr reject <申请行号>", "同意 / 拒绝入群申请"),
            ("gr role <用户id> admin|member", "设置/取消管理员（群页）"),
            ("gr kick <用户id> --yes", "移出成员（群页，需确认）"),
            ("gr transfer <用户id> --yes", "转让群主（群页，需确认）"),
            ("gr leave --yes", "退出当前群（需确认）"),
            ("gr dissolve [<群id>] --yes", "解散群（需确认）"),
        ],
    ),
    (
        "chat",
        "聊天",
        [
            ("text <内容>", "发送文本"),
            ("mixed <文本> --image <路径>", "发送图文（≤4 张/页）"),
            ("mention <用户id> <内容>", "群聊 @ 提及（用户主键）"),
            ("reply <seq> <内容>", "引用回复"),
            ("recall <seq>", "撤回自己的消息"),
            ("poke <用户id>", "戳一戳"),
            ("n", "更早的消息"),
            ("b", "返回"),
            ("r", "刷新"),
        ],
    ),
    (
        "voice",
        "语音（只读文本/元数据，不加入音频）",
        [
            ("v [--filter all|public|friends|active|mine]", "语音大厅"),
            ("v open <id>", "进入语音房文本页"),
            ("v members", "房间成员"),
            ("v text <内容>", "发送房间文本"),
            ("v image <路径>", "发送房间图片（不播放）"),
            ("v leave --yes / v rejoin", "离开语音房（需确认）/ 重新加入"),
            ("v create [--name ...] [--visibility ...]", "创建语音房"),
            ("v delete [<id>] --yes", "删除自己的语音房（需确认）"),
            ("v kick <用户id> --yes / v transfer <用户id> --yes", "移出 / 转让房主（需确认）"),
            ("v fav / v share --to <用户id|群id>", "收藏 / 分享语音房"),
            ("v studio", "我的语音房"),
        ],
    ),
    (
        "live",
        "直播（只读文本/元数据，不播放/不推流）",
        [
            ("l [--filter all|live|public|friends|idle|mine]", "直播大厅"),
            ("l open <id>", "进入直播间文本页"),
            ("l status / l viewers / l danmaku [内容]", "状态 / 观众 / 弹幕"),
            ("l next / l prev", "切换直播间"),
            ("l create [--title ...] [--description ...]", "创建直播间"),
            ("l start / l stop", "开始 / 停止直播（仅状态）"),
            ("l edit [--title ...] / l delete --yes", "编辑 / 删除（删除需确认）"),
            ("l addresses", "流地址（隐藏 stream key）"),
            ("l fav / l share --to <用户id|群id>", "收藏 / 分享直播间"),
            ("l studio", "我的直播间/开播台"),
        ],
    ),
    (
        "posts",
        "帖子",
        [
            ("p [--filter all|hot|public|friends|mine]", "帖子流"),
            ("p open <id>", "帖子详情"),
            ("p mine / p user <id>", "我的帖子 / 指定用户帖子"),
            ("p create [--title ...] [--content ...]", "发帖"),
            ("p edit [--title ...] [--content ...]", "编辑当前帖子"),
            ("p delete --yes", "删除当前帖子（需在帖子详情页）"),
            ("p comment --image <路径> <内容>", "评论当前帖子（可选带图）"),
            ("p reply <评论id> <内容>", "回复评论"),
            ("p del-comment <评论id> --yes", "删除自己的评论（需确认）"),
            ("p fav / p share <帖子id> --to <用户id|群id>", "收藏 / 分享帖子给用户或群"),
        ],
    ),
    (
        "games",
        "桌游（房间框架/占位玩法）",
        [
            ("g [--filter all|public|friends|mine|waiting|playing]", "桌游室"),
            ("g open <id>", "进入桌游室"),
            ("g create [--name ...] [--visibility ...]", "创建桌游室"),
            ("g leave --yes / g members", "离开桌游室（需确认）/ 成员"),
            ("g kick <用户id> --yes / g transfer <用户id> --yes", "移出 / 转让房主（需确认）"),
            ("g fav / g share --to <用户id|群id>", "收藏 / 分享桌游室"),
            ("g delete --yes", "删除当前桌游室（需在房间页并确认）"),
        ],
    ),
    (
        "messages",
        "消息中心",
        [
            ("m", "私信列表"),
            ("chats", "私信列表（同 m）"),
            ("m friends", "好友列表"),
            ("m requests", "认证消息（好友申请/群邀请/入群申请/退群通知）"),
            ("m open <用户id>", "打开私信（任意页面可用；永远按用户 ID）"),
            ("m open #<好友行号> / mf open <好友行号>", "按好友列表行号打开（仅显式 # 或 mf）"),
            ("chats open <用户id> [text|image <内容/路径>]", "按用户主键打开并可选直接回复"),
            ("m pin <用户id> / m unpin <用户id>", "置顶 / 取消置顶会话"),
            ("m remove <用户id>", "预览：好友页删除好友；消息列表仅隐藏会话（不删好友）"),
            ("m remove <用户id> --yes", "确认执行上述操作"),
            ("m accept <请求id> / m reject <请求id>", "同意 / 拒绝申请"),
            ("m notice read <请求id>", "退群通知「知道了」"),
        ],
    ),
    (
        "search",
        "搜索",
        [
            ("s <关键词> [--type all|user|group|post|live|voice|game]", "搜索"),
            ("s open <结果id>", "打开结果"),
            ("s next", "下一页（每类独立游标）"),
            ("s --history / s --clear-history", "历史 / 清空历史"),
        ],
    ),
    (
        "me",
        "我的 / 用户",
        [
            ("me", "我的主页"),
            ("me edit [--nickname ...] [--bio ...] [--avatar <URL>] [--avatar-image <路径>]", "编辑资料（无参数显示表单）；--avatar-image 会先上传本地图片再设为头像"),
            ("me status [状态]", "查看/更新状态"),
            ("me show-content [public|friends|private]", "内容可见性"),
            ("me privacy [--key value]", "隐私设置"),
            ("user <id>", "他人主页"),
            ("user friend <id> / user message <id>", "加好友 / 发私信"),
        ],
    ),
    (
        "fav",
        "收藏",
        [
            ("fav [--type all|message|post|live|voice|game]", "收藏列表"),
            ("fav open <id>", "打开收藏项"),
            ("fav remove <收藏id>", "取消收藏"),
        ],
    ),
    (
        "common",
        "通用",
        [
            ("b", "返回"),
            ("n", "更早/下一页"),
            ("r", "刷新当前页"),
            ("st", "只看状态栏"),
            ("tab <tab>", "群页/消息中心切 tab（逐级导航）"),
            ("e / t", "跳到最新 / 顶部（聊天页）"),
            ("wait [--timeout 10s]", "等 WS 变化或超时后刷新"),
            ("q", "退出"),
            ("?", "本帮助；? <主题> 查看单节"),
        ],
    ),
]

TOPICS: dict[str, str] = {key: heading for key, heading, _ in SECTIONS}

# Short aliases accepted by `? <topic>` so `? p`, `? m`, `? s`, `? v`,
# `? l`, `? g`, `? gr`, `? me`, `? fav` all resolve to their full section.
ALIASES: dict[str, str] = {
    "p": "posts",
    "m": "messages",
    "s": "search",
    "v": "voice",
    "l": "live",
    "g": "games",
    "gr": "group",
    "me": "me",
    "fav": "fav",
    "chats": "messages",
}


def resolve_topic(topic: str | None) -> str | None:
    """Map a user-supplied help topic (alias, key, or heading) to a section key."""
    chosen = (topic or "").strip().lower()
    if not chosen:
        return None
    chosen = ALIASES.get(chosen, chosen)
    if chosen in TOPICS:
        return chosen
    for key, heading, _ in SECTIONS:
        if chosen == heading.lower():
            return key
    return chosen


def help_text(topic: str | None = None) -> str:
    """Render the full help or one topic section."""
    chosen = resolve_topic(topic)
    lines: list[str] = ["Ayla CLI 命令（Phase 2）", ""]
    for key, heading, rows in SECTIONS:
        if chosen and chosen not in (key, heading):
            if chosen != "common":
                continue
            if key != "common":
                continue
        lines.append(f"{heading}")
        for command, description in rows:
            lines.append(f"  {command:<44} {description}")
        lines.append("")
    if not chosen or chosen == "common":
        lines.append(
            "列表用后端主键寻址（私信/好友/成员用用户 id）；不再使用行号索引。"
        )
        lines.append(
            "命令可逐级叠加，例如 gr -> tab 语音 -> open <房间id>；chats -> open <用户id>。"
        )
        lines.append(
            "当前页面路径可作逐级命令前缀：进入消息中心后输入 open <用户id> 等同 m open <用户id>；"
            "也可一次写成 m open <用户id> text <内容>，与逐级发送状态一致。"
        )
        lines.append(
            "命令可带或不带前导斜杠；ayla 前缀可加在任意命令前。切换上级页面的命令不继承当前页前缀。"
        )
    return "\n".join(lines).rstrip()


__all__ = ["NAV", "SECTIONS", "TOPICS", "help_text"]

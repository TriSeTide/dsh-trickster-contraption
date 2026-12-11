# Ayla CLI 渲染与状态显示修复报告（ayla-render-fixer）

范围：显示层（列表引用、搜索结果、时间、空/撤回/不可用状态、聊天方向标记）。
数据/命令侧（runtime）由 ayla-nav-fixer 负责；表单页（messages/group/voice/games/posts/profile）
的写入由 ayla-form-fixer 负责；本报告只覆盖本人改动与验证，跨域结论会标注归属。

## 变更文件（本人）

| 文件 | 改动 |
|---|---|
| `ayla_cli/pages/common.py` | `object_ref()` 可复制对象引用；`format_clock_with_date()`（跨天带日期，`always_date`）；`preview_for_message` 空内容显示「暂无消息」；`message_block(..., mine=)` |
| `ayla_cli/models.py` | `StatusBar.account_status`：状态栏区分「连接状态」与「账号状态」，默认输出保持原样 |
| `ayla_cli/render/text.py` | 消息头使用扩展时钟；`mine` 方向渲染 |
| `ayla_cli/pages/home.py` | 群行 `[群 id]`；`last_visible_message`/`_message_is_visible`：撤回摘要回退「暂无可见消息」，无消息「暂无消息」，跨天时间带日期；`ordered` 带真实 id |
| `ayla_cli/pages/live.py` | 直播列表/工作室行 `[直播 id]`，去掉 `1. ` 形式的裸编号 |
| `ayla_cli/pages/favorites.py` | 行首 `[收藏 id] [类型 targetid]`；不可用条目显示明确原因、`openable=False`、footer 汇总；`ordered` 带 available/openable/reason |
| `ayla_cli/pages/search.py` | 结果行 `[类型 id]`（类型限定、无尾随标点）；有序表带 label/target_type；操作与 footer 提示 `s open <类型> <编号>` |
| `tests/test_render_status_display.py` | 新增 13 条显示回归测试，对应问题 1/2/3/4/5/6/7/8（含消息中心/好友行） |
| `tests/test_render_status_runtime.py` | 新增 3 条运行时回归：带类型 `s open`（含 `--type games` 复数）、同号跨类型歧义拒绝、不可用收藏禁止打开 |

## 逐条问题对照

1. **列表 ID 尾随句点** — 修复：home/live/favorites/search 全部改为 `[类型 id]` 独立引用；
   无 id 时 `[类型 #序号]` 明确不是真实 id。测试：
   `test_group_rows_show_copyable_ids_and_visible_summary`、
   `test_live_rows_show_copyable_id_without_trailing_punctuation`、
   `test_favorites_mark_unavailable_entries_and_block_opening`、
   `test_search_rows_qualify_type_so_same_number_is_not_ambiguous`、
   `test_message_center_rows_use_ids_and_explicit_empty_state`、
   `test_friend_row_has_copyable_id_and_single_status`。
   （messages/group/voice/games 行由 form-fixer 域负责，已同步为 `object_ref`。）
2. **搜索结果裸 ID 无法消歧** — 修复：行首带类型 `[语音房 5]`/`[桌游室 5]`，同一编号跨类型可区分；
   `ordered` 暴露 `id/label/target_type`；页面操作/文档提示 `s open <类型> <编号>`；
   runtime 侧 `s open <类型> <编号>` 与 `s open <编号> --type <类型>` 均接受单/复数
   （`s open 5 --type games` 原样可用），同号无类型时报错列出全部候选类型与提示。
   测试：`test_search_rows_qualify_type_so_same_number_is_not_ambiguous`（页面侧）、
   `test_typed_search_reference_opens_the_named_type`、
   `test_same_number_across_types_requires_an_explicit_type`（运行时）。
3. **跨天时间看起来乱序** — 修复：聊天/群聊窗口跨天时全部行带日期（`format_clock_with_date(always_date=True)`），
   同日仍只显示 HH:MM；主页群列表时间同样带日期；空消息预览统一「暂无消息」，不再出现 `（空消息）`。
   测试：`test_cross_day_time_is_rendered_with_the_date`、`test_empty_message_preview_is_explicit`、
   `test_group_rows_show_copyable_ids_and_visible_summary`、
   `test_message_center_rows_use_ids_and_explicit_empty_state`（消息中心）。
   消息顺序未改，只改显示。
4. **`gr` 群列表撤回摘要** — 修复：`last_visible_message` 优先，不可见回退「暂无可见消息」，
   不再显示 `[已撤回]`。测试：`test_group_rows_show_copyable_ids_and_visible_summary`。
5. **`me` 页状态矛盾/缺用户 ID/头像不可读** — 修复（form-fixer 域，已验证）：
   页头分列「账号在线状态（后端 presence）」与「自定义状态」，页脚说明底部「在线」是 CLI 连接状态；
   显示 `[RR45PSKD]` 用户 ID；头像显示可复制 URL + `[[image:...]]` 预览标记。测试：
   `test_profile_shows_user_id_status_and_readable_avatar`。
6. **自己的消息无「我」标记/自回灌重复** — 修复（chat-fixer 域，已验证）：按 `current_user_id`/方向/私有会话推断
   标记「我」，并按 id/seq/回声键去重自回灌。测试：`test_chat_marks_own_messages_and_hides_self_echo`。
7. **用户主页帖子列表局部编号** — 修复（form-fixer 域，已验证）：行首改真实 `[帖子 1]/[帖子 9]/[帖子 10]`。测试：
   `test_profile_shows_user_id_status_and_readable_avatar`。
8. **`fav` 不可用条目** — 修复：不可用条目显示「内容不可用（原因）· 不可打开」并带真实 target 引用；
   `fav open` 在 runtime 侧拒绝不可用条目。测试：
   `test_favorites_mark_unavailable_entries_and_block_opening`（页面侧）、
   `test_unavailable_favorite_cannot_be_opened`（运行时）。

## 测试结果

- 新增：`tests/test_render_status_display.py`（13 passed）、
  `tests/test_render_status_runtime.py`（3 passed）。
- 全量：`cd trickster-contraption && py -3 -m pytest -q` →
  **440 passed, 1 skipped, 1 warning in 31.15s**（2026-12-11 12:03）。
- 开工时基线为 5 failed / 376 passed / 1 skipped，失败项分属 nav（open/back/status）与 form（帖子动作 `--title`）；
  并行合入后已全部转绿，本报告未把他人失败计为本人验收。
- 运行环境说明：`python` 指向 3.8 且无 pytest，实际用 `py -3`（3.12）。

## 未 commit

按要求不提交（本地工作区与他人改动共存）。
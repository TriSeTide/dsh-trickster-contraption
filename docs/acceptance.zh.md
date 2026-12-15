# 验收清单

> 全部条目必须**可执行验证**，不接受「应该可以」。
> 每条给出验证命令或观察点。实现者提交前逐条自检；集成时由 lead 复验。

## A. Python 运行时

| # | 条目 | 验证 |
|---|---|---|
| A1 | 现有 pytest 全绿 | `python -m pytest -q` |
| A2 | `ayla watch --json` 输出 NDJSON，一行一事件 | 启动后对一条新消息，stdout 出现单行 JSON，含 `type`、`conversationId`、`messageId` |
| A3 | `watch` 不在 stdout 打日志 | `ayla watch --json 2>/dev/null` 管道给 `jq -c .`，无解析错误 |
| A4 | 断线后输出 `resume` 事件并续传 | 手动断网/杀连接，观察 `{"type":"resume","lastSeq":N}` |
| A5 | `login --username --password-stdin` 不读 TTY | `echo "$PW" | ayla login --username u --password-stdin --base-url URL`，在无 TTY 的管道下成功 |
| A6 | 登录失败退出码非 0 且输出 JSON 错误 | 错误密码 → `exit 1`，stdout 或 stderr 有 `{"code":"UNAUTHORIZED",...}` |
| A7 | `status --json` 字段齐全 | 输出含 `version`、`loggedIn`、`baseUrl`、`connected` |
| A8 | `status --json` 只读 | 调用前后 Ayla 未读数不变 |

## B. Host 插件

| # | 条目 | 验证 |
|---|---|---|
| B1 | 无 `mcpManager` 时不挂载 | 在无该服务的宿主里 apply 抛错/跳过，不注册任何东西 |
| B2 | 有 `mcpManager` 时注册 serverName `ayla` | 单测断言 `register('ayla', …)` 被调用一次 |
| B3 | 卸载时注销 MCP server | 调 dispose 后 `register` 返回的 disposer 被调用 |
| B4 | 二进制解析顺序正确 | 单测覆盖 6 级顺序，逐级 mock 存在性 |
| B5 | 解析全失败 → 挂载失败并报错 | 抛出的错误文案包含「Ayla CLI 未找到」 |
| B6 | 启动前跑 `status --json` 校验版本 | mock 返回低版本 → 挂载失败，文案含当前/所需版本 |
| B7 | 解析到平台包二进制 | fixture 目录放假 `bin/ayla`，断言被选中 |
| B8 | 入站 NDJSON 解析 | 单测：合法行转 EventEnvelope；非法行丢弃并计数 |
| B9 | 大事件拒绝不截断 | 超过 `maxBytes` 返回错误，内容未被裁剪 |
| B10 | managed 注册两个 kind | mock `daybreakSentinel.registerContextKind` 调用两次，kind 名正确 |
| B11 | managed publish 带 dedupeKey | 断言 `dedupeKey = ayla:<messageId>` |
| B12 | publish 失败不 ack | mock publish reject → 不调用 ack 回调 |
| B13 | standalone 投递成功才 ack | mock session prompt 成功 → ack；失败 → 不 ack |
| B14 | standalone 队列上限 | 超过 `maxDeliveries` 丢弃最旧并计数 |
| B15 | 模式四态 | 无 manager+standalone 正常；无 manager+managed 报错不降级；有 manager 两种模式正确 |
| B16 | 状态文件持久化 | 重启后 `lastAckedEventId` 恢复 |
| B17 | 设置 RPC：密码不回传 | `getConfig` 返回无 password 字段 |
| B18 | 设置 RPC：密码写 credentials | `setSecret` 后 credentials 记录存在，state 文件无密码 |
| B19 | 可选会话列表与 hoarding-calico 对齐 | sessionQuery 优先、过滤 `origin=subagent`、只查顶层会话标题；query 缺失/失败回退 sessionController |

## C. Client 设置页

| # | 条目 | 验证 |
|---|---|---|
| C1 | `settings.section` 注册成功 | 设置页出现「Ayla」一节 |
| C2 | 填地址/账号/密码可保存 | 保存后重开页面仍显示地址与账号；密码显示为「已设置」 |
| C3 | 状态区显示版本/登录态/连接态 | 三种状态各渲染一次（mock） |
| C4 | 模式开关仅在有 manager 时出现 | mock `managerAvailable=false` → 无开关 |
| C5 | 中文文案齐全 | 无裸英文 key |
| C6 | 卸载释放 slot/locale | dispose 后无残留注册 |
| C7 | standalone 可配置订阅会话 | mock `managerAvailable=true`、`mode=standalone` → 出现「独立模式订阅」，目标会话下拉有可选会话（`listSessions` 被调用） |
| C8 | managed 不显示独立订阅 | mock `managerAvailable=true`、`mode=managed` → 不显示独立模式订阅；切到 standalone 后无需重新加载即可出现 |

## D. 打包

| # | 条目 | 验证 |
|---|---|---|
| D1 | 主包 `files` 不含 tests/src(Host)/build | `npm pack --dry-run` 列表核对 |
| D2 | 五个平台子包含 `os`/`cpu` | 读各 `npm/*/package.json` |
| D3 | 版本同步 | `node scripts/sync-version.mjs --check` 退出 0 |
| D4 | 构建脚本可产出单文件 | 本机跑 `python scripts/build-binary.py` 得到 `dist/ayla(.exe)` |
| D5 | 二进制可执行 | `dist/ayla --help` 输出帮助并退出 0 |
| D6 | 二进制无 Python 依赖 | 在无 Python 的容器/机器上运行 `ayla status --json` |
| D7 | CI 工作流语法正确 | `actionlint` 或 GitHub 解析通过 |
| D8 | 发布顺序：平台包先于主包 | 读 `publish.yml` 步骤顺序 |

## E. 端到端

| # | 条目 | 验证 |
|---|---|---|
| E1 | 干净 DSH profile 安装后可见两个工具 | 模型工具列表含 `mcp__ayla__ayla_exec` / `mcp__ayla__ayla_read` |
| E2 | 设置页填完能登录 | 状态变「已连接」 |
| E3 | 别人发消息 → 事件面板出现 | 事件页有「Ayla 消息」 |
| E4 | 订阅会话收到通知 | 目标会话出现一条入站 context |
| E5 | 让她发一句话 → 对方收到 | `ayla_exec("text 你好")` 后对方 Ayla 收到 |
| E6 | 终端 `ayla` 与插件同时在线互不影响 | 两端各自登录，一端 logout 不影响另一端 |
| E7 | 卸载插件后无残留进程 | 检查无 `ayla` 子进程 |

## F. 本地验证记录（2026-12-10，Windows x64）

| 项 | 命令 | 结果 |
|---|---|---|
| 类型检查 | `pnpm run typecheck` | exit 0 |
| Host/Client 单测 | `pnpm test` | 7 文件 / 51 测试全过 |
| Python 单测 | `py -3.12 -m pytest -q` | 381 passed, 1 skipped |
| 构建 | `pnpm run build && pnpm run bundle` | `lib/index.js` + `lib/client.js` |
| 包检查 | `node scripts/check-package.mjs --allow-missing-binaries` | ok（版本一致、5 平台 os/cpu 齐全） |
| 打包预览 | `npm pack --dry-run` | 117 文件 / 282.7 kB，无 tests、无 build |
| 二进制构建 | `py -3.12 scripts/build-binary.py` | `dist/ayla.exe` 58.1 MB |
| 二进制独立运行 | 去掉 PATH 中的 Python 后 `ayla status --json` | exit 0，输出合法 JSON |
| MCP 握手 | `ayla mcp` + `initialize` | stdout 仅 JSON-RPC，serverInfo `ayla-mcp` |
| 真实后端只读 | `dist/ayla.exe --plain exec "me"` | 渲染出「我 · 爱莉希雅」资料页，无写操作 |

**未覆盖**：E 组（需真实 Ayla 后端与 DSH 会话）、macOS/Linux 二进制（需 CI 矩阵）、
CI 工作流实跑、设置页在真实 Web 壳里的渲染。
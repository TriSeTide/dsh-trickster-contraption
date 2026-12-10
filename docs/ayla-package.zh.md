# Ayla CLI

> 状态：**设计定稿，待实现**。本文定义仓库拓扑、安装方式与三种接入形态。
> 插件侧契约见 `Elysia-Harness/docs/plugins/ayla-channel.zh.md`。
> 代码现状：CLI 已存在（当前位于 `Ayla/cli`，将成为独立仓库）；DSH 插件尚未实现。

## 1. 一个仓库，三种接入

`Ayla-cli` **独立成仓**，只装 Python 运行时。它被两个上层仓库以 **git submodule**
引用，各自钉住一个提交：

| 用法 | 入口 | 谁提供 | 谁用 |
|---|---|---|---|
| **终端** | `ayla` | 本仓库（pip 安装） | 人 |
| **MCP** | `ayla mcp` | 本仓库（stdio server） | 任意 MCP agent（Claude Code、Codex、DSH 等） |
| **DSH 插件** | `@elysia/ayla-channel` | **ElyH 仓库**（`plugins/ayla-channel`），通过 submodule 调用本仓库 | ElyH：工具 + 入站事件 + 设置页 |

```text
Ayla-cli（本仓库，独立）        ┌──────────────────────────┐
  终端 / MCP ─────────────────▶│  ayla_cli（Python）      │──REST/WS──▶ Ayla 后端
                                │  Pages / Auth / WS       │
Ayla 仓库     ── submodule ────▶│  钉住 cli/ 的某个提交     │
ElyH 仓库     ── submodule ────▶│  钉住 vendor/ayla-cli     │
                                └──────────────────────────┘
          ElyH 的 @elysia/ayla-channel 作为子进程启动它
```

**为什么 CLI 单独成仓**：它是 Python 包，有自己的依赖与发布节奏（pip / pipx）；
上层两个仓库都只是「消费者」。放进任一上层仓库，另一边就只能靠相对路径硬指。

**为什么插件不放本仓库**：插件是 Cordis/TypeScript 包，构建依赖 ElyH 的 `dsh/`
（`link:` 到本地 workspace）。放进纯 Python 仓库会让它只能在 ElyH 检出下才编得动，
反而更脆。插件的契约用**版本号 + 运行时自检**与本仓库对齐（§9）。

## 2. 目录与仓库拓扑

```text
Ayla-cli/                       ← 独立仓库根（当前在 Ayla/cli，迁出后同构）
├── pyproject.toml              ← pip 包 ayla-cli
├── ayla_cli/                   ← Python 运行时
│   ├── __main__.py             ← ayla / ayla mcp / ayla exec / ayla login
│   ├── api/                    ← REST 客户端
│   ├── pages/                  ← 各页面（主页/群/聊天/语音/直播/帖子/桌游/消息/搜索/我）
│   ├── runtime/                ← 常驻 runtime、命令、WS bridge
│   ├── mcp/                    ← MCP server + 两个工具
│   └── render/                 ← 文本渲染
├── scripts/                    ← install.ps1 / install.sh / uninstall.*
├── docs/
│   └── ayla-package.zh.md      ← 本文
└── tests/                      ← pytest
```

### 2.1 两个上层仓库的挂法

| 上层仓库 | submodule 路径 | 用途 |
|---|---|---|
| `Ayla` | `cli/` | 作为 Ayla 自带 CLI 一并分发 |
| `Elysia-Harness` | `vendor/ayla-cli/` | 供 `@elysia/ayla-channel` 启动 |

```bash
# 首次
git submodule add <Ayla-cli 仓库地址> cli            # 在 Ayla 仓库
git submodule add <Ayla-cli 仓库地址> vendor/ayla-cli  # 在 ElyH 仓库

# 升级到某个提交（两个仓库各做一次）
cd cli && git checkout v1.2.0 && cd ..
git add cli && git commit -m "chore(cli): bump Ayla CLI to v1.2.0"
```

**两个指针可以不同**：Ayla 仓库跟着 CLI 发版走；ElyH 只在需要新能力时抬指针。
不同不会被隐式纠正——插件的 `requiredCliVersion` 会在启动时显式报错（§9）。

## 3. 安装

### 3.1 Windows

```powershell
cd Ayla/cli
powershell -ExecutionPolicy Bypass -File scripts/install.ps1
# 把 %USERPROFILE%\.local\bin 加进 PATH，然后新开终端
ayla --help
```

脚本行为：有 pipx 用 pipx；没有就建 `cli/.venv`，并在 `%USERPROFILE%\.local\bin`
生成 `ayla.cmd` 转发。

### 3.2 Linux

```bash
cd Ayla/cli
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"   # 或写进 ~/.bashrc
ayla --help
```

系统级安装：`PREFIX=/usr/local bash scripts/install.sh`。

### 3.3 macOS

与 Linux 同一条脚本（`bash scripts/install.sh`）。前置：`xcode-select --install`
或任一 Python 3.11+（`brew install python`）。

**待补**：`install.sh` 目前假定 `python3` 在 PATH 且版本符合；macOS 系统自带
Python 已移除，脚本要加一条「找不到就提示 brew install python」的明确分支。

### 3.4 版本要求

Python ≥ 3.11。依赖：`httpx`（REST）、`websockets`（WS）、`Pillow`（图片附件）。

## 4. 终端用法

```bash
ayla login --base-url https://s.ayla.trise.top:26211/api/v1
ayla                     # 常驻 REPL，全屏页面 + 底部输入行
ayla --plain             # 管道/CI 下行式输出
```

常用命令（完整表见 `ayla` 内输入 `?`）：

```text
h / gr / v / l / p / g / m / s / me / fav     全局导航
gr open <群id> chat                         进群聊
text 你好                                    发消息
l open <id> / l danmaku 来了 / l start       直播
p open <id> / p comment 好看                  帖子
m requests / m accept <id>                   认证消息
```

命令可带或不带前导斜杠；列表一律用**后端主键**寻址，不用行号。

## 5. MCP 用法

```bash
ayla mcp        # stdio JSON-RPC，只暴露两个工具
```

| 工具 | 作用 |
|---|---|
| `ayla_exec` | 发一条命令，等页面稳定，返回完整 Page（文本 + 图片附件 + structuredContent） |
| `ayla_read` | 只读当前页，不执行命令、不导航、不写、不推进已读 |

任意 agent 的 MCP 配置（以 DSH 为例）：

```json
{
  "type": "stdio",
  "command": "<Ayla>/backend/.venv/Scripts/python.exe",
  "args": ["-m", "ayla_cli", "mcp"],
  "cwd": "<Ayla>/cli",
  "env": {
    "AYLA_BASE_URL": "https://<server>/api/v1",
    "AYLA_CONFIG_DIR": "<可选：隔离的配置目录>"
  }
}
```

**模型只应使用这两个工具**；不要另外暴露页面跳转之类的小工具——命令语法已经覆盖。

## 6. DSH 插件用法

插件在 **ElyH 仓库**的 `plugins/ayla-channel/`，通过 `vendor/ayla-cli` 这个 submodule
拿到 CLI。两个仓库各自负责一件事：本仓库出可执行文件，ElyH 出 Cordis 包。

```bash
# ElyH 首次
git submodule add <Ayla-cli 仓库地址> vendor/ayla-cli
cd vendor/ayla-cli && bash scripts/install.sh && cd -   # 装可执行文件（或用系统 PATH 的 ayla）
```

```yaml
# homes/web/profiles/web/cordis.patch.yml
- id: elysia-ayla-channel
  name: '@elysia/ayla-channel'
  config:
    stateDir: !!js dshHomePath('ayla-channel')
    cliBin: ''          # 空 = 自动探测：AYLA_BIN → vendor/ayla-cli/.venv → PATH
```

```json
// homes/web/profiles/web/package.json
"dependencies": { "@elysia/ayla-channel": "file:../../../../plugins/ayla-channel" },
"dsh": { "profile": { "bundles": [ ..., "@elysia/ayla-channel" ] } }
```

装上之后：

- 多出两个工具：`ayla_exec`（Ayla 操作）、`ayla_read`（读取 Ayla 页面）；
- 入站消息进入事件面板（managed）或直接投递到会话（standalone）；
- 设置页可填 **后端地址 / 账号 / 密码**，不用碰配置文件。

### 6.1 可执行文件从哪来

插件按顺序找，第一个可用就停：

```text
1. 配置项 cliBin（绝对路径）
2. 环境变量 AYLA_BIN
3. <ElyH>/vendor/ayla-cli/.venv/bin/ayla（Windows: Scripts\ayla.exe）
4. PATH 里的 ayla
```

四个都不通 → 插件挂载失败并给出明确文案（「Ayla CLI 未安装」），
不是静默空转。

详细插件契约见 `Elysia-Harness/docs/plugins/ayla-channel.zh.md`。

## 7. 两种入口的关系

| | 终端 / MCP | DSH 插件 |
|---|---|---|
| 谁启动 CLI | 人，或 agent 的 MCP 客户端 | 插件作为子进程启动 |
| 配置目录 | `~/.ayla-cli` | `<dsh home>/ayla-channel`（隔离） |
| 登录态 | `ayla login` 交互 | 设置页填写，插件非交互登录 |
| 入站 | 不存在（REPL 自己轮询/WS 刷新） | `ayla watch` 事件流 → Context Gate |

**隔离是刻意的**：插件不能复用你终端里那份 session。否则你在终端 `ayla logout`，
DSH 里的爱莉会突然掉线，而且查不出原因。

## 8. 需要给 CLI 补的三个入口

现有 CLI 只有 `ayla` / `ayla mcp` / `ayla exec` / `ayla login`。插件还需要：

| 命令 | 用途 | 要求 |
|---|---|---|
| `ayla watch --json` | 把 WS 事件以 **NDJSON** 写到 stdout，一行一个事件 | stdout 只有事件，日志走 stderr；断线自动重连并输出 `resume` 事件 |
| `ayla login --username ... --password-stdin` | 非交互登录，供插件调用 | 不读 TTY；密码只从 stdin 读；失败退出码非 0 并输出 `{code,message}` |
| `ayla status --json` | 登录态 / 连接态 / 未读 / 版本 | 只读，不触发网络写操作 |

这三个是插件唯一要求 CLI 扩的地方，其余全部复用。

## 9. 版本与兼容

- 单一版本号：`pyproject.toml` 的 `version` 是唯一事实源，打 tag `vX.Y.Z`。
- **两个上层仓库各钉一个 submodule 提交**，彼此可以不同步；不同步由运行时发现，不靠自觉。
- 插件启动时执行 `ayla status --json`，把 `version` 与自己声明的
  `requiredCliVersion`（semver range）比对；不满足直接报错并提示当前版本与所需版本，
  **不静默降级**。
- CLI 命令语法变化时，插件文档里的命令表要同步——两份文档分别落在两个仓库，
  靠版本号与这份契约对齐。

## 10. 边界

- **只改 `cli/`**：不修改 Ayla backend / web。
- 不实现 Ayla 的 REST 直连（那是 CLI 的事）；插件不重复实现 API 客户端。
- 不接管工具可见性：`ayla_exec`/`ayla_read` 是普通工具，按会话限制由 VillV-Helix 负责。
- 不内置推流与 LiveKit：直播 `l start` 只改状态，语音房只做文本与成员（与 CLI 现状一致）。

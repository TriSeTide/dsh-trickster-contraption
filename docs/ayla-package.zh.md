# @trisetide/trickster-contraption · 愚戏之匣

> 状态：**已实现，待真实 Ayla 联调**。CLI 与插件半边（MCP 注册、入站、设置页）均已落地；
> 独立二进制由 CI 构建，本地已通过源码兜底路径验证。
> 插件契约见 `Elysium-Harness/docs/plugins/trickster-contraption.zh.md`。
> 发布细节见 [release.zh.md](./release.zh.md)，验收清单见 [acceptance.zh.md](./acceptance.zh.md)。

## 1. 一个仓库，三种形态

`dsh-trickster-contraption` 是**唯一发布单元**，同时提供：

| 形态 | 入口 | 实现位置 | 谁用 |
|---|---|---|---|
| **命令行** | `ayla` | `ayla_cli/` | 人 |
| **MCP** | `ayla mcp` | `ayla_cli/mcp/` | 任意 MCP agent / 编辑器 |
| **DSH 插件** | `@trisetide/trickster-contraption` | `lib/index.js` + `cordis.patch.yml` | 任意 DSH |

三者共享同一个运行时：页面、认证、REST/WS 客户端、图片附件、MCP 工具实现都只有一份。

**关键：用户不需要 Python，也不需要构建任何东西。**

npm 包按平台附带**预编译可执行文件**（`ayla` / `ayla.exe`），由 CI 用 PyInstaller 产出。
`npm install` 完成即可用；只有开发者从源码跑时才需要 Python 3.11+。

```text
                         ┌─────────────────────────────┐
  人 ──终端─────────────▶│  ayla（预编译可执行文件）     │──REST/WS──▶ Ayla 后端
                         │  或 python -m ayla_cli（开发）│
  Agent ──MCP──────────▶│                             │
                         │                             │
  DSH ──bundle row─────▶│  lib/index.js → 解析二进制    │
                         └─────────────────────────────┘
```

**为什么插件与 CLI 同仓**：`lib/index.js` 定位包根并以它为 `cwd` 启动可执行文件——
CLI 是这个插件仓库的载荷，不是平级依赖。拆成两个仓库会得到两个必须永远同版本的
npm 包，却没有换来实现上的任何好处。

**为什么不再拆到 ElyH**：本仓库与 `hoarding-calico` 等同构——所有 `@deepseek-ai/*`
从 npm 解析，不 `link:` 任何 ElyH 检出，可装进任意 DSH；ElyH 里只是它的 submodule 指针。

## 2. 目录

```text
dsh-trickster-contraption/
├── package.json                  # @trisetide/trickster-contraption
├── cordis.patch.yml              # 一条 bundle row
├── src/                          # Host + Client 源码（TS）
│   ├── index.ts                  # 插件入口：注册 MCP、服务、工具名
│   ├── service.ts                # 入站/模式/队列/设置 RPC
│   ├── binary.ts                 # 可执行文件解析（平台包 → env → 源码兜底）
│   ├── mcp.ts                    # mcpManager 注册与健康探测
│   ├── inbound.ts                # NDJSON → 事件
│   ├── state.ts                  # 状态文件
│   ├── constants.ts              # kind、工具名、limits
│   └── client/                   # 设置页
├── lib/                          # 构建产物（lib/index.js、lib/client.js）
├── build/                        # tsdown client 预设（从 hoarding-calico 复制）
├── ayla_cli/                     # Python 运行时
├── scripts/
│   ├── install.ps1 / install.sh  # 开发者安装（pip）
│   ├── build-binary.py           # PyInstaller 打包
│   └── sync-version.mjs          # 平台包版本同步
├── npm/                          # 平台子包（发布用）
│   ├── win32-x64/package.json
│   ├── linux-x64/package.json
│   └── ...
├── tests/                        # vitest + pytest
└── docs/
```

### 2.1 两个上层仓库

| 上层仓库 | 子模块名 | 用途 |
|---|---|---|
| `Elysium-Harness` | `trickster-contraption` | DSH 插件入口 |
| `Ayla` | `Ayla-Cli` | Ayla 自带 CLI 分发 |

两个指针可不同步；不同步由运行时 `status` 校验发现。

## 3. 安装

### 3.1 作为 DSH 插件（推荐，零依赖）

```bash
# 在任意 DSH profile 里
pnpm add @trisetide/trickster-contraption
```

`optionalDependencies` 会按当前平台自动装对应的二进制子包。**不需要 Python**。

### 3.2 作为命令行（npm）

```bash
npm i -g @trisetide/trickster-contraption
ayla --help
ayla login
ayla
```

### 3.3 作为 pip 包（开发者 / 已有 Python）

```powershell
cd <仓库根>
powershell -ExecutionPolicy Bypass -File scripts/install.ps1
```

```bash
cd <仓库根>
bash scripts/install.sh
```

### 3.4 平台矩阵

| 平台 | 子包 | 状态 |
|---|---|---|
| Windows x64 | `@trisetide/trickster-contraption-win32-x64` | 首发 |
| macOS arm64 | `...-darwin-arm64` | 首发 |
| macOS x64 | `...-darwin-x64` | 首发 |
| Linux x64 | `...-linux-x64` | 首发 |
| Linux arm64 | `...-linux-arm64` | 首发 |

**没有折中**：五个平台都发。装不上的平台会拿到明确报错，而不是悄悄退回「请自行安装 Python」。

## 4. 命令行

```bash
ayla login --base-url https://<server>/api/v1
ayla                  # 常驻 REPL
ayla --plain          # 管道 / CI
ayla exec "text 你好"  # 一次性执行
```

常用命令（REPL 内 `?` 查看全部）：

```text
h / gr / v / l / p / g / m / s / me / fav      全局导航
gr open <群id> chat                            进群聊
text 你好 / poke <用户id> / reply <seq> 内容     消息
l open <id> / l danmaku 来了 / l start          直播
p open <id> / p comment 好看                    帖子
m requests / m accept <id>                      认证消息
```

列表一律用后端主键寻址，不用行号；命令可带或不带前导斜杠。

## 5. MCP

```bash
ayla mcp
```

| 工具 | 作用 |
|---|---|
| `ayla_exec` | 执行一条命令，等页面稳定，返回完整 Page（文本 + 图片 + structuredContent） |
| `ayla_read` | 只读当前页，不执行命令、不导航、不写、不推进已读 |

任意 MCP 客户端配置：

```json
{
  "type": "stdio",
  "command": "ayla",
  "args": ["mcp"],
  "env": { "AYLA_BASE_URL": "https://<server>/api/v1" }
}
```

**只暴露这两个工具**：导航、发消息、发弹幕都是命令，不是工具。

## 6. DSH 插件

### 6.1 可执行文件解析

`lib/index.js` 按顺序解析，第一个可用就停：

```text
1. 配置项 cliBin（绝对路径）
2. 环境变量 AYLA_BIN
3. optionalDependencies 里的平台子包（require.resolve 定位 bin/ayla[.exe]）
4. 包内 .venv（Windows: Scripts/ayla.exe，POSIX: bin/ayla）
5. PATH 上的 ayla
6. 兜底：python -m ayla_cli mcp（校验 >=3.11 且依赖可导入）
```

全部失败 → **挂载失败并报明确错误**，不留空壳。

启动前执行 `ayla status --json` 做健康检查；失败则把 MCP server 标为 `failed`，
设置页显示原因（不是静默零工具）。

### 6.2 入站事件（managed / standalone）

| 模式 | 条件 | 行为 |
|---|---|---|
| **managed** | Daybreak-Sentinel 已挂载且开关打开 | 注册 kind + publish；订阅/队列/注入由 Daybreak-Sentinel 负责 |
| **standalone** | 默认；或无 Daybreak-Sentinel | 自己订阅、排队，投递到目标会话 |

两个 kind：

| kind | nameZh |
|---|---|
| `trickster-contraption.message` | Ayla 消息 |
| `trickster-contraption.notice` | Ayla 通知 |

数据源：`ayla watch --json`（NDJSON，一行一事件，断线重连并输出 `resume`）。

### 6.3 设置页

`settings.section` 一节：

| 字段 | 说明 |
|---|---|
| 后端地址 | `baseUrl` |
| 账号 | `username` |
| 密码 | 写入 `ctx.credentials`，不回显、不回传、不进日志 |
| 连接状态 | CLI 版本 / 登录态 / MCP server 状态 / 最近错误 |
| 模式开关 | 仅在 Daybreak-Sentinel 可用时显示 |
| 独立模式订阅 | 仅在 standalone 模式显示：从当前 DSH 会话中选择目标会话与事件类型；managed 模式下由 Daybreak-Sentinel 的事件订阅负责 |

## 7. 配置目录隔离

插件子进程设 `AYLA_CONFIG_DIR=<dsh home>/trickster-contraption`，与人的 `~/.ayla-cli` 分开。
否则终端 `ayla logout` 会让 DSH 连接莫名失效。

## 8. CLI 需要补的入口

| 命令 | 用途 | 要求 |
|---|---|---|
| `ayla watch --json` | NDJSON 事件流 | stdout 只有事件；断线重连并输出 `resume` |
| `ayla login --username --password-stdin` | 非交互登录 | 不读 TTY；密码只从 stdin；失败非 0 退出并输出 `{code,message}` |
| `ayla status --json` | 状态查询 | 只读；含 version / loggedIn / baseUrl / connected |

## 9. 版本与兼容

- `pyproject.toml` 与 `package.json` 的 `version` 由 `scripts/sync-version.mjs` 强制一致；
- 五个平台子包的版本与主包一致，发布时校验；
- `package.json` 的 `engines` 声明 `dsh` / `node`（npm 可校验）；
  `python` 仅作为开发者文档字段；
- 插件启动跑 `ayla status --json`，比对 `requiredCliVersion`；不满足报错，不降级。

## 10. npm 发布

见 [release.zh.md](./release.zh.md)。要点：

- 主包 `files` 不含 `tests/`、不含 `src/`（只发 `lib/`、`cordis.patch.yml`、`ayla_cli/`、`scripts/`、`docs/`）；
- 五个平台子包各含一个可执行文件，`os`/`cpu` 字段限定安装；
- 发布顺序：先平台包，再主包；
- CI：`build-binaries.yml` 产出构件 → `publish.yml` 按序发布。

## 11. 边界

- 只改本仓库，不改 Ayla backend / web。
- 不重复实现 API 客户端：插件不写 REST 直连，全部经 CLI。
- 不做推流与 LiveKit 音频：`l start` 只改直播状态；语音房只做文本与成员。
- 不接管工具可见性：`ayla_exec`/`ayla_read` 是普通 MCP 工具，
  会话级限制由 Relentless-Sword 的 `tools.restrict()` 负责。
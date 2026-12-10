# @elysium/trickster-contraption · 愚戏之匣——Ayla Cli

Ayla Cli 是 Ayla 的常驻交互式文本运行时，同时以三种形态提供同一套能力：

| 形态 | 入口 | 用途 |
|---|---|---|
| **DSH 插件** | `@elysium/trickster-contraption` | 在 DSH 中挂载 Ayla CLI 的 MCP server，让模型直接调用 `ayla_exec` / `ayla_read` |
| **MCP** | `ayla mcp` | stdio MCP server，可接入任意 MCP agent 或编辑器 |
| **命令行** | `ayla` | 常驻交互式 REPL、`ayla exec` 一次性命令、`ayla login` 本地会话 |

三种形态共享同一个 Python 运行时 `ayla_cli`：页面、认证、REST/WS 客户端、图片附件与 MCP 工具实现都只有一份。DSH 插件只是在 MCP server 外面加了一层 Cordis bundle，不复制 Ayla API 客户端。

## DSH 插件

插件包是 `@elysium/trickster-contraption`，通过 `dsh.bundle.patch` 挂载。它会：

- 找到本仓库根目录并启动 `python -m ayla_cli mcp`；
- 通过宿主的 MCP manager 注册 serverName `ayla`；
- 让模型看到 MCP 工具 `mcp__ayla__ayla_exec` 与 `mcp__ayla__ayla_read`。

挂载前请先安装本仓库的 Python 依赖：

```powershell
python -m pip install -e .
# 或：powershell -ExecutionPolicy Bypass -File scripts/install.ps1
```

在 DSH profile 中增加依赖与 bundle：

```json
{
  "dependencies": {
    "@elysium/trickster-contraption": "link:E:/Elysium-AyerElysia/Elysium/Elysium-Harness/trickster-contraption"
  },
  "dsh": {
    "profile": {
      "bundles": ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app", "@elysium/trickster-contraption"]
    }
  }
}
```

插件要求宿主已挂载 `@deepseek-ai/dsh-mcp-manager`；Web profile 默认满足。没有 `mcpManager` 时插件不会伪装成可用。

## MCP

```powershell
python -m ayla_cli mcp
```

或在任意 MCP 客户端中配置：

```json
{
  "type": "stdio",
  "command": "python",
  "args": ["-m", "ayla_cli", "mcp"],
  "cwd": "<本仓库根目录>",
  "env": {
    "AYLA_BASE_URL": "https://<server>/api/v1",
    "AYLA_CONFIG_DIR": "<可选：隔离的配置目录>"
  }
}
```

MCP 只暴露两个工具：

| 工具 | 作用 |
|---|---|
| `ayla_exec` | 执行一条 Ayla 命令，等页面稳定后返回完整 Page 与图片附件 |
| `ayla_read` | 只读当前页面，不执行命令、不导航、不写 |

## 命令行

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts/install.ps1
ayla --help
ayla login
ayla
```

```bash
# Linux / macOS
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
ayla --help
ayla login
ayla
```

常用入口：

- `ayla`：常驻交互式 REPL，全屏页面 + 底部输入行；
- `ayla exec "..."`：一次性执行命令；
- `ayla mcp`：stdio MCP server；
- `ayla login` / `ayla logout`：本地会话；
- `ayla config set base-url ...`：切换 Ayla 后端。

## 仓库结构

```text
.
├── package.json                 # DSH bundle 包
├── cordis.patch.yml             # 一条 bundle row
├── lib/index.js                 # DSH -> Ayla MCP bridge
├── pyproject.toml               # pip 包 ayla-cli
├── ayla_cli/                    # Python CLI / MCP / 页面 / API 客户端
├── scripts/                     # install.ps1 / install.sh / uninstall.*
├── docs/                        # Ayla CLI 设计文档与原始 README
└── tests/                       # pytest
```

## 子模块拓扑

本仓库同时被两个上层仓库作为 submodule 引用，两个上层仓库各自钉住一个提交：

| 上层仓库 | 子模块名 | 说明 |
|---|---|---|
| `Elysium-Harness` | `trickster-contraption` | DSH 插件入口；用于在 ElyH 中挂载 Ayla CLI |
| `Ayla` | `Ayla-Cli` | Ayla 自带 CLI 分发入口 |

子模块名不同，但指向同一个仓库。两个指针可以不同步：Ayla 跟随 CLI 发版，ElyH 只在需要新能力时抬指针。

## 开发

```powershell
python -m compileall -q ayla_cli
python -m pytest -q
```

DSH 插件侧不需要构建；`lib/index.js` 是可直接加载的 ESM。修改 MCP server 或 CLI 时，重新安装 Python 依赖并跑 pytest。

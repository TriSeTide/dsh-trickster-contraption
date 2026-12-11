# Ayla CLI

Ayla 的常驻交互式文本运行时，以及给 DSH 模型使用的两个 MCP 工具。

- `ayla`：常驻交互式 REPL（页面 + 输入行 + 状态栏）
- `ayla mcp`：stdio MCP server，暴露 `ayla_exec` 与 `ayla_read`
- `ayla exec "..."`：一次性脚本入口（非主形态）
- `ayla login` / `ayla logout`：本地会话
- `ayla config set base-url ...`：切换服务器后端

## Windows 全局安装

~~~powershell
cd Ayla/cli
powershell -ExecutionPolicy Bypass -File scripts/install.ps1
# 把 %USERPROFILE%\.local\bin 加入 PATH 后：
ayla --help
~~~

安装脚本优先用 pipx；没有 pipx 时创建 cli/.venv，并在 %USERPROFILE%\.local\bin 生成 ayla.cmd。

## Linux 全局安装

Ubuntu/Debian 先装 Python 工具（只需一次）：

~~~bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
# 或者：sudo apt install -y pipx
~~~

然后：

~~~bash
cd Ayla/cli
bash scripts/install.sh
# 如果 ~/.local/bin 不在 PATH：
export PATH="$HOME/.local/bin:$PATH"
ayla --help
~~~

安装脚本优先用 pipx；没有 pipx 时创建 cli/.venv 并链接到 ~/.local/bin/ayla。
系统级安装：`PREFIX=/usr/local bash scripts/install.sh`（需要权限）。

卸载命令：`bash scripts/uninstall.sh`。

## 连接服务器后端

默认是 `http://127.0.0.1:8100`。本项目现网：

- 主直连：`https://s.ayla.example.com:26211/api/v1`（国内快）
- CF 兜底：`https://ayla.example.com/api/v1`（较慢）

连接服务器：

~~~bash
ayla config set base-url https://ayla.example.com/api/v1
ayla login
~~~

或登录时直接指定：

~~~bash
ayla login --base-url https://ayla.example.com/api/v1
~~~

也可用环境变量覆盖：

~~~bash
AYLA_BASE_URL=https://ayla.example.com/api/v1 ayla
~~~

优先级：`AYLA_BASE_URL` > `~/.ayla-cli/config.json` > 默认本地地址。

## 本地运行（Windows 开发机）

~~~powershell
cd cli
& '../backend/.venv/Scripts/python.exe' -m ayla_cli login
& '../backend/.venv/Scripts/python.exe' -m ayla_cli
~~~

真实终端里 `ayla` 默认全屏文本重绘（alternate screen）；每次命令清屏重画整页，输入行在底部。
管道/CI 自动退回行式快照；也可强制：

~~~powershell
& '../backend/.venv/Scripts/python.exe' -m ayla_cli --plain
& '../backend/.venv/Scripts/python.exe' -m ayla_cli --screen
~~~

MCP：

~~~powershell
& '../backend/.venv/Scripts/python.exe' -m ayla_cli mcp
~~~

DSH 的 MCP server 配置：
- command：Ayla/backend/.venv/Scripts/python.exe（Linux 用 Ayla/cli/.venv/bin/python）
- args：-m ayla_cli mcp
- cwd：Ayla/cli
- env：AYLA_BASE_URL=https://<server>/api/v1，或让 MCP 进程使用与 ayla login 相同的 AYLA_CONFIG_DIR/HOME。

如果 DSH 是系统服务、HOME 与登录用户不同，建议直接在 MCP env 里设置 AYLA_BASE_URL 和 AYLA_CONFIG_DIR，避免找不到 ~/.ayla-cli。

模型只应使用两个工具：ayla_exec 与 ayla_read。两者都返回完整 Page 和当前页图片附件。

## 命令形态与页面持久

`ayla_exec` 接受四种等价写法：

- `ayla m open <用户id> text <内容>`：带 `ayla` 前缀的完整命令
- `m open <用户id> text <内容>`：省略 `ayla` 的完整命令
- 先 `m`，再 `open <用户id>`，再 `text <内容>`：从当前页逐级输入
- 先 `m open <用户id>`，再 `text <内容>`：打开目标后直接续写动作

当前页面路径可以充当逐级命令的前缀：在消息中心输入 `open <用户id>` 等同于 `m open <用户id>`；命令后半段会接在当前页语义上。切换上级页面的命令（如 `p`、`gr`、`b`）不继承当前页前缀。

MCP server 在 DSH 会话存活期间保持同一个运行时；页面栈和当前页写入 `state.db`，因此 MCP 重启或下次打开时，`ayla_read` 看到的至少是上次的页面，通常还会叠加本次执行的页面。

## 配置/路径

- 配置：`~/.ayla-cli/config.json`
- 会话：`~/.ayla-cli/session.json`（0600）
- 状态库：`~/.ayla-cli/state.db`
- 缓存：`~/.ayla-cli/cache`

## 测试

~~~powershell
cd cli
& '../backend/.venv/Scripts/python.exe' -m pytest -q
& '../backend/.venv/Scripts/python.exe' scripts/smoke_mcp.py
~~~

Linux：

~~~bash
cd Ayla/cli
.venv/bin/python -m pytest -q
.venv/bin/python scripts/smoke_mcp.py
~~~

## 边界

- 只改 `cli/`，不修改 Ayla Web/backend。
- Phase 1 只做图片附件；语音/视频/直播暂不实现。
- 页面只输出当前 viewport/window，不输出整个历史。
- 图片 base64 不写进 Page.text；只在工具结果的 image block 里。

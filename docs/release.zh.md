# 打包与发布

> 目标：`npm i @trisetide/trickster-contraption` 之后**没有任何额外步骤**就能用——
> 不需要 Python、不需要编译、不需要改配置。
>
> 本文是实现契约。任何偏离都要先改本文。

## 1. 产物清单

一次发布产出 **6 个 npm 包**：

| 包名 | 内容 | os / cpu |
|---|---|---|
| `@trisetide/trickster-contraption` | 主包：`lib/`、`cordis.patch.yml`、`ayla_cli/`、`scripts/`、`docs/` | 任意 |
| `@trisetide/trickster-contraption-win32-x64` | `bin/ayla/**` | win32 / x64 |
| `@trisetide/trickster-contraption-darwin-arm64` | `bin/ayla/**` | darwin / arm64 |
| `@trisetide/trickster-contraption-darwin-x64` | `bin/ayla/**` | darwin / x64 |
| `@trisetide/trickster-contraption-linux-x64` | `bin/ayla/**` | linux / x64 |
| `@trisetide/trickster-contraption-linux-arm64` | `bin/ayla/**` | linux / arm64 |

主包 `optionalDependencies` 全列五项。npm 按 `os`/`cpu` 只安装匹配的那一个；
其余四项安装时被跳过（这是 npm 平台包的标准机制）。

## 2. 主包 package.json 契约

```json
{
  "name": "@trisetide/trickster-contraption",
  "version": "0.1.0",
  "type": "module",
  "main": "./lib/index.js",
  "exports": {
    ".": { "types": "./lib/index.d.ts", "default": "./lib/index.js" },
    "./client": { "types": "./src/client/index.ts", "default": "./lib/client.js" },
    "./src/*": "./src/*",
    "./package.json": "./package.json",
    "./cordis.patch.yml": "./cordis.patch.yml"
  },
  "files": [
    "lib/**/*.js",
    "lib/**/*.d.ts",
    "lib/**/*.map",
    "src/client/**/*.ts",
    "src/client/**/*.tsx",
    "src/client/**/*.css",
    "cordis.patch.yml",
    "ayla_cli/**/*.py",
    "pyproject.toml",
    "scripts/install.ps1",
    "scripts/install.sh",
    "docs/**/*.md",
    "README.md"
  ],
  "optionalDependencies": {
    "@trisetide/trickster-contraption-win32-x64": "0.1.0",
    "@trisetide/trickster-contraption-darwin-arm64": "0.1.0",
    "@trisetide/trickster-contraption-darwin-x64": "0.1.0",
    "@trisetide/trickster-contraption-linux-x64": "0.1.0",
    "@trisetide/trickster-contraption-linux-arm64": "0.1.0"
  },
  "engines": {
    "node": "^24.22.3 || >=26.13.1",
    "dsh": "^0.3.0-rc.2"
  }
}
```

**不要**把 `tests/`、`src/*.ts`（Host 源码）、`build/` 放进 `files`。
主包只发运行需要的东西；源码只发 Client 需要的 `src/client/**`（`./client` 的 types 指向它）。

## 3. 平台子包契约

每个 `npm/<platform>/package.json`：

```json
{
  "name": "@trisetide/trickster-contraption-win32-x64",
  "version": "0.1.0",
  "description": "Ayla CLI binary for Windows x64",
  "license": "MIT",
  "os": ["win32"],
  "cpu": ["x64"],
  "files": ["bin/**"],
  "engines": { "node": "^24.22.3 || >=26.13.1" },
  "publishConfig": { "access": "public" }
}
```

**必须**有 `os` 和 `cpu`——否则 npm 会在所有平台安装它，白白多下载几十 MB。
**不要**给子包写 `main`/`exports`：它不导出模块，只是二进制载体。

## 4. 二进制构建

### 4.1 入口

`scripts/build-binary.py`：

```bash
python scripts/build-binary.py --output dist/ayla[.exe]
```

实现要点：

- PyInstaller `--onedir --name ayla`，产出 `dist/ayla/ayla[.exe]` 与依赖库；
- 入口 `ayla_cli/__main__.py`（`main()` 返回 int）；
- `--hidden-import` 补齐动态导入（`ayla_cli.pages.*`、`ayla_cli.platforms.*` 若存在）；
- `--collect-all` 用于 `PIL`（Pillow 的插件是运行期才导入的）；
- 输出到 `dist/`，CI 只上传这个文件。

### 4.2 为什么是 onedir

实测 onefile 每次启动要自解压 60 MB，耗时约 **16 秒**，超过插件 15 秒的 CLI 探测预算，
DSH 启动会被拖死。onedir 启动约 1–2 秒，平台子包仍只多一个目录。

纯 Python 依赖（httpx / websockets / Pillow），没有原生扩展编译需求。

## 5. CI

### 5.1 `build-binaries.yml`

触发：`workflow_dispatch` 或 tag `v*`。

矩阵：

| runner | 产物名 | 目标平台 |
|---|---|---|
| `windows-latest` | win32-x64 | Windows x64 |
| `macos-14` | darwin-arm64 | macOS Apple Silicon |
| `macos-13` | darwin-x64 | macOS Intel |
| `ubuntu-latest` | linux-x64 | Linux x64 |
| `ubuntu-24.04-arm` | linux-arm64 | Linux arm64 |

步骤：checkout → setup-python 3.11 → `pip install -e ".[build]"` → 
`python scripts/build-binary.py` → 上传 artifact。

**`[build]` extra 不能省**：PyInstaller 冻结后，setuptools 的 `pkg_resources`
运行期钩子会导入 `jaraco.text`；构建环境里没有它，exe 启动即崩（`No module named 'jaraco'`）。
`pyproject.toml` 的 `build` extra 同时装 `pyinstaller` 与 `jaraco.text`。

**Linux 构建必须在最低 glibc 的 runner 上做**（`ubuntu-latest` = 24.04，glibc 2.39）。
若用户要在更老的发行版跑，需要改用 `ubuntu-22.04` 或容器构建。**首发用 22.04**。

### 5.2 `publish.yml`

触发：`release: published`。

顺序（不可颠倒）：

```text
1. pnpm install --frozen-lockfile
2. pnpm run typecheck
3. pnpm test
4. pnpm run build
5. pnpm run bundle
6. python -m pytest -q
7. node scripts/sync-version.mjs --check      # 主包与五个子包版本必须一致
8. 发布五个平台子包（各自 npm publish --access public）
9. 发布主包
```

**平台包先发**：主包的 `optionalDependencies` 指向具体版本，主包先发会导致
安装时找不到对应版本的平台包。

### 5.3 需要的 secret

`NPM_TOKEN`（granular token，对 `@elysium` scope 有 publish 权限）。

## 6. 版本同步

`scripts/sync-version.mjs`：

```bash
node scripts/sync-version.mjs 0.2.0     # 写主包 + 五子包 + pyproject.toml
node scripts/sync-version.mjs --check   # 只校验，不一致退出 1
```

唯一事实源是 `pyproject.toml` 的 `version`；脚本把其余六处改成同值。
CI 的 `--check` 必须通过才能发布。

## 7. 发布前检查清单

- [ ] `pnpm run typecheck` 通过
- [ ] `pnpm test` 通过（vitest）
- [ ] `python -m pytest -q` 通过
- [ ] `pnpm run build && pnpm run bundle` 产物齐全：`lib/index.js`、`lib/index.d.ts`、`lib/client.js`
- [ ] `node scripts/sync-version.mjs --check` 通过
- [ ] `npm pack --dry-run` 只包含 §2 列出的文件
- [ ] 五个平台包各含且仅含一个 `bin/ayla[.exe]`
- [ ] 在干净环境里 `npm i` 后 `npx ayla status --json` 可执行（无 Python）
- [ ] 在干净 DSH profile 里挂载后，模型能看到 `mcp__ayla__ayla_exec`

## 8. 失败处理

| 情况 | 处理 |
|---|---|
| 某平台构建失败 | **不发主包**。主包的 optionalDependencies 会指向不存在的版本，安装会报错 |
| 平台包已发布但主包失败 | 重跑只发主包；平台包已存在会 403，改用 `--force` 之前先确认版本号是否该抬 |
| 版本号不一致 | `sync-version.mjs 0.2.0` 重写后重跑 |
| `npm pack` 混入 tests | 检查 `files`；`tests/` 绝不能在列表里 |
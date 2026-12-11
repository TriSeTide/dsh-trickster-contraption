/**
 * Resolve the Ayla CLI executable used by the plugin.
 *
 * Resolution order (first hit wins):
 *   1. `config.cliBin`
 *   2. `AYLA_BIN` environment variable
 *   3. the platform optional dependency `@trisetide/trickster-contraption-<platform>-<arch>/bin/ayla/ayla[.exe]`
 *   4. `<packageRoot>/.venv/(Scripts|bin)/ayla[.exe]`
 *   5. `ayla` on PATH
 *   6. `python|python3 -m ayla_cli` (Python >= 3.11 with httpx/websockets/PIL)
 *
 * Every filesystem and process probe is injected through {@link BinaryProbeIO}
 * so the order can be tested without touching the real machine.
 *
 * @module @trisetide/trickster-contraption/binary
 */

import { execFile } from 'node:child_process'
import { stat } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { delimiter, dirname, join } from 'node:path'
import { TricksterContraptionError } from './errors.ts'

/** Result of one child-process run. */
export interface CommandResult {
  /** Process exit code; a spawn failure is reported by rejecting the run. */
  readonly code: number
  /** Captured standard output. */
  readonly stdout: string
  /** Captured standard error. */
  readonly stderr: string
}

/** Options accepted by {@link BinaryProbeIO.run}. */
export interface RunOptions {
  /** Working directory for the child. */
  readonly cwd?: string
  /** Extra environment merged over the inherited process environment. */
  readonly env?: Readonly<Record<string, string | undefined>>
  /** Text piped to the child's stdin. */
  readonly input?: string
  /** Kill the child after this many milliseconds. */
  readonly timeoutMs?: number
}

/** Every side effect binary resolution needs. */
export interface BinaryProbeIO {
  /** Host platform (Node's `process.platform` vocabulary). */
  readonly platform: NodeJS.Platform
  /** Host architecture (Node's `process.arch` vocabulary). */
  readonly arch: string
  /** Environment variables; only `AYLA_BIN` and `PATH` are read. */
  readonly env: Readonly<Record<string, string | undefined>>
  /** Absolute package root. */
  readonly packageRoot: string
  /** Whether a regular file exists at `path`. */
  fileExists(path: string): Promise<boolean>
  /** Locate an installed package directory, or undefined when absent. */
  resolvePackage(packageName: string): Promise<string | undefined>
  /** Locate an executable on PATH, or undefined when absent. */
  which(command: string): Promise<string | undefined>
  /** Run one child process. */
  run(command: string, args: readonly string[], options?: RunOptions): Promise<CommandResult>
}

/** Where a resolved CLI came from. */
export type BinarySource =
  | 'config'
  | 'env'
  | 'optional-dependency'
  | 'venv'
  | 'dev-build'
  | 'path'
  | 'python'

/** One usable CLI invocation. */
export interface ResolvedCliBinary {
  /** Executable binary, or the Python interpreter for the fallback. */
  readonly kind: 'executable' | 'python'
  /** Program to execute. */
  readonly command: string
  /** Arguments that must precede every CLI subcommand. */
  readonly prefixArgs: readonly string[]
  /** Which resolution step won. */
  readonly source: BinarySource
  /** Human-readable location used for diagnostics. */
  readonly location: string
  /** Version reported by the Python probe, when that step won. */
  readonly version?: string
}

/** Options of {@link resolveCliBinary}. */
export interface ResolveCliBinaryOptions {
  /** Absolute user override from plugin config. */
  readonly configCliBin?: string | undefined
  /** Injected probes. */
  readonly io: BinaryProbeIO
}

/** One parsed semantic version. */
export type ParsedVersion = readonly [number, number, number]

/** Python probe that reports the interpreter version and required imports. */
export const PYTHON_PROBE = [
  'import json, sys',
  'info = {"version": "%d.%d.%d" % sys.version_info[:3], "ok": True}',
  'try:',
  '    import httpx, websockets',
  '    from PIL import Image',
  'except Exception as exc:',
  '    info["ok"] = False',
  '    info["error"] = str(exc)',
  'print(json.dumps(info))',
].join('\n')

/** Minimum Python accepted by the source fallback. */
const MIN_PYTHON: ParsedVersion = [3, 11, 0]

/** Parse `x.y.z` (an optional leading `v` and prerelease suffix are ignored). */
export function parseVersion(value: string): ParsedVersion | undefined {
  const match = /^v?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$/u.exec(value.trim())
  if (match === null) return undefined
  return [Number(match[1]), Number(match[2]), Number(match[3])]
}

/** Compare two parsed versions. */
export function compareVersions(left: ParsedVersion, right: ParsedVersion): number {
  for (let index = 0; index < 3; index += 1) {
    const a = left[index] ?? 0
    const b = right[index] ?? 0
    if (a !== b) return a < b ? -1 : 1
  }
  return 0
}

/**
 * Whether `version` satisfies a whitespace-separated semver range.
 *
 * Supports `>= > <= < =`, exact versions, caret ranges (same major, at least
 * the minor), and tilde ranges (same minor, at least the patch). Anything
 * unparsable fails closed.
 */
export function satisfiesVersion(version: string, range: string): boolean {
  const parsed = parseVersion(version)
  if (parsed === undefined) return false
  const tokens = range.trim().split(/\s+/u).filter(token => token !== '')
  if (tokens.length === 0) return true
  for (const token of tokens) {
    if (token === '*') continue
    const match = /^(>=|<=|>|<|=|\^|~)?v?(\d+)\.(\d+)\.(\d+)/u.exec(token)
    if (match === null) return false
    const operator = match[1] ?? '='
    const target: ParsedVersion = [Number(match[2]), Number(match[3]), Number(match[4])]
    const order = compareVersions(parsed, target)
    if (operator === '>=' && order < 0) return false
    if (operator === '>' && order <= 0) return false
    if (operator === '<=' && order > 0) return false
    if (operator === '<' && order >= 0) return false
    if (operator === '=' && order !== 0) return false
    if (operator === '^') {
      if (order < 0 || parsed[0] !== target[0]) return false
      // A caret on 0.x pins the minor (and 0.0.x pins the patch).
      if (target[0] === 0 && parsed[1] !== target[1]) return false
      if (target[0] === 0 && target[1] === 0 && parsed[2] !== target[2]) return false
    }
    if (operator === '~') {
      if (order < 0 || parsed[0] !== target[0] || parsed[1] !== target[1]) return false
    }
  }
  return true
}

/** File name of the CLI binary on one platform. */
export function binaryName(platform: NodeJS.Platform): string {
  return platform === 'win32' ? 'ayla.exe' : 'ayla'
}

/** Optional-dependency package name for one platform/arch pair. */
export function platformPackageName(platform: NodeJS.Platform, arch: string): string {
  return `@trisetide/trickster-contraption-${platform}-${arch}`
}

function executable(command: string, location: string, source: BinarySource): ResolvedCliBinary {
  return { kind: 'executable', command, prefixArgs: [], source, location }
}

/**
 * Resolve the CLI or reject with a diagnostic listing every attempted location.
 * @param options - user override plus injected probes.
 * @returns the first usable CLI invocation.
 * @throws {TricksterContraptionError} `CLI_NOT_FOUND` when all six steps fail.
 */
export async function resolveCliBinary(options: ResolveCliBinaryOptions): Promise<ResolvedCliBinary> {
  const { io } = options
  const attempted: string[] = []
  const name = binaryName(io.platform)

  const configured = options.configCliBin?.trim()
  if (configured !== undefined && configured !== '') {
    if (await io.fileExists(configured)) return executable(configured, configured, 'config')
    attempted.push(`config.cliBin: ${configured}（不存在）`)
  } else {
    attempted.push('config.cliBin: 未配置')
  }

  const fromEnv = io.env['AYLA_BIN']?.trim()
  if (fromEnv !== undefined && fromEnv !== '') {
    if (await io.fileExists(fromEnv)) return executable(fromEnv, fromEnv, 'env')
    attempted.push(`AYLA_BIN: ${fromEnv}（不存在）`)
  } else {
    attempted.push('AYLA_BIN: 未设置')
  }

  const packageName = platformPackageName(io.platform, io.arch)
  const packageDir = await io.resolvePackage(packageName)
  if (packageDir !== undefined) {
    const candidate = join(packageDir, 'bin', 'ayla', name)
    if (await io.fileExists(candidate)) return executable(candidate, candidate, 'optional-dependency')
    attempted.push(`平台包 ${packageName}/bin/${name}（不存在）`)
  } else {
    attempted.push(`平台包 ${packageName}（未安装）`)
  }

  const venv = join(io.packageRoot, '.venv', io.platform === 'win32' ? 'Scripts' : 'bin', name)
  if (await io.fileExists(venv)) return executable(venv, venv, 'venv')
  attempted.push(`.venv: ${venv}（不存在）`)

  // Local checkout: scripts/build-binary.py writes dist/ayla/ayla[.exe]. Not used by
  // npm installs (the platform subpackage wins earlier), but it lets a
  // development profile link this repository before the packages are published.
  const devBuild = join(io.packageRoot, 'dist', 'ayla', name)
  if (await io.fileExists(devBuild)) return executable(devBuild, devBuild, 'dev-build')
  attempted.push(`dist/: ${devBuild}（不存在）`)

  const onPath = await io.which('ayla')
  if (onPath !== undefined) return executable(onPath, onPath, 'path')
  attempted.push('PATH: 未找到 ayla')

  const pythonCommands = io.platform === 'win32' ? ['python', 'python3', 'py'] : ['python3', 'python']
  for (const command of pythonCommands) {
    try {
      const result = await io.run(command, ['-c', PYTHON_PROBE], { timeoutMs: 10_000 })
      if (result.code !== 0) {
        attempted.push(`${command} -m ayla_cli: 退出码 ${String(result.code)}`)
        continue
      }
      const info = parseProbe(result.stdout)
      if (info === undefined) {
        attempted.push(`${command} -m ayla_cli: 探测输出无法解析`)
        continue
      }
      const version = parseVersion(info.version)
      if (version === undefined || compareVersions(version, MIN_PYTHON) < 0) {
        attempted.push(`${command} -m ayla_cli: Python ${info.version} 低于 3.11`)
        continue
      }
      if (!info.ok) {
        attempted.push(`${command} -m ayla_cli: 缺少依赖 ${info.error ?? 'httpx/websockets/PIL'}`)
        continue
      }
      return { kind: 'python', command, prefixArgs: ['-m', 'ayla_cli'], source: 'python', location: command, version: info.version }
    } catch (error: unknown) {
      attempted.push(`${command}: ${error instanceof Error ? error.message : String(error)}`)
    }
  }

  throw new TricksterContraptionError(
    'CLI_NOT_FOUND',
    `Ayla CLI 未找到（已尝试 6 个位置）：\n${attempted.join('\n')}`,
    { attempted },
  )
}

interface PythonProbeInfo {
  readonly version: string
  readonly ok: boolean
  readonly error?: string
}

function parseProbe(stdout: string): PythonProbeInfo | undefined {
  for (const line of [...stdout.split(/\r?\n/u)].reverse()) {
    const trimmed = line.trim()
    if (trimmed === '') continue
    try {
      const parsed = JSON.parse(trimmed) as unknown
      if (typeof parsed !== 'object' || parsed === null) continue
      const record = parsed as Record<string, unknown>
      if (typeof record['version'] !== 'string') continue
      return {
        version: record['version'],
        ok: record['ok'] === true,
        ...(typeof record['error'] === 'string' ? { error: record['error'] } : {}),
      }
    } catch {
      // Not JSON; keep scanning earlier lines.
    }
  }
  return undefined
}

/** Build the production probe backed by Node's fs/path/child_process. */
export function createNodeBinaryIO(
  packageRoot: string,
  env: Readonly<Record<string, string | undefined>> = process.env,
  platform: NodeJS.Platform = process.platform,
  arch: string = process.arch,
): BinaryProbeIO {
  const require = createRequire(import.meta.url)
  return {
    platform,
    arch,
    env,
    packageRoot,
    async fileExists(path: string): Promise<boolean> {
      try {
        return (await stat(path)).isFile()
      } catch {
        return false
      }
    },
    async resolvePackage(packageName: string): Promise<string | undefined> {
      try {
        return dirname(require.resolve(`${packageName}/package.json`))
      } catch {
        try {
          return dirname(require.resolve(packageName))
        } catch {
          return undefined
        }
      }
    },
    async which(command: string): Promise<string | undefined> {
      const pathValue = env['PATH'] ?? env['Path'] ?? ''
      const extensions = platform === 'win32' ? ['', '.exe', '.cmd', '.bat'] : ['']
      for (const directory of pathValue.split(delimiter)) {
        if (directory === '') continue
        for (const extension of extensions) {
          const candidate = join(directory, command + extension)
          if (await this.fileExists(candidate)) return candidate
        }
      }
      return undefined
    },
    run(command: string, args: readonly string[], options: RunOptions = {}): Promise<CommandResult> {
      return new Promise<CommandResult>((resolve, reject) => {
        const child = execFile(
          command,
          [...args],
          {
            cwd: options.cwd,
            env: { ...process.env, ...options.env },
            timeout: options.timeoutMs ?? 15_000,
            windowsHide: true,
            maxBuffer: 8 * 1024 * 1024,
            encoding: 'utf8',
          },
          (error, stdout, stderr) => {
            const missing = (error as NodeJS.ErrnoException | null)?.code === 'ENOENT'
            if (missing) {
              reject(error)
              return
            }
            const exit = error === null ? 0 : typeof (error as { code?: unknown }).code === 'number' ? (error as { code: number }).code : 1
            resolve({ code: exit, stdout: String(stdout ?? ''), stderr: String(stderr ?? '') })
          },
        )
        if (options.input !== undefined) child.stdin?.end(options.input)
      })
    },
  }
}
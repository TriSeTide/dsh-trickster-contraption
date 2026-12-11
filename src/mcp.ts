/**
 * MCP registration and CLI health probing.
 *
 * The Ayla CLI's stdio MCP server is handed to the host `mcpManager` after
 * `status --json` confirms a compatible CLI version. A version mismatch or a
 * failed probe aborts the mount instead of exposing an empty tool surface.
 *
 * @module @trisetide/trickster-contraption/mcp
 */

import type { Context } from '@deepseek-ai/cordis'
import { mkdir, readdir, rm, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { createNodeBinaryIO } from './binary.ts'
import type { CommandResult, ResolvedCliBinary, RunOptions } from './binary.ts'
import { satisfiesVersion } from './binary.ts'
import {
  MCP_SERVER_NAME, TOOL_EXEC_ID, TOOL_EXEC_NAME_ZH, TOOL_READ_ID, TOOL_READ_NAME_ZH,
} from './constants.ts'
import { TricksterContraptionError } from './errors.ts'

/** Parsed `ayla status --json` payload. */
export interface CliStatus {
  /** CLI version. */
  readonly version: string
  /** Whether the CLI has a live login session. */
  readonly loggedIn: boolean
  /** Whether the CLI reports a live Ayla connection. */
  readonly connected: boolean
  /** Backend URL the CLI is configured for. */
  readonly baseUrl: string
}

/** Runner signature shared with {@link BinaryProbeIO.run}. */
export type CliCommandRunner = (
  command: string,
  args: readonly string[],
  options?: RunOptions,
) => Promise<CommandResult>

/** One entry submitted to the host MCP manager. */
export interface McpServerRegistration {
  /** Stdio transport. */
  readonly transport: 'stdio'
  /** Resolved executable. */
  readonly command: string
  /** CLI arguments; no shell interpolation. */
  readonly args: string[]
  /** Package root. */
  readonly cwd: string
  /** Child environment; carries the isolated config directory. */
  readonly env: Record<string, string>
  /** Startup budget in milliseconds. */
  readonly startupTimeoutMs: number
}

/** Minimal MCP manager face. */
export interface McpManagerPort {
  register(name: string, entry: McpServerRegistration): () => void
}

/** Minimal tool-name face of Relentless-Sword. */
export interface RelentlessSwordPort {
  registerToolName(toolId: string, nameZh: string): () => void
}

/** Options of {@link mountAylaMcp}. */
export interface MountAylaMcpOptions {
  /** Resolved CLI. */
  readonly binary: ResolvedCliBinary
  /** Plugin state directory; the CLI config lives under `<stateDir>/cli`. */
  readonly stateDir: string
  /** Package root used as the child working directory. */
  readonly packageRoot: string
  /** Accepted semver range. */
  readonly requiredCliVersion: string
  /** Injected command runner, for tests. */
  readonly run?: CliCommandRunner
}

/** Result of a successful mount. */
export interface MountAylaMcpResult {
  /** Status read during the version check. */
  readonly status: CliStatus
  /** Disposer that withdraws the MCP registration. */
  readonly dispose: () => Promise<void>
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseStatus(stdout: string): CliStatus | undefined {
  for (const line of [...stdout.split(/\r?\n/u)].reverse()) {
    const trimmed = line.trim()
    if (trimmed === '') continue
    try {
      const parsed = JSON.parse(trimmed) as unknown
      if (!isRecord(parsed) || typeof parsed['version'] !== 'string') continue
      return {
        version: parsed['version'],
        loggedIn: parsed['loggedIn'] === true,
        connected: parsed['connected'] === true,
        baseUrl: typeof parsed['baseUrl'] === 'string' ? parsed['baseUrl'] : '',
      }
    } catch {
      // Keep scanning; status may be preceded by a log line.
    }
  }
  return undefined
}

/**
 * Run `ayla status --json` and parse its payload.
 * @throws {TricksterContraptionError} `CLI_STATUS_FAILED` on a non-zero exit or unparsable output.
 */
export async function probeCliStatus(
  binary: ResolvedCliBinary,
  run: CliCommandRunner,
  env?: Readonly<Record<string, string>>,
): Promise<CliStatus> {
  let result: CommandResult
  try {
    result = await run(binary.command, [...binary.prefixArgs, 'status', '--json'], {
      timeoutMs: 60_000,
      ...(env === undefined ? {} : { env }),
    })
  } catch (error: unknown) {
    throw new TricksterContraptionError(
      'CLI_STATUS_FAILED',
      `Ayla CLI status --json 无法执行: ${error instanceof Error ? error.message : String(error)}`,
    )
  }
  const status = parseStatus(result.stdout)
  if (result.code !== 0 || status === undefined) {
    throw new TricksterContraptionError(
      'CLI_STATUS_FAILED',
      `Ayla CLI status --json 失败（退出码 ${String(result.code)}）`,
      { stderr: result.stderr.slice(0, 2_000) },
    )
  }
  return status
}

/** Supply Chinese display names for the two MCP tools. */
export function registerToolNames(ctx: Context): void {
  ctx.inject(['relentlessSword'], (scope) => {
    const relentlessSword = scope.get('relentlessSword') as RelentlessSwordPort | undefined
    if (relentlessSword === undefined) return
    scope.effect(
      () => relentlessSword.registerToolName(TOOL_EXEC_ID, TOOL_EXEC_NAME_ZH),
      'trickster-contraption: exec tool name',
    )
    scope.effect(
      () => relentlessSword.registerToolName(TOOL_READ_ID, TOOL_READ_NAME_ZH),
      'trickster-contraption: read tool name',
    )
  })
}

/**
 * Validate the CLI version and register its stdio MCP server.
 * @param ctx - host context carrying `mcpManager`.
 * @param options - resolved CLI, state directory, and version range.
 * @returns the probed status and the registration disposer.
 * @throws {TricksterContraptionError} when `mcpManager` is missing, the probe
 * fails, or the version does not satisfy the required range.
 */
export async function mountAylaMcp(ctx: Context, options: MountAylaMcpOptions): Promise<MountAylaMcpResult> {
  const mcpManager = ctx.get('mcpManager') as McpManagerPort | undefined
  if (mcpManager === undefined) {
    throw new TricksterContraptionError('MCP_UNAVAILABLE', 'trickster-contraption: 宿主没有 mcpManager，无法注册 Ayla MCP server')
  }
  const run = options.run ?? createNodeBinaryIO(options.packageRoot).run
  // PyInstaller onefile extracts into TEMP. Some hosts (sandboxes, locked-down
  // Windows services) point TEMP at a non-writable directory, which makes the
  // binary exit -1 before it can print anything. Give the child its own.
  const runtimeRoot = join(options.stateDir, 'cli', 'tmp')
  // Every process gets its own extraction root: PyInstaller onefile unpacks
  // ~60 MB on each start, and sharing one directory across DSH instances makes
  // concurrent starts scan hundreds of stale _MEI trees until the 15 s probe
  // times out. Per-pid directories also let a leftover from a killed process
  // be pruned without touching a live instance.
  const runtimeDir = join(runtimeRoot, 'run-' + String(process.pid))
  await mkdir(runtimeDir, { recursive: true })
  await pruneStaleExtractions(runtimeRoot)
  const childEnv = {
    AYLA_CONFIG_DIR: join(options.stateDir, 'cli'),
    TEMP: runtimeDir,
    TMP: runtimeDir,
  }
  const status = await probeCliStatus(options.binary, run, childEnv)
  if (!satisfiesVersion(status.version, options.requiredCliVersion)) {
    throw new TricksterContraptionError(
      'CLI_VERSION_MISMATCH',
      `Ayla CLI 版本不符：当前 ${status.version}，需要 ${options.requiredCliVersion}`,
      { current: status.version, required: options.requiredCliVersion },
    )
  }
  const dispose = ctx.effect(() => mcpManager.register(MCP_SERVER_NAME, {
    transport: 'stdio',
    command: options.binary.command,
    args: [...options.binary.prefixArgs, 'mcp'],
    cwd: options.packageRoot,
    env: childEnv,
    startupTimeoutMs: 60_000,
  }), 'trickster-contraption: ayla mcp server')
  registerToolNames(ctx)
  return { status, dispose: async () => { await dispose() } }
}
/**
 * Delete stale PyInstaller extraction trees from earlier runs.
 *
 * Only entries older than six hours are removed: another DSH instance may share
 * this state directory, and its live _MEI tree must survive.
 * @param root - the shared CLI temp root.
 */
async function pruneStaleExtractions(root: string): Promise<void> {
  let entries
  try {
    entries = await readdir(root, { withFileTypes: true })
  } catch {
    return
  }
  const cutoff = Date.now() - 6 * 60 * 60_000
  await Promise.all(entries.map(async (entry) => {
    if (!entry.isDirectory() || !entry.name.startsWith('_MEI')) return
    const path = join(root, entry.name)
    try {
      const info = await stat(path)
      if (info.mtimeMs < cutoff) await rm(path, { recursive: true, force: true })
    } catch {
      // A live or already-removed tree is not an error.
    }
  }))
}
/**
 * MCP registration and CLI health probing.
 *
 * The Ayla CLI's stdio MCP server is handed to the host `mcpManager` after
 * `status --json` confirms a compatible CLI version. A version mismatch or a
 * failed probe aborts the mount instead of exposing an empty tool surface.
 *
 * @module @trisetide/trickster-contraption/mcp
 */
import type { Context } from '@deepseek-ai/cordis';
import type { CommandResult, ResolvedCliBinary, RunOptions } from './binary.ts';
/** Parsed `ayla status --json` payload. */
export interface CliStatus {
    /** CLI version. */
    readonly version: string;
    /** Whether the CLI has a live login session. */
    readonly loggedIn: boolean;
    /** Whether the CLI reports a live Ayla connection. */
    readonly connected: boolean;
    /** Backend URL the CLI is configured for. */
    readonly baseUrl: string;
}
/** Runner signature shared with {@link BinaryProbeIO.run}. */
export type CliCommandRunner = (command: string, args: readonly string[], options?: RunOptions) => Promise<CommandResult>;
/** One entry submitted to the host MCP manager. */
export interface McpServerRegistration {
    /** Stdio transport. */
    readonly transport: 'stdio';
    /** Resolved executable. */
    readonly command: string;
    /** CLI arguments; no shell interpolation. */
    readonly args: string[];
    /** Package root. */
    readonly cwd: string;
    /** Child environment; carries the isolated config directory. */
    readonly env: Record<string, string>;
    /** Startup budget in milliseconds. */
    readonly startupTimeoutMs: number;
}
/** Minimal MCP manager face. */
export interface McpManagerPort {
    register(name: string, entry: McpServerRegistration): () => void;
}
/** Minimal tool-name face of Relentless-Sword. */
export interface RelentlessSwordPort {
    registerToolName(toolId: string, nameZh: string): () => void;
}
/** Options of {@link mountAylaMcp}. */
export interface MountAylaMcpOptions {
    /** Resolved CLI. */
    readonly binary: ResolvedCliBinary;
    /** Plugin state directory; the CLI config lives under `<stateDir>/cli`. */
    readonly stateDir: string;
    /** Package root used as the child working directory. */
    readonly packageRoot: string;
    /** Accepted semver range. */
    readonly requiredCliVersion: string;
    /** Injected command runner, for tests. */
    readonly run?: CliCommandRunner;
}
/** Result of a successful mount. */
export interface MountAylaMcpResult {
    /** Status read during the version check. */
    readonly status: CliStatus;
    /** Disposer that withdraws the MCP registration. */
    readonly dispose: () => Promise<void>;
}
/**
 * Run `ayla status --json` and parse its payload.
 * @throws {TricksterContraptionError} `CLI_STATUS_FAILED` on a non-zero exit or unparsable output.
 */
export declare function probeCliStatus(binary: ResolvedCliBinary, run: CliCommandRunner, env?: Readonly<Record<string, string>>): Promise<CliStatus>;
/** Supply Chinese display names for the two MCP tools. */
export declare function registerToolNames(ctx: Context): void;
/**
 * Validate the CLI version and register its stdio MCP server.
 * @param ctx - host context carrying `mcpManager`.
 * @param options - resolved CLI, state directory, and version range.
 * @returns the probed status and the registration disposer.
 * @throws {TricksterContraptionError} when `mcpManager` is missing, the probe
 * fails, or the version does not satisfy the required range.
 */
export declare function mountAylaMcp(ctx: Context, options: MountAylaMcpOptions): Promise<MountAylaMcpResult>;
//# sourceMappingURL=mcp.d.ts.map
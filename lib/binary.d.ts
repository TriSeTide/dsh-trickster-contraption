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
/** Result of one child-process run. */
export interface CommandResult {
    /** Process exit code; a spawn failure is reported by rejecting the run. */
    readonly code: number;
    /** Captured standard output. */
    readonly stdout: string;
    /** Captured standard error. */
    readonly stderr: string;
}
/** Options accepted by {@link BinaryProbeIO.run}. */
export interface RunOptions {
    /** Working directory for the child. */
    readonly cwd?: string;
    /** Extra environment merged over the inherited process environment. */
    readonly env?: Readonly<Record<string, string | undefined>>;
    /** Text piped to the child's stdin. */
    readonly input?: string;
    /** Kill the child after this many milliseconds. */
    readonly timeoutMs?: number;
}
/** Every side effect binary resolution needs. */
export interface BinaryProbeIO {
    /** Host platform (Node's `process.platform` vocabulary). */
    readonly platform: NodeJS.Platform;
    /** Host architecture (Node's `process.arch` vocabulary). */
    readonly arch: string;
    /** Environment variables; only `AYLA_BIN` and `PATH` are read. */
    readonly env: Readonly<Record<string, string | undefined>>;
    /** Absolute package root. */
    readonly packageRoot: string;
    /** Whether a regular file exists at `path`. */
    fileExists(path: string): Promise<boolean>;
    /** Locate an installed package directory, or undefined when absent. */
    resolvePackage(packageName: string): Promise<string | undefined>;
    /** Locate an executable on PATH, or undefined when absent. */
    which(command: string): Promise<string | undefined>;
    /** Run one child process. */
    run(command: string, args: readonly string[], options?: RunOptions): Promise<CommandResult>;
}
/** Where a resolved CLI came from. */
export type BinarySource = 'config' | 'env' | 'optional-dependency' | 'venv' | 'dev-build' | 'path' | 'python';
/** One usable CLI invocation. */
export interface ResolvedCliBinary {
    /** Executable binary, or the Python interpreter for the fallback. */
    readonly kind: 'executable' | 'python';
    /** Program to execute. */
    readonly command: string;
    /** Arguments that must precede every CLI subcommand. */
    readonly prefixArgs: readonly string[];
    /** Which resolution step won. */
    readonly source: BinarySource;
    /** Human-readable location used for diagnostics. */
    readonly location: string;
    /** Version reported by the Python probe, when that step won. */
    readonly version?: string;
}
/** Options of {@link resolveCliBinary}. */
export interface ResolveCliBinaryOptions {
    /** Absolute user override from plugin config. */
    readonly configCliBin?: string | undefined;
    /** Injected probes. */
    readonly io: BinaryProbeIO;
}
/** One parsed semantic version. */
export type ParsedVersion = readonly [number, number, number];
/** Python probe that reports the interpreter version and required imports. */
export declare const PYTHON_PROBE: string;
/** Parse `x.y.z` (an optional leading `v` and prerelease suffix are ignored). */
export declare function parseVersion(value: string): ParsedVersion | undefined;
/** Compare two parsed versions. */
export declare function compareVersions(left: ParsedVersion, right: ParsedVersion): number;
/**
 * Whether `version` satisfies a whitespace-separated semver range.
 *
 * Supports `>= > <= < =`, exact versions, caret ranges (same major, at least
 * the minor), and tilde ranges (same minor, at least the patch). Anything
 * unparsable fails closed.
 */
export declare function satisfiesVersion(version: string, range: string): boolean;
/** File name of the CLI binary on one platform. */
export declare function binaryName(platform: NodeJS.Platform): string;
/** Optional-dependency package name for one platform/arch pair. */
export declare function platformPackageName(platform: NodeJS.Platform, arch: string): string;
/**
 * Resolve the CLI or reject with a diagnostic listing every attempted location.
 * @param options - user override plus injected probes.
 * @returns the first usable CLI invocation.
 * @throws {TricksterContraptionError} `CLI_NOT_FOUND` when all six steps fail.
 */
export declare function resolveCliBinary(options: ResolveCliBinaryOptions): Promise<ResolvedCliBinary>;
/** Build the production probe backed by Node's fs/path/child_process. */
export declare function createNodeBinaryIO(packageRoot: string, env?: Readonly<Record<string, string | undefined>>, platform?: NodeJS.Platform, arch?: string): BinaryProbeIO;
//# sourceMappingURL=binary.d.ts.map
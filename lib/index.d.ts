/**
 * Host entry of @trisetide/trickster-contraption.
 *
 * Resolves the bundled Ayla CLI, validates its version, registers the stdio MCP
 * server, mounts the inbound service, and supplies the Chinese tool names to the
 * optional tool face.
 *
 * @module @trisetide/trickster-contraption
 */
import type { Context } from '@deepseek-ai/cordis';
import z from '@deepseek-ai/schemastery';
/** Cordis plugin name. */
export declare const name = "trickster-contraption";
/** Prerequisite services of the Host row. */
export declare const inject: string[];
/** The manager this standalone-capable source declares. */
export declare const managedBy = "daybreakSentinel";
/** Host configuration. */
export interface Config {
    /** Absolute directory holding trickster-contraption-state.json. */
    stateDir: string;
    /** Absolute CLI override; omitted uses the six-step resolution order. */
    cliBin?: string;
    /** Accepted CLI semver range. */
    requiredCliVersion?: string;
    /** Standalone batch quiet window in milliseconds. */
    batchMs?: number;
    /** Standalone batch total wait ceiling in milliseconds. */
    maxWaitMs?: number;
    /** Pending inbound cap. */
    maxPending?: number;
    /** Pending standalone delivery cap. */
    maxDeliveries?: number;
}
/** Validation and defaults for {@link Config}. */
export declare const Config: z<Config>;
/**
 * Mount the MCP bridge and the inbound service.
 * @param ctx - Host context carrying mcpManager and credentials.
 * @param config - state directory, CLI override, and queue bounds.
 */
export declare function apply(ctx: Context, config: Config): Promise<void>;
//# sourceMappingURL=index.d.ts.map
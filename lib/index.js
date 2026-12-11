/**
 * Host entry of @trisetide/trickster-contraption.
 *
 * Resolves the bundled Ayla CLI, validates its version, registers the stdio MCP
 * server, mounts the inbound service, and supplies the Chinese tool names to the
 * optional tool face.
 *
 * @module @trisetide/trickster-contraption
 */
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import z from '@deepseek-ai/schemastery';
import { createNodeBinaryIO, resolveCliBinary } from "./binary.js";
import { DEFAULT_BATCH_MS, DEFAULT_MAX_DELIVERIES, DEFAULT_MAX_PENDING, DEFAULT_MAX_WAIT_MS, DEFAULT_REQUIRED_CLI_VERSION, } from "./constants.js";
import { TricksterContraptionError } from "./errors.js";
import { mountAylaMcp } from "./mcp.js";
import { TricksterContraption, resolveConfig } from "./service.js";
/** Cordis plugin name. */
export const name = 'trickster-contraption';
/** Prerequisite services of the Host row. */
export const inject = ['mcpManager', 'credentials'];
/** The manager this standalone-capable source declares. */
export const managedBy = 'daybreakSentinel';
/** Validation and defaults for {@link Config}. */
export const Config = z.object({
    stateDir: z.string().required(),
    cliBin: z.string(),
    requiredCliVersion: z.string().default(DEFAULT_REQUIRED_CLI_VERSION),
    batchMs: z.number().default(DEFAULT_BATCH_MS),
    maxWaitMs: z.number().default(DEFAULT_MAX_WAIT_MS),
    maxPending: z.number().default(DEFAULT_MAX_PENDING),
    maxDeliveries: z.number().default(DEFAULT_MAX_DELIVERIES),
});
/**
 * Mount the MCP bridge and the inbound service.
 * @param ctx - Host context carrying mcpManager and credentials.
 * @param config - state directory, CLI override, and queue bounds.
 */
export async function apply(ctx, config) {
    if (ctx.get('mcpManager') === undefined) {
        throw new TricksterContraptionError('MCP_UNAVAILABLE', 'trickster-contraption: 宿主没有 mcpManager，无法注册 Ayla MCP server');
    }
    const packageRoot = dirname(dirname(fileURLToPath(import.meta.url)));
    const binary = await resolveCliBinary({
        configCliBin: config.cliBin,
        io: createNodeBinaryIO(packageRoot),
    });
    const requiredCliVersion = config.requiredCliVersion ?? DEFAULT_REQUIRED_CLI_VERSION;
    const mounted = await mountAylaMcp(ctx, {
        binary,
        stateDir: config.stateDir,
        packageRoot,
        requiredCliVersion,
    });
    const hostConfig = resolveConfig({
        stateDir: config.stateDir,
        ...(config.cliBin === undefined ? {} : { cliBin: config.cliBin }),
        ...(config.requiredCliVersion === undefined ? {} : { requiredCliVersion: config.requiredCliVersion }),
        ...(config.batchMs === undefined ? {} : { batchMs: config.batchMs }),
        ...(config.maxWaitMs === undefined ? {} : { maxWaitMs: config.maxWaitMs }),
        ...(config.maxPending === undefined ? {} : { maxPending: config.maxPending }),
        ...(config.maxDeliveries === undefined ? {} : { maxDeliveries: config.maxDeliveries }),
    });
    const service = new TricksterContraption(ctx, hostConfig, {
        binary,
        packageRoot,
        initialStatus: mounted.status,
    });
    ctx.effect(() => () => service.dispose(), 'trickster-contraption: service lifetime');
    await service.ready;
}
//# sourceMappingURL=index.js.map
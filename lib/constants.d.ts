/**
 * Constants shared by the Trickster-Contraption Host and client halves.
 *
 * The names in this module are a public contract: the settings page imports
 * the plugin id, kinds, and tool ids directly, so they must stay stable.
 *
 * @module @trisetide/trickster-contraption/constants
 */
/** Stable plugin id used by inbound origins and credential scopes. */
export declare const PLUGIN_ID = "trickster-contraption";
/** Stable Daybreak-Sentinel source name. */
export declare const SOURCE = "trickster-contraption";
/** Credential scope segment. */
export declare const CREDENTIAL_SCOPE = "trickster-contraption";
/** Kind for private/group messages. */
export declare const KIND_MESSAGE = "trickster-contraption.message";
/** Kind for friend requests, group invitations, and other notices. */
export declare const KIND_NOTICE = "trickster-contraption.notice";
/** State document version. */
export declare const STATE_VERSION = 1;
/** Maximum accepted body bytes of one inbound event. */
export declare const MAX_EVENT_BYTES = 262144;
/** Default pending-delivery cap. */
export declare const DEFAULT_MAX_PENDING = 200;
/** Default standalone delivery cap. */
export declare const DEFAULT_MAX_DELIVERIES = 500;
/** Default standalone batch window in milliseconds. */
export declare const DEFAULT_BATCH_MS = 1000;
/** Default total wait ceiling for a standalone batch. */
export declare const DEFAULT_MAX_WAIT_MS = 5000;
/** Default CLI semver range accepted at mount time. */
export declare const DEFAULT_REQUIRED_CLI_VERSION = ">=0.1.0 <1.0.0";
/** MCP server key; tools appear as `mcp__ayla__*`. */
export declare const MCP_SERVER_NAME = "ayla";
/** Fully-qualified MCP tool id for command execution. */
export declare const TOOL_EXEC_ID = "mcp__ayla__ayla_exec";
/** Fully-qualified MCP tool id for the read-only page. */
export declare const TOOL_READ_ID = "mcp__ayla__ayla_read";
/** Chinese display name of the command tool. */
export declare const TOOL_EXEC_NAME_ZH = "Ayla \u64CD\u4F5C";
/** Chinese display name of the read tool. */
export declare const TOOL_READ_NAME_ZH = "\u8BFB\u53D6 Ayla \u9875\u9762";
/** One managed event kind definition. */
export interface KindDefinition {
    /** Stable kind name. */
    readonly kind: string;
    /** Chinese display name shown in the event panel. */
    readonly nameZh: string;
    /** One-line description of what the kind carries. */
    readonly description: string;
}
/** Managed kinds in registration order. */
export declare const KIND_DEFINITIONS: readonly KindDefinition[];
/** Map a normalized event kind to its managed kind. */
export declare function kindForEventType(type: 'message' | 'notice'): string;
//# sourceMappingURL=constants.d.ts.map
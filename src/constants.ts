/**
 * Constants shared by the Trickster-Contraption Host and client halves.
 *
 * The names in this module are a public contract: the settings page imports
 * the plugin id, kinds, and tool ids directly, so they must stay stable.
 *
 * @module @trisetide/trickster-contraption/constants
 */

/** Stable plugin id used by inbound origins and credential scopes. */
export const PLUGIN_ID = 'trickster-contraption'

/** Stable Daybreak-Sentinel source name. */
export const SOURCE = 'trickster-contraption'

/** Credential scope segment. */
export const CREDENTIAL_SCOPE = 'trickster-contraption'

/** Kind for private/group messages. */
export const KIND_MESSAGE = 'trickster-contraption.message'

/** Kind for friend requests, group invitations, and other notices. */
export const KIND_NOTICE = 'trickster-contraption.notice'

/** State document version. */
export const STATE_VERSION = 1

/** Maximum accepted body bytes of one inbound event. */
export const MAX_EVENT_BYTES = 262_144

/** Default pending-delivery cap. */
export const DEFAULT_MAX_PENDING = 200

/** Default standalone delivery cap. */
export const DEFAULT_MAX_DELIVERIES = 500

/** Default standalone batch window in milliseconds. */
export const DEFAULT_BATCH_MS = 1_000

/** Default total wait ceiling for a standalone batch. */
export const DEFAULT_MAX_WAIT_MS = 5_000

/** Default CLI semver range accepted at mount time. */
export const DEFAULT_REQUIRED_CLI_VERSION = '>=0.1.0 <1.0.0'

/** MCP server key; tools appear as `mcp__ayla__*`. */
export const MCP_SERVER_NAME = 'ayla'

/** Fully-qualified MCP tool id for command execution. */
export const TOOL_EXEC_ID = 'mcp__ayla__ayla_exec'

/** Fully-qualified MCP tool id for the read-only page. */
export const TOOL_READ_ID = 'mcp__ayla__ayla_read'

/** Chinese display name of the command tool. */
export const TOOL_EXEC_NAME_ZH = 'Ayla 操作'

/** Chinese display name of the read tool. */
export const TOOL_READ_NAME_ZH = '读取 Ayla 页面'

/** One managed event kind definition. */
export interface KindDefinition {
  /** Stable kind name. */
  readonly kind: string
  /** Chinese display name shown in the event panel. */
  readonly nameZh: string
  /** One-line description of what the kind carries. */
  readonly description: string
}

/** Managed kinds in registration order. */
export const KIND_DEFINITIONS: readonly KindDefinition[] = [
  {
    kind: KIND_MESSAGE,
    nameZh: 'Ayla 消息',
    description: 'Ayla 私聊或群聊中的文字、图片消息；入站内容开头标明来源与回复对象。',
  },
  {
    kind: KIND_NOTICE,
    nameZh: 'Ayla 通知',
    description: 'Ayla 好友申请、群邀请、入群申请与帖子回复等通知。',
  },
]

/** Map a normalized event kind to its managed kind. */
export function kindForEventType(type: 'message' | 'notice'): string {
  return type === 'message' ? KIND_MESSAGE : KIND_NOTICE
}

/**
 * Wire and persistence types of the Trickster-Contraption plugin.
 *
 * Types only: every shape here is JSON-serializable because it crosses the
 * Remote channel or is written to the state document. Secrets are never part
 * of these types.
 *
 * @module @trisetide/trickster-contraption/types
 */
/** Runtime mode of the inbound pipeline. */
export type Mode = 'standalone' | 'managed';
/** One normalized Ayla message event. */
export interface MessageEvent {
    /** Discriminant. */
    readonly type: 'message';
    /** Stable event identity derived from the Ayla message id. */
    readonly eventId: string;
    /** Private chat or group chat. */
    readonly conversationType: 'private' | 'group';
    /** Conversation primary key. */
    readonly conversationId: string;
    /** Ayla message primary key. */
    readonly messageId: string;
    /** Sender user id. */
    readonly senderId: string;
    /** Sender display name. */
    readonly senderName: string;
    /** ISO timestamp supplied by the CLI. */
    readonly sentAt: string;
    /** Message text. */
    readonly text: string;
    /** Media ids of attached images; the CLI resolves their bytes. */
    readonly imageMediaIds: readonly string[];
}
/** One normalized Ayla notice event. */
export interface NoticeEvent {
    /** Discriminant. */
    readonly type: 'notice';
    /** Stable event identity derived from the notice id. */
    readonly eventId: string;
    /** Notice category, such as friend-request or group-invite. */
    readonly noticeType: string;
    /** Notice primary key. */
    readonly noticeId: string;
    /** User who triggered the notice, when known. */
    readonly fromUserId?: string;
    /** Related conversation, when known. */
    readonly conversationId?: string;
    /** One-line title. */
    readonly title: string;
    /** ISO timestamp supplied by the CLI. */
    readonly createdAt: string;
}
/** Connection-resumed marker emitted by `ayla watch --json`. */
export interface ResumeEvent {
    /** Discriminant. */
    readonly type: 'resume';
    /** Last sequence the CLI had delivered before reconnecting. */
    readonly lastSeq: number;
}
/** Anything `ayla watch --json` may emit on one NDJSON line. */
export type NormalizedEvent = MessageEvent | NoticeEvent | ResumeEvent;
/** Compatibility alias for one parsed watch line. */
export type EventEnvelope = NormalizedEvent;
/** Health facts persisted with the state document. */
export interface HealthState {
    /** The CLI binary resolved and reported a compatible version. */
    readonly cliReady: boolean;
    /** The CLI reports a live login session. */
    readonly loggedIn: boolean;
    /** The watch process reports a live Ayla connection. */
    readonly connected: boolean;
    /** Last failure, or null when the latest probe succeeded. */
    readonly lastError: string | null;
}
/** One standalone delivery still waiting for a session prompt. */
export interface PendingDelivery {
    /** Stable delivery id. */
    readonly id: string;
    /** Event that produced this delivery. */
    readonly eventId: string;
    /** Managed kind of the event. */
    readonly kind: string;
    /** Target DSH session. */
    readonly sessionId: string;
    /** The normalized event, retained so a retry needs no CLI replay. */
    readonly event: NormalizedEvent;
    /** Epoch milliseconds when the delivery was queued. */
    readonly createdAt: number;
    /** Failed attempts so far. */
    readonly attempts: number;
    /** Earliest epoch millisecond of the next attempt. */
    readonly nextAttemptAt: number;
    /** Last failure message, absent while never attempted. */
    readonly lastError?: string;
}
/** One session's subscription to inbound kinds. */
export interface DeliverySubscription {
    /** Stable subscription id. */
    readonly id: string;
    /** Target DSH session. */
    readonly sessionId: string;
    /** Kinds to deliver; an empty list means both kinds. */
    readonly kinds: readonly string[];
    /** Whether the subscription is active. */
    readonly enabled: boolean;
}
/** Non-secret settings edited from the settings page. */
export interface StoredConfig {
    /** Ayla REST base URL, for example `https://server/api/v1`. */
    readonly baseUrl: string;
    /** Account name used for non-interactive login. */
    readonly username: string;
}
/** The durable document under `<stateDir>/trickster-contraption-state.json`. */
export interface PersistedState {
    /** Document version. */
    readonly version: 1;
    /** Inbound mode. */
    readonly mode: Mode;
    /** Last event id whose delivery or publication succeeded. */
    readonly lastAckedEventId: string | null;
    /** Standalone deliveries waiting for a retry. */
    readonly pendingDeliveries: readonly PendingDelivery[];
    /** Latest health facts. */
    readonly health: HealthState;
    /** Non-secret settings. */
    readonly config: StoredConfig;
    /** Session subscriptions used by standalone delivery. */
    readonly subscriptions: readonly DeliverySubscription[];
}
/** Public settings snapshot; never contains the password. */
export interface ConfigView {
    /** Configured backend URL. */
    readonly baseUrl: string;
    /** Configured account name. */
    readonly username: string;
    /** Effective inbound mode. */
    readonly mode: Mode;
    /** Whether Daybreak-Sentinel is mounted. */
    readonly managerAvailable: boolean;
    /** Whether a password record exists. */
    readonly secretConfigured: boolean;
}
/** Status snapshot rendered by the settings page. */
export interface StatusView {
    /** CLI version, when the last probe succeeded. */
    readonly version?: string;
    /** CLI login state. */
    readonly loggedIn: boolean;
    /** Ayla connection state reported by the CLI/watch stream. */
    readonly connected: boolean;
    /** Effective backend URL. */
    readonly baseUrl: string;
    /** Effective inbound mode. */
    readonly mode: Mode;
    /** Whether Daybreak-Sentinel is mounted. */
    readonly managerAvailable: boolean;
    /** MCP server state label. */
    readonly mcpServer: 'ready' | 'failed' | 'starting';
    /** Where the resolved CLI came from. */
    readonly cliSource?: string;
    /** Most recent failure, when present. */
    readonly lastError?: string;
    /** Count of malformed or oversized watch lines dropped since start. */
    readonly malformedLines: number;
}
/** One selectable DSH session for the subscription editor. */
export interface SessionOption {
    /** Session primary key. */
    readonly sessionId: string;
    /** Display title when known. */
    readonly title?: string;
    /** Whether the session currently has a running turn. */
    readonly running: boolean;
    /** Whether the session has no user messages yet. */
    readonly blank: boolean;
    /** Session working directory when known. */
    readonly cwd?: string;
}
/** Snapshot returned by the `state` Remote endpoint. */
export interface StateView extends ConfigView {
    /** Delivery backlog: queued standalone deliveries. */
    readonly pendingDeliveries: number;
    /** Health facts. */
    readonly health: HealthState;
    /** Last acknowledged event id. */
    readonly lastAckedEventId: string | null;
    /** Configured standalone subscriptions. */
    readonly subscriptions: readonly DeliverySubscription[];
}
/** One normalized watch-line classification. */
export type WatchLineResult = {
    readonly event: NormalizedEvent;
} | {
    readonly error: 'invalid' | 'too-large';
};
//# sourceMappingURL=types.d.ts.map
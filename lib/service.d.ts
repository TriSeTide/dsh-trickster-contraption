/**
 * Host service of @trisetide/trickster-contraption.
 *
 * One service owns the CLI binary lifetime, the NDJSON watch child, managed
 * publication through Daybreak-Sentinel, standalone session delivery, the
 * durable state document, and the settings page Remote API.
 *
 * @module @trisetide/trickster-contraption/service
 */
import type { ChildProcessWithoutNullStreams } from 'node:child_process';
import type { Context } from '@deepseek-ai/cordis';
import type { ContentBlock } from '@deepseek-ai/dsh-llm';
import type { SessionPromptRequest } from '@deepseek-ai/dsh-api-session-controller/types';
import { SessionId } from '@deepseek-ai/dsh-session';
import { TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol';
import type { ResolvedCliBinary } from './binary.ts';
import type { CliCommandRunner, CliStatus } from './mcp.ts';
import { TricksterStore } from './state.ts';
import type { ConfigView, Mode, MessageEvent, NoticeEvent, PersistedState, SessionOption, StateView, StatusView } from './types.ts';
/** One session-controller list row. */
export interface SessionControllerItem {
    /** Session primary key. */
    readonly sessionId: string;
    /** Epoch milliseconds of the last activity. */
    readonly updatedAt: number;
    /** Whether a turn is running. */
    readonly running: boolean;
    /** Whether the session has no user messages. */
    readonly blank: boolean;
    /** Session working directory when known. */
    readonly cwd?: string;
}
/** Minimal session-controller prompt/list face. */
export interface StandaloneSink {
    /** Queue one user prompt into a session. */
    prompt(request: SessionPromptRequest, signal: AbortSignal): Promise<unknown>;
    /** List selectable sessions; absent on reduced test doubles. */
    list?(request: {
        readonly cursor?: string;
    }, signal: AbortSignal): Promise<{
        readonly items: readonly SessionControllerItem[];
    }>;
}
/** Minimal session-query face used to enrich titles. */
export interface SessionQueryPort {
    listSessions(signal?: AbortSignal): Promise<readonly {
        readonly header: {
            readonly id: string;
            readonly origin?: 'subagent';
            readonly cwd?: string;
        };
        readonly live: boolean;
        readonly persisted: boolean;
    }[]>;
    readTitleSnapshots(sessionIds: readonly SessionId[], signal?: AbortSignal): Promise<readonly {
        readonly sessionId: string;
        readonly status: 'fulfilled' | 'rejected';
        readonly value?: {
            readonly title?: {
                readonly title: string;
            };
        };
    }[]>;
}
/** Structural context-kind registration accepted by Daybreak-Sentinel. */
export interface ContextKindRegistrationLike {
    readonly kind: string;
    readonly nameZh: string;
    readonly description: string;
    readonly activeByDefault?: boolean;
    readonly ttlMs?: number;
    readonly maxBytes?: number;
    readonly maxQueueDepth?: number;
}
/** Structural context-event publication accepted by Daybreak-Sentinel. */
export interface ContextEventInputLike {
    readonly kind: string;
    readonly source: string;
    readonly summary: string;
    readonly params?: unknown;
    readonly content?: readonly ContentBlock[];
    readonly active?: boolean;
    readonly dedupeKey?: string;
    readonly origin?: {
        readonly plugin: string;
        readonly channel?: string;
        readonly conversation?: string;
    };
}
/** Minimal Daybreak-Sentinel publish/kind face. */
export interface ManagedSink {
    /** Resolves when the sentinel is ready to accept publications. */
    readonly ready?: Promise<void>;
    /** Declare one subscribable kind. */
    registerContextKind(registration: ContextKindRegistrationLike): () => void;
    /** Publish one event to every subscribed session. */
    publish(input: ContextEventInputLike): Promise<unknown>;
}
/** Resolved Host configuration. */
export interface HostConfig {
    /** Absolute plugin state directory. */
    readonly stateDir: string;
    /** Absolute CLI override from plugin config. */
    readonly cliBin?: string;
    /** Accepted CLI semver range. */
    readonly requiredCliVersion: string;
    /** Standalone batch window in milliseconds. */
    readonly batchMs: number;
    /** Standalone batch total wait ceiling in milliseconds. */
    readonly maxWaitMs: number;
    /** Pending inbound cap. */
    readonly maxPending: number;
    /** Pending standalone delivery cap. */
    readonly maxDeliveries: number;
}
/** Apply documented defaults to a plugin config. */
export declare function resolveConfig(config: {
    readonly stateDir: string;
    readonly cliBin?: string;
    readonly requiredCliVersion?: string;
    readonly batchMs?: number;
    readonly maxWaitMs?: number;
    readonly maxPending?: number;
    readonly maxDeliveries?: number;
}): HostConfig;
/** One routing attempt's result. */
export interface HandleOutcome {
    /** Whether the caller may acknowledge the event to the CLI. */
    readonly acked: boolean;
    /** Sessions or sinks that accepted the event. */
    readonly delivered: number;
    /** Deliveries queued for a retry. */
    readonly queued: number;
    /** Oldest deliveries dropped to honour the queue cap. */
    readonly dropped: number;
    /** Failure that prevented an acknowledgement, when present. */
    readonly error?: string;
}
/** Options of {@link EventRouter}. */
export interface EventRouterOptions {
    /** Durable document. */
    readonly store: TricksterStore;
    /** Effective mode. */
    readonly mode: () => Mode;
    /** Daybreak-Sentinel when mounted. */
    readonly gate: () => ManagedSink | undefined;
    /** Session controller when mounted. */
    readonly controller: () => StandaloneSink | undefined;
    /** Queue cap. */
    readonly maxDeliveries: number;
    /** Retry/backoff base in milliseconds. */
    readonly batchMs: number;
    /** Lifetime signal for prompts. */
    readonly signal: AbortSignal;
    /** Clock override. */
    readonly now?: () => number;
    /** Error sink. */
    readonly onError?: (message: string) => void;
}
/** Build the two managed kind registrations. */
export declare function managedKindRegistrations(): ContextKindRegistrationLike[];
/** Register both managed kinds on one sentinel and return their disposers. */
export declare function registerManagedKinds(gate: ManagedSink): (() => void)[];
/**
 * Route normalized events to Daybreak-Sentinel (managed) or sessions
 * (standalone). Acknowledgement is granted only after every delivery succeeded.
 */
export declare class EventRouter {
    private readonly options;
    private readonly now;
    /** @param options - sinks, durable document, and caps. */
    constructor(options: EventRouterOptions);
    private markAcked;
    private requestFor;
    private pendingFor;
    /**
     * Route one deliverable event.
     * @param event - normalized message or notice.
     * @param ack - called only after a successful publication or delivery.
     */
    handle(event: MessageEvent | NoticeEvent, ack: (eventId: string) => void): Promise<HandleOutcome>;
    private handleManaged;
    private handleStandalone;
    /**
     * Retry due standalone deliveries. Acknowledges an event once its last
     * queued delivery succeeds.
     * @param ack - acknowledgement sink shared with {@link handle}.
     */
    drain(ack: (eventId: string) => void): Promise<void>;
}
/** Build the public settings snapshot; never includes the password. */
export declare function buildConfigView(state: PersistedState, managerAvailable: boolean, secretConfigured: boolean): ConfigView;
/** Resolve a requested mode against manager availability without downgrading. */
export declare function resolveEffectiveMode(requested: Mode, managerAvailable: boolean): {
    readonly mode: Mode;
    readonly error?: string;
};
/** Injected runtime pieces used by tests; production omits them. */
export interface ServiceDeps {
    /** Resolved CLI, already probed by the mount step. */
    readonly binary?: ResolvedCliBinary;
    /** Package root; defaults to the process working directory. */
    readonly packageRoot?: string;
    /** Status read during mount. */
    readonly initialStatus?: CliStatus;
    /** Command runner override. */
    readonly run?: CliCommandRunner;
    /** Watch child factory override. */
    readonly spawnWatch?: (binary: ResolvedCliBinary, args: readonly string[], options: {
        readonly cwd: string;
        readonly env: Record<string, string>;
    }) => ChildProcessWithoutNullStreams;
}
/**
 * Host-side Trickster-Contraption service.
 */
export declare class TricksterContraption extends TypertRemoteService {
    /** Prerequisite services. Daybreak-Sentinel and session-controller are injected dynamically. */
    static inject: string[];
    /** Resolves after the state document opens and the watch child starts. */
    readonly ready: Promise<void>;
    private readonly config;
    private readonly store;
    private readonly credentials;
    private readonly router;
    private readonly lifetime;
    private readonly binary;
    private readonly packageRoot;
    private readonly run;
    private readonly spawnWatch;
    private readonly kindDisposers;
    private readonly chain;
    private gate;
    private controller;
    private sessionQuery;
    private mode;
    private child;
    private lastAckedEventId;
    private status;
    private restartTimer;
    private drainTimer;
    private restoreAttempt;
    private invalidLines;
    private lastError;
    private closed;
    /**
     * @param ctx - Host context carrying credentials.
     * @param config - state directory, CLI path, and queue bounds.
     * @param deps - resolved CLI and test overrides.
     */
    constructor(ctx: Context, config: HostConfig, deps?: ServiceDeps);
    /** @internal Stop the service lifetime. */
    dispose(): void;
    private enqueue;
    private bootstrap;
    private teardown;
    private detachGate;
    private registerKinds;
    private disposeKinds;
    /**
     * Restart the watcher after the CLI configuration changes.
     *
     * The watch process resolves its base URL once at start; a watcher launched
     * before login points at the CLI default (127.0.0.1:8100) forever otherwise.
     */
    private restartWatcher;
    private startWatcher;
    private scheduleRestart;
    private writeAck;
    private handleWatchLine;
    private onResume;
    /** Environment every CLI child needs: isolated config plus a writable TEMP. */
    private childEnv;
    private currentStatus;
    private configView;
    /** Read optional session titles; failures degrade to untitled rows. */
    private titleLookup;
    /** List selectable DSH sessions for the subscription editor. */
    listSessions(): Promise<readonly SessionOption[]>;
    /** Read one settings snapshot. */
    state(): Promise<StateView>;
    /** Read the non-secret settings; the password is never returned. */
    getConfig(): Promise<ConfigView>;
    /** Write the backend URL and account name. */
    setConfig(input: {
        readonly baseUrl: string;
        readonly username: string;
    }): Promise<ConfigView>;
    /** Write the password into the credential seam. */
    setSecret(input: {
        readonly password: string;
    }): Promise<ConfigView>;
    /** Run the non-interactive CLI login. */
    login(): Promise<StatusView>;
    /** Read CLI, login, MCP, and connection status. */
    getStatus(): Promise<StatusView>;
    /** Change the inbound mode. */
    setMode(input: {
        readonly mode: Mode;
    }): Promise<StateView>;
    /** Insert or replace one standalone session subscription. */
    upsertSubscription(input: {
        readonly id?: string;
        readonly sessionId: string;
        readonly kinds?: readonly string[];
        readonly enabled?: boolean;
    }): Promise<StateView>;
    /** Delete one standalone session subscription. */
    deleteSubscription(id: string): Promise<StateView>;
}
//# sourceMappingURL=service.d.ts.map
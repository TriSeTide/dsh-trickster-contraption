/**
 * Durable Trickster-Contraption state document.
 *
 * One JSON file under the plugin home. Writes are serialized and atomic
 * (temporary file plus rename). Secrets are never accepted by this module;
 * passwords live in `ctx.credentials`.
 *
 * @module @trisetide/trickster-contraption/state
 */
import type { DeliverySubscription, HealthState, Mode, PendingDelivery, PersistedState, StoredConfig } from './types.ts';
/** File name of the durable state document. */
export declare const STATE_FILE_NAME = "trickster-contraption-state.json";
/** Bounds applied to every persisted collection. */
export interface StoreLimits {
    /** Maximum queued standalone deliveries. */
    readonly maxPending: number;
    /** Maximum queued standalone deliveries kept across the whole document. */
    readonly maxDeliveries: number;
}
/** Mutable draft used inside one serialized mutation. */
interface MutableState {
    version: 1;
    mode: Mode;
    lastAckedEventId: string | null;
    pendingDeliveries: PendingDelivery[];
    health: {
        cliReady: boolean;
        loggedIn: boolean;
        connected: boolean;
        lastError: string | null;
    };
    config: {
        baseUrl: string;
        username: string;
    };
    subscriptions: DeliverySubscription[];
}
/** Empty health facts for a fresh document. */
export declare function emptyHealth(): HealthState;
/**
 * One serialized JSON document.
 */
export declare class TricksterStore {
    private readonly stateDir;
    private readonly limits;
    /** Resolves after the first disk read and directory creation. */
    readonly ready: Promise<void>;
    private document;
    private queue;
    /**
     * @param stateDir - absolute plugin state directory.
     * @param limits - collection bounds; omitted uses documented defaults.
     */
    constructor(stateDir: string, limits?: StoreLimits);
    /** Absolute state file path. */
    get file(): string;
    private open;
    private write;
    /** Apply one serialized mutation and return the committed snapshot. */
    mutate(mutator: (draft: MutableState) => void): Promise<PersistedState>;
    /** Read a stable copy of the committed document. */
    read(): Promise<PersistedState>;
    /** Persist the inbound mode. */
    setMode(mode: Mode): Promise<PersistedState>;
    /** Persist the last acknowledged event id. */
    setLastAckedEventId(eventId: string): Promise<PersistedState>;
    /** Merge health facts. */
    setHealth(patch: Partial<HealthState>): Promise<PersistedState>;
    /** Replace the non-secret settings. */
    setConfig(config: StoredConfig): Promise<PersistedState>;
    /**
     * Append deliveries and enforce the queue cap.
     * @returns how many oldest deliveries were dropped to fit the cap.
     */
    addPendingMany(deliveries: readonly PendingDelivery[], max?: number): Promise<number>;
    /** Remove queued deliveries by id. */
    removePending(ids: readonly string[]): Promise<PersistedState>;
    /** Replace one queued delivery. */
    updatePending(delivery: PendingDelivery): Promise<PersistedState>;
    /** Insert or replace one session subscription. */
    upsertSubscription(subscription: DeliverySubscription): Promise<PersistedState>;
    /** Delete one session subscription. */
    deleteSubscription(id: string): Promise<PersistedState>;
}
export {};
//# sourceMappingURL=state.d.ts.map
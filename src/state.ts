/**
 * Durable Trickster-Contraption state document.
 *
 * One JSON file under the plugin home. Writes are serialized and atomic
 * (temporary file plus rename). Secrets are never accepted by this module;
 * passwords live in `ctx.credentials`.
 *
 * @module @trisetide/trickster-contraption/state
 */

import { randomUUID } from 'node:crypto'
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { DEFAULT_MAX_DELIVERIES, DEFAULT_MAX_PENDING, STATE_VERSION } from './constants.ts'
import { TricksterContraptionError } from './errors.ts'
import type {
  DeliverySubscription, HealthState, Mode, PendingDelivery, PersistedState, StoredConfig,
} from './types.ts'

/** File name of the durable state document. */
export const STATE_FILE_NAME = 'trickster-contraption-state.json'

/** Bounds applied to every persisted collection. */
export interface StoreLimits {
  /** Maximum queued standalone deliveries. */
  readonly maxPending: number
  /** Maximum queued standalone deliveries kept across the whole document. */
  readonly maxDeliveries: number
}

/** Mutable draft used inside one serialized mutation. */
interface MutableState {
  version: 1
  mode: Mode
  lastAckedEventId: string | null
  pendingDeliveries: PendingDelivery[]
  health: {
    cliReady: boolean
    loggedIn: boolean
    connected: boolean
    lastError: string | null
  }
  config: {
    baseUrl: string
    username: string
  }
  subscriptions: DeliverySubscription[]
}

const DEFAULT_LIMITS: StoreLimits = {
  maxPending: DEFAULT_MAX_PENDING,
  maxDeliveries: DEFAULT_MAX_DELIVERIES,
}

/** Empty health facts for a fresh document. */
export function emptyHealth(): HealthState {
  return { cliReady: false, loggedIn: false, connected: false, lastError: null }
}

function emptyState(): MutableState {
  return {
    version: STATE_VERSION,
    mode: 'standalone',
    lastAckedEventId: null,
    pendingDeliveries: [],
    health: { cliReady: false, loggedIn: false, connected: false, lastError: null },
    config: { baseUrl: '', username: '' },
    subscriptions: [],
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function validateState(value: unknown): MutableState {
  if (!isRecord(value) || value['version'] !== STATE_VERSION) {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state document has an unsupported version')
  }
  if (value['mode'] !== 'standalone' && value['mode'] !== 'managed') {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state mode must be standalone or managed')
  }
  if (value['lastAckedEventId'] !== null && typeof value['lastAckedEventId'] !== 'string') {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state lastAckedEventId must be a string or null')
  }
  if (!Array.isArray(value['pendingDeliveries'])) {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state pendingDeliveries must be an array')
  }
  if (!Array.isArray(value['subscriptions'])) {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state subscriptions must be an array')
  }
  if (!isRecord(value['health'])) {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state health must be an object')
  }
  if (!isRecord(value['config'])) {
    throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state config must be an object')
  }
  return value as unknown as MutableState
}

/**
 * One serialized JSON document.
 */
export class TricksterStore {
  /** Resolves after the first disk read and directory creation. */
  readonly ready: Promise<void>

  private document: MutableState = emptyState()
  private queue: Promise<void> = Promise.resolve()

  /**
   * @param stateDir - absolute plugin state directory.
   * @param limits - collection bounds; omitted uses documented defaults.
   */
  constructor(
    private readonly stateDir: string,
    private readonly limits: StoreLimits = DEFAULT_LIMITS,
  ) {
    this.ready = this.open()
  }

  /** Absolute state file path. */
  get file(): string {
    return join(this.stateDir, STATE_FILE_NAME)
  }

  private async open(): Promise<void> {
    await mkdir(this.stateDir, { recursive: true, mode: 0o700 })
    try {
      const raw = await readFile(this.file, 'utf8')
      this.document = validateState(JSON.parse(raw) as unknown)
    } catch (error: unknown) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        this.document = emptyState()
        await this.write(this.document)
        return
      }
      if (error instanceof TricksterContraptionError) throw error
      throw new TricksterContraptionError(
        'STATE_INVALID',
        `cannot read trickster-contraption state: ${error instanceof Error ? error.message : String(error)}`,
      )
    }
  }

  private async write(next: MutableState): Promise<void> {
    const temporary = `${this.file}.${String(process.pid)}.${randomUUID()}.tmp`
    await writeFile(temporary, `${JSON.stringify(next, null, 2)}\n`, { encoding: 'utf8', mode: 0o600 })
    for (let attempt = 0; ; attempt += 1) {
      try {
        await rename(temporary, this.file)
        return
      } catch (error: unknown) {
        const code = (error as NodeJS.ErrnoException).code
        const retryable = code === 'EPERM' || code === 'EBUSY' || code === 'EACCES'
        if (!retryable || attempt >= 4) throw error
        await new Promise<void>((resolve) => { setTimeout(resolve, 25 * (attempt + 1)) })
      }
    }
  }

  /** Apply one serialized mutation and return the committed snapshot. */
  async mutate(mutator: (draft: MutableState) => void): Promise<PersistedState> {
    let committed: MutableState | undefined
    const task = this.queue.then(async () => {
      const draft = structuredClone(this.document)
      mutator(draft)
      await this.write(draft)
      this.document = draft
      committed = structuredClone(draft)
    })
    this.queue = task.then(() => undefined, () => undefined)
    await task
    if (committed === undefined) {
      throw new TricksterContraptionError('STATE_INVALID', 'trickster-contraption state mutation did not commit')
    }
    return committed
  }

  /** Read a stable copy of the committed document. */
  async read(): Promise<PersistedState> {
    await this.ready
    return structuredClone(this.document) as PersistedState
  }

  /** Persist the inbound mode. */
  async setMode(mode: Mode): Promise<PersistedState> {
    return await this.mutate((draft) => { draft.mode = mode })
  }

  /** Persist the last acknowledged event id. */
  async setLastAckedEventId(eventId: string): Promise<PersistedState> {
    return await this.mutate((draft) => { draft.lastAckedEventId = eventId })
  }

  /** Merge health facts. */
  async setHealth(patch: Partial<HealthState>): Promise<PersistedState> {
    return await this.mutate((draft) => {
      if (patch.cliReady !== undefined) draft.health.cliReady = patch.cliReady
      if (patch.loggedIn !== undefined) draft.health.loggedIn = patch.loggedIn
      if (patch.connected !== undefined) draft.health.connected = patch.connected
      if (patch.lastError !== undefined) draft.health.lastError = patch.lastError
    })
  }

  /** Replace the non-secret settings. */
  async setConfig(config: StoredConfig): Promise<PersistedState> {
    return await this.mutate((draft) => {
      draft.config = { baseUrl: config.baseUrl, username: config.username }
    })
  }

  /**
   * Append deliveries and enforce the queue cap.
   * @returns how many oldest deliveries were dropped to fit the cap.
   */
  async addPendingMany(deliveries: readonly PendingDelivery[], max: number = this.limits.maxDeliveries): Promise<number> {
    let dropped = 0
    await this.mutate((draft) => {
      const known = new Set(draft.pendingDeliveries.map(delivery => delivery.id))
      for (const delivery of deliveries) {
        if (known.has(delivery.id)) continue
        known.add(delivery.id)
        draft.pendingDeliveries.push(delivery)
      }
      const cap = Math.max(0, Math.min(max, this.limits.maxDeliveries, this.limits.maxPending))
      if (draft.pendingDeliveries.length > cap) {
        dropped = draft.pendingDeliveries.length - cap
        draft.pendingDeliveries = draft.pendingDeliveries.slice(-cap)
      }
    })
    return dropped
  }

  /** Remove queued deliveries by id. */
  async removePending(ids: readonly string[]): Promise<PersistedState> {
    const wanted = new Set(ids)
    return await this.mutate((draft) => {
      draft.pendingDeliveries = draft.pendingDeliveries.filter(delivery => !wanted.has(delivery.id))
    })
  }

  /** Replace one queued delivery. */
  async updatePending(delivery: PendingDelivery): Promise<PersistedState> {
    return await this.mutate((draft) => {
      const index = draft.pendingDeliveries.findIndex(existing => existing.id === delivery.id)
      if (index === -1) draft.pendingDeliveries.push(delivery)
      else draft.pendingDeliveries[index] = delivery
    })
  }

  /** Insert or replace one session subscription. */
  async upsertSubscription(subscription: DeliverySubscription): Promise<PersistedState> {
    return await this.mutate((draft) => {
      const index = draft.subscriptions.findIndex(existing => existing.id === subscription.id)
      if (index === -1) draft.subscriptions.push(subscription)
      else draft.subscriptions[index] = subscription
    })
  }

  /** Delete one session subscription. */
  async deleteSubscription(id: string): Promise<PersistedState> {
    return await this.mutate((draft) => {
      draft.subscriptions = draft.subscriptions.filter(subscription => subscription.id !== id)
    })
  }
}
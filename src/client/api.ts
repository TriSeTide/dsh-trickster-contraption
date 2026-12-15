/**
 * Browser-side Remote adapter for the Trickster-Contraption settings page.
 *
 * The page never imports Host types: the snapshot and status shapes below are
 * the client view of `tricksterContraption/*` and stay independent from
 * `src/types.ts`.
 *
 * @module @trisetide/trickster-contraption/client/api
 */

import type { ClientConnectionRpc } from '@deepseek-ai/dsh-client-connection/client'

/** Persisted inbound mode. */
export type Mode = 'standalone' | 'managed'

/** Connection health reported by the Host. */
export interface SnapshotHealth {
  readonly cliReady: boolean
  readonly loggedIn: boolean
  readonly connected: boolean
  readonly lastError?: string
}

/** One standalone session subscription. */
export interface Subscription {
  readonly id: string
  readonly sessionId: string
  readonly kinds: readonly string[]
  readonly enabled: boolean
}

/** Draft used when creating or replacing one subscription. */
export interface SubscriptionDraft {
  readonly id?: string
  readonly sessionId: string
  readonly kinds: readonly string[]
}

/** One DSH session selectable as a subscription target. */
export interface SessionOption {
  readonly sessionId: string
  readonly title?: string
  readonly running?: boolean
}

/** Managed kind for Ayla messages. */
export const KIND_MESSAGE = 'trickster-contraption.message'

/** Managed kind for Ayla notices. */
export const KIND_NOTICE = 'trickster-contraption.notice'

/** One settings snapshot. Never contains the password itself. */
export interface Snapshot {
  readonly baseUrl: string
  readonly username: string
  readonly passwordSet: boolean
  readonly mode: Mode
  readonly managerAvailable: boolean
  readonly health: SnapshotHealth
  readonly subscriptions: readonly Subscription[]
}

/** CLI status as reported by `ayla status --json`. */
export interface Status {
  readonly version: string
  readonly loggedIn: boolean
  readonly baseUrl: string
  readonly connected: boolean
}

/** Editable connection fields submitted together. */
export interface ConfigDraft {
  readonly baseUrl: string
  readonly username: string
}

/** Non-secret configuration returned by a mutation. Health is not part of it. */
export interface ConfigView {
  readonly baseUrl: string
  readonly username: string
  readonly passwordSet: boolean
  readonly mode: Mode
  readonly managerAvailable: boolean
}

/** One refused Remote call. */
export class TricksterContraptionRemoteError extends Error {
  /** Code as answered by the Host, for example `tricksterContraption/BOOTSTRAP`. */
  readonly code: string

  /**
   * @param code - Host failure code.
   * @param message - Host explanation.
   */
  constructor(code: string, message: string) {
    super(message)
    this.name = 'TricksterContraptionRemoteError'
    this.code = code
  }
}

/** Every settings-page operation. */
export interface TricksterContraptionApi {
  state(signal: AbortSignal): Promise<Snapshot>
  setConfig(config: ConfigDraft, signal: AbortSignal): Promise<ConfigView>
  setSecret(password: string, signal: AbortSignal): Promise<ConfigView>
  login(signal: AbortSignal): Promise<Status>
  getStatus(signal: AbortSignal): Promise<Status>
  setMode(mode: Mode, signal: AbortSignal): Promise<Snapshot>
  listSessions(signal: AbortSignal): Promise<readonly SessionOption[]>
  upsertSubscription(subscription: SubscriptionDraft, signal: AbortSignal): Promise<Snapshot>
  deleteSubscription(id: string, signal: AbortSignal): Promise<Snapshot>
}

/** Fixed Host endpoint names. */
export const ENDPOINTS = {
  state: 'tricksterContraption/state',
  setConfig: 'tricksterContraption/setConfig',
  setSecret: 'tricksterContraption/setSecret',
  login: 'tricksterContraption/login',
  getStatus: 'tricksterContraption/getStatus',
  setMode: 'tricksterContraption/setMode',
  listSessions: 'tricksterContraption/listSessions',
  upsertSubscription: 'tricksterContraption/upsertSubscription',
  deleteSubscription: 'tricksterContraption/deleteSubscription',
} as const

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? value as Record<string, unknown> : {}
}

function stringAt(record: Record<string, unknown>, key: string): string {
  const value = record[key]
  return typeof value === 'string' ? value : ''
}

/**
 * Coerce one Host configuration payload into the client view.
 * @param value - raw RPC result.
 * @returns the client configuration.
 */
export function normalizeConfig(value: unknown): ConfigView {
  const raw = asRecord(value)
  return {
    baseUrl: stringAt(raw, 'baseUrl'),
    username: stringAt(raw, 'username'),
    passwordSet: raw.passwordSet === true || raw.secretConfigured === true,
    mode: raw.mode === 'managed' ? 'managed' : 'standalone',
    managerAvailable: raw.managerAvailable === true,
  }
}

/**
 * Coerce one Host state payload into the client view.
 *
 * The Host may name the secret flag `secretConfigured`; the page only needs
 * `passwordSet`. Health may carry a null last error. Both are normalized here
 * so the UI never branches on Host-internal spelling.
 * @param value - raw RPC result.
 * @returns the client snapshot.
 */
function normalizeKinds(value: unknown): readonly string[] {
  if (!Array.isArray(value)) return []
  return value.filter((kind): kind is string => typeof kind === 'string')
}

function normalizeSubscriptions(value: unknown): readonly Subscription[] {
  if (!Array.isArray(value)) return []
  const subscriptions: Subscription[] = []
  for (const entry of value) {
    const raw = asRecord(entry)
    const id = stringAt(raw, 'id')
    const sessionId = stringAt(raw, 'sessionId')
    if (id === '' || sessionId === '') continue
    subscriptions.push({
      id,
      sessionId,
      kinds: normalizeKinds(raw.kinds),
      enabled: raw.enabled !== false,
    })
  }
  return subscriptions
}

export function normalizeSnapshot(value: unknown): Snapshot {
  const raw = asRecord(value)
  const health = asRecord(raw.health)
  const lastErrorValue = health.lastError
  const lastError = typeof lastErrorValue === 'string' && lastErrorValue !== ''
    ? lastErrorValue
    : undefined
  return {
    baseUrl: stringAt(raw, 'baseUrl'),
    username: stringAt(raw, 'username'),
    passwordSet: raw.passwordSet === true || raw.secretConfigured === true,
    mode: raw.mode === 'managed' ? 'managed' : 'standalone',
    managerAvailable: raw.managerAvailable === true,
    health: {
      cliReady: health.cliReady === true,
      loggedIn: health.loggedIn === true,
      connected: health.connected === true,
      ...(lastError === undefined ? {} : { lastError }),
    },
    subscriptions: normalizeSubscriptions(raw.subscriptions),
  }
}

/**
 * Coerce one Host session list into the client view.
 * @param value - raw RPC result.
 * @returns selectable sessions.
 */
export function normalizeSessions(value: unknown): readonly SessionOption[] {
  if (!Array.isArray(value)) return []
  const sessions: SessionOption[] = []
  for (const entry of value) {
    const raw = asRecord(entry)
    const sessionId = stringAt(raw, 'sessionId') || stringAt(raw, 'id')
    if (sessionId === '') continue
    const title = stringAt(raw, 'title')
    const running = raw.running
    sessions.push({
      sessionId,
      ...(title === '' ? {} : { title }),
      ...(typeof running === 'boolean' ? { running } : {}),
    })
  }
  return sessions
}

/**
 * Coerce one Host status payload into the client view.
 * @param value - raw RPC result.
 * @returns the client status.
 */
export function normalizeStatus(value: unknown): Status {
  const raw = asRecord(value)
  return {
    version: typeof raw.version === 'string' ? raw.version : '',
    loggedIn: raw.loggedIn === true,
    baseUrl: stringAt(raw, 'baseUrl'),
    connected: raw.connected === true,
  }
}

/** Create one API bound to the connection RPC. */
export function createTricksterContraptionApi(rpc: Pick<ClientConnectionRpc, 'call'>): TricksterContraptionApi {
  async function invoke(endpoint: string, args: object, signal: AbortSignal): Promise<unknown> {
    const result = await rpc.call('/api', endpoint, { args }, signal)
    signal.throwIfAborted()
    if (!result.ok) throw new TricksterContraptionRemoteError(result.error.code, result.error.message)
    return result.value
  }

  return {
    state: async signal => normalizeSnapshot(await invoke(ENDPOINTS.state, {}, signal)),
    setConfig: async (config, signal) => normalizeConfig(await invoke(
      ENDPOINTS.setConfig,
      { input: { baseUrl: config.baseUrl, username: config.username } },
      signal,
    )),
    setSecret: async (password, signal) => normalizeConfig(await invoke(
      ENDPOINTS.setSecret,
      { input: { password } },
      signal,
    )),
    login: async signal => normalizeStatus(await invoke(ENDPOINTS.login, {}, signal)),
    getStatus: async signal => normalizeStatus(await invoke(ENDPOINTS.getStatus, {}, signal)),
    setMode: async (mode, signal) => normalizeSnapshot(await invoke(ENDPOINTS.setMode, { input: { mode } }, signal)),
    listSessions: async signal => normalizeSessions(await invoke(ENDPOINTS.listSessions, {}, signal)),
    upsertSubscription: async (subscription, signal) => normalizeSnapshot(await invoke(
      ENDPOINTS.upsertSubscription,
      {
        input: {
          ...(subscription.id === undefined ? {} : { id: subscription.id }),
          sessionId: subscription.sessionId,
          kinds: subscription.kinds,
        },
      },
      signal,
    )),
    deleteSubscription: async (id, signal) => normalizeSnapshot(await invoke(
      ENDPOINTS.deleteSubscription,
      { id },
      signal,
    )),
  }
}

/** Initial settings-page data loaded through the Remote adapter. */
export interface SettingsPageData {
  readonly snapshot: Snapshot
  readonly status: Status | undefined
  readonly sessions: readonly SessionOption[]
}

/**
 * Load the settings snapshot, CLI status, and selectable sessions.
 *
 * Sessions load in every mode so switching from managed to standalone exposes
 * target options without another round trip; status and session failures stay
 * non-fatal because the page cannot edit them.
 * @param api - settings Remote adapter.
 * @param signal - abort signal for every request.
 * @returns the snapshot, best-effort status, and best-effort session list.
 */
export async function loadSettingsPage(
  api: TricksterContraptionApi,
  signal: AbortSignal,
): Promise<SettingsPageData> {
  const snapshot = await api.state(signal)
  const status = await api.getStatus(signal).catch(() => undefined)
  const sessions = await api.listSessions(signal).catch(() => [])
  return { snapshot, status, sessions }
}

/**
 * Whether the mode switch is rendered.
 *
 * Only a mounted Daybreak-Sentinel makes the mode meaningful; the page must not
 * guess from the installed package.
 * @param snapshot - current settings snapshot, or undefined while loading.
 * @returns true only when the Host reports a manager.
 */
export function shouldShowModeSwitch(snapshot: Snapshot | undefined): boolean {
  return snapshot?.managerAvailable === true
}

/**
 * The mode a switch activation should request.
 * @param mode - current mode.
 * @returns the opposite mode.
 */
export function nextMode(mode: Mode): Mode {
  return mode === 'managed' ? 'standalone' : 'managed'
}

/**
 * Whether the Save button accepts the current draft.
 * @param baseUrl - current backend address.
 * @param busy - whether another operation is running.
 * @returns true when the address is non-blank and nothing is busy.
 */
export function canSubmitDraft(baseUrl: string, busy: boolean): boolean {
  return !busy && baseUrl.trim() !== ''
}

/**
 * Whether the standalone-subscription block is rendered.
 *
 * Subscriptions deliver through the standalone path, so the block belongs to
 * standalone mode. While a manager is absent, trickster-contraption stays in
 * its configured mode and shows the subscriptions alongside the unavailable
 * error; managed mode backed by a mounted manager hides it instead.
 * @param snapshot - current settings snapshot, or undefined while loading.
 * @returns true unless a mounted manager owns delivery in managed mode.
 */
export function shouldShowSubscriptions(snapshot: Snapshot | undefined): boolean {
  return snapshot !== undefined && !(snapshot.managerAvailable && snapshot.mode === 'managed')
}

/**
 * Add or remove one kind from a subscription draft.
 * @param kinds - current selected kinds.
 * @param kind - kind to toggle.
 * @param checked - whether the checkbox is now checked.
 * @returns the next kind list, preserving message-before-notice order.
 */
export function toggleKind(kinds: readonly string[], kind: string, checked: boolean): readonly string[] {
  const without = kinds.filter(value => value !== kind)
  if (!checked) return without
  return [KIND_MESSAGE, KIND_NOTICE].filter(value => value === kind || without.includes(value))
}

/**
 * Whether a subscription draft can be submitted.
 * @param sessionId - selected target session.
 * @param kinds - selected kinds.
 * @param busy - whether another operation is running.
 * @returns true when a session and at least one kind are selected and idle.
 */
export function canSubmitSubscription(sessionId: string, kinds: readonly string[], busy: boolean): boolean {
  return !busy && sessionId !== '' && kinds.length > 0
}

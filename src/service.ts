/**
 * Host service of @trisetide/trickster-contraption.
 *
 * One service owns the CLI binary lifetime, the NDJSON watch child, managed
 * publication through Daybreak-Sentinel, standalone session delivery, the
 * durable state document, and the settings page Remote API.
 *
 * @module @trisetide/trickster-contraption/service
 */

import { spawn } from 'node:child_process'
import type { ChildProcessWithoutNullStreams } from 'node:child_process'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import type { Context } from '@deepseek-ai/cordis'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { PromptContentPart, SessionPromptRequest, SessionRequestId } from '@deepseek-ai/dsh-api-session-controller/types'
import { SessionId } from '@deepseek-ai/dsh-session'
import { Remote, RemoteError, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol'
import { createNodeBinaryIO } from './binary.ts'
import type { ResolvedCliBinary } from './binary.ts'
import {
  DEFAULT_BATCH_MS, DEFAULT_MAX_DELIVERIES, DEFAULT_MAX_PENDING, DEFAULT_MAX_WAIT_MS,
  DEFAULT_REQUIRED_CLI_VERSION, KIND_DEFINITIONS, KIND_MESSAGE, KIND_NOTICE, MAX_EVENT_BYTES,
  PLUGIN_ID, SOURCE,
} from './constants.ts'
import type { CliCommandRunner, CliStatus } from './mcp.ts'
import { probeCliStatus } from './mcp.ts'
import { TricksterCredentials } from './credentials.ts'
import { TricksterContraptionError } from './errors.ts'
import { TricksterStore } from './state.ts'
import { buildEventContent, dedupeKeyOf, eventKindOf, eventSummary, parseWatchLine } from './inbound.ts'
import type {
  ConfigView, Mode, MessageEvent, NormalizedEvent, NoticeEvent, PendingDelivery,
  PersistedState, ResumeEvent, SessionOption, StateView, StatusView,
} from './types.ts'

/** Message shown whenever managed mode is requested without Daybreak-Sentinel. */
const MANAGED_UNAVAILABLE = 'Daybreak-Sentinel 未挂载：托管模式不可用（不投递、不降级）'

/** One session-controller list row. */
export interface SessionControllerItem {
  /** Session primary key. */
  readonly sessionId: string
  /** Epoch milliseconds of the last activity. */
  readonly updatedAt: number
  /** Whether a turn is running. */
  readonly running: boolean
  /** Whether the session has no user messages. */
  readonly blank: boolean
  /** Session working directory when known. */
  readonly cwd?: string
}

/** Minimal session-controller prompt/list face. */
export interface StandaloneSink {
  /** Queue one user prompt into a session. */
  prompt(request: SessionPromptRequest, signal: AbortSignal): Promise<unknown>
  /** List selectable sessions; absent on reduced test doubles. */
  list?(request: { readonly cursor?: string }, signal: AbortSignal): Promise<{
    readonly items: readonly SessionControllerItem[]
  }>
}

/** Minimal session-query face used to enrich titles. */
export interface SessionQueryPort {
  listSessions(signal?: AbortSignal): Promise<readonly {
    readonly header: { readonly id: string; readonly origin?: 'subagent'; readonly cwd?: string }
    readonly live: boolean
    readonly persisted: boolean
  }[]>
  readTitleSnapshots(sessionIds: readonly SessionId[], signal?: AbortSignal): Promise<readonly {
    readonly sessionId: string
    readonly status: 'fulfilled' | 'rejected'
    readonly value?: { readonly title?: { readonly title: string } }
  }[]>
}

/** Structural context-kind registration accepted by Daybreak-Sentinel. */
export interface ContextKindRegistrationLike {
  readonly kind: string
  readonly nameZh: string
  readonly description: string
  readonly activeByDefault?: boolean
  readonly ttlMs?: number
  readonly maxBytes?: number
  readonly maxQueueDepth?: number
}

/** Structural context-event publication accepted by Daybreak-Sentinel. */
export interface ContextEventInputLike {
  readonly kind: string
  readonly source: string
  readonly summary: string
  readonly params?: unknown
  readonly content?: readonly ContentBlock[]
  readonly active?: boolean
  readonly dedupeKey?: string
  readonly origin?: {
    readonly plugin: string
    readonly channel?: string
    readonly conversation?: string
  }
}

/** Minimal Daybreak-Sentinel publish/kind face. */
export interface ManagedSink {
  /** Resolves when the sentinel is ready to accept publications. */
  readonly ready?: Promise<void>
  /** Declare one subscribable kind. */
  registerContextKind(registration: ContextKindRegistrationLike): () => void
  /** Publish one event to every subscribed session. */
  publish(input: ContextEventInputLike): Promise<unknown>
}

/** Resolved Host configuration. */
export interface HostConfig {
  /** Absolute plugin state directory. */
  readonly stateDir: string
  /** Absolute CLI override from plugin config. */
  readonly cliBin?: string
  /** Accepted CLI semver range. */
  readonly requiredCliVersion: string
  /** Standalone batch window in milliseconds. */
  readonly batchMs: number
  /** Standalone batch total wait ceiling in milliseconds. */
  readonly maxWaitMs: number
  /** Pending inbound cap. */
  readonly maxPending: number
  /** Pending standalone delivery cap. */
  readonly maxDeliveries: number
}

/** Apply documented defaults to a plugin config. */
export function resolveConfig(config: {
  readonly stateDir: string
  readonly cliBin?: string
  readonly requiredCliVersion?: string
  readonly batchMs?: number
  readonly maxWaitMs?: number
  readonly maxPending?: number
  readonly maxDeliveries?: number
}): HostConfig {
  return {
    stateDir: config.stateDir,
    ...(config.cliBin === undefined ? {} : { cliBin: config.cliBin }),
    requiredCliVersion: config.requiredCliVersion ?? DEFAULT_REQUIRED_CLI_VERSION,
    batchMs: config.batchMs ?? DEFAULT_BATCH_MS,
    maxWaitMs: config.maxWaitMs ?? DEFAULT_MAX_WAIT_MS,
    maxPending: config.maxPending ?? DEFAULT_MAX_PENDING,
    maxDeliveries: config.maxDeliveries ?? DEFAULT_MAX_DELIVERIES,
  }
}

/** One routing attempt's result. */
export interface HandleOutcome {
  /** Whether the caller may acknowledge the event to the CLI. */
  readonly acked: boolean
  /** Sessions or sinks that accepted the event. */
  readonly delivered: number
  /** Deliveries queued for a retry. */
  readonly queued: number
  /** Oldest deliveries dropped to honour the queue cap. */
  readonly dropped: number
  /** Failure that prevented an acknowledgement, when present. */
  readonly error?: string
}

/** Options of {@link EventRouter}. */
export interface EventRouterOptions {
  /** Durable document. */
  readonly store: TricksterStore
  /** Effective mode. */
  readonly mode: () => Mode
  /** Daybreak-Sentinel when mounted. */
  readonly gate: () => ManagedSink | undefined
  /** Session controller when mounted. */
  readonly controller: () => StandaloneSink | undefined
  /** Queue cap. */
  readonly maxDeliveries: number
  /** Retry/backoff base in milliseconds. */
  readonly batchMs: number
  /** Lifetime signal for prompts. */
  readonly signal: AbortSignal
  /** Clock override. */
  readonly now?: () => number
  /** Error sink. */
  readonly onError?: (message: string) => void
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function conversationOf(event: MessageEvent | NoticeEvent): string | undefined {
  return event.conversationId === '' ? undefined : event.conversationId
}

/** Build the two managed kind registrations. */
export function managedKindRegistrations(): ContextKindRegistrationLike[] {
  return KIND_DEFINITIONS.map(definition => ({
    kind: definition.kind,
    nameZh: definition.nameZh,
    description: definition.description,
    activeByDefault: true,
    ttlMs: 600_000,
    maxBytes: MAX_EVENT_BYTES,
    maxQueueDepth: 64,
  }))
}

/** Register both managed kinds on one sentinel and return their disposers. */
export function registerManagedKinds(gate: ManagedSink): (() => void)[] {
  return managedKindRegistrations().map(registration => gate.registerContextKind(registration))
}

/**
 * Route normalized events to Daybreak-Sentinel (managed) or sessions
 * (standalone). Acknowledgement is granted only after every delivery succeeded.
 */
export class EventRouter {
  private readonly now: () => number

  /** @param options - sinks, durable document, and caps. */
  constructor(private readonly options: EventRouterOptions) {
    this.now = options.now ?? (() => Date.now())
  }

  private async markAcked(event: MessageEvent | NoticeEvent, ack: (eventId: string) => void): Promise<void> {
    await this.options.store.setLastAckedEventId(event.eventId)
    await this.options.store.setHealth({ lastError: null })
    ack(event.eventId)
  }

  private requestFor(event: MessageEvent | NoticeEvent, sessionId: string, attempt: number): SessionPromptRequest {
    return {
      requestId: brandString<SessionRequestId>('trickster-contraption:' + event.eventId + ':' + sessionId + ':' + String(attempt)),
      sessionId: brandString<SessionId>(sessionId),
      mode: 'queue',
      content: buildEventContent(event) as readonly PromptContentPart[],
    }
  }

  private pendingFor(event: MessageEvent | NoticeEvent, sessionId: string): PendingDelivery {
    const stamp = this.now()
    return {
      id: event.eventId + ':' + sessionId,
      eventId: event.eventId,
      kind: eventKindOf(event),
      sessionId,
      event,
      createdAt: stamp,
      attempts: 0,
      nextAttemptAt: stamp + this.options.batchMs,
    }
  }

  /**
   * Route one deliverable event.
   * @param event - normalized message or notice.
   * @param ack - called only after a successful publication or delivery.
   */
  async handle(event: MessageEvent | NoticeEvent, ack: (eventId: string) => void): Promise<HandleOutcome> {
    const mode = this.options.mode()
    try {
      if (mode === 'managed') return await this.handleManaged(event, ack)
      return await this.handleStandalone(event, ack)
    } catch (error: unknown) {
      const message = errorMessage(error)
      await this.options.store.setHealth({ lastError: message })
      this.options.onError?.(message)
      return { acked: false, delivered: 0, queued: 0, dropped: 0, error: message }
    }
  }

  private async handleManaged(event: MessageEvent | NoticeEvent, ack: (eventId: string) => void): Promise<HandleOutcome> {
    const gate = this.options.gate()
    if (gate === undefined) {
      await this.options.store.setHealth({ lastError: MANAGED_UNAVAILABLE })
      this.options.onError?.(MANAGED_UNAVAILABLE)
      return { acked: false, delivered: 0, queued: 0, dropped: 0, error: MANAGED_UNAVAILABLE }
    }
    if (gate.ready !== undefined) await gate.ready
    const conversation = conversationOf(event)
    await gate.publish({
      kind: eventKindOf(event),
      source: SOURCE,
      summary: eventSummary(event),
      params: event,
      content: buildEventContent(event),
      active: true,
      dedupeKey: dedupeKeyOf(event),
      origin: {
        plugin: PLUGIN_ID,
        channel: 'ayla',
        ...(conversation === undefined ? {} : { conversation }),
      },
    })
    await this.markAcked(event, ack)
    return { acked: true, delivered: 1, queued: 0, dropped: 0 }
  }

  private async handleStandalone(event: MessageEvent | NoticeEvent, ack: (eventId: string) => void): Promise<HandleOutcome> {
    const controller = this.options.controller()
    if (controller === undefined) {
      const message = 'sessionController 未挂载：无法投递 Ayla 入站事件'
      await this.options.store.setHealth({ lastError: message })
      this.options.onError?.(message)
      return { acked: false, delivered: 0, queued: 0, dropped: 0, error: message }
    }
    const state = await this.options.store.read()
    const kind = eventKindOf(event)
    const targets = state.subscriptions.filter(subscription =>
      subscription.enabled && (subscription.kinds.length === 0 || subscription.kinds.includes(kind)))
    if (targets.length === 0) {
      // Deliberately unsubscribed: advance the cursor rather than replay forever.
      await this.markAcked(event, ack)
      return { acked: true, delivered: 0, queued: 0, dropped: 0 }
    }
    let delivered = 0
    const failures: PendingDelivery[] = []
    for (const subscription of targets) {
      try {
        await controller.prompt(this.requestFor(event, subscription.sessionId, 0), this.options.signal)
        delivered += 1
      } catch (error: unknown) {
        failures.push(this.pendingFor(event, subscription.sessionId))
        this.options.onError?.(errorMessage(error))
      }
    }
    if (failures.length === 0) {
      await this.markAcked(event, ack)
      return { acked: true, delivered, queued: 0, dropped: 0 }
    }
    const dropped = await this.options.store.addPendingMany(failures, this.options.maxDeliveries)
    const message = 'Ayla 入站投递失败：' + String(failures.length) + ' 个会话待重试'
    await this.options.store.setHealth({ lastError: message })
    return { acked: false, delivered, queued: failures.length, dropped, error: message }
  }

  /**
   * Retry due standalone deliveries. Acknowledges an event once its last
   * queued delivery succeeds.
   * @param ack - acknowledgement sink shared with {@link handle}.
   */
  async drain(ack: (eventId: string) => void): Promise<void> {
    const controller = this.options.controller()
    if (controller === undefined) return
    const state = await this.options.store.read()
    const due = state.pendingDeliveries.filter(delivery => delivery.nextAttemptAt <= this.now())
    for (const delivery of due) {
      if (delivery.event.type === 'resume') continue
      try {
        await controller.prompt(this.requestFor(delivery.event, delivery.sessionId, delivery.attempts + 1), this.options.signal)
        await this.options.store.removePending([delivery.id])
        const after = await this.options.store.read()
        if (!after.pendingDeliveries.some(candidate => candidate.eventId === delivery.eventId)) {
          await this.options.store.setLastAckedEventId(delivery.eventId)
          ack(delivery.eventId)
          await this.options.store.setHealth({ lastError: null })
        }
      } catch (error: unknown) {
        const detail = errorMessage(error)
        const attempts = delivery.attempts + 1
        await this.options.store.updatePending({
          ...delivery,
          attempts,
          lastError: detail,
          nextAttemptAt: this.now() + Math.min(30_000, this.options.batchMs * 2 ** attempts),
        })
        await this.options.store.setHealth({ lastError: detail })
        this.options.onError?.(detail)
      }
    }
  }
}

/** Build the public settings snapshot; never includes the password. */
export function buildConfigView(state: PersistedState, managerAvailable: boolean, secretConfigured: boolean): ConfigView {
  return {
    baseUrl: state.config.baseUrl,
    username: state.config.username,
    mode: state.mode,
    managerAvailable,
    secretConfigured,
  }
}

/** Resolve a requested mode against manager availability without downgrading. */
export function resolveEffectiveMode(requested: Mode, managerAvailable: boolean): { readonly mode: Mode; readonly error?: string } {
  if (requested === 'managed' && !managerAvailable) return { mode: 'managed', error: MANAGED_UNAVAILABLE }
  return { mode: requested }
}

/** Injected runtime pieces used by tests; production omits them. */
export interface ServiceDeps {
  /** Resolved CLI, already probed by the mount step. */
  readonly binary?: ResolvedCliBinary
  /** Package root; defaults to the process working directory. */
  readonly packageRoot?: string
  /** Status read during mount. */
  readonly initialStatus?: CliStatus
  /** Command runner override. */
  readonly run?: CliCommandRunner
  /** Watch child factory override. */
  readonly spawnWatch?: (
    binary: ResolvedCliBinary,
    args: readonly string[],
    options: { readonly cwd: string; readonly env: Record<string, string> },
  ) => ChildProcessWithoutNullStreams
}

function defaultSpawnWatch(
  binary: ResolvedCliBinary,
  args: readonly string[],
  options: { readonly cwd: string; readonly env: Record<string, string> },
): ChildProcessWithoutNullStreams {
  return spawn(binary.command, [...args], {
    cwd: options.cwd,
    env: { ...process.env, ...options.env },
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  })
}

function fail(error: unknown): never {
  if (error instanceof TricksterContraptionError) {
    throw new RemoteError(`tricksterContraption/${error.code}`, error.message, error.details)
  }
  throw error
}

function parseCliError(output: string): string | undefined {
  for (const line of [...output.split(/\r?\n/u)].reverse()) {
    const trimmed = line.trim()
    if (trimmed === '') continue
    try {
      const parsed = JSON.parse(trimmed) as unknown
      if (typeof parsed !== 'object' || parsed === null) continue
      const record = parsed as Record<string, unknown>
      const message = typeof record['message'] === 'string' ? record['message'] : undefined
      const code = typeof record['code'] === 'string' ? record['code'] : undefined
      if (message !== undefined) return code === undefined ? message : code + ': ' + message
    } catch {
      // Not JSON; keep scanning.
    }
  }
  return undefined
}

/**
 * Host-side Trickster-Contraption service.
 */
export class TricksterContraption extends TypertRemoteService {
  /** Prerequisite services. Daybreak-Sentinel and session-controller are injected dynamically. */
  static inject = ['credentials']

  /** Resolves after the state document opens and the watch child starts. */
  readonly ready: Promise<void>

  private readonly config: HostConfig
  private readonly store: TricksterStore
  private readonly credentials: TricksterCredentials
  private readonly router: EventRouter
  private readonly lifetime = new AbortController()
  private readonly binary: ResolvedCliBinary | undefined
  private readonly packageRoot: string
  private readonly run: CliCommandRunner
  private readonly spawnWatch: NonNullable<ServiceDeps['spawnWatch']>
  private readonly kindDisposers: (() => void)[] = []
  private readonly chain: { current: Promise<void> } = { current: Promise.resolve() }
  private gate: ManagedSink | undefined
  private controller: StandaloneSink | undefined
  private sessionQuery: SessionQueryPort | undefined
  private mode: Mode = 'standalone'
  private child: ChildProcessWithoutNullStreams | undefined
  private lastAckedEventId: string | null = null
  private status: CliStatus | undefined
  private restartTimer: ReturnType<typeof setTimeout> | undefined
  private drainTimer: ReturnType<typeof setInterval> | undefined
  private restoreAttempt = 0
  private invalidLines = 0
  private lastError: string | undefined
  private closed = false

  /**
   * @param ctx - Host context carrying credentials.
   * @param config - state directory, CLI path, and queue bounds.
   * @param deps - resolved CLI and test overrides.
   */
  constructor(ctx: Context, config: HostConfig, deps: ServiceDeps = {}) {
    super(ctx, 'tricksterContraption', { namespace: 'tricksterContraption' })
    this.config = config
    this.store = new TricksterStore(config.stateDir, {
      maxPending: config.maxPending,
      maxDeliveries: config.maxDeliveries,
    })
    this.credentials = new TricksterCredentials(ctx)
    this.binary = deps.binary
    this.packageRoot = deps.packageRoot ?? process.cwd()
    this.run = deps.run ?? createNodeBinaryIO(this.packageRoot).run
    this.spawnWatch = deps.spawnWatch ?? defaultSpawnWatch
    this.status = deps.initialStatus
    this.router = new EventRouter({
      store: this.store,
      mode: () => this.mode,
      gate: () => this.gate,
      controller: () => this.controller,
      maxDeliveries: config.maxDeliveries,
      batchMs: config.batchMs,
      signal: this.lifetime.signal,
      onError: (message) => { this.lastError = message },
    })
    this.ready = this.bootstrap()
  }

  /** @internal Stop the service lifetime. */
  dispose(): void {
    this.closed = true
    this.lifetime.abort()
  }

  private enqueue<T>(task: () => Promise<T>): Promise<T> {
    const next = this.chain.current.then(task)
    this.chain.current = next.then(() => undefined, () => undefined)
    return next
  }

  private async bootstrap(): Promise<void> {
    await this.store.ready
    const state = await this.store.read()
    this.mode = state.mode
    this.lastAckedEventId = state.lastAckedEventId
    this.controller = this.ctx.get('sessionController') as StandaloneSink | undefined
    this.sessionQuery = this.ctx.get('sessionQuery') as SessionQueryPort | undefined
    if (this.status !== undefined) {
      await this.store.setHealth({
        cliReady: true,
        loggedIn: this.status.loggedIn,
        connected: this.status.connected,
        lastError: null,
      })
    }
    this.ctx.inject(['daybreakSentinel'], (scope) => {
      const gate = scope.get('daybreakSentinel') as ManagedSink | undefined
      if (gate === undefined) return
      this.gate = gate
      let disposed = false
      void (async () => {
        try {
          if (gate.ready !== undefined) await gate.ready
          if (disposed || this.gate !== gate) return
          if (this.mode === 'managed') this.registerKinds()
          await this.enqueue(() => this.router.drain((eventId) => this.writeAck(eventId)))
        } catch (error: unknown) {
          this.lastError = errorMessage(error)
        }
      })()
      return () => {
        disposed = true
        this.detachGate(gate)
      }
    })
    this.ctx.inject(['sessionController'], (scope) => {
      this.controller = scope.get('sessionController') as StandaloneSink | undefined
      return () => { this.controller = undefined }
    })
    this.ctx.inject(['sessionQuery'], (scope) => {
      this.sessionQuery = scope.get('sessionQuery') as SessionQueryPort | undefined
      return () => { this.sessionQuery = undefined }
    })
    if (this.mode === 'managed') {
      setTimeout(() => {
        if (this.closed || this.gate !== undefined) return
        this.lastError = MANAGED_UNAVAILABLE
        void this.store.setHealth({ lastError: MANAGED_UNAVAILABLE }).catch(() => {})
      }, 0).unref?.()
    }
    this.startWatcher()
    this.drainTimer = setInterval(() => {
      void this.enqueue(() => this.router.drain((eventId) => this.writeAck(eventId))).catch((error: unknown) => {
        this.lastError = errorMessage(error)
      })
    }, Math.max(250, this.config.batchMs))
    this.lifetime.signal.addEventListener('abort', () => { this.teardown() }, { once: true })
  }

  private teardown(): void {
    if (this.drainTimer !== undefined) clearInterval(this.drainTimer)
    this.drainTimer = undefined
    if (this.restartTimer !== undefined) clearTimeout(this.restartTimer)
    this.restartTimer = undefined
    const child = this.child
    this.child = undefined
    if (child !== undefined) {
      try { child.kill() } catch { /* the child may already be gone */ }
    }
    this.disposeKinds()
  }

  private detachGate(gate: ManagedSink): void {
    if (this.gate !== gate) return
    this.disposeKinds()
    this.gate = undefined
    if (this.mode === 'managed') {
      this.lastError = 'Daybreak-Sentinel 已不可用：托管模式已暂停（保留状态，不降级）'
      void this.store.setHealth({ lastError: this.lastError }).catch(() => {})
    }
  }

  private registerKinds(): void {
    const gate = this.gate
    if (gate === undefined || this.kindDisposers.length > 0) return
    try {
      this.kindDisposers.push(...registerManagedKinds(gate))
    } catch (error: unknown) {
      this.disposeKinds()
      this.lastError = errorMessage(error)
    }
  }

  private disposeKinds(): void {
    const disposers = this.kindDisposers.splice(0)
    for (const dispose of disposers.reverse()) {
      try { dispose() } catch { /* disposal is best-effort */ }
    }
  }

  /**
   * Restart the watcher after the CLI configuration changes.
   *
   * The watch process resolves its base URL once at start; a watcher launched
   * before login points at the CLI default (127.0.0.1:8100) forever otherwise.
   */
  private restartWatcher(): void {
    const child = this.child
    this.child = undefined
    if (child !== undefined) {
      child.removeAllListeners()
      child.stdout.removeAllListeners()
      child.stderr.removeAllListeners()
      child.kill()
    }
    this.startWatcher()
  }

  private startWatcher(): void {
    const binary = this.binary
    if (binary === undefined || this.closed) return
    const args = [...binary.prefixArgs, 'watch', '--json']
    let child: ChildProcessWithoutNullStreams
    try {
      child = this.spawnWatch(binary, args, {
        cwd: this.packageRoot,
        env: this.childEnv(),
      })
    } catch (error: unknown) {
      this.lastError = errorMessage(error)
      return
    }
    this.child = child
    const lines = createInterface({ input: child.stdout })
    lines.on('line', (line: string) => {
      void this.enqueue(() => this.handleWatchLine(line)).catch((error: unknown) => {
        this.lastError = errorMessage(error)
      })
    })
    child.stderr.on('data', (chunk: unknown) => {
      const text = String(chunk).trim()
      if (text !== '') this.lastError = text.slice(0, 500)
    })
    child.once('spawn', () => {
      this.restoreAttempt = 0
      void this.store.setHealth({ connected: true, lastError: null }).catch(() => {})
    })
    child.on('error', (error: unknown) => { this.lastError = errorMessage(error) })
    child.on('exit', () => {
      this.child = undefined
      if (this.closed) return
      void this.store.setHealth({ connected: false }).catch(() => {})
      this.scheduleRestart()
    })
  }

  private scheduleRestart(): void {
    if (this.closed || this.restartTimer !== undefined) return
    const delay = Math.min(30_000, 1_000 * 2 ** this.restoreAttempt)
    this.restoreAttempt += 1
    this.restartTimer = setTimeout(() => {
      this.restartTimer = undefined
      this.startWatcher()
    }, delay)
    this.restartTimer.unref?.()
  }

  private writeAck(eventId: string): void {
    const child = this.child
    if (child === undefined || child.stdin.destroyed) return
    child.stdin.write(JSON.stringify({ type: 'ack', eventId }) + '\n')
  }

  private async handleWatchLine(line: string): Promise<void> {
    if (Buffer.byteLength(line, 'utf8') > MAX_EVENT_BYTES) {
      this.invalidLines += 1
      const message = '收到超过 MAX_EVENT_BYTES 的 Ayla 事件，整条拒绝（未截断）'
      this.lastError = message
      await this.store.setHealth({ lastError: message })
      return
    }
    const parsed = parseWatchLine(line)
    if (parsed === undefined) {
      this.invalidLines += 1
      const message = '收到无法解析的 Ayla 事件行，已丢弃'
      this.lastError = message
      await this.store.setHealth({ lastError: message })
      return
    }
    const event: NormalizedEvent = parsed
    if (event.type === 'resume') {
      await this.onResume(event)
      return
    }
    const result = await this.router.handle(event, (eventId) => this.writeAck(eventId))
    if (result.acked) {
      this.lastAckedEventId = event.eventId
      this.lastError = undefined
    } else if (result.error !== undefined) {
      this.lastError = result.error
    }
  }

  private async onResume(event: ResumeEvent): Promise<void> {
    this.lastError = undefined
    await this.store.setHealth({ connected: true, lastError: null })
    if (event.lastSeq > 0 && this.lastAckedEventId === null) this.lastAckedEventId = String(event.lastSeq)
  }

  /** Environment every CLI child needs: isolated config plus a writable TEMP. */
  private childEnv(): Record<string, string> {
    const tmp = join(this.config.stateDir, 'cli', 'tmp', 'run-' + String(process.pid))
    return {
      AYLA_CONFIG_DIR: join(this.config.stateDir, 'cli'),
      TEMP: tmp,
      TMP: tmp,
    }
  }

  private async currentStatus(): Promise<StatusView> {
    const state = await this.store.read()
    const binary = this.binary
    let cliStatus = this.status
    let probeFailed = false
    if (binary !== undefined) {
      try {
        cliStatus = await probeCliStatus(binary, this.run, this.childEnv())
        this.status = cliStatus
        await this.store.setHealth({
          cliReady: true,
          loggedIn: cliStatus.loggedIn,
          connected: cliStatus.connected,
          lastError: null,
        })
        this.lastError = undefined
      } catch (error: unknown) {
        probeFailed = true
        this.lastError = errorMessage(error)
        await this.store.setHealth({ cliReady: false, lastError: this.lastError })
      }
    }
    const mcpServer: StatusView['mcpServer'] = binary === undefined || probeFailed ? 'failed' : cliStatus === undefined ? 'starting' : 'ready'
    return {
      ...(cliStatus === undefined ? {} : { version: cliStatus.version }),
      loggedIn: cliStatus?.loggedIn ?? state.health.loggedIn,
      connected: cliStatus?.connected ?? state.health.connected,
      baseUrl: state.config.baseUrl,
      mode: this.mode,
      managerAvailable: this.gate !== undefined,
      mcpServer,
      ...(binary === undefined ? {} : { cliSource: binary.source }),
      ...(this.lastError === undefined ? {} : { lastError: this.lastError }),
      malformedLines: this.invalidLines,
    }
  }

  private async configView(): Promise<ConfigView> {
    const state = await this.store.read()
    const secretConfigured = await this.credentials.has()
    return buildConfigView(state, this.gate !== undefined, secretConfigured)
  }

  /** Read optional session titles; failures degrade to untitled rows. */
  private async titleLookup(sessionIds: readonly string[]): Promise<Map<string, string>> {
    const titles = new Map<string, string>()
    if (this.sessionQuery === undefined || sessionIds.length === 0) return titles
    try {
      const snapshots = await this.sessionQuery.readTitleSnapshots(
        sessionIds.map(id => brandString<SessionId>(id)),
        this.lifetime.signal,
      )
      for (const snapshot of snapshots) {
        if (snapshot.status === 'fulfilled' && snapshot.value?.title !== undefined) {
          titles.set(snapshot.sessionId, snapshot.value.title.title)
        }
      }
    } catch {
      // Titles are decorative; listing still succeeds without them.
    }
    return titles
  }

  /** List selectable DSH sessions for the subscription editor. */
  @Remote('listSessions')
  async listSessions(): Promise<readonly SessionOption[]> {
    try {
      const query = this.sessionQuery
      if (query !== undefined) {
        let records: Awaited<ReturnType<SessionQueryPort['listSessions']>>
        try {
          records = await query.listSessions(this.lifetime.signal)
        } catch {
          records = []
        }
        if (records.length > 0) {
          const selectable = records.filter(record => record.header.origin !== 'subagent')
          const titles = await this.titleLookup(selectable.map(record => record.header.id))
          return selectable.map((record) => {
            const title = titles.get(record.header.id)
            return {
              sessionId: record.header.id,
              ...(title === undefined ? {} : { title }),
              running: record.live,
              blank: !record.persisted,
              ...(record.header.cwd === undefined ? {} : { cwd: record.header.cwd }),
            }
          })
        }
      }
      const controller = this.controller
      if (controller?.list !== undefined) {
        let items: readonly SessionControllerItem[]
        try {
          items = (await controller.list({}, this.lifetime.signal)).items
        } catch {
          return []
        }
        const titles = await this.titleLookup(items.map(item => item.sessionId))
        return items.map((item) => {
          const title = titles.get(item.sessionId)
          return {
            sessionId: item.sessionId,
            ...(title === undefined ? {} : { title }),
            running: item.running,
            blank: item.blank,
            ...(item.cwd === undefined ? {} : { cwd: item.cwd }),
          }
        })
      }
      return []
    } catch {
      // A disconnected controller must not break the settings page.
      return []
    }
  }

  /** Read one settings snapshot. */
  @Remote('state')
  async state(): Promise<StateView> {
    try {
      const state = await this.store.read()
      const secretConfigured = await this.credentials.has()
      return {
        ...buildConfigView(state, this.gate !== undefined, secretConfigured),
        pendingDeliveries: state.pendingDeliveries.length,
        health: state.health,
        lastAckedEventId: state.lastAckedEventId,
        subscriptions: state.subscriptions,
      }
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Read the non-secret settings; the password is never returned. */
  @Remote('getConfig')
  async getConfig(): Promise<ConfigView> {
    try {
      return await this.configView()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Write the backend URL and account name. */
  @Remote('setConfig')
  async setConfig(input: { readonly baseUrl: string; readonly username: string }): Promise<ConfigView> {
    try {
      const baseUrl = input.baseUrl.trim()
      if (baseUrl !== '') {
        let parsed: URL
        try {
          parsed = new URL(baseUrl)
        } catch {
          throw new TricksterContraptionError('CONFIG_INVALID', '后端地址不合法: ' + baseUrl)
        }
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
          throw new TricksterContraptionError('CONFIG_INVALID', '后端地址必须是 http 或 https')
        }
      }
      await this.store.setConfig({ baseUrl, username: input.username.trim() })
      // The watcher captured the previous base URL at spawn time.
      this.restartWatcher()
      return await this.configView()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Write the password into the credential seam. */
  @Remote('setSecret')
  async setSecret(input: { readonly password: string }): Promise<ConfigView> {
    try {
      await this.credentials.savePassword(input.password)
      return await this.configView()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Run the non-interactive CLI login. */
  @Remote('login')
  async login(): Promise<StatusView> {
    try {
      const binary = this.binary
      if (binary === undefined) {
        throw new TricksterContraptionError('CLI_NOT_FOUND', 'Ayla CLI 未找到：无法登录')
      }
      const state = await this.store.read()
      if (state.config.baseUrl === '') {
        throw new TricksterContraptionError('CONFIG_INVALID', '请先填写后端地址')
      }
      const secrets = await this.credentials.read()
      if (secrets.password === undefined) {
        throw new TricksterContraptionError('CREDENTIAL_MISSING', '请先设置密码')
      }
      const result = await this.run(binary.command, [
        ...binary.prefixArgs, 'login',
        '--username', state.config.username,
        '--password-stdin',
        '--base-url', state.config.baseUrl,
      ], { input: secrets.password + '\n', timeoutMs: 60_000, env: this.childEnv() })
      if (result.code !== 0) {
        const detail = parseCliError(result.stdout) ?? parseCliError(result.stderr) ?? result.stderr.trim() ?? '退出码 ' + String(result.code)
        throw new TricksterContraptionError('LOGIN_FAILED', 'Ayla 登录失败：' + detail)
      }
      this.status = await probeCliStatus(binary, this.run, this.childEnv())
      await this.store.setHealth({
        cliReady: true,
        loggedIn: this.status.loggedIn,
        connected: this.status.connected,
        lastError: null,
      })
      this.lastError = undefined
      this.restartWatcher()
      return await this.currentStatus()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Read CLI, login, MCP, and connection status. */
  @Remote('getStatus')
  async getStatus(): Promise<StatusView> {
    try {
      return await this.currentStatus()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Change the inbound mode. */
  @Remote('setMode')
  async setMode(input: { readonly mode: Mode }): Promise<StateView> {
    try {
      const requested = input.mode
      if (requested !== 'standalone' && requested !== 'managed') {
        throw new TricksterContraptionError('CONFIG_INVALID', '未知模式: ' + String(requested))
      }
      if (requested === 'managed' && this.gate === undefined) {
        throw new TricksterContraptionError('MODE_UNAVAILABLE', MANAGED_UNAVAILABLE)
      }
      await this.store.setMode(requested)
      this.mode = requested
      if (requested === 'managed') this.registerKinds()
      else this.disposeKinds()
      return await this.state()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Insert or replace one standalone session subscription. */
  @Remote('upsertSubscription')
  async upsertSubscription(input: {
    readonly id?: string
    readonly sessionId: string
    readonly kinds?: readonly string[]
    readonly enabled?: boolean
  }): Promise<StateView> {
    try {
      const sessionId = input.sessionId.trim()
      if (sessionId === '') throw new TricksterContraptionError('CONFIG_INVALID', '目标会话不能为空')
      const kinds = (input.kinds ?? []).filter(kind => kind === KIND_MESSAGE || kind === KIND_NOTICE)
      const trimmedId = input.id === undefined ? '' : input.id.trim()
      const id = trimmedId === '' ? 'sub-' + Date.now().toString(36) : trimmedId
      await this.store.upsertSubscription({
        id,
        sessionId,
        kinds,
        enabled: input.enabled !== false,
      })
      return await this.state()
    } catch (error: unknown) {
      fail(error)
    }
  }

  /** Delete one standalone session subscription. */
  @Remote('deleteSubscription')
  async deleteSubscription(id: string): Promise<StateView> {
    try {
      await this.store.deleteSubscription(id)
      return await this.state()
    } catch (error: unknown) {
      fail(error)
    }
  }
}
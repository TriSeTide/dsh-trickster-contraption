/**
 * Routing acceptance (B10-B15, B17).
 */
import { describe, expect, it, onTestFinished } from 'vitest'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Context } from '@deepseek-ai/cordis'
import type { SessionPromptRequest } from '@deepseek-ai/dsh-api-session-controller/types'
import type { CredentialKey, CredentialRecord } from '@deepseek-ai/dsh-credentials/types'
import {
  EventRouter, TricksterContraption, buildConfigView, registerManagedKinds, resolveEffectiveMode, resolveConfig,
} from '../src/service.ts'
import type { CredentialsPort } from '../src/credentials.ts'
import type {
  ContextEventInputLike, ContextKindRegistrationLike, ManagedSink, SessionControllerItem,
  SessionQueryPort, StandaloneSink,
} from '../src/service.ts'
import { TricksterStore } from '../src/state.ts'
import type { MessageEvent, Mode } from '../src/types.ts'

class FakeGate implements ManagedSink {
  readonly registrations: ContextKindRegistrationLike[] = []
  readonly published: ContextEventInputLike[] = []
  disposed = 0
  failPublish = false

  registerContextKind(registration: ContextKindRegistrationLike): () => void {
    this.registrations.push(registration)
    return () => { this.disposed += 1 }
  }

  async publish(input: ContextEventInputLike): Promise<unknown> {
    if (this.failPublish) throw new Error('publish failed')
    this.published.push(input)
    return {}
  }
}

class FakeController implements StandaloneSink {
  readonly prompted: string[] = []
  fail = false

  async prompt(request: SessionPromptRequest): Promise<unknown> {
    if (this.fail) throw new Error('session prompt failed')
    this.prompted.push(String(request.sessionId))
    return { accepted: true }
  }
}

function messageEvent(id: string): MessageEvent {
  return {
    type: 'message', eventId: id, conversationType: 'private', conversationId: 'c-1',
    messageId: id, senderId: 'u-1', senderName: '爱莉', sentAt: '', text: 'hi', imageMediaIds: [],
  }
}

async function newStore(max = 10): Promise<TricksterStore> {
  const dir = await mkdtemp(join(tmpdir(), 'trickster-router-'))
  onTestFinished(async () => { await rm(dir, { recursive: true, force: true }) })
  const store = new TricksterStore(dir, { maxPending: max, maxDeliveries: max })
  await store.ready
  return store
}

function routerFor(
  store: TricksterStore,
  options: { mode: () => Mode; gate?: ManagedSink; controller?: StandaloneSink; maxDeliveries?: number; now?: () => number },
): EventRouter {
  return new EventRouter({
    store,
    mode: options.mode,
    gate: () => options.gate,
    controller: () => options.controller,
    maxDeliveries: options.maxDeliveries ?? 10,
    batchMs: 0,
    signal: new AbortController().signal,
    ...(options.now === undefined ? {} : { now: options.now }),
  })
}

describe('managed mode (B10-B12)', () => {
  it('registers exactly two kinds with the documented names (B10)', () => {
    const gate = new FakeGate()
    const disposers = registerManagedKinds(gate)
    expect(gate.registrations).toHaveLength(2)
    expect(gate.registrations.map(entry => entry.nameZh)).toEqual(['Ayla 消息', 'Ayla 通知'])
    expect(gate.registrations.map(entry => entry.kind)).toEqual([
      'trickster-contraption.message', 'trickster-contraption.notice',
    ])
    for (const dispose of disposers) dispose()
    expect(gate.disposed).toBe(2)
  })

  it('publishes with dedupeKey ayla:<messageId> and acknowledges (B11)', async () => {
    const store = await newStore()
    const gate = new FakeGate()
    const acked: string[] = []
    const router = routerFor(store, { mode: () => 'managed', gate })
    const result = await router.handle(messageEvent('m-1'), id => acked.push(id))
    expect(result.acked).toBe(true)
    expect(gate.published).toHaveLength(1)
    expect(gate.published[0]).toMatchObject({
      kind: 'trickster-contraption.message',
      source: 'trickster-contraption',
      dedupeKey: 'ayla:m-1',
      origin: { plugin: 'trickster-contraption', channel: 'ayla', conversation: 'c-1' },
    })
    expect(acked).toEqual(['m-1'])
    expect((await store.read()).lastAckedEventId).toBe('m-1')
  })

  it('does not acknowledge when publish fails (B12)', async () => {
    const store = await newStore()
    const gate = new FakeGate()
    gate.failPublish = true
    const acked: string[] = []
    const router = routerFor(store, { mode: () => 'managed', gate })
    const result = await router.handle(messageEvent('m-2'), id => acked.push(id))
    expect(result.acked).toBe(false)
    expect(acked).toEqual([])
    expect((await store.read()).lastAckedEventId).toBeNull()
  })
})

describe('standalone mode (B13, B14)', () => {
  it('acknowledges only after every session prompt succeeds (B13)', async () => {
    const store = await newStore()
    await store.upsertSubscription({ id: 's1', sessionId: 'sess-1', kinds: [], enabled: true })
    const controller = new FakeController()
    const acked: string[] = []
    const router = routerFor(store, { mode: () => 'standalone', controller })
    const first = await router.handle(messageEvent('m-1'), id => acked.push(id))
    expect(first.acked).toBe(true)
    expect(controller.prompted).toEqual(['sess-1'])
    expect(acked).toEqual(['m-1'])

    controller.fail = true
    const second = await router.handle(messageEvent('m-2'), id => acked.push(id))
    expect(second.acked).toBe(false)
    expect(acked).toEqual(['m-1'])
    const state = await store.read()
    expect(state.pendingDeliveries).toHaveLength(1)
    expect(state.pendingDeliveries[0]?.eventId).toBe('m-2')

    controller.fail = false
    await router.drain(id => acked.push(id))
    expect(acked).toEqual(['m-1', 'm-2'])
    expect((await store.read()).pendingDeliveries).toHaveLength(0)
  })

  it('caps the pending queue and drops the oldest (B14)', async () => {
    const store = await newStore(2)
    await store.upsertSubscription({ id: 'a', sessionId: 's1', kinds: [], enabled: true })
    await store.upsertSubscription({ id: 'b', sessionId: 's2', kinds: [], enabled: true })
    await store.upsertSubscription({ id: 'c', sessionId: 's3', kinds: [], enabled: true })
    const controller = new FakeController()
    controller.fail = true
    const router = routerFor(store, { mode: () => 'standalone', controller, maxDeliveries: 2 })
    const result = await router.handle(messageEvent('m-1'), () => {})
    expect(result.queued).toBe(3)
    expect(result.dropped).toBe(1)
    const state = await store.read()
    expect(state.pendingDeliveries.map(entry => entry.sessionId)).toEqual(['s2', 's3'])
  })
})

describe('mode matrix (B15)', () => {
  it('resolves the four manager/mode combinations', () => {
    expect(resolveEffectiveMode('standalone', false)).toEqual({ mode: 'standalone' })
    const managedMissing = resolveEffectiveMode('managed', false)
    expect(managedMissing.mode).toBe('managed')
    expect(managedMissing.error).toBeDefined()
    expect(resolveEffectiveMode('managed', true)).toEqual({ mode: 'managed' })
    expect(resolveEffectiveMode('standalone', true)).toEqual({ mode: 'standalone' })
  })

  it('refuses managed delivery without a manager and does not fall back', async () => {
    const store = await newStore()
    const controller = new FakeController()
    const acked: string[] = []
    const router = routerFor(store, { mode: () => 'managed', controller })
    const result = await router.handle(messageEvent('m-1'), id => acked.push(id))
    expect(result.acked).toBe(false)
    expect(acked).toEqual([])
    expect(controller.prompted).toEqual([])
    expect((await store.read()).health.lastError).toContain('托管模式不可用')
  })
})

describe('settings view (B17)', () => {
  it('never exposes the password', async () => {
    const store = await newStore()
    await store.setConfig({ baseUrl: 'https://a/api', username: 'alice' })
    const state = await store.read()
    const view = buildConfigView(state, false, true)
    expect(Object.keys(view)).not.toContain('password')
    expect(JSON.stringify(view)).not.toContain('password')
    expect(view).toMatchObject({ baseUrl: 'https://a/api', username: 'alice', secretConfigured: true })
  })
})
class MemoryCredentials implements CredentialsPort {
  record: CredentialRecord | undefined

  async readRecord(_key: CredentialKey): Promise<CredentialRecord | undefined> {
    return this.record
  }

  async describeRecord(_key: CredentialKey): Promise<{ readonly configured: boolean }> {
    return { configured: this.record !== undefined }
  }

  async modifyRecord(
    _key: CredentialKey,
    mutate: (current: CredentialRecord | undefined) => Promise<CredentialRecord | undefined>,
  ): Promise<CredentialRecord | undefined> {
    this.record = await mutate(this.record)
    return this.record
  }

  async deleteRecord(_key: CredentialKey): Promise<void> {
    this.record = undefined
  }
}

describe('settings RPC on the real service (B17, B18)', () => {
  it('getConfig omits the password and setSecret keeps it out of state', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'trickster-service-'))
    onTestFinished(async () => { await rm(dir, { recursive: true, force: true }) })
    const ctx = new Context()
    const port = new MemoryCredentials()
    const provided = ctx.provide('credentials', port)
    const service = new TricksterContraption(ctx, resolveConfig({
      stateDir: dir, batchMs: 10, maxWaitMs: 20, maxPending: 10, maxDeliveries: 10,
    }))
    await service.ready
    await service.setConfig({ baseUrl: 'https://a/api', username: 'alice' })
    const view = await service.getConfig()
    expect(Object.keys(view)).not.toContain('password')
    expect(view).toMatchObject({ baseUrl: 'https://a/api', username: 'alice', secretConfigured: false })
    await service.setSecret({ password: 'secret-password' })
    const afterSecret = await service.getConfig()
    expect(afterSecret.secretConfigured).toBe(true)
    expect((await service.state()).subscriptions).toEqual([])
    await service.upsertSubscription({ sessionId: 'sess-1', kinds: [], enabled: true })
    expect((await service.state()).subscriptions).toHaveLength(1)
    const raw = await readFile(join(dir, 'trickster-contraption-state.json'), 'utf8')
    expect(raw).not.toContain('secret-password')
    expect(raw).not.toContain('password')
    service.dispose()
    await provided()
  })
})
class ListController implements StandaloneSink {
  items: SessionControllerItem[] = []
  fail = false

  async prompt(): Promise<unknown> {
    return { accepted: true }
  }

  async list(): Promise<{ readonly items: readonly SessionControllerItem[] }> {
    if (this.fail) throw new Error('controller offline')
    return { items: this.items }
  }
}

class TitleQuery implements SessionQueryPort {
  readonly titles: Record<string, string> = {}
  readonly records: {
    readonly header: { readonly id: string; readonly origin?: 'subagent'; readonly cwd?: string }
    readonly live: boolean
    readonly persisted: boolean
  }[] = []
  readonly requested: string[] = []
  failList = false

  async listSessions(): Promise<readonly {
    readonly header: { readonly id: string; readonly origin?: 'subagent'; readonly cwd?: string }
    readonly live: boolean
    readonly persisted: boolean
  }[]> {
    if (this.failList) throw new Error('query offline')
    return this.records
  }

  async readTitleSnapshots(sessionIds: readonly import('@deepseek-ai/dsh-session').SessionId[]): Promise<readonly {
    readonly sessionId: string
    readonly status: 'fulfilled' | 'rejected'
    readonly value?: { readonly title?: { readonly title: string } }
  }[]> {
    for (const id of sessionIds) this.requested.push(String(id))
    return sessionIds.map((id) => {
      const key = String(id)
      const title = this.titles[key]
      return {
        sessionId: key,
        status: 'fulfilled' as const,
        ...(title === undefined ? {} : { value: { title: { title } } }),
      }
    })
  }
}

async function mountService(controller: StandaloneSink, query?: SessionQueryPort): Promise<TricksterContraption> {
  const dir = await mkdtemp(join(tmpdir(), 'trickster-list-'))
  const ctx = new Context()
  const credentials = new MemoryCredentials()
  const providedCredentials = ctx.provide('credentials', credentials)
  const providedController = ctx.provide('sessionController', controller)
  const providedQuery = query === undefined ? undefined : ctx.provide('sessionQuery', query)
  const service = new TricksterContraption(ctx, resolveConfig({
    stateDir: dir, batchMs: 10, maxWaitMs: 20, maxPending: 10, maxDeliveries: 10,
  }))
  await service.ready
  onTestFinished(async () => {
    service.dispose()
    if (providedQuery !== undefined) await providedQuery()
    await providedController()
    await providedCredentials()
    await rm(dir, { recursive: true, force: true })
  })
  return service
}

describe('listSessions (subscription editor)', () => {
  it('returns an empty list when no sessions exist', async () => {
    const controller = new ListController()
    const service = await mountService(controller)
    expect(await service.listSessions()).toEqual([])
  })

  it('returns selectable sessions with an optional title', async () => {
    const controller = new ListController()
    const query = new TitleQuery()
    query.records.push({
      header: { id: 's1', cwd: '/tmp/work' }, live: true, persisted: true,
    })
    query.titles['s1'] = '会话一'
    const service = await mountService(controller, query)
    expect(await service.listSessions()).toEqual([
      { sessionId: 's1', title: '会话一', running: true, blank: false, cwd: '/tmp/work' },
    ])
  })

  it('hides subagent sessions and fetches titles only for top-level sessions', async () => {
    const controller = new ListController()
    const query = new TitleQuery()
    query.records.push(
      { header: { id: 's1' }, live: false, persisted: true },
      { header: { id: 'sub', origin: 'subagent' }, live: true, persisted: true },
    )
    query.titles['s1'] = '会话一'
    query.titles['sub'] = '子代理'
    const service = await mountService(controller, query)
    expect(await service.listSessions()).toEqual([
      { sessionId: 's1', title: '会话一', running: false, blank: false },
    ])
    expect(query.requested).toEqual(['s1'])
  })

  it('falls back to the session controller when the query is absent or fails', async () => {
    const controller = new ListController()
    controller.items = [
      { sessionId: 's2', updatedAt: 1, running: true, blank: false, cwd: '/tmp/work' },
    ]
    const query = new TitleQuery()
    query.failList = true
    const service = await mountService(controller, query)
    expect(await service.listSessions()).toEqual([
      { sessionId: 's2', running: true, blank: false, cwd: '/tmp/work' },
    ])
  })

  it('returns an empty list instead of throwing when the controller is disconnected', async () => {
    const controller = new ListController()
    controller.fail = true
    const service = await mountService(controller)
    await expect(service.listSessions()).resolves.toEqual([])
  })
})

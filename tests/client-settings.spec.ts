import { describe, expect, it } from 'vitest'
import type { ClientConnectionRpc } from '@deepseek-ai/dsh-client-connection/client'
import {
  KIND_MESSAGE,
  KIND_NOTICE,
  canSubmitDraft,
  canSubmitSubscription,
  createTricksterContraptionApi,
  loadSettingsPage,
  nextMode,
  normalizeSessions,
  shouldShowModeSwitch,
  shouldShowSubscriptions,
  toggleKind,
  TricksterContraptionRemoteError,
  type Snapshot,
} from '../src/client/api.ts'

type Rpc = Pick<ClientConnectionRpc, 'call'>

interface RecordedCall {
  readonly channel: string
  readonly endpoint: string
  readonly payload: unknown
  readonly signal: AbortSignal | undefined
}

function snapshot(overrides: Partial<Snapshot> = {}): Snapshot {
  const base: Snapshot = {
    baseUrl: 'https://example.test/api/v1',
    username: 'ayla',
    passwordSet: true,
    mode: 'standalone',
    managerAvailable: false,
    health: { cliReady: true, loggedIn: true, connected: false },
    subscriptions: [],
  }
  return { ...base, ...overrides }
}

function fakeRpc(value: unknown): { rpc: Rpc; calls: RecordedCall[] } {
  const calls: RecordedCall[] = []
  const rpc: Rpc = {
    call: async (channel, endpoint, payload, signal) => {
      calls.push({ channel, endpoint, payload, signal })
      return { ok: true as const, value }
    },
  }
  return { rpc, calls }
}

describe('settings page view rules', () => {
  it('hides the mode switch while loading or without a manager', () => {
    expect(shouldShowModeSwitch(undefined)).toBe(false)
    expect(shouldShowModeSwitch(snapshot({ managerAvailable: false }))).toBe(false)
  })

  it('shows the mode switch only when the Host reports a manager', () => {
    expect(shouldShowModeSwitch(snapshot({ managerAvailable: true }))).toBe(true)
  })

  it('requests the opposite mode on activation', () => {
    expect(nextMode('standalone')).toBe('managed')
    expect(nextMode('managed')).toBe('standalone')
  })

  it('blocks Save without a backend address or while busy', () => {
    expect(canSubmitDraft('', false)).toBe(false)
    expect(canSubmitDraft('   ', false)).toBe(false)
    expect(canSubmitDraft('https://example.test/api/v1', false)).toBe(true)
    expect(canSubmitDraft('https://example.test/api/v1', true)).toBe(false)
  })

  it('shows standalone subscriptions unless a mounted manager owns managed delivery', () => {
    expect(shouldShowSubscriptions(undefined)).toBe(false)
    expect(shouldShowSubscriptions(snapshot({ mode: 'standalone', managerAvailable: true }))).toBe(true)
    expect(shouldShowSubscriptions(snapshot({ mode: 'standalone', managerAvailable: false }))).toBe(true)
    expect(shouldShowSubscriptions(snapshot({ mode: 'managed', managerAvailable: true }))).toBe(false)
    expect(shouldShowSubscriptions(snapshot({ mode: 'managed', managerAvailable: false }))).toBe(true)
  })

  it('toggles kinds while keeping message-before-notice order', () => {
    expect(toggleKind([], KIND_MESSAGE, true)).toEqual([KIND_MESSAGE])
    expect(toggleKind([KIND_MESSAGE], KIND_NOTICE, true)).toEqual([KIND_MESSAGE, KIND_NOTICE])
    expect(toggleKind([KIND_MESSAGE, KIND_NOTICE], KIND_MESSAGE, false)).toEqual([KIND_NOTICE])
    expect(toggleKind([KIND_NOTICE], KIND_NOTICE, false)).toEqual([])
  })

  it('requires a session and at least one kind before adding a subscription', () => {
    expect(canSubmitSubscription('', [KIND_MESSAGE], false)).toBe(false)
    expect(canSubmitSubscription('session-1', [], false)).toBe(false)
    expect(canSubmitSubscription('session-1', [KIND_MESSAGE], true)).toBe(false)
    expect(canSubmitSubscription('session-1', [KIND_MESSAGE], false)).toBe(true)
  })
})

describe('tricksterContraption Remote adapter', () => {
  it('maps every method to its fixed endpoint and forwards the abort signal', async () => {
    const { rpc, calls } = fakeRpc(snapshot())
    const api = createTricksterContraptionApi(rpc)
    const controller = new AbortController()

    await api.state(controller.signal)
    await api.setConfig({ baseUrl: 'https://example.test/api/v1', username: 'ayla' }, controller.signal)
    await api.setSecret('s3cret', controller.signal)
    await api.login(controller.signal)
    await api.getStatus(controller.signal)
    await api.setMode('managed', controller.signal)
    await api.listSessions(controller.signal)
    await api.upsertSubscription({ sessionId: 'session-1', kinds: [KIND_MESSAGE, KIND_NOTICE] }, controller.signal)
    await api.deleteSubscription('sub-1', controller.signal)

    expect(calls.map(call => call.endpoint)).toEqual([
      'tricksterContraption/state',
      'tricksterContraption/setConfig',
      'tricksterContraption/setSecret',
      'tricksterContraption/login',
      'tricksterContraption/getStatus',
      'tricksterContraption/setMode',
      'tricksterContraption/listSessions',
      'tricksterContraption/upsertSubscription',
      'tricksterContraption/deleteSubscription',
    ])
    expect(calls.every(call => call.channel === '/api')).toBe(true)
    expect(calls.every(call => call.signal === controller.signal)).toBe(true)
    expect(calls[0]?.payload).toEqual({ args: {} })
    expect(calls[1]?.payload).toEqual({
      args: { input: { baseUrl: 'https://example.test/api/v1', username: 'ayla' } },
    })
    expect(calls[2]?.payload).toEqual({ args: { input: { password: 's3cret' } } })
    expect(calls[3]?.payload).toEqual({ args: {} })
    expect(calls[4]?.payload).toEqual({ args: {} })
    expect(calls[5]?.payload).toEqual({ args: { input: { mode: 'managed' } } })
    expect(calls[6]?.payload).toEqual({ args: {} })
    expect(calls[7]?.payload).toEqual({
      args: { input: { sessionId: 'session-1', kinds: [KIND_MESSAGE, KIND_NOTICE] } },
    })
    expect(calls[8]?.payload).toEqual({ args: { id: 'sub-1' } })
  })

  it('surfaces a typed Remote error without leaking the failure as a value', async () => {
    const rpc: Rpc = {
      call: async () => ({
        ok: false as const,
        error: { code: 'tricksterContraption/BOOTSTRAP', message: 'CLI 未就绪', details: {} },
      }),
    }
    const api = createTricksterContraptionApi(rpc)

    await expect(api.state(new AbortController().signal)).rejects.toBeInstanceOf(TricksterContraptionRemoteError)
    await expect(api.state(new AbortController().signal)).rejects.toMatchObject({
      code: 'tricksterContraption/BOOTSTRAP',
      message: 'CLI 未就绪',
    })
  })
})

describe('Host view normalization', () => {
  it('maps secretConfigured and a null health error to the client snapshot', async () => {
    const { rpc } = fakeRpc({
      baseUrl: 'https://example.test/api/v1',
      username: 'ayla',
      mode: 'managed',
      managerAvailable: true,
      secretConfigured: true,
      health: { cliReady: true, loggedIn: false, connected: false, lastError: null },
    })
    const api = createTricksterContraptionApi(rpc)

    await expect(api.state(new AbortController().signal)).resolves.toEqual({
      baseUrl: 'https://example.test/api/v1',
      username: 'ayla',
      passwordSet: true,
      mode: 'managed',
      managerAvailable: true,
      health: { cliReady: true, loggedIn: false, connected: false },
      subscriptions: [],
    })
  })

  it('maps state subscriptions into the client view', async () => {
    const { rpc } = fakeRpc({
      baseUrl: 'https://example.test/api/v1',
      username: 'ayla',
      mode: 'standalone',
      managerAvailable: false,
      secretConfigured: true,
      health: { cliReady: true, loggedIn: true, connected: true, lastError: null },
      subscriptions: [
        { id: 'sub-1', sessionId: 'session-1', kinds: [KIND_MESSAGE], enabled: true },
        { id: 'sub-2', sessionId: 'session-2', kinds: [], enabled: false },
      ],
    })
    const api = createTricksterContraptionApi(rpc)

    await expect(api.state(new AbortController().signal)).resolves.toMatchObject({
      subscriptions: [
        { id: 'sub-1', sessionId: 'session-1', kinds: [KIND_MESSAGE], enabled: true },
        { id: 'sub-2', sessionId: 'session-2', kinds: [], enabled: false },
      ],
    })
  })

  it('accepts both sessionId and id in a session listing', () => {
    expect(normalizeSessions([
      { id: 'session-1', title: 'One', running: true },
      { sessionId: 'session-2' },
      { title: 'missing id' },
    ])).toEqual([
      { sessionId: 'session-1', title: 'One', running: true },
      { sessionId: 'session-2' },
    ])
  })

  it('maps an absent status version to an empty string', async () => {
    const { rpc } = fakeRpc({ loggedIn: true, connected: true, baseUrl: 'https://example.test/api/v1' })
    const api = createTricksterContraptionApi(rpc)

    await expect(api.getStatus(new AbortController().signal)).resolves.toEqual({
      version: '',
      loggedIn: true,
      baseUrl: 'https://example.test/api/v1',
      connected: true,
    })
  })
})

describe('settings page load', () => {
  it('loads selectable sessions even when a mounted manager handles managed mode', async () => {
    const endpoints: string[] = []
    const rpc: Rpc = {
      call: async (_channel, endpoint) => {
        endpoints.push(endpoint)
        if (endpoint === 'tricksterContraption/state') {
          return {
            ok: true as const,
            value: {
              baseUrl: 'https://example.test/api/v1',
              username: 'ayla',
              mode: 'managed',
              managerAvailable: true,
              secretConfigured: true,
              health: { cliReady: true, loggedIn: true, connected: true, lastError: null },
            },
          }
        }
        if (endpoint === 'tricksterContraption/getStatus') {
          return {
            ok: true as const,
            value: { loggedIn: true, connected: true, baseUrl: 'https://example.test/api/v1' },
          }
        }
        if (endpoint === 'tricksterContraption/listSessions') {
          return {
            ok: true as const,
            value: [{ id: 'session-1', title: 'One', running: true }],
          }
        }
        return { ok: false as const, error: { code: 'unexpected', message: endpoint, details: {} } }
      },
    }

    const data = await loadSettingsPage(createTricksterContraptionApi(rpc), new AbortController().signal)

    expect(endpoints).toContain('tricksterContraption/listSessions')
    expect(data.snapshot.mode).toBe('managed')
    expect(data.sessions).toEqual([{ sessionId: 'session-1', title: 'One', running: true }])
  })

  it('keeps the snapshot when status and session listing fail', async () => {
    const rpc: Rpc = {
      call: async (_channel, endpoint) => {
        if (endpoint === 'tricksterContraption/state') {
          return {
            ok: true as const,
            value: {
              baseUrl: 'https://example.test/api/v1',
              username: 'ayla',
              mode: 'standalone',
              managerAvailable: false,
              secretConfigured: false,
              health: { cliReady: false, loggedIn: false, connected: false, lastError: null },
            },
          }
        }
        return {
          ok: false as const,
          error: { code: 'tricksterContraption/BOOTSTRAP', message: endpoint, details: {} },
        }
      },
    }

    const data = await loadSettingsPage(createTricksterContraptionApi(rpc), new AbortController().signal)

    expect(data.status).toBeUndefined()
    expect(data.sessions).toEqual([])
    expect(data.snapshot.baseUrl).toBe('https://example.test/api/v1')
  })
})

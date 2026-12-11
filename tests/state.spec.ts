/**
 * Durable state acceptance (B14, B16).
 */
import { describe, expect, it, onTestFinished } from 'vitest'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { TricksterStore } from '../src/state.ts'
import type { MessageEvent, PendingDelivery } from '../src/types.ts'

async function stateDir(): Promise<string> {
  const dir = await mkdtemp(join(tmpdir(), 'trickster-state-'))
  onTestFinished(async () => { await rm(dir, { recursive: true, force: true }) })
  return dir
}

function messageEvent(id: string): MessageEvent {
  return {
    type: 'message', eventId: id, conversationType: 'private', conversationId: 'c',
    messageId: id, senderId: 'u', senderName: 'u', sentAt: '', text: 'hi', imageMediaIds: [],
  }
}

function delivery(eventId: string, sessionId: string): PendingDelivery {
  return {
    id: eventId + ':' + sessionId, eventId, kind: 'trickster-contraption.message', sessionId,
    event: messageEvent(eventId), createdAt: 1, attempts: 0, nextAttemptAt: 2,
  }
}

describe('state persistence (B16)', () => {
  it('restores lastAckedEventId and mode after restart', async () => {
    const dir = await stateDir()
    const first = new TricksterStore(dir)
    await first.ready
    await first.setLastAckedEventId('evt-7')
    await first.setMode('managed')
    await first.setConfig({ baseUrl: 'https://a/api', username: 'alice' })
    const second = new TricksterStore(dir)
    await second.ready
    const state = await second.read()
    expect(state.lastAckedEventId).toBe('evt-7')
    expect(state.mode).toBe('managed')
    expect(state.config).toMatchObject({ baseUrl: 'https://a/api', username: 'alice' })
  })

  it('writes a parseable document atomically', async () => {
    const dir = await stateDir()
    const store = new TricksterStore(dir)
    await store.ready
    await store.setHealth({ cliReady: true })
    const raw = await readFile(store.file, 'utf8')
    expect(() => JSON.parse(raw)).not.toThrow()
    expect(raw).toContain('"version": 1')
  })
})

describe('queue cap (B14)', () => {
  it('drops the oldest deliveries beyond the cap', async () => {
    const dir = await stateDir()
    const store = new TricksterStore(dir, { maxPending: 2, maxDeliveries: 2 })
    await store.ready
    const dropped = await store.addPendingMany([
      delivery('e1', 's1'), delivery('e2', 's2'), delivery('e3', 's3'),
    ], 2)
    expect(dropped).toBe(1)
    const state = await store.read()
    expect(state.pendingDeliveries.map(entry => entry.sessionId)).toEqual(['s2', 's3'])
  })
})

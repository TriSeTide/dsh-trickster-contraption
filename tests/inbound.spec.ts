/**
 * NDJSON normalization acceptance (B8, B9).
 */
import { describe, expect, it } from 'vitest'
import { MAX_EVENT_BYTES } from '../src/constants.ts'
import {
  classifyWatchLine, dedupeKeyOf, eventKindOf, eventSummary, formatEventText, parseWatchLine,
} from '../src/inbound.ts'
import type { MessageEvent, NoticeEvent } from '../src/types.ts'

const MESSAGE_LINE = JSON.stringify({
  type: 'message',
  conversationType: 'group',
  conversationId: 'c-1',
  messageId: 'm-1',
  senderId: 'u-1',
  senderName: '爱莉',
  sentAt: '2026-12-10T12:00:00Z',
  text: '你好',
  imageMediaIds: ['media-1'],
})

describe('parseWatchLine (B8)', () => {
  it('normalizes a valid message line', () => {
    const event = parseWatchLine(MESSAGE_LINE)
    expect(event).toMatchObject({
      type: 'message',
      eventId: 'm-1',
      conversationType: 'group',
      conversationId: 'c-1',
      messageId: 'm-1',
      senderName: '爱莉',
      text: '你好',
      imageMediaIds: ['media-1'],
    })
  })

  it('normalizes a valid notice line', () => {
    const event = parseWatchLine(JSON.stringify({
      type: 'notice', id: 'n-1', noticeType: 'friend-request', title: '好友申请', createdAt: '2026-12-10T12:00:00Z',
    }))
    expect(event).toMatchObject({ type: 'notice', eventId: 'n-1', noticeId: 'n-1', noticeType: 'friend-request', title: '好友申请' })
  })

  it('normalizes a resume line', () => {
    expect(parseWatchLine(JSON.stringify({ type: 'resume', lastSeq: 42 }))).toEqual({ type: 'resume', lastSeq: 42 })
  })

  it('drops invalid lines without throwing', () => {
    expect(parseWatchLine('not json')).toBeUndefined()
    expect(parseWatchLine('')).toBeUndefined()
    expect(parseWatchLine(JSON.stringify({ type: 'message' }))).toBeUndefined()
    expect(classifyWatchLine('{')).toEqual({ error: 'invalid' })
  })

  it('rejects an oversized event as a whole (B9)', () => {
    const oversized = JSON.stringify({
      type: 'message', conversationId: 'c', messageId: 'm', text: 'x'.repeat(MAX_EVENT_BYTES),
    })
    expect(Buffer.byteLength(oversized, 'utf8')).toBeGreaterThan(MAX_EVENT_BYTES)
    expect(classifyWatchLine(oversized)).toEqual({ error: 'too-large' })
    expect(parseWatchLine(oversized)).toBeUndefined()
  })

  it('derives the shared kind, dedupe key, summary, and text', () => {
    const event = parseWatchLine(MESSAGE_LINE) as MessageEvent
    expect(eventKindOf(event)).toBe('trickster-contraption.message')
    expect(dedupeKeyOf(event)).toBe('ayla:m-1')
    expect(eventSummary(event)).toContain('群聊')
    const text = formatEventText(event)
    expect(text).toContain('[来源] Ayla')
    expect(text).toContain('你好')
    expect(text).toContain('media-1')
    const notice = { type: 'notice', eventId: 'n-1', noticeType: 'group-invite', noticeId: 'n-1', title: '群邀请', createdAt: '' } satisfies NoticeEvent
    expect(eventKindOf(notice)).toBe('trickster-contraption.notice')
    expect(dedupeKeyOf(notice)).toBe('ayla:n-1')
  })
})

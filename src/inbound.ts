/**
 * NDJSON normalization for `ayla watch --json`.
 *
 * One line is one event. Malformed or oversized lines are refused as a whole;
 * nothing is truncated. The formatter produces the model-visible text that is
 * published (managed) or prompted into a session (standalone).
 *
 * @module @trisetide/trickster-contraption/inbound
 */

import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import { KIND_MESSAGE, KIND_NOTICE, MAX_EVENT_BYTES } from './constants.ts'
import type { MessageEvent, NormalizedEvent, NoticeEvent, ResumeEvent, WatchLineResult } from './types.ts'

const CONVERSATION_TYPES: ReadonlySet<string> = new Set(['private', 'group'])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function textArray(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((entry): entry is string => typeof entry === 'string' && entry !== '')
}

function normalizeMessage(record: Record<string, unknown>): MessageEvent | undefined {
  const conversationId = text(record['conversationId']).trim()
  const messageId = text(record['messageId']).trim()
  if (conversationId === '' || messageId === '') return undefined
  const rawType = text(record['conversationType'])
  const conversationType = CONVERSATION_TYPES.has(rawType) ? rawType as 'private' | 'group' : 'private'
  const eventId = text(record['eventId']).trim()
  return {
    type: 'message',
    eventId: eventId === '' ? messageId : eventId,
    conversationType,
    conversationId,
    messageId,
    senderId: text(record['senderId']),
    senderName: text(record['senderName']),
    sentAt: text(record['sentAt']),
    text: text(record['text']),
    imageMediaIds: textArray(record['imageMediaIds']),
  }
}

function normalizeNotice(record: Record<string, unknown>): NoticeEvent | undefined {
  const noticeId = text(record['id']).trim() !== '' ? text(record['id']).trim() : text(record['noticeId']).trim()
  if (noticeId === '') return undefined
  const title = text(record['title']).trim()
  const eventId = text(record['eventId']).trim()
  const fromUserId = text(record['fromUserId']).trim()
  const conversationId = text(record['conversationId']).trim()
  return {
    type: 'notice',
    eventId: eventId === '' ? noticeId : eventId,
    noticeType: text(record['noticeType']),
    noticeId,
    ...(fromUserId === '' ? {} : { fromUserId }),
    ...(conversationId === '' ? {} : { conversationId }),
    title: title === '' ? text(record['noticeType']) : title,
    createdAt: text(record['createdAt']),
  }
}

function normalizeResume(record: Record<string, unknown>): ResumeEvent {
  const value = Number(record['lastSeq'])
  return { type: 'resume', lastSeq: Number.isFinite(value) ? value : 0 }
}

/**
 * Classify one watch line as a normalized event, invalid, or oversized.
 * @param line - one NDJSON line, without the trailing newline.
 * @returns the event or a refusal reason; no partial event is ever produced.
 */
export function classifyWatchLine(line: string): WatchLineResult {
  if (Buffer.byteLength(line, 'utf8') > MAX_EVENT_BYTES) return { error: 'too-large' }
  const trimmed = line.trim()
  if (trimmed === '') return { error: 'invalid' }
  let parsed: unknown
  try {
    parsed = JSON.parse(trimmed)
  } catch {
    return { error: 'invalid' }
  }
  if (!isRecord(parsed)) return { error: 'invalid' }
  const type = text(parsed['type'])
  if (type === 'message') {
    const event = normalizeMessage(parsed)
    return event === undefined ? { error: 'invalid' } : { event }
  }
  if (type === 'notice') {
    const event = normalizeNotice(parsed)
    return event === undefined ? { error: 'invalid' } : { event }
  }
  if (type === 'resume') return { event: normalizeResume(parsed) }
  return { error: 'invalid' }
}

/**
 * Parse one watch line into a normalized event.
 * @param line - one NDJSON line.
 * @returns the event, or undefined for an invalid or oversized line.
 */
export function parseWatchLine(line: string): NormalizedEvent | undefined {
  const result = classifyWatchLine(line)
  return 'event' in result ? result.event : undefined
}

/** Managed kind of a deliverable event; resume has no kind. */
export function eventKindOf(event: Exclude<NormalizedEvent, ResumeEvent>): string {
  return event.type === 'message' ? KIND_MESSAGE : KIND_NOTICE
}

/** Dedupe key shared by publication and session delivery. */
export function dedupeKeyOf(event: Exclude<NormalizedEvent, ResumeEvent>): string {
  return `ayla:${event.type === 'message' ? event.messageId : event.noticeId}`
}

/** One-line summary that never contains the full body. */
export function eventSummary(event: Exclude<NormalizedEvent, ResumeEvent>): string {
  if (event.type === 'message') {
    const scope = event.conversationType === 'private' ? '私聊' : '群聊'
    const sender = event.senderName !== '' ? event.senderName : event.senderId
    return `Ayla ${scope}消息 · ${sender === '' ? event.conversationId : sender}`
  }
  return `Ayla 通知 · ${event.title}`
}

/** Model-visible text, including the source line and image references. */
export function formatEventText(event: Exclude<NormalizedEvent, ResumeEvent>): string {
  if (event.type === 'message') {
    const scope = event.conversationType === 'private' ? '私聊' : '群聊'
    const sender = event.senderName !== '' ? event.senderName : event.senderId
    const source = `[来源] Ayla · ${scope} · 会话 ${event.conversationId} · 消息 ${event.messageId} · 发送者 ${sender}`
    const images = event.imageMediaIds.length === 0
      ? ''
      : `\n[图片] ${String(event.imageMediaIds.length)} 张（mediaId: ${event.imageMediaIds.join(', ')}）`
    return `${source}${images}\n${event.text}`
  }
  const source = `[来源] Ayla 通知 · ${event.noticeType} · ${event.title}`
  const related = event.conversationId === undefined ? '' : ` · 会话 ${event.conversationId}`
  const from = event.fromUserId === undefined ? '' : ` · 发起者 ${event.fromUserId}`
  return `${source}${related}${from}\n${event.title}`
}

/** Content blocks for one deliverable event. */
export function buildEventContent(event: Exclude<NormalizedEvent, ResumeEvent>): ContentBlock[] {
  return [{ type: 'text', text: formatEventText(event) }]
}

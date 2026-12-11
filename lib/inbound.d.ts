/**
 * NDJSON normalization for `ayla watch --json`.
 *
 * One line is one event. Malformed or oversized lines are refused as a whole;
 * nothing is truncated. The formatter produces the model-visible text that is
 * published (managed) or prompted into a session (standalone).
 *
 * @module @trisetide/trickster-contraption/inbound
 */
import type { ContentBlock } from '@deepseek-ai/dsh-llm';
import type { NormalizedEvent, ResumeEvent, WatchLineResult } from './types.ts';
/**
 * Classify one watch line as a normalized event, invalid, or oversized.
 * @param line - one NDJSON line, without the trailing newline.
 * @returns the event or a refusal reason; no partial event is ever produced.
 */
export declare function classifyWatchLine(line: string): WatchLineResult;
/**
 * Parse one watch line into a normalized event.
 * @param line - one NDJSON line.
 * @returns the event, or undefined for an invalid or oversized line.
 */
export declare function parseWatchLine(line: string): NormalizedEvent | undefined;
/** Managed kind of a deliverable event; resume has no kind. */
export declare function eventKindOf(event: Exclude<NormalizedEvent, ResumeEvent>): string;
/** Dedupe key shared by publication and session delivery. */
export declare function dedupeKeyOf(event: Exclude<NormalizedEvent, ResumeEvent>): string;
/** One-line summary that never contains the full body. */
export declare function eventSummary(event: Exclude<NormalizedEvent, ResumeEvent>): string;
/** Model-visible text, including the source line and image references. */
export declare function formatEventText(event: Exclude<NormalizedEvent, ResumeEvent>): string;
/** Content blocks for one deliverable event. */
export declare function buildEventContent(event: Exclude<NormalizedEvent, ResumeEvent>): ContentBlock[];
//# sourceMappingURL=inbound.d.ts.map
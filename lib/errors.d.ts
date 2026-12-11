/**
 * Typed Host failures of the Trickster-Contraption plugin.
 *
 * @module @trisetide/trickster-contraption/errors
 */
/** Stable error codes carried over the Remote channel. */
export type TricksterContraptionErrorCode = 'CLI_NOT_FOUND' | 'CLI_VERSION_MISMATCH' | 'CLI_STATUS_FAILED' | 'CLI_COMMAND_FAILED' | 'MCP_UNAVAILABLE' | 'STATE_INVALID' | 'MODE_UNAVAILABLE' | 'CONFIG_INVALID' | 'CREDENTIAL_MISSING' | 'MESSAGE_TOO_LARGE' | 'LOGIN_FAILED' | 'SESSION_UNAVAILABLE';
/** A refusal with a stable code and optional JSON details. */
export declare class TricksterContraptionError extends Error {
    readonly code: TricksterContraptionErrorCode;
    readonly details?: Readonly<Record<string, unknown>> | undefined;
    /**
     * @param code - stable error code.
     * @param message - user-facing explanation.
     * @param details - optional structured details.
     */
    constructor(code: TricksterContraptionErrorCode, message: string, details?: Readonly<Record<string, unknown>> | undefined);
}
declare module '@deepseek-ai/dsh-typert-protocol' {
    interface RemoteErrorDetailsMap {
        'tricksterContraption/CLI_NOT_FOUND': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/CLI_VERSION_MISMATCH': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/CLI_STATUS_FAILED': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/CLI_COMMAND_FAILED': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/MCP_UNAVAILABLE': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/STATE_INVALID': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/MODE_UNAVAILABLE': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/CONFIG_INVALID': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/CREDENTIAL_MISSING': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/MESSAGE_TOO_LARGE': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/LOGIN_FAILED': Readonly<Record<string, unknown>> | undefined;
        'tricksterContraption/SESSION_UNAVAILABLE': Readonly<Record<string, unknown>> | undefined;
    }
}
//# sourceMappingURL=errors.d.ts.map
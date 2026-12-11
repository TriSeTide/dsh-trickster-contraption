/**
 * Typed Host failures of the Trickster-Contraption plugin.
 *
 * @module @trisetide/trickster-contraption/errors
 */
/** A refusal with a stable code and optional JSON details. */
export class TricksterContraptionError extends Error {
    code;
    details;
    /**
     * @param code - stable error code.
     * @param message - user-facing explanation.
     * @param details - optional structured details.
     */
    constructor(code, message, details) {
        super(message);
        this.code = code;
        this.details = details;
        this.name = 'TricksterContraptionError';
    }
}
//# sourceMappingURL=errors.js.map
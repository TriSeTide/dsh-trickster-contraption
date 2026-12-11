/**
 * Password storage for Ayla login.
 *
 * The password is a single grant record under the plugin credential scope. It
 * is written through `ctx.credentials`, never returned to the Client, and
 * never written to the state file or a log.
 *
 * @module @trisetide/trickster-contraption/credentials
 */
import { credentialKey } from '@deepseek-ai/dsh-credentials';
import { CREDENTIAL_SCOPE } from "./constants.js";
import { TricksterContraptionError } from "./errors.js";
/** Credential record id used for the single Ayla account. */
export const CREDENTIAL_ID = 'default';
function isRecord(value) {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function parseSecrets(payload) {
    if (!isRecord(payload))
        return {};
    const password = payload['password'];
    return typeof password === 'string' && password !== '' ? { password } : {};
}
/** One account's password reader/writer. */
export class TricksterCredentials {
    ctx;
    /**
     * @param ctx - Host context carrying `credentials`.
     */
    constructor(ctx) {
        this.ctx = ctx;
    }
    port() {
        const credentials = this.ctx.get('credentials');
        if (credentials === undefined) {
            throw new TricksterContraptionError('CREDENTIAL_MISSING', 'credentials service is not available');
        }
        return credentials;
    }
    /** Credential key of the single Ayla account. */
    key() {
        return credentialKey(CREDENTIAL_SCOPE, CREDENTIAL_ID);
    }
    /** Read the stored password, or an empty payload. */
    async read() {
        const record = await this.port().readRecord(this.key());
        if (record === undefined || record.kind !== 'grant')
            return {};
        return parseSecrets(record.payload);
    }
    /** Whether a password record is configured. */
    async has() {
        try {
            return (await this.port().describeRecord(this.key())).configured;
        }
        catch {
            return false;
        }
    }
    /** Write the password; an empty value clears the record. */
    async savePassword(password) {
        if (password === '') {
            await this.clear();
            return;
        }
        await this.port().modifyRecord(this.key(), async () => ({ kind: 'grant', payload: { password } }));
    }
    /** Remove the password record. */
    async clear() {
        await this.port().deleteRecord(this.key());
    }
}
//# sourceMappingURL=credentials.js.map
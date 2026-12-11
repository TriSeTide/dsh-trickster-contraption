/**
 * Password storage for Ayla login.
 *
 * The password is a single grant record under the plugin credential scope. It
 * is written through `ctx.credentials`, never returned to the Client, and
 * never written to the state file or a log.
 *
 * @module @trisetide/trickster-contraption/credentials
 */
import type { Context } from '@deepseek-ai/cordis';
import type { CredentialKey, CredentialRecord } from '@deepseek-ai/dsh-credentials/types';
/** Credential record id used for the single Ayla account. */
export declare const CREDENTIAL_ID = "default";
/** Owner-defined payload of the credential record. */
export interface TricksterSecrets {
    /** Ayla account password. */
    readonly password?: string;
}
/** The subset of the credentials service this plugin consumes. */
export interface CredentialsPort {
    readRecord(key: CredentialKey): Promise<CredentialRecord | undefined>;
    describeRecord(key: CredentialKey): Promise<{
        readonly configured: boolean;
    }>;
    modifyRecord(key: CredentialKey, mutate: (current: CredentialRecord | undefined) => Promise<CredentialRecord | undefined>): Promise<CredentialRecord | undefined>;
    deleteRecord(key: CredentialKey): Promise<void>;
}
/** One account's password reader/writer. */
export declare class TricksterCredentials {
    private readonly ctx;
    /**
     * @param ctx - Host context carrying `credentials`.
     */
    constructor(ctx: Context);
    private port;
    /** Credential key of the single Ayla account. */
    key(): CredentialKey;
    /** Read the stored password, or an empty payload. */
    read(): Promise<TricksterSecrets>;
    /** Whether a password record is configured. */
    has(): Promise<boolean>;
    /** Write the password; an empty value clears the record. */
    savePassword(password: string): Promise<void>;
    /** Remove the password record. */
    clear(): Promise<void>;
}
//# sourceMappingURL=credentials.d.ts.map
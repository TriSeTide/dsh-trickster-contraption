/**
 * Password storage for Ayla login.
 *
 * The password is a single grant record under the plugin credential scope. It
 * is written through `ctx.credentials`, never returned to the Client, and
 * never written to the state file or a log.
 *
 * @module @trisetide/trickster-contraption/credentials
 */

import type { Context } from '@deepseek-ai/cordis'
import { credentialKey } from '@deepseek-ai/dsh-credentials'
import type { CredentialKey, CredentialRecord } from '@deepseek-ai/dsh-credentials/types'
import { CREDENTIAL_SCOPE } from './constants.ts'
import { TricksterContraptionError } from './errors.ts'

/** Credential record id used for the single Ayla account. */
export const CREDENTIAL_ID = 'default'

/** Owner-defined payload of the credential record. */
export interface TricksterSecrets {
  /** Ayla account password. */
  readonly password?: string
}

/** The subset of the credentials service this plugin consumes. */
export interface CredentialsPort {
  readRecord(key: CredentialKey): Promise<CredentialRecord | undefined>
  describeRecord(key: CredentialKey): Promise<{ readonly configured: boolean }>
  modifyRecord(
    key: CredentialKey,
    mutate: (current: CredentialRecord | undefined) => Promise<CredentialRecord | undefined>,
  ): Promise<CredentialRecord | undefined>
  deleteRecord(key: CredentialKey): Promise<void>
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseSecrets(payload: unknown): TricksterSecrets {
  if (!isRecord(payload)) return {}
  const password = payload['password']
  return typeof password === 'string' && password !== '' ? { password } : {}
}

/** One account's password reader/writer. */
export class TricksterCredentials {
  /**
   * @param ctx - Host context carrying `credentials`.
   */
  constructor(private readonly ctx: Context) {}

  private port(): CredentialsPort {
    const credentials = this.ctx.get('credentials') as CredentialsPort | undefined
    if (credentials === undefined) {
      throw new TricksterContraptionError('CREDENTIAL_MISSING', 'credentials service is not available')
    }
    return credentials
  }

  /** Credential key of the single Ayla account. */
  key(): CredentialKey {
    return credentialKey(CREDENTIAL_SCOPE, CREDENTIAL_ID)
  }

  /** Read the stored password, or an empty payload. */
  async read(): Promise<TricksterSecrets> {
    const record = await this.port().readRecord(this.key())
    if (record === undefined || record.kind !== 'grant') return {}
    return parseSecrets(record.payload)
  }

  /** Whether a password record is configured. */
  async has(): Promise<boolean> {
    try {
      return (await this.port().describeRecord(this.key())).configured
    } catch {
      return false
    }
  }

  /** Write the password; an empty value clears the record. */
  async savePassword(password: string): Promise<void> {
    if (password === '') {
      await this.clear()
      return
    }
    await this.port().modifyRecord(this.key(), async () => ({ kind: 'grant', payload: { password } }))
  }

  /** Remove the password record. */
  async clear(): Promise<void> {
    await this.port().deleteRecord(this.key())
  }
}

/**
 * Credential seam acceptance (B18): the password lives only in credentials.
 */
import { describe, expect, it, onTestFinished } from 'vitest'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Context } from '@deepseek-ai/cordis'
import type { CredentialKey, CredentialRecord } from '@deepseek-ai/dsh-credentials/types'
import { CREDENTIAL_SCOPE } from '../src/constants.ts'
import { TricksterCredentials } from '../src/credentials.ts'
import type { CredentialsPort } from '../src/credentials.ts'
import { TricksterStore } from '../src/state.ts'

class MemoryCredentials implements CredentialsPort {
  record: CredentialRecord | undefined

  async readRecord(_key: CredentialKey): Promise<CredentialRecord | undefined> {
    return this.record
  }

  async describeRecord(_key: CredentialKey): Promise<{ readonly configured: boolean }> {
    return { configured: this.record !== undefined }
  }

  async modifyRecord(
    _key: CredentialKey,
    mutate: (current: CredentialRecord | undefined) => Promise<CredentialRecord | undefined>,
  ): Promise<CredentialRecord | undefined> {
    this.record = await mutate(this.record)
    return this.record
  }

  async deleteRecord(_key: CredentialKey): Promise<void> {
    this.record = undefined
  }
}

function fakeContext(port: CredentialsPort | undefined): Context {
  return { get: (name: string) => name === 'credentials' ? port : undefined } as unknown as Context
}

describe('TricksterCredentials', () => {
  it('stores, reads, and clears the password', async () => {
    const port = new MemoryCredentials()
    const credentials = new TricksterCredentials(fakeContext(port))
    expect(await credentials.has()).toBe(false)
    await credentials.savePassword('secret-password')
    expect(await credentials.has()).toBe(true)
    expect(await credentials.read()).toEqual({ password: 'secret-password' })
    expect(String(credentials.key())).toContain(CREDENTIAL_SCOPE)
    await credentials.clear()
    expect(await credentials.read()).toEqual({})
  })

  it('never writes the password into the state document (B18)', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'trickster-cred-'))
    onTestFinished(async () => { await rm(dir, { recursive: true, force: true }) })
    const port = new MemoryCredentials()
    const credentials = new TricksterCredentials(fakeContext(port))
    const store = new TricksterStore(dir)
    await store.ready
    await store.setConfig({ baseUrl: 'https://a/api', username: 'alice' })
    await credentials.savePassword('secret-password')
    expect(port.record).toBeDefined()
    const raw = await readFile(store.file, 'utf8')
    expect(raw).not.toContain('secret-password')
    expect(raw).not.toContain('password')
  })
})

/**
 * Binary resolution acceptance (B4, B5, B7) and semver helpers.
 */
import { describe, expect, it } from 'vitest'
import { join } from 'node:path'
import { platformPackageName, resolveCliBinary, satisfiesVersion } from '../src/binary.ts'
import type { BinaryProbeIO, CommandResult } from '../src/binary.ts'

function makeIO(overrides: Partial<BinaryProbeIO> = {}): BinaryProbeIO {
  return {
    platform: 'win32',
    arch: 'x64',
    env: {},
    packageRoot: 'C:/pkg',
    fileExists: async () => false,
    resolvePackage: async () => undefined,
    which: async () => undefined,
    run: async (): Promise<CommandResult> => ({ code: 1, stdout: '', stderr: '' }),
    ...overrides,
  }
}

const EXE = join('C:/pkg', 'ayla.exe')

describe('resolveCliBinary order (B4)', () => {
  it('prefers config.cliBin over every other source', async () => {
    const io = makeIO({
      env: { AYLA_BIN: 'C:/env/ayla.exe' },
      fileExists: async path => path === 'C:/custom/ayla.exe' || path === 'C:/env/ayla.exe',
    })
    const binary = await resolveCliBinary({ configCliBin: 'C:/custom/ayla.exe', io })
    expect(binary).toMatchObject({ kind: 'executable', source: 'config', command: 'C:/custom/ayla.exe' })
  })

  it('falls back to AYLA_BIN when config is absent', async () => {
    const io = makeIO({
      env: { AYLA_BIN: 'C:/env/ayla.exe' },
      fileExists: async path => path === 'C:/env/ayla.exe',
    })
    const binary = await resolveCliBinary({ io })
    expect(binary).toMatchObject({ source: 'env', command: 'C:/env/ayla.exe' })
  })

  it('uses the platform optional dependency (B7)', async () => {
    const packageName = '@trisetide/trickster-contraption-win32-x64'
    expect(platformPackageName('win32', 'x64')).toBe(packageName)
    const packageDir = join('C:/models', 'node_modules', ...packageName.split('/'))
    const expected = join(packageDir, 'bin', 'ayla', 'ayla.exe')
    const io = makeIO({
      resolvePackage: async name => name === packageName ? packageDir : undefined,
      fileExists: async path => path === expected,
    })
    const binary = await resolveCliBinary({ io })
    expect(binary).toMatchObject({ source: 'optional-dependency', command: expected })
  })

  it('falls back to the package .venv', async () => {
    const expected = join('C:/pkg', '.venv', 'Scripts', 'ayla.exe')
    const io = makeIO({ fileExists: async path => path === expected })
    const binary = await resolveCliBinary({ io })
    expect(binary).toMatchObject({ source: 'venv', command: expected })
  })

  it('falls back to PATH', async () => {
    const io = makeIO({ which: async command => command === 'ayla' ? EXE : undefined })
    const binary = await resolveCliBinary({ io })
    expect(binary).toMatchObject({ source: 'path', command: EXE })
  })

  it('falls back to python -m ayla_cli when dependencies are importable', async () => {
    const io = makeIO({
      run: async command => command === 'python'
        ? { code: 0, stdout: JSON.stringify({ version: '3.11.9', ok: true }), stderr: '' }
        : { code: 1, stdout: '', stderr: '' },
    })
    const binary = await resolveCliBinary({ io })
    expect(binary).toMatchObject({ kind: 'python', source: 'python', command: 'python', prefixArgs: ['-m', 'ayla_cli'] })
    expect(binary.version).toBe('3.11.9')
  })

  it('skips a python older than 3.11 and reports every attempt when all fail (B5)', async () => {
    const io = makeIO({
      run: async () => ({ code: 0, stdout: JSON.stringify({ version: '3.9.18', ok: true }), stderr: '' }),
    })
    await expect(resolveCliBinary({ io })).rejects.toThrow('Ayla CLI 未找到')
    await expect(resolveCliBinary({ io })).rejects.toMatchObject({ code: 'CLI_NOT_FOUND' })
  })
})

describe('semver range', () => {
  it('accepts the documented range', () => {
    expect(satisfiesVersion('0.1.0', '>=0.1.0 <1.0.0')).toBe(true)
    expect(satisfiesVersion('0.9.9', '>=0.1.0 <1.0.0')).toBe(true)
    expect(satisfiesVersion('0.0.9', '>=0.1.0 <1.0.0')).toBe(false)
    expect(satisfiesVersion('1.0.0', '>=0.1.0 <1.0.0')).toBe(false)
  })

  it('supports caret and tilde ranges', () => {
    expect(satisfiesVersion('0.2.5', '^0.2.0')).toBe(true)
    expect(satisfiesVersion('0.3.0', '^0.2.0')).toBe(false)
    expect(satisfiesVersion('1.2.9', '~1.2.3')).toBe(true)
    expect(satisfiesVersion('1.3.0', '~1.2.3')).toBe(false)
  })
})

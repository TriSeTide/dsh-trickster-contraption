#!/usr/bin/env node
/**
 * ayla command shim for npm installs.
 *
 * The real executable lives in the platform subpackage selected by
 * optionalDependencies, so this file only resolves it and forwards stdio and
 * the exit code. It never falls back to a Python installation: an npm user
 * without the platform package gets an explicit error instead of a silent
 * no-op.
 *
 * Resolution order:
 *   1. AYLA_BIN
 *   2. @trisetide/trickster-contraption-<platform>-<arch>/bin/ayla[.exe]
 */
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const require = createRequire(import.meta.url)
const platform = process.platform
const arch = process.arch

/** Map Node's platform/arch pair onto the published subpackage. */
function platformName() {
  if (platform === 'win32' && arch === 'x64') return 'win32-x64'
  if (platform === 'darwin' && arch === 'arm64') return 'darwin-arm64'
  if (platform === 'darwin' && arch === 'x64') return 'darwin-x64'
  if (platform === 'linux' && arch === 'x64') return 'linux-x64'
  if (platform === 'linux' && arch === 'arm64') return 'linux-arm64'
  return undefined
}

/** Resolve the bundled binary, or explain exactly what is missing. */
function resolveBinary() {
  const override = process.env.AYLA_BIN
  if (override !== undefined && override !== '' && existsSync(override)) return override

  const name = platformName()
  if (name === undefined) {
    throw new Error('@trisetide/trickster-contraption: unsupported platform ' + platform + '/' + arch)
  }
  const pkg = '@trisetide/trickster-contraption-' + name
  let manifest
  try {
    manifest = require.resolve(pkg + '/package.json')
  } catch {
    throw new Error(
      '@trisetide/trickster-contraption: missing platform package ' + pkg + '. ' +
      'Reinstall so npm can select the package for this os/cpu, or set AYLA_BIN.',
    )
  }
  const binary = join(dirname(manifest), 'bin', 'ayla', platform === 'win32' ? 'ayla.exe' : 'ayla')
  if (!existsSync(binary)) {
    throw new Error('@trisetide/trickster-contraption: ' + pkg + ' has no ' + binary)
  }
  return binary
}

let binary
try {
  binary = resolveBinary()
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error))
  process.exit(1)
}

const child = spawn(binary, process.argv.slice(2), { stdio: 'inherit', windowsHide: false })
child.once('error', (error) => {
  console.error('ayla: cannot start ' + binary + ': ' + error.message)
  process.exit(1)
})
child.once('exit', (code, signal) => {
  if (signal !== null) process.kill(process.pid, signal)
  else process.exit(code ?? 0)
})
for (const forwarded of ['SIGINT', 'SIGTERM']) {
  process.on(forwarded, () => child.kill(forwarded))
}
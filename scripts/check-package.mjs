#!/usr/bin/env node
/**
 * Pre-publish guard rails for the six-package release.
 *
 * Checks the mistakes that are expensive to discover after publishing:
 *   - main manifest ships tests/, build/, or omits the Python runtime
 *   - a platform subpackage lacks os/cpu (npm would install it everywhere)
 *   - a platform subpackage has no binary staged under bin/
 *   - versions drift between pyproject.toml, the main package, and subpackages
 *   - a required platform is missing from optionalDependencies
 *
 * Usage: node scripts/check-package.mjs [--allow-missing-binaries]
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const PLATFORMS = ['win32-x64', 'darwin-arm64', 'darwin-x64', 'linux-x64', 'linux-arm64']
const allowMissing = process.argv.includes('--allow-missing-binaries')
const failures = []
const fail = (message) => failures.push(message)

const readJson = (path) => JSON.parse(readFileSync(path, 'utf8'))

const pyproject = readFileSync(join(root, 'pyproject.toml'), 'utf8')
const version = /^version\s*=\s*"([^"]+)"/m.exec(pyproject)?.[1]
if (version === undefined) fail('pyproject.toml: no version field')

const main = readJson(join(root, 'package.json'))
if (main.version !== version) fail(`package.json version ${main.version} != pyproject ${version}`)

const FORBIDDEN = ['tests', 'build', 'node_modules', '.github']
for (const entry of main.files ?? []) {
  for (const bad of FORBIDDEN) {
    if (entry === bad || entry.startsWith(bad + '/')) fail(`package.json files ships forbidden path: ${entry}`)
  }
}
if (!(main.files ?? []).some((entry) => entry.startsWith('ayla_cli/'))) fail('package.json files omits ayla_cli/')
if (!(main.files ?? []).includes('cordis.patch.yml')) fail('package.json files omits cordis.patch.yml')

for (const platform of PLATFORMS) {
  const name = `@trisetide/trickster-contraption-${platform}`
  if (main.optionalDependencies?.[name] !== version) {
    fail(`optionalDependencies[${name}] = ${main.optionalDependencies?.[name]} != ${version}`)
  }

  const dir = join(root, 'npm', platform)
  if (!existsSync(dir)) { fail(`missing npm/${platform}`); continue }
  const manifest = readJson(join(dir, 'package.json'))
  if (manifest.version !== version) fail(`npm/${platform} version ${manifest.version} != ${version}`)
  if (!Array.isArray(manifest.os) || manifest.os.length === 0) fail(`npm/${platform} has no os field`)
  if (!Array.isArray(manifest.cpu) || manifest.cpu.length === 0) fail(`npm/${platform} has no cpu field`)
  if (manifest.main !== undefined || manifest.exports !== undefined) fail(`npm/${platform} must not export modules`)

  const binary = platform === 'win32-x64' ? 'bin/ayla/ayla.exe' : 'bin/ayla/ayla'
  const path = join(dir, binary)
  if (!existsSync(path)) {
    if (!allowMissing) fail(`npm/${platform}/${binary} is missing`)
  } else if (statSync(path).size < 1024 * 1024 && !allowMissing) {
    fail(`npm/${platform}/${binary} is suspiciously small (${statSync(path).size} bytes)`)
  }
}

if (existsSync(join(root, 'lib'))) {
  for (const required of ['lib/index.js', 'lib/index.d.ts']) {
    if (!existsSync(join(root, required))) fail(`missing build artifact: ${required}`)
  }
} else {
  fail('missing lib/ (run pnpm run build)')
}

if (existsSync(join(root, 'lib')) && !existsSync(join(root, 'lib/client.js'))) {
  fail('missing lib/client.js (run pnpm run bundle)')
}

if (failures.length > 0) {
  console.error('package check failed:')
  for (const message of failures) console.error('  - ' + message)
  process.exit(1)
}
console.log(`package check ok: ${version}, ${PLATFORMS.length} platforms`)
#!/usr/bin/env node
/**
 * Wait until the version declared in a package manifest is listed by npmjs.
 *
 * Usage:
 *   node scripts/wait-for-npm.mjs <package-directory> [max-minutes]
 *
 * npm publish accepts a version asynchronously. Its own notice says the package
 * may take a few minutes to become available. Publishing another package before
 * the previous version is listed can leave versions wedged in validation.
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { dirname } from 'node:path'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const args = process.argv.slice(2)
const packageDir = args[0]
if (packageDir === undefined) {
  console.error('usage: node scripts/wait-for-npm.mjs <package-directory> [max-minutes]')
  process.exit(2)
}

const manifest = JSON.parse(readFileSync(join(root, packageDir, 'package.json'), 'utf8'))
const name = manifest.name
const version = manifest.version
const registry = (process.env.NPMJS_REGISTRY_URL ?? 'https://registry.npmjs.org').replace(/\/$/, '')
const maxMinutes = Number(args[1] ?? '10')
const attempts = Math.ceil(maxMinutes * 60 / 5)
const base = registry + '/' + name.replace('/', '%2f') + '/' + version

console.log(`waiting for ${name}@${version} on npmjs (up to ${maxMinutes} minutes)`)
for (let i = 0; i < attempts; i++) {
  try {
    const response = await fetch(`${base}?cb=${Date.now()}-${i}`, { headers: { accept: 'application/json' } })
    if (response.status === 200) {
      const published = await response.json()
      if (published.version === version) {
        console.log(`published: ${name}@${version}`)
        process.exit(0)
      }
    }
    if (i === 0 || i % 6 === 0) console.log(`waiting (${i + 1}/${attempts}): status ${response.status}`)
  } catch (error) {
    if (i === 0 || i % 6 === 0) console.log(`waiting (${i + 1}/${attempts}): ${String(error)}`)
  }
  await new Promise(r => setTimeout(r, 5000))
}
console.error(`timed out waiting for ${name}@${version}`)
process.exit(1)

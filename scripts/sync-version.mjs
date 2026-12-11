#!/usr/bin/env node
/**
 * Keep every published manifest on the same version.
 *
 * pyproject.toml is the single source of truth. This script rewrites:
 *   - package.json (main) version and its five optionalDependencies versions
 *   - npm/<platform>/package.json version (five files)
 *
 * Usage:
 *   node scripts/sync-version.mjs 0.2.0     # write
 *   node scripts/sync-version.mjs --check   # verify only, exit 1 on drift
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const PLATFORMS = ['win32-x64', 'darwin-arm64', 'darwin-x64', 'linux-x64', 'linux-arm64']

/** Read the version declared in pyproject.toml. */
function readPyprojectVersion() {
  const text = readFileSync(join(root, 'pyproject.toml'), 'utf8')
  const match = /^version\s*=\s*"([^"]+)"/m.exec(text)
  if (match === null) throw new Error('pyproject.toml: no version field')
  return match[1]
}

/** Read and parse one JSON file. */
function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'))
}

/** Serialize with the repository's two-space style and a trailing newline. */
function writeJson(path, value) {
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n')
}

const args = process.argv.slice(2)
const check = args.includes('--check')
const target = check ? readPyprojectVersion() : args[0]

if (target === undefined || !/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(target)) {
  console.error('usage: node scripts/sync-version.mjs <version> | --check')
  process.exit(2)
}

const mainPath = join(root, 'package.json')
const main = readJson(mainPath)
const drift = []

if (main.version !== target) {
  drift.push(`package.json version ${main.version} != ${target}`)
  if (!check) main.version = target
}

for (const name of Object.keys(main.optionalDependencies ?? {})) {
  if (main.optionalDependencies[name] !== target) {
    drift.push(`package.json optionalDependencies[${name}] ${main.optionalDependencies[name]} != ${target}`)
    if (!check) main.optionalDependencies[name] = target
  }
}

for (const platform of PLATFORMS) {
  const path = join(root, 'npm', platform, 'package.json')
  const manifest = readJson(path)
  if (manifest.version !== target) {
    drift.push(`npm/${platform}/package.json version ${manifest.version} != ${target}`)
    if (!check) manifest.version = target
  }
  if (!check && manifest.version === target) writeJson(path, manifest)
}

if (!check) {
  writeJson(mainPath, main)
  console.log(`version -> ${target}`)
  process.exit(0)
}

if (drift.length > 0) {
  console.error('version drift:')
  for (const line of drift) console.error('  ' + line)
  process.exit(1)
}
console.log(`version ok: ${target}`)

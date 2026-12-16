/**
 * MCP registration acceptance (B1-B3, B6).
 */
import { describe, expect, it } from 'vitest'
import { join } from 'node:path'
import type { Context } from '@deepseek-ai/cordis'
import { apply } from '../src/index.ts'
import { mountAylaMcp, registerToolNames } from '../src/mcp.ts'
import type { CliCommandRunner, McpManagerPort, McpServerRegistration, RelentlessSwordPort } from '../src/mcp.ts'
import type { ResolvedCliBinary } from '../src/binary.ts'

const BINARY: ResolvedCliBinary = {
  kind: 'executable', command: 'C:/ayla/ayla.exe', prefixArgs: [], source: 'config', location: 'C:/ayla/ayla.exe',
}

class FakeMcpManager implements McpManagerPort {
  readonly registrations: { name: string; entry: McpServerRegistration }[] = []
  disposed = 0

  register(name: string, entry: McpServerRegistration): () => void {
    this.registrations.push({ name, entry })
    return () => { this.disposed += 1 }
  }
}

class FakeSword implements RelentlessSwordPort {
  readonly toolNames: { id: string; nameZh: string }[] = []

  registerToolName(toolId: string, nameZh: string): () => void {
    this.toolNames.push({ id: toolId, nameZh })
    return () => {}
  }
}

interface Harness {
  readonly ctx: Context
  readonly disposers: (() => void)[]
}

function makeContext(services: Record<string, unknown>): Harness {
  const disposers: (() => void)[] = []
  const scopeFor = (): unknown => ({
    get: (name: string) => services[name],
    effect: (fn: () => () => void) => {
      const dispose = fn()
      disposers.push(dispose)
      return async () => { dispose() }
    },
  })
  const ctx = {
    get: (name: string) => services[name],
    effect: (fn: () => () => void) => {
      const dispose = fn()
      disposers.push(dispose)
      return async () => { dispose() }
    },
    inject: (_deps: string[], callback: (scope: unknown) => void) => {
      callback(scopeFor())
      return {}
    },
  }
  return { ctx: ctx as unknown as Context, disposers }
}

function okRun(version = '0.1.0'): CliCommandRunner {
  return async () => ({
    code: 0,
    stdout: JSON.stringify({ version, loggedIn: true, connected: true, baseUrl: 'https://a/api' }),
    stderr: '',
  })
}

describe('mountAylaMcp', () => {
  it('apply refuses to mount without mcpManager (B1)', async () => {
    const { ctx } = makeContext({})
    await expect(apply(ctx, { stateDir: 'C:/state' })).rejects.toMatchObject({ code: 'MCP_UNAVAILABLE' })
  })

  it('mount refuses without mcpManager (B1)', async () => {
    const { ctx } = makeContext({})
    await expect(mountAylaMcp(ctx, {
      binary: BINARY, stateDir: 'C:/state', packageRoot: 'C:/pkg', requiredCliVersion: '>=0.1.0 <1.0.0', run: okRun(),
    })).rejects.toMatchObject({ code: 'MCP_UNAVAILABLE' })
  })

  it('registers serverName ayla once with the isolated config dir (B2)', async () => {
    const manager = new FakeMcpManager()
    const { ctx } = makeContext({ mcpManager: manager })
    const result = await mountAylaMcp(ctx, {
      binary: BINARY, stateDir: 'C:/state', packageRoot: 'C:/pkg', requiredCliVersion: '>=0.1.0 <1.0.0', run: okRun(),
    })
    expect(manager.registrations).toHaveLength(1)
    expect(manager.registrations[0]).toMatchObject({
      name: 'ayla',
      entry: {
        transport: 'stdio',
        command: 'C:/ayla/ayla.exe',
        args: ['mcp'],
        cwd: 'C:/pkg',
        env: { AYLA_CONFIG_DIR: join('C:/state', 'cli') },
        // Mirrors the 60 s probe and startup budget in src/mcp.ts.
        startupTimeoutMs: 60_000,
      },
    })
    expect(result.status.version).toBe('0.1.0')
  })

  it('unregisters through the returned disposer (B3)', async () => {
    const manager = new FakeMcpManager()
    const { ctx } = makeContext({ mcpManager: manager })
    const result = await mountAylaMcp(ctx, {
      binary: BINARY, stateDir: 'C:/state', packageRoot: 'C:/pkg', requiredCliVersion: '>=0.1.0 <1.0.0', run: okRun(),
    })
    await result.dispose()
    expect(manager.disposed).toBe(1)
  })

  it('refuses a version below the required range (B6)', async () => {
    const manager = new FakeMcpManager()
    const { ctx } = makeContext({ mcpManager: manager })
    await expect(mountAylaMcp(ctx, {
      binary: BINARY, stateDir: 'C:/state', packageRoot: 'C:/pkg', requiredCliVersion: '>=0.1.0 <1.0.0', run: okRun('0.0.9'),
    })).rejects.toThrow('0.0.9')
    expect(manager.registrations).toHaveLength(0)
  })
})

describe('registerToolNames', () => {
  it('supplies both Chinese names to Relentless-Sword', () => {
    const sword = new FakeSword()
    const { ctx } = makeContext({ relentlessSword: sword })
    registerToolNames(ctx)
    expect(sword.toolNames).toEqual([
      { id: 'mcp__ayla__ayla_exec', nameZh: 'Ayla 操作' },
      { id: 'mcp__ayla__ayla_read', nameZh: '读取 Ayla 页面' },
    ])
  })
})

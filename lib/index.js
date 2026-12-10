import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

/** DSH bundle name for the Ayla CLI bridge. */
export const name = 'trickster-contraption'

/** The MCP manager owns the stdio server lifecycle and tool registration. */
export const inject = ['mcpManager']

/**
 * Register Ayla CLI's stdio MCP server with the host MCP manager.
 * @param ctx - Cordis context supplied by the DSH loader.
 */
export function apply(ctx) {
  const packageRoot = dirname(dirname(fileURLToPath(import.meta.url)))
  const python = process.platform === 'win32' ? 'python' : 'python3'
  ctx.effect(() => ctx.mcpManager.register('ayla', {
    transport: 'stdio',
    command: python,
    args: ['-m', 'ayla_cli', 'mcp'],
    cwd: packageRoot,
    startupTimeoutMs: 30000,
    failOnStartupError: true,
  }), 'trickster-contraption: ayla mcp server')
}

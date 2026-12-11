import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import { standardDecoratorPlugin } from './vitest.shared.ts'

// This package is its own workspace root: tests resolve only from this
// package's node_modules, never from a vendored harness checkout.
const packageRoot = fileURLToPath(new URL('.', import.meta.url))

export default defineConfig({
  root: import.meta.dirname,
  plugins: [standardDecoratorPlugin()],
  server: { fs: { allow: [packageRoot] } },
  resolve: { dedupe: ['react', 'react-dom'] },
  test: {
    include: ['tests/**/*.spec.ts', 'tests/**/*.spec.tsx'],
    maxWorkers: 1,
    fileParallelism: false,
  },
})

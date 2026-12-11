import { clientBundle } from './build/tsdown.client.ts'

// Host code runs from lib/index.js (tsc). Reuse the vendored DSH client preset
// with source inputs, building only this plugin's browser half.
export default clientBundle(import.meta.dirname, [])({})
  .filter(config => config.name === '@trisetide/trickster-contraption/client')
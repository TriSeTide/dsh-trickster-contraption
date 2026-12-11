/**
 * Browser half of @trisetide/trickster-contraption: the Ayla settings section.
 *
 * @module @trisetide/trickster-contraption/client
 */

import type { Context } from '@deepseek-ai/cordis'
import type { ConnectionHandle } from '@deepseek-ai/dsh-client-connection/client'
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import type {} from '@deepseek-ai/dsh-client-ui-settings/client'
import type {} from '@deepseek-ai/dsh-client-ui-slots'
import { createTricksterContraptionApi } from './api.ts'
import { SettingsPage, type SettingsPageInjected } from './SettingsPage.tsx'
import { NS, en, zh, type TricksterContraptionLocaleKey } from './locales.ts'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap {
    /** Trickster-Contraption settings copy. */
    tricksterContraption: TricksterContraptionLocaleKey
  }
}

/** Services the Web shell provides. */
export const inject = ['slots', 'locale', 'connection']

/**
 * Register the Trickster-Contraption Settings section.
 * @param ctx - client root context.
 */
export function apply(ctx: Context): void {
  const { rpc } = ctx.get('connection') as ConnectionHandle
  const api = createTricksterContraptionApi(rpc)
  ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'trickster-contraption: dictionaries')
  ctx.slots.inject('settings.section', () => ctx.slots.register({
    name: 'settings.section',
    id: 'trickster-contraption',
    order: 60,
    label: () => ctx.locale.bind(NS)('nav'),
    locale: NS,
    inject: (): SettingsPageInjected => ({ api }),
  }, SettingsPage))
}

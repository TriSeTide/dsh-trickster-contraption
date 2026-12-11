/**
 * Trickster-Contraption settings page.
 *
 * Registered as the Settings section owned by the plugin. All Host access goes
 * through the `tricksterContraption/*` Remote namespace; the page never reads
 * files or credentials directly.
 *
 * @module @trisetide/trickster-contraption/client/SettingsPage
 */

import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import {
  KIND_MESSAGE,
  KIND_NOTICE,
  canSubmitDraft,
  canSubmitSubscription,
  nextMode,
  shouldShowModeSwitch,
  shouldShowSubscriptions,
  toggleKind,
  type SessionOption,
  type Snapshot,
  type Status,
  type TricksterContraptionApi,
} from './api.ts'
import css from './SettingsPage.module.css'

/** The settings page's injected API. */
export interface SettingsPageInjected {
  readonly api: TricksterContraptionApi
}

/** Page props assembled by the settings renderer. */
export type SettingsPageProps = PropsRuntime<'settings.section'>
  & PropsLocale<'tricksterContraption'>
  & InjectFace<SettingsPageInjected>

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause)
}

function statusClass(ok: boolean): string {
  return ok ? css.statusOk ?? '' : css.statusMuted ?? ''
}

/** Render the Trickster-Contraption settings page. */
export function SettingsPage({ api, t }: SettingsPageProps): ReactNode {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [status, setStatus] = useState<Status>()
  const [baseUrl, setBaseUrl] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [sessions, setSessions] = useState<readonly SessionOption[]>([])
  const [selectedSessionId, setSelectedSessionId] = useState('')
  const [selectedKinds, setSelectedKinds] = useState<readonly string[]>([KIND_MESSAGE, KIND_NOTICE])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const [notice, setNotice] = useState<string>()

  const mounted = useRef(true)
  const controllers = useRef(new Set<AbortController>())

  const begin = (): AbortController => {
    const controller = new AbortController()
    controllers.current.add(controller)
    return controller
  }

  const finish = (controller: AbortController): void => {
    controllers.current.delete(controller)
  }

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      for (const controller of controllers.current) controller.abort()
      controllers.current.clear()
    }
  }, [])

  const applySnapshot = (next: Snapshot): void => {
    setSnapshot(next)
    setBaseUrl(next.baseUrl)
    setUsername(next.username)
  }

  const load = async (): Promise<void> => {
    const controller = begin()
    setLoading(true)
    setError(undefined)
    try {
      const nextSnapshot = await api.state(controller.signal)
      const nextStatus = await api.getStatus(controller.signal).catch(() => undefined)
      const nextSessions = nextSnapshot.managerAvailable
        ? []
        : await api.listSessions(controller.signal).catch(() => [])
      if (!mounted.current) return
      applySnapshot(nextSnapshot)
      setStatus(nextStatus)
      setSessions(nextSessions)
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    // `load` is intentionally recreated with the current `api`; the effect only
    // re-runs when the injected adapter instance changes.
  }, [api])

  const persistDraft = async (signal: AbortSignal): Promise<void> => {
    await api.setConfig({ baseUrl: baseUrl.trim(), username: username.trim() }, signal)
    if (password !== '') await api.setSecret(password, signal)
  }

  const save = async (): Promise<void> => {
    const controller = begin()
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      await persistDraft(controller.signal)
      const next = await api.state(controller.signal)
      if (!mounted.current) return
      applySnapshot(next)
      setPassword('')
      setNotice(t('saved'))
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setBusy(false)
    }
  }

  const login = async (): Promise<void> => {
    const controller = begin()
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      await persistDraft(controller.signal)
      const nextStatus = await api.login(controller.signal)
      const next = await api.state(controller.signal)
      if (!mounted.current) return
      applySnapshot(next)
      setStatus(nextStatus)
      setPassword('')
      setNotice(nextStatus.loggedIn ? t('loginSuccess') : t('loginFailed'))
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setBusy(false)
    }
  }

  const toggleMode = async (): Promise<void> => {
    if (snapshot === undefined) return
    const controller = begin()
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      const next = await api.setMode(nextMode(snapshot.mode), controller.signal)
      if (!mounted.current) return
      setSnapshot(next)
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setBusy(false)
    }
  }

  const addSubscription = async (): Promise<void> => {
    const controller = begin()
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      const next = await api.upsertSubscription(
        { sessionId: selectedSessionId, kinds: selectedKinds },
        controller.signal,
      )
      if (!mounted.current) return
      setSnapshot(next)
      setSelectedSessionId('')
      setNotice(t('subscriptionAdded'))
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setBusy(false)
    }
  }

  const removeSubscription = async (id: string): Promise<void> => {
    const controller = begin()
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      const next = await api.deleteSubscription(id, controller.signal)
      if (!mounted.current) return
      setSnapshot(next)
      setNotice(t('subscriptionDeleted'))
    } catch (cause: unknown) {
      if (mounted.current && !controller.signal.aborted) setError(messageOf(cause))
    } finally {
      finish(controller)
      if (mounted.current) setBusy(false)
    }
  }

  const sessionOptionText = (session: SessionOption): string => {
    const title = session.title !== undefined && session.title !== '' ? session.title : session.sessionId
    return session.running === true ? title + ' · ' + t('running') : title
  }

  const sessionText = (sessionId: string): string => {
    const session = sessions.find(candidate => candidate.sessionId === sessionId)
    if (session === undefined) return sessionId
    const title = session.title !== undefined && session.title !== '' ? session.title : sessionId
    return title + ' · ' + sessionId
  }

  const kindsText = (kinds: readonly string[]): string => {
    if (kinds.length === 0) return t('kindAll')
    return kinds
      .map(kind => kind === KIND_MESSAGE ? t('kindMessage') : kind === KIND_NOTICE ? t('kindNotice') : kind)
      .join(' / ')
  }

  const yesNo = (value: boolean): string => value ? t('yes') : t('no')
  const passwordPlaceholder = snapshot?.passwordSet === true
    ? t('passwordPlaceholderSet')
    : t('passwordPlaceholderEmpty')

  return (
    <div className={css.shell}>
      <header className={css.header}>
        <div>
          <h1 className={css.title}>{t('title')}</h1>
          <p className={css.subtitle}>{t('subtitle')}</p>
        </div>
        <button type="button" className={css.button} onClick={() => { void load() }} disabled={loading || busy}>
          {t('refresh')}
        </button>
      </header>

      {error !== undefined && <div className={css.error}>{error}</div>}
      {notice !== undefined && <div className={css.notice}>{notice}</div>}
      {loading && snapshot === undefined && <div className={css.muted}>{t('loading')}</div>}

      {snapshot !== undefined && (
        <>
          <section className={css.panel}>
            <h2 className={css.sectionTitle}>{t('nav')}</h2>
            <div className={css.formCard}>
              <label className={css.field}>
                <span>{t('backendUrl')}</span>
                <input
                  value={baseUrl}
                  onChange={event => setBaseUrl(event.target.value)}
                  disabled={busy}
                  autoComplete="url"
                />
              </label>
              <label className={css.field}>
                <span>{t('username')}</span>
                <input
                  value={username}
                  onChange={event => setUsername(event.target.value)}
                  disabled={busy}
                  autoComplete="username"
                />
              </label>
              <label className={css.field}>
                <span>{t('password')}</span>
                <input
                  type="password"
                  value={password}
                  placeholder={passwordPlaceholder}
                  onChange={event => setPassword(event.target.value)}
                  disabled={busy}
                  autoComplete="current-password"
                />
              </label>
              <div className={css.actions}>
                <button
                  type="button"
                  className={css.buttonPrimary}
                  onClick={() => { void save() }}
                  disabled={!canSubmitDraft(baseUrl, busy)}
                >
                  {t('save')}
                </button>
                <button
                  type="button"
                  className={css.button}
                  onClick={() => { void login() }}
                  disabled={!canSubmitDraft(baseUrl, busy)}
                >
                  {t('login')}
                </button>
              </div>
            </div>
          </section>

          <section className={css.panel}>
            <h2 className={css.sectionTitle}>{t('statusTitle')}</h2>
            <div className={css.statusCard}>
              <div className={css.row}>
                <span className={css.muted}>{t('cliVersion')}</span>
                <span className={statusClass(status !== undefined && status.version !== '')}>
                  {status !== undefined && status.version !== '' ? status.version : t('none')}
                </span>
              </div>
              <div className={css.row}>
                <span className={css.muted}>{t('cliReady')}</span>
                <span className={statusClass(snapshot.health.cliReady)}>{yesNo(snapshot.health.cliReady)}</span>
              </div>
              <div className={css.row}>
                <span className={css.muted}>{t('loginState')}</span>
                <span className={statusClass(snapshot.health.loggedIn)}>{yesNo(snapshot.health.loggedIn)}</span>
              </div>
              <div className={css.row}>
                <span className={css.muted}>{t('connectionState')}</span>
                <span className={statusClass(snapshot.health.connected)}>{yesNo(snapshot.health.connected)}</span>
              </div>
              <div className={css.row}>
                <span className={css.muted}>{t('lastError')}</span>
                <span className={statusClass(snapshot.health.lastError === undefined)}>
                  {snapshot.health.lastError ?? t('none')}
                </span>
              </div>
            </div>
          </section>

          {shouldShowSubscriptions(snapshot) && (
            <section className={css.panel}>
              <h2 className={css.sectionTitle}>{t('subscriptionsTitle')}</h2>
              <div className={css.formCard}>
                <p className={css.muted}>{t('subscriptionsHint')}</p>
                <label className={css.field}>
                  <span>{t('targetSession')}</span>
                  <select
                    value={selectedSessionId}
                    onChange={event => setSelectedSessionId(event.target.value)}
                    disabled={busy}
                  >
                    <option value="">{t('selectSession')}</option>
                    {sessions.map(session => (
                      <option key={session.sessionId} value={session.sessionId}>{sessionOptionText(session)}</option>
                    ))}
                  </select>
                </label>
                {sessions.length === 0 && <p className={css.muted}>{t('noSessions')}</p>}
                <div className={css.kindRow}>
                  <label className={css.check}>
                    <input
                      type="checkbox"
                      checked={selectedKinds.includes(KIND_MESSAGE)}
                      onChange={event => setSelectedKinds(toggleKind(selectedKinds, KIND_MESSAGE, event.target.checked))}
                      disabled={busy}
                    />
                    {t('kindMessage')}
                  </label>
                  <label className={css.check}>
                    <input
                      type="checkbox"
                      checked={selectedKinds.includes(KIND_NOTICE)}
                      onChange={event => setSelectedKinds(toggleKind(selectedKinds, KIND_NOTICE, event.target.checked))}
                      disabled={busy}
                    />
                    {t('kindNotice')}
                  </label>
                </div>
                <div className={css.actions}>
                  <button
                    type="button"
                    className={css.buttonPrimary}
                    onClick={() => { void addSubscription() }}
                    disabled={!canSubmitSubscription(selectedSessionId, selectedKinds, busy)}
                  >
                    {t('addSubscription')}
                  </button>
                </div>
              </div>
              {snapshot.subscriptions.length === 0 && <p className={css.muted}>{t('noSubscriptions')}</p>}
              <div className={css.subList}>
                {snapshot.subscriptions.map(subscription => (
                  <div key={subscription.id} className={css.subRow}>
                    <div className={css.subText}>
                      <strong>{sessionText(subscription.sessionId)}</strong>
                      <span className={css.muted}>
                        {kindsText(subscription.kinds)} · {subscription.enabled ? t('enabled') : t('disabled')}
                      </span>
                    </div>
                    <button
                      type="button"
                      className={css.danger}
                      onClick={() => { void removeSubscription(subscription.id) }}
                      disabled={busy}
                    >
                      {t('delete')}
                    </button>
                  </div>
                ))}
              </div>
            </section>
          )}

          {shouldShowModeSwitch(snapshot) && (
            <section className={css.panel}>
              <h2 className={css.sectionTitle}>{t('modeTitle')}</h2>
              <div className={css.modeCard}>
                <div className={css.modeText}>
                  <strong>{snapshot.mode === 'managed' ? t('modeManaged') : t('modeStandalone')}</strong>
                  <span className={css.muted}>
                    {snapshot.mode === 'managed' ? t('modeSwitchToStandalone') : t('modeSwitchToManaged')}
                  </span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={snapshot.mode === 'managed'}
                  aria-label={snapshot.mode === 'managed' ? t('modeSwitchToStandalone') : t('modeSwitchToManaged')}
                  className={snapshot.mode === 'managed' ? css.switchOn : css.switchOff}
                  onClick={() => { void toggleMode() }}
                  disabled={busy}
                >
                  <span className={css.switchKnob} />
                </button>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  )
}

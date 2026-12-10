import { useState, type FormEvent } from 'react'
import { api, request } from './api'

type Classroom = {
  title: string;
  members: { learner: string; label: string; joined_at: string }[];
  invites: { id: string; expires_at: string }[];
}

export function ClassroomAccess({ editorKey }: { editorKey: string }) {
  const [room, setRoom] = useState<Classroom>()
  const [title, setTitle] = useState('')
  const [invite, setInvite] = useState<{ id: string; code: string }>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const headers = { 'X-Editor-Token': editorKey }

  async function update(action?: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await action?.()
      const next = await api<Classroom>('/me/workspace', { headers })
      setRoom(next)
      if (!action) setTitle(next.title)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void update(async () => {
      setInvite(await api('/me/workspace/invites', { method: 'POST', headers, body: JSON.stringify({ title: title.trim() }) }))
    })
  }

  function remove(kind: 'invites' | 'members', id: string) {
    void update(async () => {
      await request(`/me/workspace/${kind}/${id}`, { method: 'DELETE', headers })
      if (invite?.id === id) setInvite(undefined)
    })
  }

  return <details className="classroom-access">
    <summary>Classroom access</summary>
    <p>Invites give learners access to the packs you publish. Each code works once and expires after 24 hours.</p>
    <button className="secondary" onClick={() => update()} disabled={!editorKey || busy}>Load classroom access</button>
    {room && <form onSubmit={create} className="import-form">
      <label>Classroom name<input value={title} onChange={event => setTitle(event.target.value)} minLength={2} maxLength={100} required /></label>
      <button className="primary" disabled={busy || title.trim().length < 2}>Create learner invite</button>
    </form>}
    {invite && <label>Invite code<input value={invite.code} readOnly onFocus={event => event.target.select()} /></label>}
    {room?.invites.map(row => <div className="edition-row" key={row.id}>
      <span>Unused invite · expires {new Date(row.expires_at).toLocaleString()}</span>
      <button className="secondary" onClick={() => remove('invites', row.id)} disabled={busy}>Cancel invite</button>
    </div>)}
    {room?.members.map(row => <div className="edition-row" key={row.learner}>
      <span>{row.label}</span>
      <button className="secondary" onClick={() => remove('members', row.learner)} disabled={busy}>Remove access</button>
    </div>)}
    {error && <p className="error" role="alert">{error}</p>}
  </details>
}

export function JoinClassroom({ refresh }: { refresh: () => Promise<void> }) {
  const [joined, setJoined] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function join(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const values = new FormData(form)
    setBusy(true)
    setError('')
    try {
      const room = await api<{ title: string }>('/workspaces/join', {
        method: 'POST', body: JSON.stringify({
          code: String(values.get('code')).trim(), label: String(values.get('label')).trim(),
        }),
      })
      setJoined(room.title)
      form.reset()
      await refresh()
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  return <details className="join-classroom">
    <summary>Join classroom</summary>
    <form onSubmit={join} className="import-form">
      <label>Name for your course owner<input name="label" maxLength={80} required /></label>
      <label>Invite code<input name="code" autoComplete="off" spellCheck={false} minLength={36} maxLength={36} required /></label>
      <button type="submit" className="secondary" disabled={busy}>Join</button>
    </form>
    {joined && <p role="status">Joined {joined}.</p>}
    {error && <p role="alert">{error}</p>}
  </details>
}

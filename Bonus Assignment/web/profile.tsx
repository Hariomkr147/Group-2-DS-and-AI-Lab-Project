import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ACTIVE_PROFILE, ApiError, api, PROFILE_RESET, request, SAVED_PROFILES } from './api'

type SavedProfile = { id: string; label: string; token: string }
type Device = { id: string; label: string; linked_at: string; current: boolean }
type Link = { code: string; expires_at: string }

export function PracticeSharing({ disabled }: { disabled: boolean }) {
  const [enabled, setEnabled] = useState<boolean>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    api<{ enabled: boolean }>('/me/practice-sharing').then(row => { if (active) setEnabled(row.enabled) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [])

  async function changeSharing(next: boolean) {
    setError('')
    setBusy(true)
    try {
      const saved = await api<{ enabled: boolean }>('/me/practice-sharing', {
        method: 'PUT', body: JSON.stringify({ enabled: next }),
      })
      setEnabled(saved.enabled)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  return <details className="device-links">
    <summary>Practice data sharing {enabled !== undefined && <small className="setting-state">{enabled ? 'On' : 'Off'}</small>}</summary>
    <p>Opt in to let Study Desk include future first answers you complete without a hint in evaluations that improve study recommendations.</p>
    <p>An export uses a generated code in place of your identity. It includes the questions and topics you practised, their order, and which answers were correct. Your mastery is tracked either way. Turning sharing off stops future exports.</p>
    {enabled !== undefined && <button className="secondary" type="button" disabled={disabled || busy} onClick={() => changeSharing(!enabled)}>
      {enabled ? 'Stop sharing practice results' : 'Share future practice results'}
    </button>}
    {enabled !== undefined && <p role="status">{enabled ? 'Practice sharing is on.' : 'Practice sharing is off.'}</p>}
    {error && <p role="alert">{error}</p>}
  </details>
}

function savedProfiles(): SavedProfile[] {
  try {
    const rows: unknown = JSON.parse(localStorage.getItem(SAVED_PROFILES) || '[]')
    return Array.isArray(rows) ? rows.filter(row => typeof row?.id === 'string' && typeof row?.label === 'string' && typeof row?.token === 'string') : []
  } catch { return [] }
}

function openProfile(token: string, label: string) {
  const saved = savedProfiles()
  const current = localStorage.getItem(ACTIVE_PROFILE)
  if (current && !saved.some(row => row.token === current)) {
    saved.push({ id: crypto.randomUUID(), label: 'This browser’s original profile', token: current })
  }
  if (!saved.some(row => row.token === token)) saved.push({ id: crypto.randomUUID(), label, token })
  localStorage.setItem(SAVED_PROFILES, JSON.stringify(saved))
  localStorage.setItem(ACTIVE_PROFILE, token)
  sessionStorage.removeItem(PROFILE_RESET)
  location.reload()
}

export function ProfileDevices({ disabled }: { disabled: boolean }) {
  const [link, setLink] = useState<Link>()
  const [devices, setDevices] = useState<Device[]>([])
  const [devicesLoading, setDevicesLoading] = useState(false)
  const [code, setCode] = useState('')
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const linkField = useRef<HTMLInputElement>(null)
  const [profileReset, setProfileReset] = useState(() => sessionStorage.getItem(PROFILE_RESET) === '1')
  const otherProfiles = savedProfiles().filter(row => row.token !== localStorage.getItem(ACTIVE_PROFILE))

  useEffect(() => {
    if (!link) return
    const expiry = window.setTimeout(() => {
      setLink(undefined)
      setNotice('The code expired. Create a new one to connect a browser.')
    }, Math.max(0, Date.parse(link.expires_at) - Date.now()))
    return () => window.clearTimeout(expiry)
  }, [link])

  async function refreshDevices() {
    if (devicesLoading || busy) return
    setError('')
    setDevicesLoading(true)
    try { setDevices(await api<Device[]>('/me/linked-devices')) }
    catch (err) { setError((err as Error).message) }
    finally {
      setDevicesLoading(false)
      setProfileReset(sessionStorage.getItem(PROFILE_RESET) === '1')
    }
  }

  async function createLink() {
    setError('')
    setNotice('')
    setBusy(true)
    try { setLink(await api<Link>('/me/device-link', { method: 'POST' })) }
    catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const name = label.trim()
    if (!name || !code.trim() || disabled || busy) return
    setError('')
    setBusy(true)
    try {
      const profile = await api<{ token: string }>('/device-link/redeem', {
        method: 'POST', body: JSON.stringify({ code: code.trim(), label: name }),
      })
      openProfile(profile.token, name)
    } catch (err) {
      setError(err instanceof ApiError && err.status === 404
        ? 'This code has expired, was already used, or was replaced. Create a fresh code on the other browser.' : (err as Error).message)
    }
    finally { setBusy(false) }
  }

  async function copyCode() {
    if (!link) return
    try {
      await navigator.clipboard.writeText(link.code)
      setNotice('One-time code copied.')
    } catch {
      linkField.current?.focus()
      linkField.current?.select()
      setNotice('The code is selected. Copy it using your browser’s copy command.')
    }
  }

  async function revoke(device: Device) {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      await request('/me/linked-devices/' + device.id, { method: 'DELETE' })
      setDevices(rows => rows.filter(row => row.id !== device.id))
      setNotice(`Access removed for ${device.label}.`)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  return <details className="device-links" onToggle={event => { if (event.currentTarget.open) void refreshDevices() }}>
    <summary>Study on another browser</summary>
    {profileReset && <p role="status">The previous profile became unavailable. This browser is using a separate profile.</p>}
    <p>Keep your conversations, practice and mastery in sync across browsers you use.</p>
    <div className="device-connect">
      <h3>Send a code from this browser</h3>
      <p>In the other browser, open the same Study Desk, then go to Progress → Study on another browser and enter the code. A code works once and expires after ten minutes.</p>
      <button className="secondary" type="button" disabled={disabled || busy} onClick={createLink}>Create one-time code</button>
      {link && <div className="device-code">
        <label>Link code<input ref={linkField} readOnly value={link.code} onFocus={event => event.currentTarget.select()} /></label>
        <button className="secondary" type="button" onClick={copyCode}>Copy code</button>
        <small>Expires at {new Date(link.expires_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}. Only use this code on a browser you trust.</small>
      </div>}
    </div>
    <form className="device-connect" onSubmit={connect}>
      <h3>Enter a code on this browser</h3>
      <label>Code from another browser<input value={code} onChange={event => setCode(event.target.value)} maxLength={40}
        autoComplete="off" spellCheck={false} required /></label>
      <label>Name this browser<input value={label} onChange={event => setLabel(event.target.value)} maxLength={70}
        placeholder="For example, library laptop" required /></label>
      <button className="secondary" disabled={disabled || busy || !label.trim() || !code.trim()}>Connect this browser</button>
    </form>
    <div className="device-row">
      <h3>Linked browsers</h3>
      <button className="secondary" type="button" disabled={disabled || busy || devicesLoading} onClick={refreshDevices}>Refresh linked browsers</button>
    </div>
    {devicesLoading ? <p role="status">Loading linked browsers…</p> : !devices.length && !error && <p>No other browsers are linked.</p>}
    {devices.map(device => <div className="device-row" key={device.id}>
      <span>{device.label}{device.current && <small> · This browser</small>}</span>
      {!device.current && <button className="secondary" type="button" disabled={disabled || busy || devicesLoading}
        aria-label={'Remove access for ' + device.label} onClick={() => revoke(device)}>Remove access</button>}
    </div>)}
    {otherProfiles.length > 0 && <div className="device-row">
      <label>Other profiles saved here<select value="" disabled={disabled || busy} onChange={event => {
        const profile = otherProfiles.find(row => row.id === event.target.value)
        if (profile) openProfile(profile.token, profile.label)
      }}>
        <option value="">Choose a profile</option>
        {otherProfiles.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}
      </select></label>
    </div>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </details>
}

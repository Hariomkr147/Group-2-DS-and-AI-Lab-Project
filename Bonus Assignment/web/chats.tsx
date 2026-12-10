import { useEffect, useState } from 'react'
import { ChevronDown, MessageSquarePlus } from 'lucide-react'
import { api, type ChatHistory, type SavedChat } from './api'

type ChatControlsProps = {
  packId: string
  activeChat: string
  refreshKey: string
  disabled: boolean
  onNewChat: () => void
  onOpenChat: (chat: SavedChat) => void
}

export function ChatControls({ packId, activeChat, refreshKey, disabled, onNewChat, onOpenChat }: ChatControlsProps) {
  const [expanded, setExpanded] = useState(false)
  const [history, setHistory] = useState<ChatHistory>()
  const [error, setError] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    if (!expanded) return
    const controller = new AbortController()
    setError(false)
    api<ChatHistory>(`/packs/${packId}/chats`, { signal: controller.signal })
      .then(chats => { if (!controller.signal.aborted) setHistory(chats) })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [packId, refreshKey, expanded, reload])

  async function loadMore() {
    if (!history || loadingMore) return
    setLoadingMore(true)
    setError(false)
    try {
      const next = await api<ChatHistory>(`/packs/${packId}/chats?offset=${history.chats.length}`)
      const existing = new Set(history.chats.map(chat => chat.id))
      setHistory({ chats: [...history.chats, ...next.chats.filter(chat => !existing.has(chat.id))], has_more: next.has_more })
    } catch { setError(true) }
    finally { setLoadingMore(false) }
  }

  return <section className="chat-controls" aria-label="Study chats">
    <div className="chat-actions">
      <button className="primary" type="button" disabled={disabled} onClick={onNewChat}>
        <MessageSquarePlus size={16} aria-hidden="true" /> New chat
      </button>
      <button className="secondary" type="button" aria-expanded={expanded} aria-controls="saved-chats"
        onClick={() => setExpanded(value => !value)}>
        Previous chats <ChevronDown size={14} aria-hidden="true" />
      </button>
    </div>
    {expanded && <div className="saved-chats" id="saved-chats">
      {error && <div className="chat-history-error"><span role="alert">Could not load your chats.</span>
        <button className="secondary" type="button" onClick={() => setReload(value => value + 1)}>Try again</button></div>}
      {!history && !error && <p role="status">Loading chats…</p>}
      {history && history.chats.length === 0 && <p>No saved chats yet.</p>}
      {history && history.chats.length > 0 && <ul>
        {history.chats.map(chat => <li key={chat.id}>
          <button type="button" disabled={disabled} aria-current={chat.id === activeChat ? 'true' : undefined}
            onClick={() => { onOpenChat(chat); setExpanded(false) }}>
            <span>{chat.title || 'New chat'}</span>
            <small>{chat.edition} · {new Date(chat.created_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</small>
          </button>
        </li>)}
      </ul>}
      {history?.has_more && <button className="secondary" type="button" disabled={loadingMore} onClick={loadMore}>
        {loadingMore ? 'Loading…' : 'Show older chats'}
      </button>}
    </div>}
  </section>
}

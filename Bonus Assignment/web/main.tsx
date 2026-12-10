import '@fontsource-variable/source-sans-3'
import '@fontsource/stix-two-text/400.css'
import 'katex/dist/katex.min.css'
import './style.css'
import { StrictMode, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { AnimatePresence, motion, MotionConfig, useReducedMotion } from 'motion/react'
import {
  ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUp, BookOpen, ChartNoAxesColumnIncreasing, Check, ChevronDown,
  CircleHelp, FileText, LibraryBig, ListTree, MessageCircle, PanelLeft, PencilLine, Search, Sparkles, X,
} from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import { ApiError, api, request, watchTurnProgress, type Answer, type Citation, type Diagnostic, type EssayReview, type Graded, type Item, type Pack, type Progress, type SafetySupport, type SavedChat, type SavedEdition, type Session, type Source, type Turn } from './api'
import { ChatControls } from './chats'
import { PracticeSharing, ProfileDevices } from './profile'
import notebook from './assets/study-notebook.webp'

const turnStageLabels: Record<string, string> = {
  retrieve: 'Finding sources…',
  retrieve_reading_step: 'Checking the relevant reading…',
  classify: 'Checking how the question fits this syllabus…',
  classify_projected: 'Checking the syllabus part of your question…',
  retrieve_table: 'Finding the table entry…',
  retrieve_expanded: 'Searching for more evidence…',
  classify_expanded: 'Checking the additional sources…',
  generate: 'Drafting an explanation…',
  table_hint: 'Preparing a table hint…',
  reviewed_reading_hint: 'Preparing a checked reading hint…',
  check_arithmetic: 'Checking arithmetic…',
  verify: 'Verifying the explanation and citations…',
}

const pendingTurnPrefix = 'study-desk-pending:'
const reconnectMessage = 'Reconnecting to your last question…'
const maxAutomaticRetryDelay = 60_000

function TutorStatus({ text }: { text: string }) {
  const reduceMotion = useReducedMotion()
  return <div className="working" aria-hidden="true">
    <span className="status-pulse" />
    <motion.span key={text} initial={reduceMotion ? false : { opacity: 0, y: 3 }} animate={{ opacity: 1, y: 0 }}
      transition={{ duration: .16 }}>{text}</motion.span>
  </div>
}

function clearPendingTurn(session: string, requestId: string) {
  const key = pendingTurnPrefix + session
  if (sessionStorage.getItem(key) === requestId) sessionStorage.removeItem(key)
}

function formatRetryTime(deadline: number) {
  const date = new Date(deadline)
  const dateStyle = date.toDateString() === new Date().toDateString() ? undefined : 'medium'
  return date.toLocaleString(undefined, { dateStyle, timeStyle: 'medium' })
}

function Rich({ children }: { children: string }) {
  return <Markdown remarkPlugins={[remarkMath, remarkGfm]} rehypePlugins={[rehypeKatex]} allowedElements={[
    'p', 'ul', 'ol', 'li', 'strong', 'em', 'code', 'pre', 'blockquote', 'span', 'math', 'semantics',
    'mrow', 'mi', 'mo', 'mn', 'msup', 'msub', 'mfrac', 'mtext', 'annotation', 'mspace', 'msqrt',
    'msubsup', 'munderover', 'mover', 'munder', 'mtable', 'mtr', 'mtd', 'svg', 'path', 'h2', 'h3',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
  ]} components={{
    table: ({ node: _node, ...props }) => (
      <div className="table-scroll" role="region" aria-label="Scrollable table" tabIndex={0}><table {...props} /></div>
    ),
    span: ({ node: _node, className, ...props }) => (
      <span className={className} {...props} tabIndex={className === 'katex-display' ? 0 : undefined} />
    ),
  }} unwrapDisallowed>{children}</Markdown>
}

function SupportResources({ text, kind }: { text: string; kind?: SafetySupport['safety_kind'] }) {
  return <div className="support-resources" role="alert">
    <p>{text}</p>
    {kind === 'self_harm' && <p>If you’re in India, call Tele-MANAS at <a href="tel:+9114416?oai_link_source=model_response_hotline">14416</a> for mental health support.</p>}
  </div>
}

function RetryAnswer({ retryAt, automaticRetryAt, recheck, disabled, retrying, scheduled, onSchedule, onRetry }: {
  retryAt?: string; automaticRetryAt?: string; recheck?: boolean; disabled: boolean; retrying?: boolean; scheduled: boolean;
  onSchedule: (scheduled: boolean) => void; onRetry: (button: HTMLButtonElement) => void;
}) {
  const [now, setNow] = useState(Date.now)
  const control = useRef<HTMLButtonElement>(null)
  const eligible = retryAt ? Date.parse(retryAt) : 0
  const deadline = scheduled && automaticRetryAt ? Math.max(eligible, Date.parse(automaticRetryAt)) : eligible

  useEffect(() => {
    if (!deadline) return
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, deadline - Date.now()) + 10)
    return () => window.clearTimeout(timer)
  }, [deadline])

  const waiting = deadline > now
  useEffect(() => {
    if (scheduled && !waiting && !disabled && control.current) onRetry(control.current)
  }, [scheduled, waiting, disabled, onRetry])

  const blocked = retrying || (disabled && !scheduled)
  return <div className="retry-actions">
    <button ref={control} className="secondary" type="button" aria-disabled={blocked || undefined} onClick={event => {
      if (blocked) return
      if (scheduled || waiting) onSchedule(!scheduled)
      else onRetry(event.currentTarget)
    }}>{retrying ? 'Retrying answer' : scheduled ? 'Cancel scheduled retry' : waiting ? 'Retry when available'
      : recheck ? 'Recheck with latest tutor' : 'Retry answer'}</button>
    {waiting && <span className="edition">{scheduled ? 'Automatic retry after ' : 'Available after '}{formatRetryTime(deadline)}.</span>}
  </div>
}

function OriginalPdfPage({ citation }: { citation: Citation }) {
  const [open, setOpen] = useState(false)
  const [preview, setPreview] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    let url = ''
    request('/citations/' + citation.id + '/page', { signal: controller.signal })
      .then(response => response.blob())
      .then(blob => {
        if (controller.signal.aborted) return
        url = URL.createObjectURL(blob)
        setPreview(url)
      })
      .catch(problem => { if (!controller.signal.aborted) setError((problem as Error).message) })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [citation.id, open])
  return <div className="original-pdf-page">
    <button type="button" className="secondary" aria-expanded={open} onClick={() => {
      setPreview('')
      setError('')
      setOpen(value => !value)
    }}>{open ? 'Hide original PDF page' : 'View original PDF page'}</button>
    {open && (error ? <p role="alert">{error}</p>
      : preview ? <img src={preview} alt={'Original PDF, ' + citation.locator} />
        : <p role="status">Opening the original page…</p>)}
  </div>
}

function Desk() {
  const reduceMotion = useReducedMotion()
  const [packs, setPacks] = useState<Pack[]>([])
  const [libraryStatus, setLibraryStatus] = useState<'loading' | 'loaded' | 'error'>('loading')
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('pack') ?? '')
  const [packQuery, setPackQuery] = useState('')
  const [session, setSession] = useState('')
  const [chatSelection, setChatSelection] = useState<Pick<SavedChat, 'id' | 'version' | 'edition' | 'language' | 'readings'>>()
  const [current, setCurrent] = useState<Session>()
  const [turns, setTurns] = useState<Turn[]>([])
  const [scheduledRetry, setScheduledRetry] = useState<string>()
  const [mode, setMode] = useState<'ask' | 'practice'>('ask')
  const [view, setView] = useState<'desk' | 'progress'>('desk')
  const [progress, setProgress] = useState<Progress[]>([])
  const [progressStatus, setProgressStatus] = useState<'loading' | 'loaded' | 'error'>('loading')
  const [item, setItem] = useState<Item>()
  const [choice, setChoice] = useState<number>()
  const [numericAnswer, setNumericAnswer] = useState('')
  const [essayDraft, setEssayDraft] = useState('')
  const [practiceSupport, setPracticeSupport] = useState<{ item: string; reply: SafetySupport }>()
  const [revising, setRevising] = useState(false)
  const [grade, setGrade] = useState<Graded>()
  const [askQuestion, setAskQuestion] = useState('')
  const [practiceDraft, setPracticeDraft] = useState<{ item: string; text: string }>()
  const [hint, setHint] = useState<{ item: string; text: string }>()
  const [topic, setTopic] = useState('')
  const [busy, setBusy] = useState(false)
  const [reconnecting, setReconnecting] = useState(false)
  const [historyVersion, setHistoryVersion] = useState(0)
  const [editionHistory, setEditionHistory] = useState<{ pack: string; entries: SavedEdition[] }>()
  const [selectedVersion, setSelectedVersion] = useState('')
  const [error, setError] = useState('')
  const [sessionLoadError, setSessionLoadError] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const [mobileOutline, setMobileOutline] = useState(false)
  const [focusCitation, setFocusCitation] = useState<Citation>()
  const [sourceExpanded, setSourceExpanded] = useState(false)
  const [source, setSource] = useState<Source>()
  const [sourceError, setSourceError] = useState('')
  const outlineToggle = useRef<HTMLButtonElement>(null)
  const packFilter = useRef<HTMLInputElement>(null)
  const sourceButton = useRef<HTMLElement | null>(null)
  const sourceReturnScroll = useRef(0)
  const sourceClose = useRef<HTMLButtonElement>(null)
  const studyScroll = useRef<HTMLDivElement>(null)
  const threadEnd = useRef<HTMLDivElement>(null)
  const draft = useRef<HTMLTextAreaElement>(null)
  const submitAnswer = useRef<HTMLButtonElement>(null)
  const practiceFeedback = useRef<HTMLHeadingElement>(null)
  const focusPracticeFeedback = useRef(false)
  const retryInFlight = useRef(false)
  const retryTurn = useRef<{ signature: string; request: string } | undefined>(undefined)
  const pack = packs.find(entry => entry.id === selected)
  const saved = editionHistory?.pack === pack?.id
    ? editionHistory?.entries.filter(entry => entry.version !== pack?.active) ?? [] : []
  const earlier = saved.find(entry => entry.version === selectedVersion)
  const displayedEdition = chatSelection ?? earlier ?? pack
  const outlineOnly = displayedEdition?.readings === 0
  const pending = turns.some(turn => !turn.result || turn.retrying)
  const composerLocked = busy || !session
  const lastTurn = turns.at(-1)
  const latestReply = lastTurn?.result ? lastTurn : undefined
  const outline = current?.outline ?? pack?.outline ?? []
  const currentTopic = outline.find(entry => entry.id === topic)
  const topicIds = new Set([topic])
  for (const entry of outline) {
    if (entry.parent && topicIds.has(entry.parent)) topicIds.add(entry.id)
  }
  const items = current?.items.filter(entry => !topic || topicIds.has(entry.skill)) ?? []
  let practiceParent = currentTopic?.parent
  if (practiceParent && !items.length) {
    const branchesWithPractice = new Set(current?.items.map(entry => entry.skill))
    for (let index = outline.length - 1; index >= 0; index -= 1) {
      const entry = outline[index]
      if (entry.parent && branchesWithPractice.has(entry.id)) branchesWithPractice.add(entry.parent)
    }
    while (practiceParent && !branchesWithPractice.has(practiceParent)) {
      practiceParent = outline.find(entry => entry.id === practiceParent)?.parent
    }
  }
  const diagnosticState = current?.diagnostic
  const recommendation = current?.recommendation
  const diagnosticNext = diagnosticState?.status === 'active' && !topic
    ? diagnosticState.item_ids.map(id => items.find(entry => entry.id === id && !entry.completed)).find(Boolean) : undefined
  const recommendedItem = items.find(entry => entry.id === recommendation?.item && !entry.completed)
  const unfoldedItem = items.find(entry => entry.id === item?.id) ?? diagnosticNext ?? recommendedItem ?? items.find(entry => !entry.completed) ?? items[0]
  const written = revising ? null : unfoldedItem?.saved_essay
  const practiceItemId = mode === 'practice' ? unfoldedItem?.id : undefined
  const question = practiceItemId ? (practiceDraft?.item === practiceItemId ? practiceDraft.text : '') : askQuestion
  const activeHint = hint?.item === practiceItemId ? hint?.text : undefined
  const unanswered = items.filter(entry => !entry.completed).length
  const itemTopic = outline.find(entry => entry.id === unfoldedItem?.skill)
  const missingAnswer = unfoldedItem?.essay ? !essayDraft.trim() : unfoldedItem?.numeric ? !numericAnswer.trim() : choice === undefined
  const matchingPacks = packs.filter(entry => entry.active &&
    entry.title.toLowerCase().includes(packQuery.trim().toLowerCase()))

  useEffect(() => {
    if (!mobileOutline) return
    packFilter.current?.focus({ preventScroll: true })
    const desktop = window.matchMedia('(min-width: 701px)')
    function resize(event: MediaQueryListEvent) {
      if (event.matches) setMobileOutline(false)
    }
    desktop.addEventListener('change', resize)
    return () => desktop.removeEventListener('change', resize)
  }, [mobileOutline])

  function closeOutline() {
    setMobileOutline(false)
    outlineToggle.current?.focus()
  }

  function choosePack(id: string) {
    if (busy || pending) return
    setSelected(id)
    setChatSelection(undefined)
    setSelectedVersion('')
    setPackQuery('')
    setAskQuestion('')
    setMode('ask')
    setView('desk')
    if (mobileOutline) closeOutline()
  }

  function openChat(chat: Pick<SavedChat, 'id' | 'version' | 'edition' | 'language' | 'readings'>) {
    setChatSelection(chat)
    setSelectedVersion(chat.version === pack?.active ? '' : chat.version)
    setMode('ask')
    setAskQuestion('')
    setError('')
  }

  async function startChat() {
    if (!pack?.active || busy || pending) return
    setBusy(true)
    setError('')
    try {
      const chat = await api<{ id: string; version: string }>('/sessions', {
        method: 'POST', body: JSON.stringify({ pack: pack.id }),
      })
      openChat({ ...chat, edition: pack.edition, language: pack.language, readings: pack.readings })
      setAnnouncement('New chat started.')
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  function browseLibrary() {
    if (busy || pending) return
    choosePack('')
    const url = new URL(location.href)
    url.searchParams.delete('pack')
    url.searchParams.delete('topic')
    history.replaceState({}, '', url)
  }

  function rememberTopic(packId: string, edition: string, id: string) {
    localStorage.setItem('study-desk-topic:' + packId + ':' + edition, id)
    const url = new URL(location.href)
    url.searchParams.set('pack', packId)
    if (id) url.searchParams.set('topic', id)
    else url.searchParams.delete('topic')
    history.replaceState({}, '', url)
  }

  async function refresh() {
    setLibraryStatus('loading')
    try {
      const data = await api<Pack[]>('/packs')
      setPacks(data)
      setLibraryStatus('loaded')
      setSelected(value => data.some(entry => entry.id === value && entry.active) ? value : '')
    } catch { setLibraryStatus('error') }
  }

  useEffect(() => { void refresh() }, [])

  useEffect(() => {
    if (!pack?.active) return
    const activePack = pack.id
    let alive = true
    api<SavedEdition[]>('/packs/' + activePack + '/saved-editions')
      .then(entries => { if (alive) setEditionHistory({ pack: activePack, entries }) })
      .catch(err => { if (alive) setError(err.message) })
    return () => { alive = false }
  }, [pack?.id, pack?.active, historyVersion])

  useEffect(() => {
    setBusy(Boolean(pack?.active))
    setReconnecting(false)
    setCurrent(undefined)
    setTurns([])
    setScheduledRetry(undefined)
    setAnnouncement('')
    setSession('')
    setSessionLoadError('')
    setTopic('')
    setItem(undefined)
    setChoice(undefined)
    setNumericAnswer('')
    setEssayDraft('')
    setPracticeSupport(undefined)
    setPracticeDraft(undefined)
    setHint(undefined)
    setRevising(false)
    setGrade(undefined)
    setFocusCitation(undefined)
    if (!pack?.active) return
    const activePack = pack.id
    const edition = chatSelection?.version ?? earlier?.version ?? pack.active
    const cacheKey = 'study-desk-session:' + activePack + ':' + edition
    let alive = true
    let opened = false
    async function load() {
      let id = chatSelection?.id ?? localStorage.getItem(cacheKey) ?? earlier?.session
      let state: Session | undefined
      if (id) {
        const path = '/sessions/' + id
        try {
          state = await api<Session>(path).catch(error => {
            if (error instanceof TypeError || (error instanceof ApiError && error.status >= 500)) {
              return api<Session>(path)
            }
            throw error
          })
        } catch (error) {
          if (chatSelection || !(error instanceof ApiError) || error.status !== 404) throw error
        }
      }
      if (state && state.version !== edition) state = undefined
      if (chatSelection && !state) throw new Error('This chat is no longer available for this edition.')
      if (earlier && !state) throw new Error('This saved edition is unavailable. Choose the current edition to continue.')
      if (!state) {
        const created = await api<{ id: string }>('/sessions', { method: 'POST', body: JSON.stringify({ pack: activePack, resume: true }) })
        id = created.id
        state = await api<Session>('/sessions/' + id)
      }
      if (!alive) return
      localStorage.setItem(cacheKey, id!)
      const url = new URL(location.href)
      const linked = url.searchParams.get('pack') === activePack ? url.searchParams.get('topic') : null
      const remembered = localStorage.getItem('study-desk-topic:' + activePack + ':' + state.version)
      const desired = linked ?? remembered ?? ''
      const nextTopic = state.outline.some(entry => entry.id === desired) ? desired : ''
      rememberTopic(activePack, state.version, nextTopic)
      setTopic(nextTopic)
      setSession(id!)
      setCurrent(state)
      setTurns(state.messages)
      opened = true
      const sessionId = id!
      const requestId = sessionStorage.getItem(pendingTurnPrefix + sessionId)
      if (!requestId) return
      setReconnecting(true)
      setAnnouncement(reconnectMessage)
      const path = '/sessions/' + sessionId + '/messages/' + requestId
      let unavailable = false
      for (let polls = 0; polls < 185 && alive; polls++) {
        let reply: Answer | undefined
        try {
          reply = await api<Answer>(path)
        } catch (err) {
          if (!(err instanceof ApiError) || err.status !== 404) throw err
          if (polls >= 3) { unavailable = true; break }
        }
        if (reply?.status === 'retryable') { unavailable = true; break }
        if (reply && reply.status !== 'pending') {
          const recovered = await api<Session>('/sessions/' + sessionId)
          if (!alive) return
          if (!recovered.messages.some(turn => turn.request === requestId)) { unavailable = true; break }
          clearPendingTurn(sessionId, requestId)
          setCurrent(recovered)
          setTurns(recovered.messages)
          setAnnouncement('Reply ready. Use Read latest reply to review it.')
          return
        }
        await new Promise(resolve => window.setTimeout(resolve, 1000))
      }
      if (alive) {
        setAnnouncement('')
        if (unavailable) {
          clearPendingTurn(sessionId, requestId)
          setError('The last reply could not be recovered. Send the question again to retry.')
        } else {
          setError('The tutor is still working on the last reply. Reload to reconnect.')
        }
      }
    }
    load().catch(err => {
      if (!alive) return
      setAnnouncement('')
      if (opened) setError(err.message)
      else setSessionLoadError(err.message || 'The study session could not be loaded.')
    }).finally(() => { if (alive) { setReconnecting(false); setBusy(false) } })
    return () => { alive = false }
  }, [pack?.id, pack?.active, chatSelection?.id, chatSelection ? undefined : earlier?.session, historyVersion])

  useEffect(() => {
    if (!focusCitation) return
    let alive = true
    setSource(undefined)
    setSourceExpanded(false)
    setSourceError('')
    sourceClose.current?.focus()
    api<Source>('/citations/' + focusCitation.id).then(data => { if (alive) setSource(data) })
      .catch(err => { if (alive) setSourceError(err.message) })
    function escape(event: KeyboardEvent) {
      if (event.key === 'Escape' && !event.defaultPrevented) closeSource()
    }
    document.addEventListener('keydown', escape)
    return () => { alive = false; document.removeEventListener('keydown', escape) }
  }, [focusCitation])

  useEffect(() => { if (turns.length) threadEnd.current?.scrollIntoView({ block: 'nearest' }) }, [turns])
  useLayoutEffect(() => {
    if (focusPracticeFeedback.current && practiceFeedback.current) {
      focusPracticeFeedback.current = false
      practiceFeedback.current.focus()
    }
  }, [grade, written])

  useLayoutEffect(() => {
    if (mode === 'practice' && view === 'desk' && studyScroll.current) studyScroll.current.scrollTop = 0
  }, [mode, view, topic])

  useEffect(() => {
    if (!sourceExpanded) return
    const mobile = window.matchMedia('(max-width: 700px)')
    function shrink(event: MediaQueryListEvent) {
      if (!event.matches) {
        setSourceExpanded(false)
        sourceClose.current?.focus({ preventScroll: true })
      }
    }
    mobile.addEventListener('change', shrink)
    return () => mobile.removeEventListener('change', shrink)
  }, [sourceExpanded])

  function closeSource() {
    setFocusCitation(undefined)
    setSourceExpanded(false)
    requestAnimationFrame(() => {
      if (studyScroll.current) studyScroll.current.scrollTop = sourceReturnScroll.current
      const trigger = sourceButton.current
      const returnTarget = trigger?.isConnected ? trigger : draft.current
      returnTarget?.focus({ preventScroll: true })
    })
  }

  function keepFocusInReader(event: ReactKeyboardEvent<HTMLElement>) {
    if (!sourceExpanded || event.key !== 'Tab') return
    const elements = [...event.currentTarget.querySelectorAll<HTMLElement>('button:not([disabled]),a[href],[tabindex="0"]')]
      .filter(element => element.getClientRects().length > 0)
    const first = elements[0]
    const last = elements.at(-1)
    const boundary = event.shiftKey ? first : last
    if (boundary === document.activeElement) {
      event.preventDefault()
      const next = event.shiftKey ? last : first
      next?.focus()
    }
  }

  function selectTopic(id: string, selectedItem?: Item) {
    if (busy || pending) return
    setTopic(id)
    if (pack && current) rememberTopic(pack.id, current.version, id)
    setItem(selectedItem)
    setChoice(undefined)
    setNumericAnswer('')
    setEssayDraft('')
    setPracticeDraft(undefined)
    setHint(undefined)
    setRevising(false)
    setGrade(undefined)
    if (mobileOutline) closeOutline()
  }

  async function setDiagnostic(action: 'start' | 'skip') {
    if (!session || busy || pending) return
    setBusy(true)
    setError('')
    try {
      const next = await api<Diagnostic>('/sessions/' + session + '/diagnostic',
        { method: 'POST', body: JSON.stringify({ action }) })
      setCurrent(previous => previous && { ...previous, diagnostic: next })
      if (action === 'start' && next.status === 'active') {
        selectTopic('')
        setMode('practice')
        setView('desk')
      }
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function send(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (composerLocked || !text || pending) return
    const reviewing = mode === 'practice' && (grade || written)
    const context = !reviewing && practiceItemId ? unfoldedItem : undefined
    const input = { text, topic: practiceItemId ? unfoldedItem?.skill : currentTopic?.id,
      mode: context ? 'practice' : reviewing ? 'review' : 'ask',
      item: mode === 'practice' ? unfoldedItem?.id : null }
    const signature = JSON.stringify([session, input])
    const requestId = retryTurn.current?.signature === signature ? retryTurn.current.request : crypto.randomUUID()
    retryTurn.current = { signature, request: requestId }
    const path = '/sessions/' + session + '/messages'
    const payload = { request: requestId, ...input }
    sessionStorage.setItem(pendingTurnPrefix + session, requestId)
    const post = () => api<Answer>(path, { method: 'POST', body: JSON.stringify(payload) })
    updateQuestion('')
    setError('')
    setTurns(list => [...list, { request: requestId, question: text }])
    try {
      const reply = await finishTurn(path + '/' + requestId, requestId, post)
      if (context && ['answered', 'partial', 'reviewed_hint'].includes(reply.status)) markAssisted(context.id)
      clearPendingTurn(session, requestId)
      retryTurn.current = undefined
    } catch (err) {
      setTurns(list => list.filter(turn => turn.request !== requestId))
      if (practiceItemId) setPracticeDraft(value => value?.item === practiceItemId ? { item: practiceItemId, text: value.text || text } : value)
      else setAskQuestion(value => value || text)
      setAnnouncement('')
      setError((err as Error).message)
    }
  }

  function updateQuestion(text: string) {
    if (practiceItemId) setPracticeDraft({ item: practiceItemId, text })
    else setAskQuestion(text)
  }

  function markAssisted(itemId: string) {
    setCurrent(value => value && { ...value, items: value.items.map(entry => entry.id === itemId ? { ...entry, assisted: true } : entry) })
  }

  async function showHint() {
    if (!practiceItemId || !session || busy || pending || activeHint) return
    setError('')
    setBusy(true)
    try {
      const { hint: text } = await api<{ hint: string }>(`/sessions/${session}/items/${practiceItemId}/hint`, { method: 'POST' })
      setHint({ item: practiceItemId, text })
      markAssisted(practiceItemId)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function finishTurn(path: string, requestId: string, post: () => Promise<Answer>, after?: string, control?: HTMLButtonElement) {
    const progressStream = new AbortController()
    setAnnouncement(turnStageLabels.retrieve)
    try {
      const requested = post()
      const progressPath = path + '/progress' + (after ? '?after=' + encodeURIComponent(after) : '')
      void watchTurnProgress(progressPath, progressStream.signal, stage => {
        if (!Object.hasOwn(turnStageLabels, stage)) return
        setTurns(list => list.map(turn => turn.request === requestId ? { ...turn, stage } : turn))
        setAnnouncement(turnStageLabels[stage])
      }).catch(() => undefined)
      let answer = await requested
      for (let polls = 0; answer.status === 'pending' && polls < 120; polls++) {
        await new Promise(resolve => window.setTimeout(resolve, 1000))
        answer = await api<Answer>(path)
        if (answer.status === 'retryable') answer = await post()
      }
      if (answer.status === 'pending') throw new Error('The answer is still being prepared. Retry to reconnect.')
      if (!answer.retry_token && control === document.activeElement) {
        document.getElementById('reply-' + requestId)?.focus({ preventScroll: true })
      }
      setTurns(list => list.map(turn => turn.request === requestId ? { ...turn, result: answer, retrying: false } : turn))
      if (answer.retry_at || answer.automatic_retry_at) {
        const available = answer.retry_at ? Date.parse(answer.retry_at) : 0
        const scheduled = answer.automatic_retry_at ? Date.parse(answer.automatic_retry_at) : available
        if (!after && answer.retry_token && Number.isFinite(scheduled) && scheduled <= Date.now() + maxAutomaticRetryDelay) {
          setScheduledRetry(requestId)
          setAnnouncement('The tutor will retry automatically after ' + formatRetryTime(scheduled) + '.')
        } else {
          setAnnouncement(available > Date.now() ? 'The tutor is busy. You can retry after ' + formatRetryTime(available) + '.'
            : 'The tutor is busy. Use Retry answer to try again.')
        }
      } else {
        setAnnouncement(after ? 'Reply updated.' : 'Reply ready. Use Read latest reply to review it.')
      }
      return answer
    } finally { progressStream.abort() }
  }

  async function retryReply(turn: Turn, control: HTMLButtonElement) {
    const token = turn.result?.retry_token
    if (!session || !token || busy || pending || retryInFlight.current) return
    retryInFlight.current = true
    const path = '/sessions/' + session + '/messages/' + turn.request
    setError('')
    sessionStorage.setItem(pendingTurnPrefix + session, turn.request)
    if (scheduledRetry === turn.request) setScheduledRetry(undefined)
    setTurns(list => list.map(row => row.request === turn.request ? { ...row, retrying: true, stage: undefined } : row))
    try {
      await finishTurn(path, turn.request,
        () => api<Answer>(path + '/retry', { method: 'POST', body: JSON.stringify({ token }) }), token, control)
      clearPendingTurn(session, turn.request)
    } catch (err) {
      setTurns(list => list.map(row => row.request === turn.request ? turn : row))
      setAnnouncement('')
      setError((err as Error).message)
    } finally { retryInFlight.current = false }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!unfoldedItem || !session || busy || pending || missingAnswer || written) return
    setError('')
    setBusy(true)
    setAnnouncement('Checking your answer…')
    try {
      if (unfoldedItem.essay) {
        const response = essayDraft.trim()
        const feedback = await api<EssayReview | SafetySupport>('/sessions/' + session + '/essay-attempts', { method: 'POST', body: JSON.stringify({
          request: crypto.randomUUID(), item: unfoldedItem.id, text: response,
        }) })
        if ('safety_kind' in feedback) {
          setPracticeSupport({ item: unfoldedItem.id, reply: feedback })
          setAnnouncement('')
          return
        }
        setPracticeSupport(undefined)
        focusPracticeFeedback.current = document.activeElement === submitAnswer.current
        setAnnouncement(focusPracticeFeedback.current ? '' : 'Written practice feedback ready.')
        setItem(unfoldedItem)
        setRevising(false)
        setCurrent(value => value && { ...value, items: value.items.map(entry =>
          entry.id === unfoldedItem.id ? { ...entry, completed: true, saved_essay: { response, feedback } } : entry) })
        return
      }
      const result = await api<Graded>('/sessions/' + session + '/attempts', { method: 'POST', body: JSON.stringify({
        request: crypto.randomUUID(), item: unfoldedItem.id,
        ...(unfoldedItem.numeric ? { value: numericAnswer.trim() } : { choice }),
      }) })
      focusPracticeFeedback.current = document.activeElement === submitAnswer.current
      setAnnouncement(focusPracticeFeedback.current ? '' : result.correct ? 'Correct.' : 'Review the explanation.')
      setItem(unfoldedItem)
      setGrade(result)
      setCurrent(value => value && { ...value, items: value.items.map(entry =>
        entry.id === unfoldedItem.id ? { ...entry, completed: true } : entry) })
      await api<Session>('/sessions/' + session).then(setCurrent).catch(() => undefined)
    } catch (err) { setAnnouncement(''); setError((err as Error).message) }
    finally { setBusy(false) }
  }

  function nextItem() {
    if (!unfoldedItem) return
    const after = items.slice(items.indexOf(unfoldedItem) + 1)
    setItem(diagnosticNext ?? recommendedItem ?? after.find(entry => !entry.completed)
      ?? items.find(entry => !entry.completed) ?? after[0] ?? items[0])
    setChoice(undefined)
    setNumericAnswer('')
    setEssayDraft('')
    setPracticeDraft(undefined)
    setHint(undefined)
    setRevising(false)
    setGrade(undefined)
  }

  async function showProgress() {
    setMobileOutline(false)
    setView('progress')
    setProgressStatus('loading')
    try {
      setProgress(await api<Progress[]>('/me/progress'))
      setProgressStatus('loaded')
    } catch (err) {
      setProgressStatus('error')
      setError((err as Error).message)
    }
  }

  async function eraseHistory() {
    if (!window.confirm('Permanently erase this profile’s conversations, answers, and practice progress?')) return
    setError('')
    setBusy(true)
    try {
      await request('/me/study-history', { method: 'DELETE' })
      for (const key of Object.keys(localStorage)) {
        if (key.startsWith('study-desk-session:')) localStorage.removeItem(key)
      }
      for (const key of Object.keys(sessionStorage)) {
        if (key.startsWith(pendingTurnPrefix)) sessionStorage.removeItem(key)
      }
      setProgress([])
      setAskQuestion('')
      setEditionHistory(undefined)
      setSelectedVersion('')
      setChatSelection(undefined)
      setHistoryVersion(version => version + 1)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function original() {
    if (!focusCitation || !source) return
    try {
      const file = await request('/citations/' + focusCitation.id + '/original')
      const url = URL.createObjectURL(await file.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = source.filename
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (err) { setSourceError((err as Error).message) }
  }

  function citationButton(citation: Citation, key: string, number?: number) {
    const open = citation.id === focusCitation?.id
    return <button key={key} className="cite" aria-label={'Read ' + citation.title + ', ' + citation.locator}
      aria-expanded={open} aria-controls={open ? 'source-reader' : undefined}
      onClick={event => {
        sourceButton.current = event.currentTarget
        sourceReturnScroll.current = studyScroll.current?.scrollTop ?? 0
        setFocusCitation(citation)
      }}>
      {number ? <span>{number}</span> : <FileText size={14} />} {citation.locator}
    </button>
  }

  async function reportAnswer(event: FormEvent<HTMLFormElement>, turn: Turn) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setError('')
    try {
      const saved = await api<{ reported: string }>('/sessions/' + session + '/messages/' + turn.request + '/feedback', {
        method: 'PUT', body: JSON.stringify({ reason: form.get('reason'), detail: form.get('detail') }),
      })
      setTurns(list => list.map(row => row.request === turn.request ? { ...row, reported: saved.reported } : row))
    } catch (err) { setError((err as Error).message) }
  }

  const examplePrompts = currentTopic
    ? [`Can you explain ${currentTopic.title}?`, `Give me an example for ${currentTopic.title}.`]
    : pack?.title.includes('UPSC')
      ? ['How does parliamentary accountability work?', 'What is the role of the Rajya Sabha in a Money Bill?']
      : pack?.title === 'IITM BS · Statistics'
        ? ['Why does one unusually high income change the mean?', 'How do I interpret conditional probability?']
        : (outline.filter(entry => !entry.parent).slice(0, 2).map(entry => `How should I get started with ${entry.title}?`))

  return <MotionConfig reducedMotion="user"><div className="shell" onKeyDown={event => {
    if (mobileOutline && event.key === 'Escape') {
      event.preventDefault()
      closeOutline()
    }
  }}>
    <a className="skip" href="#study" inert={sourceExpanded || mobileOutline}>Skip to study desk</a>
    <header className="top" inert={sourceExpanded && !!focusCitation}>
      <button ref={outlineToggle} className="icon mobile-toggle" aria-label="Toggle course outline" aria-expanded={mobileOutline} aria-controls="course-outline"
        onClick={() => mobileOutline ? closeOutline() : setMobileOutline(true)}>{mobileOutline ? <X size={20} /> : <PanelLeft size={20} />}</button>
      <button className="brand" aria-label="Study Desk" inert={mobileOutline} disabled={busy || pending}
        onClick={browseLibrary}><span className="mark"><BookOpen size={20} /></span><span className="brand-name">Study Desk</span></button>
      <nav aria-label="Study navigation" inert={mobileOutline}>
        <button aria-current={view === 'desk' ? 'page' : undefined} onClick={() => setView('desk')}><BookOpen size={16} /> <span>Study</span></button>
        <button aria-current={view === 'progress' ? 'page' : undefined} onClick={showProgress}><ChartNoAxesColumnIncreasing size={17} /> <span>Progress</span></button>
      </nav>
    </header>
    <div className={'workbench' + (focusCitation && view === 'desk' ? ' reading' : '')}>
      {mobileOutline && <div className="outline-backdrop" aria-hidden="true" onClick={closeOutline} />}
      <aside id="course-outline" className={'outline' + (mobileOutline ? ' expanded' : '')} aria-label="Course outline" inert={sourceExpanded && !!focusCitation}>
        <div className="outline-heading">
          <label className="pack-label" htmlFor="packs"><LibraryBig size={16} /> Study pack</label>
          {pack && <button className="library-link" type="button" onClick={browseLibrary} disabled={busy || pending}>Browse <ArrowRight size={13} /></button>}
        </div>
        <label className="pack-filter"><Search size={16} aria-hidden="true" /><span className="sr-only">Find a study pack</span>
          <input ref={packFilter} type="search" value={packQuery} placeholder="Find a study pack" onChange={event => setPackQuery(event.target.value)} />
        </label>
        <div className="pack-select"><select id="packs" value={selected} disabled={busy || pending} onChange={event => choosePack(event.target.value)}>
          <option value="" disabled>Select a syllabus</option>
          {pack && !matchingPacks.some(entry => entry.id === pack.id) && <option value={pack.id}>{pack.title}</option>}
          {matchingPacks.map(pack => <option key={pack.id} value={pack.id}>{pack.title}</option>)}
        </select><ChevronDown size={15} /></div>
        {packQuery.trim() && matchingPacks.length === 0 && <p className="edition" role="status">No study packs match.</p>}
        {pack && saved.length > 0 && <>
          <label className="pack-label" htmlFor="study-edition">Study edition</label>
          <div className="pack-select"><select id="study-edition" value={earlier?.version ?? ''} disabled={busy || pending}
            onChange={event => { setChatSelection(undefined); setSelectedVersion(event.target.value); setView('desk'); if (mobileOutline) closeOutline() }}>
            <option value="">Current edition · {pack.edition}</option>
            {saved.map(entry => <option key={entry.version} value={entry.version}>{entry.edition}</option>)}
          </select><ChevronDown size={15} /></div>
        </>}
        {displayedEdition && <div className="edition">{displayedEdition.edition} <span>·</span> {displayedEdition.language}</div>}
        <div className="outline-rule" />
        <div className="pack-label"><ListTree size={16} /> Course outline</div>
        <div className="lessons">
          {outline.length > 0 && <button aria-current={!topic ? 'true' : undefined} disabled={busy || pending} onClick={() => selectTopic('')}>All topics</button>}
          {outline.map(entry => <button title={entry.title} className={entry.parent ? 'child' : ''} aria-current={entry.id === topic ? 'true' : undefined}
            key={entry.id} disabled={busy || pending} onClick={() => selectTopic(entry.id)}>{entry.title}</button>)}
          {!outline.length && <p>{pack ? 'Published topics appear here.' : 'Choose a study pack to see its topics.'}</p>}
        </div>
      </aside>
      <main id="study" tabIndex={-1} className="main" inert={(sourceExpanded && !!focusCitation) || mobileOutline}>
        <div className="sr-only" role="status" aria-live="polite" aria-atomic="true" id="study-status">{announcement}</div>
        {error && <div className="error" role="alert">{error}<button className="icon" aria-label="Dismiss error" onClick={() => setError('')}><X size={15} /></button></div>}
        {pack && sessionLoadError && <div className="error" role="alert">
          {sessionLoadError}<button className="secondary" onClick={() => {
            setSessionLoadError('')
            setHistoryVersion(version => version + 1)
          }}>Reload study session</button>
        </div>}
        {view === 'progress' && <section className="progress-panel">
          <div className="progress-heading"><span className="feature-icon"><ChartNoAxesColumnIncreasing size={22} /></span><h1>Your practice</h1></div>
          <p className="progress-guide">Mastery estimates how well you know a topic. It uses your first answer to each question when you answer without a hint. An estimate appears after three eligible answers on the same topic in the same edition.</p>
          {progressStatus === 'loading' && <p className="progress-empty" role="status">Loading practice progress…</p>}
          {progressStatus === 'error' && <button className="secondary progress-empty" onClick={showProgress}>Reload progress</button>}
          {progressStatus === 'loaded' && !progress.length && <p className="progress-empty">Answer a practice question without a hint to start tracking mastery.</p>}
          {recommendation && <div className="practice-recommendation">
            <p>{recommendation.reason}</p>
            <button className="secondary" disabled={busy || pending} onClick={() => {
              selectTopic(recommendation.skill, current?.items.find(row => row.id === recommendation.item))
              setMode('practice')
              setView('desk')
            }}>Try recommended question <ArrowRight size={15} /></button>
          </div>}
          {progressStatus === 'loaded' && progress.map(row => <article className="progress-row" key={row.pack + row.skill}>
            <div><small>{row.title} · {row.edition}</small><h2>{row.topic}</h2><p>{row.opportunities} unassisted {row.opportunities === 1 ? 'attempt' : 'attempts'}</p>
              {row.recent?.length > 0 && <small className="recent-attempts">Newest first {row.recent.map((correct, index) =>
                <span key={index} className={correct ? 'correct' : undefined}>{correct ? 'Correct' : 'Missed'}</span>)}</small>}
            </div>
            {row.probability === null
              ? <small>{row.estimate_possible === false ? 'Too few eligible questions left for an estimate' : 'Estimate available after three eligible answers'}</small>
              : <div className="mastery"><strong>{Math.round(row.probability * 100)}% estimated mastery</strong>
                <meter value={row.probability} aria-label={`Estimated mastery for ${row.topic}`} /></div>}
          </article>)}
          <div className="practice-actions">
            <button className="primary" onClick={() => { setMode(pack ? 'practice' : 'ask'); setView('desk') }}><ArrowLeft size={15} /> {pack ? 'Return to practice' : 'Choose a study pack'}</button>
            <button className="secondary" onClick={eraseHistory} disabled={busy || pending}>Erase study history</button>
          </div>
          <h2 className="profile-heading">Study profile</h2>
          <ProfileDevices disabled={busy || pending} />
          <PracticeSharing disabled={busy || pending} />
        </section>}
        {view === 'desk' && <>
          {pack && <section className="desk-bar">
            <div className="desk-context"><small>{pack.title}</small><h2>{currentTopic?.title ?? 'All topics'}</h2>
              {currentTopic && current && <small>{current.coverage?.[currentTopic.id]
                ? `${current.coverage[currentTopic.id]} reading ${current.coverage[currentTopic.id] === 1 ? 'passage' : 'passages'}` : 'No mapped readings yet'}</small>}
            </div>
            <div className="switch" role="group" aria-label="Study mode">
              <button aria-pressed={mode === 'ask'} onClick={() => setMode('ask')}>
                {mode === 'ask' && <motion.span aria-hidden="true" className="switch-selection" layoutId="active-study-mode" transition={{ duration: reduceMotion ? 0 : .18 }} />}
                <MessageCircle size={15} aria-hidden="true" /><span>Ask</span>
              </button>
              <button aria-pressed={mode === 'practice'} onClick={() => setMode('practice')}>
                {mode === 'practice' && <motion.span aria-hidden="true" className="switch-selection" layoutId="active-study-mode" transition={{ duration: reduceMotion ? 0 : .18 }} />}
                <PencilLine size={15} aria-hidden="true" /><span>Practice</span>
              </button>
            </div>
          </section>}
          {pack && <ChatControls key={pack.id} packId={pack.id} activeChat={session}
            refreshKey={`${session}:${latestReply?.request ?? ''}:${historyVersion}`} disabled={busy || pending}
            onNewChat={startChat} onOpenChat={openChat} />}
          <div className="study-scroll" ref={studyScroll}>
            {(mode === 'ask' || !pack) && !reconnecting && turns.length === 0 && <motion.section className="welcome" initial={reduceMotion ? false : { opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .2 }}>
              <div className="welcome-hero">
                <div className="welcome-copy">
                  <h1>{outlineOnly ? 'Explore the syllabus' : pack ? 'Ask your tutor' : 'Choose a syllabus'}</h1>
                  <p>{outlineOnly ? 'Browse this edition’s topics. Teaching readings can be added by the course editor.'
                    : pack ? 'Ask a syllabus question for a guided explanation. Open its citations to read the source.'
                      : 'Pick a study pack to get hints, check the original readings, and practise at your own pace.'}</p>
                </div>
                <img className="welcome-art" src={notebook} alt="" width={820} height={820} />
              </div>
              {!pack ? <section className="welcome-options">
                <h2>Study packs</h2>
                {matchingPacks.length > 0 ? <div className="prompts">{matchingPacks.map(entry =>
                  <button key={entry.id} aria-label={entry.title} aria-describedby={'pack-edition-' + entry.id} onClick={() => choosePack(entry.id)}>
                    <span className="feature-icon"><BookOpen size={19} /></span>
                    <span className="prompt-copy"><strong>{entry.title}</strong><small id={'pack-edition-' + entry.id}>{entry.edition}</small></span><ArrowRight size={17} className="prompt-arrow" />
                  </button>)}</div> : <p className="empty-options" role="status">{libraryStatus === 'error' ? 'The study library could not be loaded.'
                  : libraryStatus === 'loading' ? 'Loading syllabuses…'
                  : packQuery.trim() ? 'No study packs match your search.' : 'No published syllabuses are available.'}</p>}
                {libraryStatus === 'error' && <button className="secondary" onClick={refresh}>Reload study packs</button>}
              </section> : outlineOnly ? <section className="welcome-options">
                <h2>Topics</h2>
                <div className="prompts">{outline.filter(entry => !entry.parent).map(entry =>
                  <button key={entry.id} onClick={() => selectTopic(entry.id)} disabled={busy}>
                    <span className="feature-icon"><ListTree size={18} /></span><span className="prompt-copy">{entry.title}</span><ArrowRight size={17} className="prompt-arrow" />
                  </button>)}</div>
              </section> : examplePrompts.length > 0 && <section className="welcome-options">
                <h2>Start with a question</h2>
                <div className="prompts">{examplePrompts.map(text => <button key={text} disabled={composerLocked} onClick={() => { setAskQuestion(text); draft.current?.focus() }}>
                  <span className="feature-icon"><MessageCircle size={18} /></span><span className="prompt-copy">{text}</span><ArrowRight size={17} className="prompt-arrow" />
                </button>)}</div>
              </section>}
            </motion.section>}
            {pack && mode === 'practice' && <section className="practice">
              {items.length > 0 && <div className="practice-overview">
                <div><h2>Practice</h2><p>Answer questions from this study pack and check your reasoning.</p></div>
                <small>{unanswered} of {items.length} unanswered</small>
              </div>}
              {diagnosticState?.status === 'offered' && !topic && <div className="practice-recommendation">
                <p>Try a short diagnostic to find a starting topic.</p>
                <div className="practice-actions">
                  <button className="primary" onClick={() => setDiagnostic('start')} disabled={busy || pending}>Start diagnostic</button>
                  <button className="secondary" onClick={() => setDiagnostic('skip')} disabled={busy || pending}>Skip diagnostic</button>
                </div>
              </div>}
              {diagnosticState?.status === 'active' && !topic && <div className="practice-recommendation">
                <p>Diagnostic · {diagnosticState.item_ids.length} {diagnosticState.item_ids.length === 1 ? 'question' : 'questions'} remaining</p>
                <button className="secondary" onClick={() => setDiagnostic('skip')} disabled={busy || pending}>End diagnostic</button>
              </div>}
              {diagnosticState?.status === 'active' && topic && <div className="practice-recommendation">
                <button className="secondary" onClick={() => selectTopic('')} disabled={busy || pending}>Resume diagnostic</button>
              </div>}
              {diagnosticState?.status === 'complete' && recommendation && !topic && <p className="practice-recommendation">{recommendation.reason}</p>}
              {unfoldedItem ? <form className="practice-card" onSubmit={submit}>
                <div className="practice-card-heading"><small>{unfoldedItem.essay ? 'Written practice' : 'Practice question'}</small>
                  {itemTopic && <small>{itemTopic.title}</small>}
                </div><h1>{unfoldedItem.prompt}</h1>
                {unfoldedItem.essay ? <label className="written-answer">Your answer
                  <textarea rows={7} maxLength={4000} value={written?.response ?? essayDraft} readOnly={!!written}
                    disabled={busy} onChange={event => { setEssayDraft(event.target.value); setPracticeSupport(undefined) }} />
                </label> : unfoldedItem.numeric ? <label className="numeric-answer">Your answer
                  <input type="text" autoComplete="off" maxLength={64} value={numericAnswer}
                    placeholder="Use a decimal, fraction or percentage"
                    disabled={!!grade || busy} onChange={event => setNumericAnswer(event.target.value)} />
                </label> : <fieldset><legend className="sr-only">Choose an answer</legend>{unfoldedItem.choices.map((text, index) => <label className="choice" key={index}>
                  <input type="radio" name="practice-choice" checked={choice === index} disabled={!!grade || busy} onChange={() => setChoice(index)} /> {text}
                </label>)}</fieldset>}
                {practiceSupport?.item === unfoldedItem.id && <SupportResources text={practiceSupport.reply.text} kind={practiceSupport.reply.safety_kind} />}
                {written ? <div className="feedback written-feedback">
                  <h3 ref={practiceFeedback} tabIndex={-1}>{written.feedback.feedback_status === 'checked' ? 'Feedback on your answer' : 'Review your answer against the rubric'}</h3>
                  {written.feedback.criteria.map((criterion, i) => <section key={i}>
                    <h4>{criterion.title}</h4>
                    <p>{criterion.observation ?? criterion.standard}</p>
                    {criterion.next_step && <p>{criterion.next_step}</p>}
                    {citationButton(criterion.citation, String(i))}
                  </section>)}
                  <details><summary>Read an example answer</summary><Rich>{written.feedback.explanation}</Rich></details>
                  <div className="practice-actions">
                    <button type="button" className="secondary" onClick={() => { setEssayDraft(written.response); setRevising(true) }}>Revise answer</button>
                    {items.length > 1 && <button type="button" className="secondary" onClick={nextItem}>Next question <ArrowRight size={15} /></button>}
                  </div>
                </div> : grade ? <div className={'feedback' + (grade.correct ? ' correct' : '')}><h3 ref={practiceFeedback} tabIndex={-1}>{grade.correct ? 'Correct' : 'Review the explanation'}</h3><Rich>{grade.explanation}</Rich>
                  <p className="mastery-note">{grade.counted ? 'This answer counts toward your mastery estimate.' : 'This answer was saved for review. Mastery uses first answers without hints.'}</p>
                  <button type="button" className="secondary" onClick={nextItem}>{unanswered ? 'Next question' : items.length > 1 ? 'Review questions' : 'Try again'} <ArrowRight size={15} /></button></div>
                  : <>
                    {activeHint && <div className="practice-hint" role="status"><strong>Hint</strong><Rich>{activeHint}</Rich></div>}
                    {!unfoldedItem.essay && <p className="mastery-note">{unfoldedItem.completed
                      ? 'You’ve answered this question before. Try it again for review.'
                      : unfoldedItem.assisted ? 'You’ve used a hint for this question. Your answer will be saved for review.'
                        : 'Answer without a hint to count toward mastery.'}</p>}
                    <div className="practice-actions"><button ref={submitAnswer} className="primary" disabled={missingAnswer} aria-disabled={busy || pending || undefined}><Check size={16} /> Submit answer</button>
                      <button type="button" className="secondary" aria-disabled={busy || pending || !!activeHint} onClick={showHint}><CircleHelp size={16} /> {activeHint ? 'Hint shown' : 'Show hint'}</button>
                    </div>
                  </>}
              </form> : <div className="empty"><h1>Practice</h1>
                {!current && busy ? <p role="status">Loading practice questions…</p>
                  : current?.items.length ? <><p>This section has no dedicated practice questions yet.</p>
                    <button className="secondary" onClick={() => selectTopic(practiceParent ?? '')} disabled={busy || pending}>
                      {practiceParent ? 'Practise the parent topic' : 'Practise all topics'} <ArrowRight size={15} />
                    </button></>
                    : <><p>This edition has no practice questions yet.</p><button className="secondary" onClick={() => setMode('ask')}>Ask your tutor <ArrowRight size={15} /></button></>}
              </div>}
            </section>}
            <div className="thread">
              {turns.map(turn => <article key={turn.request} className="turn">
                <p className="student">{turn.question}</p>
                <div className="reply">
                  <span className="reply-icon"><Sparkles size={16} /></span>
                  <div className="reply-copy" id={'reply-' + turn.request} role="group" aria-label="Tutor reply" tabIndex={turn.result ? -1 : undefined}>
                    {(!turn.result || turn.retrying) && <TutorStatus text={turnStageLabels[turn.stage ?? 'retrieve']} />}
                    {turn.result?.evidence_as_of && <p className="edition">Evidence as of {turn.result.evidence_as_of}</p>}
                    {turn.result?.status === 'safety_support' && <SupportResources text={turn.result.text} kind={turn.result.safety_kind} />}
                    {turn.result?.text && turn.result.status !== 'safety_support' && <Rich>{turn.result.text}</Rich>}
                    {turn.result?.switch_pack && packs.some(pack => pack.id === turn.result?.switch_pack?.id && pack.active) &&
                      <button className="secondary" type="button" disabled={busy || pending}
                        onClick={() => {
                          setSelected(turn.result!.switch_pack!.id)
                          setChatSelection(undefined)
                          setSelectedVersion('')
                          setMode('ask')
                          if (turn.result?.status === 'off_topic') setAskQuestion(value => value.trim() ? value : turn.question)
                          draft.current?.focus()
                        }}>Switch to {turn.result.switch_pack.title}</button>}
                    {turn.result?.paragraphs.map((part, index) => <div key={index} className="paragraph">
                      <Rich>{part.text}</Rich>
                      <div className="citations">{part.passage_ids.map(id => {
                        const n = turn.result!.citations.findIndex(entry => entry.id === id)
                        return n >= 0 ? citationButton(turn.result!.citations[n], id, n + 1) : null
                      })}</div>
                    </div>)}
                    {turn.result && !turn.result.paragraphs.length && <div className="citations">
                      {turn.result.citations.map(citation => citationButton(citation, citation.id))}
                    </div>}
                    {turn.result?.retry_token && <RetryAnswer retryAt={turn.result.retry_at} automaticRetryAt={turn.result.automatic_retry_at}
                      recheck={turn.result.recheck_available}
                      disabled={busy || pending} retrying={turn.retrying}
                      scheduled={scheduledRetry === turn.request} onSchedule={schedule => {
                        setScheduledRetry(schedule ? turn.request : undefined)
                        setAnnouncement(schedule ? 'Retry scheduled. Keep this study session open.' : 'Scheduled retry canceled.')
                      }} onRetry={control => retryReply(turn, control)} />}
                    {turn.reported ? <p className="report-saved">Feedback recorded.</p> : turn.result && !turn.result.retry_token && <details className="report-answer">
                      <summary>Flag this answer</summary>
                      <form onSubmit={event => reportAnswer(event, turn)}>
                        <label>Reason<select name="reason">
                          <option value="incorrect">Incorrect explanation</option>
                          <option value="citation">Missing or wrong citation</option>
                          <option value="scope">Wrong syllabus decision</option>
                          <option value="unclear">Hard to follow</option>
                        </select></label>
                        <label>Details for the course editor<textarea name="detail" maxLength={800} rows={2} /></label>
                        <button className="secondary">Send feedback</button>
                      </form>
                    </details>}
                  </div>
                </div>
              </article>)}
              {reconnecting && <TutorStatus text={reconnectMessage} />}
              <div ref={threadEnd} />
            </div>
          </div>
          {pack && <div className="composer-wrap"><form onSubmit={send} className="composer"><label htmlFor="question" className="sr-only">Your question</label>
            <textarea ref={draft} rows={1} id="question" maxLength={2200} value={question} readOnly={composerLocked} onChange={event => updateQuestion(event.target.value)}
              placeholder={practiceItemId ? 'Ask about this step…' : 'Ask about your syllabus…'}
              onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); event.currentTarget.form?.requestSubmit() } }} />
            {latestReply && <a className="reply-jump" href={'#reply-' + latestReply.request} onClick={event => {
              event.preventDefault()
              const reply = document.getElementById('reply-' + latestReply.request)
              reply?.focus({ preventScroll: true })
              reply?.scrollIntoView({ block: 'start' })
            }}>Read latest reply</a>}
            <div className="composer-actions">
              <span className="composer-hint" aria-hidden="true">{question.trim() ? 'Enter to send' : ''}</span>
              <button className="send" aria-label="Send question" disabled={composerLocked || !question.trim() || pending}><ArrowUp size={21} /></button>
            </div>
          </form></div>}
        </>}
      </main>
      <AnimatePresence>{focusCitation && view === 'desk' && <motion.aside id="source-reader" className={'source' + (sourceExpanded ? ' source-expanded' : '')}
        role={sourceExpanded ? 'dialog' : undefined} aria-modal={sourceExpanded || undefined} aria-label="Source reader" onKeyDown={keepFocusInReader} inert={mobileOutline}
        initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 12 }} transition={{ duration: reduceMotion ? 0 : .2 }}>
        <header><span><FileText size={16} /> Source</span><div className="source-actions">
          <button className="secondary source-size" onClick={() => setSourceExpanded(value => !value)} aria-expanded={sourceExpanded}>
            {sourceExpanded ? 'Shrink reader' : 'Expand reader'}
          </button>
          <button ref={sourceClose} className="icon" onClick={closeSource} aria-label="Close source"><X size={19} /></button>
        </div></header>
        <div className="source-content"><small>{focusCitation.locator}</small><h2>{focusCitation.title}</h2>
          <div className="sr-only" role="status" aria-live="polite" aria-atomic="true">{source ? 'Source passage ready.' : ''}</div>
          {(source?.effective ?? focusCitation.effective) && <p className="edition">Effective from {source?.effective ?? focusCitation.effective}</p>}
          {(source?.expires ?? focusCitation.expires) && <p className="edition">Effective through {source?.expires ?? focusCitation.expires}</p>}
          {sourceError && <p role="alert">{sourceError}</p>}
          {source ? <><blockquote><Rich>{source.body}</Rich></blockquote>
            {/\.pdf$/i.test(source.filename) && /^Page \d+$/.test(focusCitation.locator) &&
              <OriginalPdfPage key={focusCitation.id} citation={focusCitation} />}
            <button className="secondary" onClick={original}><ArrowDownToLine size={16} /> {/\.pdf$/i.test(source.filename) ? 'Download PDF' : 'Download study text'}</button>
            {source.url && <p className="edition"><a href={source.url} target="_blank" rel="noreferrer">Open reference website</a></p>}</>
            : !sourceError && <p>Opening source…</p>}
        </div>
      </motion.aside>}</AnimatePresence>
    </div>
  </div></MotionConfig>
}

createRoot(document.getElementById('root')!).render(<StrictMode><Desk /></StrictMode>)

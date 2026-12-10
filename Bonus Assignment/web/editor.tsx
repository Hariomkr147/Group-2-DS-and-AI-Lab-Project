import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpFromLine, FileText, X } from 'lucide-react'
import { api, request, type Pack, type Topic } from './api'
import { ClassroomAccess } from './classroom'

type Job = {
  id: string; version: string; status: string; notes?: string[]; outline?: Topic[];
  review_revision: number;
  retry_reason?: 'failed' | 'interrupted' | 'model_changed' | null; retry_at?: string | null;
  sources?: { id: string; title: string; filename: string; scope: string; passages: number; missing_pages: number[]; withdrawn: boolean }[];
}
type Report = { edition: string; reason: string; detail: string; submitted_at: string; status: string; trace?: { total_ms: number } }
type Edition = { version: string; job: string; edition: string; language: string; status: string; active: boolean }
type Passage = { id: string; locator: string; body: string; revision: string; topics: string[]; reviewed_topics: string[] | null }
type PassagePage = { passages: Passage[]; previous: number | null; next: number | null }
type TextEdit = { locator: string; body: string } & ({ page: number } | { passage: string; revision: string })
type EditionChanges = {
  baseline: { id: string; edition: string } | null
  sources: { id: string; title: string; scope: string; status: string; file_changed: boolean; metadata_changed: string[];
    locator_count: number; locators: { locator: string; status: string; text_changed: boolean; topics_changed: boolean }[] }[]
  topics: { id: string; previous_title: string | null; draft_title: string | null }[]
  items: { id: string; prompt: string; topic: string; reasons: string[] }[]
}

const editionStatus: Record<string, string> = {
  queued: 'Waiting for the import worker', running: 'Reading and indexing your files',
  review: 'Review the draft', published: 'Published', failed: 'Import failed',
}

const retryMessage = {
  failed: 'Retry with the files already uploaded. If a file is invalid, import a corrected copy.',
  interrupted: 'The import was interrupted. Retry to resume from the original files.',
  model_changed: 'The embedding model changed. Retry to index this draft with the current model.',
}

const readingChanges: Record<string, string> = {
  filename: 'Filename', title: 'Title', effective: 'Effective date', expires: 'Expiry date', url: 'Reference link', missing_pages: 'Missing pages',
}

function ChangesPreview({ changes }: { changes: EditionChanges }) {
  const { baseline, sources, topics, items } = changes
  if (!baseline) return <p role="status">There is no active edition to compare.</p>
  return <section className="edition-changes" aria-label="Edition changes">
    <h3>Changes from {baseline.edition}</h3>
    {!sources.length && !topics.length && <p>The readings, outline and passage links match the active edition.</p>}
    {sources.map(source => <details key={source.id}>
      <summary>{source.title} · {source.scope === 'outline' ? 'Outline' : 'Reading'} · {source.status}</summary>
      {source.file_changed && <p>The uploaded file changed.</p>}
      {!!source.metadata_changed.length && <p>Changed source details {source.metadata_changed.map(field => readingChanges[field]).join(', ')}</p>}
      {source.locators.length > 0 && <ul>
        {source.locators.map(passage => <li key={passage.locator}>{passage.locator} · {passage.status === 'changed'
          ? [passage.text_changed && 'Text', passage.topics_changed && 'Topic links'].filter(Boolean).join(' and ') + ' changed'
          : passage.status}</li>)}
      </ul>}
      {source.locator_count > source.locators.length && <p>{source.locator_count - source.locators.length} more changed locations.</p>}
    </details>)}
    {topics.length > 0 && <details><summary>{topics.length} outline {topics.length === 1 ? 'change' : 'changes'}</summary>
      <ul>{topics.map(topic => <li key={topic.id}>{topic.previous_title === topic.draft_title
        ? `${topic.draft_title} · Settings changed` : `${topic.previous_title ?? 'New topic'} → ${topic.draft_title ?? 'Removed'}`}</li>)}</ul>
    </details>}
    {items.length > 0 && <details open><summary>{items.length} practice {items.length === 1 ? 'item needs' : 'items need'} review</summary>
      <ul>{items.map(item => <li key={item.id}><strong>{item.topic}</strong> · {item.prompt}
        <p>{item.reasons.includes('rubric_citation') ? 'A cited rubric passage changed.' : 'The topic or its readings changed.'}</p>
      </li>)}</ul>
    </details>}
  </section>
}

function TopicMapping({ passage, outline, disabled, save }: {
  passage: Passage; outline: Topic[]; disabled: boolean; save: (ids: string[] | null) => Promise<boolean>
}) {
  const [editing, setEditing] = useState<string[]>()
  const text = (passage.locator + ' ' + passage.body).toLowerCase()
  const automatic = outline.filter(row => [row.title, ...(row.aliases ?? [])].some(name => name.trim() && text.includes(name.toLowerCase())))
  const linked = passage.reviewed_topics === null ? automatic : outline.filter(row => passage.reviewed_topics?.includes(row.id))

  async function commit(ids: string[] | null) {
    if (await save(ids)) setEditing(undefined)
  }

  return <div className="topic-mapping">
    <small>{passage.reviewed_topics === null ? 'Suggested topic links' : 'Reviewed topic links'} · {linked.map(row => row.title).join(', ') || 'None'}</small>
    {editing ? <>
      <fieldset disabled={disabled}><legend>Topics taught by this passage</legend>
        {outline.map(row => <label key={row.id}>
          <input type="checkbox" checked={editing.includes(row.id)} onChange={event => {
            setEditing(event.target.checked ? [...editing, row.id] : editing.filter(id => id !== row.id))
          }} /> {row.title}
        </label>)}
      </fieldset>
      <div className="review-actions">
        <button className="secondary" type="button" disabled={disabled} onClick={() => commit(editing)}>Save topic links</button>
        {passage.reviewed_topics !== null && <button className="secondary" type="button" disabled={disabled} onClick={() => commit(null)}>Use automatic links</button>}
        <button className="secondary" type="button" disabled={disabled} onClick={() => setEditing(undefined)}>Cancel</button>
      </div>
    </> : <button className="secondary" type="button" disabled={disabled || !outline.length}
      onClick={() => setEditing(linked.map(row => row.id))}>Review topic links</button>}
  </div>
}

function SourceReview({ id, source, editorKey, published, outline, draftBusy, saveReview, refresh }: {
  id: string; source: NonNullable<Job['sources']>[number]; editorKey: string; published: boolean; outline: Topic[];
  draftBusy: boolean; saveReview: (passage: string, topicIds: string[] | null) => Promise<void>; refresh: () => Promise<void>
}) {
  const [page, setPage] = useState<PassagePage>()
  const [offset, setOffset] = useState(0)
  const [edit, setEdit] = useState<TextEdit>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const editField = useRef<HTMLTextAreaElement>(null)
  const headers = { 'X-Editor-Token': editorKey }
  const sourcePath = `/jobs/${id}/sources/${source.id}`
  const editTarget = edit && ('page' in edit ? edit.page : edit.passage)
  const locatorLabel = source.filename.toLowerCase().endsWith('.pptx') ? 'Slide' : 'Page'
  const locatorUnit = locatorLabel.toLowerCase()

  useEffect(() => {
    if (editTarget) editField.current?.focus()
  }, [editTarget])

  async function loadPassages(nextOffset: number) {
    const next = await api<PassagePage>(`/jobs/${id}/passages?source=${source.id}&offset=${nextOffset}`, { headers })
    setPage(next)
    setOffset(nextOffset)
  }

  async function read(offset: number) {
    setError('')
    setLoading(true)
    try {
      await loadPassages(offset)
    } catch (err) { setError((err as Error).message) }
    finally { setLoading(false) }
  }

  async function downloadOriginal() {
    setError('')
    setLoading(true)
    try {
      const url = URL.createObjectURL(await (await request(sourcePath + '/original', { headers })).blob())
      const link = document.createElement('a')
      link.download = source.filename
      link.href = url
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 2000)
    } catch (err) { setError((err as Error).message) }
    finally { setLoading(false) }
  }

  async function saveText(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!edit) return
    setError('')
    setNotice('')
    setLoading(true)
    const { locator, ...payload } = edit
    try {
      await request(sourcePath + '/text', { method: 'PUT', headers, body: JSON.stringify(payload) })
      setEdit(undefined)
      setNotice(`${locator} saved and indexed.`)
      await Promise.all([loadPassages(offset), refresh()])
    } catch (err) { setError((err as Error).message) }
    finally { setLoading(false) }
  }

  async function changeAvailability() {
    setError('')
    setLoading(true)
    try {
      await api('/sources/' + source.id + '/availability', {
        method: 'PUT', headers: { 'X-Editor-Token': editorKey },
        body: JSON.stringify({ available: source.withdrawn }),
      })
      await refresh()
    } catch (err) { setError((err as Error).message) }
    finally { setLoading(false) }
  }

  async function saveMapping(passage: string, topicIds: string[] | null) {
    setError('')
    setNotice('')
    setLoading(true)
    try {
      await saveReview(passage, topicIds)
      await loadPassages(offset)
      setNotice('Draft outline and topic links saved.')
      return true
    } catch (err) {
      setError((err as Error).message)
      return false
    } finally { setLoading(false) }
  }

  return <details onToggle={event => { if (event.target === event.currentTarget && event.currentTarget.open && !page && !loading && source.passages) void read(0) }}>
    <summary><FileText size={15} /> {source.title} · {source.withdrawn ? 'Withdrawn' : source.passages + ' passages'}</summary>
    {loading && <p role="status">Updating source…</p>}
    {error && <div>
      <p role="alert">{error}</p>
      <button className="secondary" disabled={loading} onClick={async () => {
        try {
          await refresh()
          await read(offset)
        } catch (err) { setError((err as Error).message) }
      }}>Reload source review</button>
    </div>}
    {notice && <p role="status">{notice}</p>}
    <button className="secondary" onClick={downloadOriginal} disabled={loading}>Download original</button>
    {!source.passages && <p>No text was extracted from this source.</p>}
    {!!source.missing_pages?.length && <p>{source.missing_pages.length} {locatorUnit}{source.missing_pages.length === 1 ? ' has' : 's have'} no searchable text.</p>}
    {!published && !!source.missing_pages?.length && <label>Transcribe a missing {locatorUnit}
      <select value={edit && 'page' in edit ? edit.page : ''} disabled={loading} onChange={event => {
        const pageNumber = Number(event.target.value)
        setEdit(pageNumber ? { page: pageNumber, locator: locatorLabel + ' ' + pageNumber, body: '' } : undefined)
      }}>
        <option value="">Choose a {locatorUnit}</option>
        {source.missing_pages.map(number => <option key={number} value={number}>{locatorLabel} {number}</option>)}
      </select>
    </label>}
    {published && source.scope === 'reading' && <button className="secondary" onClick={changeAvailability} disabled={loading}>
      {source.withdrawn ? 'Restore reading' : 'Withdraw reading from all editions'}
    </button>}
    {page?.passages.map(passage => <details key={passage.id}>
      <summary>{passage.locator}</summary><p>{passage.body}</p>
      {!published && <button className="secondary" disabled={loading} onClick={() => setEdit({
        passage: passage.id, revision: passage.revision, locator: passage.locator, body: passage.body,
      })}>Correct this passage</button>}
      {!published && source.scope === 'reading' && <TopicMapping passage={passage} outline={outline} disabled={loading || draftBusy}
        save={ids => saveMapping(passage.id, ids)} />}
      {published && source.scope === 'reading' && passage.topics.length > 0 && <p className="edition">
        Topics · {outline.filter(row => passage.topics.includes(row.id)).map(row => row.title).join(', ')}
      </p>}
    </details>)}
    {(page && (page.previous !== null || page.next !== null)) && <div className="review-actions">
      <button className="secondary" disabled={loading || page.previous === null} onClick={() => read(page.previous ?? 0)}>Previous passages</button>
      <button className="secondary" disabled={loading || page.next === null} onClick={() => read(page.next ?? 0)}>Next passages</button>
    </div>}
    {edit && !published && <form className="source-edit" onSubmit={saveText}>
      <label>Source text for {edit.locator}<textarea ref={editField} value={edit.body} required rows={7} maxLength={'page' in edit ? 12000 : 6000}
        disabled={loading} onChange={event => setEdit({ ...edit, body: event.target.value })} /></label>
      <div className="review-actions">
        <button className="primary" disabled={loading || !edit.body.trim()}>Save source text</button>
        <button className="secondary" type="button" disabled={loading} onClick={() => setEdit(undefined)}>Cancel</button>
      </div>
    </form>}
  </details>
}

export function Editor({ packs, refresh, close }: { packs: Pack[]; refresh: () => Promise<void>; close: () => void }) {
  const [key, setKey] = useState('')
  const [pack, setPack] = useState('')
  const [job, setJob] = useState<Job>()
  const [outline, setOutline] = useState<Topic[]>([])
  const [items, setItems] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reports, setReports] = useState<Report[] | null>(null)
  const [editions, setEditions] = useState<Edition[] | null>(null)
  const [preview, setPreview] = useState<{ signature: string; counts: Record<string, number> }>()
  const [editionChanges, setEditionChanges] = useState<{ signature: string; changes: EditionChanges }>()
  const coverage = preview?.signature === JSON.stringify(outline) ? preview.counts : undefined
  const comparisonSignature = JSON.stringify([job?.id, job?.review_revision, outline])
  const comparison = editionChanges?.signature === comparisonSignature ? editionChanges.changes : undefined
  const headers = { 'X-Editor-Token': key }
  const jobId = job?.id
  const watching = !!job && job.retry_reason !== 'model_changed' && ['queued', 'running'].includes(job.status)
  const importing = watching && !job?.retry_reason

  useEffect(() => {
    if (!jobId || !watching) return
    let active = true
    let timer: number
    async function poll() {
      try {
        const next = await api<Job>('/jobs/' + jobId, { headers: { 'X-Editor-Token': key } })
        if (!active) return
        setJob(next)
        setOutline(next.outline ?? [])
        setError('')
        if (next.retry_reason === 'model_changed' || !['queued', 'running'].includes(next.status)) return
      } catch (err) {
        if (!active) return
        setError((err as Error).message)
      }
      timer = window.setTimeout(poll, 1000)
    }
    timer = window.setTimeout(poll, 1000)
    return () => { active = false; clearTimeout(timer) }
  }, [jobId, watching, key])

  async function retryImport() {
    if (!job) return
    setBusy(true)
    setError('')
    try {
      const accepted = await api<Job>('/jobs/' + job.id + '/retry', { method: 'POST', headers })
      const next = await api<Job>('/jobs/' + accepted.id, { headers })
      setJob(next)
      setOutline(next.outline ?? [])
      setPreview(undefined)
      await loadEditions()
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      const target = pack || (await api<{ id: string }>('/packs', {
        method: 'POST', headers, body: JSON.stringify({ title: data.get('title') }),
      })).id
      setPack(target)
      const outlineFile = data.get('outline') as File
      const selected = [outlineFile, ...data.getAll('readings').filter(file => (file as File).size) as File[]]
      const body = new FormData()
      selected.forEach(file => body.append('files', file))
      body.append('metadata', JSON.stringify({
        edition: data.get('edition'), language: data.get('language'),
        sources: selected.map((file, i) => ({ title: file.name, scope: i === 0 ? 'outline' : 'reading',
          effective: i > 0 && data.get('effective') || null, expires: i > 0 && data.get('expires') || null })),
      }))
      const accepted = await api<Job>('/packs/' + target + '/imports', { method: 'POST', headers, body })
      const next = await api<Job>('/jobs/' + accepted.id, { headers })
      setJob(next)
      setOutline(next.outline ?? [])
      await refresh()
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function publish() {
    if (!job) return
    setBusy(true)
    setError('')
    try {
      await api('/packs/' + pack + '/publish', { method: 'POST', headers, body: JSON.stringify({
        version: job.version, review_revision: job.review_revision, outline, items: items.trim() ? JSON.parse(items) : [],
        compared_against: comparison ? comparison.baseline?.id ?? null : undefined,
      }) })
      await refresh()
      close()
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function loadFeedback() {
    setError('')
    try { setReports(await api<Report[]>('/packs/' + pack + '/feedback', { headers })) }
    catch (err) { setError((err as Error).message) }
  }

  async function loadEditions() {
    setError('')
    try { setEditions(await api<Edition[]>('/packs/' + pack + '/editions', { headers })) }
    catch (err) { setError((err as Error).message) }
  }

  async function openEdition(id: string) {
    setError('')
    setBusy(true)
    try {
      const next = await api<Job>('/jobs/' + id, { headers })
      setJob(next)
      setOutline(next.outline ?? [])
      setItems('')
      setPreview(undefined)
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function activate(version: string) {
    setError('')
    setBusy(true)
    try {
      await api('/packs/' + pack + '/publish', { method: 'POST', headers, body: JSON.stringify({ version }) })
      await refresh()
      await loadEditions()
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function previewCoverage() {
    if (!job) return
    setError('')
    setBusy(true)
    const signature = JSON.stringify(outline)
    try {
      const counts = await api<Record<string, number>>('/jobs/' + job.id + '/coverage', {
        method: 'POST', headers, body: signature,
      })
      setPreview({ signature, counts })
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function previewChanges() {
    if (!job) return
    setBusy(true)
    setError('')
    try {
      const changes = await api<EditionChanges>('/jobs/' + job.id + '/changes', { method: 'POST', headers, body: JSON.stringify(outline) })
      setEditionChanges({ signature: comparisonSignature, changes })
    } catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function saveReview(passage?: string, topicIds?: string[] | null) {
    if (!job) return
    setBusy(true)
    setError('')
    try {
      const saved = await api<{ review_revision: number }>('/jobs/' + job.id + '/review', { method: 'PUT', headers,
        body: JSON.stringify({ review_revision: job.review_revision, outline, passage, topic_ids: topicIds }),
      })
      setJob(current => current?.id === job.id ? { ...current, review_revision: saved.review_revision } : current)
      setPreview(undefined)
    } finally { setBusy(false) }
  }

  return <section className="editor">
    <header className="panel-heading"><h1>Import a syllabus</h1><button className="icon" onClick={close} aria-label="Close import"><X size={19} /></button></header>
    <form onSubmit={upload} className="import-form">
      <label>Editor passphrase<input type="password" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} required /></label>
      <label>Study pack<select value={pack} disabled={busy} onChange={event => {
        setPack(event.target.value)
        setJob(undefined)
        setReports(null)
        setEditions(null)
        setPreview(undefined)
      }}>
        <option value="">Create a study pack</option>{packs.filter(entry => entry.owned).map(entry => <option value={entry.id} key={entry.id}>{entry.title}</option>)}
      </select></label>
      {!pack && <label>Pack title<input name="title" minLength={2} maxLength={160} required /></label>}
      <div className="form-pair"><label>Edition<input name="edition" defaultValue="Pilot" required /></label><label>Language<input name="language" defaultValue="English" required /></label></div>
      <label>Syllabus outline<input name="outline" type="file" accept=".md,.txt,.pdf,.docx,.pptx,.html,.vtt" required /></label>
      <label>Teaching readings<input name="readings" type="file" accept=".md,.txt,.pdf,.docx,.pptx,.html,.vtt" multiple /></label>
      <div className="form-pair"><label>Readings effective from<input name="effective" type="date" /></label><label>Readings expire on<input name="expires" type="date" /></label></div>
      <button className="primary" disabled={busy || importing}><ArrowUpFromLine size={16} /> Import files</button>
    </form>
    <ClassroomAccess editorKey={key} />
    {pack && <div className="import-result">
      <div className="review-actions">
        <button className="secondary" onClick={loadEditions} disabled={busy || !key}>Edition history</button>
        <button className="secondary" onClick={loadFeedback} disabled={busy || !key}>Review learner feedback</button>
      </div>
      {editions?.length === 0 && <p>This pack has no editions yet.</p>}
      {editions?.map(row => <div className="edition-row" key={row.version}>
        <span><strong>{row.edition}</strong> · {row.language} · {row.active ? 'Active' : editionStatus[row.status]}</span>
        <div className="review-actions">
          <button className="secondary" onClick={() => openEdition(row.job)} disabled={busy}>Open</button>
          {row.status === 'published' && !row.active && <button className="secondary" onClick={() => activate(row.version)} disabled={busy}>Make active</button>}
        </div>
      </div>)}
      {reports?.length === 0 && <p>No feedback for this pack yet.</p>}
      {reports?.map((row, i) => <details key={row.submitted_at + i}>
        <summary>{({ incorrect: 'Incorrect explanation', citation: 'Citation issue', scope: 'Scope issue', unclear: 'Hard to follow' } as Record<string, string>)[row.reason]} · {row.edition}</summary>
        {row.detail && <p>{row.detail}</p>}
        <small>{row.status}{row.trace ? ' · ' + row.trace.total_ms + ' ms' : ''}</small>
      </details>)}
    </div>}
    {error && <p className="error" role="alert">{error}</p>}
    {job && <section className="import-result" aria-live="polite">
      <h2>{job.retry_reason === 'interrupted' ? 'Import interrupted' : editionStatus[job.status]}</h2>
      {job.notes?.map((note, index) => <p key={index}>{note}</p>)}
      {job.retry_reason && <>
        <p>{retryMessage[job.retry_reason]}</p>
        <button className="secondary" onClick={retryImport} disabled={busy}>Retry import</button>
      </>}
      {job.retry_at && <p>The worker will retry automatically shortly.</p>}
      <div className="edition-review">
      <section aria-label="Source passages">
        {job.sources?.map(source => <SourceReview key={source.id} id={job.id} source={source} editorKey={key}
          published={job.status === 'published'} outline={outline} draftBusy={busy} saveReview={saveReview} refresh={async () => {
            const updated = await api<Job>('/jobs/' + job.id, { headers })
            setJob(updated)
            setPreview(undefined)
            await refresh()
          }} />)}
      </section>
      {job.status === 'review' && <>
        <section aria-label="Parsed outline">
        {outline.map((topic, index) => <label className="topic-edit" key={job.id + ':' + topic.id}> {topic.id}
          <input aria-label={'Title for ' + topic.id} value={topic.title} onChange={event => setOutline(outline.map(row => row.id === topic.id ? { ...row, title: event.target.value } : row))} />
          <select aria-label={'Parent for ' + topic.id} value={topic.parent ?? ''} onChange={event => setOutline(outline.map(row => row.id === topic.id ? { ...row, parent: event.target.value || null } : row))}>
            <option value="">Top level</option>{outline.slice(0, index).map(row => <option key={row.id} value={row.id}>{row.title}</option>)}
          </select>
          <button type="button" className="icon" aria-label={'Remove ' + topic.title} onClick={() => setOutline(outline.filter(row => row.id !== topic.id).map(row => ({
            ...row, parent: row.parent === topic.id ? topic.parent : row.parent,
            prerequisites: row.prerequisites?.filter(id => id !== topic.id),
          })))}><X size={15} /></button>
          <input aria-label={'Aliases for ' + topic.id} placeholder="Aliases, separated by commas"
            defaultValue={topic.aliases?.join(', ')} onBlur={event => setOutline(rows => rows.map(row => row.id === topic.id
              ? { ...row, aliases: event.target.value.split(',').map(name => name.trim()).filter(Boolean) } : row))} />
          <input aria-label={'Prerequisites for ' + topic.id} placeholder="Prerequisite topic IDs, separated by commas"
            defaultValue={topic.prerequisites?.join(', ')} onBlur={event => setOutline(rows => rows.map(row => row.id === topic.id
              ? { ...row, prerequisites: event.target.value.split(',').map(id => id.trim()).filter(Boolean) } : row))} />
          {coverage && <small>{coverage[topic.id] ? `${coverage[topic.id]} mapped reading passages` : 'No reading linked'}</small>}
        </label>)}
        <button className="secondary" onClick={() => setOutline([...outline, { id: 'topic-' + crypto.randomUUID().slice(0, 8), title: 'New topic', parent: null }])}>Add topic</button>
        </section>
      </>}
      </div>
      {job.status === 'review' && <>
        <div className="review-actions">
          <button className="secondary" onClick={() => saveReview().catch(err => setError((err as Error).message))}
            disabled={busy || !outline.length}>Save draft outline</button>
          <button className="secondary" onClick={previewCoverage} disabled={busy || !outline.length}>Preview topic coverage</button>
          <button className="secondary" onClick={previewChanges} disabled={busy}>Compare with active edition</button>
        </div>
        {comparison && <ChangesPreview changes={comparison} />}
        <details><summary>Add reviewed practice items</summary><label>Question bank JSON<textarea value={items} onChange={event => setItems(event.target.value)} placeholder='[{"skill":"topic-1","prompt":"…","choices":["…","…"],"answer":0,"hint":"…","explanation":"…"}]' /></label></details>
        <button className="primary" disabled={busy || !outline.length} onClick={publish}>Publish edition</button>
      </>}
    </section>}
  </section>
}

import { useEffect, useState } from 'react';
import { api, apiStream, readStored, store } from '../api.js';
import Chat from './Chat.jsx';
import ConceptMap from './ConceptMap.jsx';
import SidePanel from './SidePanel.jsx';
import Assessment from './Assessment.jsx';
import PreviousChats from './PreviousChats.jsx';

const NCERT = 'ncert';

function chapterLabel(chapter) {
  return chapter.title ? `Chapter ${chapter.chapter} · ${chapter.title}` : `Chapter ${chapter.chapter}`;
}

export default function Workspace({ user }) {
  const locationKey = `lesson:${user}`;
  const [selection, setSelection] = useState(() => readStored(locationKey));
  const [courses, setCourses] = useState(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api('/courses', undefined, controller.signal).then((items) => {
      setCourses(items);
      setSelection((saved) => items.some((course) => course.id === saved?.course_id) ? saved : {
        course_id: (items.find((course) => course.concept_count > 0) ?? items[0])?.id,
      });
    }).catch((error) => { if (!controller.signal.aborted) setError(error.message); });
    return () => controller.abort();
  }, [retry]);

  // A new lesson remounts the chat (another course, a previous chat, a new chat); retarget only changes the
  // selection of the chat on screen, after its search scope was moved to another class, subject or chapter.
  const [lessonId, setLessonId] = useState(0);
  function open(next) {
    store(locationKey, next);
    setSelection(next);
    setLessonId((value) => value + 1);
  }
  function retarget(next) {
    store(locationKey, next);
    setSelection(next);
  }

  const course = courses?.find((item) => item.id === selection?.course_id);
  return (
    <main id="main" className="workspace" tabIndex={-1}>
      {!courses ? <section className="status-page">
        <h1>Your study workspace</h1>
        {error ? <><p className="error" role="alert">{error}</p><button onClick={() => { setError(''); setRetry(retry + 1); }}>Retry loading courses</button></> : <p role="status">Loading courses…</p>}
      </section> : !course ? <section className="status-page"><h1>No courses available</h1><p>Ask the project team to add a course.</p></section> : <>
        <div className="course-heading">
          <div><p className="label">{course.id === NCERT ? 'Textbook study' : course.subject}</p><h1>{course.title}</h1></div>
          <label className="course-control">Course<select value={course.id} onChange={(event) => open({ course_id: event.target.value })}>
            {courses.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select></label>
        </div>
        <Lesson key={`${course.id}:${lessonId}`} user={user} course={course} selection={selection} onOpen={open} onRetarget={retarget} />
      </>}
    </main>
  );
}

// The class, subject and chapter form. With a chat open, applying it moves that chat's search scope (the chat and
// its history stay); before the chat has opened, it opens a lesson.
function Scope({ selection, onApply, disabled }) {
  const [grade, setGrade] = useState(selection.grade ?? 10);
  const [subject, setSubject] = useState(selection.subject ?? 'maths');
  const [chapters, setChapters] = useState(null);
  const [chapterIndex, setChapterIndex] = useState('');
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [applyError, setApplyError] = useState('');
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api(`/courses/ncert/chapters?grade=${grade}&subject=${subject}`, undefined, controller.signal).then((rows) => {
      setChapters(rows);
      const selected = rows.findIndex((row) => row.book_code === selection.chapter?.book_code &&
        row.chapter === selection.chapter?.chapter && row.grade === selection.grade && row.subject === selection.subject);
      setChapterIndex(selected < 0 ? '' : String(selected));
    }).catch((error) => { if (!controller.signal.aborted) setError(error.message); });
    return () => controller.abort();
  }, [grade, subject, retry]);

  function resetCatalogue() {
    setChapters(null);
    setChapterIndex('');
    setError('');
  }

  async function submit(event) {
    event.preventDefault();
    const chapter = chapterIndex === '' ? undefined : chapters[Number(chapterIndex)];
    setApplying(true);
    setApplyError('');
    try {
      await onApply({ course_id: NCERT, grade, subject, ...(chapter && { chapter }) });
    } catch (failure) {
      setApplyError(failure.message);
    } finally {
      setApplying(false);
    }
  }

  return (
    <form className="scope" onSubmit={submit}>
      <label>Class<select value={grade} onChange={(event) => { resetCatalogue(); setGrade(Number(event.target.value)); }}>
        {[6, 7, 8, 9, 10].map((value) => <option key={value}>{value}</option>)}
      </select></label>
      <label>Subject<select value={subject} onChange={(event) => { resetCatalogue(); setSubject(event.target.value); }}>
        <option value="maths">Maths</option><option value="science">Science</option>
      </select></label>
      <label className="chapter-control">Chapter<select value={chapterIndex} disabled={!chapters?.length} onChange={(event) => setChapterIndex(event.target.value)}>
        <option value="">All chapters</option>
        {chapters?.map((row, index) => <option key={`${row.book_code}/${row.chapter}`} value={index}>
          {chapterLabel(row)}
        </option>)}
      </select></label>
      <button className="primary" disabled={disabled || applying}>Apply</button>
      {applyError && <div className="inline-error" role="alert">{applyError}</div>}
      {!chapters && !error && <small role="status">Loading chapters…</small>}
      {chapters?.length === 0 && <small>No approved chapters were found for this class and subject.</small>}
      {error && <div className="inline-error" role="alert">Chapter list unavailable. <button type="button" onClick={() => { resetCatalogue(); setRetry(retry + 1); }}>Retry chapters</button></div>}
    </form>
  );
}

// Where the tutor searches the textbooks in this chat, as tags. Removing one widens the search and keeps the chat:
// the chapter goes first (it needs its class and subject), then the class or the subject. Narrowing again needs a
// new lesson from the form above.
function ScopeTags({ sessionId, scope, chapter, disabled, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const tags = [];
  if (scope.grade) tags.push({ key: 'grade', label: `Class ${scope.grade}` });
  if (scope.subject) tags.push({ key: 'subject', label: scope.subject === 'maths' ? 'Maths' : 'Science' });
  if (scope.chapter != null) {
    const same = chapter?.book_code === scope.book_code && chapter?.chapter === scope.chapter;
    tags.push({ key: 'chapter', label: chapterLabel(same ? chapter : scope) });
  }
  const hasChapter = scope.chapter != null;

  async function remove(key) {
    setBusy(true);
    setError('');
    try {
      const next = { ...scope, [key]: null, ...(key === 'chapter' && { book_code: null }) };
      onChange(await api(`/sessions/${sessionId}/scope`, next, undefined, 'PATCH'));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="scope-tags" role="group" aria-label="Where the tutor searches the textbooks">
      <span className="scope-tags-label">Searching</span>
      {tags.length ? tags.map((tag) => <span className="scope-tag" key={tag.key}>
        {tag.label}
        {(tag.key === 'chapter' || !hasChapter) && <button type="button" disabled={disabled || busy}
          aria-label={`Remove ${tag.label} to widen the search`} title="Remove to widen the search"
          onClick={() => remove(tag.key)}>×</button>}
      </span>) : <span className="scope-tag">All classes and subjects</span>}
      {error && <span className="inline-error" role="alert">{error}</span>}
    </div>
  );
}

function sessionKey(user, selection) {
  return JSON.stringify(['session', user, selection.course_id, selection.grade, selection.subject, selection.chapter?.book_code, selection.chapter?.chapter]);
}

function Lesson({ user, course, selection, onOpen, onRetarget }) {
  const isTextbook = course.id === NCERT;
  const scopeName = selection.grade ? `Class ${selection.grade} ${selection.subject === 'maths' ? 'Maths' : 'Science'}${selection.chapter ? ` · ${chapterLabel(selection.chapter)}` : ''}` : 'Classes 6–10 · Maths and Science';
  const key = sessionKey(user, selection);
  const pendingKey = `${key}:pending`;
  const [session, setSession] = useState(null);
  const [concepts, setConcepts] = useState([]);
  const [startupError, setStartupError] = useState('');
  const [startupRetry, setStartupRetry] = useState(0);
  const [progress, setProgress] = useState(null);
  const [progressError, setProgressError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [pending, setPending] = useState(() => readStored(pendingKey));
  const [messageError, setMessageError] = useState('');
  const [canEdit, setCanEdit] = useState(false);
  const [sending, setSending] = useState(false);
  const [steps, setSteps] = useState([]);       // what each backend layer reported for the turn in progress
  const [mode, setMode] = useState('chat');

  function savePending(value) {
    store(pendingKey, value);
    setPending(value);
  }

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    async function start() {
      const rows = isTextbook ? [] : await api(`/courses/${encodeURIComponent(course.id)}/concepts`, undefined, signal);
      const saved = readStored(key);
      let opened;
      if (selection.session_id || saved) {
        try {
          const existing = await api(`/sessions/${selection.session_id || saved}`, undefined, signal);
          if (existing.course_id === course.id && existing.learner_id === user) opened = existing;
        } catch (error) {
          if (error.status !== 404 || selection.session_id) throw error;
        }
      }
      opened ??= await api('/sessions', selection, signal);
      if (signal.aborted) return;
      const unsent = readStored(pendingKey);
      if (unsent && (saved !== opened.session_id || opened.history.some((turn) => turn.request_id === unsent.request_id))) savePending(null);
      store(key, opened.session_id);
      setConcepts(rows);
      setSession(opened);
    }
    start().catch((error) => { if (!signal.aborted) setStartupError(error.message); });
    return () => controller.abort();
  }, [startupRetry]);

  useEffect(() => {
    if (isTextbook) return;          // textbook lessons show mastery by subject instead (loaded below)
    const controller = new AbortController();
    setProgressError('');
    const path = `/learners/${encodeURIComponent(user)}/progress?course_id=${encodeURIComponent(course.id)}`;
    api(path, undefined, controller.signal)
      .then(setProgress).catch((error) => { if (!controller.signal.aborted) setProgressError(error.message); });
    return () => controller.abort();
  }, [refresh]);

  // The learning graph with this learner's mastery, for the class and subject of the lesson: next and review lists.
  const [studyGraph, setStudyGraph] = useState(null);
  const [studyError, setStudyError] = useState('');
  // Where the learner is across chats: the last open topic and the detour above it.
  const [learnerState, setLearnerState] = useState(null);
  const [learnerStateError, setLearnerStateError] = useState('');
  // Mastery in every class and subject the learner has checked answers in, with each chapter.
  const [mastery, setMastery] = useState(null);
  const [masteryError, setMasteryError] = useState('');
  useEffect(() => {
    if (!isTextbook) return;
    const controller = new AbortController();
    const learner = `/learners/${encodeURIComponent(user)}`;
    setLearnerStateError('');
    setMasteryError('');
    api(`${learner}/state`, undefined, controller.signal)
      .then(setLearnerState).catch((error) => { if (!controller.signal.aborted) setLearnerStateError(error.message); });
    api(`${learner}/mastery`, undefined, controller.signal)
      .then(setMastery).catch((error) => { if (!controller.signal.aborted) setMasteryError(error.message); });
    if (selection.grade && selection.subject) {
      setStudyError('');
      api(`${learner}/graph?grade=${selection.grade}&subject=${selection.subject}`, undefined, controller.signal)
        .then(setStudyGraph).catch((error) => { if (!controller.signal.aborted) setStudyError(error.message); });
    }
    return () => controller.abort();
  }, [refresh]);

  const refreshProgress = () => setRefresh((value) => value + 1);

  async function send(message) {
    if (sending || !session) return;
    savePending(message);
    setMessageError('');
    setCanEdit(false);
    setSending(true);
    setSteps([]);
    const seen = [];
    try {
      const reply = await apiStream(`/sessions/${session.session_id}/messages`, message, (step) => {
        seen.push(step);
        setSteps([...seen]);
      });
      setSession((current) => ({
        ...current, current_concept: reply.concept_id ?? current.current_concept,
        history: [...current.history, { role: 'learner', text: message.text },
          { role: 'tutor', text: reply.reply, detail: reply, request_id: message.request_id, steps: seen }],
      }));
      savePending(null);
      refreshProgress();
      if (isTextbook) setTimeout(refreshProgress, 5000);   // answers are judged in the background after the reply
    } catch (error) {
      setMessageError(error.message);
      setCanEdit([400, 404, 409, 422].includes(error.status));
    } finally {
      setSending(false);
    }
  }

  function startTurn(text, options = {}) {
    if (!pending && !sending && session) send({ text, request_id: crypto.randomUUID(), ...options });
  }

  // The form's class, subject and chapter become this chat's search scope; the chat stays on screen.
  async function applyScope(next) {
    if (!session) return onOpen(next);
    const scope = { grade: next.grade, subject: next.subject,
      book_code: next.chapter?.book_code ?? null, chapter: next.chapter?.chapter ?? null };
    const saved = await api(`/sessions/${session.session_id}/scope`, scope, undefined, 'PATCH');
    store(sessionKey(user, next), session.session_id);   // this selection now reopens this chat
    setSession((current) => ({ ...current, scope: saved }));
    onRetarget({ ...next, session_id: session.session_id });
    refreshProgress();                                   // the learner graph is per class and subject
  }

  // A topic from the chapter's own list: working in that chapter again, so the chapter's scope tags come back if
  // the learner removed any. (Side-panel picks such as next, review or graph concepts cross chapters on purpose and
  // leave the scope alone.) The chapter is also named in the turn, so the topic opens even if restoring fails.
  async function openChapterTopic(topic, label) {
    if (pending || sending || !session) return;
    const chapter = selection.chapter;
    const where = chapter && { grade: chapter.grade, subject: chapter.subject, book_code: chapter.book_code, chapter: chapter.chapter };
    const scope = session.scope ?? {};
    if (where && Object.keys(where).some((field) => scope[field] !== where[field])) {
      try {
        const saved = await api(`/sessions/${session.session_id}/scope`, where, undefined, 'PATCH');
        setSession((current) => ({ ...current, scope: saved }));
      } catch {
        // the tags stay as they were; the topic still opens below
      }
    }
    startTurn(`Help me understand ${label}.`.slice(0, 2000), { new_topic: true, topic_heading: topic, ...(where && { topic_chapter: where }) });
  }

  async function resume(item, signal) {
    const { scope } = item;
    const next = { course_id: item.course_id, grade: scope.grade, subject: scope.subject, session_id: item.session_id };
    if (scope.chapter != null) {
      const chapters = await api(`/courses/ncert/chapters?grade=${scope.grade}&subject=${scope.subject}`, undefined, signal);
      next.chapter = chapters.find((chapter) => chapter.chapter === scope.chapter && chapter.book_code === scope.book_code) ?? scope;
    }
    const target = sessionKey(user, next);
    if (readStored(target + ':pending') && readStored(target) !== item.session_id) {
      throw new Error('Finish retrying the pending message in that lesson before switching chats.');
    }
    if (!signal.aborted) onOpen(next);
  }

  return (<>
    {isTextbook && <Scope key={JSON.stringify([selection.grade, selection.subject, selection.chapter?.book_code, selection.chapter?.chapter])}
      selection={selection} onApply={applyScope} disabled={Boolean(pending) || sending} />}
    <div className="lesson-grid">
      <ConceptMap concepts={concepts} currentId={session?.current_concept} topics={selection.chapter?.topics} topicLabels={selection.chapter?.topic_labels}
        isTextbook={isTextbook} scopeName={scopeName} disabled={!session || Boolean(pending) || mode !== 'chat'}
        onPick={(concept) => startTurn(`Help me with ${concept.name}.`, { concept_id: concept.id, new_topic: true })}
        onTopic={(topic, label) => openChapterTopic(topic, label)} />
      <section className="study">
        <nav className="view-switch" aria-label="Study mode">
          <button type="button" aria-pressed={mode === 'chat'} onClick={() => setMode('chat')}>Tutor</button>
          {isTextbook && <span className="mode-note muted">Answers you send update your mastery</span>}
          {!isTextbook && <><button type="button" aria-pressed={mode === 'practice'} disabled={!session} onClick={() => setMode('practice')}>Practice</button>
            <button type="button" aria-pressed={mode === 'diagnostic'} disabled={!session} onClick={() => setMode('diagnostic')}>Diagnostic</button></>}
          <PreviousChats current={session?.session_id} onCurrent={() => setMode('chat')} onResume={resume}
            onNew={async (signal) => {
              const created = await api('/sessions', selection, signal);
              if (!signal.aborted) onOpen({ ...selection, session_id: created.session_id });
            }} disabled={Boolean(pending) || sending} />
        </nav>
        <div hidden={mode !== 'chat'} className="chat-view">
          {isTextbook && session?.scope && <ScopeTags sessionId={session.session_id} scope={session.scope}
            chapter={selection.chapter} disabled={Boolean(pending) || sending}
            onChange={(scope) => setSession((current) => ({ ...current, scope }))} />}
          <Chat session={session} pending={pending} sending={sending} steps={steps} startupError={startupError} messageError={messageError}
            isTextbook={isTextbook} onSend={startTurn}
            onRetryStart={() => { setStartupError(''); setStartupRetry(startupRetry + 1); }}
            onRetry={() => send(pending)} onEdit={canEdit ? () => { savePending(null); setMessageError(''); } : null} />
        </div>
        {mode !== 'chat' && session && <Assessment key={mode} sessionId={session.session_id} mode={mode}
          concepts={concepts} currentId={session.current_concept} onGraded={refreshProgress} />}
      </section>
      <SidePanel selection={selection} isTextbook={isTextbook} progress={progress} progressError={progressError} onRetry={refreshProgress}
        studyGraph={studyGraph} studyError={studyError} learnerState={learnerState} learnerStateError={learnerStateError}
        mastery={mastery} masteryError={masteryError}
        sessionId={session?.session_id} pickDisabled={!session || Boolean(pending) || sending}
        onOpenConcept={(concept) => { setMode('chat'); startTurn(`Help me understand ${concept.name}.`.slice(0, 2000), { new_topic: true, graph_concept: concept.id }); }}
        onOpenTopic={(topic) => { setMode('chat'); startTurn(`Help me understand ${topic.heading}.`.slice(0, 2000), { new_topic: true, topic_heading: topic.heading, topic_chapter: topic.chapter }); }}
        onResume={() => { setMode('chat'); startTurn('Continue where I left off.', { resume: true }); }} />
    </div>
  </>);
}

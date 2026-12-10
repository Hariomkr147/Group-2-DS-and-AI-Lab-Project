import type { components } from './schema'

export const ACTIVE_PROFILE = 'study-desk-learner'
export const SAVED_PROFILES = 'study-desk-saved-profiles'
export const PROFILE_RESET = 'study-desk-profile-reset'

export type Topic = {
  id: string;
  title: string;
  parent?: string | null;
  aliases?: string[];
  prerequisites?: string[];
}
export type Pack = { id: string; title: string; active: string | null; owned: boolean; edition: string; language: string; outline: Topic[]; readings: number }
export type SavedEdition = { version: string; edition: string; language: string; session: string; readings: number }
export type SavedChat = { id: string; version: string; edition: string; language: string; created_at: string; title: string | null; readings: number }
export type ChatHistory = { chats: SavedChat[]; has_more: boolean }
export type Citation = { id: string; title: string; locator: string; effective?: string | null; expires?: string | null }
export type Source = components['schemas']['SourcePreview']
export type SafetySupport = { status: 'safety_support'; safety_kind: 'self_harm' | 'harm_to_others'; text: string }
export type Answer = {
  status: string; text: string; paragraphs: { text: string; passage_ids: string[] }[];
  citations: Citation[]; scope?: string; switch_pack?: { id: string; title: string };
  retry_token?: string; retry_at?: string; automatic_retry_at?: string;
  recheck_available?: boolean;
  evidence_as_of?: string;
  safety_kind?: SafetySupport['safety_kind'];
}
export type Turn = { request: string; question: string; result?: Answer; reported?: string | null; stage?: string; retrying?: boolean }
export type EssayReview = {
  essay_review: true;
  counted: false;
  feedback_status: 'checked' | 'self_review';
  explanation: string;
  criteria: { title: string; standard: string; citation: Citation; observation?: string; next_step?: string }[];
}
export type Item = { id: string; skill: string; prompt: string; choices: string[]; numeric: boolean; essay: boolean;
  completed: boolean; assisted: boolean; opportunities: number; saved_essay?: { feedback: EssayReview; response: string } | null }
export type Diagnostic = { status: 'offered' | 'active' | 'complete' | 'skipped' | 'unavailable'; item_ids: string[] }
export type Recommendation = { item: string; skill: string; reason: string }
export type Session = { version: string; outline: Topic[]; messages: Turn[]; items: Item[]; coverage: Record<string, number>;
  diagnostic: Diagnostic; recommendation: Recommendation | null }
export type Graded = { correct: boolean; explanation: string; counted: boolean }
export type Progress = { pack: string; title: string; edition: string; topic: string; skill: string; opportunities: number; probability: number | null; recent: boolean[]; estimate_possible: boolean }

let profile: Promise<string> | undefined

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}

function getToken() {
  const saved = localStorage.getItem(ACTIVE_PROFILE)
  if (saved) return Promise.resolve(saved)
  profile ??= fetch('/v1/learners', { method: 'POST' }).then(async response => {
    if (!response.ok) throw new Error('Could not start a learner profile.')
    const { token } = await response.json()
    localStorage.setItem(ACTIVE_PROFILE, token)
    return token as string
  }).catch(error => {
    profile = undefined
    throw error
  })
  return profile
}

export async function request(path: string, init: RequestInit = {}, retry = true) {
  const headers = new Headers(init.headers)
  const token = await getToken()
  headers.set('X-Study-Learner', token)
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  const response = await fetch('/v1' + path, { ...init, headers })
  if (response.ok) return response
  const problem = await response.json().catch(() => null)
  // A Hugging Face sign-in failure can also return 401. Only the app can reject a learner profile.
  if (response.status === 401 && retry &&
    (problem?.detail === 'This learner profile is unavailable.' || problem?.detail === 'Start a learner profile.')) {
    if (localStorage.getItem(ACTIVE_PROFILE) === token) {
      localStorage.removeItem(ACTIVE_PROFILE)
      profile = undefined
      const saved = localStorage.getItem(SAVED_PROFILES)
      if (saved) {
        try {
          const profiles: unknown = JSON.parse(saved)
          if (Array.isArray(profiles)) localStorage.setItem(SAVED_PROFILES, JSON.stringify(profiles.filter(row => row?.token !== token)))
        } catch { /* Ignore an unreadable saved-profile list. */ }
      }
      sessionStorage.setItem(PROFILE_RESET, '1')
    }
    return request(path, init, false)
  }
  throw new ApiError(typeof problem?.detail === 'string' ? problem.detail : 'The request could not be completed.', response.status)
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json()
}

export async function watchTurnProgress(path: string, signal: AbortSignal, onStage: (stage: string) => void) {
  const response = await request(path, { signal, headers: { Accept: 'text/event-stream' } })
  const reader = response.body?.getReader()
  if (!reader) return
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read()
      if (done) return
      pending += decoder.decode(value, { stream: true })
      let boundary = pending.indexOf('\n\n')
      while (boundary !== -1) {
        const event = pending.slice(0, boundary)
        pending = pending.slice(boundary + 2)
        if (event.startsWith('data: ')) onStage(event.slice(6))
        boundary = pending.indexOf('\n\n')
      }
    }
  } finally { reader.releaseLock() }
}

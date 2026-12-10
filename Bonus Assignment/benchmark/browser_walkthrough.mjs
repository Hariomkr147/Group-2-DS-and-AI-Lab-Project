import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'

const origin = process.argv[2] || 'http://127.0.0.1:8041'
const output = process.argv[3] || 'benchmark/results/browser'
const mainCitation = { id: '1dcb8554-22e6-4365-9ec7-88d20f05382f', title: 'Conditional probability · Worked example', locator: 'Page 7' }
const missingCitation = { id: '1dcb8554-22e6-4365-9ec7-88d20f053820', title: 'Withdrawn example', locator: 'Page 8' }
const hindi = 'सशर्त प्रायिकता में हम पहले दिए गए समूह को देखते हैं। उसके भीतर कितने परिणाम दोनों घटनाओं से मेल खाते हैं, उन्हीं की गिनती करके अंश बनाते हैं।'
const passage = [
  'For a conditional probability, count only the outcomes in the given group. The denominator is the size of that group.',
  String.raw`$$
P(A\mid B)=\frac{P(A\cap B)}{P(B)}=\frac{\sum_{i=1}^{n}\mathbb{1}_{A\cap B}(x_i)}{\sum_{i=1}^{n}\mathbb{1}_{B}(x_i)}
$$`,
  '| Population | Joint observations | Conditional fraction |\n' +
  '| --- | ---: | ---: |\n' +
  '| Flagged parts | 12 | 12 / 30 |\n' +
  '| All inspected parts | 12 | Outside the condition |',
  Array(5).fill(hindi).join(' '),
  'Each line of the table uses a different population. The second line illustrates why the whole laboratory batch gives a different result.',
].join('\n\n')

async function loadDesk(page) {
  await page.goto(origin)
  const picker = page.locator('#packs')
  await picker.locator('option', { hasText: 'IITM BS · Statistics' }).waitFor({ state: 'attached' })
  assert.equal(await page.locator('input[type=file]').count(), 0)
  if ((await picker.locator('option:checked').textContent()).includes('IITM BS · Statistics')) return
  const choice = page.getByRole('button', { name: 'IITM BS · Statistics', exact: true })
  if (await choice.isVisible()) {
    await choice.click()
    return
  }
  if (await picker.isHidden()) await page.getByRole('button', { name: 'Toggle course outline' }).click()
  await picker.selectOption({ label: 'IITM BS · Statistics' })
}

async function ask(page, question) {
  const input = page.getByRole('textbox', { name: 'Your question' })
  await input.fill(question)
  await page.waitForFunction(() => !document.querySelector('button.send')?.disabled)
  await input.press('Enter')
}

async function openCitation(page, cite) {
  await cite.scrollIntoViewIfNeeded()
  await cite.focus()
  const before = await page.locator('.study-scroll').evaluate(node => node.scrollTop)
  await cite.press('Enter')
  await page.locator('.source blockquote').waitFor()
  assert.equal(await cite.getAttribute('aria-expanded'), 'true')
  assert(await page.getByRole('button', { name: 'Close source' }).evaluate(node => node === document.activeElement))
  return before
}

async function closeCitation(page, cite, before) {
  await page.keyboard.press('Escape')
  await page.locator('.source').waitFor({ state: 'hidden' })
  await page.waitForFunction(() => document.activeElement?.matches('.cite'))
  assert(await cite.evaluate(node => node === document.activeElement))
  const after = await page.locator('.study-scroll').evaluate(node => node.scrollTop)
  assert(Math.abs(before - after) < 2, `Study scroll moved from ${before} to ${after}`)
}

async function practice(page, width) {
  if (width <= 700) await page.getByRole('button', { name: 'Toggle course outline' }).click()
  await page.getByRole('button', { name: 'Mean, median and outliers', exact: true }).click()
  await page.getByRole('button', { name: 'Practice', exact: true }).click()
  await page.getByText('Practice question', { exact: true }).waitFor()
  const firstQuestion = page.locator('.practice h1')
  if ((await firstQuestion.textContent()).includes('Find the new mean')) {
    await page.getByPlaceholder('Use a decimal, fraction or percentage').fill('44')
  } else {
    await page.getByRole('radio', { name: 'Median', exact: true }).check()
  }
  const submit = page.getByRole('button', { name: 'Submit answer' })
  await submit.focus()
  await submit.press('Enter')
  const heading = page.getByRole('heading', { name: 'Correct', exact: true })
  await heading.waitFor()
  assert(await heading.evaluate(node => node === document.activeElement))
  await page.keyboard.press('Tab')
  assert(await page.getByRole('button', { name: 'Next question' }).evaluate(node => node === document.activeElement))
}

async function richResponse(page, ready) {
  await page.route('**/v1/sessions/*/messages', async route => {
    if (route.request().method() !== 'POST') return route.continue()
    await ready
    return route.fulfill({ json: {
      status: 'answered', text: '', scope: 'direct', models: { guard: 'fixture', writer: 'fixture', prompt: 'fixture' },
      citations: [mainCitation, missingCitation], paragraphs: [
        { text: passage, passage_ids: [mainCitation.id] },
        { text: 'Check the denominator against the event stated in the question. '.repeat(16), passage_ids: [missingCitation.id] },
      ],
    } })
  })
  await page.route('**/v1/sessions/*/messages/*/progress', route => route.fulfill({
    contentType: 'text/event-stream', body: 'data: verify\n\n',
  }))
  await page.route('**/v1/citations/' + mainCitation.id, route => route.fulfill({ json: {
    ...mainCitation, body: passage, filename: 'fixture.md', url: null,
  } }))
  await page.route('**/v1/citations/' + missingCitation.id, route => route.fulfill({ status: 404, json: { detail: 'This resource is unavailable.' } }))
}

async function verifyStatus(page, selector, expected) {
  await page.getByRole('status').filter({ hasText: expected }).waitFor()
  const client = await page.context().newCDPSession(page)
  try {
    const { root } = await client.send('DOM.getDocument')
    const { nodeId } = await client.send('DOM.querySelector', { nodeId: root.nodeId, selector })
    const { nodes } = await client.send('Accessibility.getPartialAXTree', { nodeId })
    const status = nodes[0]
    assert.equal(status.role.value, 'status')
    assert.equal(status.properties.find(property => property.name === 'live')?.value.value, 'polite')
    assert.equal(status.properties.find(property => property.name === 'atomic')?.value.value, true)
    assert(nodes.some(node => node.role.value === 'StaticText' && node.name.value === expected))
  } finally { await client.detach() }
}

async function verifyReplyNavigation(page) {
  const composer = page.getByRole('textbox', { name: 'Your question' })
  assert(await composer.evaluate(node => node === document.activeElement))
  assert.equal(await page.locator('.thread').getAttribute('aria-live'), null)
  await page.keyboard.press('Tab')
  const jump = page.getByRole('link', { name: 'Read latest reply' })
  assert(await jump.evaluate(node => node === document.activeElement))
  await page.keyboard.press('Enter')
  assert(await page.getByRole('group', { name: 'Tutor reply' }).evaluate(node => node === document.activeElement))
}

async function verifyModal(page) {
  await page.getByRole('button', { name: 'Expand reader' }).click()
  const dialog = page.getByRole('dialog', { name: 'Source reader' })
  assert.equal(await dialog.getAttribute('aria-modal'), 'true')
  assert(await page.locator('.skip,header.top,main#study,aside.outline').evaluateAll(nodes => nodes.every(node => node.inert)))
  const shrink = dialog.getByRole('button', { name: 'Shrink reader' })
  const last = dialog.locator('button:not([disabled]),a[href],[tabindex="0"]').last()
  await shrink.focus()
  await page.keyboard.press('Shift+Tab')
  assert(await last.evaluate(node => node === document.activeElement))
  await page.keyboard.press('Tab')
  assert(await shrink.evaluate(node => node === document.activeElement))
}

async function verifyCooldownRetry(page, cancel) {
  const start = new Date()
  const retryAt = new Date(start.getTime() + 60_000).toISOString()
  const automaticRetryAt = new Date(start.getTime() + 70_000).toISOString()
  const token = 'b7b47cec-8ed6-41db-bf2a-1d3319775a07'
  const releaseReply = Promise.withResolvers()
  let messagesUrl
  let failedRequest
  let retries = 0
  await page.clock.install({ time: start })
  await page.route('**/v1/sessions/*/messages', async route => {
    if (route.request().method() !== 'POST') return route.continue()
    messagesUrl = route.request().url()
    failedRequest = route.request().postDataJSON().request
    return route.fulfill({ json: { status: 'model_unavailable', text: 'The tutor is busy.', citations: [mainCitation],
      paragraphs: [], retry_at: retryAt, automatic_retry_at: automaticRetryAt, retry_token: token } })
  })
  await page.route('**/v1/sessions/*/messages/*/progress*', route => route.fulfill({
    contentType: 'text/event-stream', body: 'data: verify\n\n',
  }))
  await page.route('**/v1/sessions/*/messages/*/retry', async route => {
    retries++
    await releaseReply.promise
    return route.fulfill({ json: { status: 'answered', text: '', citations: [mainCitation],
      paragraphs: [{ text: 'Count only the outcomes in the given group.', passage_ids: [mainCitation.id] }] } })
  })
  await loadDesk(page)
  await ask(page, 'How do I choose the denominator for conditional probability?')
  const schedule = page.getByRole('button', { name: 'Retry when available' })
  await schedule.press('Enter')
  const scheduled = page.getByRole('button', { name: 'Cancel scheduled retry' })
  await scheduled.waitFor()
  await page.getByText(/Automatic retry after/).waitFor()
  assert(await scheduled.evaluate(node => node === document.activeElement))
  assert.equal(retries, 0)
  if (cancel) await scheduled.press('Enter')
  const retryArrived = page.waitForRequest(request => request.url().endsWith('/retry') && request.method() === 'POST')
  await page.clock.fastForward(61_000)
  assert.equal(retries, 0)
  if (cancel) {
    const manual = page.getByRole('button', { name: 'Retry answer', exact: true })
    await manual.waitFor()
    assert.equal(retries, 0)
    await manual.press('Enter')
  } else await page.clock.fastForward(10_000)
  await page.getByRole('button', { name: 'Retrying answer' }).waitFor()
  const retried = await retryArrived
  assert.equal(retried.url(), `${messagesUrl}/${failedRequest}/retry`)
  assert.deepEqual(retried.postDataJSON(), { token })
  assert.equal(retries, 1)
  const reply = page.getByRole('group', { name: 'Tutor reply' })
  assert.equal(await reply.getByRole('button', { name: /Read Conditional probability/ }).count(), 1)
  releaseReply.resolve()
  await reply.getByText('Count only the outcomes in the given group.').waitFor()
  assert(await reply.evaluate(node => node === document.activeElement))
  assert.equal(await page.locator('.thread article').count(), 1)
  await page.clock.fastForward(120_000)
  assert.equal(retries, 1)
}

await mkdir(output, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.TUTOR_CHROMIUM_PATH })
const results = []
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: width < 700 ? 'reduce' : 'no-preference' })
    await loadDesk(page)
    await ask(page, 'Why does one unusually high income change the mean?')
    const cite = page.locator('.thread .cite').first()
    const before = await openCitation(page, cite)
    if (width < 700) await verifyModal(page)
    await closeCitation(page, cite, before)
    await practice(page, width)
    results.push({ width, live: 'ask, open citation, restore focus, keyboard submit and feedback focus' })
    await page.close()
  }
  for (const width of [1440, 1024, 768, 390, 320]) {
    const reduced = width <= 390
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: reduced ? 'reduce' : 'no-preference' })
    const pageErrors = []
    page.on('pageerror', error => pageErrors.push(error.message))
    const ready = Promise.withResolvers()
    await richResponse(page, ready.promise)
    await loadDesk(page)
    await ask(page, 'How do I choose the denominator for conditional probability?')
    try {
      await verifyStatus(page, '#study-status', 'Verifying the explanation and citations…')
    } finally { ready.resolve() }
    await verifyStatus(page, '#study-status', 'Reply ready. Use Read latest reply to review it.')
    await verifyReplyNavigation(page)
    const cite = page.getByRole('button', { name: /Read Conditional probability/ })
    const before = await openCitation(page, cite)
    await verifyStatus(page, '#source-reader [role=status]', 'Source passage ready.')
    if (reduced) await verifyModal(page)
    else assert.equal(await page.getByRole('button', { name: 'Expand reader' }).count(), 0)
    const content = page.locator('.source-content')
    assert.equal(await content.getByRole('table').count(), 1)
    assert.equal(await content.locator('.katex-display math').count(), 1)
    assert.equal(await content.locator('.katex-display').getAttribute('tabindex'), '0')
    assert((await content.textContent()).includes(hindi))
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert(await page.locator('header.top button').evaluateAll(nodes => nodes.every(node => {
      const rect = node.getBoundingClientRect()
      return !rect.width || (rect.left >= 0 && rect.right <= innerWidth)
    })))
    assert(await content.evaluate(node => node.scrollWidth <= node.clientWidth))
    assert((await page.getByRole('button', { name: 'Close source' }).boundingBox()).height >= 44)
    if ([1440, 390].includes(width)) {
      await page.locator('.source').evaluate(node => { node.scrollTop = 0 })
      await page.screenshot({ path: join(output, `citation-${width}.png`), animations: 'disabled' })
    }
    if (width === 390) {
      await page.setViewportSize({ width: 844, height: 390 })
      await page.getByRole('dialog', { name: 'Source reader' }).waitFor({ state: 'hidden' })
      assert(await page.getByRole('button', { name: 'Close source' }).evaluate(node => node === document.activeElement))
      await page.setViewportSize({ width, height: 850 })
    }
    await closeCitation(page, cite, before)
    const withdrawn = page.getByRole('button', { name: /Read Withdrawn example/ })
    await withdrawn.click()
    await page.locator('.source').getByRole('alert').filter({ hasText: 'This resource is unavailable.' }).waitFor()
    await page.keyboard.press('Escape')
    await page.locator('.source').waitFor({ state: 'hidden' })
    await page.locator('.study-scroll').evaluate(node => { node.scrollTop = node.scrollHeight })
    await page.getByRole('button', { name: 'Practice', exact: true }).click()
    await page.getByText('Practice question', { exact: true }).waitFor()
    assert.equal(await page.locator('.study-scroll').evaluate(node => node.scrollTop), 0)
    assert.deepEqual(pageErrors, [])
    results.push({ width, reducedMotion: reduced, fixture: 'equation, Hindi, table, missing source, practice at top',
      accessibilityTree: 'polite atomic status for streamed progress, reply ready and source loaded, keyboard reply jump' })
    await page.close()
  }
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: 'reduce' })
    const cancel = width === 390
    await verifyCooldownRetry(page, cancel)
    results.push({ width, cooldown: cancel ? 'cancel and retry manually' : 'scheduled retry at the deadline',
      readingLinkAvailableDuringRetry: true, sameTurnAndToken: true, keyboardFocusRestored: true })
    await page.close()
  }
  await writeFile(join(output, 'results.json'), JSON.stringify(results, null, 2) + '\n')
  console.log(`Verified ${results.length} browser journeys. Results saved to ${output}.`)
} finally {
  await browser.close()
}

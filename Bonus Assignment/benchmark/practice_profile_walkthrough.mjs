import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const origin = new URL(process.argv[2] || 'http://127.0.0.1:8047').origin
const packName = process.argv[3] || 'IITM BS · Statistics'
const topicName = process.argv[4] || 'Mean, median and outliers'
const hostedToken = process.env.STUDY_DESK_TEST_HF_TOKEN
const browser = await chromium.launch()

async function openDesk(width) {
  const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: 'reduce' })
  if (hostedToken) {
    assert.equal(origin, 'https://21f1006125-universal-study-desk.hf.space')
    await page.route(url => url.origin === origin, route => route.continue({
      headers: { ...route.request().headers(), authorization: `Bearer ${hostedToken}` },
    }))
  }
  await page.goto(origin)
  await page.getByRole('button', { name: packName, exact: true }).waitFor()
  return page
}

function openProgress(page) {
  return page.getByRole('button', { name: 'Progress', exact: true }).click()
}

function devices(page) {
  return page.locator('details').filter({ hasText: 'Study on another browser' })
}

function sharing(page) {
  return page.locator('details').filter({ hasText: 'Practice data sharing' })
}

async function submit(page) {
  const number = page.getByPlaceholder('Use a decimal, fraction or percentage')
  if (await number.isVisible()) await number.fill('0')
  else await page.getByRole('radio').first().check()
  const result = page.waitForResponse(response => response.request().method() === 'POST' && response.url().endsWith('/attempts'))
  await page.getByRole('button', { name: 'Submit answer' }).click()
  const res = await result
  assert(res.ok())
  await page.locator('.feedback').waitFor()
  return res.json()
}

try {
  const original = await openDesk(1440)
  await original.getByRole('button', { name: packName, exact: true }).click()
  await original.locator('.lessons').getByRole('button', { name: topicName, exact: true }).click()
  const composer = original.getByRole('textbox', { name: 'Your question' })
  await composer.fill('A draft for Ask mode.')
  await original.getByRole('button', { name: 'Practice', exact: true }).click()
  await original.getByText('4 of 4 unanswered', { exact: true }).waitFor()
  assert.equal(await composer.inputValue(), '')
  await original.getByRole('button', { name: 'Ask', exact: true }).click()
  assert.equal(await composer.inputValue(), 'A draft for Ask mode.')
  await original.getByRole('button', { name: 'Practice', exact: true }).click()

  for (let attempts = 1; attempts <= 3; attempts += 1) {
    assert.equal((await submit(original)).counted, true)
    await original.getByText('This answer counts toward your mastery estimate.').waitFor()
    await openProgress(original)
    await original.getByText(`${attempts} unassisted ${attempts === 1 ? 'attempt' : 'attempts'}`, { exact: true }).waitFor()
    assert.equal(await original.getByRole('meter').count(), attempts === 3 ? 1 : 0)
    await original.getByRole('button', { name: 'Return to practice' }).click()
    await original.getByRole('button', { name: 'Next question' }).click()
  }

  await original.getByRole('button', { name: 'Show hint' }).click()
  const hint = original.locator('.practice-hint')
  await hint.waitFor()
  assert(await hint.textContent().then(text => text.length > 12))
  assert.equal((await submit(original)).counted, false)
  await openProgress(original)
  await original.getByText('3 unassisted attempts', { exact: true }).waitFor()
  const estimate = await original.getByRole('meter').getAttribute('value')
  assert(estimate && Number(estimate) > 0)

  await sharing(original).locator('summary').click()
  await original.getByText('Practice sharing is off.', { exact: true }).waitFor()
  await original.getByRole('button', { name: 'Share future practice results' }).click()
  await original.getByText('Practice sharing is on.', { exact: true }).waitFor()
  await devices(original).locator('summary').click()
  await original.getByRole('button', { name: 'Create one-time code' }).click()
  const linkCode = original.getByRole('textbox', { name: 'Link code', exact: true })
  await linkCode.waitFor()
  const code = await linkCode.inputValue()
  await original.getByRole('button', { name: 'Copy code', exact: true }).click()
  await original.getByText(/One-time code copied|The code is selected/).waitFor()

  const second = await openDesk(390)
  await openProgress(second)
  await second.getByText('Answer a practice question without a hint to start tracking mastery.').waitFor()
  await devices(second).locator('summary').click()
  await second.getByLabel('Code from another browser').fill(code)
  await second.getByLabel('Name this browser').fill('Verification browser')
  await Promise.all([
    second.waitForEvent('load'),
    second.getByRole('button', { name: 'Connect this browser' }).click(),
  ])

  await openProgress(second)
  await second.getByText('3 unassisted attempts').waitFor()
  assert.equal(await second.getByRole('meter').getAttribute('value'), estimate)
  await sharing(second).locator('summary').click()
  await second.getByText('Practice sharing is on.', { exact: true }).waitFor()
  await second.getByRole('button', { name: 'Stop sharing practice results' }).click()
  await second.getByText('Practice sharing is off.', { exact: true }).waitFor()
  await devices(second).locator('summary').click()
  await second.getByLabel('Code from another browser').fill(code)
  await second.getByLabel('Name this browser').fill('Verification browser')
  await second.getByRole('button', { name: 'Connect this browser' }).click()
  await second.getByRole('alert').filter({ hasText: 'This code has expired, was already used, or was replaced.' }).waitFor()

  await original.getByRole('button', { name: 'Refresh linked browsers' }).click()
  await original.getByRole('button', { name: 'Remove access for Verification browser' }).click()
  await original.getByText('Access removed for Verification browser.').waitFor()
  await second.reload()
  await openProgress(second)
  await second.getByText('Answer a practice question without a hint to start tracking mastery.').waitFor()
  await devices(second).locator('summary').click()
  await second.getByText('The previous profile became unavailable. This browser is using a separate profile.').waitFor()
  await original.reload()
  await openProgress(original)
  await original.getByRole('meter').waitFor()
  assert.equal(await original.getByRole('meter').getAttribute('value'), estimate)
  await sharing(original).locator('summary').click()
  await original.getByText('Practice sharing is off.', { exact: true }).waitFor()

  console.log(`Verified practice, hints, mastery, browser linking, revocation and sharing for ${packName}.`)
} finally {
  await browser.close()
}

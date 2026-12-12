import { expect, test } from '@playwright/test'

test('owner creates, collects, edits and deletes a watch', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Email', { exact: true }).fill(process.env.FARERADAR_E2E_EMAIL ?? 'owner@example.test')
  await page.getByLabel('Password', { exact: true }).fill(process.env.FARERADAR_E2E_PASSWORD ?? 'temporary test password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Demo mode · Fares are synthetic')).toBeVisible()
  await page.getByRole('link', { name: 'Advanced options' }).click()
  await page.getByLabel('Origin airport').fill('ADL')
  await page.getByLabel('Destination airport').fill('MEL')
  const travel = new Date()
  travel.setUTCDate(travel.getUTCDate() + 21 + Date.now() % 300)
  await page.getByLabel('Departure', { exact: true }).fill(travel.toISOString().slice(0, 10))
  await page.getByLabel('Target total in selected currency').fill('1000')
  const inbox = process.env.FARERADAR_E2E_MAIL
  const messages = async () => {
    if (!inbox) return []
    const response = await page.request.get(inbox + '/api/v1/messages')
    return (await response.json()).messages as { ID: string; Subject: string }[]
  }
  const priorMessages = new Set((await messages()).map(message => message.ID))
  await page.getByRole('button', { name: 'Save watch' }).click()
  await expect(page.getByRole('heading', { name: 'ADL → MEL' })).toBeVisible()
  const table = page.getByRole('table', { name: 'Matching flights' })
  const flights = table.locator('tbody tr')
  await expect(flights).toHaveCount(1, { timeout: 25_000 })
  await expect(flights.first()).toContainText('Demo Air')
  await expect(table.getByRole('cell', { name: 'AUD 960.00', exact: true })).toHaveCount(2)
  await expect(table.getByRole('img', { name: /AUD 960.00/ })).toBeVisible()
  await table.getByRole('button', { name: 'Duration' }).click()
  await expect(table.getByRole('columnheader', { name: 'Duration' })).toHaveAttribute('aria-sort', 'ascending')
  await table.getByRole('button', { name: 'Duration' }).click()
  await expect(table.getByRole('columnheader', { name: 'Duration' })).toHaveAttribute('aria-sort', 'descending')
  await page.getByRole('checkbox', { name: '1', exact: true }).check()
  await expect(page.getByText('No flights match the selected filters.')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await table.getByText('2 quotes').click()
  await expect(table.getByText('Demo Travel · AUD 1,056.00')).toBeVisible()
  await expect(page.getByRole('list', { name: 'Airline legend' })).toContainText('Demo Air')
  await expect(page.locator('.chart canvas').first()).toBeVisible()
  await page.getByText('View daily airline fares as a table').click()
  const daily = page.getByRole('region', { name: 'Daily airline fares' })
  await expect(daily.getByRole('columnheader', { name: 'Demo Air · ZZ' })).toBeVisible()
  await expect(daily.getByRole('cell', { name: 'AUD 960.00' })).toBeVisible()
  await page.getByText('View daily airline fares as a table').click()
  await page.getByText('View price history as a table').click()
  await expect(page.getByRole('table').first().getByRole('cell', { name: 'Success with offers' })).toBeVisible()
  if (inbox) {
    await expect.poll(async () => (await messages()).some(message =>
      !priorMessages.has(message.ID) && message.Subject.includes('[Demo] FareRadar · ADL to MEL')),
    { timeout: 20_000 }).toBe(true)
  }
  await page.getByRole('link', { name: 'Edit watch' }).click()
  await page.getByLabel('Minimum checked bags').fill('1')
  await page.getByRole('button', { name: 'Save watch' }).click()
  await expect(table.getByText('1 quote', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Pause watch' }).click()
  await expect(page.getByRole('button', { name: 'Resume watch' })).toBeVisible()
  await page.getByRole('button', { name: 'Delete watch' }).click()
  await page.getByRole('button', { name: 'Confirm delete' }).click()
  await expect(page.getByRole('heading', { name: 'Flight watches' })).toBeVisible()
})

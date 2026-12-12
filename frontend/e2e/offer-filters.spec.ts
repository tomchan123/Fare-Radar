import { expect, test } from '@playwright/test'
import type { Offer, OfferResponse, Watch } from '../src/api'

test('paginates flights and applies airline and outbound date filters from the drawer', async ({ page }) => {
  const watch: Watch = {
    id: 1, revision: 1, paused: false, unsearched: 0, filters: {}, rules: {},
    request: { flex_departure: 7, flex_return: 0, request: {
      origin: 'ADL', destination: 'SIN', departure: '2027-01-01', return_date: null,
      adults: 1, children: 0, infants: 0, cabin: 'economy', currency: 'AUD', market: 'AU',
    } },
  }
  const offers: Offer[] = Array.from({ length: 12 }, (_, index) => {
    const code = index % 2 ? 'SQ' : 'QF'
    const day = index < 6 ? '01' : '02'
    return {
      id: index + 1, price: 10_000 + index * 100, currency: 'AUD', seller: null,
      provider: 'google_flights_serpapi', fetched_at: '2026-12-12T00:00:00Z', stale: false,
      indicative: false, booking_url: null, upstream_fetched_at: null, cache_status: 'recent',
      segments: [[{
        origin: 'ADL', destination: 'SIN', departure: `2027-01-${day}T01:00:00Z`, arrival: `2027-01-${day}T07:00:00Z`,
        departure_timezone: 'Australia/Adelaide', arrival_timezone: 'Asia/Singapore',
        marketing: code, operating: code, flight_number: `${code} ${index + 100}`,
      }]],
      attributes: { checked_bags: null, refundable: null, changeable: null, self_transfer: null, fare_brand: null, fees_complete: null },
    }
  })
  const matching: OfferResponse = {
    offers, coverage: [], complete: true, unsearched: 0, mode: 'real', baseline: null,
    flight_table: {
      flights: offers.map(offer => ({ offer_ids: [offer.id], lowest_price: offer.price, week: [offer.price], volatility: null })),
      week_dates: ['2026-12-12'], airlines: [],
    },
  }

  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/session')) return route.fulfill({ json: { mode: 'real', timezone: 'Australia/Adelaide' } })
    if (path.endsWith('/watches/1')) return route.fulfill({ json: watch })
    if (path.endsWith('/offers')) return route.fulfill({ json: matching })
    if (path.endsWith('/history')) return route.fulfill({ json: [] })
    return route.fulfill({ json: { status: 'insufficient_data' } })
  })
  await page.route('https://www.gstatic.com/flights/airline_logos/70px/*.png', route => route.fulfill({
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+tZxkAAAAASUVORK5CYII=', 'base64'),
  }))
  await page.goto('/watches/1')

  const rows = page.getByRole('table', { name: 'Matching flights' }).locator('tbody tr')
  await expect(rows).toHaveCount(10)
  const pager = page.getByRole('group', { name: 'Matching offers pages' })
  await expect(pager.getByRole('button', { name: 'Previous' })).toBeDisabled()
  await pager.getByRole('button', { name: 'Next' }).click()
  await expect(rows).toHaveCount(2)
  await expect(page.getByText('Showing 11–12 of 12 itineraries')).toBeVisible()
  await expect(pager.getByRole('button', { name: 'Next' })).toBeDisabled()

  const filters = page.getByRole('button', { name: 'Filters', exact: true })
  const drawer = page.getByRole('dialog', { name: 'Filter flights' })
  await filters.click()
  await expect(drawer.locator('img[src$="/QF.png"]')).toBeVisible()
  await expect(drawer.getByRole('checkbox', { name: 'Qantas Airways' })).toBeVisible()
  await drawer.getByRole('checkbox', { name: 'Singapore Airlines' }).check()
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await expect(filters).toBeFocused()
  await expect(rows).toHaveCount(2)

  await filters.click()
  await expect(drawer.getByRole('checkbox', { name: 'Singapore Airlines' })).not.toBeChecked()
  await drawer.getByRole('checkbox', { name: 'Singapore Airlines' }).check()
  await drawer.getByLabel('From', { exact: true }).fill('2027-01-02')
  await drawer.getByLabel('Through', { exact: true }).fill('2027-01-01')
  await drawer.getByRole('button', { name: 'Apply filters' }).click()
  await expect(drawer).toBeVisible()
  await drawer.getByLabel('Through', { exact: true }).fill('2027-01-02')
  await drawer.getByRole('button', { name: 'Apply filters' }).click()
  await expect(rows).toHaveCount(3)
  await expect(rows.first()).toContainText('SQ 107')
  const active = page.getByRole('group', { name: 'Active filters' })
  await expect(active.getByRole('button', { name: 'Remove filter for Singapore Airlines' })).toBeVisible()
  await expect(active.getByRole('button', { name: 'Remove filter for 2 Jan 2027' })).toBeVisible()
  await active.getByRole('button', { name: 'Remove filter for Singapore Airlines' }).click()
  await expect(rows).toHaveCount(6)
  await active.getByRole('button', { name: 'Clear filters' }).click()
  await expect(rows).toHaveCount(10)
  await expect(pager).toContainText('Page 1 of 2')

  await page.setViewportSize({ width: 390, height: 844 })
  await filters.click()
  await expect(drawer).toBeVisible()
  const bounds = await drawer.boundingBox()
  expect(bounds?.width).toBe(390)
  await drawer.getByRole('button', { name: 'Close filters' }).click()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

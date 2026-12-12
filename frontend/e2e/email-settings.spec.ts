import { expect, test } from '@playwright/test'
import type { ResendStatus } from '../src/ResendSettings'

test('the installation owner can save, rotate and disable Resend settings', async ({ page }) => {
  let status: ResendStatus = { editable: true, source: 'unconfigured', sender: null }
  const credential = 're_' + 'fixture'.repeat(3)
  const rotated = credential + '-rotation'
  const saved: { sender: string; api_key?: string }[] = []

  await page.route('**/api/v1/session', route => route.fulfill({
    json: { mode: 'real', timezone: 'Australia/Adelaide', csrf: 'fixture-csrf' },
  }))
  await page.route('**/api/v1/notifications?*', route => route.fulfill({ json: [] }))
  await page.route('**/api/v1/notifications/resend', async route => {
    const request = route.request()
    if (request.method() === 'PUT') {
      expect(request.headers()['x-csrf-token']).toBe('fixture-csrf')
      const body = request.postDataJSON() as (typeof saved)[number]
      saved.push(body)
      status = { ...status, source: 'web', sender: body.sender }
    }
    if (request.method() === 'DELETE') {
      status = { ...status, source: 'disabled', sender: null }
    }
    await route.fulfill({ json: status })
  })
  await page.goto('/notifications')
  const key = page.getByLabel('Resend API key')
  await expect(key).toHaveAttribute('type', 'password')
  await page.getByLabel('Sender email').fill('fares@example.test')
  await key.fill(credential)
  await page.getByRole('button', { name: 'Save Resend settings' }).click()
  await expect(page.getByRole('status')).toHaveText('Resend settings saved.')
  await expect(key).toHaveValue('')
  await expect(page.getByLabel('Sender email')).toHaveValue('fares@example.test')

  await key.fill(rotated)
  await page.getByRole('button', { name: 'Save Resend settings' }).click()
  await expect(key).toHaveValue('')
  expect(saved).toEqual([
    { sender: 'fares@example.test', api_key: credential },
    { sender: 'fares@example.test', api_key: rotated },
  ])
  await page.getByRole('button', { name: 'Disable Resend' }).click()
  await expect(page.getByRole('status')).toHaveText('Resend disabled.')
  await expect(key).toHaveAttribute('required')
})

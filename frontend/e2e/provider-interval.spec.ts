import { expect, test } from '@playwright/test'

test('the provider interval can be saved and restored to Auto in Operations', async ({ page }) => {
  await page.goto('/operations')
  await page.getByLabel('Email').fill(process.env.FARERADAR_E2E_EMAIL ?? 'owner@example.test')
  await page.getByLabel('Password').fill(process.env.FARERADAR_E2E_PASSWORD ?? 'temporary test password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  const interval = page.getByRole('spinbutton', { name: 'Fetch interval in hours for mock' })
  const save = page.getByRole('button', { name: 'Save fetch interval for mock' })
  try {
    await interval.fill('6')
    await save.click()
    await expect(page.getByText('Fetch interval saved for mock.')).toBeVisible()
    await page.reload()
    await expect(interval).toHaveValue('6')
  } finally {
    await interval.fill('')
    await save.click()
  }
  await expect(page.getByText('Fetch interval saved for mock.')).toBeVisible()
  await page.reload()
  await expect(interval).toHaveValue('')
  await expect(interval).toHaveAttribute('placeholder', 'Auto')
})

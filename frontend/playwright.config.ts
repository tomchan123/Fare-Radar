import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: 'e2e',
  workers: 1,
  use: {
    baseURL: process.env.FARERADAR_E2E_URL ?? 'http://localhost:8080',
    channel: process.env.FARERADAR_BROWSER || undefined,
    trace: 'retain-on-failure',
  },
})

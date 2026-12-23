import { tmpdir } from 'node:os'
import path from 'node:path'
import { chromium } from '@playwright/test'

/** The launch code works once, so sign in here and share the session between test files. */
export const session = path.join(tmpdir(), 'medvision-browser-test-session.json')
export default async function setup() {
  const browser = await chromium.launch()
  const page = await browser.newPage()
  await page.goto('http://127.0.0.1:3000/')
  await page.evaluate(async () => { await fetch('/bootstrap', {method: 'POST', body: new URLSearchParams({code: 'browser-test-bootstrap'}), redirect: 'manual'}) })
  await page.context().storageState({path: session})
  await browser.close()
}

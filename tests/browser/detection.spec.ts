import { test, expect, type Page } from '@playwright/test'

const remote: string[] = []
const failures: string[] = []
test.beforeEach(async ({page, context}) => {
  await context.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (['http:', 'https:'].includes(url.protocol) && url.hostname !== '127.0.0.1') { remote.push(url.origin); await route.abort() } else await route.continue()
  })
  page.on('pageerror', error => failures.push(error.message))
})
test.afterEach(() => { expect(remote).toEqual([]); expect(failures).toEqual([]) })

async function open(page: Page) {
  await page.goto('/')
  await page.getByRole('button', {name: 'CT Synthetic CT phantom 5 frames'}).click()
  await expect(page.locator('.slice-count')).toHaveText('1 / 5')
  await expect(page.getByText('Loading local image data…')).toBeHidden({timeout: 30000})
}
/** Leaves the settings open. The key is a made-up one, kept in the test service's memory. */
async function setUpGroq(page: Page) {
  await page.getByRole('button', {name: 'Workstation settings'}).click()
  const use = page.getByRole('checkbox', {name: 'Use Groq features'})
  if (!await use.isChecked()) await use.click()
  await expect(use).toBeChecked()
  await page.getByLabel('Groq API key').fill('gsk_test_0123456789abcdefghij')
  await page.getByRole('button', {name: 'Save key'}).click()
  await expect(page.getByPlaceholder('A key is saved')).toHaveValue('')
}
/** The box around the drawn finding and the box around the bright pixels it should enclose, both as [left, top, width, height]. */
async function boxes(page: Page) {
  const view = (await page.locator('.render-surface').boundingBox())!, mark = (await page.locator('.finding-mark path:not(.halo)').first().boundingBox())!
  const image = await page.locator('.render-surface canvas').evaluate((canvas: HTMLCanvasElement) => {
    const copy = document.createElement('canvas'); copy.width = canvas.width; copy.height = canvas.height
    const context = copy.getContext('2d')!; context.drawImage(canvas, 0, 0)
    const {data} = context.getImageData(0, 0, copy.width, copy.height), scale = canvas.getBoundingClientRect().width / canvas.width
    let left = Infinity, top = Infinity, right = -1, bottom = -1
    for (let i = 0; i < data.length; i += 4) if (data[i] > 200) { const x = i / 4 % copy.width, y = Math.floor(i / 4 / copy.width); left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y) }
    return [left, top, right - left, bottom - top].map(value => value * scale)
  })
  return {mark: [mark.x - view.x, mark.y - view.y, mark.width, mark.height], image}
}
/** The outline must lie on the anatomy itself, whatever was done to the view. An image pixel is 8 by 12 screen pixels here, so a shift of half a pixel fails. */
async function expectOnAnatomy(page: Page, ratio: number) {
  await expect.poll(async () => { const {mark, image} = await boxes(page); return [0, 1].map(i => Math.abs(mark[i] + mark[i + 2] / 2 - image[i] - image[i + 2] / 2)).concat(Math.abs(mark[2] - image[2]) / 5, Math.abs(mark[3] - image[3]) / 5, Math.abs(mark[2] / mark[3] - ratio) * 20).every(value => value < 2) }).toBe(true)
}

test('detect, jump, accept, reload and undo', async ({page}) => {
  await open(page)
  await page.getByRole('button', {name: 'Findings', exact: true}).click()
  await expect(page.getByText('Nothing is uploaded')).toBeVisible()
  await page.getByRole('button', {name: 'Run detection', exact: true}).click()
  const finding = page.locator('.finding').filter({hasText: 'Lung nodule'}).first()
  await expect(finding).toBeVisible({timeout: 30000})
  await expect(finding).toContainText('Two models agree')
  await expect(page.getByText('Pleural and pericardial effusion did not finish: Not enough memory.')).toBeVisible()
  await finding.getByRole('button').first().click()
  await expect(page.locator('.slice-count')).toHaveText('3 / 5')
  // The marked sphere is centred, 24 pixels in radius, on pixels of 3 by 2 mm. The outline must follow it.
  await expect(page.locator('.finding-mark')).toHaveCount(1)
  await expectOnAnatomy(page, 1.5)
  await page.screenshot({path: 'test-results/detection-finding.png'})
  for (const renderer of ['GPU', 'CPU']) {
    if (renderer === 'CPU') {
      await page.getByRole('checkbox', {name: 'CPU 2D'}).check()
      await finding.getByRole('button', {name: 'Show on image'}).click()
      await expect(page.locator('.slice-count')).toHaveText('3 / 5')
      await expectOnAnatomy(page, 1.5)
    }
    await page.getByRole('button', {name: 'Rotate 90°'}).click()
    await expectOnAnatomy(page, 1 / 1.5)
    await page.getByRole('button', {name: 'Flip horizontal'}).click()
    await expectOnAnatomy(page, 1 / 1.5)
    await page.getByRole('button', {name: 'Rotate 90°'}).click()
    await expectOnAnatomy(page, 1.5)
    await page.getByRole('button', {name: 'Reset view'}).click()
    await expectOnAnatomy(page, 1.5)
  }
  await page.getByRole('checkbox', {name: 'CPU 2D'}).uncheck()

  await finding.getByLabel('Note').fill('Check at follow-up')
  await finding.getByRole('button', {name: 'Accept'}).click()
  await expect(finding.getByRole('button', {name: 'Undo accept'})).toBeVisible()
  await page.getByRole('button', {name: 'Saved measurements', exact: true}).click()
  await expect(page.locator('.measurement-item')).toContainText('AI-assisted: Lung nodule')
  await expect(page.locator('.measurement-item')).toContainText('Check at follow-up')

  await open(page)
  await page.getByRole('button', {name: 'Findings', exact: true}).click()
  await expect(page.locator('.finding.accepted')).toHaveCount(1)
  await page.getByRole('button', {name: 'Saved measurements', exact: true}).click()
  await page.getByRole('button', {name: 'Delete measurement'}).click()
  await expect(page.locator('.measurement-item')).toHaveCount(0)
  await page.getByRole('button', {name: 'Findings', exact: true}).click()
  await expect(page.locator('.finding.accepted')).toHaveCount(0)
  await expect(page.locator('.finding.proposed').first()).toBeVisible()
})

test('Groq stays off until it is set up, then asks before sending pictures', async ({page}) => {
  await open(page)
  await expect(page.getByRole('button', {name: 'Offline'})).toBeVisible()
  await page.getByRole('button', {name: 'Copilot', exact: true}).click()
  await expect(page.getByRole('button', {name: 'Set up Groq'})).toBeVisible()
  await setUpGroq(page)
  await page.getByRole('button', {name: 'Test connection'}).click()
  await expect(page.getByText('Connected. Both models are available.')).toBeVisible()
  await page.getByText('What has been sent (0)').click()
  await expect(page.getByText('Nothing has been sent.')).toBeVisible()
  await page.getByRole('button', {name: 'Close settings'}).click()
  await expect(page.getByRole('button', {name: 'Groq on'})).toBeVisible()

  await page.getByRole('button', {name: 'Findings', exact: true}).click()
  if (!await page.locator('.finding').count()) await page.getByRole('button', {name: 'Run detection', exact: true}).click()
  await expect(page.locator('.finding').first()).toBeVisible({timeout: 30000})
  await page.getByRole('button', {name: /^Second look/}).click()
  await expect(page.getByRole('heading', {name: 'Exactly what Groq receives'})).toBeVisible()
  await expect(page.locator('.outbound-pictures img').first()).toBeVisible()
  const picture = page.locator('.outbound-pictures img').first(), before = await picture.getAttribute('src')
  const editor = await page.locator('.mask-editor img').boundingBox()
  await page.mouse.move(editor!.x + editor!.width * 0.4, editor!.y + editor!.height * 0.4)
  await page.mouse.down()
  await page.mouse.move(editor!.x + editor!.width * 0.6, editor!.y + editor!.height * 0.6, {steps: 5})
  await page.mouse.up()
  await expect(page.locator('.mask-editor i')).toHaveCount(1)
  await expect.poll(() => picture.getAttribute('src')).not.toBe(before) // Covering an area changes what would be sent.
  await page.screenshot({path: 'test-results/outbound-preview.png'})
  await page.getByRole('button', {name: 'Remove last cover'}).click()
  await expect(page.locator('.mask-editor i')).toHaveCount(0)
  await page.getByRole('button', {name: 'Send to Groq'}).click()
  await expect(page.getByText('Groq agrees', {exact: true}).first()).toBeVisible({timeout: 15000})
})

test('the copilot drives the viewer and reports refusals', async ({page}) => {
  await open(page)
  await setUpGroq(page)
  await page.getByRole('button', {name: 'Close settings'}).click()
  await page.getByRole('button', {name: 'Copilot', exact: true}).click()
  const message = page.getByLabel('Message to the copilot'), chat = page.getByRole('log')
  const say = async (text: string, answer: string) => {
    await message.fill(text); await message.press('Enter')
    await expect(chat).toContainText(answer, {timeout: 30000})
    await expect(page.getByRole('button', {name: 'Send message'})).toBeVisible() // The next question has to wait for this answer.
  }
  await say('Use a lung window', 'Done: Lung window applied (level -600, width 1500).')
  await expect(page.getByRole('combobox', {name: 'Window preset'})).toHaveValue('-600,1500')
  await say('go to slice 4', 'Done: Showing slice 4 of 5.')
  await expect(page.locator('.slice-count')).toHaveText('4 / 5')
  await say('go to slice 90', 'That did not work: This view has slices 1 to 5.')
  await say('show the largest finding', 'Done: Showing lung nodule.')
  await expect(page.locator('.finding-mark.selected')).toHaveCount(1)
  await say('coronal view please', 'Done: Coronal view is showing.')
  await expect(page.getByRole('button', {name: 'Coronal', exact: true})).toHaveAttribute('aria-pressed', 'true')
  await page.screenshot({path: 'test-results/copilot.png'})
})

test('palette and keyboard reach the same commands', async ({page}) => {
  await open(page)
  await page.keyboard.press('Control+k')
  const input = page.getByRole('combobox', {name: 'Search studies or run a command'})
  await input.fill('bone')
  await page.screenshot({path: 'test-results/palette.png'})
  await input.press('Enter')
  await expect(page.getByRole('combobox', {name: 'Window preset'})).toHaveValue('400,1800')
  await page.keyboard.press('Control+k')
  await input.fill('3'); await input.press('Enter')
  await expect(page.locator('.slice-count')).toHaveText('3 / 5')
  await page.keyboard.press('ArrowDown')
  await expect(page.locator('.slice-count')).toHaveText('4 / 5')
  await page.keyboard.press('Home')
  await expect(page.locator('.slice-count')).toHaveText('1 / 5')
  await page.keyboard.press('l')
  await expect(page.getByRole('button', {name: 'Length', exact: true})).toHaveAttribute('aria-pressed', 'true')
  await page.keyboard.press('g')
  await expect(page.locator('.viewport-grid')).toHaveClass(/layout-4/)
  await page.getByLabel('Filter studies').fill('l1g')
  await expect(page.locator('.viewport-grid')).toHaveClass(/layout-4/) // Typing is not a shortcut.
})

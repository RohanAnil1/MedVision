import { spawn } from 'node:child_process'
import path from 'node:path'

const root = process.cwd()
const python = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const node = file => [process.execPath, path.join(root, 'node_modules', file)]
/** Output is held back until a check ends, so that parallel checks stay readable. */
const run = (name, [program, ...args]) => new Promise((resolve, reject) => {
  const child = spawn(program, args, {windowsHide: true}), output = []
  child.stdout.on('data', data => output.push(data)); child.stderr.on('data', data => output.push(data))
  child.on('error', reject)
  child.on('close', code => {
    console.log(`\n== ${name}: ${code ? 'FAILED' : 'passed'}\n${Buffer.concat(output)}`)
    code ? reject(new Error(`${name} failed`)) : resolve()
  })
})
async function together(checks) {
  const failed = (await Promise.allSettled(checks)).filter(item => item.status === 'rejected')
  if (failed.length) { console.error(failed.map(item => item.reason.message).join('\n')); process.exit(1) }
}
await together([
  run('Backend', [python, '-m', 'pytest', 'backend/tests', '-q', '--ignore=backend/tests/test_ai.py']),
  run('Groq and privacy', [python, '-m', 'pytest', 'backend/tests/test_ai.py', '-q', '-p', 'no:cacheprovider']),
  run('Frontend units', [...node('vitest/vitest.mjs'), 'run', 'frontend/lib']),
  run('Types', [...node('typescript/bin/tsc'), '--noEmit']),
])
// These need the build, and share ports 3000 and 8000.
await together([run('Build', [...node('vite/bin/vite.js'), 'build'])])
await together([run('Browser', [...node('@playwright/test/cli.js'), 'test'])])
await together([run('Desktop', [process.execPath, 'tests/desktop/smoke.mjs'])])

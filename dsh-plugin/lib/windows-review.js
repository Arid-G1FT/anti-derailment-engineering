// A local in-process check. Never accept decisions from an RPC, disk or exit code.
import { createHash } from 'node:crypto'
import { lstatSync, readFileSync, realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const digest = 'unbuilt-owner-review'

function modulePath() {
  if (process.platform !== 'win32' || process.arch !== 'x64' || digest.length !== 64) return false
  try {
    const path = fileURLToPath(new URL('./owner-review.node', import.meta.url))
    if (path.startsWith('\\\\') || realpathSync.native(path).toLowerCase() !== path.toLowerCase()) return false
    const info = lstatSync(path)
    if (!info.isFile() || info.nlink !== 1 || info.size < 1 || info.size > 2_000_000 ||
        createHash('sha256').update(readFileSync(path)).digest('hex') !== digest) return false
    return path
  } catch {
    return false
  }
}

// Never load native code to display the dock. Check the actual bytes again
// at the time of the request, even if the initial display was available.
export const reviewPackaged = Boolean(modulePath())

export async function requestReview(display, prompt, signal, remaining) {
  if (typeof display !== 'string' || !display.length || display.length > 3200 ||
      typeof prompt !== 'string' || !prompt.length || prompt.length > 200 ||
      !(signal instanceof AbortSignal) || signal.aborted || typeof remaining !== 'function') return false
  const path = modulePath()
  if (!path) return false
  try {
    const verify = createRequire(import.meta.url)(path)
    const budget = remaining()
    if (!Number.isSafeInteger(budget) || budget < 1 || budget > 120000 || signal.aborted) return false
    const work = verify(display, prompt, budget)
    if (!work || typeof work.cancel !== 'function') return false
    const cancel = work.cancel
    let timer
    try {
      signal.addEventListener('abort', cancel, { once:true })
      // A branch or backing file can change without a session event.
      timer = setInterval(() => {
        try { if (remaining() <= 0) cancel() } catch { cancel() }
      }, 500)
      return (await work) === true && !signal.aborted && remaining() > 0
    } finally {
      clearInterval(timer)
      signal.removeEventListener('abort', cancel)
    }
  } catch {
    return false
  }
}

/**
 * serverWake.js
 * The free backend host sleeps when idle. A harmless health request on app load
 * wakes it; callers can await it to know when it has answered.
 */

let pending = null;

export function wakeServer(baseUrl = '', { fetchImpl = fetch, attempts = 40, delayMs = 3000 } = {}) {
  if (!pending) {
    pending = (async () => {
      for (let n = 1; n <= attempts; n += 1) {
        try {
          const response = await fetchImpl(`${baseUrl}/health`, {
            cache: 'no-store',
            signal: AbortSignal.timeout(70000),
          });
          if (response.ok) return true;
        } catch {
          // Still starting up, or offline: try again.
        }
        if (n < attempts) await new Promise((r) => setTimeout(r, delayMs));
      }
      pending = null; // let a later call try again
      return false;
    })();
  }
  return pending;
}

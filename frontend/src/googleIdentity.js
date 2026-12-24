/**
 * googleIdentity.js
 * Loads Google Identity Services and resolves only once it can be used. A failed
 * or stalled load removes the script and tries again.
 */

export const GSI_SRC = 'https://accounts.google.com/gsi/client';

let pending = null;

function attempt(win, doc, timeoutMs, pollMs) {
  return new Promise((resolve, reject) => {
    const script = doc.createElement('script');
    script.src = GSI_SRC;
    script.async = true;
    let poll;
    let timer;
    const finish = (error) => {
      clearInterval(poll);
      clearTimeout(timer);
      if (!error) return resolve(win.google.accounts.id);
      script.remove();
      return reject(error);
    };
    const check = () => {
      if (win.google?.accounts?.id) finish();
    };
    script.onload = check;
    script.onerror = () => finish(new Error('Google Sign-In script failed to load.'));
    poll = setInterval(check, pollMs);
    timer = setTimeout(() => finish(new Error('Google Sign-In script timed out.')), timeoutMs);
    doc.head.appendChild(script);
  });
}

export function loadGoogleIdentity({
  win = window,
  doc = document,
  attempts = 3,
  timeoutMs = 10000,
  retryMs = 1500,
  pollMs = 100,
} = {}) {
  if (win.google?.accounts?.id) return Promise.resolve(win.google.accounts.id);
  if (!pending) {
    pending = (async () => {
      for (let n = 1; ; n += 1) {
        try {
          return await attempt(win, doc, timeoutMs, pollMs);
        } catch (error) {
          if (n >= attempts) throw error;
          await new Promise((r) => setTimeout(r, retryMs * n));
        }
      }
    })().finally(() => {
      pending = null;
    });
  }
  return pending;
}

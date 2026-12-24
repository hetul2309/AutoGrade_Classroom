import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { LEGACY_ITEMS, renderer } from './renderReasoningCell.mjs';
import { canScan, csvReason, hasTypedFlags, publishWarning, scanIndicator } from '../src/gradeDisplay.js';
import { loadGoogleIdentity } from '../src/googleIdentity.js';
import { wakeServer } from '../src/serverWake.js';

const golden = JSON.parse(readFileSync(new URL('./fixtures/legacyReasoningCell.json', import.meta.url), 'utf8'));
const render = await renderer();

test('legacy rows render exactly as before', () => {
  for (const { name, item, isNoSub } of LEGACY_ITEMS) {
    const row = { ...item, flag_type: null, display_reasoning: null };
    assert.equal(render({ item: row, isNoSub }), golden[name], name);
  }
});

test('a row with a flag type shows only the composed text', () => {
  const html = render({
    item: {
      display_reasoning: 'Similarity Flag: this submission is similar.\nGood work.',
      reasoning_text: 'Good work.',
      flag_reason: 'this submission is similar.',
      flagged: true,
    },
    isNoSub: false,
  });
  assert.ok(html.includes('Similarity Flag: this submission is similar.\nGood work.'));
  assert.ok(html.includes('pre-line'));
  assert.ok(!html.includes('Details:'));
});

test('no scan indicator for published or unscanned rows', () => {
  const row = { submission_id: 1, scan_status: 'clean' };
  assert.equal(scanIndicator(row, true), null);
  assert.equal(scanIndicator({ ...row, scan_status: 'unscanned' }, false), null);
  assert.equal(scanIndicator(row, false).label, 'scanned');
  assert.equal(scanIndicator({ ...row, scan_status: 'error' }, false).label, 'scan failed');
  assert.equal(scanIndicator({ ...row, scan_status: 'adversarial', flag_type: 'adversarial' }, false).label, 'flagged');
  assert.equal(scanIndicator({ ...row, scan_status: 'adversarial', flag_type: null }, false), null);
});

test('only unscanned and failed submissions can be scanned', () => {
  assert.ok(canScan({ submission_id: 1, scan_status: 'unscanned' }));
  assert.ok(canScan({ submission_id: 1, scan_status: 'error' }));
  assert.ok(!canScan({ submission_id: 1, scan_status: 'cleared' }));
  assert.ok(!canScan({ submission_id: null, scan_status: 'unscanned' }));
});

test('publish warning counts security-flagged submissions', () => {
  assert.equal(publishWarning([{ scan_status: 'clean' }]), null);
  assert.equal(
    publishWarning([{ scan_status: 'adversarial' }, { scan_status: 'adversarial' }]),
    '2 submissions are flagged by the security check and will receive 0. Publish anyway?',
  );
  assert.match(publishWarning([{ scan_status: 'adversarial' }]), /^1 submission is flagged/);
});

test('CSV reason is unchanged for legacy rows', () => {
  assert.equal(csvReason({ reasoning_text: 'R', flagged: true, flag_reason: 'F' }), '[Flagged: F] R');
  assert.equal(csvReason({ reasoning_text: null, flagged: true, flag_reason: 'F' }), '[Flagged: F]');
  assert.equal(csvReason({ reasoning_text: 'R', flagged: false }), 'R');
  assert.equal(csvReason({ reasoning_text: 'R', flagged: true, flag_reason: 'F', display_reasoning: 'D' }), 'D');
  assert.ok(!hasTypedFlags([{ flagged: true, flag_type: null }]));
  assert.ok(hasTypedFlags([{ flagged: true, flag_type: 'adversarial' }]));
});

// A document whose script tags fail `failures` times before Google appears
function fakePage(failures) {
  const win = {};
  const tags = [];
  const doc = {
    createElement: () => ({ remove() { this.removed = true; } }),
    head: {
      appendChild(script) {
        tags.push(script);
        queueMicrotask(() => {
          if (tags.length <= failures) return script.onerror();
          win.google = { accounts: { id: { name: 'gsi' } } };
          return script.onload();
        });
      },
    },
  };
  return { win, doc, tags };
}

test('Google loader retries a failed script and resolves once usable', async () => {
  const { win, doc, tags } = fakePage(2);
  const identity = await loadGoogleIdentity({ win, doc, retryMs: 1 });
  assert.equal(identity.name, 'gsi');
  assert.equal(tags.length, 3);
  assert.ok(tags[0].removed && tags[1].removed && !tags[2].removed);
});

test('Google loader gives up, then can be tried again', async () => {
  const broken = fakePage(99);
  await assert.rejects(loadGoogleIdentity({ ...broken, attempts: 2, retryMs: 1 }));
  assert.equal(broken.tags.length, 2);
  const working = fakePage(0);
  assert.equal((await loadGoogleIdentity(working)).name, 'gsi');
});

test('server wake keeps asking /health until it answers', async () => {
  const urls = [];
  const fetchImpl = async (url) => {
    urls.push(url);
    if (urls.length < 3) throw new Error('asleep');
    return { ok: true };
  };
  assert.equal(await wakeServer('https://api.test', { fetchImpl, delayMs: 1 }), true);
  assert.deepEqual(urls, Array(3).fill('https://api.test/health'));
});

// Renders ReasoningCell.jsx to static markup so node --test can compare it.
import { fileURLToPath, pathToFileURL } from 'node:url';
import { rmSync } from 'node:fs';
import { build } from 'esbuild';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

// Legacy rows: grades with no flag_type, as every grade stored before the change.
export const LEGACY_ITEMS = [
  { name: 'copy case with details', isNoSub: false, item: { reasoning_text: 'Flagged for copy case: 93%', flagged: true, flag_reason: 'Code match of 93.0% detected with Student ID 2 (Bob, bob@example.edu) across 3 cell(s).' } },
  { name: 'graded', isNoSub: false, item: { reasoning_text: 'Correct.\n\n💡 What would raise this grade: tests.', flagged: false, flag_reason: null } },
  { name: 'reason equals text', isNoSub: false, item: { reasoning_text: 'Same.', flagged: true, flag_reason: 'Same.' } },
  { name: 'awaiting', isNoSub: false, item: { reasoning_text: null, flagged: false, flag_reason: null } },
  { name: 'no submission', isNoSub: true, item: { reasoning_text: 'No file uploaded (Not submitted).', flagged: false, flag_reason: null } },
];

export async function renderer() {
  const outfile = fileURLToPath(new URL(`./.ReasoningCell.${process.pid}.mjs`, import.meta.url));
  await build({
    entryPoints: [fileURLToPath(new URL('../src/components/ReasoningCell.jsx', import.meta.url))],
    outfile,
    bundle: true,
    format: 'esm',
    platform: 'node',
    jsx: 'automatic',
    packages: 'external',
    logLevel: 'silent',
  });
  try {
    const { default: Cell } = await import(pathToFileURL(outfile).href);
    return (props) => renderToStaticMarkup(createElement(Cell, props));
  } finally {
    rmSync(outfile, { force: true });
  }
}

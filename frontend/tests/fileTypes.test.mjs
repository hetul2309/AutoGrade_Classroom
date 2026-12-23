// Run with: node --test tests/
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  chosenTypes, describeAllowedTypes, describePeers, fileChoiceError, initFileChoice,
} from '../src/fileTypes.js';

test('a new assignment starts as a single .ipynb', () => {
  for (const choice of [initFileChoice(), initFileChoice([]), initFileChoice(['.ipynb'])]) {
    assert.equal(choice.mode, 'single');
    assert.deepEqual(chosenTypes(choice), ['.ipynb']);
  }
});

test('editing picks the mode from the number of saved types', () => {
  const one = initFileChoice(['.java']);
  assert.equal(one.mode, 'single');
  assert.deepEqual(chosenTypes(one), ['.java']);

  const two = initFileChoice(['.py', '.c']);
  assert.equal(two.mode, 'multiple');
  assert.deepEqual(chosenTypes(two), ['.py', '.c']);
});

test('multiple mode needs at least two types', () => {
  for (const multiple of [[], ['.py']]) {
    const choice = { ...initFileChoice(['.py']), mode: 'multiple', multiple };
    assert.match(fileChoiceError(choice), /at least two/);
  }
  assert.equal(fileChoiceError(initFileChoice(['.py', '.c'])), null);
  assert.equal(fileChoiceError(initFileChoice(['.py'])), null);
});

test('switching mode and back keeps both choices', () => {
  const start = initFileChoice(['.py', '.c']);
  const single = { ...start, mode: 'single' };
  assert.deepEqual(chosenTypes(single), ['.py']);
  assert.deepEqual(chosenTypes({ ...single, mode: 'multiple' }), ['.py', '.c']);
});

test('student and teacher wording', () => {
  assert.equal(describeAllowedTypes(['.py']), 'Submit one .py file.');
  assert.equal(describeAllowedTypes(['.py', '.c']), 'Submit one file of any of these types: .py, .c.');
  assert.equal(describePeers(0, '.c'), 'No other .c file to compare with');
  assert.equal(describePeers(1, '.c'), '1 other .c file to compare with');
  assert.equal(describePeers(3, '.java'), '3 other .java files to compare with');
});

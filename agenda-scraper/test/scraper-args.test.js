// The command lines of json-scraper.js and process-agenda.sh — run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const { parseArgs } = require('../json-scraper');

const none = { help: false, date: null, type: null, meetingId: null };

test('the ways the nightly, process-agenda.sh and the backfill call it', () => {
  assert.deepEqual(parseArgs([]), none);
  assert.deepEqual(parseArgs(['--date', '2026-12-17']), { ...none, date: '2026-12-17' });
  assert.deepEqual(parseArgs(['2945']), { ...none, meetingId: '2945' });
  assert.deepEqual(parseArgs(['2437', '--type', 'evening']), { ...none, meetingId: '2437', type: 'evening' });
  assert.deepEqual(parseArgs(['--type', 'cra', '2437']), { ...none, meetingId: '2437', type: 'cra' });
});

test('--help asks for help; on 12/29/26 it was scraped as a meeting ID', () => {
  assert.equal(parseArgs(['--help']).help, true);
  assert.equal(parseArgs(['-h']).help, true);
});

test('anything it does not know is refused, not scraped', () => {
  assert.throws(() => parseArgs(['--hlep']), /not a meeting ID/);
  assert.throws(() => parseArgs(['2026-12-17']), /not a meeting ID/);
  assert.throws(() => parseArgs(['2945', '2946']), /one meeting ID/);
  assert.throws(() => parseArgs(['2945', '--type']), /--type needs/);
  assert.throws(() => parseArgs(['2945', '--type', 'budget']), /--type needs/);
});

test('--date without a date is refused; it used to scrape every meeting', () => {
  assert.throws(() => parseArgs(['--date']), /--date needs/);
  assert.throws(() => parseArgs(['--date', '12/17/26']), /--date needs/);
});

test('process-agenda.sh --help prints its usage and stops', () => {
  const script = path.join(__dirname, '..', 'process-agenda.sh');
  const out = execFileSync('bash', [script, '--help'], { encoding: 'utf8', timeout: 5000 });
  assert.match(out, /^Usage: \.\/process-agenda\.sh/);
  assert.match(out, /--type T/);
  assert.doesNotMatch(out, /Step 1|Processing date|No date provided/);
});

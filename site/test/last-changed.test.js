// Change dates for sitemap.xml: git log parsing, file → page mapping, newest wins.
// Run: npm test (root) or node --test site/test/last-changed.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { sourceKey, parseGitLog, newest, bySource, meetingLastChanged } from '../lib/last-changed.js';

test('sourceKey maps each source file to the page it feeds', () => {
  assert.equal(sourceKey('agenda-scraper/data/meeting_2944_2026-12-10.json'), 'agenda:2944');
  assert.equal(sourceKey('transcript-cleaner/processor/data/processed/processed_transcript_2720_2026-12-03.json'), 'transcript:2720');
  assert.equal(sourceKey('transcript-cleaner/processor/data/video_mapping_2720.json'), 'transcript:2720');
  assert.equal(sourceKey('agenda-scraper/data/vrb/vrb_2026-12-08.json'), 'vrb:2026-12-08');
});

test('sourceKey ignores files no page is built from', () => {
  for (const f of ['meeting_2944_2026-12-10_old.json', 'video_mapping.json', 'withdrawn-documents.json', 'transcript_2720_2026-12-03.json']) {
    assert.equal(sourceKey(`agenda-scraper/data/${f}`), null, f);
  }
});

const LOG = [
  '\x002026-12-10T21:00:00-05:00\n\nagenda-scraper/data/meeting_1_2026-12-10.json\n',
  '\x002026-12-08T09:00:00-05:00\n\nagenda-scraper/data/meeting_1_2026-12-10.json\nagenda-scraper/data/meeting_2_2026-12-10.json\n',
  '\x002026-12-12T08:00:00-05:00\n\ntranscript-cleaner/processor/data/video_mapping_70.json\n',
  '\x002026-12-11T08:00:00-05:00\n\ntranscript-cleaner/processor/data/processed/processed_transcript_70_2026-12-10.json\n',
].join('');

test('parseGitLog keeps the newest commit for each file', () => {
  const dates = parseGitLog(LOG);
  assert.equal(dates.size, 4);
  assert.equal(dates.get('agenda-scraper/data/meeting_1_2026-12-10.json').toISOString(), '2026-12-11T02:00:00.000Z');
  assert.equal(parseGitLog('').size, 0);
});

test('a meeting takes the newest of its agenda, addenda, transcript and video', () => {
  const sources = bySource(parseGitLog(LOG));
  const at = (m) => meetingLastChanged(sources, m);
  assert.equal(at({ id: 2, addendum_ids: null, transcript_source_id: null }), '2026-12-08T14:00:00.000Z');
  assert.equal(at({ id: 2, addendum_ids: '[1]', transcript_source_id: null }), '2026-12-11T02:00:00.000Z');
  assert.equal(at({ id: 2, addendum_ids: '[1]', transcript_source_id: '70' }), '2026-12-12T13:00:00.000Z');
});

test('an unknown date is null, never today', () => {
  assert.equal(newest([]), null);
  assert.equal(newest([null, undefined]), null);
  assert.equal(meetingLastChanged(new Map(), { id: 9, addendum_ids: null, transcript_source_id: '9' }), null);
});

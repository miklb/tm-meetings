// lib/diff-meeting.js — the structured diff json-scraper.js writes to the
// public per-meeting change log — and the is-new chip the agenda post draws
// from that log. Run with `npm test`.
//
// Documents pair by title and count copies: on 10/26/26 a revised memo landed
// under the original's exact filename (meeting 2989) and the change log
// recorded nothing. Logged, it must badge the new link, not both.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { computeMeetingDiff, diffIsEmpty, pairDocumentsByTitle } = require('../lib/diff-meeting');
const { appendOrMergeEntry } = require('../lib/change-log');
const { collectNewDocDates, newDocumentDates } = require('../json-to-markdown');
const { formatShortDate } = require('../lib/agenda-content');

const doc = (title, publishId) => ({ title, url: `https://example.test/${title}?publishId=${publishId}` });
const item = (agendaItemId, supportingDocuments) => ({
  number: 1, agendaItemId, fileNumber: '', title: 'Item', supportingDocuments,
});
const meeting = (agendaItems) => ({ agendaType: 'FINAL', agendaItems });

test('a second copy under an existing title is logged as added', () => {
  const before = meeting([item('28272', [doc('MEMO.PDF', 217097)])]);
  const after = meeting([item('28272', [doc('MEMO.PDF', 217130), doc('MEMO.PDF', 217131)])]);
  const diff = computeMeetingDiff(before, after);
  assert.equal(diffIsEmpty(diff), false);
  assert.deepEqual(diff.documentsAdded, [{ itemNumber: 1, itemFileNumber: '', filename: 'MEMO.PDF', copy: 2 }]);
});

test('a new title carries no copy number', () => {
  const before = meeting([item('10', [doc('A', 1)])]);
  const after = meeting([item('10', [doc('A', 101), doc('B', 102)])]);
  assert.deepEqual(computeMeetingDiff(before, after).documentsAdded, [{ itemNumber: 1, itemFileNumber: '', filename: 'B' }]);
});

test('the second copy is logged and badged alone', () => {
  const memo = 'MEMO.PDF';
  const before = meeting([item('28272', [doc(memo, 217097)])]);
  const after = meeting([item('28272', [doc(memo, 217130), doc(memo, 217131)])]);
  const log = { meetingId: '2989', meetingDate: '2026-10-29', firstSeenAt: null, entries: [] };
  appendOrMergeEntry(log, { newDocuments: computeMeetingDiff(before, after).documentsAdded }, '2026-10-26');
  assert.equal(log.entries[0].newDocuments.length, 1);
  assert.deepEqual(newDocumentDates(after.agendaItems[0], collectNewDocDates(log)), [null, '2026-10-26']);
});

test('a logged first copy does not swallow a later second copy', () => {
  const log = { entries: [] };
  appendOrMergeEntry(log, { newDocuments: [{ itemNumber: 1, itemFileNumber: '', filename: 'A.pdf' }] }, '2026-10-01');
  appendOrMergeEntry(log, { newDocuments: [{ itemNumber: 1, itemFileNumber: '', filename: 'A.pdf', copy: 2 }] }, '2026-10-05');
  assert.equal(log.entries.length, 2);
});

test('an entry without a copy number badges every link under its title, as before', () => {
  const it = item('10', [doc('A', 1), doc('A', 2), doc('B', 3)]);
  const log = { entries: [{ newDocuments: [{ itemNumber: 1, filename: 'A' }] }] };
  assert.deepEqual(newDocumentDates(it, collectNewDocDates(log)), ['', '', null]);
});

// 12/10/26 evening, REZ-26-110: one document landed Monday, three Tuesday.
// The digest counts them per day; each chip has to say which day.
test('each new document carries the date its log entry recorded', () => {
  const it = item('29462', [doc('STAFF REPORT.PDF', 1), doc('RESOLUTION.PDF', 2), doc('WRITTEN COMMENTS.PDF', 3), doc('FINAL ORDINANCE.PDF', 4)]);
  const log = { entries: [] };
  appendOrMergeEntry(log, { newDocuments: [{ itemNumber: 1, itemFileNumber: 'REZ-26-110', filename: 'RESOLUTION.PDF' }] }, '2026-12-07');
  appendOrMergeEntry(log, { newDocuments: [
    { itemNumber: 1, itemFileNumber: 'REZ-26-110', filename: 'WRITTEN COMMENTS.PDF' },
    { itemNumber: 1, itemFileNumber: 'REZ-26-110', filename: 'FINAL ORDINANCE.PDF' },
  ] }, '2026-12-08');
  assert.deepEqual(newDocumentDates(it, collectNewDocDates(log)), [null, '2026-12-07', '2026-12-08', '2026-12-08']);
});

test('the earlier date wins when a document is logged twice', () => {
  const log = { entries: [
    { date: '2026-12-08', newDocuments: [{ itemNumber: 1, filename: 'A' }] },
    { date: '2026-12-07', newDocuments: [{ itemNumber: 1, filename: 'A' }] },
  ] };
  assert.equal(collectNewDocDates(log).get('1::A'), '2026-12-07');
});

test('chip dates use AP month style', () => {
  assert.equal(formatShortDate('2026-12-07'), 'Dec. 7');
  assert.equal(formatShortDate('2026-09-30'), 'Sept. 30');
  assert.equal(formatShortDate('2026-03-05'), 'March 5');
});

test('rotated URLs alone add nothing', () => {
  const before = meeting([item('10', [doc('A', 1), doc('A', 2), doc('B', 3)])]);
  const after = meeting([item('10', [doc('A', 101), doc('A', 102), doc('B', 103)])]);
  assert.equal(diffIsEmpty(computeMeetingDiff(before, after)), true);
});

test('copies pair in page order; the surplus is the change', () => {
  const a1 = doc('A', 1);
  const a2 = doc('A', 2);
  const b = doc('B', 3);
  const { added, removed, matched } = pairDocumentsByTitle([a1, a2, b], [doc('a ', 101), b]);
  assert.deepEqual(added, []);
  assert.deepEqual(removed, [a2]);
  assert.equal(matched.length, 2);
  assert.equal(matched[0][0], a1); // whitespace and case don't split a title
});

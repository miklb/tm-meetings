// Markdown copy of a meeting page: items, documents, transcript turns.
// Run: npm test (root) or node --test site/test/meeting-markdown.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { cleanTitle, meetingMarkdown } from '../lib/meeting-markdown.js';

const site = { url: 'https://meetings.example', supportLine: { text: 'Reader-funded. Support it at', url: 'https://example.org/donate/' } };
const base = {
  id: 7, title: 'City Council — December 3, 2026', date: '2026-12-03', item_count: 1,
  source_url: 'https://onbase.example/7', last_changed: '2026-12-04T10:00:00.000Z',
  items: [{ item_number: 4, file_number: 'CM26-1', title: 'File No. CM26-1\nA report  on\ntrees.', background: ' Trees. ',
    documents: [{ title: 'Memo (1).pdf', mirrored_url: 'https://docs.example/a b.pdf', source_url: 'https://city.example/a' }] }],
  addendum: null, videos: [], transcript_segments: [], transcript_baseline: null,
};

test('cleanTitle drops the file number line', () => {
  assert.equal(cleanTitle('File No. CM26-1\nA report'), 'A report');
  assert.equal(cleanTitle(null), '');
});

test('front matter, item, mirrored document and supporter line', () => {
  const md = meetingMarkdown(base, site);
  assert.ok(md.startsWith('---\ntitle: "City Council — December 3, 2026"\nurl: "https://meetings.example/meetings/7/"\n'));
  assert.match(md, /^updated: 2026-12-04T10:00:00.000Z$/m);
  assert.match(md, /^### 4\. File No\. CM26-1\n\nA report on trees\.$/m);
  assert.match(md, /^- \[Memo \(1\)\.pdf\]\(https:\/\/docs\.example\/a%20b\.pdf\)$/m);
  assert.ok(md.endsWith('*Reader-funded. Support it at https://example.org/donate/.*\n'));
  assert.doesNotMatch(md, /## Transcript|## Video/);
});

test('an unnumbered walk-on is labeled, not "null."', () => {
  const md = meetingMarkdown({ ...base, items: [{ item_number: null, file_number: null, title: 'Memo.', documents: [] }] }, site);
  assert.match(md, /^### Walk-on\n\nMemo\.$/m);
});

test('a note about the agenda sits between the facts and the agenda', () => {
  const md = meetingMarkdown({ ...base, agenda_note: 'No supporting documents.' }, site);
  assert.match(md, /Official agenda: https:\/\/onbase\.example\/7\n\nNo supporting documents\.\n\n## Agenda/);
});

test('consecutive segments from one speaker become one turn', () => {
  const md = meetingMarkdown({ ...base, transcript_segments: [
    { speaker: 'Chair', timestamp: '9:00:00AM', text: 'Call to order.' },
    { speaker: 'Chair', timestamp: '9:00:05AM', text: 'Roll call.' },
    { speaker: 'Clerk', timestamp: '9:00:10AM', text: 'Here.' },
  ] }, site);
  assert.match(md, /\*\*Chair\*\* · 9:00:00AM\n\nCall to order\. Roll call\.\n\n\*\*Clerk\*\* · 9:00:10AM\n\nHere\./);
});

// json-to-markdown.js writes a new agenda post to <year>/agendas/ and updates
// an existing one wherever it already is. If the lookup missed a folder, a
// re-scrape would write a second post with a new publish date and none of the
// hand edits. Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { writePost } = require('../json-to-markdown');

const post = {
  title: '1/7/27 - Regular Meeting',
  slug: '1-7-27-regular-meeting',
  fileStem: '2027-01-07-regular-meeting',
  excerpt: 'Agenda.',
  hasMap: false,
  meetingDate: '2027-01-07',
  body: '<p>new body</p>',
};

const published = (slug, meetingDate) => `---
title: "Agenda"
date: 2027-01-01T19:45:00-05:00
slug: "${slug}"
permalink: "/tampa-city-council/agendas/${slug}/"
meetingDate: "${meetingDate}"
---

<p>old body</p>
`;

function setup(files = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'post-folders-'));
  const destDir = path.join(root, 'posts');
  const recordDir = path.join(root, 'agendas');
  fs.mkdirSync(destDir);
  fs.mkdirSync(recordDir);
  for (const [name, src] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(destDir, name)), { recursive: true });
    fs.writeFileSync(path.join(destDir, name), src);
  }
  const list = () => fs.readdirSync(destDir, { recursive: true }).filter(f => f.endsWith('.md')).sort();
  const read = name => fs.readFileSync(path.join(destDir, name), 'utf8');
  return { destDir, list, read, opts: { recordDir, today: '2027-01-02' } };
}

test('a new post goes in <year>/agendas/, creating the folder', () => {
  const { destDir, list, opts } = setup();
  writePost(post, destDir, opts);
  assert.deepEqual(list(), ['2027/agendas/1-7-27-regular-meeting.md']);
});

test('a re-run updates the post in agendas/ and keeps its publish date', () => {
  const name = '2027/agendas/1-7-27-regular-meeting.md';
  const { destDir, list, read, opts } = setup({ [name]: published(post.slug, post.meetingDate) });
  writePost(post, destDir, opts);
  assert.deepEqual(list(), [name]);
  assert.match(read(name), /new body/);
  assert.match(read(name), /^date: 2027-01-01T19:45:00-05:00$/m);
});

test('a post sitting directly in <year>/ is updated there, not duplicated', () => {
  const name = '2027/1-7-27-regular-meeting.md';
  const { destDir, list, read, opts } = setup({ [name]: published(post.slug, post.meetingDate) });
  writePost(post, destDir, opts);
  assert.deepEqual(list(), [name]);
  assert.match(read(name), /new body/);
});

test('a renamed meeting finds its post in agendas/ by date and keeps the url', () => {
  const name = '2027/agendas/1-7-27-regular-meeting-evening.md';
  const { destDir, list, read, opts } = setup({ [name]: published('1-7-27-regular-meeting-evening', post.meetingDate) });
  writePost(post, destDir, opts);
  assert.deepEqual(list(), [name]);
  assert.match(read(name), /^permalink: "\/tampa-city-council\/agendas\/1-7-27-regular-meeting-evening\/"$/m);
});

test("the same day's preview in previews/ is never touched", () => {
  const name = '2027/previews/1-7-27-preview.md';
  const src = published('1-7-27-preview', post.meetingDate).replace('/agendas/', '/preview/');
  const { destDir, list, read, opts } = setup({ [name]: src });
  writePost(post, destDir, opts);
  assert.deepEqual(list(), ['2027/agendas/1-7-27-regular-meeting.md', name]);
  assert.equal(read(name), src);
});

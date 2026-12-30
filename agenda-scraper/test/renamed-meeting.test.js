// A clerk rename must not give a meeting a second agenda post or move its URL.
// On 12/3/26 the evening meeting was "City Council Evening, December 3, 2026"
// until four days after the meeting, then "City Council Evening". The computed
// slug changed with it, the post lookup (by slug only) missed the published
// post, and the archive's agenda re-check wrote a duplicate beside it and
// pointed the agendas/ record (which notify.js links alerts to) at a URL that
// didn't exist. Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { writePost } = require('../json-to-markdown');

const OLD_SLUG = '12-3-26-regular-meeting-evening-december-3-2026';
const NEW_SLUG = '12-3-26-regular-meeting-evening-land-use';

// What generateMarkdownPost computes after the rename.
const post = {
  title: '12/3/26 - Regular Meeting & Evening Land Use',
  slug: NEW_SLUG,
  legacySlug: NEW_SLUG,
  fileStem: '2026-12-03-regular-meeting-evening-land-use',
  excerpt: 'Agenda.',
  hasMap: false,
  meetingDate: '2026-12-03',
  body: '<p>regenerated body</p>',
};

function frontMatter(slug, extra = '') {
  return `---\ntitle: "12/3/26 - Regular Meeting & Evening, December 3, 2026"\n` +
    `date: 2026-11-27T11:54:37-05:00\nslug: "${slug}"\n` +
    `permalink: "/tampa-city-council/agendas/${slug}/"\nmeetingDate: "2026-12-03"\n${extra}---`;
}

function setup({ record = true, published = true, preview = false } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'renamed-meeting-'));
  const destDir = path.join(root, 'posts');
  const yearDir = path.join(destDir, '2026');
  const recordDir = path.join(root, 'agendas');
  fs.mkdirSync(yearDir, { recursive: true });
  fs.mkdirSync(recordDir);
  const postPath = path.join(yearDir, `${OLD_SLUG}.md`);
  const publishedSrc = `${frontMatter(OLD_SLUG)}\n\n<p>published body</p>\n`;
  if (published) fs.writeFileSync(postPath, publishedSrc);
  if (record) fs.writeFileSync(path.join(recordDir, 'agenda_2026-12-03.md'), `${frontMatter(OLD_SLUG)}\n\n<p>old record</p>\n`);
  const previewPath = path.join(yearDir, '12-3-26-preview.md');
  const previewSrc = '---\ntitle: "Preview"\npermalink: "/tampa-city-council/preview/12-3-26-preview/"\nmeetingDate: "2026-12-03"\n---\n\n<p>preview</p>\n';
  if (preview) fs.writeFileSync(previewPath, previewSrc);
  return { destDir, yearDir, recordDir, postPath, publishedSrc, previewPath, previewSrc };
}

const recordOf = (recordDir) => fs.readFileSync(path.join(recordDir, 'agenda_2026-12-03.md'), 'utf8');

test('after the meeting, a renamed meeting leaves its published post alone and adds no second post', () => {
  const { destDir, yearDir, recordDir, postPath, publishedSrc } = setup();
  writePost(post, destDir, { today: '2026-12-08', recordDir });
  assert.deepEqual(fs.readdirSync(yearDir), [`${OLD_SLUG}.md`]);
  assert.equal(fs.readFileSync(postPath, 'utf8'), publishedSrc);
  const record = recordOf(recordDir);
  assert.match(record, /regenerated body/);
  assert.match(record, new RegExp(`^permalink: "/tampa-city-council/agendas/${OLD_SLUG}/"$`, 'm'));
});

test('without a record, the post is still found by its meetingDate', () => {
  const { destDir, yearDir, recordDir, postPath, publishedSrc } = setup({ record: false });
  writePost(post, destDir, { today: '2026-12-08', recordDir });
  assert.deepEqual(fs.readdirSync(yearDir), [`${OLD_SLUG}.md`]);
  assert.equal(fs.readFileSync(postPath, 'utf8'), publishedSrc);
});

test('the nightly run (no tm-static checkout) keeps the recorded permalink', () => {
  const { recordDir } = setup({ published: false });
  writePost(post, undefined, { recordDir });
  assert.match(recordOf(recordDir), new RegExp(`^slug: "${OLD_SLUG}"$`, 'm'));
});

test('before the meeting, a rename updates the published post in place and keeps its URL', () => {
  const { destDir, yearDir, recordDir, postPath } = setup();
  writePost(post, destDir, { today: '2026-12-02', recordDir });
  assert.deepEqual(fs.readdirSync(yearDir), [`${OLD_SLUG}.md`]);
  const out = fs.readFileSync(postPath, 'utf8');
  assert.match(out, /regenerated body/);
  assert.match(out, new RegExp(`^permalink: "/tampa-city-council/agendas/${OLD_SLUG}/"$`, 'm'));
  assert.match(out, /^date: 2026-11-27T11:54:37-05:00$/m);
});

test('a preview with the same meetingDate is not taken for the agenda post', () => {
  const { destDir, yearDir, recordDir, previewPath, previewSrc } = setup({ record: false, published: false, preview: true });
  writePost(post, destDir, { today: '2026-12-02', recordDir });
  assert.deepEqual(fs.readdirSync(yearDir).sort(), ['12-3-26-preview.md', 'agendas']);
  assert.deepEqual(fs.readdirSync(path.join(yearDir, 'agendas')), [`${NEW_SLUG}.md`]);
  assert.equal(fs.readFileSync(previewPath, 'utf8'), previewSrc);
});

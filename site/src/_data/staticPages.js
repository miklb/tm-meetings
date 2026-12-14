const path = require('path');
const { fileDates, newest } = require('../../lib/last-changed.js');

// Hand-written pages for sitemap.xml, dated by their own template.
const ROOT = path.resolve(__dirname, '..', '..', '..');
const PAGES = [
  { url: '/about/', file: 'site/src/about.md' },
  { url: '/notifications/', file: 'site/src/notifications.njk' },
];

module.exports = function () {
  const dates = fileDates(ROOT, PAGES.map((p) => p.file));
  return PAGES.map((p) => ({ url: p.url, last_changed: newest([dates.get(p.file)]) }));
};

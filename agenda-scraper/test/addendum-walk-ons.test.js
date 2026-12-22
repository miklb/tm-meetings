// Late items on addenda. Fixtures are cut down from OnBase 2758, 2823, 2984, 3013
// and 2652. Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { parseAgendaTable, parseStaticAddendumItems, addWalkOnItems } = require('../lib/http-utils');
const { extractFileNumber } = require('../json-scraper');

const heading = (text) => `<p><span style="text-decoration:underline">${text}</span></p>`;
const table = (label, content) => `<table><tbody><tr><td>${label}</td><td>${content}</td></tr></tbody></table>`;
const link = (id, text) => `<p><a href="javascript:loadAgendaItem(${id},false);">${text}</a></p>`;
const WALK_ONS = heading('OFF-THE-AGENDA ITEMS/NEW BUSINESS (walk-ons):');
const REMOVED = heading('ITEMS REMOVED FROM COMMITTEE REPORTS/CONSENT AGENDA FOR DISCUSSION OR SEPARATE VOTE:');
const OTHER = heading('OTHER CHANGES TO THE MEETING OR AGENDA:');
const linked = (html) => addWalkOnItems(html, parseAgendaTable(html, extractFileNumber), extractFileNumber);
const summary = (items) => items.map((i) => [i.number, i.agendaItemId, i.extractedFileNumber, i.addendumSection]);

test('a late item with a blank or unusual label is kept', () => {
  const html = WALK_ONS + table('', '<p>File No. E2026-8 CH 2</p><p>An Ordinance of the City of Tampa</p>')
    + table('Unfinished Business', '<p>Discussion on Legislative Budgetary Priorities</p>')
    + OTHER + table('34.', link(1, 'File No. CM26-1'));
  const items = linked(html);
  assert.deepEqual(summary(items), [[34, '1', 'CM26-1', undefined], [null, null, 'E2026-8', 'walkons'], [null, null, null, 'walkons']]);
  assert.equal(items[2].rawText, 'Discussion on Legislative Budgetary Priorities');
});

test('a linked late item keeps its id, so its documents are fetched', () => {
  const html = WALK_ONS + table('Walk-on:', link(16440, 'File No. BA25-18932')) + REMOVED + table('32.', link(7, 'File No. DEO25-19315'));
  assert.deepEqual(summary(linked(html)).at(-1), [null, '16440', 'BA25-18932', 'walkons']);
});

test('an addendum with nothing but a late item is not empty', () => {
  const html = WALK_ONS + table('', '<p>Memorandum from Chair Clendenin</p>') + REMOVED + OTHER;
  assert.deepEqual(summary(parseStaticAddendumItems(html, extractFileNumber)), [[null, null, null, 'walkons']]);
});

test('unlabelled tables under the other headings, and inside an item, are not items', () => {
  const html = WALK_ONS + table('', '<p>Resolution.</p>' + table('', 'Term: three years')) + OTHER + table('', '<p>*R/F = Receive and File</p>');
  assert.equal(parseStaticAddendumItems(html, extractFileNumber).length, 1);
});

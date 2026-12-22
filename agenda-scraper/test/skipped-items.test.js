// Items the clerk laid out differently from the rest. Fixtures are cut down from
// OnBase 161 (item 3), 162 (item 5) and 2618 (items 1 and 2). Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { parseAgendaTable, addSkippedItems } = require('../lib/http-utils');
const { extractFileNumber } = require('../json-scraper');

const link = (id, text) => `<p><a href="javascript:loadAgendaItem(${id},false);">${text}</a></p>`;
const row = (...cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join('')}</tr>`;
const table = (...rows) => `<table><tbody>${rows.join('')}</tbody></table>`;
const parse = (...tables) => {
  const html = `<html><body>${tables.join('')}</body></html>`;
  const found = parseAgendaTable(html, extractFileNumber);
  return { found, all: addSkippedItems(html, found, extractFileNumber) };
};

test('an item with no link is kept, without an id', () => {
  const { all } = parse(
    table(row('2.', link(4637, 'Election of the Chair Pro-Tem'))),
    table(row('3.', '<p>Election by City Council for the Chairman of the CRA.</p>')),
    table(row('4.', link(4639, 'Election by City Council for the Vice-Chairman of the CRA'))),
  );
  assert.deepEqual(all.map((i) => [i.number, i.agendaItemId]), [[2, '4637'], [3, null], [4, '4639']]);
  assert.equal(all[1].rawText, 'Election by City Council for the Chairman of the CRA.');
});

test('items after a blank cell, or lower in a shared table, keep their id and number', () => {
  const { all } = parse(
    table(row('', '1.', link(1569, 'File No. CM25-15691')), row('<p>WORKSHOPS</p>'), row('', '2.', link(1815, 'File No. CM25-18153'))),
    table(row('3.', link(1410, 'File No. CM24-4657'))),
  );
  assert.deepEqual(all.map((i) => [i.number, i.agendaItemId, i.extractedFileNumber]),
    [[1, '1569', 'CM25-15691'], [2, '1815', 'CM25-18153'], [3, '1410', 'CM24-4657']]);
});

test('an addendum lists only the numbers it changes', () => {
  const { all } = parse(table(row('29.', link(1, 'File No. PW24-4852'))), table(row('72.', '<p>File No. DE1-23-235-C (Will not be heard; Mis-noticed)</p>')));
  assert.deepEqual(all.map((i) => [i.number, i.agendaItemId]), [[29, '1'], [72, null]]);
});

test('an agenda with every number is returned as it was', () => {
  const { found, all } = parse(
    table(row('1.', link(1, 'File No. CM24-1') + table(row('3.', 'a step inside the item')))),
    table(row('2.', link(2, 'File No. CM24-2'))),
  );
  assert.equal(all, found);
  assert.deepEqual(all.map((i) => i.number), [1, 2]);
});

// Agendas from before Nov. 16, 2023: one static page, no item links or
// documents. Fixtures are cut down from real pages (OnBase 1820, 1563, 2217,
// 2321, 1812). Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {
  isPreSwitchAgenda, titleDates, wrongAgendaDate, extractPreSwitchAgendaType, preSwitchFileNumber, parsePreSwitchAgendaItems,
} = require('../lib/http-utils');
const { extractFileNumber } = require('../json-scraper');

const row = (...cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join('')}</tr>`;
const table = (...rows) => `<table><tbody>${rows.join('')}</tbody></table>`;
const page = (...tables) => `<html><body><div><h1>The Tampa City Council</h1>
  <div><p>REGULAR FINAL AGENDA</p><p>DATE: 09/07/2023 TIME: 9:00 A.M.</p></div>${tables.join('')}</div></body></html>`;
const parse = (html) => parsePreSwitchAgendaItems(html, extractFileNumber);

test('the date decides which agendas are old, and an unreadable date never does', () => {
  assert.equal(isPreSwitchAgenda('11/9/2023'), true);
  assert.equal(isPreSwitchAgenda('September 7, 2023'), true);
  assert.equal(isPreSwitchAgenda('11/16/2023'), false);
  assert.equal(isPreSwitchAgenda('January 7, 2027'), false);
  assert.equal(isPreSwitchAgenda(''), false);
});

test('items carry number, file number, description and the heading above them', () => {
  const items = parse(page(
    table(row('CEREMONIAL ACTIVITIES:')),
    table(row('<p>1.</p>', '<p>File No. E2023-15</p><p>Presentation of commendation.</p>')),
    table(row('<p>2a.</p>', '<p>File No. CM23-83539</p><p>Commendation, part one.</p>')),
    table(row('<p>2b.</p>', '<p>File No. CM23-83540</p><p>Commendation, part two.</p>')),
  ));
  assert.deepEqual(items.map((i) => i.number), [1, '2a', '2b']);
  assert.deepEqual(items.map((i) => i.extractedFileNumber), ['E2023-15', 'CM23-83539', 'CM23-83540']);
  assert.equal(items[0].rawText, 'File No. E2023-15\nPresentation of commendation.');
  assert.equal(items[0].section, 'CEREMONIAL ACTIVITIES:');
  assert.equal(items[0].agendaItemId, null);
});

test('a blank first cell and two items in one table are both read', () => {
  const items = parse(page(
    table(row('', '11.', 'File No. REZ-23-10<br>Public hearing.')),
    table(row('12.', 'File No. CM23-1234<br>Report.'), row('13.', 'File No. CM23-1235<br>Report.')),
  ));
  assert.deepEqual(items.map((i) => i.number), [11, 12, 13]);
});

test('a numbered table inside an item is part of that item', () => {
  const items = parse(page(table(row('4.', `File No. CM23-9${table(row('1.', 'First waiver'))}`))));
  assert.equal(items.length, 1);
});

test('"continued" headings and public notices do not replace the heading', () => {
  const items = parse(page(
    table(row('Public Safety Committee (Items 7 through 8)<br>Luis Viera, Chair')),
    table(row('COMMITTEE REPORTS CONSENT AGENDA (ITEMS 6 THROUGH 60) continued:')),
    table(row('The public and citizens of the City of Tampa will be able to watch. '.repeat(4))),
    table(row('7.', 'File No. PS23-83419<br>Resolution.')),
  ));
  assert.equal(items[0].section, 'Public Safety Committee (Items 7 through 8)');
});

test('file numbers come from the head of the item only', () => {
  const fn = (t) => preSwitchFileNumber(t, extractFileNumber);
  assert.equal(fn('File No. TA/CPA 22-28\nOrdinance'), 'TA/CPA22-28');
  assert.equal(fn('REZ-23-18 (UNAN; Carlson absent)\nOrdinance'), 'REZ-23-18');
  assert.equal(fn('Memorandum requesting the report. (To be R/F)'), null);
  assert.equal(fn('CRA staff to report on the FY24-25 plan'), null);
});

test('the final or draft label is read outside the heading', () => {
  assert.equal(extractPreSwitchAgendaType(page()), 'FINAL');
  assert.equal(extractPreSwitchAgendaType(page().replace('FINAL', 'DRAFT')), 'DRAFT');
  assert.equal(extractPreSwitchAgendaType('<body>NOTICE OF SPECIAL CALL RETREAT</body>'), null);
});

test('an agenda printed with another date is caught', () => {
  assert.equal(wrongAgendaDate(page(), ['2023-09-07']), null);
  assert.equal(wrongAgendaDate(page().replace('AGENDA</p><p>DATE: 09/07/2023', 'AGENDADATE: 08/03/2023'), ['2023-07-27']), '2023-08-03');
  assert.equal(wrongAgendaDate('<body>No date here</body>', ['2023-06-08']), null);
});

test('the date check reads current agendas too, and trusts either date in the title', () => {
  const current = '<body><p>CITY OF TAMPA</p><p>Council Regular</p><p>Thursday, October 3, 2024</p><p>9:00 AM</p><p>Minutes of September 19, 2024</p></body>';
  assert.equal(wrongAgendaDate(current, ['2024-10-03']), null);
  assert.equal(wrongAgendaDate(current, ['2024-10-17']), '2024-10-03');
  const dates = titleDates('<title>City Council Regular - October 13, 2024 - 10/3/2024 9:00:00 AM - OnBase Agenda Online</title>');
  assert.deepEqual(dates, ['2024-10-13', '2024-10-03']);
  assert.equal(wrongAgendaDate(current, dates), null, 'a mistyped name does not lose the agenda');
  assert.equal(wrongAgendaDate(current, titleDates('<title>View Meeting</title>')), null, 'no title date, no verdict');
});

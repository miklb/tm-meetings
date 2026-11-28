// scripts/lib/notify-payload.js — what an alert can match. Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { financialText, councilItem, councilMeeting, loadDispatchMeetings } = require('../lib/notify-payload');
const { searchableText, buildMatchers, matchItem } = require('../../site/lib/keyword-matcher.js');

// Shaped like a scraped item and its funding-manifest entry; the contact is invented.
const RAW = {
  number: 11, agendaItemId: 27918, fileNumber: 'NCA26-28690',
  title: 'File No. NCA26-28690\nResolution assessing the costs of mowing',
  rawTitle: 'File No. NCA26-28690\nResolution assessing the costs of mowing',
  background: 'Lots were cleared after notice.',
  location: '3610 North 31st Street',
  summaryText: 'City of Tampa\nAgenda Item Request\nDepartment: Neighborhood Enhancement\nCouncil Regular\nContactPat Example 555-0100\n',
  projectedCosts: {
    fiscalImpactStatement: 'Revenue will be received by the Neighborhood Enhancement Division.',
    projectedCostsRaw: '00101.290400.369100 $1,674.82 (Revenue)\nGeneral Fund. Neighborhood Enhancement. Property Maintenance Liens',
    rows: [{ accountCode: '00101.290400.369100', amount: '$1,674.82', description: 'General Fund. Neighborhood Enhancement. Property Maintenance Liens P: 1002953 O: NE T: 30' }],
  },
  staffReport: null,
  supportingDocuments: [{ title: 'Summary Sheet- COVER SHEET', url: 'https://onbase/1', mirroredUrl: 'https://r2/1' }, { originalText: 'MOWING RESO', url: 'https://onbase/2' }],
};
const FUNDING = {
  agendaItemId: '27918',
  fiscalImpactStatement: 'Revenue will be received by the Neighborhood Enhancement Division.',
  rows: [{ description: 'General Fund | Neighborhood Enhancement | Lot Clearing', enriched: { fund: { name: 'General Fund' }, project: { name: 'Lot Clearing Program' } } }],
};

test('a council item carries what the post shows, plus the department; no Summary Sheet text, amounts or account codes', () => {
  const sent = councilItem(RAW, FUNDING);
  assert.equal(sent.department, 'Neighborhood Enhancement', 'parsed from the stored sheet when the scrape predates the field');
  assert.equal(sent.location, '3610 North 31st Street');
  assert.deepEqual(sent.supportingDocuments.map(d => d.title), ['Summary Sheet- COVER SHEET', 'MOWING RESO']);
  assert.equal(sent.supportingDocuments[0].url, 'https://r2/1');
  const flat = JSON.stringify(sent);
  for (const absent of ['summaryText', 'Pat Example', '555-0100', '$1,674.82', '00101.290400', 'P: 1002953']) {
    assert.ok(!flat.includes(absent), `payload carries "${absent}"`);
  }
});

test('financial text: fiscal statements, source descriptions and resolved names, once each', () => {
  assert.deepEqual(financialText(RAW.projectedCosts, FUNDING), [
    'Revenue will be received by the Neighborhood Enhancement Division.',
    'General Fund. Neighborhood Enhancement. Property Maintenance Liens',
    'General Fund | Neighborhood Enhancement | Lot Clearing',
    'General Fund',
    'Lot Clearing Program',
  ]);
  assert.deepEqual(financialText(null, null), []);
});

test('the scraped department field wins, even when empty', () => {
  assert.equal(councilItem({ ...RAW, department: 'Parks and Recreation' }).department, 'Parks and Recreation');
  assert.equal(councilItem({ ...RAW, department: '' }).department, '');
});

test('keywords hit the department, the financial impact and the address; never a house number in a budget line', () => {
  const sent = councilItem(RAW, FUNDING);
  const hits = (keyword) => matchItem(sent, buildMatchers([{ keyword, matchType: 'contains' }])).size;
  assert.equal(hits('neighborhood enhancement'), 1);
  assert.equal(hits('lot clearing program'), 1);
  assert.equal(hits('property maintenance liens'), 1);
  assert.equal(hits('31st street'), 1);
  assert.equal(hits('2904'), 0, 'account code segment');
  assert.equal(hits('pat example'), 0);
});

test('councilMeeting joins the manifest by agendaItemId and keeps the special-meeting title', () => {
  const data = { meetingId: 2942, meetingType: 'special', meetingName: 'Special Call', formattedDate: '2026-12-03', meetingDate: 'December 3, 2026', agendaItems: [RAW] };
  const m = councilMeeting(data, { agendaUrl: 'https://tampamonitor.com/x/', manifest: { items: [FUNDING] } });
  assert.equal(m.meetingTitle, 'Special Call — December 3, 2026');
  assert.equal(m.agendaUrl, 'https://tampamonitor.com/x/');
  assert.ok(m.agendaItems[0].financial.includes('Lot Clearing Program'));
  const bare = councilMeeting({ ...data, meetingType: 'regular' }, { manifest: null });
  assert.equal(bare.meetingTitle, undefined);
  assert.equal(bare.agendaUrl, null);
});

// Every collected meeting builds, and no payload carries the Summary Sheet.
const DATA_DIR = path.resolve(__dirname, '../../agenda-scraper/data');
const ids = fs.existsSync(DATA_DIR)
  ? fs.readdirSync(DATA_DIR).map(f => (f.match(/^meeting_(\d+)_\d{4}-\d{2}-\d{2}\.json$/) || [])[1]).filter(Boolean)
  : [];

test('every collected meeting builds a payload with no Summary Sheet text in it', { skip: !ids.length && 'no agenda data' }, () => {
  const meetings = loadDispatchMeetings({ dataDir: DATA_DIR, meetingIds: [...new Set(ids)] });
  let items = 0, departments = 0, financial = 0;
  for (const m of meetings) {
    for (const it of m.agendaItems) {
      items++;
      assert.ok(!('summaryText' in it) && !('projectedCosts' in it), `${m.meetingId} item ${it.number}`);
      if (it.department) departments++;
      if (it.financial.length) financial++;
      searchableText(it);
    }
  }
  assert.ok(items > 1000 && departments > 1000 && financial > 300, `${items} items, ${departments} with a department, ${financial} with financial text`);
});

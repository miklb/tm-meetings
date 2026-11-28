// dispatch-notifications.js payloadItem — the server matches only what the
// payload carries; preview-dispatch.js matches the raw agenda item. If they
// differ, the preview and the send disagree after emails have gone out.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { payloadItem } = require('../dispatch-notifications.js');
const { searchableText, departmentOf } = require('../../site/lib/keyword-matcher.js');

const DATA_DIR = path.resolve(__dirname, '../../agenda-scraper/data');
const files = fs.existsSync(DATA_DIR)
  ? fs.readdirSync(DATA_DIR).filter(f => /^meeting_\d+_\d{4}-\d{2}-\d{2}\.json$/.test(f))
  : [];

test('every collected item is matched on the same text whether read raw (preview) or from the payload (server)', { skip: !files.length && 'no agenda data' }, () => {
  let items = 0;
  let withDepartment = 0;
  for (const f of files) {
    const meeting = JSON.parse(fs.readFileSync(path.join(DATA_DIR, f), 'utf8'));
    for (const raw of meeting.agendaItems || []) {
      const sent = payloadItem(raw);
      assert.equal(searchableText(sent), searchableText(raw), `${f} item ${raw.number}`);
      items++;
      if (departmentOf(raw)) withDepartment++;
    }
  }
  assert.ok(items > 1000, `only ${items} items checked`);
  assert.ok(withDepartment > 1000, `only ${withDepartment} items carry a department`);
});

test('payloadItem sends the department, never the rest of the request form', () => {
  const sent = payloadItem({
    number: 11, agendaItemId: 27918, title: 'Resolution', fileNumber: 'NCA26-1',
    summaryText: 'Department: Neighborhood Enhancement\nContactPat Example 555-0100',
  });
  assert.equal(sent.department, 'Neighborhood Enhancement');
  assert.ok(!('summaryText' in sent));
  assert.ok(!JSON.stringify(sent).includes('Pat Example'));
});

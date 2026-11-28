// extractDepartment: the "Department:" line of a Summary Sheet — run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const { extractDepartment } = require('../lib/summary-sheet-parser');

// The header block as pdf text extraction yields it (2942, item 11); the contact is invented.
const HEADER = [
  '',
  'City of Tampa',
  'Agenda Item Request',
  'Department: Neighborhood Enhancement',
  'Council Regular',
  'Submittal Date:                        11/09/2026',
  'Requested Meeting Date: 12/03/2026',
  'ContactPat Example 555-0100',
  'SubjectResolution assessing the costs',
].join('\n');

test('the department is the one line after "Department:", and nothing else from the header', () => {
  assert.equal(extractDepartment(HEADER), 'Neighborhood Enhancement');
});

test('a missing or blank line is empty, and a blank line does not swallow the next one', () => {
  assert.equal(extractDepartment(''), '');
  assert.equal(extractDepartment(undefined), '');
  assert.equal(extractDepartment('City of Tampa\nAgenda Item Request\nCouncil Regular'), '');
  assert.equal(extractDepartment('Department:\nCouncil Regular'), '');
  assert.equal(extractDepartment('Department:   Purchasing   \nCouncil Regular'), 'Purchasing');
});

test('"Department:" inside body text is not the header line', () => {
  assert.equal(extractDepartment('BACKGROUND:\nThe Police Department: staffing levels'), '');
});

// Every Summary Sheet collected so far: one short name per item, never the contact line.
const DATA_DIR = path.join(__dirname, '..', 'data');
const files = fs.existsSync(DATA_DIR) ? fs.readdirSync(DATA_DIR).filter(f => /^meeting_\d+_.*\.json$/.test(f)) : [];

test('collected Summary Sheets yield clean department names', { skip: !files.length && 'no agenda data' }, () => {
  const names = new Set();
  let sheets = 0;
  for (const f of files) {
    for (const item of JSON.parse(fs.readFileSync(path.join(DATA_DIR, f), 'utf8')).agendaItems || []) {
      if (!/\nDepartment:/.test(item.summaryText || '')) continue;
      sheets++;
      const name = extractDepartment(item.summaryText);
      assert.ok(name && name.length <= 60 && !/\n|Contact|\d{3}-\d{4}/.test(name), `${f} item ${item.number}: "${name}"`);
      names.add(name);
    }
  }
  assert.ok(sheets > 1000, `only ${sheets} sheets checked`);
  assert.ok(names.has('Neighborhood Enhancement') && names.has('Parks and Recreation'));
});

// Cancelled meetings keep their agenda in OnBase, headed CANCELLED. Headings are
// from OnBase 2449, 2446 and 2452 (Sept. 26 and Oct. 10, 2024). Run with `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { isCancelledAgenda } = require('../lib/http-utils');

const page = (heading) => `<html><head><title>OnBase Agenda Online</title></head><body><h1>CITY OF TAMPA</h1><h1>Council Workshop</h1>
  <h1>Thursday, September 26, 2024</h1><h1>9:00 AM</h1>${heading}<h1>TAMPA CITY COUNCIL CHAMBERS</h1>
  <p>${'Notice to the public. '.repeat(40)}</p><p>CANCELLATION OF A NOTICED, SCHEDULED HEARING</p>
  <p>The council calendar lists any cancelled sessions.</p><p>File No. REZ-24-1 HEARING CANCELLED; SEE NEXT AGENDA</p></body></html>`;

test('an agenda headed CANCELLED is a cancelled meeting', () => {
  assert.equal(isCancelledAgenda(page('<p>CANCELLED</p><h1>WORKSHOP FINAL AGENDA</h1>')), true);
  assert.equal(isCancelledAgenda(page('<p>CANCELLED </p><h1> CRA REGULAR FINAL AGENDA</h1>')), true);
  assert.equal(isCancelledAgenda(page('<p>CANCELED</p><h1>EVENING DRAFT AGENDA</h1>')), true);
});

test('cancellations mentioned further down are not', () => {
  assert.equal(isCancelledAgenda(page('<h1>WORKSHOP FINAL AGENDA</h1>')), false);
});

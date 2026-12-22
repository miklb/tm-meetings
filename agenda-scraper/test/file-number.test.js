// extractFileNumber — run with `npm test`. Cases are real item headings.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { extractFileNumber } = require('../json-scraper');
const { mapRecordId } = require('../lib/record-locations');

test('plan amendments: typed with a space or closed up, one file number either way', () => {
  // 9/24/26 evening agenda — all five used to come out as "TA/CPA".
  assert.equal(extractFileNumber('File No. TA/CPA 26-05\nPublic Hearing on a publicly initiated request'), 'TA/CPA26-05');
  assert.equal(extractFileNumber('File No. TA/CPA 25-20 (UNAN)\nAn ordinance being presented for second reading'), 'TA/CPA25-20');
  assert.equal(extractFileNumber('File No. TA/CPA25-19\nContinued Public Hearing'), 'TA/CPA25-19');
  assert.equal(extractFileNumber('TA/CPA25-12 Comprehensive plan amendment'), 'TA/CPA25-12');
  assert.equal(extractFileNumber('File No. TA / CPA 24 - 11'), 'TA/CPA24-11');
});

test('a plan amendment mentioned inside another item does not take over its file number', () => {
  assert.equal(
    extractFileNumber('File No. REZ-26-48\nPublic hearing on a rezoning related to TA/CPA 26-05, generally located at 3043 North Florida Avenue'),
    'REZ-26-48'
  );
});

test('the title run straight on, or after a hyphen, is not part of the number', () => {
  assert.equal(extractFileNumber('File No. CM25-16989Staff to provide a written report on a plaque'), 'CM25-16989');
  assert.equal(extractFileNumber('File No. CRA25-19535 - CRA Staff to present on the Franklin Street'), 'CRA25-19535');
  assert.equal(extractFileNumber('File No. DEO26-28141 - Resolution approving an Interlocal Agreement'), 'DEO26-28141');
  assert.equal(extractFileNumber('File No. VAC-25-10Public hearing on application by'), 'VAC-25-10');
  assert.equal(extractFileNumber('File. CRA25-19542CRA Staff to discuss not having funding limits'), 'CRA25-19542');
  assert.equal(extractFileNumber('File No. B2027-2Council to discuss the FY27 Budget'), 'B2027-2');
});

test('an item with no number gets none, whatever hyphens and slashes its text has', () => {
  assert.equal(extractFileNumber('Election by the CRA for the Vice-Chairman of the Community Redevelopment Agency'), null);
  assert.equal(extractFileNumber('Vivian Walker, Director of Internal Audit, transmitting audit report. (To be R/F)'), null);
  assert.equal(extractFileNumber('Public hearing requesting to vacate 15th Avenue lying North of I-4'), null);
  assert.equal(extractFileNumber('CRA staff to report on the FY24-25 plan'), null);
  assert.equal(extractFileNumber('Memorandum regarding CM26-20936'), null);
  assert.equal(extractFileNumber('Administration Update\n\nMemorandum from the Chief of Staff (To be R/F)'), 'Administration Update');
});

test('plan amendments: every spelling the clerk has used', () => {
  assert.equal(extractFileNumber('File No. TA/CPA 26-11A\nPublic Hearing'), 'TA/CPA26-11A');
  assert.equal(extractFileNumber('File No. TA/CPA-23-01\n(Ordinance being presented'), 'TA/CPA23-01');
  assert.equal(extractFileNumber('File No. TA-CPA 23-05\n(Ordinance being presented'), 'TA/CPA23-05');
});

test('less common shapes', () => {
  assert.equal(extractFileNumber('REZ-23-18 (UNAN; Carlson absent)\nOrdinance'), 'REZ-23-18');
  assert.equal(extractFileNumber('File No. VAC-25-0000008\nPublic hearing'), 'VAC-25-0000008');
  assert.equal(extractFileNumber('File No. HPC 2023-03 & HPC 2023-04'), 'HPC 2023-03');
  assert.equal(extractFileNumber('0BFile No. CM24-5717/CM25-20837 – See Item 80'), 'CM24-5717/CM25-20837');
  assert.equal(extractFileNumber('File NO. F26-22365 (Part 1 of 2)'), 'F26-22365');
  assert.equal(extractFileNumber('File No. CIP-CIS FY26-30\nPublic hearing'), 'CIP-CIS', 'the clerk gave a label, not a number');
  assert.equal(extractFileNumber('File No. CO2-26 (UNAN; Hurtak absent at vote)'), 'CO2-26');
  assert.equal(extractFileNumber('File No. BA26-\nResolution'), 'BA26');
});

test('everything else extracts as before', () => {
  assert.equal(extractFileNumber('File No. FDN 25-36-C\nPublic hearing text'), 'FDN 25-36-C');
  assert.equal(extractFileNumber('CM25-12001 Mobility Department to provide a report'), 'CM25-12001');
  assert.equal(extractFileNumber('File No. AB2-26-17\nPublic Hearing on application of 1601 Ybr LLC'), 'AB2-26-17');
  assert.equal(extractFileNumber('REZ-24-15 Rezoning request discussion'), 'REZ-24-15');
  assert.equal(extractFileNumber('Administration Update'), 'Administration Update');
  assert.equal(extractFileNumber(''), null);
});

test('the map id agrees whether the number came from the scraper or was recovered from old data', () => {
  const fresh = { fileNumber: extractFileNumber('File No. TA/CPA 26-05'), rawTitle: 'File No. TA/CPA 26-05' };
  const stale = { fileNumber: 'TA/CPA', rawTitle: 'File No. TA/CPA 26-05' }; // scraped before the fix
  assert.equal(mapRecordId(fresh), 'TA/CPA26-0000005');
  assert.equal(mapRecordId(stale), mapRecordId(fresh));
});

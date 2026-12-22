#!/usr/bin/env node
/**
 * Bring stored file numbers in line with extractFileNumber.
 *
 * Until 2026-12-21 the extractor ran on into the title ("CM25-16989Sta",
 * "CRA25-19535-CRA"), read words as numbers ("R/F", "Vice-Chairman") and lost
 * plan amendments' suffix letters ("TA/CPA 26-11A"). Held meetings are never
 * re-scraped, so this re-derives each number from the item's own text, or from
 * the stored number where the title no longer carries it. The meeting's change
 * log, which posts print, copies the number and is corrected with it. Changes
 * nothing else. Replaces backfill-plan-amendment-numbers.js.
 *
 * Usage: node scripts/backfill-file-numbers.js [--dry-run]
 */

'use strict';

const fs = require('fs');
const path = require('path');
const { extractFileNumber } = require('../json-scraper');

const DATA_DIR = path.join(__dirname, '..', 'data');
const dryRun = process.argv.includes('--dry-run');

let fixed = 0;
const save = (file, raw, data) => {
  if (!dryRun) fs.writeFileSync(file, JSON.stringify(data, null, 2) + (raw.endsWith('\n') ? '\n' : ''));
};

/** Correct a change log's copies of numbers the extractor would not give. */
function fixChangeLog(name, items, changes) {
  const file = path.join(DATA_DIR, 'changes', name);
  if (!fs.existsSync(file)) return;
  const raw = fs.readFileSync(file, 'utf8');
  const before = changes.length;
  const log = JSON.parse(raw, function (key, value) {
    if (key !== 'itemFileNumber' || !value || extractFileNumber(value) === value) return value;
    const item = items.find((i) => i.number === this.itemNumber);
    const found = (item && item.fileNumber) || '';
    if (!item || found === value) return value;
    changes.push(`change log, item ${item.number}: ${value} → ${found}`);
    return found;
  });
  if (changes.length > before) save(file, raw, log);
}

for (const name of fs.readdirSync(DATA_DIR).filter((f) => /^meeting_\d+_\d{4}-\d{2}-\d{2}\.json$/.test(f))) {
  const file = path.join(DATA_DIR, name);
  const raw = fs.readFileSync(file, 'utf8');
  const meeting = JSON.parse(raw);
  const changes = [];

  for (const item of meeting.agendaItems || []) {
    const stored = item.fileNumber || null;
    const found = extractFileNumber(item.rawTitle || item.title) || extractFileNumber(stored);
    if (found === stored) continue;
    changes.push(`item ${item.number ?? 'walk-on'}: ${stored} → ${found}`);
    item.fileNumber = found;
  }

  if (changes.length) save(file, raw, meeting);
  fixChangeLog(name, meeting.agendaItems || [], changes);
  if (!changes.length) continue;
  fixed += changes.length;
  console.log(`${name}\n  ${changes.join('\n  ')}`);
}
console.log(`${dryRun ? 'would fix' : 'fixed'} ${fixed} number(s)`);

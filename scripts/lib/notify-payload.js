/**
 * The /api/notify payload, built in one place for preview-dispatch.js and
 * dispatch-notifications.js, so the preview matches exactly what the server
 * will. The server matches only what is in the payload (searchableText in
 * site/lib/keyword-matcher.js); everything an alert should match on must be
 * put here.
 *
 * The rule: an item matches on the words the weekly agenda post shows for it
 * (json-to-markdown.js renderItem), plus its department. That is the title,
 * the address, the background, the financial impact (fiscal impact statement,
 * funding source descriptions, and the fund, department, object and project
 * names the OpenGov manifest resolves), the land-use facts and the document
 * titles. Not dollar amounts or account codes, which would make a house
 * number fire on a budget line, and nothing else from the Summary Sheet
 * header, which carries staff names and phone numbers. Not the section or
 * committee heading an item sits under either (decided 2026-11-28): "Parks,
 * Recreation and Culture Committee" would make every item in it match
 * "parks".
 *
 * Board hearings come from site/lib/board-hearings.js, the privacy boundary
 * for land use boards.
 */
'use strict';

const fs = require('fs');
const path = require('path');
// ESM; Node >= 22.12 can require() it.
const { notificationMeeting } = require('../../site/lib/board-hearings.js');
const { extractDepartment } = require('../../agenda-scraper/lib/summary-sheet-parser');
const { loadFundingManifest, buildFundingByItemId } = require('../../agenda-scraper/lib/render-funding');

const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

/** Funding source text as the post renders it: no "P: 1002953 O: …" project metadata. */
const sourceDescription = (row) => clean(String(row.description || '').replace(/\bP:\s*\d+.*$/s, ''));

/**
 * The words of the post's "Financial impact" section, one string per line.
 * @param {object|null} projectedCosts  item.projectedCosts from the scrape
 * @param {object|null} fundingItem     the item's entry in the OpenGov funding manifest
 * @returns {string[]}
 */
function financialText(projectedCosts, fundingItem) {
  const lines = [];
  for (const source of [projectedCosts, fundingItem]) {
    if (!source) continue;
    lines.push(clean(source.fiscalImpactStatement));
    for (const row of source.rows || []) {
      lines.push(sourceDescription(row));
      for (const part of ['fund', 'department', 'object', 'project']) {
        const named = row.enriched && row.enriched[part];
        if (named && named.name) lines.push(clean(named.name));
      }
    }
  }
  return [...new Set(lines.filter(Boolean))];
}

/**
 * One council agenda item as /api/notify receives it.
 * @param {object} item         from agenda-scraper/data/meeting_<id>_<date>.json
 * @param {object} [fundingItem]
 */
function councilItem(item, fundingItem = null) {
  return {
    number: item.number,
    agendaItemId: item.agendaItemId,
    title: item.title,
    fileNumber: item.fileNumber,
    location: item.location || '',
    background: item.background || '',
    // The scraper stores it from 2026-11-28; older files still have the
    // Summary Sheet text it is read from.
    department: typeof item.department === 'string' ? item.department : extractDepartment(item.summaryText),
    financial: financialText(item.projectedCosts, fundingItem),
    staffReport: item.staffReport || null,
    supportingDocuments: (item.supportingDocuments || []).map(doc => ({
      title: doc.title || doc.originalText || '',
      url: doc.mirroredUrl || doc.url,
    })),
  };
}

/**
 * notify.js titles each digest section from meetingType ("Special Meeting —
 * <date>"), which hides what was specially called. When the scrape carried
 * the clerk's name, it goes as meetingTitle for 'special' meetings; same rule
 * as json-to-markdown.js and build-db.js.
 */
function specialMeetingTitle(data) {
  if ((data.meetingType || '') !== 'special' || !data.meetingName || !data.formattedDate) return null;
  const d = new Date(`${data.formattedDate}T12:00:00`);
  const longDate = isNaN(d.getTime()) ? null
    : d.toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' });
  return longDate ? `${data.meetingName} — ${longDate}` : data.meetingName;
}

/**
 * @param {object} data  one meeting JSON
 * @param {{ agendaUrl?: string, manifest?: object|null }} [opts]
 *   manifest defaults to the meeting's file in opengov/data/reports/
 */
function councilMeeting(data, opts = {}) {
  const manifest = 'manifest' in opts ? opts.manifest : loadFundingManifest(data.meetingId, data.formattedDate);
  const fundingByItemId = buildFundingByItemId(manifest);
  const meetingTitle = specialMeetingTitle(data);
  return {
    meetingId: data.meetingId,
    meetingType: data.meetingType || 'regular',
    ...(meetingTitle ? { meetingTitle } : {}),
    meetingDate: data.meetingDate,
    agendaUrl: opts.agendaUrl || null,
    agendaItems: (data.agendaItems || []).map(item =>
      councilItem(item, fundingByItemId[String(item.agendaItemId)] || null)),
  };
}

/**
 * Every meeting for one dispatch: council meetings by id, then VRB hearings
 * by date. AGENDA_URL applies to the council meetings only; a hearing links
 * to its own page. Throws on a missing file.
 */
function loadDispatchMeetings({ dataDir, meetingIds = [], vrbDates = [], agendaUrl = '' }) {
  const files = fs.readdirSync(dataDir);
  const meetings = [];
  for (const id of meetingIds) {
    const matches = files.filter(f => new RegExp(`^meeting_${id}_.*\\.json$`).test(f));
    if (matches.length === 0) throw new Error(`No meeting JSON file found for ID ${id} in ${dataDir}`);
    if (matches.length > 1) console.warn(`Warning: Multiple files found for meeting ID ${id}; using ${matches[0]}`);
    const data = JSON.parse(fs.readFileSync(path.join(dataDir, matches[0]), 'utf8'));
    meetings.push(councilMeeting(data, { agendaUrl }));
  }
  for (const date of vrbDates) {
    const file = path.join(dataDir, 'vrb', `vrb_${date}.json`);
    if (!fs.existsSync(file)) throw new Error(`No VRB hearing file for ${date}: ${file}`);
    meetings.push(notificationMeeting(JSON.parse(fs.readFileSync(file, 'utf8'))));
  }
  return meetings;
}

module.exports = { financialText, councilItem, councilMeeting, loadDispatchMeetings };

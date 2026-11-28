#!/usr/bin/env node
/**
 * POST one dispatch to /api/notify. There is no dry run: run
 * preview-dispatch.js first, or `npm run notify -- <date>`, which runs both.
 *
 *   --meeting-ids=2884,2960 (MEETING_IDS)  council meetings, agenda-scraper/data/
 *   --vrb=2026-12-08 (VRB_DATES)           Variance Review Board hearings, agenda-scraper/data/vrb/
 *   --agenda-url=<url> (AGENDA_URL)        the tampamonitor.com post for the council meetings
 *
 * A hearing links to its own page on the meetings site, never to AGENDA_URL.
 */

const fs = require('fs');
const path = require('path');
// ESM; Node >= 22.12 can require() it. A hearing reaches the payload only
// through this module's allowlist: no owner, applicant or folio.
const { notificationMeeting } = require('../site/lib/board-hearings.js');
const { departmentOf } = require('../site/lib/keyword-matcher.js');

/**
 * A council agenda item as /api/notify receives it. Every field the matcher
 * reads must be here: preview-dispatch.js matches the raw item, and notify.js
 * holds the server's count to the preview's.
 */
function payloadItem(item) {
  return {
    number: item.number,
    agendaItemId: item.agendaItemId,
    title: item.title,
    fileNumber: item.fileNumber,
    background: item.background || '',
    department: departmentOf(item),
    staffReport: item.staffReport || null,
    supportingDocuments: (item.supportingDocuments || []).map(doc => ({
      title: doc.title,
      url: doc.mirroredUrl || doc.url
    }))
  };
}

async function main() {
  const apiUrl = process.env.NOTIFICATIONS_API_URL || 'https://meetings.tampamonitor.com/api/notify';
  const secret = process.env.WEBHOOK_SECRET;

  if (!secret) {
    console.error('Error: WEBHOOK_SECRET environment variable is not defined.');
    process.exit(1);
  }

  // Support --meeting-ids=2591,2592 CLI arg or MEETING_IDS env var
  const args = process.argv.slice(2);
  const meetingIdsArg = (args.find(a => a.startsWith('--meeting-ids=')) || '').split('=')[1] || '';
  const meetingIdsRaw = meetingIdsArg || process.env.MEETING_IDS || '';
  const meetingIds = meetingIdsRaw.split(',').map(id => id.trim()).filter(Boolean);

  const vrbArg = (args.find(a => a.startsWith('--vrb=')) || '').slice('--vrb='.length);
  const vrbDates = (vrbArg || process.env.VRB_DATES || '').split(',').map(d => d.trim()).filter(Boolean);

  if (meetingIds.length === 0 && vrbDates.length === 0) {
    console.error('Error: Specify meeting IDs (MEETING_IDS or --meeting-ids=<id1,id2>) and/or VRB hearing dates (VRB_DATES or --vrb=<YYYY-MM-DD>).');
    process.exit(1);
  }

  // The tampamonitor.com agenda post the digest links to (item deep links are
  // #item-<agendaItemId>). --agenda-url=<url> CLI arg or AGENDA_URL env var.
  if (process.env.WORDPRESS_AGENDA_URL || args.some(a => a.startsWith('--wp-url='))) {
    console.error('Error: WORDPRESS_AGENDA_URL / --wp-url was renamed to AGENDA_URL / --agenda-url when the site moved off WordPress. Re-run with the new name.');
    process.exit(1);
  }
  const agendaUrlArg = (args.find(a => a.startsWith('--agenda-url=')) || '').slice('--agenda-url='.length);
  const agendaUrl = agendaUrlArg || process.env.AGENDA_URL || '';

  if (!agendaUrl && meetingIds.length > 0) {
    console.warn('Warning: No agenda post URL provided (AGENDA_URL or --agenda-url). Email links will fall back to the meeting page on the meetings site.');
  }

  if (meetingIds.length > 0) console.log(`Meeting IDs: ${meetingIds.join(', ')}`);
  if (vrbDates.length > 0) console.log(`VRB hearings: ${vrbDates.join(', ')}`);
  if (agendaUrl) {
    console.log(`Agenda URL: ${agendaUrl}`);
  }

  const dataDir = path.resolve(process.cwd(), 'agenda-scraper/data');

  if (!fs.existsSync(dataDir)) {
    console.error(`Error: Data directory not found: ${dataDir}`);
    process.exit(1);
  }

  const allFiles = fs.readdirSync(dataDir);
  const meetings = [];

  for (const id of meetingIds) {
    const matchingFiles = allFiles.filter(f => new RegExp(`^meeting_${id}_.*\\.json$`).test(f));

    if (matchingFiles.length === 0) {
      console.error(`Error: No meeting JSON file found for ID ${id} in ${dataDir}`);
      process.exit(1);
    }

    if (matchingFiles.length > 1) {
      console.warn(`Warning: Multiple files found for meeting ID ${id}; using ${matchingFiles[0]}`);
    }

    const filePath = path.join(dataDir, matchingFiles[0]);
    console.log(`Reading: ${matchingFiles[0]}`);

    let data;
    try {
      data = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    } catch (err) {
      console.error(`Error reading/parsing ${filePath}: ${err.message}`);
      process.exit(1);
    }

    // notify.js titles each digest section from meetingType ("Special
    // Meeting — <date>"), which hides what was specially called. When the
    // scrape carried the clerk's name, send it as meetingTitle for 'special'
    // meetings — same rule as json-to-markdown.js / build-db.js.
    let meetingTitle;
    if ((data.meetingType || '') === 'special' && data.meetingName && data.formattedDate) {
      const d = new Date(`${data.formattedDate}T12:00:00`);
      const longDate = isNaN(d.getTime()) ? null :
        d.toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' });
      meetingTitle = longDate ? `${data.meetingName} — ${longDate}` : data.meetingName;
      console.log(`Meeting title: ${meetingTitle}`);
    }

    meetings.push({
      meetingId: data.meetingId,
      meetingType: data.meetingType || 'regular',
      ...(meetingTitle ? { meetingTitle } : {}),
      meetingDate: data.meetingDate,
      agendaUrl: agendaUrl || null,
      agendaItems: (data.agendaItems || []).map(payloadItem)
    });
  }

  for (const date of vrbDates) {
    const file = path.join(dataDir, 'vrb', `vrb_${date}.json`);
    if (!fs.existsSync(file)) {
      console.error(`Error: No VRB hearing file for ${date}: ${file}`);
      process.exit(1);
    }
    console.log(`Reading: vrb/vrb_${date}.json`);
    const meeting = notificationMeeting(JSON.parse(fs.readFileSync(file, 'utf8')));
    console.log(`Hearing page: ${meeting.agendaUrl}`);
    meetings.push(meeting);
  }

  const payload = { meetings };
  console.log(`\nSending ${meetings.length} meeting(s) to ${apiUrl}...`);

  try {
    const response = await fetch(apiUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Webhook-Secret': secret
      },
      body: JSON.stringify(payload)
    });

    const responseText = await response.text();
    console.log(`Response: ${response.status} ${response.statusText}`);
    console.log(responseText);

    if (!response.ok) {
      throw new Error(`Server returned error status: ${response.status}`);
    }

    console.log('\nNotifications dispatched successfully.');
  } catch (err) {
    console.error(`Failed to send notifications webhook: ${err.message}`);
    process.exit(1);
  }
}

module.exports = { payloadItem };

if (require.main === module) {
  main();
}

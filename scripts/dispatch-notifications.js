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
 * The payload is built by scripts/lib/notify-payload.js, the same builder the
 * preview uses.
 */

const fs = require('fs');
const path = require('path');
const { loadDispatchMeetings } = require('./lib/notify-payload');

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

  let meetings;
  try {
    meetings = loadDispatchMeetings({ dataDir, meetingIds, vrbDates, agendaUrl });
  } catch (err) {
    console.error(`Error: ${err.message}`);
    process.exit(1);
  }
  for (const m of meetings) {
    console.log(`Meeting ${m.meetingId}: ${m.agendaItems.length} items${m.meetingTitle ? ` (${m.meetingTitle})` : ''}${m.agendaUrl ? ` → ${m.agendaUrl}` : ''}`);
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

main();

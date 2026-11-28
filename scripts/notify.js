#!/usr/bin/env node
/**
 * notify.js — the keyword-notification run for one meeting date, in one command.
 *
 *   npm run notify -- 2026-11-12          preview, then ask before sending
 *   npm run notify -- 2026-11-12 --yes    preview, then send without asking
 *
 * It does by itself what the runbook used to do by hand:
 *   1. finds the meeting IDs for the date in agenda-scraper/data/
 *   2. reads the agenda post URL from agenda-scraper/agendas/agenda_<date>.md
 *   3. checks that post is live and has an #item-<id> anchor for every item
 *   4. adds every Variance Review Board hearing that has not happened yet
 *      (agenda-scraper/data/vrb/) and checks each hearing page on the meetings
 *      site is live with an anchor for every case
 *   5. runs preview-dispatch.js (read-only) and prints who would get what
 *   6. sends with dispatch-notifications.js, then checks that the server's
 *      sentCount equals the preview's count
 *
 * A VRB hearing rides along every week until it happens; the server's dedup
 * means a case is emailed once per hearing, and an updated agenda sends only
 * its new cases.
 *
 * Nothing is sent when the preview finds nothing new, when a check fails, or
 * when it runs without a terminal and without --yes (that run is a preview).
 *
 * Options:
 *   --yes                      send without the y/N prompt
 *   --agenda-url=<url>         use this post URL (hand-set slug, or no record copy)
 *   --allow-missing-anchors    send although a page lacks some item anchors
 *   --no-vrb                   leave Variance Review Board hearings out
 */
'use strict';

const fs = require('fs');
const path = require('path');
const readline = require('readline');
const { spawnSync } = require('child_process');

// ESM; Node >= 22.12 can require() it.
const { notificationMeeting } = require('../site/lib/board-hearings.js');

const REPO_ROOT = path.resolve(__dirname, '..');
const DATA_DIR = path.join(REPO_ROOT, 'agenda-scraper/data');
const VRB_DIR = path.join(DATA_DIR, 'vrb');
const RECORD_DIR = path.join(REPO_ROOT, 'agenda-scraper/agendas');
const SITE_ORIGIN = 'https://tampamonitor.com';

/** VRB hearing dates on or after `today`, earliest first. */
function upcomingHearingDates(files, today) {
  return files
    .map(f => (f.match(/^vrb_(\d{4}-\d{2}-\d{2})\.json$/) || [])[1])
    .filter(date => date && date >= today)
    .sort();
}

/** Today's date in this machine's time zone, YYYY-MM-DD (not UTC: an evening run is still today). */
function localToday(now = new Date()) {
  const pad = n => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Meeting IDs whose JSON file is dated `date`, lowest first. */
function meetingIdsForDate(files, date) {
  const re = new RegExp(`^meeting_(\\d+)_${date}\\.json$`);
  return files
    .map(f => (f.match(re) || [])[1])
    .filter(Boolean)
    .sort((a, b) => Number(a) - Number(b));
}

/** The agenda post URL from a record copy's `permalink:` front matter, or null. */
function agendaUrlFromRecord(markdown) {
  const m = markdown.match(/^permalink:\s*"?([^"\n]+?)"?\s*$/m);
  return m ? SITE_ORIGIN + m[1] : null;
}

/** Items the post has no `id="item-<agendaItemId>"` anchor for. */
function missingAnchors(html, meetings) {
  const missing = [];
  for (const meeting of meetings) {
    for (const item of meeting.agendaItems || []) {
      if (!html.includes(`id="item-${item.agendaItemId}"`)) {
        missing.push({ number: item.number, fileNumber: item.fileNumber || '' });
      }
    }
  }
  return missing;
}

/** How many emails the preview says would go out; null if it didn't say. */
function parsePreviewCount(stdout) {
  const m = stdout.match(/would send (\d+) email/);
  if (m) return Number(m[1]);
  return /Nothing would send/.test(stdout) ? 0 : null;
}

/** sentCount from the dispatch response; null if absent. */
function parseSentCount(stdout) {
  const m = stdout.match(/"sentCount":\s*(\d+)/);
  return m ? Number(m[1]) : null;
}

/** WEBHOOK_SECRET from the text of a .env file, or null. */
function readSecret(envText) {
  const m = envText.match(/^WEBHOOK_SECRET=(.*)$/m);
  return m ? m[1].trim().replace(/^(["'])(.*)\1$/, '$2') : null;
}

function parseArgs(argv) {
  const opts = { date: null, yes: false, agendaUrl: '', allowMissingAnchors: false, vrb: true, help: false };
  for (const a of argv) {
    if (a === '--help' || a === '-h') opts.help = true;
    else if (a === '--yes' || a === '-y') opts.yes = true;
    else if (a === '--allow-missing-anchors') opts.allowMissingAnchors = true;
    else if (a === '--no-vrb') opts.vrb = false;
    else if (a.startsWith('--agenda-url=')) opts.agendaUrl = a.slice('--agenda-url='.length);
    else if (/^\d{4}-\d{2}-\d{2}$/.test(a)) opts.date = a;
    else fail(`Unrecognized argument: ${a}`);
  }
  return opts;
}

function fail(message) {
  console.error(`Error: ${message}`);
  process.exit(1);
}

function runScript(name, args, env) {
  return spawnSync(process.execPath, [path.join(__dirname, name), ...args], {
    cwd: REPO_ROOT,
    encoding: 'utf8',
    env: env || process.env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
}

function ask(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise(resolve => rl.question(question, answer => { rl.close(); resolve(answer); }));
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help || !opts.date) {
    console.log('Usage: npm run notify -- <YYYY-MM-DD> [--yes] [--agenda-url=<url>] [--allow-missing-anchors] [--no-vrb]');
    process.exit(opts.help ? 0 : 1);
  }

  // 1. Meetings on this date.
  const files = fs.readdirSync(DATA_DIR);
  const ids = meetingIdsForDate(files, opts.date);
  if (ids.length === 0) {
    fail(`no meeting JSON for ${opts.date} in agenda-scraper/data/. Run the agenda for that date first.`);
  }
  const meetings = ids.map(id =>
    JSON.parse(fs.readFileSync(path.join(DATA_DIR, `meeting_${id}_${opts.date}.json`), 'utf8')));
  console.log(`Meetings on ${opts.date}: ${ids.join(', ')}`);

  // 2. The agenda post the digest links to.
  let agendaUrl = opts.agendaUrl;
  if (!agendaUrl) {
    const record = path.join(RECORD_DIR, `agenda_${opts.date}.md`);
    if (fs.existsSync(record)) agendaUrl = agendaUrlFromRecord(fs.readFileSync(record, 'utf8'));
  }
  if (!agendaUrl) {
    fail(`no permalink found in agenda-scraper/agendas/agenda_${opts.date}.md. Pass --agenda-url=<url>.`);
  }
  console.log(`Agenda post: ${agendaUrl}`);

  // 3. The post is live and every item has its deep-link anchor.
  const response = await fetch(agendaUrl);
  if (response.status !== 200) {
    fail(`the agenda post returned HTTP ${response.status}. Publish it first, or pass --agenda-url=<url> if the slug was set by hand.`);
  }
  const missing = missingAnchors(await response.text(), meetings);
  if (missing.length > 0) {
    const list = missing.map(m => `item ${m.number}${m.fileNumber ? ` [${m.fileNumber}]` : ''}`).join(', ');
    console.log(`\nThe live post has no anchor for: ${list}`);
    if (!opts.allowMissingAnchors) {
      fail('the post is behind the agenda data, so some email links would land at the top of the page. Re-run and publish the agenda, or pass --allow-missing-anchors.');
    }
  } else {
    console.log('Post is live; every item has its anchor.');
  }

  // 4. Variance Review Board hearings still ahead, each on its own page.
  const vrbDates = [];
  const vrbFiles = opts.vrb && fs.existsSync(VRB_DIR) ? fs.readdirSync(VRB_DIR) : [];
  for (const date of upcomingHearingDates(vrbFiles, localToday())) {
    const hearing = notificationMeeting(JSON.parse(fs.readFileSync(path.join(VRB_DIR, `vrb_${date}.json`), 'utf8')));
    if (hearing.agendaItems.length === 0) {
      console.log(`VRB ${date}: no cases on the agenda; left out.`);
      continue;
    }
    const page = await fetch(hearing.agendaUrl);
    if (page.status !== 200) {
      fail(`the VRB hearing page ${hearing.agendaUrl} returned HTTP ${page.status}. Deploy the meetings site first (npm run build-db && npm run build-site && npm run deploy), or pass --no-vrb to send council items only.`);
    }
    const missingCases = missingAnchors(await page.text(), [hearing]);
    if (missingCases.length > 0) {
      console.log(`\nThe VRB ${date} page has no anchor for: ${missingCases.map(m => m.fileNumber).join(', ')}`);
      if (!opts.allowMissingAnchors) {
        fail('the hearing page is behind the collected agenda. Deploy the meetings site, pass --no-vrb, or pass --allow-missing-anchors.');
      }
    }
    console.log(`VRB ${date}: ${hearing.agendaItems.length} cases; page is live (${hearing.agendaUrl}).`);
    vrbDates.push(date);
  }

  // 5. Preview (read-only). The D1 read fails now and then; try twice.
  console.log('');
  const previewArgs = [`--meeting-ids=${ids.join(',')}`];
  if (vrbDates.length) previewArgs.push(`--vrb=${vrbDates.join(',')}`);
  let preview = runScript('preview-dispatch.js', previewArgs);
  if (preview.status !== 0) {
    console.log('Preview failed; trying once more...');
    preview = runScript('preview-dispatch.js', previewArgs);
  }
  process.stdout.write(preview.stdout || '');
  if (preview.status !== 0) {
    process.stderr.write(preview.stderr || '');
    fail('the preview failed twice. Nothing sent.');
  }
  const expected = parsePreviewCount(preview.stdout);
  if (expected === null) fail('could not read a count from the preview. Nothing sent.');
  if (expected === 0) {
    console.log('\nNothing new to send.');
    return;
  }

  // 6. Confirm.
  if (!opts.yes) {
    if (!process.stdin.isTTY) {
      console.log('\nPreview only; nothing sent. Re-run with --yes to send.');
      return;
    }
    const answer = await ask(`\nSend ${expected} email(s)? [y/N] `);
    if (!/^y(es)?$/i.test(answer.trim())) {
      console.log('Nothing sent.');
      return;
    }
  }

  // 7. Send, then hold the server's count against the preview's.
  let secret = process.env.WEBHOOK_SECRET;
  const envFile = path.join(REPO_ROOT, '.env');
  if (!secret && fs.existsSync(envFile)) secret = readSecret(fs.readFileSync(envFile, 'utf8'));
  if (!secret) fail('WEBHOOK_SECRET is not in the environment or in .env. Nothing sent.');

  console.log('');
  const dispatch = runScript('dispatch-notifications.js', [], {
    ...process.env,
    WEBHOOK_SECRET: secret,
    MEETING_IDS: ids.join(','),
    VRB_DATES: vrbDates.join(','),
    AGENDA_URL: agendaUrl,
  });
  process.stdout.write(dispatch.stdout || '');
  process.stderr.write(dispatch.stderr || '');
  if (dispatch.status !== 0) fail('the dispatch failed. Check the output above before re-running.');

  const sent = parseSentCount(dispatch.stdout);
  if (sent !== expected) {
    fail(`the preview expected ${expected} email(s) and the server reported ${sent}. Find out why before re-running.`);
  }
  console.log(`\nSent ${sent} of ${expected}.`);
}

module.exports = {
  meetingIdsForDate, upcomingHearingDates, localToday, agendaUrlFromRecord, missingAnchors,
  parsePreviewCount, parseSentCount, readSecret,
};

if (require.main === module) {
  main().catch(err => fail(err.message));
}

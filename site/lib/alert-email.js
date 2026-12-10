// The keyword-alert email for one subscriber: subject, HTML and plain text.
//
// Styled after the tampamonitor.com newsletter so the two read as one
// publication: the site masthead, paper on the base colour, serif body and
// the brand palette, with the newsletter's dark mode (email-dark.js).
//
// Pure: notify.js passes in the grouped matches. Tests in
// site/test/alert-email.test.js.

import { escapeHtml } from './api-utils.js';
import { darkHead, logoHtml, tagDark } from './email-dark.js';

// The brand palette from tampamonitor.com's design tokens, as the newsletter
// uses it. Muted text is the AA-safe pair, not the newsletter's light gray.
const C = {
  base: '#F1F1E6',
  paper: '#F8F8F2',
  surface: '#FFFFFF',
  band: '#E0E6DC',
  ink: '#314A59',
  muted: '#566B78',     // 5.2:1 on paper
  mutedBand: '#4F6472', // 4.9:1 on the band, where #566B78 falls short
  teal: '#1D636B',
  gold: '#E6B45E',
};
const SERIF = "Georgia, 'Times New Roman', serif";
const SANS = 'Helvetica, Arial, sans-serif';
const SITE = 'https://tampamonitor.com';
// Served by this site (site/public/), so the alert doesn't wait on a
// tampamonitor.com deploy. Same files as the newsletter's.
const LOGO_LIGHT = '/assets/images/city-hall-outline-email-light.png';
const LOGO_DARK = '/assets/images/city-hall-outline-email-dark.png';
const SUPPORT = `${SITE}/support/`;

const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july',
  'august', 'september', 'october', 'november', 'december'];

/** The meeting's calendar date as a UTC noon Date, or null. */
function parseMeetingDate(value) {
  const s = String(value || '').trim();
  let m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/); // board hearings: 2026-12-08
  if (m) return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], 12));
  m = s.match(/^([A-Za-z]+) (\d{1,2}), (\d{4})$/); // council: December 10, 2026
  const month = m ? MONTHS.indexOf(m[1].toLowerCase()) : -1;
  if (month >= 0) return new Date(Date.UTC(+m[3], month, +m[2], 12));
  return null;
}

/**
 * Council meetings send meetingDate as "December 10, 2026", board hearings as
 * "2026-12-08". Either → the pieces the date chip, title and subject use, or
 * null.
 */
export function meetingDateParts(value) {
  const d = parseMeetingDate(value);
  if (!d || isNaN(d.getTime())) return null;
  const fmt = (opts) => d.toLocaleDateString('en-US', { timeZone: 'UTC', ...opts });
  return {
    month: fmt({ month: 'short' }),
    day: String(d.getUTCDate()),
    long: fmt({ year: 'numeric', month: 'long', day: 'numeric' }),
    full: fmt({ weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }),
  };
}

/**
 * Every meeting title ends " — <Month D, YYYY>". With the date in the chip,
 * drop it from the title; anything else is shown as given.
 */
export function meetingName(title, dateParts) {
  if (!dateParts) return title;
  const suffix = ` — ${dateParts.long}`;
  return title.endsWith(suffix) ? title.slice(0, -suffix.length) : title;
}

// Anchored by agendaItemId: the tm-static agenda posts and the meeting pages
// both emit id="item-<agendaItemId>", never the file number.
function itemUrl(meet, item, origin) {
  const base = meet.agendaUrl || `${origin}/meetings/${meet.meetingId}/`;
  return `${base}#item-${item.agendaItemId}`;
}

function itemLabel(item) {
  return [item.itemNumber ? `Item ${item.itemNumber}` : '', item.fileNumber || '']
    .filter(Boolean).join(' · ');
}

function dateChip(parts) {
  return `
              <td width="48" valign="middle" style="padding:0 14px 0 0;">
                <table width="48" cellpadding="0" cellspacing="0" border="0" style="background-color:${C.surface}; border-radius:4px;">
                  <tr><td align="center" style="background-color:${C.teal}; color:#FFFFFF; font-family:${SANS}; font-size:10px; font-weight:bold; letter-spacing:0.1em; text-transform:uppercase; padding:2px 0; border-radius:4px 4px 0 0;">${escapeHtml(parts.month)}</td></tr>
                  <tr><td align="center" style="font-family:${SANS}; font-size:20px; font-weight:bold; color:${C.ink}; padding:2px 0 4px;">${escapeHtml(parts.day)}</td></tr>
                </table>
              </td>`;
}

function itemHtml(meet, item, origin) {
  const keywords = Array.from(item.matchedKeywords).map(escapeHtml).join(', ');
  const label = itemLabel(item);
  return `
      <tr>
        <td style="padding:12px 24px 0;">
          <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:${C.surface}; border-radius:6px;">
            <tr>
              <td style="padding:14px 16px 16px;">
                ${label ? `<p style="margin:0 0 4px; font-family:${SANS}; font-size:12px; font-weight:bold; letter-spacing:0.06em; text-transform:uppercase; color:${C.muted};">${escapeHtml(label)}</p>` : ''}
                <p style="margin:0 0 10px; font-family:${SERIF}; font-size:16px; line-height:1.45; color:${C.ink};">${escapeHtml(item.title)}</p>
                <p style="margin:0 0 10px; font-family:${SANS}; font-size:13px; color:${C.muted};">Matched: <strong style="color:${C.teal};">${keywords}</strong></p>
                <a href="${escapeHtml(itemUrl(meet, item, origin))}" style="font-family:${SANS}; font-size:14px; font-weight:bold; color:${C.teal}; text-decoration:none;">View item &rarr;</a>
              </td>
            </tr>
          </table>
        </td>
      </tr>`;
}

function meetingHtml(meet, origin) {
  const parts = meetingDateParts(meet.meetingDate);
  const agendaLink = meet.agendaUrl || `${origin}/meetings/${meet.meetingId}/`;
  return `
      <tr>
        <td style="padding:20px 0 0;">
          <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:${C.band}; border-radius:8px;">
            <tr>
              <td style="padding:20px 24px 4px;">
                <table cellpadding="0" cellspacing="0" border="0">
                  <tr>${parts ? dateChip(parts) : ''}
                    <td valign="middle">
                      <span style="font-family:${SANS}; font-size:17px; font-weight:bold; color:${C.ink};">${escapeHtml(meetingName(meet.meetingTitle, parts))}</span>
                      ${parts ? `<p style="margin:2px 0 0; font-family:${SANS}; font-size:14px; color:${C.mutedBand};">${escapeHtml(parts.full)}</p>` : ''}
                    </td>
                  </tr>
                </table>
              </td>
            </tr>${Object.values(meet.items).map(item => itemHtml(meet, item, origin)).join('')}
            <tr>
              <td style="padding:16px 24px 20px;">
                <a href="${escapeHtml(agendaLink)}" style="font-family:${SANS}; font-size:14px; font-weight:bold; color:${C.teal}; text-decoration:none;">View full agenda &rarr;</a>
              </td>
            </tr>
          </table>
        </td>
      </tr>`;
}

function sponsorHtml(sponsor) {
  if (!sponsor) return '';
  return `
      <tr>
        <td align="center" style="padding:24px 0 0;">
          <p style="margin:0 0 10px; font-family:${SANS}; font-size:11px; font-weight:bold; letter-spacing:0.08em; text-transform:uppercase; color:${C.muted};">Community Sponsor</p>
          <a href="${escapeHtml(sponsor.linkUrl)}" target="_blank" rel="noopener sponsored" style="text-decoration:none;"><img src="${escapeHtml(sponsor.imageUrl)}" alt="${escapeHtml(sponsor.altText)}" width="560" style="width:560px; max-width:100%; height:auto; border:0;"></a>
        </td>
      </tr>`;
}

function subjectFor(meetings) {
  const raw = meetings[0]?.meetingDate || '';
  const date = meetingDateParts(raw)?.long || raw;
  return date ? `Tampa Monitor: New agenda matches — ${date}` : 'Tampa Monitor: New agenda matches';
}

function htmlFor({ meetings, origin, unsubscribeUrl, sponsor, subject }) {
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  ${darkHead()}
  <title>${escapeHtml(subject)}</title>
</head>
<body style="margin:0; padding:0; background-color:${C.base};">
  <div style="max-width:600px; margin:0 auto; padding:32px 20px; background-color:${C.paper}; font-family:${SERIF}; font-size:18px; line-height:1.6; color:${C.ink};">
    <table width="100%" cellpadding="0" cellspacing="0" border="0">

      <tr>
        <td style="padding:0 0 16px; border-bottom:3px solid ${C.ink};">
          <table cellpadding="0" cellspacing="0" border="0">
            <tr>
              <td valign="middle" style="padding:0 14px 0 0;">
                ${logoHtml({ href: SITE, lightSrc: `${escapeHtml(origin)}${LOGO_LIGHT}`, darkSrc: `${escapeHtml(origin)}${LOGO_DARK}` })}
              </td>
              <td valign="middle">
                <a href="${SITE}" style="display:block; font-size:26px; font-weight:bold; letter-spacing:-0.01em; line-height:1; color:${C.ink}; text-decoration:none;">The Tampa Monitor</a>
                <span style="display:block; margin-top:8px; font-family:${SANS}; font-size:12px; font-weight:bold; letter-spacing:0.12em; text-transform:uppercase; color:${C.teal};">Local. Matters.</span>
              </td>
            </tr>
          </table>
        </td>
      </tr>
${sponsorHtml(sponsor)}
      <tr>
        <td style="padding:24px 0 4px;">
          <p style="margin:0 0 6px; font-family:${SANS}; font-size:13px; font-weight:bold; letter-spacing:0.08em; text-transform:uppercase; color:${C.teal};">Agenda alert</p>
          <p style="margin:0;">New agenda items match your tracked keywords.</p>
        </td>
      </tr>
${meetings.map(meet => meetingHtml(meet, origin)).join('')}

      <tr>
        <td align="center" style="padding:32px 0;">
          <p style="margin:0 0 14px; font-size:17px;">Tampa Monitor is free to read and supported entirely by readers.</p>
          <a href="${SUPPORT}" style="display:inline-block; background-color:${C.gold}; color:${C.ink}; font-family:${SANS}; font-size:15px; font-weight:bold; padding:12px 28px; border-radius:4px; text-decoration:none;">Support the Monitor</a>
        </td>
      </tr>

      <tr>
        <td style="padding:0;">
          <p style="margin:0; padding:16px 0 0; border-top:1px solid ${C.muted}; font-size:14px; line-height:1.6; color:${C.muted};">
            You subscribed to keyword alerts on <a href="${escapeHtml(origin)}" style="color:${C.teal};">Tampa Monitor</a>.
            Please do not forward this email &mdash; the unsubscribe link below is unique to your inbox.
          </p>
          <p style="margin:10px 0 0; font-family:${SANS}; font-size:14px; color:${C.muted};">
            <a href="${escapeHtml(origin)}/notifications/" style="color:${C.teal};">Manage keywords</a>
            &nbsp;&middot;&nbsp;
            <a href="${escapeHtml(unsubscribeUrl)}" style="color:${C.teal};">Unsubscribe</a>
          </p>
        </td>
      </tr>

    </table>
  </div>
</body>
</html>`;
}

function textFor({ meetings, origin, unsubscribeUrl, sponsor }) {
  let text = `Tampa Monitor — Tampa City Council and Variance Review Board Agenda Alerts\n`;
  if (sponsor) text += `\n${sponsor.altText}: ${sponsor.linkUrl}\n\n`;
  text += `\nNew agenda items match your tracked keywords.\n`;
  for (const meet of meetings) {
    text += `\n=== ${meet.meetingTitle} ===\n\n`;
    for (const item of Object.values(meet.items)) {
      text += `Item ${item.itemNumber}${item.fileNumber ? ` (${item.fileNumber})` : ''}\n`;
      text += `${item.title}\n`;
      text += `Matched: ${Array.from(item.matchedKeywords).join(', ')}\n`;
      text += `Link: ${itemUrl(meet, item, origin)}\n\n`;
    }
    text += `Full agenda: ${meet.agendaUrl || `${origin}/meetings/${meet.meetingId}/`}\n`;
  }
  text += `\nTampa Monitor is free to read and supported entirely by readers.\n`;
  text += `Support the Monitor: ${SUPPORT}\n`;
  text += `\n---\nYou subscribed to keyword alerts on Tampa Monitor.\n`;
  text += `Please do not forward this email — the unsubscribe link is unique to your inbox.\n`;
  text += `Manage keywords: ${origin}/notifications/\n`;
  text += `Unsubscribe: ${unsubscribeUrl}\n`;
  return text;
}

/**
 * @param {object} args
 * @param {Array<object>} args.meetings  one subscriber's matched meetings, in
 *   send order: { meetingId, meetingDate, meetingTitle, agendaUrl, items }
 *   where items maps id → { agendaItemId, itemNumber, fileNumber, title, matchedKeywords: Set }
 * @param {string} args.origin            the meetings site origin
 * @param {string} args.unsubscribeUrl
 * @param {null | { imageUrl: string, linkUrl: string, altText: string }} [args.sponsor]
 * @returns {{ subject: string, html: string, text: string }}
 */
export function renderAlertEmail({ meetings, origin, unsubscribeUrl, sponsor = null }) {
  const subject = subjectFor(meetings);
  return {
    subject,
    html: tagDark(htmlFor({ meetings, origin, unsubscribeUrl, sponsor, subject })),
    text: textFor({ meetings, origin, unsubscribeUrl, sponsor }),
  };
}

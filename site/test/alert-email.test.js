// Tests for site/lib/alert-email.js — `npm test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { renderAlertEmail, meetingDateParts, meetingName } = require('../lib/alert-email.js');
const { tagDark } = require('../lib/email-dark.js');

const ORIGIN = 'https://meetings.tampamonitor.com';
const UNSUB = `${ORIGIN}/api/unsubscribe?token=abc123`;

const meeting = (extra = {}) => ({
  meetingId: 2943,
  meetingDate: '2026-12-17',
  meetingTitle: 'City Council — December 17, 2026',
  agendaUrl: 'https://tampamonitor.com/tampa-city-council/agendas/12-17-26-regular/',
  items: {
    29462: {
      agendaItemId: 29462, itemNumber: '7', fileNumber: 'REZ-26-110',
      title: 'Rezoning at 1700 N. Tampa St. <from> "PD" & more',
      matchedKeywords: new Set(['rezoning', 'tampa heights']),
    },
  },
  ...extra,
});

test('meetingDateParts reads both payload date forms, not shifted by time zone', () => {
  const dec17 = { month: 'Dec', day: '17', long: 'December 17, 2026', full: 'Thursday, December 17, 2026' };
  assert.deepEqual(meetingDateParts('2026-12-17'), dec17);
  assert.deepEqual(meetingDateParts('December 17, 2026'), dec17);
  assert.equal(meetingDateParts('Smarch 17, 2026'), null);
  assert.equal(meetingDateParts(''), null);
  assert.equal(meetingDateParts('12/17/26'), null);
});

test('meetingName drops the trailing date only when the chip shows it', () => {
  const parts = meetingDateParts('2026-12-17');
  assert.equal(meetingName('Variance Review Board — December 17, 2026', parts), 'Variance Review Board');
  assert.equal(meetingName('City Council — December 10, 2026', parts), 'City Council — December 10, 2026');
  assert.equal(meetingName('City Council — December 17, 2026', null), 'City Council — December 17, 2026');
});

test('the HTML opts in to dark mode and carries the brand masthead', () => {
  const { html } = renderAlertEmail({ meetings: [meeting()], origin: ORIGIN, unsubscribeUrl: UNSUB });
  assert.match(html, /^<!doctype html>/);
  assert.match(html, /<meta name="color-scheme" content="light dark">/);
  assert.match(html, /@media \(prefers-color-scheme: dark\)/);
  assert.match(html, /<body class="dm-outer" style="[^"]*background-color:#F1F1E6/);
  assert.match(html, /src="https:\/\/meetings\.tampamonitor\.com\/assets\/images\/city-hall-outline-email-light\.png"/);
  assert.match(html, /class="dm-logo-dark" style="display:none;[^"]*">.*city-hall-outline-email-dark\.png/);
  assert.match(html, />The Tampa Monitor</);
  assert.match(html, /href="https:\/\/tampamonitor\.com\/support\/"[^>]*>Support the Monitor</);
});

test('tagDark tags inline colours by role and leaves fixed ones alone', () => {
  const tag = (s) => tagDark(s);
  assert.equal(tag('<p style="color:#314A59;">x</p>'), '<p class="dm-ink" style="color:#314A59;">x</p>');
  assert.equal(tag('<td style="background-color:#e0e6dc; color: #566B78">'), '<td class="dm-band dm-muted" style="background-color:#e0e6dc; color: #566B78">');
  assert.equal(tag('<a class="x" style="background-color:#314A59; color:#F8F8F2;">'), '<a class="x dm-chrome dm-btn" style="background-color:#314A59; color:#F8F8F2;">');
  // ink text on gold passes in both modes, so the gold button keeps it
  assert.equal(tag('<a style="background-color:#E6B45E; color:#314A59;">'), '<a style="background-color:#E6B45E; color:#314A59;">');
  // white on the teal chip stays white
  assert.equal(tag('<td style="background-color:#1D636B; color:#FFFFFF;">'), '<td style="background-color:#1D636B; color:#FFFFFF;">');
  assert.equal(tag('<td style="padding:0; border-bottom:3px solid #314A59;">'), '<td class="dm-rule" style="padding:0; border-bottom:3px solid #314A59;">');
  assert.equal(tag(tag('<p style="color:#1D636B">')), '<p class="dm-brand" style="color:#1D636B">');
});

test('titles and keywords are escaped; links anchor on agendaItemId', () => {
  const { html, text } = renderAlertEmail({ meetings: [meeting()], origin: ORIGIN, unsubscribeUrl: UNSUB });
  assert.match(html, /&lt;from&gt; &quot;PD&quot; &amp; more/);
  assert.doesNotMatch(html, /<from>/);
  assert.match(html, /12-17-26-regular\/#item-29462"/);
  assert.match(html, /Item 7 · REZ-26-110/);
  assert.match(html, /<strong[^>]*>rezoning, tampa heights<\/strong>/);
  assert.match(text, /Link: https:\/\/tampamonitor\.com\/tampa-city-council\/agendas\/12-17-26-regular\/#item-29462/);
});

test('a meeting without an agenda post links to its meeting page', () => {
  const { html } = renderAlertEmail({ meetings: [meeting({ agendaUrl: null })], origin: ORIGIN, unsubscribeUrl: UNSUB });
  assert.match(html, /href="https:\/\/meetings\.tampamonitor\.com\/meetings\/2943\/#item-29462"/);
  assert.match(html, /href="https:\/\/meetings\.tampamonitor\.com\/meetings\/2943\/"[^>]*>View full agenda/);
});

test('subject, unsubscribe and the optional sponsor', () => {
  const plain = renderAlertEmail({ meetings: [meeting()], origin: ORIGIN, unsubscribeUrl: UNSUB });
  assert.equal(plain.subject, 'Tampa Monitor: New agenda matches — December 17, 2026');
  const council = renderAlertEmail({ meetings: [meeting({ meetingDate: 'December 17, 2026' })], origin: ORIGIN, unsubscribeUrl: UNSUB });
  assert.equal(council.subject, plain.subject);
  assert.match(council.html, />Dec<\/td>/);
  assert.match(plain.html, /href="https:\/\/meetings\.tampamonitor\.com\/api\/unsubscribe\?token=abc123"/);
  assert.doesNotMatch(plain.html, /Community Sponsor/);

  const sponsor = { imageUrl: 'https://example.com/ad.png', linkUrl: 'https://example.com/', altText: 'Example Co.' };
  const withAd = renderAlertEmail({ meetings: [meeting()], origin: ORIGIN, unsubscribeUrl: UNSUB, sponsor });
  assert.match(withAd.html, /Community Sponsor/);
  assert.match(withAd.html, /rel="noopener sponsored"/);
  assert.match(withAd.text, /Example Co\.: https:\/\/example\.com\//);
});

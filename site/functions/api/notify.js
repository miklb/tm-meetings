import { isDev, isHttpUrl, secretsMatch, jsonResponse } from '../../lib/api-utils.js';
import {
  buildMatchers, matchItem, searchableText, splitMatchKey, itemKey,
  eligibilityFromRow, chunk, D1_MAX_BINDS,
} from '../../lib/keyword-matcher.js';
import { dispatchDigests } from '../../lib/notify-dispatch.js';
import { renderAlertEmail } from '../../lib/alert-email.js';

function buildTitle(type, dateStr) {
  const TYPE_LABELS = {
    regular: 'City Council',
    evening: 'Evening Session',
    cra: 'CRA',
    workshop: 'Workshop',
    special: 'Special Meeting',
  };
  const label = TYPE_LABELS[type] || type;
  if (!dateStr) return label;
  try {
    const d = new Date(dateStr + 'T12:00:00');
    if (!isNaN(d.getTime())) {
      return `${label} — ${d.toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
      })}`;
    }
  } catch (e) {}
  return `${label} — ${dateStr}`;
}

export async function onRequestPost(context) {
  const { request, env } = context;
  const db = env.DB;
  const dev = isDev(env);

  if (!db) {
    console.error("notify: DB binding missing");
    return jsonResponse({ error: "Service temporarily unavailable." }, 500);
  }

  // 1. Verify Webhook Secret. Fail closed: a missing secret must disable the
  // endpoint, not open it to unauthenticated callers.
  const secret = env.WEBHOOK_SECRET;
  if (!secret) {
    console.error("notify: WEBHOOK_SECRET not configured");
    return jsonResponse({ error: "Service temporarily unavailable." }, 500);
  }
  const receivedSecret = request.headers.get("X-Webhook-Secret");
  if (!(await secretsMatch(receivedSecret, secret))) {
    return jsonResponse({ error: "Unauthorized" }, 401);
  }

  // In production a Resend key is required; mock dispatch is dev-only.
  const resendApiKey = env.RESEND_API_KEY;
  if (!dev && !resendApiKey) {
    console.error("notify: RESEND_API_KEY not configured");
    return jsonResponse({ error: "Service temporarily unavailable." }, 500);
  }

  // 2. Parse payload
  let payload;
  try {
    payload = await request.json();
  } catch (e) {
    return jsonResponse({ error: "Invalid JSON payload." }, 400);
  }

  if (!payload || !payload.meetings || !Array.isArray(payload.meetings) || payload.meetings.length === 0) {
    return jsonResponse({ success: true, message: "No meetings found in payload to process." }, 200);
  }

  // 3. Fetch verified subscribers, supporter status, and beta testers in a single query
  let subscribers;
  try {
    const query = `
      SELECT
        s.id AS sub_id,
        s.email,
        s.unsubscribe_token,
        sup.email AS supporter_email,
        sup.active_until AS supporter_active_until,
        CASE WHEN bt.email IS NOT NULL THEN 1 ELSE 0 END AS is_beta_tester
      FROM subscriptions s
      LEFT JOIN supporters sup ON s.email = sup.email
      LEFT JOIN beta_testers bt ON s.email = bt.email
      WHERE s.verified = 1
    `;
    const { results } = await db.prepare(query).all();
    subscribers = results || [];
  } catch (err) {
    console.error(`notify: subscribers read failed: ${err.message}`);
    return jsonResponse({ error: "Database read failed." }, 500);
  }

  if (subscribers.length === 0) {
    return jsonResponse({ success: true, message: "No verified subscribers found." }, 200);
  }

  // 4. Apply registration modes & keyword limit filters
  // One shared rule (lib/keyword-matcher.js) with subscribe.js and manage.js.
  const regMode = env.REGISTRATION_MODE || 'SUPPORTERS_ONLY';
  const now = new Date();
  const allowedSubscribers = [];
  const subscriberByEmail = new Map();

  for (const row of subscribers) {
    const { allowed, limit } = eligibilityFromRow(row, regMode, now);
    if (!allowed) continue;
    const subInfo = {
      subId: row.sub_id,
      email: row.email.trim().toLowerCase(),
      unsubscribeToken: row.unsubscribe_token,
      limit
    };
    allowedSubscribers.push(subInfo);
    subscriberByEmail.set(subInfo.email, subInfo);
  }

  if (allowedSubscribers.length === 0) {
    return jsonResponse({ success: true, message: "No active subscribers meet registration mode requirements." }, 200);
  }

  // 5. Fetch and filter keywords for allowed subscribers
  let keywordRows;
  try {
    const { results } = await db.prepare(
      'SELECT id, subscription_id, keyword, match_type FROM keywords ORDER BY id ASC'
    ).all();
    keywordRows = results || [];
  } catch (err) {
    console.error(`notify: keywords read failed: ${err.message}`);
    return jsonResponse({ error: "Database read failed." }, 500);
  }

  const keywordsBySubId = {};
  for (const kw of keywordRows) {
    const subId = kw.subscription_id;
    if (!keywordsBySubId[subId]) {
      keywordsBySubId[subId] = [];
    }
    keywordsBySubId[subId].push(kw);
  }

  const activeKeywords = [];
  const keywordToSubscribers = {};

  for (const sub of allowedSubscribers) {
    const subKeywords = keywordsBySubId[sub.subId] || [];
    const limitedKeywords = subKeywords.slice(0, sub.limit);

    for (const kw of limitedKeywords) {
      const normKeyword = kw.keyword.trim().toLowerCase();
      const key = `${kw.match_type}:${normKeyword}`;
      if (!keywordToSubscribers[key]) {
        keywordToSubscribers[key] = new Set();
      }
      keywordToSubscribers[key].add(sub.email);

      activeKeywords.push({
        keyword: normKeyword,
        matchType: kw.match_type
      });
    }
  }

  if (activeKeywords.length === 0) {
    return jsonResponse({ success: true, message: "No active keywords found to match." }, 200);
  }

  // 6. Compile matchers (shared with preview-dispatch.js and test-matching.js)
  const matchers = buildMatchers(activeKeywords);

  // 7. Already-sent (subscriber, item, keyword) triples. Items without an
  // OnBase id are keyed by item number (itemKey). D1 caps bound parameters
  // at 100 per statement, so the IN (...) is chunked; and a failed read is
  // fatal — an empty dedup set would re-email everyone.
  const itemIds = [];
  for (const meeting of payload.meetings) {
    for (const item of meeting.agendaItems || []) {
      itemIds.push(itemKey(item));
    }
  }

  const sentSet = new Set();
  try {
    for (const ids of chunk([...new Set(itemIds)], D1_MAX_BINDS)) {
      const placeholders = ids.map(() => '?').join(',');
      const query = `SELECT subscription_id, agenda_item_id, keyword_matched FROM notification_log WHERE agenda_item_id IN (${placeholders})`;
      const { results } = await db.prepare(query).bind(...ids).all();
      for (const log of results || []) {
        sentSet.add(`${log.subscription_id}:${log.agenda_item_id}:${log.keyword_matched}`);
      }
    }
  } catch (err) {
    console.error(`notify: notification_log read failed: ${err.message}`);
    return jsonResponse({ error: "Database read failed." }, 500);
  }

  // 8. Run matching engine
  const subscriberDigests = {};
  const newNotificationLogs = [];

  for (const meeting of payload.meetings) {
    const meetingId = meeting.meetingId;
    const meetingDate = meeting.meetingDate || '';
    const meetingType = meeting.meetingType || 'regular';
    const meetingTitle = meeting.meetingTitle || meeting.title || buildTitle(meetingType, meetingDate);
    // Only accept http(s) URLs as link targets in emails
    const meetingAgendaUrl = isHttpUrl(meeting.agendaUrl) ? meeting.agendaUrl : null;

    for (const item of meeting.agendaItems || []) {
      const agendaItemId = itemKey(item);
      const fileNumber = item.fileNumber || '';
      const itemTitle = item.title || '';
      const background = item.background || '';

      const matchedKeys = matchItem(item, matchers, searchableText(item));

      if (matchedKeys.size > 0) {
        for (const matchKey of matchedKeys) {
          const subscribers = keywordToSubscribers[matchKey];
          if (!subscribers) continue;

          const { keyword } = splitMatchKey(matchKey);

          for (const email of subscribers) {
            const sub = subscriberByEmail.get(email);
            if (!sub) continue;

            const sentKey = `${sub.subId}:${agendaItemId}:${keyword}`;
            if (sentSet.has(sentKey)) {
              continue; // skip duplicate
            }

            newNotificationLogs.push({
              subscriptionId: sub.subId,
              meetingId,
              agendaItemId,
              keyword
            });

            if (!subscriberDigests[email]) {
              subscriberDigests[email] = {
                subInfo: sub,
                meetings: {}
              };
            }

            if (!subscriberDigests[email].meetings[meetingId]) {
              subscriberDigests[email].meetings[meetingId] = {
                meetingId,
                meetingDate,
                meetingType,
                meetingTitle,
                agendaUrl: meetingAgendaUrl,
                items: {}
              };
            }

            if (!subscriberDigests[email].meetings[meetingId].items[agendaItemId]) {
              subscriberDigests[email].meetings[meetingId].items[agendaItemId] = {
                agendaItemId,
                itemNumber: item.number || '',
                fileNumber,
                title: itemTitle,
                background,
                matchedKeywords: new Set()
              };
            }

            subscriberDigests[email].meetings[meetingId].items[agendaItemId].matchedKeywords.add(keyword);
          }
        }
      }
    }
  }

  // 9. Generate emails
  const emailsToSend = [];
  const url = new URL(request.url);
  const origin = url.origin;

  // Sponsor slot — rendered when both image and link env vars are set and are valid http(s) URLs
  const sponsorImageUrl = isHttpUrl(env.SPONSOR_IMAGE_URL) ? env.SPONSOR_IMAGE_URL : '';
  const sponsorLinkUrl = isHttpUrl(env.SPONSOR_LINK_URL) ? env.SPONSOR_LINK_URL : '';
  const sponsor = sponsorImageUrl && sponsorLinkUrl
    ? { imageUrl: sponsorImageUrl, linkUrl: sponsorLinkUrl, altText: env.SPONSOR_ALT_TEXT || 'Our Sponsor' }
    : null;

  for (const [email, digest] of Object.entries(subscriberDigests)) {
    const { subInfo, meetings } = digest;
    const unsubscribeUrl = `${origin}/api/unsubscribe?token=${subInfo.unsubscribeToken}`;
    const { subject, html, text } = renderAlertEmail({
      meetings: Object.values(meetings),
      origin,
      unsubscribeUrl,
      sponsor,
    });

    emailsToSend.push({
      from: "Tampa Monitor <notifications@tampamonitor.com>",
      to: email,
      subject,
      html,
      text,
      // RFC 8058 one-click unsubscribe — required by Gmail/Yahoo bulk-sender
      // rules; the POST handler in unsubscribe.js services it.
      headers: {
        "List-Unsubscribe": `<${unsubscribeUrl}>`,
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"
      }
    });
  }

  // 10. Dispatch (Resend, or a console mock in dev) and log per batch, so a
  // failure part-way through never re-sends what already went out.
  const devEmails = [];
  const logsByEmail = new Map();
  for (const log of newNotificationLogs) {
    const sub = allowedSubscribers.find(s => s.subId === log.subscriptionId);
    if (sub) (logsByEmail.get(sub.email) || logsByEmail.set(sub.email, []).get(sub.email)).push(log);
  }

  const writeLogs = async (rows) => {
    if (rows.length === 0) return;
    await db.batch(rows.map(log =>
      db.prepare(`
        INSERT INTO notification_log (subscription_id, meeting_id, agenda_item_id, keyword_matched)
        VALUES (?, ?, ?, ?)
      `).bind(log.subscriptionId, log.meetingId, log.agendaItemId, log.keyword)
    ));
  };

  const sendBatch = resendApiKey
    ? async (batch) => {
        const endpoint = batch.length === 1
          ? "https://api.resend.com/emails"
          : "https://api.resend.com/emails/batch";
        const body = batch.length === 1 ? batch[0] : batch;
        const res = await fetch(endpoint, {
          method: "POST",
          headers: {
            "Authorization": `Bearer ${resendApiKey}`,
            "Content-Type": "application/json"
          },
          body: JSON.stringify(body)
        });
        if (!res.ok) {
          const errText = await res.text();
          throw new Error(`Resend API request failed: ${errText}`);
        }
      }
    : async (batch) => {
        console.log(`\n=== [LOCAL DEV - NOTIFICATIONS EMAIL MOCK] ===`);
        console.log(`No RESEND_API_KEY configured. Mocking ${batch.length} email(s):\n`);
        for (const email of batch) {
          console.log(`-----------------------------------------`);
          console.log(`To: ${email.to}`);
          console.log(`Subject: ${email.subject}`);
          console.log(`Body (Text):\n${email.text}`);
          console.log(`-----------------------------------------`);
          devEmails.push({ to: email.to, subject: email.subject, text: email.text, html: email.html });
        }
        console.log(`=============================================\n`);
      };

  const outcome = await dispatchDigests({
    emails: emailsToSend,
    logsByEmail,
    sendBatch,
    writeLogs,
    warn: (msg) => console.error(`notify: ${msg}`),
  });

  if (outcome.failedBatch) {
    console.error(`notify: email dispatch failed at batch ${outcome.failedBatch.index + 1}: ${outcome.failedBatch.error}`);
    return jsonResponse({
      error: "Email dispatch failed.",
      sentCount: outcome.sent,
      matchesLogged: outcome.logged,
      retry: "Re-run the dispatch: already-sent matches are logged and will be skipped."
    }, 500);
  }

  const responsePayload = {
    success: true,
    sentCount: outcome.sent,
    matchesLogged: outcome.logged
  };

  if (dev && !resendApiKey) {
    responsePayload.devEmails = devEmails;
  }

  return jsonResponse(responsePayload, 200);
}

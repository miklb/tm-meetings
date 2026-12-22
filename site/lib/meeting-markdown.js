// Plain-text (Markdown) copy of a meeting page, for assistants and other
// software that read pages for people (trial, December 2026). Written beside
// the page as index.md by src/meetings/markdown.njk, from the same data the
// page uses, so it carries the same items, documents and transcript.
const { seekPosition } = require('./seek-math.js');

const yaml = (s) => JSON.stringify(String(s ?? '')); // a JSON string is valid YAML

// One file number as the clerk writes it: "CM26-26209", "REZ-26-12",
// "SU1-26-08-C", "TA/CPA 23-19", "BLC 23-122-C", "CRA25 - 14616". Capitals and
// digits only, so text run onto it ("INF25-15877Resolution") keeps its word.
const FILE_NUMBER = String.raw`(?:TA\s*[/-]\s*CPA|[A-Z]{1,5}\d?)[\s-]*\d{1,6}(?:\s*-\s*\d{1,6}){0,2}(?:-[A-Z](?![A-Za-z]))?(?!\d|\s*-\s*\d)`;
const FILE_NUMBER_HEAD = new RegExp(
  String.raw`^\W*[Ff]ile\s+[Nn]o\b\.?\s*(?:${FILE_NUMBER}(?:\s*/\s*${FILE_NUMBER})*(?!\s*&)(?:\**\s*[-–]\s+(?=[A-Z(]))?)?\**\s*`);

/**
 * Strip the "File No. XX-XXXX" the clerk's titles start with; the page prints
 * the number itself. Without a number it can recognize, only "File No." goes.
 */
function cleanTitle(title) {
  if (!title) return '';
  return title.replace(FILE_NUMBER_HEAD, '').trim();
}

const oneLine = (s) => String(s || '').replace(/\s+/g, ' ').trim();

function item(it) {
  const head = `### ${it.item_number ? `${it.item_number}.` : 'Walk-on'}${it.file_number ? ` File No. ${it.file_number}` : ''}`;
  const out = [head, '', oneLine(cleanTitle(it.title))];
  if (it.continued_to_date) out.push('', `Continued to ${it.continued_to_date}`);
  if (it.background && it.background.trim()) out.push('', '**Background**', '', oneLine(it.background));
  if (it.documents && it.documents.length) {
    out.push('', '**Supporting documents**', '');
    for (const d of it.documents) out.push(`- [${oneLine(d.title)}](${encodeURI(d.mirrored_url || d.source_url)})`);
  }
  return out.join('\n');
}

/** Speaker turns: one paragraph each, headed by the speaker and a link to that moment. */
function transcript(detail) {
  const turns = [];
  for (const seg of detail.transcript_segments) {
    const last = turns[turns.length - 1];
    if (last && (seg.speaker || '') === last.speaker) { last.text.push(seg.text); continue; }
    turns.push({ speaker: seg.speaker || '', timestamp: seg.timestamp, text: [seg.text] });
  }
  return turns.map((t) => {
    let when = t.timestamp || '';
    const pos = when && detail.videos.length ? seekPosition(when, detail.videos, detail.transcript_baseline) : null;
    if (pos) when = `[${when}](https://youtu.be/${pos.videoId}?t=${Math.round(pos.seconds)})`;
    const head = [t.speaker && `**${t.speaker}**`, when].filter(Boolean).join(' · ');
    return `${head ? `${head}\n\n` : ''}${oneLine(t.text.join(' '))}`;
  }).join('\n\n');
}

/**
 * @param {object} detail  meetings.details[id] (src/_data/meetings.js)
 * @param {object} site    src/_data/site.json
 * @returns {string}
 */
function meetingMarkdown(detail, site) {
  const url = `${site.url}/meetings/${detail.id}/`;
  const fm = ['---', `title: ${yaml(detail.title)}`, `url: ${yaml(url)}`, `publisher: ${yaml('The Tampa Monitor')}`,
    `meeting_date: ${detail.date}`];
  if (detail.source_url) fm.push(`official_agenda: ${yaml(detail.source_url)}`);
  if (detail.last_changed) fm.push(`updated: ${detail.last_changed}`);
  fm.push('---');

  const parts = [fm.join('\n'), `# ${detail.title}`];
  const facts = [`Meeting date: ${detail.date}`];
  if (detail.item_count) facts.push(`Agenda items: ${detail.item_count}`);
  if (detail.source_url) facts.push(`Official agenda: ${detail.source_url}`);
  parts.push(facts.map((f) => `- ${f}`).join('\n'));
  if (detail.agenda_note) parts.push(detail.agenda_note);

  if (detail.videos.length) {
    parts.push('## Video', detail.videos.map((v) =>
      `- Part ${v.part}: [${oneLine(v.title) || 'Meeting video'}](https://youtu.be/${v.video_id})`).join('\n'));
  }

  parts.push('## Agenda');
  if (detail.items.length) parts.push(...detail.items.map(item));
  else parts.push('No agenda items available for this meeting.');
  if (detail.addendum) {
    parts.push('## Addendum');
    for (const s of detail.addendum.sections) parts.push(`### ${s.label}`, ...s.items.map(item));
  }

  if (detail.transcript_segments.length) {
    parts.push('## Transcript', 'From the City Clerk\'s transcript. Times link to that moment in the video.', transcript(detail));
  }

  parts.push(`*${site.supportLine.text} ${site.supportLine.url}.*`);
  return `${parts.join('\n\n')}\n`;
}

module.exports = { cleanTitle, meetingMarkdown };

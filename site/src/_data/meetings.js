const path = require('path');
const Database = require('better-sqlite3');
const { fileDates, bySource, meetingLastChanged } = require('../../lib/last-changed.js');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const DB_PATH = path.join(ROOT, 'data', 'meetings.db');

module.exports = function () {
  const db = new Database(DB_PATH, { readonly: true });
  db.pragma('journal_mode = WAL');

  // ------------------------------------------------------------------
  // All meetings with content (agenda items or transcript), reverse chrono
  // has_transcript and has_video are 0/1 integers from SQLite
  // ------------------------------------------------------------------
  const all = db.prepare(`
    SELECT
      m.*,
      CASE WHEN m.transcript_source_id IS NOT NULL THEN 1 ELSE 0 END AS has_transcript,
      CASE WHEN EXISTS (SELECT 1 FROM videos v WHERE v.meeting_id = m.id) THEN 1 ELSE 0 END AS has_video
    FROM meetings m
    WHERE m.item_count > 0 OR m.transcript_source_id IS NOT NULL
    ORDER BY m.date DESC, m.meeting_type
  `).all();

  // ------------------------------------------------------------------
  // First video_id per meeting (for YouTube thumbnail on homepage)
  // ------------------------------------------------------------------
  const stmtFirstVideo = db.prepare(`
    SELECT video_id FROM videos WHERE meeting_id = ? ORDER BY part LIMIT 1
  `);
  for (const m of all) {
    const row = stmtFirstVideo.get(m.id);
    m.video_id = row ? row.video_id : null;
  }

  // ------------------------------------------------------------------
  // Last change to each meeting's source files, for sitemap.xml
  // ------------------------------------------------------------------
  const sources = bySource(fileDates(ROOT, ['agenda-scraper/data', 'transcript-cleaner/processor/data']));
  for (const m of all) m.last_changed = meetingLastChanged(sources, m);

  // ------------------------------------------------------------------
  // A transcript with no agenda gets a page at 1,000,000 + its transcript id
  // (scripts/build-db.js). Once the agenda arrives, the page moves to the
  // agenda's id; src/redirects.njk sends the old address there.
  // ------------------------------------------------------------------
  const redirects = all
    .filter((m) => m.has_transcript && m.id < 1000000)
    .map((m) => ({ from: 1000000 + Number(m.transcript_source_id), to: m.id }));

  // ------------------------------------------------------------------
  // Group by date for homepage
  // ------------------------------------------------------------------
  const byDate = {};
  const dates = [];
  for (const m of all) {
    if (!byDate[m.date]) {
      byDate[m.date] = [];
      dates.push(m.date);
    }
    byDate[m.date].push(m);
  }

  // ------------------------------------------------------------------
  // Archive = everything except the latest date (featured on the homepage),
  // grouped by year for the homepage year nav.
  // The archive starts with the current council term; the few older
  // transcripts keep their pages but aren't listed.
  // ------------------------------------------------------------------
  const ARCHIVE_CUTOFF = '2023-05-01';
  for (const m of all) m.listed = m.date >= ARCHIVE_CUTOFF;
  const archiveYears = [];
  const archiveByYear = {};
  for (const d of dates.slice(1).filter((d) => d >= ARCHIVE_CUTOFF)) {
    const y = d.slice(0, 4);
    if (!archiveByYear[y]) {
      archiveByYear[y] = [];
      archiveYears.push(y);
    }
    archiveByYear[y].push(d);
  }

  // ------------------------------------------------------------------
  // Prepared statements for detail queries
  // ------------------------------------------------------------------
  const stmtItems = db.prepare(`
    SELECT * FROM agenda_items WHERE meeting_id = ? AND from_addendum = 0
    ORDER BY CAST(item_number AS INTEGER), id -- "2a" and "2b" sort with 2
  `);
  // Items build-db.js folded in from an addendum (a second OnBase meeting on
  // the same date). Rendered as their own block, grouped by the addendum's
  // section, in the same order the agenda posts use.
  const stmtAddendumItems = db.prepare(`
    SELECT * FROM agenda_items WHERE meeting_id = ? AND from_addendum = 1
    ORDER BY addendum_meeting_id, id
  `);
  const ADDENDUM_SECTIONS = [
    ['walkons', 'Walk-on Items / New Business'],
    ['removedFromConsent', 'Removed from Consent for Separate Vote'],
    ['continuances', 'Continuances & Removals'],
    ['otherChanges', 'Other Changes'],
  ];
  const stmtDocs = db.prepare(`
    SELECT * FROM documents WHERE agenda_item_id = ? ORDER BY id
  `);
  const stmtSegments = db.prepare(`
    SELECT segment_index, timestamp, speaker, text
    FROM transcript_segments
    WHERE meeting_id = ?
    ORDER BY segment_index
  `);
  const stmtVideos = db.prepare(`
    SELECT id AS db_id, video_id, title, part, session,
           published_at, duration, offset_seconds, transcript_start_time, sync_points
    FROM videos
    WHERE meeting_id = ?
    ORDER BY part
  `);
  const stmtChapters = db.prepare(`
    SELECT chapter_index, title, timestamp, seconds
    FROM video_chapters
    WHERE video_db_id = ?
    ORDER BY chapter_index
  `);

  // ------------------------------------------------------------------
  // Full detail per meeting (items + documents + segments + videos)
  // ------------------------------------------------------------------
  const details = {};
  for (const m of all) {
    const items = stmtItems.all(m.id);
    for (const item of items) {
      item.documents = stmtDocs.all(item.id);
    }

    const addendumItems = stmtAddendumItems.all(m.id);
    for (const item of addendumItems) {
      item.documents = stmtDocs.all(item.id);
    }
    const addendum = addendumItems.length === 0 ? null : {
      count: addendumItems.length,
      sources: JSON.parse(m.addendum_ids || '[]'),
      sections: ADDENDUM_SECTIONS
        .map(([key, label]) => ({
          key,
          label,
          items: addendumItems.filter((i) => (i.addendum_section || 'otherChanges') === key),
        }))
        .filter((s) => s.items.length > 0),
    };

    const transcript_segments = m.has_transcript
      ? stmtSegments.all(m.id)
      : [];

    const videos = m.has_video
      ? stmtVideos.all(m.id).map((v) => {
          const { db_id, ...rest } = v;
          return {
            ...rest,
            sync_points: rest.sync_points ? JSON.parse(rest.sync_points) : [],
            chapters: stmtChapters.all(db_id),
          };
        })
      : [];

    // Compute transcript baseline: first segment's wall-clock timestamp
    const transcript_baseline = transcript_segments.length > 0
      ? (transcript_segments[0].timestamp || null)
      : null;

    details[m.id] = { ...m, items, addendum, transcript_segments, videos, transcript_baseline };
  }

  db.close();

  return { all, byDate, dates, archiveYears, archiveByYear, details, redirects };
};


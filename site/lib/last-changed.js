// When each page's source data last changed, for <lastmod> in sitemap.xml.
//
// meetings.db is rebuilt from scratch before every deploy, so it holds no
// change dates, and stamping the build date on every page would teach crawlers
// to ignore the field. Git has the real dates: a meeting page is built from its
// agenda, transcript and video files, and all of them are tracked.
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

/** Which page a source file feeds, or null. Keys: agenda:<id>, transcript:<id>, vrb:<date>. */
function sourceKey(file) {
  const name = path.basename(file);
  if (name.includes('_old')) return null; // build-db.js skips these too
  let m;
  if ((m = name.match(/^meeting_(\d+)_.*\.json$/))) return `agenda:${m[1]}`;
  if ((m = name.match(/^processed_transcript_(\d+)_.*\.json$/))) return `transcript:${m[1]}`;
  if ((m = name.match(/^video_mapping_(\d+)\.json$/))) return `transcript:${m[1]}`;
  if ((m = name.match(/^vrb_(\d{4}-\d{2}-\d{2})\.json$/))) return `vrb:${m[1]}`;
  return null;
}

/** `git log --format=%x00%cI --name-only` output → Map of file → Date of its newest commit. */
function parseGitLog(text) {
  const dates = new Map();
  for (const commit of text.split('\0').slice(1)) {
    const [iso, ...files] = commit.split('\n').filter(Boolean);
    const date = new Date(iso);
    for (const file of files) {
      if (!dates.has(file) || dates.get(file) < date) dates.set(file, date);
    }
  }
  return dates;
}

/** Newest of the given Dates as an ISO string; null when there are none. */
function newest(dates) {
  const times = dates.filter(Boolean).map((d) => new Date(d).getTime());
  return times.length ? new Date(Math.max(...times)).toISOString() : null;
}

/**
 * File → Date for everything under `paths`. A file changed but not committed
 * (a deploy straight after a scrape) takes its modified time. Without git the
 * map is empty and the sitemap leaves <lastmod> out.
 */
function fileDates(root, paths) {
  const git = (...args) => execFileSync('git', args, {
    cwd: root, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore'],
  });
  try {
    const dates = parseGitLog(git('log', '--format=%x00%cI', '--name-only', '--', ...paths));
    const dirty = git('status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', '--', ...paths);
    for (const entry of dirty.split('\0').filter(Boolean)) {
      const file = entry.slice(3);
      const full = path.join(root, file);
      if (fs.existsSync(full)) dates.set(file, fs.statSync(full).mtime);
    }
    return dates;
  } catch {
    return new Map();
  }
}

/** File dates → Map of source key → ISO date. */
function bySource(dates) {
  const grouped = new Map();
  for (const [file, date] of dates) {
    const key = sourceKey(file);
    if (key) grouped.set(key, [...(grouped.get(key) || []), date]);
  }
  return new Map([...grouped].map(([key, list]) => [key, newest(list)]));
}

/** Last change to a meeting page: its agenda, any addenda, transcript and video. */
function meetingLastChanged(sources, meeting) {
  const ids = [meeting.id, ...JSON.parse(meeting.addendum_ids || '[]')];
  return newest([
    ...ids.map((id) => sources.get(`agenda:${id}`)),
    meeting.transcript_source_id ? sources.get(`transcript:${meeting.transcript_source_id}`) : null,
  ]);
}

module.exports = { sourceKey, parseGitLog, newest, fileDates, bySource, meetingLastChanged };

# Michael's Cheat Sheet

Three top-level npm scripts drive everything. Each accepts a date like `2026-04-16`.
Background/history lives in [Michaels_Notes.md](Michaels_Notes.md).

| Command                         | When                   | What it does                                                                        |
| ------------------------------- | ---------------------- | ----------------------------------------------------------------------------------- |
| `npm run agenda -- YYYY-MM-DD`  | Friday (pre-meeting)   | Scrape agenda from Hyland → mirror PDFs to R2 → reconcile OpenGov → tm-static post  |
| `npm run notify -- YYYY-MM-DD`  | Agenda post is live    | Preview keyword matches → confirm → email subscribers → check the count             |
| `npm run archive -- YYYY-MM-DD` | Tuesday (post-meeting) | Scrape transcript → capitalize → match YouTube video + offset → rebuild DB + site   |

Note the `--` separator: without it npm swallows the args.

## Friday — Agenda prep

```bash
npm run agenda -- YYYY-MM-DD                  # re-scrape, then convert + mirror
npm run agenda -- YYYY-MM-DD --skip-mirror    # skip R2 mirroring
npm run agenda -- YYYY-MM-DD --no-sync        # no git fast-forward first / commit + push after
```

Always re-scrapes (no `--force` needed since 2026-08-20): date runs only touch meetings on that date — other meetings' JSONs and their `mirroredUrl` stamps are left alone — and the mirror step re-stamps right after.

No `git pull` first: the run fast-forwards from origin itself and refuses to start if local and origin have diverged (then `git pull` to merge — never rebase — and re-run). When it finishes it commits what it wrote as `data(agenda): update M/D/YY agenda` and pushes, so the nightly scrape never lands on top of an unpushed local run (that was the 9/29/26 conflict). It will not commit over a dirty index. Details: `pipeline/git-sync.sh`.

Output: mirrored PDFs on R2, `agenda-scraper/agendas/agenda_YYYY-MM-DD.md` (record copy), and the tm-static post written/updated in `~/tampa-monitor/tm-static/src/posts/<year>/` — commit + push tm-static to publish.

Once the post is live, send the keyword notifications: `npm run notify -- YYYY-MM-DD` ("Send notifications" below).

Numbers for the preview (items, votes, range, total, what doesn't reconcile): `cd agenda-scraper && node agenda-stats.js --date YYYY-MM-DD`. `/agenda-intro YYYY-MM-DD` from a session in `~/tampa-monitor` writes the paragraph from them.

## Tuesday — Archive the meeting

```bash
npm run archive -- YYYY-MM-DD
npm run deploy
```

Options:

```bash
npm run archive -- YYYY-MM-DD --skip-video          # no YouTube match / offset
npm run archive -- YYYY-MM-DD --skip-verify         # no Step 3b offset verification gate
npm run archive -- YYYY-MM-DD --skip-site           # no DB + site rebuild
npm run archive -- YYYY-MM-DD --skip-agenda         # no Step 0 agenda re-check
npm run archive -- YYYY-MM-DD --meeting-type CRA    # override auto-detection
npm run archive -- YYYY-MM-DD --dry-run             # show what would run
npm run archive -- YYYY-MM-DD --no-sync             # no git fast-forward first / commit + push after
```

**"YouTube refused the audio":** nothing to fix. The transcript is published
anyway, and the video links are placed by when each stream started, usually within
30 seconds. A video that can't be placed that way stays off the site. The run ends by listing
the dates still waiting; archive each again a few days later, then deploy, and the
links are measured and checked. Until then nothing here asks YouTube for audio
("yt-dlp maintenance" below).

Same git sync as the agenda run: fast-forwards first, then commits the transcripts, video mappings and Step 0 agenda files as `data(archive): M/D/YY meeting` and pushes. A failed run leaves its output uncommitted.

**"No meetings found" for a date the meeting definitely happened:** the City
filed the transcript under the wrong date (9/17/26 was listed as 9/16). Find
the pkey under the City's date, then archive it under the real one — the date
you pass is the one every step uses (filenames, YouTube search, agenda join):

```bash
source pipeline/activate.sh
python pipeline/transcript_lookup.py --date 2026-09-16   # → pkey 2704
npm run archive -- 2704 2026-09-17
```

## Rebuild only

If you fixed data by hand and just need to republish:

```bash
npm run build-db        # rebuild SQLite (scripts/build-db.js); atomic, --output <path> for a scratch copy
npm run build-site      # Eleventy build
npm run deploy          # cd site && wrangler pages deploy --project-name tampa-meetings
```

After any deploy that rebuilt the site, smoke-check the notifications signup form
still has its Turnstile widget (build-time injected; without it every signup gets
"Bot verification failed" — this bit us in Aug 2026):

```bash
curl -s https://meetings.tampamonitor.com/notifications/ | grep -c data-sitekey   # expect 2
```

The Turnstile *site* key is committed in `site/src/_data/turnstile.js` (public by
design); only `TURNSTILE_SECRET_KEY` is a Pages secret.

## Monthly — VRB agenda (when the nightly issue lists one)

The nightly already collects the hearing, parses the cases and geo-locates
them (`agenda-scraper/data/vrb/vrb_<hearing date>.json`). Two things it cannot
do from the runner: mirror the PDF to R2 and publish the hearing page.

```bash
git pull                                                      # the VRB collector has no git-sync; pull the nightly commit by hand
jq '{cases: (.cases|length), located: ([.cases[]|select(.geo!=null)]|length), warnings, geoWarnings}' agenda-scraper/data/vrb/vrb_YYYY-MM-DD.json
cd agenda-scraper && node vrb-scraper.js --mirror && cd ..    # copies the new PDF to R2 and stamps mirroredUrl; idempotent
git add agenda-scraper/data/vrb && git commit -m "data(vrb): mirror M/D/YY agenda" && git push
npm run build-db && npm run build-site && npm run deploy      # publishes /boards/vrb/YYYY-MM-DD/
curl -s https://meetings.tampamonitor.com/notifications/ | grep -c data-sitekey   # expect 2
```

Commit the mirror stamp the same day: the nightly re-checks hearings less
than 14 days old, and an uncommitted edit to that file would make the next
run's fast-forward refuse. `npm run agenda` leaves it alone (it commits only
files matching its own date), so order against the council run does not matter.

An unlocated case or a `warnings` entry means the parser or the dev-coord join
needs a look; the page still builds. `node --test site/test/board-hearings.test.js`
after the build is the names/folio scan. "Updated" agendas arrive as a second
document; re-running `--mirror` picks them up.

Keyword alerts include VRB hearings automatically (see "Send notifications"),
so deploy the meetings site after a new hearing is collected and before that
week's send.

## Takedown request — withdraw one mirrored document

Removes our R2 copy only. The item stays, the other documents stay, and the
link falls back to the City's OnBase copy. The list
(`agenda-scraper/data/withdrawn-documents.json`) is public with the repo:
what was withdrawn and a one-word reason, never who asked.

```bash
cd agenda-scraper
node withdraw-document.js "<the docs.meetings.tampamonitor.com URL>" --reason privacy-request --dry-run
node withdraw-document.js "<the docs.meetings.tampamonitor.com URL>" --reason privacy-request
node json-to-markdown.js --date YYYY-MM-DD --force   # tm-static post now links the City's copy (--force: past meetings' posts are otherwise left alone)
cd ..
npm run build-db && npm run build-site && npm run deploy
git add agenda-scraper/data && git commit -m "data(agenda): withdraw <file> (privacy-request)" && git push
# then commit + push tm-static (src/posts/<year>/...) to publish the post
```

**Then purge the edge cache, by hand.** Deleting the R2 object is not enough:
Cloudflare caches GETs on `docs.meetings.tampamonitor.com` for a year, so the
URL keeps serving until you purge it. Dashboard → tampamonitor.com zone →
Caching → Configuration → Purge Cache → Custom purge → paste the URL. Check:
`curl -sI "<url>" | grep -i "^HTTP\|cf-cache-status"` should say 404.

Reasons: `privacy-request | city-request | legal | error`. Reply to the
requester with the OnBase URL the command prints; that copy is the City's.
Reversal: delete the entry from the list, `node mirror-documents.js <meetingId>`.

## Send notifications (dispatch)

Run **after** the agenda post is live on tampamonitor.com. It does not wait on the
newsletter.

```bash
npm run notify -- 2026-11-12          # preview, then asks y/N before sending
npm run notify -- 2026-11-12 --yes    # preview, then sends
```

One command finds the meeting IDs for the date, reads the post URL from
`agenda-scraper/agendas/agenda_<date>.md`, checks the post is live and has every
item's anchor, previews, sends, and checks the server's `sentCount` against the
preview. It stops without sending if any of that fails or nothing is new. If the
post's slug was set by hand, pass `--agenda-url=<url>`.

Every Variance Review Board hearing that hasn't happened yet rides along in the
same email, linked to its page on the meetings site (`/boards/vrb/<date>/`).
That page must be deployed with every case on it, or the run stops and says so;
`--no-vrb` sends council items only. A hearing rides along each week until its
date, but dedup sends each case once per hearing; a continued case alerts again
for its new date.

### By hand

The dispatch script itself has **no dry-run** — it POSTs to production and emails
every matching verified subscriber. Always preview first.

```bash
# 1. Which meeting? (the ID is in the JSON filename)
ls agenda-scraper/data/meeting_*_2026-07-16.json   # -> meeting_2815_...

# 2. Preview — read-only, sends nothing. Prints who gets what,
#    what's suppressed as already-sent, and any zero-match keywords.
node scripts/preview-dispatch.js --meeting-ids=2815

# 3. Send. dispatch-notifications.js does NOT read .env, so pass the secret in.
#    AGENDA_URL is the tampamonitor.com agenda post the digest links to.
WEBHOOK_SECRET="$(grep '^WEBHOOK_SECRET=' .env | cut -d= -f2-)" \
MEETING_IDS=2892,2923 \
AGENDA_URL="https://tampamonitor.com/tampa-city-council/agendas/<slug>/" \
  node scripts/dispatch-notifications.js
```

The preview's `Summary: would send N email(s)` should equal the `"sentCount":N` the
dispatch reports back. If it doesn't, stop and find out why before re-running.

Always pass `AGENDA_URL`. Without it the digest's "View full agenda" link silently
falls back to the meeting page on meetings.tampamonitor.com. Item deep-links use
`#item-<agendaItemId>` (the OnBase id, **not** the File No.). The old name
`WORDPRESS_AGENDA_URL` / `--wp-url` is refused with an error, not silently ignored.

**New subscriber mid-week, same agenda:** just re-run the same dispatch. Dedup is
per `(subscriber, item, keyword)`, so they get the digest and everyone already
notified is skipped. Preview first to confirm only the newcomer is listed.
(Clearing dedup rows to force a re-send: see the notes file.)

### Keywords: expect noise, and expect silent misses

`contains` keywords are boundary-less substring matches. Two failure modes to keep in
mind when reading a preview:

- **Noise** — `howard` matches "**Howard** F. Curren Advanced Wastewater Treatment
  Plant" (a plant named after a person, not the street).
- **Silent misses** — the _more specific_ a keyword, the more brittle. `south howard
flood project` matched **nothing** on the 7/16 agenda, because the City's actual
  wording is "South Howard Flood **Relief and Streetscape** Project". A zero-match
  keyword is worse than a noisy one: nothing tells the subscriber they missed items.

The preview lists zero-match keywords per subscriber so you can spot dead ones. Their
keywords are theirs — surface it in messaging, don't rewrite them.

## subscribe.js

The one rule that matters: emails must be stored lowercased and trimmed.

## yt-dlp maintenance (video downloads for offset sync)

YouTube requires PO tokens now; the setup (2026-08-17) is: yt-dlp **nightly**
+ the bgutil plugin in the processor venv + a token-generator script at
`~/bgutil-ytdlp-pot-provider` + `~/.config/yt-dlp/config` (node JS runtime).
The scripts use the venv's copy whether or not it is activated, and stop with an
error if any of those pieces is missing. They never use Homebrew's yt-dlp, which
has no token plugin. Monthly-ish, or whenever downloads start 403ing again:

```
transcript-cleaner/processor/venv/bin/pip install -U --pre yt-dlp
transcript-cleaner/processor/venv/bin/pip install -U bgutil-ytdlp-pot-provider
cd ~/bgutil-ytdlp-pot-provider && git pull && cd server && npm ci && npx tsc
```

(`--pre` matters: the stable channel lags the YouTube arms race.) Health
check: `venv/bin/yt-dlp -v --simulate <any council video> 2>&1 | grep "PO Token
Providers"` should list `bgutil:script-node-… (external)`. The download step
also retries 3× on its own before giving up.

**When YouTube asks us to "confirm you're not a bot"** (12/23/26 and 12/29/26), the
scripts stop at once and none of them asks again for 5 days. The date is in
`~/.cache/tampa-meetings/youtube/refused.json`. Let it run out: deleting the file
early will probably get another refusal. Don't answer it with your Google account's
cookies; yt-dlp warns that can get the account banned.

## Rerun transcript sync

```
venv/bin/python scripts/build/resync_offsets.py --dry-run          # see what's pending
venv/bin/python scripts/build/resync_offsets.py --limit 10         # ~1 hour chunk
venv/bin/python scripts/build/resync_offsets.py --since 2025-10-01 # FY26 only
```

Heads-up: `data/offset_resync_state.json` shows the Aug 5 resync only completed
**2 videos** before stopping, which is why so many pre-Aug-5 offsets were still
stale on 2026-08-26 (seven were wrong by 2–140 min). The 11/20/25 dropped-stream
split is resolved: part 2 starts at transcript `01:36:33PM`, offset 366s.

## Verify offsets (are the `?t=` links right?)

The matcher can be confidently wrong, so check its output — `npm run archive`
now does this automatically as Step 3b and refuses to rebuild the DB if a part
drifts >15s. By hand (pipeline venv, from repo root):

```
python3 scripts/verify-offset.py --tid 2680                 # every video part: predicted vs. heard
python3 scripts/verify-offset.py --tid 2680 --at 3:51:00PM  # measure at a specific transcript time
python3 scripts/audit-video-offsets.py                       # structural audit of ALL mapping files
python3 scripts/run-offset-verification.py                   # empirical sweep of everything (~1.5h)
```

The sweep asks YouTube about every video, so save it for when you need it. It stops
if YouTube refuses.

Fix = re-run the matcher for that video (see "Rerun transcript sync"); for a
part ≥2, set its `transcript_start_time` in the mapping first. Results are
only as good as the transcript: an empty processed transcript (2669) or missing
part boundaries can't be verified.

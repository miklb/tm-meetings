/**
 * HTTP Scraper Utilities
 * Shared helpers for HTTP-based agenda scraping
 */

const BASE_URL = 'https://tampagov.hylandcloud.com';
const ONBASE_PATH = '251agendaonline';
const AGENDA_BASE = `${BASE_URL}/${ONBASE_PATH}`;

/**
 * Convert relative or absolute URL to absolute URL
 * @param {string} relativeOrAbsolute - URL to convert
 * @returns {string|null} - Absolute URL or null
 */
function absoluteUrl(relativeOrAbsolute) {
  if (!relativeOrAbsolute) return null;
  if (relativeOrAbsolute.startsWith('http')) return relativeOrAbsolute;
  return BASE_URL + relativeOrAbsolute.replace(/&amp;/g, '&');
}

/**
 * Text content of a cheerio node with block boundaries preserved as
 * newlines. cheerio's .text() concatenates adjacent <p>/<h4> runs with no
 * separator, so "File No. PS26-25956</p><p>Resolution…" comes out glued as
 * "PS26-25956Resolution" — which then poisons file-number extraction and
 * every downstream cleaner. Blank-line runs collapse to a single "\n".
 * @param {Object} $el - cheerio selection
 * @returns {string}
 */
function blockText($el) {
  if (!$el || $el.length === 0) return '';
  const $clone = $el.clone();
  $clone.find('br').replaceWith('\n');
  $clone.find('p, div, h1, h2, h3, h4, h5, h6, li, tr').append('\n');
  return $clone.text().replace(/\r/g, '').replace(/[ \t]*\n[ \t\n]*/g, '\n').trim();
}

/**
 * Convert DownloadFile URLs to DownloadFileBytes for direct PDF access
 * @param {string} downloadFileUrl - Original download URL
 * @returns {string} - Direct PDF URL
 */
function convertToDirectPDFUrl(downloadFileUrl) {
  if (!downloadFileUrl) return downloadFileUrl;
  if (downloadFileUrl.includes('DownloadFile') && !downloadFileUrl.includes('DownloadFileBytes')) {
    return downloadFileUrl.replace('DownloadFile', 'DownloadFileBytes');
  }
  return downloadFileUrl;
}

/**
 * Extract meeting date from HTML content
 * @param {string} html - HTML content to parse
 * @returns {string} - Extracted date string or empty string
 */
function extractMeetingDate(html) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  
  // Try common selectors first
  const selectors = ['#lblMeetingDate', '.meeting-date', '[id*="date"]', '[class*="date"]'];
  for (const selector of selectors) {
    const text = $(selector).first().text().trim();
    if (text && text.length > 5) return text;
  }

  // Try title tag
  const titleDate = $('title').text().match(/(\d{1,2}\/\d{1,2}\/\d{4}|\d{4}-\d{2}-\d{2}|[A-Za-z]+ \d{1,2}, \d{4})/);
  if (titleDate) return titleDate[1];

  // Search headers and spans for date patterns
  let found = '';
  $('h1, span').each((_, el) => {
    if (found) return;
    const text = $(el).text().trim();
    const match = text.match(/(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})/i);
    if (match) {
      found = match[1];
      return false;
    }
    const numeric = text.match(/(\d{1,2}\/\d{1,2}\/\d{4})/);
    if (numeric) {
      found = numeric[1];
      return false;
    }
  });
  if (found) return found;

  // Try day pattern in raw HTML
  const dayPattern = html.match(/(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})/i);
  if (dayPattern) {
    return dayPattern[1];
  }

  // Try month pattern
  const monthPattern = html.match(/([A-Za-z]+\s+\d{1,2},\s+\d{4})/);
  if (monthPattern) {
    return monthPattern[1];
  }

  return '';
}

/**
 * Extract the clerk's name for the meeting from the OnBase meeting page
 * <title>, e.g. "CRA Special Call - August 27, 2026 - 8/27/2026 10:00:00 AM
 * - OnBase Agenda Online" → "CRA Special Call". This is the only place the
 * clerk's own label survives (the list page collapses it to a type enum),
 * and it is present on historical meetings too, which the list page is not.
 * Older pages titled just "View Meeting" carry no name → ''.
 * @param {string} html - Meeting page HTML
 * @returns {string} - Clerk's meeting name or empty string
 */
function extractMeetingName(html) {
  const match = String(html || '').match(/<title>([^<]*)<\/title>/i);
  if (!match) return '';
  const title = match[1].replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();
  const name = title.split(' - ')[0].trim();
  if (!name || /^(view meeting|error)$/i.test(name) || /onbase agenda online/i.test(name)) {
    return '';
  }
  return name;
}

/**
 * Extract the meeting start time from the meeting page <title>, which OnBase
 * formats as "<name> - <long date> - M/D/YYYY h:mm:ss AM - OnBase Agenda Online".
 * The agenda date alone cannot tell two same-day sessions apart (two budget
 * workshops on 2025-08-11); the time can.
 * @param {string} html - Meeting page HTML
 * @returns {string} - 24-hour "HH:MM", or '' when the title carries no time
 */
function extractMeetingTime(html) {
  const match = String(html || '').match(/<title>([^<]*)<\/title>/i);
  if (!match) return '';
  const time = match[1].match(/\b(\d{1,2}):(\d{2})(?::\d{2})?\s*([AP])\.?M\.?\b/i);
  if (!time) return '';
  let hours = parseInt(time[1], 10) % 12;
  if (time[3].toUpperCase() === 'P') hours += 12;
  return `${String(hours).padStart(2, '0')}:${time[2]}`;
}

/**
 * Parse loadAgendaItem function from JavaScript source
 * @param {string} source - JavaScript source code
 * @returns {Object|null} - Parsed configuration or null
 */
function parseLoadAgendaFromSource(source) {
  if (!source || !source.includes('loadAgendaItem')) {
    return null;
  }

  const nameVariants = ['function loadAgendaItem', 'loadAgendaItem = function'];
  let fnSource = null;

  for (const variant of nameVariants) {
    const start = source.indexOf(variant);
    if (start === -1) {
      continue;
    }

    const braceStart = source.indexOf('{', start);
    if (braceStart === -1) {
      continue;
    }

    let depth = 0;
    for (let i = braceStart; i < source.length; i++) {
      const char = source[i];
      if (char === '{') {
        depth += 1;
      } else if (char === '}') {
        depth -= 1;
        if (depth === 0) {
          fnSource = source.slice(start, i + 1);
          break;
        }
      }
    }

    if (fnSource) {
      break;
    }
  }

  if (!fnSource) {
    return null;
  }

  const ajaxUrlMatch = fnSource.match(/url\s*:\s*['"]([^'"]+)['"]/i);
  const templateUrlMatch = fnSource.match(/var\s+url\s*=\s*['"]([^'"]+)['"]/i);
  const dataMatch = fnSource.match(/data\s*:\s*\{([\s\S]*?)\}/i);
  const meetingVarMatch = source.match(/var\s+meetingId\s*=\s*(\d+)/i);

  return {
    url: ajaxUrlMatch ? ajaxUrlMatch[1] : null,
    templateUrl: templateUrlMatch ? templateUrlMatch[1] : null,
    method: ajaxUrlMatch ? (fnSource.match(/type\s*:\s*['"]([^'"]+)['"]/i)?.[1].toUpperCase() || 'GET') : 'GET',
    meetingVar: meetingVarMatch ? meetingVarMatch[1] : null,
    rawDataSection: dataMatch ? dataMatch[1] : null,
    rawScript: fnSource
  };
}

/**
 * Extract loadAgendaItem configuration from HTML and external scripts
 * @param {Object} client - Axios client instance
 * @param {string} html - HTML content
 * @returns {Promise<Object|null>} - Configuration object or null
 */
async function extractLoadAgendaConfig(client, html) {
  const cheerio = require('cheerio');
  
  // Try parsing from inline scripts first
  const directConfig = parseLoadAgendaFromSource(html);
  if (directConfig && directConfig.url) {
    return directConfig;
  }
  if (directConfig && directConfig.templateUrl) {
    return directConfig;
  }

  // Parse external script sources
  const $ = cheerio.load(html);
  const scriptSources = [];
  $('script[src]').each((_, el) => {
    const src = $(el).attr('src');
    if (src) {
      scriptSources.push(absoluteUrl(src));
    }
  });

  // Fetch and check external scripts
  for (const src of scriptSources) {
    try {
      const res = await client.get(src, { timeout: 15000 });
      const config = parseLoadAgendaFromSource(res.data);
      if (config && (config.url || config.templateUrl)) {
        return config;
      }
    } catch (err) {
      console.warn(`Warning: unable to fetch script ${src}: ${err.message}`);
    }
  }

  return null;
}

/**
 * Parse agenda table from HTML
 * @param {string} html - Agenda HTML content
 * @param {Function} extractFileNumber - File number extraction function
 * @returns {Array} - Array of agenda items
 */
function parseAgendaTable(html, extractFileNumber) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const agendaItems = [];

  // Select tables structurally: two-column rows containing a loadAgendaItem link
  // with a numbered first cell (e.g. "1."). Avoids brittle CSS value matching.
  $('table').each((_, table) => {
    const $table = $(table);
    const $firstRow = $table.find('tbody > tr').first();
    const $cells = $firstRow.find('td');

    if ($cells.length < 2) return;

    const numberText = $cells.eq(0).text().trim();
    const numberMatch = numberText.match(/^(\d+)\./);
    if (!numberMatch) return;

    const contentCell = $cells.eq(1);

    const link = contentCell.find('a').filter((_, el) => {
      const href = $(el).attr('href') || '';
      return href.includes('loadAgendaItem');
    }).first();

    if (link.length === 0) return;

    const contentText = blockText(contentCell);
    let agendaItemId = null;
    let hrefId = null;

    const href = link.attr('href') || '';
    const loadCall = href.match(/loadAgendaItem\((\d+)/);
    if (loadCall) {
      agendaItemId = loadCall[1];
    }
    hrefId = link.attr('id');

    agendaItems.push({
      number: parseInt(numberMatch[1], 10),
      agendaItemId,
      rawText: contentText,
      linkId: hrefId,
      extractedFileNumber: extractFileNumber(contentText)
    });
  });

  return agendaItems;
}

/**
 * Parse supporting documents from HTML
 * @param {string} html - HTML content
 * @returns {Array} - Array of document objects
 */
function parseSupportingDocuments(html) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const docs = [];
  
  $('a[href*="DownloadFile"]').each((_, link) => {
    const $link = $(link);
    const text = ($link.text() || '').trim();
    const title = ($link.attr('title') || '').trim();
    const href = absoluteUrl(convertToDirectPDFUrl($link.attr('href')));
    
    docs.push({
      text,
      title,
      url: href,
      originalHref: $link.attr('href')
    });
  });
  
  return docs;
}

/**
 * Parse main-agenda section headers and map item numbers to their section.
 * OnBase renders section headers as loadAgendaItem(id, true) links — the
 * second argument marks a section row (items use false). Numbered item
 * tables follow their section header in document order.
 * @param {string} html - Agenda HTML
 * @returns {Map<number, string>} Map of item number to raw section header text
 */
function parseAgendaSections(html) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const sectionMap = new Map();

  let currentSection = null;

  $('a[href*="loadAgendaItem"], td').each((_, el) => {
    const $el = $(el);

    if (el.tagName === 'a') {
      const href = $el.attr('href') || '';
      if (!/loadAgendaItem\(\d+\s*,\s*true/.test(href)) return;
      const text = $el.text().replace(/\s+/g, ' ').trim();
      if (text) currentSection = text;
      return;
    }

    // Only the first cell of a row carries the item number ("N.").
    if ($el.index() !== 0 || !currentSection) return;
    const numberMatch = $el.text().trim().match(/^(\d+)\./);
    if (numberMatch) {
      const num = parseInt(numberMatch[1], 10);
      if (!sectionMap.has(num)) sectionMap.set(num, currentSection);
    }
  });

  return sectionMap;
}

/**
 * Parse addendum section headers and map item numbers to their section.
 * Addendum agendas contain 4 named sections separated by bold/underlined <p> headers.
 * @param {string} html - Agenda HTML
 * @returns {Map<number, string>} Map of item number to section key
 */
const ADDENDUM_SECTION_KEYS = [
  { match: 'OFF-THE-AGENDA ITEMS/NEW BUSINESS', key: 'walkons' },
  { match: 'ITEMS REMOVED FROM COMMITTEE REPORTS', key: 'removedFromConsent' },
  { match: 'CONTINUANCE OR REMOVAL OF ITEMS', key: 'continuances' },
  { match: 'OTHER CHANGES TO THE MEETING OR AGENDA', key: 'otherChanges' },
];

function parseAddendumSections(html) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const sectionMap = new Map();

  const SECTION_KEYS = ADDENDUM_SECTION_KEYS;

  let currentSection = null;

  // Iterate all <p> and <table> elements in document order.
  // Section headers are <p> elements with underlined spans; item tables follow them.
  $('p, table').each((_, el) => {
    const $el = $(el);

    if (el.tagName === 'p') {
      // Only consider underlined paragraphs as potential section headers
      const hasUnderline = $el.find('span[style*="text-decoration:underline"]').length > 0;
      if (!hasUnderline) return;

      const text = $el.text().replace(/\s+/g, ' ').trim().toUpperCase();
      for (const { match, key } of SECTION_KEYS) {
        if (text.includes(match)) {
          currentSection = key;
          return;
        }
      }
    } else if (el.tagName === 'table' && currentSection) {
      // Find the first row to check if it is a numbered agenda item
      const $firstRow = $el.find('tr').first();
      const $cells = $firstRow.find('td');
      if ($cells.length < 2) return;

      const numberText = $cells.eq(0).text().trim();
      const numberMatch = numberText.match(/^(\d+)\./);
      if (numberMatch) {
        sectionMap.set(parseInt(numberMatch[1], 10), currentSection);
      }
    }
  });

  return sectionMap;
}

/**
 * Fallback parser for static addendum documents (Word-converted HTML with no
 * loadAgendaItem links). Some addenda — e.g. CRA addenda — are published as
 * plain documents where items sit in two-column tables: a numbered first cell
 * ("4.") for existing agenda items, or a "Walk-on:" label for new business.
 * Any other table under the walk-ons heading is new business too. Returns the
 * same item shape as parseAgendaTable, with addendumSection already assigned
 * from the surrounding section headers and agendaItemId null unless linked.
 * @param {string} html - Agenda HTML
 * @param {Function} extractFileNumber - File number extraction function
 * @returns {Array} - Array of agenda item objects
 */
function parseStaticAddendumItems(html, extractFileNumber) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const items = [];

  let currentSection = null;

  $('p, table').each((_, el) => {
    const $el = $(el);

    if (el.tagName === 'p') {
      // Section headers are top-level underlined paragraphs; skip paragraphs
      // nested inside item tables (e.g. the "Walk-on:" cell label).
      if ($el.parents('table').length > 0) return;
      const hasUnderline = $el.find('span[style*="text-decoration:underline"]').length > 0;
      if (!hasUnderline) return;

      const text = $el.text().replace(/\s+/g, ' ').trim().toUpperCase();
      for (const { match, key } of ADDENDUM_SECTION_KEYS) {
        if (text.includes(match)) {
          currentSection = key;
          return;
        }
      }
      return;
    }

    // Item tables: two columns, label cell + content cell
    const $firstRow = $el.find('tr').first();
    const $cells = $firstRow.find('td');
    if ($cells.length < 2) return;

    const label = $cells.eq(0).text().trim();
    const contentText = blockText($cells.eq(1));
    if (!contentText) return;

    const numberMatch = label.match(/^(\d+)\./);
    const isWalkon = /^walk[-\s]?ons?\b/i.test(label);
    // Under the walk-ons heading the label is optional: the cell can be blank
    // or say something else ("Unfinished Business").
    const isUnlabelled = currentSection === 'walkons' && $el.parents('table').length === 0;
    if (!numberMatch && !isWalkon && !isUnlabelled) return;
    const itemLink = ($cells.eq(1).find('a[href*="loadAgendaItem"]').attr('href') || '').match(/loadAgendaItem\((\d+)/);

    items.push({
      number: numberMatch ? parseInt(numberMatch[1], 10) : null,
      agendaItemId: itemLink ? itemLink[1] : null,
      rawText: contentText,
      linkId: null,
      extractedFileNumber: extractFileNumber ? extractFileNumber(contentText) : null,
      addendumSection: isWalkon ? 'walkons' : currentSection
    });
  });

  return items;
}

/**
 * Add an addendum's walk-ons to the items read from its links. They have no
 * number, and often no link, so neither parseAgendaTable nor addSkippedItems
 * sees them (OnBase 2558, 2758, 2823, 2984, 3013).
 * @param {string} html - Agenda HTML
 * @param {Array} agendaItems - Items found so far
 * @param {Function} extractFileNumber - File number extraction function
 * @returns {Array} - The items, walk-ons last
 */
function addWalkOnItems(html, agendaItems, extractFileNumber) {
  const walkOns = parseStaticAddendumItems(html, extractFileNumber).filter((item) => item.number === null);
  return walkOns.length ? [...agendaItems, ...walkOns] : agendaItems;
}

/**
 * First meeting whose OnBase agenda links each item to its own page (and so to
 * its documents). Agendas before it came over from the City's earlier system
 * as one static page: numbers, file numbers and descriptions, no links.
 */
const ITEM_LINKS_SINCE = '2023-11-16';

/**
 * True for an agenda from before the City's switch to item links.
 * Decided by date, not by "no links found", so a current agenda that comes
 * back broken is never read as an old one.
 * @param {string} meetingDate - Date as scraped ("9/7/2023", "September 7, 2023")
 * @returns {boolean}
 */
function isPreSwitchAgenda(meetingDate) {
  const iso = toIsoDate(meetingDate);
  return iso !== null && iso < ITEM_LINKS_SINCE;
}

/** "9/7/2023" or "September 7, 2023" as YYYY-MM-DD; null when unreadable. */
function toIsoDate(text) {
  const d = new Date(text || '');
  if (isNaN(d.getTime())) return null;
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()]
    .map((n) => String(n).padStart(2, '0')).join('-');
}

const MONTH_DAY_YEAR = String.raw`(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}\s*,\s*\d{4}`;

/**
 * Every date in the meeting page's <title>: the one in the clerk's name for
 * the meeting and OnBase's own. They can differ ("April 4, 2024 - 4/3/2024").
 * @param {string} html - Meeting page HTML
 * @returns {string[]} YYYY-MM-DD
 */
function titleDates(html) {
  const title = (String(html || '').match(/<title>([^<]*)<\/title>/i) || [])[1] || '';
  const found = title.match(new RegExp(`${MONTH_DAY_YEAR}|\\d{1,2}/\\d{1,2}/\\d{4}`, 'gi')) || [];
  return found.map(toIsoDate).filter(Boolean);
}

/**
 * The date a main agenda prints in its header, when it is none of its
 * meeting's dates. The City posted the Aug. 3, 2023 draft under the July 27
 * meeting; taking its items would file them on the wrong day.
 * Headers read "DATE: 08/03/2023" before Nov. 16, 2023 and "Thursday,
 * October 3, 2024" since. Not for addenda, whose dates are typed by hand (the
 * Nov. 5, 2026 one says 2025).
 * @param {string} html - Agenda HTML
 * @param {string[]} meetingDates - The meeting's dates, YYYY-MM-DD
 * @returns {string|null} - YYYY-MM-DD of the other meeting, or null
 */
function wrongAgendaDate(html, meetingDates) {
  const cheerio = require('cheerio');
  const text = cheerio.load(html)('body').text().replace(/\s+/g, ' ');
  // The header's lines run together ("AGENDADATE: 08/03/2023"), so no \b.
  const printed = text.match(new RegExp(
    `(?:DATE:|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,)\\s*(\\d{1,2}/\\d{1,2}/\\d{4}|${MONTH_DAY_YEAR})`, 'i'));
  const iso = printed && toIsoDate(printed[1]);
  return iso && meetingDates.length > 0 && !meetingDates.includes(iso) ? iso : null;
}

/**
 * Add the items parseAgendaTable misses. Now and then the clerk lists one
 * without a link (OnBase 161, item 3), after a blank cell (2618, item 1) or in
 * a table shared with other rows (2618, item 2). Only numbers missing from the
 * parsed list are taken. Checked on 2026-12-22 against all 228 agendas since
 * Nov. 16, 2023: every row this adds is an item.
 * @param {string} html - Agenda HTML
 * @param {Array} agendaItems - What parseAgendaTable found
 * @param {Function} extractFileNumber - File number extraction function
 * @returns {Array} - All items, in number order
 */
function addSkippedItems(html, agendaItems, extractFileNumber) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const seen = new Set(agendaItems.map((item) => item.number));
  const skipped = [];

  $('tr').each((_, row) => {
    // A table inside an item's own text is part of that item.
    if ($(row).parents('td').length > 0) return;
    const cells = $(row).children('td').toArray().filter((td) => $(td).text().trim());
    if (cells.length < 2) return;
    const number = $(cells[0]).text().trim().match(/^(\d+)\.$/);
    if (!number || seen.has(Number(number[1]))) return;

    const $content = $(cells[1]);
    const $link = $content.find('a[href*="loadAgendaItem"]').first();
    const id = ($link.attr('href') || '').match(/loadAgendaItem\((\d+)/);
    const rawText = blockText($content);
    seen.add(Number(number[1]));
    skipped.push({
      number: Number(number[1]),
      agendaItemId: id ? id[1] : null,
      rawText,
      linkId: $link.attr('id') || null,
      extractedFileNumber: extractFileNumber(rawText)
    });
  });

  return skipped.length ? [...agendaItems, ...skipped].sort((a, b) => a.number - b.number) : agendaItems;
}

/**
 * Whether the clerk headed the agenda CANCELLED. The word sits in a plain
 * block above "WORKSHOP FINAL AGENDA", run together with the lines around it.
 * Every agenda also mentions cancelled sessions in its notes, so only the
 * heading counts.
 * @param {string} html - Agenda HTML
 * @returns {boolean}
 */
function isCancelledAgenda(html) {
  const cheerio = require('cheerio');
  const text = cheerio.load(html)('body').text().replace(/\s+/g, ' ');
  return /^.{0,200}CANCELL?ED.{0,40}AGENDA/.test(text);
}

/**
 * FINAL or DRAFT for a pre-switch agenda. The label sits in a plain block
 * there, not the <h1> current agendas use. Null when the page has neither
 * (a CRA retreat notice).
 * @param {string} html - Agenda HTML
 * @returns {string|null}
 */
function extractPreSwitchAgendaType(html) {
  const cheerio = require('cheerio');
  const match = cheerio.load(html)('body').text().replace(/\s+/g, '').match(/(FINAL|DRAFT)AGENDA/i);
  return match ? match[1].toUpperCase() : null;
}

/**
 * Parse a pre-switch agenda. Each item is a table row with its number in one
 * cell and its text in the next; now and then the row starts with a blank
 * cell, or shares a table with another item. One-cell rows are headings.
 * The clerk's lettered numbers ("2a.") are kept as strings.
 * @param {string} html - Agenda HTML
 * @param {Function} extractFileNumber - File number extraction function
 * @returns {Array} - Same shape as parseAgendaTable, plus `section`
 */
function parsePreSwitchAgendaItems(html, extractFileNumber) {
  const cheerio = require('cheerio');
  const $ = cheerio.load(html);
  const items = [];
  let section = null;

  $('tr').each((_, row) => {
    const $row = $(row);
    // A table inside an item's own text is part of that item.
    if ($row.parents('td').length > 0) return;

    const cells = $row.children('td').toArray().map((td) => blockText($(td))).filter(Boolean);
    if (cells.length === 0) return;

    if (cells.length === 1) {
      const heading = cells[0].split('\n')[0].trim();
      // "… continued" only repeats the outer heading after a page break, and
      // longer one-cell rows are notices to the public.
      if (!/\bcontinued\b/i.test(heading) && heading.length <= 160) section = heading;
      return;
    }

    const number = cells[0].match(/^(\d+)\s*([a-z])?\.$/i);
    if (!number) return;

    const rawText = cells.slice(1).join('\n');
    items.push({
      number: number[2] ? `${number[1]}${number[2].toLowerCase()}` : parseInt(number[1], 10),
      agendaItemId: null,
      rawText,
      linkId: null,
      extractedFileNumber: extractFileNumber(rawText),
      section
    });
  });

  return items;
}

module.exports = {
  BASE_URL,
  ONBASE_PATH,
  AGENDA_BASE,
  absoluteUrl,
  blockText,
  convertToDirectPDFUrl,
  extractMeetingDate,
  extractMeetingName,
  extractMeetingTime,
  parseLoadAgendaFromSource,
  extractLoadAgendaConfig,
  parseAgendaTable,
  addSkippedItems,
  parseAgendaSections,
  parseAddendumSections,
  parseStaticAddendumItems,
  addWalkOnItems,
  ITEM_LINKS_SINCE,
  isPreSwitchAgenda,
  titleDates,
  wrongAgendaDate,
  isCancelledAgenda,
  extractPreSwitchAgendaType,
  parsePreSwitchAgendaItems,
  parseSupportingDocuments
};

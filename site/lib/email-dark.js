// email-dark.js — the emails' dark palette ("Ink night") and the pieces that
// apply it.
//
// Emails are styled inline in the light palette. tagDark() reads each inline
// colour and tags the element with a class saying what the colour is for
// (dm-ink, dm-band, …); darkHead() adds a stylesheet that repaints those
// classes when the reader's mail app is in dark mode. Apple Mail and Outlook
// for Mac read the prefers-color-scheme block; Outlook.com and the Outlook
// apps read the [data-ogsc]/[data-ogsb] block. The Gmail apps ignore both and
// repaint the light design themselves, which is why the light logo sits on
// an opaque paper tile instead of transparency.
//
// The tampamonitor.com newsletter builder carries the same module; change
// both together so the alert and the newsletter stay one design.

// Light value → class, by what the colour paints.
const TEXT = {
  '#314A59': 'dm-ink',
  '#1D636B': 'dm-brand',
  '#8A8A82': 'dm-muted',
  '#566B78': 'dm-muted',
  '#4F6472': 'dm-muted',
};
const BACKGROUND = {
  '#F1F1E6': 'dm-soft',   // the base tint (zebra rows); on <body> it is dm-outer
  '#F8F8F2': 'dm-page',
  '#FFFFFF': 'dm-card',
  '#E0E6DC': 'dm-band',
  '#F0EBD8': 'dm-series',
  '#314A59': 'dm-chrome', // ink used as a fill: buttons, table headers
};
const BORDER = {
  '#314A59': 'dm-rule',   // the masthead's ink rule
  '#8A8A82': 'dm-line-strong',
  '#566B78': 'dm-line-strong',
  '#DDDACB': 'dm-line',
  '#D9D9D0': 'dm-line',
  '#ECD5A7': 'dm-series-line',
};
const GOLD = '#E6B45E'; // gold fills keep their dark text in both modes

// Ink night, from the palette sheet approved 2026-12-10. Every text pair
// clears WCAG AA (4.5:1).
export const DARK = {
  outer: '#0D151B',
  page: '#142029',
  soft: '#18252E',
  card: '#20303B',
  band: '#14282F',
  series: '#2D322F',
  ink: '#ECEBE0',
  muted: '#A9B6BE',
  brand: '#6DB9BF',
  line: '#374146',
  lineStrong: '#555D60',
  seriesLine: '#5E543C',
};

const BACKGROUND_RULES = {
  'dm-outer': DARK.outer,
  'dm-page': DARK.page,
  'dm-soft': DARK.soft,
  'dm-card': DARK.card,
  'dm-band': DARK.band,
  'dm-series': DARK.series,
  'dm-chrome': DARK.outer,
};
const TEXT_RULES = {
  'dm-ink': DARK.ink,
  'dm-brand': DARK.brand,
  'dm-muted': DARK.muted,
};
const BORDER_RULES = {
  'dm-rule': DARK.ink,
  'dm-line': DARK.line,
  'dm-line-strong': DARK.lineStrong,
  'dm-series-line': DARK.seriesLine,
};

// [class, declaration, isBackground]. Outlook flags what it repainted with
// data-ogsb (backgrounds) and data-ogsc (everything else).
const RULES = [
  ...Object.entries(BACKGROUND_RULES).map(([c, v]) => [c, `background-color:${v} !important;`, true]),
  ...Object.entries(TEXT_RULES).map(([c, v]) => [c, `color:${v} !important;`, false]),
  ...Object.entries(BORDER_RULES).map(([c, v]) => [c, `border-color:${v} !important;`, false]),
  ['dm-btn', `border:1px solid ${DARK.lineStrong} !important;`, false],
  ['dm-logo-light', 'display:none !important;', false],
  ['dm-logo-dark', 'display:block !important; max-height:none !important; overflow:visible !important;', false],
];

/** The <head> lines that opt in to dark mode and carry the dark palette. */
export function darkHead() {
  const media = RULES.map(([c, d]) => `.${c} { ${d} }`).join('\n      ');
  const outlook = RULES.map(([c, d, bg]) => `${bg ? '[data-ogsb]' : '[data-ogsc]'} .${c} { ${d} }`).join('\n    ');
  // Outlook's attribute selectors get their own block: Gmail drops a whole
  // <style> block over a selector it doesn't support.
  return `<meta name="color-scheme" content="light dark">
  <meta name="supported-color-schemes" content="light dark">
  <style>
    :root { color-scheme: light dark; supported-color-schemes: light dark; }
    @media (prefers-color-scheme: dark) {
      ${media}
    }
  </style>
  <style>
    ${outlook}
  </style>`;
}

/**
 * The masthead mark: the light logo, plus the dark one hidden until the dark
 * stylesheet swaps them. Outlook's Word engine never sees the dark copy.
 */
export function logoHtml({ href, lightSrc, darkSrc, width = 44, height = 54 }) {
  const img = (src) => `<img src="${src}" alt="" width="${width}" height="${height}" style="display:block; border:0;">`;
  return `<a href="${href}" class="dm-logo-light" style="display:block;">${img(lightSrc)}</a><!--[if !mso]><!--><div class="dm-logo-dark" style="display:none; max-height:0; overflow:hidden; mso-hide:all;"><a href="${href}" style="display:block;">${img(darkSrc)}</a></div><!--<![endif]-->`;
}

function hexOf(value) {
  const m = value.match(/#([0-9a-f]{6}|[0-9a-f]{3})\b/i);
  if (!m) return null;
  const h = m[1].length === 3 ? m[1].replace(/./g, (c) => c + c) : m[1];
  return `#${h.toUpperCase()}`;
}

/** The dark classes for one element, from its tag name and inline style. */
export function darkClasses(tag, style) {
  const found = { text: null, background: null, border: [] };
  for (const decl of style.split(';')) {
    const i = decl.indexOf(':');
    if (i < 0) continue;
    const prop = decl.slice(0, i).trim().toLowerCase();
    const hex = hexOf(decl.slice(i + 1));
    if (!hex) continue;
    if (prop === 'color') found.text = hex;
    else if (prop === 'background-color' || prop === 'background') found.background = hex;
    else if (prop.startsWith('border') && BORDER[hex]) found.border.push(BORDER[hex]);
  }
  const classes = [];
  if (found.background) {
    if (tag === 'body' && found.background === '#F1F1E6') classes.push('dm-outer');
    else if (BACKGROUND[found.background]) classes.push(BACKGROUND[found.background]);
    if (tag === 'a' && found.background === '#314A59') classes.push('dm-btn');
  }
  if (found.text && TEXT[found.text] && found.background !== GOLD) classes.push(TEXT[found.text]);
  classes.push(...found.border);
  return classes;
}

/** Tag every inline-styled element whose colours the dark palette repaints. */
export function tagDark(html) {
  return html.replace(/<([a-zA-Z][a-zA-Z0-9]*)(\s[^<>]*?)?>/g, (whole, tag, attrs = '') => {
    const style = attrs.match(/\sstyle="([^"]*)"/);
    if (!style) return whole;
    const add = darkClasses(tag.toLowerCase(), style[1]);
    if (!add.length) return whole;
    const existing = attrs.match(/\sclass="([^"]*)"/);
    if (existing) {
      const merged = [...new Set([...existing[1].split(/\s+/).filter(Boolean), ...add])].join(' ');
      return `<${tag}${attrs.replace(existing[0], ` class="${merged}"`)}>`;
    }
    return `<${tag} class="${add.join(' ')}"${attrs}>`;
  });
}

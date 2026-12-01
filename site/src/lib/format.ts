/**
 * Small formatting helpers shared by the term-aware pages.
 *
 * Pure and dependency-free, so the site's test suite can import them directly.
 * Everything is deterministic across build machines: dates are formatted in UTC
 * from the ISO string, never from a local clock.
 */
export type Lang = 'sv' | 'en';

const LOCALE: Record<Lang, string> = { sv: 'sv-SE', en: 'en-GB' };

/** 2568 → "2 568" (sv) / "2,568" (en). */
export const nfmt = (lang: Lang, n: number): string => n.toLocaleString(LOCALE[lang]);

/** 0.254 → "25 %" (sv) / "25%" (en). */
export const pct = (lang: Lang, v: number | null | undefined, digits = 0): string =>
  v == null ? '–' : `${(v * 100).toFixed(digits)}${lang === 'sv' ? ' %' : '%'}`;

/** "2026-11-30" → "30 november 2026" / "30 November 2026". */
export function dateLong(lang: Lang, iso: string): string {
  return new Intl.DateTimeFormat(LOCALE[lang], {
    day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
  }).format(new Date(`${iso}T00:00:00Z`));
}

/** "2026-08-13" → "13 aug. 2026" / "13 Aug 2026" — for dense lists. */
export function dateShort(lang: Lang, iso: string): string {
  return new Intl.DateTimeFormat(LOCALE[lang], {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  }).format(new Date(`${iso}T00:00:00Z`));
}

/** "2023-11" → "november 2023". */
export function monthLong(lang: Lang, ym: string): string {
  return new Intl.DateTimeFormat(LOCALE[lang], { month: 'long', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${ym}-01T00:00:00Z`));
}

/** ["M","KD","L"] → "M, KD och L" / "M, KD and L". */
export function joinList(lang: Lang, items: string[]): string {
  if (items.length <= 1) return items.join('');
  const and = lang === 'sv' ? 'och' : 'and';
  return `${items.slice(0, -1).join(', ')} ${and} ${items[items.length - 1]}`;
}

const NOUNS = {
  vote: { sv: ['votering', 'voteringar'], en: ['vote', 'votes'] },
  decision: { sv: ['beslut', 'beslut'], en: ['decision', 'decisions'] },
  seat: { sv: ['mandat', 'mandat'], en: ['seat', 'seats'] },
  party: { sv: ['parti', 'partier'], en: ['party', 'parties'] },
  // the documents a committee report treats
  prop: { sv: ['proposition', 'propositioner'], en: ['government bill', 'government bills'] },
  skr: { sv: ['skrivelse från regeringen', 'skrivelser från regeringen'], en: ['government report', 'government reports'] },
  mot: { sv: ['motion', 'motioner'], en: ['motion', 'motions'] },
  frsrdg: { sv: ['framställning', 'framställningar'], en: ['submission from a Riksdag body', 'submissions from Riksdag bodies'] },
} as const;

/** "1 votering" / "12 voteringar" / "1 vote" / "12 votes", with the number
 *  grouped for the locale. */
export function count(lang: Lang, n: number, noun: keyof typeof NOUNS): string {
  const [one, many] = NOUNS[noun][lang];
  return `${nfmt(lang, n)} ${n === 1 ? one : many}`;
}

/** Signed difference for a seat count: +6 / −11 / ±0. A real minus sign, not a
 *  hyphen: the two are different widths and the column is tabular. */
export const signed = (n: number): string => (n > 0 ? `+${n}` : n < 0 ? `−${Math.abs(n)}` : '±0');

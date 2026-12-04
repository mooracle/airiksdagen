/**
 * Parliamentary terms, as the site knows them.
 *
 * Everything here is read off `src/data/terms.json`, which `aidag export-site`
 * writes from the pipeline's registry (`pipeline/aidag/terms.py`). Nothing about
 * a term is written into a page: not the years, not who governed, not which
 * manifesto a citation points at. A second term is a row in that file.
 *
 * Two rules the rest of the site leans on:
 *
 *  - A vote belongs to a term by its RIKSMÖTE (`termOfRm`), never by its date.
 *  - A party's role is read off the government in office on the DAY of the vote
 *    (`roleAt`), never off the term. A term opens under the outgoing government
 *    as caretaker, and one static role per term would call S the opposition on
 *    17 October 2022, the day before it stopped governing.
 *
 * Nothing is pooled across terms anywhere on the site. This module is why that
 * is cheap to keep true: every aggregate loader takes a term id.
 */
import fs from 'node:fs';
import path from 'node:path';

export type Role = 'government' | 'support' | 'opposition';

export interface Government {
  name: string;
  pm: string;
  pm_party: string;
  coalition: string[];
  support: string[];
  agreement: string | null;
  /** date of the prime-minister vote; the outgoing government sits until `start` */
  elected: string | null;
  pm_vote: { votering: string; ja: number; nej: number; avstar: number; franvarande: number } | null;
  /** the day it took office */
  start: string;
  /** the day the prime minister asked to be dismissed; caretaker from then on */
  caretaker_from: string | null;
  /** `start` is the announced schedule and had not happened at export time */
  start_planned?: boolean;
}

export interface Term {
  id: string;
  election: string;
  riksmoten: string[];
  /** seats won at the election */
  seats: Record<string, number>;
  manifesto_year: number;
  run_id: string | null;
  /** the language model that reads this term's votes against the plans — one
   *  model per term, a pinned id; null until the term has a run */
  model: string | null;
  effort: string | null;
  status: 'closed' | 'open';
  /** for an open term: the day its facts were last checked */
  as_of: string | null;
  sources: string[];
}

interface Registry {
  default: string;
  current: string;
  chamber_seats: number;
  terms: Term[];
  governments: Government[];
}

let registry: Registry | null = null;
function reg(): Registry {
  if (!registry) {
    const p = path.join(process.cwd(), 'src', 'data', 'terms.json');
    registry = JSON.parse(fs.readFileSync(p, 'utf-8')) as Registry;
  }
  return registry;
}

/** Oldest first, as registered. */
export const listTerms = (): Term[] => reg().terms;
/** Newest first — the order a reader meets them in. */
export const listTermsNewestFirst = (): Term[] => [...reg().terms].reverse();
export const chamberSeats = (): number => reg().chamber_seats;
export const majority = (): number => Math.floor(reg().chamber_seats / 2) + 1;

export function getTerm(id: string): Term {
  const t = reg().terms.find((x) => x.id === id);
  if (!t) throw new Error(`unknown term ${id}`);
  return t;
}

/** The term the term-less URLs resolve to. */
export const defaultTerm = (): Term => getTerm(reg().default);
/** The sitting Riksdag. */
export const currentTerm = (): Term => getTerm(reg().current);

export function termOfRm(rm: string): Term {
  const t = reg().terms.find((x) => x.riksmoten.includes(rm));
  // Loud, not a fallback: a vote that lands in no term silently leaves every
  // per-term list and aggregate on the site.
  if (!t) throw new Error(`riksmöte ${rm} belongs to no registered term`);
  return t;
}

/** "2022-2026" → "2022–2026". The id uses a hyphen because it is a URL segment;
 *  the label is a range and takes an en dash. */
export const termLabel = (id: string): string => id.replace('-', '–');

export const previousTerm = (t: Term): Term | null => {
  const all = reg().terms;
  const i = all.findIndex((x) => x.id === t.id);
  return i > 0 ? all[i - 1] : null;
};

/** [first day, day after the last) of a term: election to next election. An
 *  open term has no end yet. */
function windowOf(t: Term): { from: string; to: string | null } {
  const all = reg().terms;
  const next = all[all.findIndex((x) => x.id === t.id) + 1];
  return { from: t.election, to: next?.election ?? null };
}

export function governmentAt(datum: string): Government {
  const inOffice = reg().governments.filter((g) => g.start <= datum);
  if (!inOffice.length) throw new Error(`no government registered on ${datum}`);
  return inOffice[inOffice.length - 1];
}

export function isCaretaker(datum: string): boolean {
  const g = governmentAt(datum);
  return g.caretaker_from !== null && datum >= g.caretaker_from;
}

export function roleAt(party: string, datum: string): Role {
  const g = governmentAt(datum);
  if (g.coalition.includes(party)) return 'government';
  if (g.support.includes(party)) return 'support';
  return 'opposition';
}

export interface GovernmentSpan {
  government: Government;
  /** clipped to the term */
  from: string;
  /** exclusive; null while it is still the last one */
  to: string | null;
  /** the part of the span it sat as caretaker, if any */
  caretakerFrom: string | null;
  /** it was formed in this term, rather than inherited from the last one */
  formedHere: boolean;
}

/** The governments that sat during a term, in order, clipped to it. */
export function governmentsOfTerm(t: Term): GovernmentSpan[] {
  const { from, to } = windowOf(t);
  const all = reg().governments;
  const out: GovernmentSpan[] = [];
  all.forEach((g, i) => {
    const end = all[i + 1]?.start ?? null; // exclusive
    if (to !== null && g.start >= to) return; // formed after this term ended
    if (end !== null && end <= from) return; // gone before it began
    out.push({
      government: g,
      from: g.start > from ? g.start : from,
      to: end !== null && (to === null || end < to) ? end : to,
      caretakerFrom: g.caretaker_from,
      formedHere: (g.elected ?? g.start) >= from,
    });
  });
  return out;
}

/** The government the Riksdag formed in this term — what "who governs" means
 *  for it. A term with several (2018–2022 had three) returns the last. */
export function formedGovernment(t: Term): Government | null {
  const formed = governmentsOfTerm(t).filter((s) => s.formedHere);
  return formed.length ? formed[formed.length - 1].government : null;
}

/** The party's role under the government formed in a term. Null when the term
 *  has not formed one yet. */
export function roleInTerm(party: string, t: Term): Role | null {
  const g = formedGovernment(t);
  if (!g) return null;
  if (g.coalition.includes(party)) return 'government';
  if (g.support.includes(party)) return 'support';
  return 'opposition';
}

/** Seats held by a set of parties in a term. */
export const seatsOf = (t: Term, parties: string[]): number =>
  parties.reduce((n, p) => n + (t.seats[p] ?? 0), 0);

/** The governing parties and their agreement, as words for running text:
 *  "M, KD och L" and "Tidöavtalet". Read off the government the term formed, so
 *  a sentence about "the governing parties" names the right ones in every term
 *  and never a list written into a page. `agreement` falls back to a generic
 *  phrase when the government had none to name. */
export function govWords(lang: 'sv' | 'en', t: Term): { gov: string; agreement: string; parties: string[] } {
  const g = formedGovernment(t);
  const parties = g?.coalition ?? [];
  const and = lang === 'sv' ? 'och' : 'and';
  const gov = parties.length > 1 ? `${parties.slice(0, -1).join(', ')} ${and} ${parties[parties.length - 1]}` : parties.join('');
  const EN: Record<string, string> = { Tidöavtalet: 'the Tidö agreement' };
  const agreement = g?.agreement
    ? lang === 'sv' ? g.agreement : EN[g.agreement] ?? g.agreement
    : lang === 'sv' ? 'någon koalitionsöverenskommelse' : 'any coalition agreement';
  return { gov, agreement, parties };
}

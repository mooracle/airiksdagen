/**
 * Votes and decisions, derived at build time from the exported case files.
 *
 * The export is one JSON per votering. A reader does not think in voteringar:
 * the Riksdag decides a *betänkande* (a committee report on one matter), and the
 * votes are the contested points inside it — 2,568 votes sit in 883 reports. A
 * list of votes therefore repeats itself ("Regeringens lagförslag" heads 71 of
 * them) while a list of decisions reads like what happened. `Decision` is that
 * grouping, and every list on the site that is not the search itself is built
 * from it.
 *
 * Derived here rather than exported by the pipeline because it is presentation:
 * the same facts regrouped, with nothing a model or the vote data did not
 * already state. The chamber totals are counted from the per-seat array, which
 * includes members sitting outside every party group — summing the eight party
 * rows instead turns a 148–147 result into a tie.
 *
 * One pass over src/data/cases/ (132 MB), memoised for the whole build.
 */
import {
  getAggregate, getCase, getDecisionDocs, getIndex, getUncompared,
  type DecisionDocs, type IndexRow, type UncomparedReason,
} from './data';
import { termOfRm } from './terms';

export interface Bi { sv: string; en: string }

export interface VoteRow {
  id: string;
  datum: string;
  rm: string;
  /** term id, from the riksmöte */
  term: string;
  /** "2025/26:SoU39" */
  bet: string;
  dok_id: string;
  punkt: number;
  utskott: string;
  area: string | null;
  type: string | null;
  /** what THIS vote is about (the casemeta subject; the committee heading otherwise) */
  title: Bi;
  ja: number;
  nej: number;
  avstar: number;
  franvarande: number;
  /** Ja = the committee's proposal carried. Null on a tie, which is settled by lot. */
  outcome: 'Ja' | 'Nej' | null;
  /** party → the line it took */
  pos: Record<string, string>;
  hasAi: boolean;
  /** parties whose vote matched their plan / parties compared — the index's own
   *  counts, carried through rather than re-derived from `miss` */
  agree: number;
  compared: number;
  /** parties whose own plan pointed the other way from their vote */
  miss: string[];
  /** …and whose plan stated the commitment outright */
  missx: string[];
  flip: boolean;
  search: string;
}

export type DecisionKind = 'budget' | 'proposition' | 'skrivelse' | 'motion' | 'other';

export interface Decision {
  dok_id: string;
  rm: string;
  term: string;
  bet: string;
  datum: string;
  utskott: string;
  area: string | null;
  title: Bi;
  /** the Riksdag's own account of what was decided ("beslut i korthet") */
  notis: Bi;
  /** what the report treats — see `decisionKind` */
  kind: DecisionKind;
  /** the documents on the table, counted: 1 proposition and 43 motions */
  docs: DecisionDocs;
  votes: VoteRow[];
  riksdagen_url: string;
}

/**
 * What kind of decision a report is, read off the documents it treats.
 *
 * NOT the strongest `meta.type` among its votes, which is what this used to be.
 * That field describes what each *vote* was about, and the votes in a report on
 * a government bill are mostly on the opposition's counter-motions — the bill
 * itself often passes without a division. Typing the decision from its votes
 * filed 173 bill and budget reports under "motions", including ones whose
 * summary opens "Riksdagen sa ja till regeringens förslag".
 *
 * And not the `references` list on the case either: it stops at 20 documents
 * with the motions listed first, so the one proposition falls off the end of
 * any report that treats many. `index/decisions.json` is the same list counted
 * in full from the Riksdag's raw record.
 *
 * So: a proposition on the table makes it a bill; a government communication
 * (`skrivelse` — an account, not a proposal) without one makes it a report;
 * members' motions alone are motions; and what is left — EU subsidiarity
 * checks, committee initiatives — is `other`. Budget reports are named as such
 * by the Riksdag ("Utgiftsområde 15 Studiestöd") and are told apart by title,
 * since the budget bill is a proposition like any other.
 *
 * `tests/terms.test.mjs` checks the result against a source this rule never
 * reads — the Riksdag's own summary of each decision.
 */
const BUDGET_TITLE = /^(Utgiftsområde \d+|Statens budget|.*ändringsbudget)/i;
export function decisionKind(title: string, docs: DecisionDocs): DecisionKind {
  if (BUDGET_TITLE.test(title)) return 'budget';
  if (docs.prop) return 'proposition';
  if (docs.skr) return 'skrivelse';
  if (docs.mot) return 'motion';
  return 'other';
}

let built: { votes: VoteRow[]; byId: Map<string, VoteRow>; decisions: Decision[]; byDok: Map<string, Decision> } | null = null;

function build() {
  if (built) return built;
  const votes: VoteRow[] = [];
  const byDok = new Map<string, Decision>();
  for (const r of getIndex() as IndexRow[]) {
    const c = getCase(r.id);
    let ja = 0, nej = 0, avstar = 0, franvarande = 0;
    for (const [, rost] of c.seats) {
      if (rost === 'Ja') ja++;
      else if (rost === 'Nej') nej++;
      else if (rost === 'Avstår') avstar++;
      else franvarande++;
    }
    const subject = c.meta?.subject;
    const term = termOfRm(c.rm).id;
    const v: VoteRow = {
      id: r.id,
      datum: c.datum,
      rm: c.rm,
      term,
      bet: r.bet,
      dok_id: c.dok_id,
      punkt: c.punkt,
      utskott: c.utskott,
      area: c.meta?.policy_area ?? r.policy_area ?? null,
      type: c.meta?.type ?? r.type ?? null,
      title: {
        sv: subject?.sv || c.rubrik || c.dok_titel,
        en: subject?.en || c.en?.rubrik || subject?.sv || c.rubrik || c.dok_titel,
      },
      ja, nej, avstar, franvarande,
      outcome: ja > nej ? 'Ja' : nej > ja ? 'Nej' : null,
      pos: Object.fromEntries(Object.entries(c.actual).map(([p, a]) => [p, a.position])),
      hasAi: r.hasAi,
      agree: r.agree ?? 0,
      compared: r.compared ?? 0,
      miss: r.miss ?? [],
      missx: r.missx ?? [],
      flip: r.flip === 1,
      search: r.search ?? '',
    };
    votes.push(v);

    let d = byDok.get(c.dok_id);
    if (!d) {
      d = {
        dok_id: c.dok_id,
        rm: c.rm,
        term,
        bet: r.bet,
        datum: c.datum,
        utskott: c.utskott,
        area: v.area,
        title: { sv: c.dok_titel, en: c.en?.dok_titel || c.dok_titel },
        notis: { sv: c.notis ?? '', en: c.en?.notis || c.notis || '' },
        kind: 'motion',
        docs: {},
        votes: [],
        riksdagen_url: c.riksdagen_url,
      };
      byDok.set(c.dok_id, d);
    }
    d.votes.push(v);
    if (c.datum > d.datum) d.datum = c.datum;
  }
  // Plain code-unit comparison throughout: the order must not depend on the
  // build machine's ICU data.
  const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
  votes.sort((a, b) => cmp(b.datum, a.datum) || cmp(a.bet, b.bet) || a.punkt - b.punkt);
  const decisions = [...byDok.values()];
  const docs = getDecisionDocs();
  for (const d of decisions) {
    d.votes.sort((a, b) => a.punkt - b.punkt);
    // A report with no row is an export that stopped half-way, and guessing its
    // kind from the votes is the defect this file exists to prevent.
    if (!docs[d.dok_id]) {
      throw new Error(`index/decisions.json has no row for ${d.dok_id} (${d.bet}) — re-run \`uv run aidag export-decision-docs\``);
    }
    d.docs = docs[d.dok_id];
    d.kind = decisionKind(d.title.sv, d.docs);
  }
  decisions.sort((a, b) => cmp(b.datum, a.datum) || cmp(a.bet, b.bet));
  built = { votes, byId: new Map(votes.map((v) => [v.id, v])), decisions, byDok };
  return built;
}

/** Every vote, newest first. */
export const getVotes = (): VoteRow[] => build().votes;
export const getVote = (id: string): VoteRow | undefined => build().byId.get(id);
/** Every decision, newest first. */
export const getDecisions = (): Decision[] => build().decisions;
export const getDecision = (dokId: string): Decision | undefined => build().byDok.get(dokId);

export const votesOfTerm = (term: string): VoteRow[] => getVotes().filter((v) => v.term === term);
export const decisionsOfTerm = (term: string): Decision[] => getDecisions().filter((d) => d.term === term);

/** Term ids that hold at least one exported vote. A registered term can be
 *  empty — the sitting Riksdag is, until its first votes are published — and
 *  every page that lists terms has to tell the two apart. */
export function termsWithVotes(): Set<string> {
  return new Set(getVotes().map((v) => v.term));
}

/** How many of a term's votes have been read against the parties' plans. The
 *  sitting term is analysed one closed month at a time, so its votes are on the
 *  site before their analysis is, and the newest month never has one. */
export const analysedVotesOf = (term: string): number => votesOfTerm(term).filter((v) => v.hasAi).length;

/**
 * Analysed votes a term needs before the site prints a share or a ranking for it.
 *
 * Below it a party's figure is a handful of votes: in 2022–2026 one vote in
 * eight gave a party an explicit commitment to be held to, so 200 votes are
 * about 25 commitments per party and one vote moves its share by four points —
 * at the 14 votes of a first month it is two commitments, and "50%" would be
 * one of them. Until then a page says how many votes are compared and every
 * vote stands with its own comparison; no share and no tally of commitments
 * ("2 of 3" is the same claim as "67%", on the same two decisions — see
 * PartyHub.astro). It is the same number at which the
 * sitting term becomes the one a term-less page opens on (`default` in
 * `aidag/terms.py`), so the site changes its mind about a term once.
 */
export const RATES_FROM = 200;

/** Terms with enough analysed votes for shares and rankings: the comparative
 *  analysis and a party's full record exist for these and no others. */
export function termsWithRates(): Set<string> {
  return new Set([...termsWithVotes()].filter((term) => analysedVotesOf(term) >= RATES_FROM));
}

/**
 * Why a vote that no party has a decision on has none.
 *
 * Three different facts, and the vote page used to state the first for all of
 * them, a closed term's votes included: the vote is waiting for its month
 * (`pending` — a sitting term is compared a closed month at a time); it will
 * never be compared, because it had no counter-proposal for a plan to be for
 * or against (`no_nej_side`) or settled many motion demands at once, in
 * different directions (`contradictory_bundle`) — the pipeline lists those in
 * `index/uncompared.json`; or neither, in a closed term, where nothing is
 * promised (`none`). The vote page and the embeddable card both ask here, so
 * they cannot say different things about one vote.
 */
export type NoComparison = UncomparedReason | 'pending' | 'none';
let uncompared: Record<string, UncomparedReason> | null = null;
export function noComparison(id: string, rm: string): NoComparison {
  uncompared ??= getUncompared();
  return uncompared[id] ?? (termOfRm(rm).status === 'open' ? 'pending' : 'none');
}

/**
 * A term's aggregate, for a page that prints a share from it — null until the
 * term has `RATES_FROM` analysed votes.
 *
 * The file is there from the first analysed month (`aidag aggregate` writes it
 * with whatever the run holds), so "is there a file" is not the question. The
 * pages that exist for every term with votes — a topic, the term itself, the
 * list of terms — read `getAggregate` directly and so printed "33%" for one
 * vote in three and "20% of explicit commitments broken" for two in ten, the
 * day the first month of 2026–2030 was exported, each beside a link to an
 * analysis page that is not built below the same floor. The party page read
 * the same file for a tally in place of the share ("2 of 3 explicit
 * commitments") and reads through here now too. The site suite lists the pages
 * held to this and the one aggregate they may read as it stands.
 */
export function ratesOf<T>(name: string, term: string): T | null {
  return termsWithRates().has(term) ? getAggregate<T>(name, term) : null;
}

/** Parties whose plan pointed the other way in any vote of the decision,
 *  explicit-tier first. The union, because a decision card has room for one row
 *  of discs and the per-vote detail is a click away. */
export function decisionMisses(d: Decision): { code: string; explicit: boolean }[] {
  const all = new Set<string>();
  const strong = new Set<string>();
  for (const v of d.votes) {
    v.miss.forEach((p) => all.add(p));
    v.missx.forEach((p) => strong.add(p));
  }
  return [...all].map((code) => ({ code, explicit: strong.has(code) }));
}

/**
 * The opening of the Riksdag's own summary, cut at a sentence end.
 *
 * `notis` runs to 2,600 characters and is written to be read whole on the
 * decision page. A list needs the first thing it says, and the first sentence
 * is reliably the decision itself ("Riksdagen sa ja till…"). Cut on a sentence
 * boundary, never mid-word; when the first sentence alone overruns, it is
 * clipped at a word and marked.
 */
export function lead(text: string, max = 230): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (flat.length <= max) return flat;
  let out = '';
  for (const m of flat.matchAll(/[^.!?]+[.!?]+(?=\s|$)/g)) {
    if ((out + m[0]).length > max) break;
    out += m[0];
  }
  out = out.trim();
  if (out.length >= 60) return out;
  const cut = flat.slice(0, max);
  return cut.slice(0, cut.lastIndexOf(' ')).replace(/[\s,;:–—-]+$/, '') + '…';
}

/** How contested a vote was: the margin between the two sides. */
export const margin = (v: VoteRow): number => Math.abs(v.ja - v.nej);

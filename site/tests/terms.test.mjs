// Terms, URLs and decisions — what the multi-term site is built on, checked
// against the committed export.
//
// Three things here can go wrong without anything raising:
//
//  - a number pooled across an election. Every page takes a term and reads
//    `aggregates/<term>/`; a file left at the top level, or a decision whose
//    votes straddle two terms, would be read as one Riksdag's figure.
//  - a URL that exists in one language only. The slug tables are hand-written
//    and a topic missing from them has no page, in either language, silently.
//  - a decision filed under the wrong kind. That one shipped once inside this
//    rebuild (see `decisionKind`), which is why it is checked against the
//    Riksdag's own summaries rather than against the rule that produced it.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const terms = await import('../src/lib/terms.ts');
const { TOPIC_SLUGS, topicSlug, topicCode } = await import('../src/lib/topics.ts');
const { localizedSlugs, canonicalSlugs } = await import('../src/i18n/ui.ts');
const { getMeta, getIndex, getDecisionDocs } = await import('../src/lib/data.ts');
const { getVotes, getDecisions, termsWithVotes, decisionsOfTerm, decisionKind, lead } = await import('../src/lib/votes.ts');

const DATA = path.join(import.meta.dirname, '..', 'src', 'data');

// ── the registry ──────────────────────────────────────────────────────────

test('every riksmöte belongs to exactly one term', () => {
  const all = terms.listTerms().flatMap((t) => t.riksmoten);
  assert.equal(new Set(all).size, all.length, 'a riksmöte listed under two terms makes termOfRm depend on list order');
});

test('each term seats the whole chamber', () => {
  for (const t of terms.listTerms()) {
    const sum = Object.values(t.seats).reduce((n, s) => n + s, 0);
    assert.equal(sum, terms.chamberSeats(), `${t.id}: ${sum} seats`);
  }
});

test('every exported vote falls in a registered term, and an unknown riksmöte is an error', () => {
  for (const r of getIndex()) terms.termOfRm(r.rm); // throws on a stray
  // Never a default: a vote from an unregistered Riksdag filed under the
  // default term is exactly the pooling the registry exists to prevent.
  assert.throws(() => terms.termOfRm('2018/19'), /no registered term/);
});

test('the default term has votes to show and the current term is the open one', () => {
  assert.ok(termsWithVotes().has(terms.defaultTerm().id), 'the default term is what term-less URLs render');
  assert.ok(terms.defaultTerm().run_id, 'a default term with no run has no analysis');
  assert.equal(terms.currentTerm().status, 'open');
});

test('roles follow the date of the vote, not the term', () => {
  // The same examples tests/test_terms.py pins on the Python side: the two
  // implementations read one registry and must agree on what it means.
  assert.equal(terms.roleAt('C', '2026-06-17'), 'opposition');
  assert.equal(terms.roleAt('C', '2026-12-04'), 'government');
  assert.equal(terms.roleAt('SD', '2026-06-17'), 'support');
  assert.equal(terms.roleAt('SD', '2026-12-04'), 'opposition');
  assert.equal(terms.roleAt('S', '2022-10-17'), 'government');
  assert.equal(terms.roleAt('S', '2022-10-18'), 'opposition');
});

test('a term opens under the outgoing government, as a caretaker', () => {
  assert.equal(terms.isCaretaker('2022-10-01'), true);
  assert.equal(terms.isCaretaker('2022-10-18'), false);
  assert.equal(terms.isCaretaker('2026-09-17'), true);
  assert.equal(terms.isCaretaker('2026-12-03'), true);
  assert.equal(terms.isCaretaker('2026-12-04'), false);
  // …so the role a term page prints is the government FORMED in that term,
  // not whichever one happened to be sitting on election night.
  const t = terms.getTerm('2026-2030');
  assert.equal(terms.governmentsOfTerm(t)[0].formedHere, false);
  assert.equal(terms.roleInTerm('C', t), 'government');
  assert.equal(terms.roleInTerm('SD', t), 'opposition');
});

// ── aggregates: one directory per term ────────────────────────────────────

test('aggregates are filed per term and never at the top level', () => {
  const dir = path.join(DATA, 'aggregates');
  const known = new Set(terms.listTerms().map((t) => t.id));
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    assert.ok(e.isDirectory(), `aggregates/${e.name} is a file — a term-less aggregate is a pooled one`);
    assert.ok(known.has(e.name), `aggregates/${e.name} is not a registered term`);
  }
  for (const t of terms.listTerms()) {
    const has = fs.existsSync(path.join(dir, t.id, 'summary.json'));
    assert.equal(has, termsWithVotes().has(t.id), `${t.id}: aggregates and votes must come and go together`);
  }
});

// ── URLs ──────────────────────────────────────────────────────────────────

test('every policy area the export carries has a page in both languages', () => {
  const areas = new Set([...Object.keys(getMeta().policy_areas ?? {}), ...getVotes().map((v) => v.area).filter(Boolean)]);
  for (const code of areas) {
    assert.ok(TOPIC_SLUGS[code], `policy area "${code}" has no slug — it would have no topic page`);
    assert.equal(topicCode(topicSlug(code)), code);
  }
});

test('topic slugs are unique per language and plain ASCII', () => {
  for (const lang of ['sv', 'en']) {
    const slugs = Object.values(TOPIC_SLUGS).map((s) => s[lang]);
    assert.equal(new Set(slugs).size, slugs.length, `${lang}: two topics share a slug`);
    for (const s of slugs) assert.match(s, /^[a-z0-9-]+$/);
  }
});

test('a path survives the trip to English and back', () => {
  const paths = [
    '/', '/fall/', '/fall/manad/2026-06/', '/beslut/HD01UbU30/', '/parti/', '/parti/c/', '/parti/c/2022-2026/',
    '/mandatperiod/', '/mandatperiod/2026-2030/', '/analys/', '/analys/2022-2026/', '/amne/', '/om/',
    ...Object.values(TOPIC_SLUGS).map((s) => `/amne/${s.sv}/2022-2026/`),
  ];
  for (const p of paths) {
    assert.equal(canonicalSlugs(localizedSlugs('en', p)), p, `${p} → ${localizedSlugs('en', p)} does not come back`);
  }
});

test('a topic URL is translated in both of its parts', () => {
  // The section AND the topic: "/topics/utbildning/" is a page that does not
  // exist, and the hreflang pair in the sitemap is built from this function.
  assert.equal(localizedSlugs('en', '/amne/utbildning/2022-2026/'), '/topics/education/2022-2026/');
  assert.equal(localizedSlugs('en', '/beslut/HD01UbU30/'), '/decisions/HD01UbU30/');
  assert.equal(localizedSlugs('en', '/mandatperiod/2026-2030/'), '/terms/2026-2030/');
});

// ── votes and decisions ───────────────────────────────────────────────────

test('every vote sits in exactly one decision, inside one term', () => {
  const votes = getVotes();
  const decisions = getDecisions();
  assert.equal(decisions.reduce((n, d) => n + d.votes.length, 0), votes.length);
  for (const d of decisions) {
    for (const v of d.votes) {
      assert.equal(v.dok_id, d.dok_id);
      assert.equal(v.term, d.term, `${d.bet}: a decision whose votes straddle two terms would be counted in both`);
    }
  }
});

test('a chamber total counts every seat, members outside the party groups included', () => {
  // Summing the eight party rows instead turns a 148–147 result into a tie.
  for (const v of getVotes()) {
    assert.equal(v.ja + v.nej + v.avstar + v.franvarande, terms.chamberSeats(), `${v.bet} p.${v.punkt}`);
  }
});

test('a decision is typed by the documents on the table', () => {
  assert.equal(decisionKind('Skärpta villkor för friskolesektorn', { prop: 1, mot: 5 }), 'proposition');
  assert.equal(decisionKind('Riksrevisionens rapport om förvar', { skr: 1, mot: 3 }), 'skrivelse');
  assert.equal(decisionKind('Forskning', { mot: 53 }), 'motion');
  assert.equal(decisionKind('Subsidiaritetsprövning av kommissionens förslag', {}), 'other');
  // a bill outranks a report tabled beside it
  assert.equal(decisionKind('Infrastrukturfrågor', { prop: 1, skr: 1, mot: 40 }), 'proposition');
  // the budget bill is a proposition like any other; the title is what says budget
  assert.equal(decisionKind('Utgiftsområde 15 Studiestöd', { prop: 1, mot: 3 }), 'budget');
  assert.equal(decisionKind('Höständringsbudget för 2023', { prop: 1 }), 'budget');
  assert.equal(decisionKind('Extra ändringsbudget för 2026 – Stöd till Ukraina', { prop: 1 }), 'budget');
  // …and a title that merely mentions the word is not one
  assert.equal(decisionKind('Indelning i utgiftsområden', { prop: 1 }), 'proposition');
});

test('every decision has a row in the document index', () => {
  const docs = getDecisionDocs();
  for (const d of getDecisions()) assert.ok(docs[d.dok_id], `${d.dok_id} (${d.bet}) — re-run aidag export-decision-docs`);
});

test('nothing the Riksdag summarises as a government proposal is filed under motions', () => {
  // The cross-check from a source the rule never reads. Typed from its votes,
  // 173 bill and budget reports were "motions"; typed from the capped reference
  // list, 18 still were. The Riksdag's own summary says which it was.
  const says = /Riksdagen sa (delvis |också )?(ja|nej) till regeringens (lag)?förslag/;
  const wrong = getDecisions()
    .filter((d) => d.kind !== 'proposition' && d.kind !== 'budget' && says.test(d.notis.sv))
    .map((d) => `${d.bet} ${d.title.sv} [${d.kind}]`);
  assert.deepEqual(wrong, []);
  // the report a reader would have opened first
  assert.equal(getDecisions().find((d) => d.dok_id === 'HD01UbU30').kind, 'proposition');
});

test('the 2022–2026 term divides as measured', () => {
  // A closed term: these do not move with new votes. A change here means the
  // rule or the export changed, and the term page's bar with it.
  const n = {};
  for (const d of decisionsOfTerm('2022-2026')) n[d.kind] = (n[d.kind] ?? 0) + 1;
  assert.deepEqual(n, { proposition: 320, budget: 40, skrivelse: 123, motion: 394, other: 6 });
});

// ── the one-line summary ──────────────────────────────────────────────────

test('a short summary is left whole', () => {
  assert.equal(lead('Riksdagen sa ja till regeringens förslag.'), 'Riksdagen sa ja till regeringens förslag.');
});

test('a long summary is cut at a sentence end, never mid-word', () => {
  const first = 'Riksdagen sa ja till regeringens förslag om nya regler för tandvårdsavgifter för vissa utlänningar.';
  const text = `${first} ${'Förslaget innebär en lång rad följdändringar i flera lagar. '.repeat(6)}`;
  const out = lead(text, 160);
  assert.ok(out.length <= 160);
  assert.ok(out.startsWith(first));
  assert.match(out, /\.$/);
});

test('a first sentence that overruns is clipped at a word and marked', () => {
  const out = lead(`${'ord '.repeat(120)}slut.`, 100);
  assert.ok(out.length <= 101);
  assert.match(out, /ord…$/);
});

test('every decision of a term can be summarised in a line', () => {
  for (const d of getDecisions()) {
    if (!d.notis.sv) continue;
    const out = lead(d.notis.sv);
    assert.ok(out.length > 0 && out.length <= 231, `${d.bet}: ${out.length} characters`);
  }
});

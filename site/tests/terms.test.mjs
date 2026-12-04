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
const { getMeta, getIndex, getDecisionDocs, getUncompared } = await import('../src/lib/data.ts');
const { getVotes, getDecisions, termsWithVotes, termsWithRates, ratesOf, noComparison, RATES_FROM, decisionsOfTerm, decisionKind, lead } = await import('../src/lib/votes.ts');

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
  // Two layers, and each follows its own fact. What is counted from the votes
  // themselves (who votes with whom) exists from a term's first vote; what is
  // counted from the comparison with the parties' plans exists from its first
  // analysed month. The sitting Riksdag holds the first before the second.
  const analysedTerms = new Set(getVotes().filter((v) => v.hasAi).map((v) => v.term));
  for (const t of terms.listTerms()) {
    const facts = fs.existsSync(path.join(dir, t.id, 'pairs_matrix.json'));
    assert.equal(facts, termsWithVotes().has(t.id), `${t.id}: vote aggregates and votes must come and go together`);
    const plan = fs.existsSync(path.join(dir, t.id, 'summary.json'));
    assert.equal(plan, analysedTerms.has(t.id), `${t.id}: plan aggregates and analysed votes must come and go together`);
  }
});

test('shares and rankings are printed only for a term with enough analysed votes', () => {
  // The comparative pages are built from `termsWithRates()`. A term below
  // RATES_FROM has its votes, each with its own comparison, and no page of
  // percentages computed from a handful of them.
  const rated = termsWithRates();
  for (const t of terms.listTerms()) {
    const n = getVotes().filter((v) => v.term === t.id && v.hasAi).length;
    assert.equal(rated.has(t.id), n >= RATES_FROM, `${t.id}: ${n} analysed votes`);
  }
  assert.ok(rated.has(terms.defaultTerm().id), 'the default term is the one term-less pages print shares for');
  assert.ok(RATES_FROM >= 100, 'a share over fewer votes than this is a handful of commitments per party');
});

test('an aggregate on disk is not a share on a page', () => {
  // `aidag aggregate` writes a term's files from its first analysed month, so
  // from that day a page that asks "is there a file" prints a percentage. The
  // pages below exist for every term with votes, and did: "33%" for one vote in
  // three on a topic, "20% of explicit commitments broken" for two in ten on
  // the term — each beside a link to an analysis page built only above the
  // floor. They read through `ratesOf`, which answers null below it. So does
  // the party page: its "2 of 3 explicit commitments voted against" was a
  // count in place of a share, and a count of three says what "67%" says.
  for (const t of terms.listTerms()) {
    const onDisk = fs.existsSync(path.join(DATA, 'aggregates', t.id, 'gap.json'));
    const got = ratesOf('gap', t.id);
    if (termsWithRates().has(t.id)) assert.ok(got, `${t.id}: enough analysed votes and no gap aggregate`);
    else assert.equal(got, null, `${t.id}: a share ${onDisk ? 'from a file below the floor' : 'from nowhere'}`);
  }
  // `gov_defeats` is a list of votes the government side lost — counted, never
  // divided — so it is the one aggregate these pages may read as it stands.
  const direct = /getAggregate(?:<[^(]*>)?\(\s*'([a-z_]+)'/g;
  for (const page of ['TopicPage', 'TermPage', 'TermIndex', 'PartyHub']) {
    const source = fs.readFileSync(path.join(import.meta.dirname, '..', 'src', 'pageviews', `${page}.astro`), 'utf-8');
    const names = [...source.matchAll(direct)].map((m) => m[1]).filter((name) => name !== 'gov_defeats');
    assert.deepEqual(names, [], `${page}.astro reads a rate straight off disk`);
    assert.ok(!/getAggregate\((?!\s*')/.test(source.replace(/getAggregate<[^(]*>/g, 'getAggregate')), `${page}.astro: an aggregate read by a computed name`);
  }
});

// ── URLs ──────────────────────────────────────────────────────────────────

test('a vote without analysis is either waiting for its month or says why it has none', () => {
  // The vote page prints one of three sentences for a vote no party has a
  // decision on. "Not made yet" is only true in an open term, and only of a
  // vote the pipeline has not marked as impossible to compare.
  const uncompared = getUncompared();
  const byId = new Map(getIndex().map((row) => [row.id, row]));
  for (const [id, reason] of Object.entries(uncompared)) {
    const row = byId.get(id);
    assert.ok(row, `${id} is listed as uncomparable but is not on the site`);
    assert.equal(row.hasAi, false, `${id} is analysed and listed as uncomparable`);
    assert.ok(['no_nej_side', 'contradictory_bundle'].includes(reason), `${id}: ${reason}`);
  }
  const unexplained = getIndex().filter(
    (row) => !row.hasAi && !uncompared[row.id] && terms.termOfRm(row.rm).status === 'closed',
  );
  assert.deepEqual(unexplained.map((row) => row.id), [], 'a closed term has a vote with no analysis and no reason');
  // What the vote page and the embeddable card are told. "Pending" is a promise,
  // so it is made only in an open term and never for a vote the list rules out.
  for (const row of getIndex().filter((r) => !r.hasAi)) {
    const why = noComparison(row.id, row.rm);
    if (uncompared[row.id]) assert.equal(why, uncompared[row.id], row.id);
    else assert.equal(why, terms.termOfRm(row.rm).status === 'open' ? 'pending' : 'none', row.id);
    if (terms.termOfRm(row.rm).status === 'closed') assert.notEqual(why, 'pending', `${row.id}: a closed term promises nothing`);
  }
});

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

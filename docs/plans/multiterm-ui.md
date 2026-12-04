# Multi-term site — design and build log

Started 2026-12-01. Goal: the site works for any number of parliamentary terms
(2022–2026 closed, 2026–2030 running, 2018–2022 planned) and is useful to a
reader who wants to understand the Riksdag without reading the source material.

## Rules (decided)

- **No pooling across terms.** Every rate, percentage, ranking and aggregate is
  computed inside one term. Side-by-side comparison and summed plain counts are
  fine; a pooled rate is not.
- **A vote belongs to a term by its riksmöte**, not by its date.
- **Roles follow the date.** Government / support / opposition is read off the
  government in office on the day of the vote (caretaker periods included),
  never off a per-term constant.
- **One run per term, one model per run** (changed 2026-12-04, see "The second
  term"). Originally: same model and prompt, so a comparison between terms
  measures the parties and not the instrument.

## The registry

`pipeline/aidag/terms.py` is the single source of truth: per term the riksmöten,
election date, seats, manifesto year, published run and status; and one
date-ordered list of governments with coalition, support parties and agreement.
`export-site` writes it to `site/src/data/terms.json`; the site reads nothing
else about terms. `tests/test_terms.py` pins the legacy constants
(`build_kb.GOVERNMENTS`, `PARTIES[..]["bloc"]`, `TIDO_*`) to it until the pipeline
reads it directly; `analytics.GOV` went on 2026-12-03, when the defeats began
reading the government of the day.

## Site data layout

```
site/src/data/
  terms.json                 the registry
  aggregates/<term>/*.json   was aggregates/*.json — one directory per term
  cases/<votering_id>.json   flat: ids are unique across terms
  index/cases-index.json     flat; the site derives term from `rm`
  index/decisions.json       per report, the documents it treats (uncapped)
```

Derived in the site layer at build time (`src/lib/votes.ts`), not exported:
per-vote totals and outcome, and votes grouped into **decisions** (one
betänkande = one decision). The browser's client index is an Astro endpoint
(`/data/votes/<term>.<lang>.json`) built from the same derivation.

**A decision's kind comes from the documents on the table**, not from its
votes. The first cut took the strongest `meta.type` among a report's votes, and
that field says what each *vote* was about — in a report on a government bill
the votes are mostly on the opposition's counter-motions. 173 bill and budget
reports were filed as "motions". The second cut read the `references` list on
the case, which stops at 20 with the motions first: 18 bills and 29 government
communications still fell off the end. `index/decisions.json` counts the same
list in full from the raw dokumentstatus, and `site/tests/terms.test.mjs`
checks the result against the Riksdag's own summaries.

## Routes

Canonical Swedish path | English | scope
--- | --- | ---
`/` | `/en/` | now: the sitting Riksdag, latest decisions, entry points
`/fall/` | `/en/cases/` | vote browser, all terms, term filter
`/fall/<id>/` | `/en/cases/<id>/` | one vote (flat)
`/fall/manad/<m>/` | `/en/cases/month/<m>/` | one month (flat)
`/beslut/<dok_id>/` | `/en/decisions/<dok_id>/` | one betänkande and its votes (new)
`/amne/` | `/en/topics/` | topic index, one section per term (new)
`/amne/<slug>/<term>/` | `/en/topics/<slug>/<term>/` | one topic in one term (new)
`/parti/` | `/en/parties/` | the eight parties now + source documents
`/parti/<code>/` | `/en/parties/<code>/` | party profile: now, per-term cards, documents
`/parti/<code>/<term>/` | `/en/parties/<code>/<term>/` | the party's full record for a term
`/mandatperiod/` | `/en/terms/` | list of terms
`/mandatperiod/<term>/` | `/en/terms/<term>/` | term overview
`/analys/<term>/` | `/en/analysis/<term>/` | analysis hub for a term
`/om/` | `/en/about/` | method

`/analys/` (term-less) renders the default term's analysis and declares
`/analys/<default>/` as its canonical; it is kept out of the sitemap for that
reason. It is rendered rather than redirected because the site is static and
the address is already linked from outside. A term-less `/amne/<slug>/` was
planned and dropped: nothing links to it, and the topic index already offers
each topic per term. The default stays 2022–2026 until the running term has
enough votes; flipping it is a one-line registry change and no URL moves.

## Build checklist

- [x] pipeline: `terms.py`, export `terms.json`, aggregates per term, tests
- [x] site lib: `terms.ts`, `votes.ts`, `data.ts` term-aware loaders
- [x] layout: nav, term switcher, shared components (seat arc, vote bar, decision list)
- [x] pages: home, term overview, analysis, party index / profile / term record
- [x] pages: topics index + topic page, decision page
- [x] pages: case page context, month page, browser (grouped, term filter), embed
- [x] i18n sv/en, sitemap alternates (no redirects were needed: no URL was retired)
- [x] tests (site + pytest), build, visual QA desktop + phone
- [x] docs: CLAUDE.md, README, About page copy

State at the end of the pass (2026-12-01): 12,280 pages, 12,338 files in
`dist/`; `npm test` 92/92; `uv run pytest tests -q` 706 passed; no internal
link in the built site points at a missing page. Nothing is committed.

## Known and not fixed

- **`PartyPage`'s "När koalitionen väger tyngre än de egna dokumenten"** heads
  the override cases for every party, opposition parties included. It predates
  this pass and reads oddly on C's or S's 2022–2026 record.
- ~~**One export publishes one term.**~~ Done 2026-12-03: `export-site` writes
  the run's term beside the others — see "The second term" below.
- **File count.** `dist/` holds 12,338 files for one analysed term, and a
  second term of the same size adds about 12,000 — not the 7,000 first written
  here, which left out the embed cards. The free plan stops at 20,000, so two
  full terms do not fit — see "Hosting" below.

## Not in this pass

- Citation anchors per term (`corpus/anchors/` is still one run). Until then the
  export leaves the closed term's index standing and the pages name the term
  their counts are of.
- A cross-term comparison page — meaningful once two terms hold analysed votes.

## The second term (2026-12-03)

The pipeline holds several terms: `fetch-votes` walks the registry, a run decides
only its own term (`agent-prepare --until` holds back the running month),
`analytics` take the term and read the government off the day of the vote,
manifestos are chosen by the vote's riksmöte, the world-state layer only
appends, and `export-site` writes one term beside the others.

2026–2030 as it stands: run `term2026-v1` registered; 2026/27 fetched to
2 December — 18 voteringar, of which 3 are the prime-minister votes and 15 are
votes on substance in 10 reports (14 in November, 1 on 2 December); the eight
2026 manifestos extracted; the 15 votes exported as facts. The site shows them
with result, chamber, party lines and the Riksdag's summary, and says the
comparison with the plans is made a closed month at a time.

Waiting on model runs, in this order: reservation summaries (13), casemeta (15
votes: titles, policy area, the counter-proposal the p6 prompt is built from),
case-text translations (15), the "what the vote decides" cards (15), then the
November analysis — 14 votes × 8 parties under `claude-opus-5-5` at effort `high`
— with its citation passes, stance recheck and decision translations.

**The model (2026-12-04).** The term's agents run on `claude-opus-5-5`, the Opus
current when the term opened, at effort `high`; 2022–2026 stays as read, by
`claude-opus-5`. The switch was made with no decision yet in `term2026-v1`, so
it cost nothing to make — after the first month it means re-running the term.
The model is a field of the registry (`Term.model`), and prepare, the workflow,
ingest and `verify simulate` all read it from there.

What it costs: two terms, two readers. A side-by-side of 2022–2026 and
2026–2030 now carries the difference between the models as well as between the
parties, and the About page says so. What would separate the two again is
reading a sample of 2022–2026 with the newer model — 200 votes are 1,600
decisions, about $170 at the rate measured for full-v4 — and comparing stance
by stance. Not started; it is the user's call. Effort `high` and chunk 10 were
measured on `claude-opus-5` and are carried over unmeasured.

Presentation of a small term (`site/src/lib/votes.ts`): shares and rankings
from `RATES_FROM = 200` analysed votes, the same point at which `default` moves;
below it how many votes are compared — no share and, since 2026-12-04, no tally of
commitments either (CLAUDE.md, "three states") — and no `/analys/<term>/` or
`/parti/<code>/<term>/` page.

## Operating process (decided 2026-12-01)

How the site is kept current from here. The four bold items were decided by
the owner; the two under "Proposed" were put forward with them and not
objected to.

- **Order.** The pipeline is made to hold several terms first (additive
  export, `agent-prepare` and `aggregate` per term) — whichever term comes
  next needs it. Then **2026–2030**, the sitting Riksdag. 2018–2022 follows as
  a one-off backfill.
- **The sitting Riksdag runs at two speeds.**
  - *Weekly — facts.* Fetch votes → cases → casemeta (titles, policy area,
    counter-proposal) → translate case texts → export → build → push. A
    decision appears with its result, the Riksdag's summary and the party
    lines; the plan-vs-vote layer shows as pending.
  - *Monthly — analysis*, once the month has closed. The run's unit is a
    party-month, as it was for 2022–2026, so a month is analysed whole or not
    at all: same model and prompt → `verify simulate` → stance recheck →
    translate decisions → `build-anchors` → aggregates → export → push. A month
    with votes held 64 of them on average in 2022–2026 (median 35, maximum
    208), which is about $55 at the measured $0.105 per decision.
- **Gate before every push:** `uv run pytest tests -q`, `cd site && npm test`,
  `aidag verify simulate`, `npm run build`, and `translate-status` at 0
  pending.
- **Chamber debates go on the site and never into the analysis.** See below.

Proposed:

- One model and prompt per term. If the model is retired mid-term the term is
  re-run; two instruments inside one term is the pooling rule broken sideways.
  (Decided 2026-12-04: the model is the term's own — 2026–2030 runs on
  `claude-opus-5-5`, not on the `claude-opus-5` that read 2022–2026.)
- `default` moves to 2026–2030 at about 200 analysed votes. 2018–2022 is
  published whole when finished, not month by month.

### Chamber debates

Checked on the latest decided case, 2026/27:JuU9 (human trafficking, debated
and voted 2026-11-25): 25 speeches, 58,500 characters, one opening speech per
party plus replies. The pipeline fetches none of it today.

What a debate adds is each party's reason in its own words. SD said it wants
the Gender Equality Agency closed and so could not back making it the EU
contact point — its No on point 3. V and MP wanted the agency to have the role
with more resources, which is why they abstained when the choice was the
committee against SD. The vote record shows the No and the abstention and
neither reason.

Measured on 2025/26 (296 voted reports, opening speeches only, matched on the
speech's `rel_dok_id`):

- 286 reports (97%) have speeches linked to them. The 10 without look like
  joint debates filed under a sibling report (UbU7/8/9, FiU20/21) — not
  confirmed.
- Median 7 opening speeches per report; all eight parties spoke in 111 (39%).
- Of the 3,424 party-votes the site marks as departing from the plan, the
  party spoke in that debate in 2,628 (77%).

Decided:

1. **Never in the prompt.** A speech states the vote ("Jag yrkar bifall till
   reservation 2"); an agent shown it is no longer deriving a stance from the
   party's documents. This is the leakage boundary `tests/test_promptgen.py`
   already guards.
2. **On the decision page, in two steps.** First who spoke for each party,
   linked to the speech in the protocol — no model. Then one or two verbatim
   sentences per party giving its reason, selected by a model and checked as
   exact substrings of the speech, the rule the programme citations follow.

Open while building: whether a speech's text changes between the preliminary
and the final protocol (quotes would need re-checking), and where the debates
of the 10 unmatched reports are filed. A speech belongs to a report, not to a
voted point, and a speaker is a member speaking for a party — the page should
say "X (SD) in the chamber", not "SD says".

### Hosting

Cloudflare allows 20,000 static files per Worker version on the free plan and
100,000 on Workers Paid, whose minimum charge is $5 a month per account
(checked 2026-12-01). Requests to static assets are free and unlimited on
both, and this Worker has no code, so the minimum is the whole bill. The
higher file limit needs Wrangler 4.34.0 or later; the Cloudflare build runs
`npx wrangler deploy` with nothing pinned in the repo.

Where the files are, per language, for 2022–2026: 2,568 vote pages, 2,568
embed cards, 883 decision pages, 41 month and index pages — 6,060, so about
12,100 for the term in both languages, or 4.7 files per vote.

| Published | Files | Free plan (20,000) |
|---|---|---|
| 2022–2026 alone (today) | 12,338 | fits |
| + the sitting term, as it grows | +4.7 per vote | fits until about 1,600 votes — its third year |
| + 2018–2022 at a similar size | about 24,400 | does not fit |

So the paid plan is needed the day 2018–2022 is published, or in the sitting
term's third year, whichever comes first. The one large saving on the free
plan is the embed cards: 5,136 files for one term, 42% of the build, each a
small page that could be one page reading a vote id from its URL.

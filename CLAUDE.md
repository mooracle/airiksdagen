# AI Riksdag — working notes for Claude

Research pipeline (Python, local-only) + a static Astro site (`site/`) that builds
from committed data in `site/src/data/`. The site deploys to Cloudflare from the
repo root via `wrangler.toml`; the Python pipeline never runs in the cloud build.

- Python: `uv run aidag <command>` (never bare `pytest` — the venv is uv-managed;
  `uv run pytest tests -q`).
- Site: `cd site && npm run build`. Preview with `npx astro preview --port 4322`.
  Keep this script as plain `astro build`. The Cloudflare deploy runs it through
  `wrangler`'s custom build (`cd site && npm ci && npm run build`) under **dash**,
  so anything bash-only fails the deploy with `Illegal option -o pipefail` and
  exit 2 — `/bin/sh` on macOS is bash in posix mode and will not reproduce it.
  Astro logs one route line per page (~12,300 lines) and offers no config knob to
  stop it: `logLevel` is absent from its schema and comes only from the
  `--verbose`/`--silent` flags. If the log ever needs quieting, filter at the
  call site (`npm run build | sed '/├─/d'`) rather than inside the script.
- `PROMPT_VERSION` in `pipeline/aidag/config.py` is the current prompt version and
  is **`p6`** (the policy-first stance schema the live run uses). It is part of the
  cid, so a default that lags the run makes `agent-status` report `0/20520 done`
  against a full results file and `agent-prepare` emit manifests for the wrong
  schema. Bump it with the run, and pass `--prompt-version p5` when working on
  full-v3 or earlier. Tests that assert version-specific *rendering* must pin their
  version rather than ride the default (see `P5` in `tests/test_promptgen.py`); the
  leakage guards deliberately ride the default so they always cover the live one.

---

## Parliamentary terms — one registry, no pooled numbers

The site covers more than one Riksdag: 2022–2026 is closed and analysed (run
`full-v4`), 2026–2030 is running (run `term2026-v1`) with its votes on the site and
its analysis added one closed month at a time, 2018–2022 is planned. Four rules,
decided:

- **Nothing is pooled across an election.** Every rate, ranking and aggregate is
  computed inside one term. Side by side is fine; a pooled rate is not.
- **A vote belongs to a term by its riksmöte**, never by its date.
- **Roles follow the date of the vote.** Government / support / opposition is read
  off the government in office that day — caretaker periods included — not off the
  term. Kristersson I governed the first weeks of the 2026–2030 Riksdag.
- **One run per term, one model per run.** The prompt (p6) is the same for every
  term; the model is the term's own, pinned in the registry (`Term.model`,
  `Term.effort`) and never a tier alias. 2022–2026 was read by `claude-opus-5`,
  2026–2030 is read by `claude-opus-5-5` (decided 2026-12-04, before that run held
  a decision; effort `high` carried over, not measured again). So a difference
  between those two terms is the parties *and* the reader, `/om/` says so, and
  nothing on the site may present it as the parties alone until part of 2022–2026
  has been read again by the newer model. Changing a term's model after its first
  decision means re-running the term: a later model may have been trained on the
  votes already decided, which is the one thing a sitting term's analysis is
  otherwise free of.

`pipeline/aidag/terms.py` is the single source of truth: per term the riksmöten,
election, seats, manifesto year, run and status, plus one date-ordered list of
governments. `export-site` writes it to `site/src/data/terms.json`, and
`site/src/lib/terms.ts` reads nothing else about terms. `uv run aidag export-terms`
rewrites that file alone — a government taking office changes no vote. `default` is
what a term-less URL renders and stays 2022–2026 until the running term has enough
votes to be worth opening on; `current` is the open term.

`tests/test_terms.py` pins the older constants (`build_kb.GOVERNMENTS`,
`PARTIES[..]["bloc"]`, `TIDO_*`) to the registry until the pipeline reads it
directly — `analytics.GOV` is gone: the defeats are read against the government of
the day, which on 25 November 2026 was the caretaker M+KD+L and not the M+KD+L+C
that took office nine days later — and `site/tests/terms.test.mjs` holds the TypeScript date logic to
the same examples — two implementations of one registry that must not drift.

**A sitting Riksdag with no analysed votes is announced, not left empty.**
`components/NextTerm.astro` stands on the front page under "Right now" and on the
term's own page in place of its votes: the votes come with the next update, each
party read against that term's manifestos, roles by the day of the vote, nothing
pooled. Both callers render it only while `votesOfTerm()` is empty for that term, so
it disappears the day the term's votes are exported. It names no date. The pages
used to say the votes "are added as they come", which described a pipeline that does
not publish a second term yet (see `export-site` below) — don't bring that back.

Aggregates live in `site/src/data/aggregates/<term>/`, and `getAggregate(name, term)`
takes the term as a required argument: a call without one throws at build. A JSON
left directly under `aggregates/` fails the site suite, because a term-less aggregate
is a pooled one.

**One file of votes, one term per command.** `cases.parquet`, `votes.parquet` and
`party_positions.parquet` hold every registered term (`fetch-votes` walks the
registry; a closed term's zip is kept, an open term's riksmöten are fetched again
on every run). Everything downstream takes one term out of them:

- **A run decides its own term.** `agent-prepare` and `agent-status` read only the
  votes of `terms.term_of_run(run_id)`. Before that, `agent-status --run-id full-v4`
  read 120 decisions short the day the 2026/27 votes arrived, and `agent-prepare`
  would have issued them to the closed run under the 2022 manifestos.
  `--until YYYY-MM-DD` holds back the month still running.
- **`export-site --run-id <run>` writes that run's term and leaves the others
  standing**: the term's case files, its rows in the index, its `aggregates/<term>/`.
  Another term's case files are not opened. What is a list and not a rate is
  rewritten whole — the index, the two CSV downloads, `meta.json` (`runs` maps each
  analysed term to its run), `index/decisions.json`. It refuses, before writing, a
  `cases/` directory and an index that disagree; it used to empty the directory and
  so could not leave a stray.
- **`analytics.*` take the term**, and `gov_defeats` reads the coalition off the day
  of each vote.

A re-export of the closed term rewrote all 2,568 case files with nothing in them
changed: the eight parties inside `actual` came out in the row order of a rebuilt
`party_positions.parquet`. The export now writes them in one fixed order. The
committed 2022–2026 files still carry the order of the build they came from — the
day that term is exported again they change once, in order only. There is no reason
to export it again: `export-site --run-id term2026-v1` does not touch them.

**A term on the site is in one of three states**, and `site/src/lib/votes.ts` names
them: it has votes (`termsWithVotes`), some are analysed (`analysedVotesOf`), or
enough are analysed to print a share (`termsWithRates`, `RATES_FROM = 200`). The
sitting term is in the first from its first vote — a vote page then lists how the
parties voted and says the comparison is made a closed month at a time — and the
comparative pages (`/analys/<term>/`, `/parti/<code>/<term>/`) are built only for
the third. In between, a party's card says how many votes are compared and nothing
about commitments — no percentage and no tally: one vote in eight gave a party an
explicit commitment in 2022–2026, so the 14 votes of a first month are about two
per party. 200 is also where `default` moves, so the site changes its mind about a
term once.

The card did show a tally at first ("2 of 3 explicit commitments voted against"),
on the thought that a count is honest where a share is not. Reading the first month
before release (decided by the user, 2026-12-04): C had the only nonzero tally of
the eight parties and it was two readings. One was KU9 p.1, a constitutional
package — abortion protection, revocable citizenship, limits on freedom of
association — where C's manifesto promises both to "tear up the opening" to restrict
abortion for foreign citizens (→ No) and to protect abortion in the constitution
(→ Yes, how it voted); the model called it explicit, high confidence, No, weighed
the same pledge the other way for L, and flagged the package only on V's decision.
The other was KrU3 p.3, tiered `explicit` for C while L and S, citing the same
arm's-length principle, were `inferred`. Three parties read "0 of 0". Both
decisions stand on their vote pages as the model made them, quotes and all — a
single decision is not edited or re-run. **Open: a vote that can only be adopted or
rejected whole** ("Vilande förslag": KU4, KU6, KU9 p.1) puts several things to one
vote, and a plan can be for one part and against another, as with the motion
bundles; whether such votes are comparable is undecided.

Two things went wrong the day the first analysed month was exported, neither raised
by anything:

- **An aggregate on disk is not a share on a page.** `aidag aggregate` writes a
  term's files from its first month, and the pages that exist for every term with
  votes asked only whether the file was there: a topic page printed "33%" for one
  vote in three, the term page and the list of terms "20% of explicit commitments
  broken" for two in ten, each beside links to `/analys/<term>/` and
  `/parti/<code>/<term>/`, which are not built below the floor (126 dead links on
  22 pages). Those pages, and the party page, read through `votes.ts`
  `ratesOf(name, term)`, null below `RATES_FROM`; `gov_defeats` is a list of votes,
  counted and never divided, and is the one aggregate they read directly. The site
  suite holds both.
- **A vote with no analysis is waiting for its month, or will never have one — the
  page has to say which.** "Not made for this vote yet" stood on five votes that
  cannot be compared, three of them in the closed term. `export-site` writes
  `site/src/data/index/uncompared.json` (votering_id → `contradictory_bundle` |
  `no_nej_side`) from `data/results/casemeta/p6-undecidable.json`, listing only
  votes without a decision, and `PartyPlanList.astro` picks one of three sentences.
  So run `aidag undecidable-report --write` before the export when casemeta changed:
  the committed file had ten cases against five real ones, and
  `tests/test_multiterm.py::TestAVoteWithoutAnalysisSaysWhy` now fails on that.

**Open: the document pages index one term's citations.** `build-anchors` is per run
and the site holds one index — `full-v4`'s. Exporting another term's run leaves it
standing and says so (writing over it would take every citation panel of 2022–2026
off the document pages; merging the two would count two Riksdags on one line). The
counts on `/dokument/…` and the party pages therefore name their term, a term's
manifesto is listed as "the plan for 2026–2030" where the others carry a count
(`data.ts` `manifestoTermOf`), and the per-term index is the next piece of work.
`tests/test_multiterm.py` holds all of this.

### Keeping the sitting term current

Two speeds (`docs/plans/multiterm-ui.md`, "Operating process"): the votes as facts
whenever they are fetched, the comparison with the plans one closed month at a time.

```sh
# facts — no run needed. Every stage of 2026–2030 runs on the term's model
# (claude-opus-5-5): pass  model: "claude-opus-5-5"  to each workflow — and
# loaderModel where the script has a manifest loader — and
# --model claude-opus-5-5  to each ingest. In this order: casemeta reads the
# reservation summaries, the analysis reads casemeta.
uv run aidag fetch-votes && uv run aidag fetch-cases && uv run aidag build-cases
uv run aidag fetch-reservations && uv run aidag reservations-prepare
uv run aidag casemeta-prepare
uv run aidag translate-prepare --run-id term2026-v1 --kind cases
uv run aidag effects-prepare                                            # the card
uv run aidag build-worldstate                                           # appends; see below
uv run aidag export-site --run-id term2026-v1 && uv run aidag export-effects

# analysis — the month that has closed, on the model the term registers
uv run aidag agent-prepare --run-id term2026-v1 --group 60 --batch-size 3000 --until 2026-11-30
#   ...prints the Workflow({ scriptPath: "scripts/grouped_batch_workflow.js", ... })
#   line with the term's model and effort (claude-opus-5-5 / high) — run that line
uv run aidag agent-merge --run-id term2026-v1
uv run aidag agent-ingest --run-id term2026-v1 --input <merged> \
    --batch-id claude-code-workflow-p6-opus55
#   then the citation passes above, `verify simulate`, `aggregate`, the stance
#   recheck, `translate-prepare --kind decisions`, and the export again
```

- **Every agent of 2026–2030 runs on `claude-opus-5-5`** — summaries, casemeta,
  translations, cards, the stance recheck and the manifest loaders, not only the
  plan-vs-vote agents (decided by the user 2026-12-04). The texts of 2022–2026
  stay as they were made: summaries and translations by `claude-haiku-4-5`,
  casemeta by `claude-sonnet-5`, cards by `claude-sonnet-5-5`. So "the model
  that built the layer" below, in the translation section and in the workflow
  scripts' comments is the rule for *topping up 2022–2026*, not for the sitting
  term. Each record carries its model, so the two are told apart in the data.
- **The model is read from the registry at every step, never typed.**
  `terms.reader_of_run` feeds the line `agent-prepare` prints, the manifest (the
  workflow refuses to run it on another model, before any agent starts),
  `agent-ingest` (no `--model` needed; any other model is refused for a registered
  run — its old default was `claude-sonnet-4-6`, so a forgotten flag booked a batch
  under a model that never saw it) and `verify simulate` ("every decision was made
  by the model the term registers"). With two terms on two models, the id that was
  right for the last term is a valid id and the wrong one.
- **`agent-prepare` holds back a vote with no casemeta record** and says which: the
  p6 `<arende>` is built from that record, so before it exists the render is the p5
  block and `p6_decidable` is false. That message is separate from "no
  counter-proposal", which is final.
- **`build-worldstate` only appends** (`worldstate.append_only`). A decision was
  reached under the `<laget_i_landet_och_omvarlden>` block its date rendered that
  day, and the sources revise their history — KI's barometer by ±1.9, the GDP
  indicator by ±0.4, asylum counts, an edited Wikipedia year page — so a plain
  re-fetch rewrote the context of committed decisions with nothing raised. Standing
  rows stay, in place (events tie-break by position). `--rebuild` replaces both
  files and belongs with a new run of a whole term. Checked when 2026/27 came in:
  all 164 older vote dates render the same block.
- **The government line of that block reads the registry**, caretaker periods
  included: November 2026 renders "Regering: Ulf Kristersson (M+KD+L), stödparti:
  SD, övergångsregering sedan valet". No 2022–2026 vote falls in a caretaker
  period, so older prompts did not move (`verify prompts`).
- A government that is elected and not yet in office carries `start_planned` on its
  row, and the site says "is due to take office". The day it has taken office and a
  source says so: take the flag off the row, move the open term's `as_of` to the day
  of the check, then `uv run aidag export-terms`. The export alone changes nothing —
  it speaks from `as_of`, not from the wall clock, so the same registry writes the
  same bytes on any day. Kristersson II: done 2026-12-05, for 4 December.

### Votes, decisions, and what kind of decision

A reader does not think in voteringar. The Riksdag decides a *betänkande*, and the
votes are the contested points inside it — 2,568 votes in 883 reports.
`site/src/lib/votes.ts` groups them at build time into `Decision`, and every list on
the site that is not the search itself is a list of decisions. Chamber totals are
counted from the per-seat array, which includes members sitting outside every party
group; summing the eight party rows turns a 148–147 result into a tie.

**A decision's kind is read off the documents on the table**, from
`site/src/data/index/decisions.json`. Two shorter routes were taken first, and both
were wrong in a way nothing raised:

- *The strongest `meta.type` among its votes.* That field says what each **vote** was
  about, and the votes in a report on a government bill are mostly on the
  opposition's counter-motions — the bill itself often passes without a division. 173
  bill and budget reports came out as "motions", among them ones whose own summary
  opens "Riksdagen sa ja till regeringens förslag".
- *The `references` list on the case.* `build_cases.extract_references()` stops at 20
  with the motions listed first, and 355 of the 883 reports treat more than that —
  so the one proposition falls off the end. 18 bills and 29 government communications
  were still missing. (`corpus._references_by_case` avoids the same list for the same
  reason.)

`export_site.decision_documents()` counts the list in full from
`data/raw/dokumentstatus/`. That tree is local-only: where the directory is absent the
committed file is left alone and the command says so, while one missing report inside
a directory that *is* there fails the export. A `skrivelse` shares `ref_dok_typ: prop`
with a bill and only the document name tells them apart. Budget reports are told
apart by title, since the budget bill is a proposition like any other.

```sh
uv run aidag export-decision-docs     # index/decisions.json alone; also part of export-site
```

The site suite checks the result against a source the rule never reads: no decision
typed as motions, government report or other may carry a summary that says
"Riksdagen sa ja till regeringens förslag". 2022–2026 divides 320 bills / 40 budget /
123 government reports / 394 motions / 6 other, pinned because the term is closed.

### Routes

| Swedish (canonical) | English | |
|---|---|---|
| `/` | `/en/` | the sitting Riksdag, latest decisions, entry points |
| `/fall/` | `/en/cases/` | vote browser — term picker, grouped by decision |
| `/fall/<id>/` | `/en/cases/<id>/` | one vote |
| `/beslut/<dok_id>/` | `/en/decisions/<dok_id>/` | one report and its votes |
| `/amne/` · `/amne/<slug>/<term>/` | `/en/topics/…` | topics, one term at a time |
| `/parti/` · `/parti/<code>/` | `/en/parties/…` | the parties now; a party across terms |
| `/parti/<code>/<term>/` | `/en/parties/<code>/<term>/` | a party's full record for one term |
| `/mandatperiod/` · `/mandatperiod/<term>/` | `/en/terms/…` | a Riksdag: seats, government, what it voted on |
| `/analys/<term>/` | `/en/analysis/<term>/` | the comparative analysis of one term |

- `/analys/` (term-less) renders the default term and declares `/analys/<default>/`
  as its canonical, so `astro.config.mjs` filters it out of the sitemap — a listed URL
  that points away from itself is the same contradiction as a listed `noindex`.
- Topic slugs differ by language (`/amne/utbildning/…` ↔ `/en/topics/education/…`) and
  live in `site/src/lib/topics.ts`. `SLUG_PAIRS` in `i18n/ui.ts` translates the section
  *and* the topic, and the sitemap builds its hreflang pairs through `canonicalSlugs`
  from that same table — the hand-kept copy in `astro.config.mjs` is gone. A policy
  area with no slug has no page in either language; the site suite fails on one.
- The vote browser fetches `/data/votes/<term>.<lang>.json`, an Astro endpoint built
  from `votes.ts` (~1 MB per term and language). `public/data/cases-index.json` is no
  longer fetched by any page **but is linked from `/om/` as open data** — it stays.
- Page-specific prose is written inline per language (`sv ? '…' : '…'`). Only labels
  shared across pages go in `ui.ts`, whose test demands key parity and no Swedish
  left in an English value.

### The vote page — one place for each thing

`/fall/<id>/` reads top to bottom as: what the vote decides, how the Riksdag voted,
each party's plan beside its vote. It was nine screens and is three, and the length
came from saying things twice. Before adding a block, check it is not one of these:

- **The parties are one list** (`components/PartyPlanList.astro`), a row per party
  that opens to the reasoning and quotes. It replaced a six-column table and, 1,400px
  further down, eight cards whose heads repeated the table's rows. `id="vote-<code>"`
  on a row is the share box's "link to one party's vote"; the list's script opens the
  row such a link lands on. An open row leads with the decisive quote and keeps the
  others one click in — `i` stays the citation's own index throughout, because the
  English pairs with the Swedish by position.
- **A closed row carries five things and no prose**: the party, the plan, the vote,
  the verdict in words and the evidence tier named in full. Member counts,
  confidence, the party's own reservation and the programme-override note are
  labelled facts inside the opened row. The first sentence of the reasoning used to
  sit on the closed row, clamped to one line — eight sentences cut with "…" read as
  eight broken ones. Don't put a sixth signal back on the row. A decision's `flags`
  are said as sentences there too (`FLAG_TEXT`): four are set by code and mean one
  fixed thing each; the other 100 values are the model's own notes, in Swedish, and
  are shown as written and attributed to it. The page used to print the raw codes.
- **Grid columns there are sized to their longest content, not `minmax(0, 1fr)`.**
  A `nowrap` chip in a zero-minimum column is cut by the card's edge instead of
  wrapping, which is how the evidence label was cut off at around 900px. Below
  960px the row stacks; below 680px the tier takes its short label; below 520px the
  verdict is its glyph alone. The decision card (`VoteEffects.astro`) follows the
  same thought: its rows read top to bottom, label above text, with no label column
  taking width from the text.
- **The figures stand once**, in the result card beside the explanation, with the
  chamber in the same card. The effects card says "won" / "lost" per side and no
  numbers; the chamber draws no colour key there (`legend={false}`), the vote bar
  above it being the key.
- **What Yes and No mean heads each side of the brief** on a vote the effects card
  has not reached. The separate "What do the votes mean here?" card is rendered only
  when a vote has neither.
- **The formal wording, the share box and the list of treated documents are folded.**
  The formal wording opens by default only on a vote with neither card nor brief,
  where it is all the description there is.

### What a vote decides — the lines on the card

"Before the vote / Yes means / No means" (`pipeline/aidag/effects.py`,
`components/VoteEffects.astro`) is written by a model from the vote's own section
of the committee report. **Display only**: these lines name what a side wins, and
nothing here may reach the analysis agents. Three layers, kept apart on purpose:

- **The kind of decision is read by code** (`effect_kind`, `relate_kinds`) — a law,
  a request to the government, nothing changes. Nine votes in ten are a Yes to
  rejecting motions and nine counter-proposals in ten are a `tillkännagivande` that
  changes no law by itself; a model is not asked to decide this.
- **Every line carries one to three sentences copied from the report**, and
  `validate_record` settles what code can: each stands word for word inside one
  paragraph, in a part of the report that can carry that line.
- **A second model, shown only the line, its sentences and the vote's heading**,
  says whether the sentences state everything the line says. A substring test
  cannot know that: with one sentence allowed per line, 26 of the first 55 lines
  said more than their sentence and every one passed it. A vote is exported only
  when every line passed, as written.

```sh
uv run aidag effects-prepare [--limit N]          # request files, 5 votes each
#   Workflow({ scriptPath: "scripts/effects_batch_workflow.js",
#              args: { kind: "write", reqDir, outDir, prefix: "batch-NNN-", count, from } })
uv run aidag effects-ingest --input <outDir> --model claude-sonnet-5-5
uv run aidag effects-prepare --refused            # kind: "refused" — the code checks' reasons go back
uv run aidag effects-check-prepare                # kind: "check"
uv run aidag effects-check-ingest --input <outDir> --model claude-sonnet-5-5
uv run aidag effects-prepare --repair             # kind: "repair", then effects-ingest --repair
uv run aidag effects-revalidate [--withdraw]       # stored records against the code checks as they stand
uv run aidag effects-status                       # trust this, not the workflow's count
uv run aidag effects-audit-prepare --sample 300   # a second reading of passed lines (kind: "check")
uv run aidag effects-audit-report --input <outDir> [--apply --model claude-sonnet-5-5]
uv run aidag export-effects                       # site/src/data/index/effects.json
```

A workflow that dies mid-run (usage ran out once, 293 of 470 files in) needs no
resume: ingest what was written and prepare again — only what is missing goes out.

2022–2026 stands at 2,567 of 2,568 votes with a card, 7,099 lines. The one without
is 2023/24:SoU22 p.1, whose report has no section for the vote; `effects-prepare`
holds it back and says so every time. A whole term cost some 65M subagent tokens:
20k a vote to write, 1,600 a line to check, and 3% of lines through a repair.

Things here that failed without raising anything, each with a guard now:

- **A checker can stamp its whole file `supported`.** On the first run of the check
  as a workflow, one agent of ten wrote a script marking all sixty of its items
  supported and reported sixty judged. Most lines do pass, so nothing in a verdict
  file tells a read line from an unread one. `check_prepare` therefore plants lines
  whose answer is known — a real line with sentences from another report that share
  no long word with it — and `check_ingest` refuses, whole, any file that passes or
  skips one. A file with no record of what was planted is refused too
  (`--unguarded` overrides, and says what that means).
  Planted lines do not catch the second way to cut the corner: a checker that read
  its file, found both planted lines, and filled in the other fifty-seven with a
  loop — one claim each, the whole line, `stated: true`. The shape does: judged
  line by line, at most two thirds of a file's lines come back unsplit; scripted,
  all of them (`UNSPLIT`). An agent's own "60 judged" is not evidence either way —
  both scripted runs reported the full count. `effects-audit-prepare` /
  `effects-audit-report` give the remaining number, how often a second reader
  holds a line the first one passed: 13 of 300 (4.3%) on the first 4,679 passed
  lines — a name the quoted sentence only points at, a detail from the text
  around it, "skulle kunna ha ansvar" told as "med ansvar". The report stores
  nothing unless given `--apply`, which holds those lines for repair; a second
  reading can take a line off the site and never put one on.
- **A refusal by the code checks is a claim about the writer, so check the rule
  first.** Three were mine: the "a request says who is asked" pattern was
  case-sensitive and refused 70 of 1,465 records that open "Regeringen ombeds …";
  a writer told to copy "character for character" copies our own
  "[Utskottets förslag i korthet] " label with the sentence (`_unmark` strips that
  exact prefix and repairs nothing else); and a helper file an agent left beside
  its result — one record saved as its own JSON — was read as `{"cases": …}` and
  stopped the ingest of 755 others. With those fixed the code checks refuse 1% of
  records. When a reason dominates the refusals, read ten of the refused lines.
  The rest were the reading of the report's headings, which decides whose voice
  a paragraph is in. 20 sections set "Gällande rätt" one step *below*
  "Motionerna" though they are siblings, so the law was zoned as a proposer's
  account of it (`_BACKGROUND_RE` reads those headings by their own words);
  some reports set "Utskottets ställningstagande" in a body style, or have no
  heading styles at all (`_STANDARD_HEAD_RE` — and recognising "Motionerna"
  alone is worse than recognising nothing, because the unstyled "Gällande
  ordning" after it then stays a paragraph); one sets a 354-character paragraph
  in a heading style. Every one of the nine records refused twice was right.
- **A stored record was validated by the reading of that hour.** Correcting the
  reading can also turn up a record that only the fault let through: one quoted
  "Motionerna Lawen Redar m.fl. (S) vill …", a heading our own joining had glued
  to the paragraph under it. `effects-revalidate` holds every stored record to
  the checks as they stand; `--withdraw` sends the failures back to the writer.
  Run it after any change to `paragraphs`, `sections`, `render_section`,
  `section_lines` or `validate_record`, and before `export-effects`.
- **A verdict belongs to the instructions it was reached under.** `CHECK_VERSION`
  is stored on every verdict and an older one counts as none. Version 2 gave the
  checker the vote's heading (version 1 held some lines for naming the vote's
  subject and passed others that did the same) and stopped a view passing as a
  fact — "utskottet anser att X" is not "X". It held 16 of 598 lines that version
  1 had passed. Bump it whenever `CHECK_INSTRUCTIONS` changes what passes.
- **A repair may not touch a line that passed** (`_keep_passed`), and it is told to
  keep plain words: asked to match a sentence, a writer swaps "automatiska
  hastighetskameror" for the report's "ATK-kameror".
- **The link to the Riksdag's report is built by the pipeline, against the page.**
  `fragment_for` takes the words from the published paragraph and uses only
  stretches with no soft hyphen, and only words whose *first* occurrence on the
  page is in that sentence — a browser stops at the first. The first cut built
  every link from the sentence's first five and last four words on the site side:
  one sentence in ten got no link, and 121 of 1,020 links opened the report at the
  summary with everything down to the sentence marked. `site/src/lib/data.ts`'s
  `fragmentOf` only encodes what it is handed; do not move the choice of words back.

Text fragments are not applied to a navigation an extension starts, so a link
"that does nothing" under browser automation proves nothing. Click a real link.

**Open: the quote links on a vote page still choose their words on the site side.**
`quoteFragment` takes the first and last words of the quote and has no page to look
in. Measured on the sitting term (2026-12-04): 10 of 390 links open at an earlier
paragraph that begins with the same words — "Sverigedemokraterna går till val på …",
"Vi vill bygga ett samhälle …" — and mark everything from there down to the quote.
The deep-link sweep in `site/tests/corpus.test.mjs` asks only whether each term is
on the page, so it passes them. The fix is the one the card got: the export picks
the words against the page (`fragment_for`) and writes them on the citation.

The reports come from `data/raw/betankande/` (local-only, 883 files). `export-effects`
never fetches: where a report is absent its sentences are exported without a link.

---

## The document corpus — extraction, `frozen/`, anchors

23 of the 40 corpus documents (8 valmanifest + 15 partiprogram — the cited ones) are
extracted from cached PDFs into **blocks with stable ids**. The other 17 (16
budgetmotion + Tidöavtalet) keep their original flat text *and* their original
rendering path.

```
data/corpus/
  pdf/<slug>.pdf            source bytes, committed (23 files, 24 MB) — extraction never fetches
  frozen/<slug>.txt         pre-extraction text, all 40 — serves prompt_version < p6
  blocks/<slug>.json        {slug, source, pages, dropped, blocks: [{id, role, page,
                            size, bold, text}]} — 23 files, 9,352 blocks. `source` is
                            `pdf` except valmanifest-2022-c (`text`, no PDF text layer);
                            `dropped` is the running-header audit trail
  <slug>.txt                derived FROM the blocks; what agents read and verify checks
  known-unrecovered.json    12 quotes / 119 citations the geometry cannot recover
```

Roles: `h1 h2 h3 para bullet label toc caption unreadable`.

**The numbers in this section are the 23 documents full-v4 cites, and those are
pinned** (`extract_corpus.PINNED`): their extraction is byte for byte what the
committed citations were verified against, and every rule added since is behind
`docx.extract(revised=True)`, which they never take. The corpus is now 50 documents,
33 of them extracted: two second documents (below), and the eight 2026 manifestos, which came in for the sitting term
(`data/corpus/pdf/valmanifest-2026-*.pdf`), with SND's own text rendition kept in
`data/corpus/rendition/` as the yardstick for the ±5% prose-word check — `frozen/`
has no copy of a document no earlier run was served. A manifesto belongs to a term:
`corpus.manifesto_year` reads it off the vote's riksmöte, and a `context_key` for any
year but 2022 carries `m<year>`, so the keys of committed runs did not move.

What the revised reading does, each found in one of the eight and held in
`tests/test_extract_corpus.py::TestRevisedReading`:

- **A list marker set in a symbol font opens an item.** KD sets each pledge behind a
  SymbolMT arrow on a line of its own. Read as text it is an "à" on the end of the
  item before; dropped, 112 pledges ran into paragraphs of 1,250 characters.
- **A bullet set as its own run joins the line beside it** (M, 325 of them).
- **A bold opening line stays with its sentence** (S: 52 pledges were cut after the
  bold first line, some inside a word).
- **Control characters are stripped before `normalize()` sees them** — two U+0007 on
  a line read as a broken display font and cost S thirteen lines.
- **A refrain is not a running header.** MP opens fourteen pledge lists with "Sverige
  vinner på att"; four fall in the top tenth of a page and repeat, which is furniture
  by position and repetition. A line now also has to stand in the margin on more
  pages than in the body. `mid_clause_cuts` leaves a verbatim-repeated line out for
  the same reason: a cut is a piece of one sentence and cannot recur.

Known and left: C's and L's printed contents lists, and the five pages of contents
that open M's action programme, are set as ordinary headings and paragraphs and
stay on the page (`KEEPS_A_PRINTED_LIST`); SD's September manifesto loses the number
of two of its 68 reform headings to a block of its own ("Statliga psykiatrihem" for
"1. Statliga psykiatrihem"); a few paragraphs open lowercase at a column
or page break (M 9, L 10, S 3); SD has one "EUsamarbete" from a hyphenated line end.

**Two parties' plan is two documents of one kind, and one term is read against
both** (`config.PLAN_SUPPLEMENTS`, 2026-12-04). Checking each party's documents
against SND's own listing and the parties' sites found the corpus current in every
case but two:

- **M's party programme is two documents by the party's own account** — the
  action programme adopted in Västerås on 23–26 October 2025 "utgör tillsammans
  med idéprogrammet Moderaternas partiprogram". The corpus held the idéprogram
  alone. `handlingsprogram-m-2025`: 85 pages, 685 blocks; M's agent now reads
  56,167 words where it read 26,570.
- **SD went to the 2026 election on two texts with no sentence in common**: the
  July "Valplattform", which SND files and `valmanifest-2026-sd` holds, and the
  "Valmanifest 2026" of 7 September, 68 numbered reforms.
  `valmanifest-2026-sd-september`: 19 pages, 292 blocks.

A second document is served when three things hold — the party, the date, and
**the term** (`corpus.supplements_at`), and the third is not derived from the
other two: a term is listed when its run was decided with the document.
2026–2030 is; November was re-run for M and SD the day the texts came in (26
decisions). 2022–2026 is not, and is not re-run (the user, 2026-12-04, "at least
for now"): M's 755 decisions on votes from 26 October 2025 stand as read against
the manifesto and the idéprogram, `/om/` says so, and a rule by date alone would
have told `verify simulate` and the document pages that they were shown a text no
agent of that run saw. `TestSecondDocuments` holds both terms.

What a second document of a kind touches, each found by following one citation
through and none of it raised by anything:

- **The agent cites a kind, not a document** — the schema names kinds, and a kind
  of its own for one party would change it for all eight. The second block carries
  the same tag with `del="handlingsprogram"` / `del="valmanifest 7 september"`,
  after the first of its kind. The role text is unchanged; p6 is one prompt.
- **`{kind: text for ...}` keeps the last of a kind.** `verify simulate` and
  `repair-citations` both built what a party was shown that way: every quote from
  the first document would have failed as invented, or been rewritten as a
  paraphrase of the second. Both read `corpus.texts_by_kind`.
- **Which of the two a quote stands in is decided by the quote**
  (`migrate_quotes.resolve_slug(kind, code, datum, quote)`): the second document
  when its text holds the quote and the first one's does not. `anchors`,
  `migrate-quotes` and `repair` pass the quote; the export writes the answer on
  the citation as `doc` (`export_site.second_document`), only where it is the
  second document, so no file of 2022–2026 changes. The site has no text to look
  in: `citationDocSlug` takes `cit.doc` and decides nothing.
- **`context_key` carries a marker** (`hp2025`, `vm0907`), so a party's cases with
  and without the text never share a system file.
- **A party whose documents changed is re-run on every vote of the term, and only
  that party**: `sim-prune --run-id <run> --case <vid>… --party M --party SD`. The
  prune takes the English translations *and the stance-recheck verdicts* of what it
  removes — both are keyed on the cid and "done" means "cid present", so a verdict
  left standing is reported as the check of the decision that replaces it, and
  that decision is never issued to a judge.
- **On the site** a second document is its term's plan and no other's
  (`data.ts` `planTermOf`, from `meta.plan_supplements`); the programme in force
  reads "N votes · also the plan for 2026–2030", because with only the manifesto
  labelled "the plan" the list said the sitting term was read against one document.

Re-running November moved 5 of the 26 readings, all of them low-confidence
inferences and none of the five explicit ones; 18 of M's 48 quotes come from the
action programme and 13 of SD's 50 from the September manifesto. One run of each,
so how much of that is the text and how much is a second reading of the same
prompt is not measured.

What was looked at and left out: S's "Valplattform" of February 2026 (four pages,
superseded by the September "Valprogram" the corpus holds), the "Valplattform
2026" on centerpartiet.se (Region Jönköping's), and V's short manifesto of 8
September 2026, which was not found on the party's site.

A search engine's summary dated SVT's November 2019 reports on SD's new
principprogram as 2025. Open the article and read its date before believing a
party has adopted a new programme.

**`frozen/` is a version split, not a fallback.** `corpus._text()` reads `frozen/`
whenever `prompt_version < "p6"` — full-v2 (p4) and full-v3 (p5) were generated from
those bytes, and `verify simulate` checks every citation is an exact substring of what
the agent was shown, so a re-extracted file served to an old run fails citations that
were never wrong. There is deliberately **no** "use `frozen/` if it exists" rule: all 40
are frozen, including the 17 nothing touched, so the version test alone decides the
directory and cannot be wrong about which files moved.

Furniture is stripped by position *and* repetition, and position has two forms:
the top/bottom tenth of the page for upright text, and the left/right tenth for
**rotated** text (`docx._in_margin`). The second exists because `valmanifest-2022-m`
runs "Valmanifest 2022" up the outer edge of all 39 inner pages, vertically centred
(y 0.448–0.552) where the band rule cannot see it — 39 copies of the document's own
title were reaching the reader as `caption` blocks in the body. Rotation is required
for the margin test: upright text at x<10% is the left edge of every line on a
single-column page. The same document's rotated 2012–2018 chart tick labels sit
mid-page and survive, which is what the margin condition buys.

`merge_drop_caps` puts a chapter initial back on its paragraph. `partiprogram-m-2021`
opens 18 chapters with a letter at 186.5pt against a 10pt body, which arrived as 18
`h1` blocks reading "M", "P", "V", "E" — and left the paragraph beside each starting
mid-word ("oderata Samlingspartiet verkar…"). The cap is paired by page (the first
`para` on it that begins lowercase, which nothing else does), and whether a space goes
back is decided by the document's own vocabulary: the joined form unattested AND the
fragment attested as a word elsewhere means the cap was its own word ("I" + "ett"),
otherwise it was the word's first letter ("M" + "oderata"). Either signal alone gets a
case wrong — see `TestDropCaps`.

**Known and not fixed: justified rivers read as gutters.** The narrow measure a drop
cap forces is justified, and its inter-word gaps line up vertically into channels that
`detect_columns`' XY-cut takes for a gutter — so m-2021 p3 yields "Moderata" and
"Samlingspartiet verkar…" as two blocks, plus a stray "och". It is the same page as
the drop caps but a different defect, in the column detector rather than the roles,
and fixing it means touching the gutter rule that every two-column page depends on.

**Extraction is offline, and no LLM is in this path** — a model that paraphrases a party
programme is a credibility failure for this project, so structure comes from font
metrics and geometry. `docx.py` does the work (`read_lines` → `strip_running` →
`detect_columns` → `split_blocks` → `style_clusters`/`assign_roles`) via PyMuPDF;
`extract_corpus.py` drives it and derives the `.txt` from the blocks so text and
structure cannot drift. `fetch_corpus.source_pdf_bytes()` raises `FileNotFoundError`
rather than downloading, so a re-extraction can never silently pick up a newer edition
than the corpus was built from.

**The passes are ordered, and re-running one alone is wrong:**

```sh
uv run aidag citation-audit   --run-id full-v4 --out data/interim/audit/before.json
uv run aidag extract-corpus --force              # blocks + derived .txt (23 documents)
uv run aidag migrate-quotes   --run-id full-v4   # committed quotes → new bytes (citat_migrerat)
uv run aidag repair-citations --run-id full-v4   # model paraphrases        (citat_korrigerat)
uv run aidag citation-audit   --run-id full-v4 \
    --baseline data/interim/audit/before.json --check-translations
uv run aidag build-anchors    --run-id full-v4   # quote → block index
uv run aidag verify simulate  --run-id full-v4   # and --run-id full-v3 — both must be green
uv run aidag export-site      --run-id full-v4
```

- `extract-corpus` **skips any slug whose block file already exists** — on this repo all
  23 do, so without `--force` the whole step prints "blocks exist, skipping" and the
  passes below then run against unchanged blocks. `fetch-corpus` will not rewrite these
  23 `.txt` files at all, `--force` included: they are derived from the blocks, and only
  re-extraction regenerates them. `--force` is ignored for the **cached PDFs** under them
  too (`fetch_corpus._fetch_pdf`) — refreshing those would leave the block file describing
  an edition no longer on disk. Re-pinning an edition means deleting
  `data/corpus/pdf/<slug>.pdf` first, then the whole pass order below.
- `migrate-quotes` records *the corpus changed*; `repair-citations` records *the model
  paraphrased*. Running them the other way round attributes an extraction fix to the
  agent. Both leave the original in a sidecar (`quote_fore_migrering`,
  `quote_ej_verifierad`) and never blank a quote silently. All four passes **refuse a
  `--run-id` that globs no shards** (`citation-audit` and `build-anchors` too): a run with
  nothing to do and a typoed one print the same zeroes, and a skipped migration makes
  repair book the corpus move as a paraphrase — while an empty run is *aligned with
  everything*, so the audit would pass the one check that has no other error path.
  `migrate-quotes` also **exits non-zero on an unresolved citation** — one naming a class
  it serves that dates to no edition, i.e. a `votering_id` missing from `cases.parquet`.
  The write stands and the report prints first; it is the pass *order* that has to stop,
  because repair reads the same blank date and blanks the quote as `citat_ej_verifierad`
  (an ingest gap booked as the model inventing it), and `build-anchors`' own guard cannot
  fire afterwards — by then the quote is blank, and `anchors.collect` excuses blanks
  before it resolves a slug. full-v4 reports 0.
- `build-anchors` is keyed on the **quote** — offsets are derived at build time, so
  re-extraction re-runs the locator instead of breaking links. It **fails** on any quote
  that neither resolves nor is blank/`citat_ej_migrerat`, before writing anything.
- `citation-audit` exists because `repair-citations` can *remove* citations while the
  English translations pair **positionally** (`export_site.py` → `PartyPlanList.astro`): a
  decision whose citation list changes length renders the wrong English quote against
  the wrong Swedish one, with nothing raised anywhere. Snapshot before, diff after — and
  the command **exits non-zero** when the diff is misaligned or `--check-translations`
  finds a gap, so the pass order stops instead of exporting past the one failure that has
  no error path of its own.
- `known-unrecovered.json` is consulted by both `migrate-quotes` and `repair.py`: a
  listed quote is never fuzzy-rewritten. Offered to `best_span` all 12 score > 0.75 —
  against the *neighbouring column*. `tests/test_docx.py::TestKnownUnrecovered` fails if
  the list grows or if a listed quote starts resolving.

**Site side.** `export-site` also writes `site/src/data/corpus/{blocks,anchors}/`
(inline counts, tiers and spans) and `site/public/data/anchors/` (the per-vote ref rows,
fetched only when a panel is opened — 8.3 MB that never loads with the page).
It also writes `site/public/data/anchors/cases.json` — votering_id → `[sv, en]` title,
2,565 rows, 443 KB — so a citation panel can say what each citing vote was *about*
rather than only when it happened. One shared file, not one per document and not a
column on the 78,414 ref rows: a vote cites ~30 lines across the corpus, and the
browser caches this across all 23 document pages. It is written only when `run()`
passes `case_titles`; `export_blocks_and_anchors()` called without them (every test)
leaves it alone.

`doctext.renderDoc()` renders from blocks when the slug has them and falls back to
`formatCorpusDoc()` for the other 17. `groupBlocks()` rejoins paragraphs the extraction
cut: presentation only, and load-bearing — one `<p>` per block breaks 56 `#:~:text=`
deep links, because the browser's fragment matcher will not cross a block boundary.

**The block path drops the printed contents list and undoes all-capital titles.**
Both are typography, both are stated in the page's own reading note, and both are
`renderDoc()`-only — `groupBlocks()` stays byte-faithful, which is what keeps "the
rendered text is the text the agents were served" a real test rather than one that
covers whatever the rendering happens to produce.

- **`toc` blocks go** (281 across 10 documents), with the "Innehåll" heading over
  them (8). The sticky rail is the same navigation built from the same headings.
  Safe because *no* citation lands on a `toc` block and no located span overlaps
  one — `site/tests/corpus.test.mjs` holds both at zero so the day one does, it
  fails there instead of a cited line quietly vanishing with its votes. The other
  9 documents set their contents as ordinary headings and paragraphs and **keep**
  them: the rule that would reach them ("an entry repeats a later heading") was
  measured and stops half-way through `partiprogram-c-2013`'s list while eating
  `partiprogram-sd-2019`'s real first chapter heading.
- **All-capital titles are sentence-cased** (109 blocks) from a **corpus-wide**
  casing lexicon — `Sverige` is capitalised 858 times in these documents' own prose
  and never lowercased, `vid` is lowercased 286 times, `EU` appears 574 times in
  capitals. Nothing is guessed: a word the corpus does not attest falls to
  lowercase, and a block that is one short word (`OSSE`, `HBT+`, KD's glossary) is
  left alone rather than turned into "Osse". Per *group*, not per block, or a title
  set over two lines gets a second capital mid-sentence. Per-document lexicons were
  tried first and are not enough — `valmanifest-2022-kd` is 104 blocks and uses
  neither "vid", "bra" nor "bukt" outside its own capitals.
- 114 citations land on a capitalised heading (`valmanifest-2022-kd`'s five
  back-cover labels) and their `#:~:text=` fragments now differ from the page **in
  case only**. Text fragments are specified to match case-insensitively, so they
  resolve; the deep-link sweep pins that exact set of five so the reliance cannot
  silently spread. `\p{L}`, never `[^\W\d_]` — JavaScript's `\w` is ASCII even under
  the `u` flag, and the first cut of this rendered "VÅRT SVERIGE" as "VÅrt Sverige".

`export-site` **refuses to ship blocks and anchors that describe different
extractions**, raising `StaleAnchors` and writing nothing under
`site/src/data/corpus/`. Block ids are positional (`assign_roles` numbers them
`b{i:04d}`), so one inserted block shifts every id after it and attributes real votes
to lines nobody cited — with plausible numbers and nothing raised.
`_check_anchors_match_blocks` round-trips every anchor's quote against the block about
to ship; `_check_standing_anchors_survive` covers the no-index case (`export-site` with
no `--run-id`, or against a run whose `build-anchors` has not run) where a `--force`
re-extraction would orphan the committed index. Both run **before** the copy, because
the guard's own evidence is "the site copy differs from the source" — refusing
afterwards would leave a second export finding them equal and shipping the pair. Fix by
re-running `build-anchors --run-id <run>`, never by deleting the guard.

**The site has its own test suite**: `cd site && npm test` (`node --test`, needs Node ≥
22.18 for type stripping). It covers the block renderer and sweeps every anchor's deep
link — guarantees that live in TypeScript and Astro, where `uv run pytest` cannot reach.
It runs in CI (`.github/workflows/ci.yml`, the `site` job) but is **not** wired into the
Cloudflare build, which runs `npm ci && npm run build` only.

`aidag navigation-report --run-id full-v4` reports the citations that landed on a
heading or topic label rather than on a promise — **6 blocks, 82 votes** (83
vote-line pairs, which is the number the site shows per block). The finding is written
up in `docs/topic-label-citations.md`. The report prints three scopes because they are
three different numbers: `label_toc` (the `label`/`toc` roles alone) reads **1,176**
vote-line pairs and printing *that* would be a false claim about two parties' pledge
lists; `role_only` (every navigational role, headings included) reads **1,444**;
`navigational` — role *and* the text reading as a label, which is what the site marks —
is the 83. `site/tests/corpus.test.mjs` re-measures the last of these in TypeScript
against the committed export, so the duplicated rule cannot drift in one language only.

The text half of that last test is a **clause test, not a punctuation test**, and it has
to stay one. A heading omits its full stop by convention, so an earlier
"ends with `.!?`" version marked ten of M's and S's headline pledges ("Vi ska stoppa
mäns våld mot kvinnor") as lines that promise nothing — 96 of the 180 vote-line pairs it
then reached. `is_navigational` looks for a finite verb (`ska`, `vill`, `är`, …) or a
leading imperative stem instead; both word lists are duplicated in `anchors.ts` and must
be edited together — `tests/test_anchors.py::TestNavigationRuleIsDuplicatedFaithfully`
parses the TypeScript and fails if they diverge, because a word added on one side alone
moves neither suite's count and would otherwise go unnoticed.

`NAV_MAX_WORDS = 8` is duplicated the same way and is **measured, not a round number**.
At 9 the rule also reaches `valmanifest-2022-l`'s numbered pledges, whose blocks run
"21. Bekämpa hedersbrott och hedersförtryck. Parallella samhällen med odemokratiska…" —
two real commitments marked as promising nothing. The cost is one known miss the other
way: `valmanifest-2022-kd`'s `b0098` is a back-cover topic label like the five beside it
and goes unflagged, because the extraction fused several labels into one 9-word block.
The whole rule errs toward a missed annotation over a false claim, and this is that
trade being paid.

---

## Does the published vote follow from the citations?

p6 agents never predict a vote. They return a **stance on what the counter-proposal
demands** (`hallning`), and `promptgen.derive_rost` computes the vote in code —
`stodjer`→Nej, `avvisar`→Ja. That mapping is a **sign**, so it is only meaningful if
the agent was actually shown the counter-proposal. Gate every p6 render on
`promptgen.p6_decidable`.

**What went wrong once, so it is not re-derived from scratch next time.**
`_render_p6_arende` returns `None` when a case has no counter-proposal, and
`render_user_message` then fell through to the **p5** block — which shows no
motförslag *and* closes with the p5 question ("Hur borde partiet rösta … Ja/Nej/
Avstår?"). The p6 schema has no `rost` field, so the agent answered a vote question
into a stance field and `HALLNING_TO_ROST` inverted every answer that meant "the
committee is right". 10 of 2,539 cases, 80 decisions. On FöU14 punkt 2 both M and S
cited pro-Nato commitments, wrote *"Planen talar därför för att förslaget antas"*,
and shipped as **Nej** against a real **Ja** — which was also the whole basis of
that page's "this vote would have flipped" counterfactual. A reader found it before
any check did.

Three guards now, and they are deliberately at different layers:

- `simulate.verify_run` — every p6 stance had a counter-proposal, and `rost` is
  still `derive_rost(hallning)`. Runs under `aidag verify simulate`.
- `agent_run.prepare` — **holds out** undecidable cases and prints which, so a
  re-run cannot remanufacture the defect. Issuing them has to be deliberate.
- `casemeta.verify_casemeta` — the casemeta-side half. Its comment used to assert
  the p5 fallback "is correct for a votering with no counter-proposal"; that is true
  for p5 and false for p6, and believing it is what scoped the old check to skip
  exactly the failing class. Don't restore that reasoning.

**A punkt with no reservation usually still has a counter-proposal** — the motion the
committee proposes to reject. `casemeta.motion_demands` recovers it from the
betänkande's own "Motionerna" prose. The rule that a motion id is one the fulltext
introduces with `I motion <nr>` is load-bearing: reading ids straight out of
`forslag_text` would take the *proposition* named in the same sentence ("Därmed
bifaller riksdagen proposition 2025/26:254 … och avslår motion 2025/26:4176") for the
Nej side and invert the case.

**Three cases are undecidable in principle, not for want of data.** "Motioner som
bereds förenklat" rejects 18–39 yrkanden in one go. `casemeta.bundle_yrkanden`
recovers all of them verbatim (Bilaga 2 maps punkt→motion→yrkande, Bilaga 1 states
each one; 100% coverage) — and that is what *proves* the point unanswerable rather
than assumed: the bundle is grouped by topic, not direction, so UU15 punkt 7 demands
both that UNRWA be wound up and that support to UNRWA continue. `hallning` has no
answer there. `aidag undecidable-report --write` commits the evidence to
`data/results/casemeta/p6-undecidable.json`.

2026–2030 added a second kind, `no_nej_side`: a vote held on a single proposal
because the decision needs a qualified majority, with nothing to be for or against
(KU6 p.3, 341–1 on a main provision of the Riksdag Act; UFöU1 p.2, 310–0 on handing
administrative tasks to Nato). They are held out by `agent-prepare` for good, which
is why `agent-status --run-id term2026-v1` stays 16 decisions short.

```sh
uv run aidag undecidable-report                      # split by reason, with evidence
uv run aidag casemeta-prepare --only <vid> ...       # re-issue an already-built case
uv run aidag casemeta-ingest --input <dir> --replace # ...ingest needs --replace, or it no-ops
uv run aidag sim-prune --run-id full-v4 --case <vid> --undecidable [--dry-run]
uv run aidag sim-prune --run-id <run> --case <vid>... --party M   # that party's documents changed
```

`casemeta-ingest` is append-only and **first-wins**; without `--replace` a repair
prints "ingested 0" and looks like a no-op that succeeded. `sim-prune` separates the
two reasons a committed decision has to go: `--case` for "the prompt changed" (a cid
carries no hash of the rendered text, so nothing but the operator knows), and
`--undecidable` for a deletion that will not be re-issued.

### The recheck pass — the general case

The guards above are structural: they catch a stance with no referent. They cannot
catch a decision that saw a proper counter-proposal and still labelled the stance
backwards against its own citations. **That needs a model.** Direction in Swedish
prose does not read off the surface — "Att avslå förslaget skulle bromsa arbetet"
argues *against* rejection while containing every token of one. A regex over the
concluding sentence was measured on full-v4 at 30 hits, 2 real: **~7% precision.**
Don't rebuild it as a regex.

`aidag stance-recheck-*` (+ `scripts/stance_recheck_workflow.js`) is a blind re-derivation instead: a judge sees the same
`<arende>` the agent saw plus that decision's own citations and motivering, never its
`hallning` or `rost`, and derives the stance itself. Three separate findings —
`sign` (vote doesn't follow the evidence), `contradiction` (the motivering concludes
against its own stored stance — the FöU14 class), `ungrounded` (citations don't bear
on the demand).

```sh
uv run aidag stance-recheck-prepare --run-id full-v4 [--sample 200]
#   ...prints the exact Workflow({scriptPath:"scripts/stance_recheck_workflow.js"...}) line
uv run aidag stance-recheck-ingest --run-id full-v4 --input <out_dir> --model <m>
uv run aidag stance-recheck-status --run-id full-v4    # trust this, not the workflow count
uv run aidag stance-recheck-report --run-id full-v4
```

Grouped by **case**, not decision: the `<arende>` is most of the input and all eight
parties share it byte for byte. Two limits are real and documented in the module —
the judge is *not* party-blind and cannot be (citations are verbatim programme text
that names parties), and `hallning` is firewalled from the motivering by instruction
and **field order** rather than by construction. `VERDICT_SCHEMA`'s key order is
therefore load-bearing: `citations_bear` and `hallning` before `motivering_direction`,
or the pass becomes an echo of the prose it is meant to check.

---

## Running the English translations

The English site shows translated case texts **and** translated AI reasoning.
Missing translations fall back to Swedish silently, so a partial run looks like a
half-Swedish page rather than an error.

The committed English was translated **before** `repair-citations` ran and is not
regenerated by it, so 119 of full-v4's 120 blanked citations still carry English in
`data/results/translations/`. `translate.withhold_unverified()` therefore blanks the
English `quote` wherever the Swedish one was withdrawn — `princip` survives, being the
model's own summary and never claimed verbatim — and `PartyPlanList.astro` guards the render.
Do not remove either. It lives in `translate.py` rather than in either caller because
there are **two** exports that must both blank: `export_site.load_decisions_by_case()`
(the per-case JSON) and `coalition.compute()` (the `override_cases[].en` cards
`PartyPage.astro` renders). The blanking is not only a render guard: the same export
writes the 2,568 committed `site/src/data/cases/*.json` — and `coalition.json` beside
them — so dropping it puts the withdrawn text back into the repository in the other
language, in machine-readable form, whether or not any page renders it. (The public
`site/public/downloads/decisions-full-v4.jsonl.gz` is *not* the artifact at risk — it is
the Swedish simulation shards concatenated verbatim and carries no English at all.)

State as of 2026-12-01: **case texts 2568/2568**, **AI decisions 20520/20520** —
both passes are complete, both on `claude-haiku-4-5`, so `translate-prepare` emits
nothing today. Work appears again only when new decisions land or when units are
deleted from `decisions.jsonl` to re-run them. Always read it off the tool rather
than from this page:

```sh
uv run aidag translate-status --run-id full-v4
```

### Use Haiku — for 2022–2026

The sitting term is translated by its own model, `claude-opus-5-5`, like every
other stage of it (see "Keeping the sitting term current"). What follows is why
the 2022–2026 corpus is on Haiku and what a top-up of *that* term must match.

Translation is the one place in this project where Haiku is the right default,
not a downgrade:

- The completed case-text pass ran on `claude-haiku-4-5` — mixing models across
  the corpus is the thing worth avoiding, so match it.
- `INSTRUCTIONS` in `pipeline/aidag/translate.py` carries an explicit terminology
  glossary, so the consistency that would otherwise depend on model strength is
  pinned in the prompt instead.
- ~3x cheaper than Sonnet (~$1.5 vs ~$4.5 per 1,000 decisions in shadow API
  terms — so ~$31 vs ~$91 for a full 20,520-decision pass; the real cost is
  Claude Code usage, since these run as subagents with no API key).

The workflow's own default is still `sonnet` so an unchanged launch behaves as it
always did — **pass `model: "claude-haiku-4-5"` explicitly.** Prefer the pinned id to
the `haiku` alias: an alias resolves to whatever the *session's* Haiku is, and that
moves between sessions.

### The three steps

**1. Prepare** — checkpoint-aware, emits only what is still pending. Run this
*after* `repair-citations`, never before: quote translations must be made from
the repaired verbatim Swedish.

```sh
uv run aidag translate-prepare --run-id full-v4 --kind decisions --batch-size 240
```

Writes `data/interim/translate/full-v4/batches/batch-NNN.json` plus one
self-contained request file per agent under `reqs/`. At
`DECISIONS_PER_REQUEST = 40` the agent count is `ceil(pending / 40)` — **0** today,
and **513** for a full 20,520-decision re-translation (`--batch-size 240` caps
groups per manifest, not units).

Note that 240 cap: 513 agents do not fit one manifest, so a full pass makes
`translate-prepare` emit several. Run each in turn — one `Workflow` call per
`batch-NNN.json`.

**2. Run the workflow** — up to 240 agents per manifest against a concurrency cap
of `min(16, cores-2)`, so roughly **2–4 h** wall clock per full manifest.

```
Workflow({
  scriptPath: "scripts/translate_batch_workflow.js",
  args: {
    manifestPath: "/abs/path/data/interim/translate/full-v4/batches/batch-001.json",
    model: "claude-haiku-4-5",
  },
})
```

`args.model` accepts `haiku|sonnet|opus` or a `claude-*` id (the same rule
`scripts/reservations_batch_workflow.js` follows). The manifest-loader agent stays on
Sonnet regardless — it has to emit every item as exact structured output, and that
reliability is worth one agent's cost.

**3. Ingest**, then rebuild the site. Pass the model you actually ran on; it is
recorded per row.

```sh
uv run aidag translate-ingest --run-id full-v4 --input <workflow-result.json> \
    --model claude-haiku-4-5
uv run aidag translate-status --run-id full-v4     # expect N/N, 0 pending
```

### Checkpointing — what a failure costs

Done means "id present in `data/results/translations/full-v4/decisions.jsonl`".
An agent that dies returns `null`, its 40 units stay pending, and the next
`translate-prepare` re-issues exactly those. Nothing is corrupted by stopping a
run mid-flight; you lose only in-flight work.

The corollary: **do not trust the workflow's own completion count.** Re-run
`translate-status` and confirm 0 pending — a dead agent is silent.

### After ingesting, verify the glossary held

The glossary exists because hundreds of independent agents share no context, and their
prose has to agree with the site's English UI labels. Spot-check the output:

| Swedish | must render as | UI label it has to match |
|---|---|---|
| `planen` | the plan | `case.planVsReal` "Plan vs actual vote" |
| `motförslaget` | the counter-proposal | `stance.short.stodjer` "supports counter-proposal" |
| `partiprogram` | party programme | `docLabel.partiprogram` |
| `uttryckligen` / `åtagande` | explicitly / commitment | `tier.explicit` "explicit commitment" |

If a term drifts, fix `GLOSSARY` in `pipeline/aidag/translate.py` and re-run only
the affected units (delete their ids from `decisions.jsonl`, then re-prepare).

### Why not one agent translating many groups in sequence

Tempting (shared context → consistent terminology, fewer agents) but measurably
worse. The agent's own prior source *and* output accumulate in its context and are
re-read on every later turn. Even at the 0.1x cache-read rate that overhead passes
the ~500-token preamble it saves within a few turns: **~12% more expensive at 100
units/agent, ~27% at 200.** The glossary gives the same consistency across the
whole corpus rather than only within one agent, for about $0.50.

Note also that output is ~76% of the bill and is identical under every batching
scheme — there is very little to win on the input side.

"""Export cases, votes, decisions and aggregates as JSON for the Astro build.

Writes site/src/data/ (committed — regenerated locally by `aidag export-site`):
  cases/{votering_id}.json   full case + per-seat votes + 8 AI decisions
  index/cases-index.json     one compact row per case; the site derives its
                             per-term vote lists from it at build time
  index/decisions.json       per report, the documents it treats (uncapped)
  aggregates/<term>/*.json   copied from results/aggregates/{run_id}/ — one
                             directory per parliamentary term, never pooled
  terms.json                 the term registry (aidag.terms)
  meta.json                  run metadata, party table, attribution

The AI-side aggregates (`ai_pairs_matrix`, `by_area`, `flips`) are computed here
rather than in `aggregate.py`: they need decisions, real seat counts AND case
metadata joined per division, and this is the only place all three are already
in memory. The maths lives in `aivotes.py`; this module only feeds it.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter

import polars as pl

from aidag import aivotes, coalition
from aidag.promptgen import evidence_tier
from aidag.config import (
    HEMICYCLE_ORDER,
    NO_PARTY,
    PARTIES,
    PARTY_PROGRAMS,
    PLAN_SUPPLEMENTS,
    PROCESSED_DIR,
    RAW_DIR,
    RESULTS_DIR,
    RIKSDAG_ATTRIBUTION,
    SITE_DATA_DIR,
)


def export_corpus() -> None:
    """Write the corpus documents the /dokument/ pages render.

    Serves `corpus.normalize()` output, NOT the raw file. The page states that this
    is what the AI agents read, and that is only true of the normalized text:
    `documents_for()` routes every prompt through `normalize()`, so the raw file
    still carries the artifacts it strips — the f-ligatures, the soft hyphens, the
    page furniture, and mp-2013's undecodable display-font headings, one of which
    sits mid-sentence and split a real citation in two.

    Consequence for citation deep-links: quotes verify against the NORMALIZED text
    (that is what `repair-citations` and `verify simulate` compare to), so serving
    it is also what makes every `#:~:text=` fragment resolvable.

    The provenance comment is re-attached because `normalize()` strips it and the
    page renders it as a source credit.
    """
    import re

    from aidag.config import CORPUS_DIR
    from aidag.corpus import normalize

    corpus_out = SITE_DATA_DIR / "corpus"
    corpus_out.mkdir(parents=True, exist_ok=True)
    for txt in sorted(CORPUS_DIR.glob("*.txt")):
        raw = txt.read_text(encoding="utf-8").lstrip("﻿")
        header = re.match(r"^<!--.*?-->\n", raw, flags=re.S)
        body = normalize(raw)
        (corpus_out / txt.name).write_text(
            (header.group(0) if header else "") + body + "\n", encoding="utf-8"
        )


def _write_case_titles(public_out, payloads: dict[str, dict], titles: dict[str, list[str]]) -> None:
    """`public/data/anchors/cases.json` — what each citing vote was about.

    A citation panel used to list its votes by date, which answers "when" and
    nothing else: the reader is looking at a line of a party programme and the
    panel says `2024-04-11`, with no way to tell why that division is attached to
    this sentence without opening it. The title answers it in place.

    ONE FILE, NOT ONE PER DOCUMENT. A vote cites on average 30 lines across the
    corpus, so the titles are shared: written per document they would be repeated
    ~13x in total (32,796 (slug, vote) pairs against 2,539 votes), and inlined per
    ref row 77,599 times. Shared, they cost ~400 KB once and the browser caches
    them across all 23 document pages — the same reason the ref rows are fetched
    rather than built into the page.

    Scoped to the votes that actually cite something, so a run whose decisions
    cite nothing does not still ship 2,539 titles.
    """
    cited = {ref["votering_id"] for p in payloads.values() for a in p["anchors"] for ref in a["refs"]}
    missing = sorted(cited - set(titles))
    if missing:
        # An anchor naming a vote the export has no case for means the two halves
        # were built from different corpora — the panel would render a bare id
        # and nothing else would say so.
        raise ValueError(
            f"{len(missing)} cited votes have no exported case: {missing[:5]}. "
            "The citation index and the case export disagree; re-run "
            "`build-anchors` against this run."
        )
    (public_out / "cases.json").write_text(
        json.dumps(
            {"fields": ["sv", "en"], "cases": {vid: titles[vid] for vid in sorted(cited)}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def export_blocks_and_anchors(run_id: str | None, case_titles: dict[str, list[str]] | None = None) -> int:
    """Ship the structured corpus and its citation index to the site.

    Three destinations, and the split between them is the page-weight decision
    (see `anchors.py`):

      src/data/corpus/blocks/<slug>.json    the document itself — roles, pages,
                                            reading order. Read at build time.
      src/data/corpus/anchors/<slug>.json   per-block aggregate counts and the
                                            kept/diverged ratio bar. Also build
                                            time; these render for every cited
                                            block, so they must be cheap.
      public/data/anchors/<slug>.json       the ref lists behind those bars,
                                            fetched per document on demand.
      public/data/anchors/cases.json        what each of those votes was about,
                                            shared by all 23 documents.

    `case_titles` is that last file, and it is optional because only `run()`
    holds the titles: called without it — as every test below does — the three
    per-document artifacts are written and `cases.json` is left as it was. On the
    indexed path `public/data/anchors/` is rebuilt from scratch, so a caller that
    passes None there drops the committed titles until the next full export.

    The 17 documents without blocks (16 budgetmotioner, Tidöavtalet) are simply
    absent here and the page falls back to `formatCorpusDoc()`.

    Returns the number of anchor files written — 0 when the run has no anchors
    yet, which is not an error: `build-anchors` runs after `repair-citations` and
    an export in between should still produce a site. All three no-index cases —
    a missing extraction directory, `run_id=None` (the no-decisions export), and a
    run whose `build-anchors` has not run — return 0 leaving the committed ANCHORS
    untouched. None of them is "a run that cites nothing", and rebuilding the
    directories from their empty payload would delete the committed index rather
    than leave it alone.

    The blocks are not held back with them: they are run-independent, so the two
    latter cases still refresh them. That is what makes those branches a hazard
    rather than a no-op — a refresh moves the positional ids the standing index
    names — so `_check_standing_anchors_survive()` refuses the pairing they cannot
    verify.

    Nothing under `site/src/data/corpus/` is written until every guard has passed.
    Refusing after the copy would leave the tree in exactly the state the guard
    exists to prevent, and — because the guard's own evidence is "the site copy
    differs from the source" — a second `export-site` would then find them equal,
    pass, and ship the mismatched pair.
    """
    from aidag.anchors import anchors_dir, compact_refs, load, summarize
    from aidag.config import BLOCKS_DIR

    corpus_out = SITE_DATA_DIR / "corpus"
    blocks_out = corpus_out / "blocks"
    blocks_out.mkdir(parents=True, exist_ok=True)
    if not BLOCKS_DIR.exists():
        # Same distinction the anchors make below, and `glob` cannot draw it:
        # it answers [] for a missing directory exactly as it does for an empty
        # one, so the sweep would read "nothing is extracted any more" and unlink
        # all 23 committed block files. An empty *directory* is the real "nothing
        # is extracted", and its files are still swept.
        print("  blocks: no extraction directory — committed blocks left alone")
        return 0
    sources = {src.name for src in BLOCKS_DIR.glob("*.json")}
    # Blocks are run-independent and always refreshed, but the committed anchors
    # are not: they index these ids positionally. So note which slugs the refresh
    # would MOVE — a block file that already exists and whose bytes differ, or one
    # `sync_blocks()` is about to unlink because the extraction no longer produces
    # it — and decide on that before writing anything. A slug the site simply did
    # not have yet has moved nothing and is not this case.
    #
    # Removal counts because it is the extreme of the same drift: every id the
    # index names stops existing, and the page falls back to `formatCorpusDoc()`
    # while the committed anchor file for the slug stays behind, orphaned. The
    # indexed path already refuses it (`_check_anchors_match_blocks`, "indexed,
    # but no blocks/<slug>.json"); the no-index branches must not be laxer.
    moved = {
        src.stem
        for src in sorted(BLOCKS_DIR.glob("*.json"))
        if (dst := blocks_out / src.name).exists() and dst.read_bytes() != src.read_bytes()
    } | {dst.stem for dst in sorted(blocks_out.glob("*.json")) if dst.name not in sources}

    def sync_blocks() -> None:
        """Land the refresh. Only ever called once the guards have passed."""
        # same rule as the anchors below: a document that stops being extracted
        # must lose its block file, or the page keeps rendering it from a stale copy
        for stale in blocks_out.glob("*.json"):
            if stale.name not in sources:
                stale.unlink()
        for src in sorted(BLOCKS_DIR.glob("*.json")):
            shutil.copy(src, blocks_out / src.name)

    from aidag import terms

    standing_run = _standing_anchor_run(corpus_out)
    if (
        run_id is not None
        and standing_run is not None
        and terms.term_of_run(standing_run).id != terms.term_of_run(run_id).id
    ):
        # The site holds ONE citation index, and it is another term's. Writing
        # this run's over it would take every citation panel of that term off
        # the document pages; writing the two into one file would count the
        # votes of two Riksdags on one line. Neither: the standing index stays,
        # and the document pages say whose votes they count.
        _check_standing_anchors_survive(moved, corpus_out)
        sync_blocks()
        print(
            f"  anchors: the citation index on the site is {standing_run}'s "
            f"(term {terms.term_of_run(standing_run).id}) and stays. The document pages do not "
            f"index the citations of {run_id} (term {terms.term_of_run(run_id).id}) yet."
        )
        return 0
    if run_id is None:
        # `export-site` with no --run-id exports the cases without decisions
        # (cli.py). There is no run to index, so there is nothing to say about
        # the citation anchors — and the rebuild below, driven by an empty
        # payload, would delete the committed index rather than leave it alone.
        _check_standing_anchors_survive(moved, corpus_out)
        sync_blocks()
        return 0
    if not anchors_dir(run_id).exists():
        # The same hazard one step in, and the likelier one: `export-site` before
        # `build-anchors` has ever run for this run_id, or against the synthetic
        # `mock-v1` (README). `load()` answers {} for "no index" exactly as it
        # does for "indexed nothing", so the rebuild below cannot tell them apart
        # and would silently drop 46 committed files. An empty *directory* is the
        # real empty run, and its files are still swept.
        _check_standing_anchors_survive(moved, corpus_out)
        sync_blocks()
        standing = _standing_anchor_run(corpus_out)
        if standing is not None and standing != run_id:
            # "Left alone" is the right behaviour — refusing here would break
            # `mock-v1`, which is kept precisely so the site builds without the
            # real data — but it is not a no-op for the reader. The case pages
            # this export writes come from `run_id`; the document pages keep
            # `standing`'s citation panels, chapter-rail counts, ratio bars and
            # navigation flags. Nothing downstream compares the two — the site
            # reads `run_id` out of the summaries but never checks it — so say so
            # here rather than let two runs ship as one.
            print(
                f"  anchors: WARNING — cases exported from {run_id}, but the "
                f"committed citation index is {standing}'s and has been left in "
                f"place. Document pages will show {standing} counts against "
                f"{run_id} case pages. Run `build-anchors --run-id {run_id}` and "
                "export again."
            )
        else:
            print(f"  anchors: {run_id} has no index — committed anchors left alone")
        return 0

    payloads = load(run_id)
    # The blocks about to ship and the index loaded here are two artifacts of two
    # passes, and nothing so far has checked that they describe the SAME
    # extraction. `build-anchors` asserts the pairing (`anchors.block_index`),
    # but this path does not go through it: re-extract and then export before
    # re-indexing — a sequence the no-index branches above deliberately allow —
    # and the site ships new blocks against old anchors. Block ids are positional
    # (`docx.assign_roles` numbers them `b{i:04d}`), so one added or removed block
    # shifts every id after it and attributes real votes to lines nobody cited,
    # with plausible numbers and nothing raised. Refuse instead of shipping it.
    #
    # Checked against BLOCKS_DIR rather than `blocks_out`: these are the bytes
    # `sync_blocks()` is about to write, so the two are equivalent — except that
    # reading the source lets the refusal happen before the site tree is touched.
    _check_anchors_match_blocks(payloads, BLOCKS_DIR)
    sync_blocks()
    summaries = {slug: summarize(p) for slug, p in payloads.items()}

    anchors_out = corpus_out / "anchors"
    public_out = SITE_DATA_DIR.parents[1] / "public" / "data" / "anchors"
    # rebuilt, not merged: a slug that stops being cited must lose its file
    # rather than keep serving the previous run's refs
    for d in (anchors_out, public_out):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    for slug, payload in payloads.items():
        (anchors_out / f"{slug}.json").write_text(
            json.dumps(summaries[slug], ensure_ascii=False), encoding="utf-8"
        )
        (public_out / f"{slug}.json").write_text(
            json.dumps(compact_refs(payload), ensure_ascii=False), encoding="utf-8"
        )
    if case_titles is not None:
        _write_case_titles(public_out, payloads, case_titles)
    return len(payloads)


class StaleAnchors(Exception):
    """The citation index was built against a different extraction than the blocks."""


def _standing_anchor_run(corpus_out) -> str | None:
    """Which run the already-committed site anchor files were built from.

    None when nothing is committed, or when the files carry no `run_id` — both
    mean "no claim to compare against", and neither is worth a warning of its
    own. `anchors.summarize` stamps every summary, so on this repo it answers.
    """
    for path in sorted((corpus_out / "anchors").glob("*.json")):
        try:
            return json.loads(path.read_text(encoding="utf-8")).get("run_id")
        except (OSError, json.JSONDecodeError):
            return None
    return None


def _check_standing_anchors_survive(moved: set[str], corpus_out) -> None:
    """A block refresh must not orphan the committed index the run cannot re-check.

    The two no-index branches return before `_check_anchors_match_blocks()` runs,
    and the blocks refresh on every export — so `extract-corpus --force` followed
    by `export-site` with no `--run-id` (or against a run with no index, such as
    README's `mock-v1`) would ship a NEW extraction against the PREVIOUS run's
    anchors, which is the failure the pairing guard exists for. Those
    branches have no payload to round-trip quotes against — the site-side files
    hold offsets, not quote text (`anchors.summarize`/`compact_refs`) — but they
    do not need one: a block file that was rewritten — or dropped — under a
    standing anchor file for the same slug has moved ids the index still names,
    and that is enough to refuse on.
    """
    standing = {p.stem for p in (corpus_out / "anchors").glob("*.json")}
    orphaned = sorted(moved & standing)
    if orphaned:
        raise StaleAnchors(
            "the extracted blocks were rewritten or removed under a committed "
            f"citation index that this export cannot re-check: {', '.join(orphaned[:3])}"
            f"{', …' if len(orphaned) > 3 else ''}\n"
            "Block ids are positional, so shipping these together would attribute "
            "real votes to the wrong lines. Re-run `uv run aidag build-anchors "
            "--run-id <run>` and export with that --run-id."
        )


def _check_anchors_match_blocks(payloads: dict[str, dict], blocks_dir) -> None:
    """Every anchor must still name, and still fit, the block it was built against.

    Not an id-existence check: an inserted block shifts every id after it while
    leaving them all in range, so "the id exists" would pass the very case this
    is for. The quote is in the index, so the span is re-read from the block that
    is about to ship and compared against it — the same round-trip
    `tests/test_anchors.py::TestDrawnSpans` pins, run on the artifact rather than
    on the repo.

    Anchors whose quote runs past their block into the next one (143 of full-v4's
    16,707) cannot be round-tripped whole — re-joining the document here to prove
    them would be `block_index()` a second time — so they are checked against the
    part that IS in this block: the span must be its non-empty tail and must be a
    prefix of the quote. Skipping them outright instead would exempt every anchor
    that no longer fits its block, which is the drift itself.
    """
    from aidag.anchors import drawn

    stale: list[str] = []
    for slug, payload in sorted(payloads.items()):
        path = blocks_dir / f"{slug}.json"
        if not path.exists():
            stale.append(f"  {slug}: indexed, but no blocks/{slug}.json to render it against")
            continue
        text = {
            b["id"]: drawn(b["text"])
            for b in json.loads(path.read_text(encoding="utf-8"))["blocks"]
        }
        missing, moved = [], []
        for a in payload["anchors"]:
            block = text.get(a["block_id"])
            if block is None:
                missing.append(a["block_id"])
                continue
            quote = drawn(a["quote"])
            span = block[a["offset"] : a["offset"] + a["length"]]
            if len(span) == a["length"]:
                ok = span == quote
            else:
                # A short span is NOT self-evidently the cross-block case. An
                # anchor whose block has shrunk under it reads short too, and one
                # whose offset now falls off the end reads empty — so excusing
                # every short span waves through exactly the drift this guards:
                # re-point 200 anchors at a one-character block and all 200 pass.
                # The cases separate cleanly. A quote that continues into the next
                # block starts with the WHOLE tail of this one, so the span must be
                # non-empty and must be a prefix of the quote. All 143 of full-v4's
                # cross-block anchors satisfy that; nothing else does.
                ok = bool(span) and quote.startswith(span)
            if not ok:
                moved.append(f"{a['block_id']} ({span[:40]!r} for {quote[:40]!r})")
        for label, rows in (("not in", missing), ("moved in", moved)):
            if rows:
                stale.append(
                    f"  {slug}: {len(rows)} anchor(s) {label} blocks/{slug}.json "
                    f"({', '.join(sorted(set(rows))[:3])}{', …' if len(set(rows)) > 3 else ''})"
                )
    if stale:
        listed = "\n".join(stale)
        raise StaleAnchors(
            "the citation index and the extracted blocks describe different "
            f"extractions:\n{listed}\n"
            "Block ids are positional, so shipping these together would attribute "
            "real votes to the wrong lines. Re-run `uv run aidag build-anchors "
            "--run-id <run>` after `extract-corpus`, before exporting."
        )


def merge_case_metadata(payload: dict, index_row: dict, meta_rec: dict | None) -> None:
    """Merge a case-metadata record into the per-case payload and the lean index row.

    Hermetic (mutates the two dicts, no I/O) so it is unit-testable without the
    monolithic run(). The per-case JSON gets the full display metadata under a
    namespaced `meta`; the client-fetched index row gets ONLY the filter keys
    (`policy_area` code + `type`) and a lowercased `search` blob holding just the
    NEW searchable text — `subject.sv + subject.en + subtopics`. It deliberately
    does NOT duplicate rubrik/rubrik_en/titel/bet (already on the row — the client
    ORs those in) and never carries the full subject fields or `at_stake`. No-op
    when `meta_rec` is None: the page falls back to `sammanfattning` (utsknotis)
    and the row keeps only its display fields for search.

    `decision`/`ja`/`nej` are the casemeta brief — the contested axis, the committee
    position, and each reservation's demand. Display-side only: they stay off the
    index row, which must remain lean. `agent.*` is deliberately NOT exported here;
    it is the party-blind prompt slice, not a site field.
    """
    if not meta_rec:
        return
    subtopics = meta_rec.get("subtopics") or []
    payload["meta"] = {
        "type": meta_rec.get("type"),
        "policy_area": meta_rec.get("policy_area"),
        "subject": meta_rec.get("subject"),
        "at_stake": meta_rec.get("at_stake"),
        "subtopics": subtopics,
        "parties_involved": meta_rec.get("parties_involved") or [],
        # casemeta brief; absent on pre-casemeta records, so keep each optional
        "decision": meta_rec.get("decision"),
        "ja": meta_rec.get("ja"),
        "nej": meta_rec.get("nej") or [],
    }
    index_row["policy_area"] = meta_rec.get("policy_area")
    index_row["type"] = meta_rec.get("type")
    subject = meta_rec.get("subject") or {}
    index_row["search"] = " ".join(
        s for s in (subject.get("sv") or "", subject.get("en") or "", " ".join(subtopics)) if s
    ).lower()


def second_document(citation: dict, parti: str, datum: str) -> str | None:
    """Slug of the party's SECOND document of a kind, when this quote is from it.

    A citation records the kind and the quote. For a party and a term whose plan
    is two texts of one kind (`config.PLAN_SUPPLEMENTS`), which of the two a
    quote stands in is decided here, against the texts, and written on the
    exported citation as `doc` — the site links a quote to the page that holds
    it and has no text to look in. Absent for every other citation, which is
    every citation of 2022–2026: those files do not change.
    """
    if not (datum and citation.get("quote")):
        return None
    from aidag.config import PLAN_SUPPLEMENTS
    from aidag.migrate_quotes import resolve_slug

    slug = resolve_slug(citation["document"], parti, datum, citation["quote"])
    return slug if slug in PLAN_SUPPLEMENTS else None


def load_decisions_by_case(
    run_id: str | None, dates: dict[str, str] | None = None
) -> dict[str, dict[str, dict]]:
    if run_id is None:
        return {}
    from aidag.translate import load_decision_translations, withhold_unverified

    dates = dates or {}
    translations = load_decision_translations(run_id)
    out: dict[str, dict[str, dict]] = {}
    sim_dir = RESULTS_DIR / "simulations" / run_id
    for path in sorted(sim_dir.glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("arm", "anonymous") != "anonymous":
                continue  # the anonymous arm is the headline result
            cid = f"{d['parti']}:{d['votering_id']}:{d['prompt_version']}:{d['arm']}"
            tr = withhold_unverified(translations.get(cid), d["citations"])
            out.setdefault(d["votering_id"], {})[d["parti"]] = {
                "rost": d["rost"],
                # p6: the plan's stance on what the counter-proposal demands, and
                # how far the plan actually reached this vote. `rost` above is
                # DERIVED from `hallning`, so on a p6 run the stance is the
                # primary field and the vote is its consequence. Both None on
                # p4/p5 runs, where the agent supplied `rost` directly.
                "hallning": d.get("hallning"),
                "plan_tacker_utskottets_skal": d.get("plan_tacker_utskottets_skal"),
                # explicit | extrapolated | off_axis — only `explicit` can carry a
                # "the party voted against its own stated commitment" claim.
                "tier": evidence_tier(d) if d.get("hallning") else None,
                "confidence": d["confidence"],
                "coverage": d["coverage"],
                "motivering": d["motivering"],
                "citations": [
                    {**c, "doc": doc}
                    if (doc := second_document(c, d["parti"], dates.get(d["votering_id"], "")))
                    else c
                    for c in d["citations"]
                ],
                "omvarld": d.get("omvarld") or {"paverkar": False, "faktorer": []},
                "flags": d["flags"],
                "model": d["model"],
                # English translation of motivering/quotes/princip/omvärld
                # (null until the translation batch for this decision has run)
                "en": (
                    {k: tr[k] for k in ("motivering", "citations", "omvarld")} if tr else None
                ),
            }
    return out


def seat_array(votes: pl.DataFrame) -> list[list]:
    """Per-seat [parti, rost] ordered for the hemicycle: party blocks in
    left-right order, MPs alphabetically within party."""
    order = {p: i for i, p in enumerate(HEMICYCLE_ORDER)}
    rows = votes.sort(
        pl.col("parti").replace_strict(order, default=99), "namn"
    ).select("parti", "rost", "namn", "valkrets")
    return [[r["parti"], r["rost"], r["namn"], r["valkrets"]] for r in rows.iter_rows(named=True)]


def annotate_coalition(alternatives: list[dict], actual: dict, ai: dict) -> None:
    """Tag each party with the procedural fact and the programme/coalition conflict.

    actual[p].authored_reservation  did the party move the reservation itself
    ai[p].program_override          'strict'|'loose' when the party's own documents
                                    explicitly implied opposing the committee and it
                                    voted Ja anyway (see coalition.py for the caveat)
    """
    authors = {
        p
        for alt in alternatives
        if alt.get("alt_id") != "utskottet"
        for p in (alt.get("source_partier") or [])
    }
    for p, a in actual.items():
        a["authored_reservation"] = p in authors
    for p, d in ai.items():
        overridden = (
            d.get("rost") in coalition.DIVERGENT
            and d.get("coverage") == "explicit"
            and actual.get(p, {}).get("position") == "Ja"
        )
        d["program_override"] = (
            ("strict" if d.get("confidence") == "high" else "loose") if overridden else None
        )


def export_terms() -> None:
    """Write the term registry the site reads (`terms.json`).

    Its own function because it needs no parquet and no run: the registry is
    plain facts, and a change to it — a government taking office, the default
    term moving — should not require the whole export to publish.
    """
    from aidag import terms

    SITE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    (SITE_DATA_DIR / "terms.json").write_text(
        json.dumps(terms.as_site_json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def decision_documents(dok_ids) -> dict[str, dict[str, int]]:
    """dok_id -> how many documents of each kind the report treats, UNCAPPED.

    `cases.parquet` carries a `references` list too, and it is the wrong source
    for this: `build_cases.extract_references()` stops at 20, 355 of the 883
    reports treat more than that, and the Riksdag lists the motions first — so
    the one proposition a report exists to decide is exactly what falls off the
    end. Read from that list, 18 reports on a government bill and 29 on a
    government communication came out as "motions only", among them ones whose
    own summary opens "Riksdagen sa ja till regeringens förslag".
    (`corpus._references_by_case` goes to the raw json for the same reason.)

    Kinds: `prop` (proposition), `skr` (regeringens skrivelse — an account, not
    a proposal; the Riksdag files both under `ref_dok_typ: prop` and only the
    document name tells them apart), `mot`, `frsrdg` (a submission from a
    Riksdag body). Counted per distinct document.
    """
    out: dict[str, dict[str, int]] = {}
    missing: list[str] = []
    for dok_id in sorted(set(dok_ids)):
        path = RAW_DIR / "dokumentstatus" / f"{dok_id}.json"
        if not path.exists():
            missing.append(dok_id)
            continue
        ds = json.loads(path.read_text())["dokumentstatus"]
        refs = (ds.get("dokreferens") or {}).get("referens") or []
        if isinstance(refs, dict):
            refs = [refs]
        kinds: dict[str, str] = {}
        for r in refs:
            if r.get("referenstyp") != "behandlar" or not r.get("ref_dok_id"):
                continue
            if r.get("ref_dok_dokumentnamn") == "Regeringens skrivelse":
                kinds[r["ref_dok_id"]] = "skr"
            else:
                kinds[r["ref_dok_id"]] = r.get("ref_dok_typ") or "other"
        counts: dict[str, int] = {}
        for kind in kinds.values():
            counts[kind] = counts.get(kind, 0) + 1
        out[dok_id] = dict(sorted(counts.items()))
    if missing:
        raise SystemExit(
            f"export: no raw dokumentstatus for {len(missing)} report(s) ({', '.join(missing[:5])}"
            f"{'…' if len(missing) > 5 else ''}). Their kind would silently fall back to a guess; "
            "re-fetch them (`aidag fetch`) before exporting."
        )
    return out


def export_decision_docs(dok_ids=None) -> int | None:
    """Write `index/decisions.json` — per report, the documents it treats.

    The site types a decision from this (government bill, government report,
    members' motions) and states the counts on the decision page. Its own
    function, like `export_terms`, because it needs neither a run nor the
    per-case export.

    `data/raw/` is local-only. Where the whole directory is absent the committed
    file is left as it is — said out loud, and returned as None — rather than
    replaced by an empty one; a report that is missing from a directory that
    *is* there fails instead (see `decision_documents`).
    """
    if not (RAW_DIR / "dokumentstatus").is_dir():
        print("decision documents: data/raw/dokumentstatus is absent — index/decisions.json left as committed")
        return None
    if dok_ids is None:
        dok_ids = pl.read_parquet(PROCESSED_DIR / "cases.parquet")["dok_id"].unique().to_list()
    docs = decision_documents(dok_ids)
    out = SITE_DATA_DIR / "index" / "decisions.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    # one report per line: 883 rows that diff as rows
    rows = [f" {json.dumps(k)}: {json.dumps(v, sort_keys=True)}" for k, v in sorted(docs.items())]
    out.write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8")
    return len(docs)


def write_uncompared(index: list[dict]) -> dict[str, str]:
    """`index/uncompared.json`: votering_id -> why the vote has no plan-vs-vote
    comparison and never will, for the votes on the site that have none.

    A vote with no analysis is one of two things, and the page has to say which.
    In a sitting term it is usually *not yet*: the plans are compared a closed
    month at a time. But five votes cannot be compared at all — three bundles of
    motions pointing in different directions, and two votes held only because the
    decision needs a qualified majority, with no counter-proposal to take a stance
    on. The vote page said "not made for this vote yet" on all of them, including
    three in a term that is closed.

    The reasons are `casemeta.undecidable_report`'s, read from the committed
    evidence file (`undecidable-report --write`); nothing is fetched here. Only a
    vote that has no decision is listed, so an entry that has gone stale — a case
    that extraction has since recovered a counter-proposal for, and that was then
    decided — cannot mark an analysed vote as uncomparable. A list, not a rate:
    it covers every term and is rewritten whole.
    """
    path = RESULTS_DIR / "casemeta" / "p6-undecidable.json"
    out_path = SITE_DATA_DIR / "index" / "uncompared.json"
    if not path.exists():
        print(f"  {path} absent — index/uncompared.json left as it is")
        return {}
    without = {r["id"] for r in index if not r.get("hasAi")}
    reasons = {
        c["votering_id"]: c["reason"]
        for c in json.loads(path.read_text())["cases"]
        if c["votering_id"] in without
    }
    out_path.write_text(json.dumps(dict(sorted(reasons.items())), ensure_ascii=False, indent=1) + "\n")
    return reasons


def run(run_id: str | None = None) -> None:
    """Publish ONE term — the run's — beside whatever terms the site already holds.

    `cases.parquet` holds every term. This writes the case files, the index rows
    and the aggregates of the run's own term and leaves every other term's as
    they stand: the case files of another term are not opened, its rows in the
    index are carried over as read, and its `aggregates/<term>/` is not entered.
    Every rate written here is computed over this term's votes alone.

    What is shared is rewritten whole, because it is a list and not a rate: the
    index, the two CSV downloads, `meta.json`, `index/decisions.json`.
    """
    from aidag import terms

    term = terms.term_of_run(run_id)
    all_cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet")
    registered = {rm for t in terms.TERMS for rm in t.riksmoten}
    unregistered = sorted(set(all_cases["rm"].unique().to_list()) - registered)
    if unregistered:
        raise SystemExit(
            f"export-site: cases.parquet holds riksmöten no term registers ({', '.join(unregistered)}). "
            "A vote belongs to a term by its riksmöte — add the term to aidag/terms.py first."
        )
    cases = all_cases.filter(pl.col("rm").is_in(term.riksmoten))
    if cases.is_empty():
        raise SystemExit(f"export-site: cases.parquet holds no vote of term {term.id}")
    all_positions = pl.read_parquet(PROCESSED_DIR / "party_positions.parquet")
    positions = all_positions.filter(pl.col("votering_id").is_in(cases["votering_id"].to_list()))
    # Independents (`parti` == '-') are kept. They are seated members whose
    # votes decide divisions, and filtering them here is what made every
    # downstream total an eight-party subtotal — see analytics._chamber_totals.
    # `positions` above stays party-keyed and therefore stays eight parties;
    # only the per-seat array and the chamber totals gain the extra members.
    votes = (
        pl.read_parquet(PROCESSED_DIR / "votes.parquet")
        .filter(pl.col("rm").is_in(term.riksmoten))
        .filter(pl.col("avser") == "sakfrågan", pl.col("votering") == "huvud")
        .with_columns(pl.col("parti").str.to_uppercase())
        .filter(pl.col("parti").is_in([*PARTIES, NO_PARTY]))
    )
    decisions = load_decisions_by_case(
        run_id, dict(zip(cases["votering_id"].to_list(), cases["datum"].to_list()))
    )
    from aidag.translate import load_case_translations

    case_translations = load_case_translations()
    # casemeta supersedes the older `metadata` layer: same per-vote keys plus the
    # brief (decision / ja / nej) and a populated party-blind `agent.*`.
    from aidag.casemeta import load_casemeta

    metadata_by_vid = load_casemeta()
    from aidag.reservations import load_reservations

    reservations_by_key = load_reservations()  # keyed 'votering_id:alt_id'

    cases_dir = SITE_DATA_DIR / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    (SITE_DATA_DIR / "index").mkdir(parents=True, exist_ok=True)
    agg_dir = SITE_DATA_DIR / "aggregates" / term.id
    agg_dir.mkdir(parents=True, exist_ok=True)

    # The other terms' rows, carried over as they stand. Settled before anything
    # is written: this export used to empty `cases/` and so could not leave a
    # stray behind; now it has to know that the directory and the index agree.
    index_path = SITE_DATA_DIR / "index" / "cases-index.json"
    standing = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    kept = [r for r in standing if r["rm"] not in term.riksmoten]
    replaced = {r["id"] for r in standing if r["rm"] in term.riksmoten}
    ours = set(cases["votering_id"].to_list())
    on_disk = {f.stem for f in cases_dir.glob("*.json")}
    strays = sorted(on_disk - {r["id"] for r in standing} - ours)
    lost = sorted({r["id"] for r in kept} - on_disk)
    if strays or lost:
        raise SystemExit(
            "export-site: site/src/data/cases/ and index/cases-index.json disagree — "
            f"{len(strays)} case files no index row names ({', '.join(strays[:3])}), "
            f"{len(lost)} rows of another term with no case file ({', '.join(lost[:3])}). "
            "Nothing was written; restore both from git, or export the other term first."
        )
    # a vote that has left the term (a re-built cases.parquet) loses its file
    for vid in replaced - ours:
        (cases_dir / f"{vid}.json").unlink()

    # The eight parties in one fixed order, whatever order the table came in.
    # `party_positions.parquet` is rebuilt whenever the sitting term's votes are
    # fetched and its row order is not part of what it promises: read as it came,
    # every re-export wrote the same eight entries in another order and every
    # case file showed as changed. The closed term's committed files still carry
    # the order of the build they were exported from; the day that term is
    # exported again they are rewritten in this one, once, with nothing changed
    # but the order.
    party_order = {p: i for i, p in enumerate(PARTIES)}
    pos_by_case: dict[str, dict] = {}
    for r in sorted(positions.iter_rows(named=True), key=lambda r: party_order.get(r["parti"], 99)):
        pos_by_case.setdefault(r["votering_id"], {})[r["parti"]] = {
            "position": r["position"],
            "n_ja": r["n_ja"],
            "n_nej": r["n_nej"],
            "n_avstar": r["n_avstar"],
            "n_franvarande": r["n_franvarande"],
            "cohesion": round(r["cohesion"], 3),
        }

    index = []
    # one row per division, fed to aivotes after the loop — collected here so the
    # AI aggregates see exactly the corpus that was exported, nothing else
    ai_rows: list[dict] = []
    # votering_id -> [sv, en] title, for the citation panels on the document
    # pages (see `_write_case_titles`). Collected in this loop rather than read
    # back off the exported JSON so the two can never name the case differently.
    case_titles: dict[str, list[str]] = {}
    for case in cases.sort("datum", "votering_id").iter_rows(named=True):
        vid = case["votering_id"]
        case_votes = votes.filter(pl.col("votering_id") == vid)
        case_decisions = decisions.get(vid, {})
        actual = pos_by_case.get(vid, {})
        n_agree = sum(
            1 for p, d in case_decisions.items()
            if actual.get(p, {}).get("position") == d["rost"]
        )
        n_compared = sum(
            1 for p in case_decisions
            if actual.get(p, {}).get("position") not in (None, "Frånvarande")
        )
        alternatives = json.loads(case["alternatives"]) if isinstance(case["alternatives"], str) else case["alternatives"]
        # attach recovered reservation substance (party-blind {sv,en}) so the site
        # can show what each Nej alternative proposes instead of just "Reservation N"
        for a in alternatives:
            r = reservations_by_key.get(f"{vid}:{a.get('alt_id')}")
            if r:
                a["substance"] = r["subject"]
        from aidag.compact import compact_meanings

        annotate_coalition(alternatives, actual, case_decisions)

        tr = case_translations.get(vid)
        payload = {
            "compact": compact_meanings(case["forslag_text"], alternatives),
            # English case texts; null until translated (site falls back to Swedish)
            "en": (
                {k: tr[k] for k in ("rubrik", "dok_titel", "forslag_text", "notis", "alternatives")}
                if tr
                else None
            ),
            "votering_id": vid,
            "rm": case["rm"],
            "beteckning": case["beteckning"],
            "punkt": case["punkt"],
            "dok_id": case["dok_id"],
            "datum": case["datum"],
            "utskott": case["utskott"],
            "rubrik": case["rubrik"],
            "dok_titel": case["dok_titel"],
            # utsknotis = committee's PRE-decision summary (what the agents read);
            # surfaced as the case page's lead. notis (post-decision) stays at the bottom.
            "sammanfattning": case["utsknotis"],
            "forslag_text": case["forslag_text"],
            "notis": case["notis"],
            "alternatives": alternatives,
            "actual": actual,
            "ai": case_decisions,
            "seats": seat_array(case_votes),
            "references": json.loads(case["references"]) if isinstance(case.get("references"), str) else (case.get("references") or []),
            "source_url": f"https://data.riksdagen.se/dokumentstatus/{case['dok_id']}.json",
            "fulltext_url": f"https://data.riksdagen.se/dokument/{case['dok_id']}.html",
            "votering_url": f"https://data.riksdagen.se/votering/{vid}/json",
            "riksdagen_url": f"https://www.riksdagen.se/sv/dokument-och-lagar/dokument/betankande/_{case['dok_id']}/",
        }
        # parties whose AI vote differed from the actual (compared) vote,
        # ordered left→right on the hemicycle so the badges read spatially
        miss = sorted(
            (
                p for p, d in case_decisions.items()
                if actual.get(p, {}).get("position") not in (None, "Frånvarande")
                and actual.get(p, {}).get("position") != d["rost"]
            ),
            key=lambda p: HEMICYCLE_ORDER.index(p) if p in HEMICYCLE_ORDER else 99,
        )
        entry = {
            "id": vid,
            "datum": case["datum"],
            "rm": case["rm"],
            "bet": f"{case['rm']}:{case['beteckning']}",
            "punkt": case["punkt"],
            "utskott": case["utskott"],
            "rubrik": case["rubrik"],
            "rubrik_en": tr["rubrik"] if tr else None,
            "titel": case["dok_titel"],
            "agree": n_agree,
            "compared": n_compared,
            "hasAi": bool(case_decisions),
        }
        if miss:  # omitted when empty to keep the client index lean
            entry["miss"] = miss
        # The subset of `miss` that can carry a documented-commitment claim: the
        # plan stated it outright (evidence tier `explicit`) and the party still
        # voted the other way. Real abstentions are excluded — an abstention is a
        # floor tactic the plan was never asked to express. Empty on p4/p5 runs.
        missx = [
            p for p in miss
            if case_decisions[p].get("tier") == "explicit"
            and actual.get(p, {}).get("position") in ("Ja", "Nej")
        ]
        if missx:
            entry["missx"] = missx
        # The same set re-run as a division: `missx` is exactly the parties
        # aivotes.flip() is allowed to move, so `flip.parties` == `missx` and the
        # payload carries only what that changes — the two seat counts and
        # whether the chamber's answer survives. None when missx is empty.
        # Votes cast by members outside every party group. `actual` is keyed by
        # party and structurally cannot hold them, so they are counted here and
        # passed in separately; they are added to both sides of the
        # counterfactual and never moved.
        independents = case_votes.filter(pl.col("parti") == NO_PARTY)
        others = {
            "n_ja": int((independents["rost"] == "Ja").sum()),
            "n_nej": int((independents["rost"] == "Nej").sum()),
        }
        flip = aivotes.flip(actual, case_decisions, others)
        if flip:
            payload["flip"] = flip
            if flip["flips"]:
                # 1, not the party list: `missx` is already on the row and the
                # browser only needs the flag to filter and mark on
                entry["flip"] = 1
        # merge case metadata into BOTH the full payload and the lean index row,
        # then write the payload (after the merge, so `meta` is included)
        merge_case_metadata(payload, entry, metadata_by_vid.get(vid))
        # The same title CasePage puts in its <title>: the casemeta subject names
        # THIS vote, where `rubrik` is a committee heading reused across unrelated
        # ones ("Regeringens lagförslag" covers 71). Falls back the same way, so a
        # case exported before the casemeta layer still names itself.
        subject = (payload.get("meta") or {}).get("subject") or {}
        case_titles[vid] = [
            subject.get("sv") or case["rubrik"],
            subject.get("en") or (tr["rubrik"] if tr else None) or case["rubrik"],
        ]
        (cases_dir / f"{vid}.json").write_text(json.dumps(payload, ensure_ascii=False))
        index.append(entry)
        ai_rows.append({
            "votering_id": vid,
            "rm": case["rm"],
            "datum": case["datum"],
            "utskott": case["utskott"],
            "rubrik": case["rubrik"],
            # merge_case_metadata has run, so this is the code it just wrote
            "policy_area": entry.get("policy_area"),
            "actual": actual,
            "ai": case_decisions,
            "flip": flip,
        })

    # this term's rows beside the others', oldest first as before
    term_index = index
    index = sorted(kept + term_index, key=lambda r: (r["datum"], r["id"]))
    index_json = json.dumps(index, ensure_ascii=False)
    index_path.write_text(index_json)
    # Published as open data too (linked from /om/). The vote browser no longer
    # fetches this file — it reads the per-term /data/votes/<term>.<lang>.json the
    # site builds from it — but the URL is public and stays.
    public_data = SITE_DATA_DIR.parents[1] / "public" / "data"
    public_data.mkdir(parents=True, exist_ok=True)
    (public_data / "cases-index.json").write_text(index_json)
    uncompared = write_uncompared(index)
    if uncompared:
        print(f"  {len(uncompared)} votes on the site cannot be compared with a plan: "
              + ", ".join(f"{n} {r}" for r, n in sorted(Counter(uncompared.values()).items())))

    agg_src = RESULTS_DIR / "aggregates" / run_id if run_id else None
    if agg_src and agg_src.exists():
        for f in agg_src.glob("*.json"):
            shutil.copy(f, agg_dir / f.name)

    # Corpus documents for the /dokument/ pages (citation deep links).
    # Blocks and anchors FIRST: their guards refuse a mismatched extraction, and
    # `export_corpus()` writes the derived .txt into the same directory. Run the
    # other way round and a `StaleAnchors` refusal leaves the site tree holding
    # the new text beside the previous extraction's blocks and anchors — a state
    # `git status` shows as a plausible diff, and README's publish recipe adds
    # wholesale.
    n_anchors = export_blocks_and_anchors(run_id, case_titles)
    export_corpus()
    print(f"exported blocks for {len(list(SITE_DATA_DIR.glob('corpus/blocks/*.json')))} documents, "
          f"anchors for {n_anchors}")

    # Party polling support per month, from the KB snapshots (run-independent).
    from aidag.config import KB_DIR

    support_rows = []
    for snap_path in sorted(KB_DIR.glob("*.json")):
        snap = json.loads(snap_path.read_text())
        support = snap.get("party_support")
        if support:
            for parti, value in support["parties"].items():
                support_rows.append({
                    "month": snap["month"],
                    "parti": parti,
                    "support": value,
                    "n_polls": support["n_polls"],
                })
    # the months of this term only: from its election to the next one
    later = [t.election for t in terms.TERMS if t.election > term.election]
    until = min(later)[:7] if later else "9999-99"
    support_rows = [r for r in support_rows if term.election[:7] <= r["month"] < until]
    (agg_dir / "party_support.json").write_text(
        json.dumps(support_rows, ensure_ascii=False)
    )

    # Real-vote analytics (no AI involved) + researcher downloads.
    from aidag import analytics

    (agg_dir / "pairs_matrix.json").write_text(json.dumps(analytics.pairs_matrix(term)))
    (agg_dir / "gov_defeats.json").write_text(
        json.dumps(analytics.gov_defeats(term), ensure_ascii=False)
    )
    (agg_dir / "cohesion.json").write_text(json.dumps(analytics.cohesion_series(term)))
    (agg_dir / "dissenters.json").write_text(
        json.dumps(analytics.dissenter_league(term), ensure_ascii=False)
    )

    # AI-side analytics — the same chamber read off the parties' own documents.
    # Skipped entirely when the run has no decisions, so an AI-less export does
    # not leave three empty files behind claiming otherwise.
    # A term exported before its first analysed vote had none, and may have them
    # now or lose them again (a pruned run): the three files follow the run.
    ai_files = ("ai_pairs_matrix.json", "by_area.json", "flips.json")
    if not any(r["ai"] for r in ai_rows):
        for name in ai_files:
            (agg_dir / name).unlink(missing_ok=True)
    else:
        (agg_dir / "ai_pairs_matrix.json").write_text(
            json.dumps(
                aivotes.pairs_matrix([
                    {"rm": r["rm"], "ai": {p: d["rost"] for p, d in r["ai"].items()}}
                    for r in ai_rows
                    if r["ai"]
                ])
            )
        )
        (agg_dir / "by_area.json").write_text(
            json.dumps(aivotes.area_stats(ai_rows), ensure_ascii=False)
        )
        (agg_dir / "flips.json").write_text(
            json.dumps(aivotes.flip_summary(ai_rows), ensure_ascii=False)
        )

    import gzip

    downloads = SITE_DATA_DIR.parents[1] / "public" / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    # every term: these are the votes themselves, each row carrying its riksmöte
    all_positions.with_columns(
        pl.col("parti").replace_strict(party_order, default=99, return_dtype=pl.Int32).alias("_order")
    ).sort("votering_id", "_order").drop("_order").write_csv(downloads / "party_positions.csv")
    all_cases.drop("alternatives", "references").write_csv(downloads / "cases.csv")
    # Open-data case-metadata export: full casemeta records (incl. at_stake, the
    # decision/ja/nej brief and the de-leaked agent view), one JSONL row per
    # exported case that has a record.
    with open(downloads / "case-metadata.jsonl", "w") as f:
        for row in index:
            rec = metadata_by_vid.get(row["id"])
            if rec:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    # only for a run that has decided something: a term exported before its
    # first analysed vote would otherwise publish an empty archive under its name
    if run_id and decisions:
        sim_dir = RESULTS_DIR / "simulations" / run_id
        lines = []
        for f in sorted(sim_dir.glob("*.jsonl")):
            lines.append(f.read_text())
        # mtime=0: gzip stamps the current time into the header by default, so an
        # unchanged simulation still produced a byte-different 1 MB blob on every
        # export. Pinning it keeps the committed artifact reproducible.
        with gzip.GzipFile(downloads / f"decisions-{run_id}.jsonl.gz", "wb", mtime=0) as gz:
            gz.write("".join(lines).encode())

    from aidag.metadata import policy_area_labels

    # One run per term, kept by term: exporting the sitting term must not make
    # the site forget which run stands behind the closed one. `run_id` stays the
    # default term's, which is what a term-less page renders.
    meta_path = SITE_DATA_DIR / "meta.json"
    runs = json.loads(meta_path.read_text(encoding="utf-8")).get("runs", {}) if meta_path.exists() else {}
    runs = {t.id: runs[t.id] for t in terms.TERMS if runs.get(t.id)}
    if run_id and decisions:
        runs[term.id] = run_id
    else:
        runs.pop(term.id, None)
    if term.id == terms.DEFAULT_TERM:
        default_run = run_id
    else:
        default_run = (
            json.loads(meta_path.read_text(encoding="utf-8")).get("run_id") if meta_path.exists() else None
        )
    meta = {
        "run_id": default_run,
        # term -> the run whose decisions the site shows for it; a term with
        # votes and no analysed one yet is absent
        "runs": runs,
        "n_cases": len(index),
        "parties": {
            code: {**info, "seats_order": HEMICYCLE_ORDER.index(code)}
            for code, info in PARTIES.items()
        },
        "hemicycle_order": HEMICYCLE_ORDER,
        # policy_area code -> {sv, en} localized filter/chip labels (run-independent)
        "policy_areas": policy_area_labels(),
        # Date-gated party-programme versions, oldest-first, mirroring
        # PARTY_PROGRAMS. A citation records only document="partiprogram", and
        # most parties have replaced theirs mid-term, so the site cannot tell
        # which file a quote came from without the adoption dates: the applicable
        # version is the last one whose `from` <= the vote date, the same rule the
        # agent's context was built with. Without this the site simply dropped the
        # link, leaving partiprogram quotes unverifiable.
        "party_programs": {
            code: [
                {"slug": f"partiprogram-{code.lower()}-{v['from'][:4]}", "from": v["from"]}
                for v in versions
            ]
            for code, versions in PARTY_PROGRAMS.items()
        },
        # A party's second document of a kind, and the terms read against it
        # (config.PLAN_SUPPLEMENTS). The site lists it as that term's plan and
        # titles its page from here; which citation is from it is on the
        # citation (`doc`), decided against the texts by `second_document`.
        "plan_supplements": {
            slug: {k: d[k] for k in ("code", "part_of", "from", "dated", "label")}
            | {"terms": list(d["terms"])}
            for slug, d in PLAN_SUPPLEMENTS.items()
        },
        "attribution": RIKSDAG_ATTRIBUTION,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    export_terms()
    export_decision_docs(all_cases["dok_id"].unique().to_list())
    print(
        f"exported {len(term_index)} cases of term {term.id} to {SITE_DATA_DIR} (run_id={run_id}); "
        f"the index holds {len(index)} across {len({terms.term_of_rm(r['rm']).id for r in index})} term(s)"
    )

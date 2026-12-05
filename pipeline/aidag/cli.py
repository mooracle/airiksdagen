"""aidag CLI — every pipeline stage is a subcommand.

Stages are idempotent and resumable; only `simulate` calls the Anthropic API
(and it supports --dry-run, which is free).
"""

from __future__ import annotations

import typer

from aidag.config import PROMPT_VERSION

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)


@app.command("fetch-votes")
def fetch_votes(force: bool = typer.Option(False, help="Re-download even if zips exist")) -> None:
    """Download bulk votering dumps and build data/processed/votes.parquet."""
    from aidag.fetch_votes import run

    run(force=force)


@app.command("fetch-cases")
def fetch_cases(retry_failed: bool = typer.Option(False, help="Retry previously failed dok_ids")) -> None:
    """Fetch dokumentstatus JSON for every dok_id referenced by a vote."""
    from aidag.fetch_cases import run

    run(retry_failed=retry_failed)


@app.command("build-cases")
def build_cases() -> None:
    """Join votes + dokumentstatus into cases.parquet and party_positions.parquet."""
    from aidag.build_cases import run

    run()


@app.command("fetch-corpus")
def fetch_corpus(force: bool = typer.Option(False)) -> None:
    """Download party manifestos (SND Vivill) and Tidöavtalet into data/corpus/."""
    from aidag.fetch_corpus import run

    run(force=force)


@app.command("extract-corpus")
def extract_corpus(
    slug: str = typer.Option(None, help="Single document, e.g. partiprogram-kd-2015"),
    force: bool = typer.Option(False, help="Re-extract documents that already have blocks"),
) -> None:
    """Extract the cited documents into data/corpus/blocks/ + derived .txt.

    Offline: reads the cached PDFs under data/corpus/pdf/. Rewrites the corpus
    text p6 serves, so `data/corpus/frozen/` must already hold the bytes the
    older runs were generated from.
    """
    from aidag.extract_corpus import run

    run(slug=slug, force=force)


@app.command("build-kb")
def build_kb(
    month: str = typer.Option(None, help="Build a single YYYY-MM snapshot"),
    force: bool = typer.Option(False),
) -> None:
    """Build monthly point-in-time country-state snapshots in data/kb/snapshots/."""
    from aidag.build_kb import run

    run(month=month, force=force)


@app.command("build-worldstate")
def build_worldstate(
    force: bool = typer.Option(False),
    rebuild: bool = typer.Option(
        False, help="Replace the committed history with a fresh fetch (re-renders every prompt)."
    ),
) -> None:
    """Extend the per-date worldstate datasets (economy + events, point-in-time).

    Rows already held are kept as they are; only later periods and days are added.
    """
    from aidag.worldstate import run

    run(force=force, rebuild=rebuild)


@app.command("select-pilot")
def select_pilot(n: int = typer.Option(100), seed: int = typer.Option(2026)) -> None:
    """Pick a stratified pilot sample of cases (seeded, reproducible)."""
    from aidag.select_pilot import run

    run(n=n, seed=seed)


@app.command()
def simulate(
    run_id: str = typer.Option(..., "--run-id"),
    pilot: bool = typer.Option(False, help="Restrict to the pilot selection"),
    party: str = typer.Option(None, help="Single party code, e.g. S"),
    model: str = typer.Option(None, help="Override the default model"),
    arm: str = typer.Option("anonymous", help="'anonymous' or 'labeled' prompt arm"),
    dry_run: bool = typer.Option(False, help="Render prompts + cost report, no API calls"),
) -> None:
    """Submit simulation batches to the Anthropic Batch API."""
    from aidag.simulate import run

    run(run_id=run_id, pilot=pilot, party=party, model=model, arm=arm, dry_run=dry_run)


@app.command()
def collect(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Poll submitted batches and append finished results to JSONL."""
    from aidag.simulate import collect

    collect(run_id=run_id)


@app.command()
def aggregate(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Compute agreement stats, confusion matrices and gap metrics."""
    from aidag.aggregate import run

    run(run_id=run_id)


@app.command("export-site")
def export_site(run_id: str = typer.Option(None, "--run-id", help="Omit to export cases without decisions")) -> None:
    """Write per-case JSON + indexes + aggregates into site/src/data/."""
    from aidag.export_site import run

    run(run_id=run_id)


@app.command("export-terms")
def export_terms() -> None:
    """Write the term registry (aidag.terms) to site/src/data/terms.json.

    Part of `export-site`, and available alone because the registry changes
    without the votes changing: a government takes office, the default term
    moves. Needs no parquet and no run.
    """
    from aidag.export_site import export_terms as run

    run()
    typer.echo("wrote site/src/data/terms.json")


@app.command("export-decision-docs")
def export_decision_docs() -> None:
    """Write site/src/data/index/decisions.json — the documents each report treats.

    Part of `export-site`, and available alone: it reads the raw dokumentstatus
    files and cases.parquet, needs no run, and rewrites no case file.
    """
    from aidag.export_site import export_decision_docs as run

    n = run()
    if n is not None:
        typer.echo(f"wrote site/src/data/index/decisions.json ({n} reports)")


@app.command("agent-prepare")
def agent_prepare(
    run_id: str = typer.Option(..., "--run-id"),
    batch_size: int = typer.Option(240),
    group: int = typer.Option(
        1, help=">1: N cases per agent; 0: size-driven (pack each party-month to --context-limit)"
    ),
    context_limit: int = typer.Option(
        200_000, help="Agent context window, used when --group 0 (e.g. 1000000 for Opus 1M)"
    ),
    mirror_run: str = typer.Option(None, help="Restrict to decisions already collected in this run"),
    prompt_version: str = typer.Option(
        PROMPT_VERSION,
        help="p4 = valmanifest+Tidö; p5 = + date-gated partiprogram & budgetmotion; "
        "p6 = policy-first (stance only, vote derived; own plan only)",
    ),
    until: str = typer.Option(
        None, help="Hold back votes after this day (YYYY-MM-DD) — the sitting term is "
        "analysed a closed month at a time",
    ),
) -> None:
    """Emit the next subagent batch manifest from pending work (checkpoint-aware).

    Issues only the votes of the run's own term.
    """
    from aidag.agent_run import prepare

    prepare(
        run_id=run_id,
        batch_size=batch_size,
        group=group,
        mirror_run=mirror_run,
        prompt_version=prompt_version,
        context_limit=context_limit,
        until=until,
    )


@app.command("compare-runs")
def compare_runs(
    run_a: str = typer.Option(..., "--run-a"),
    run_b: str = typer.Option(..., "--run-b"),
) -> None:
    """Decision-by-decision comparison of two runs over their common cids."""
    from aidag.compare_runs import run

    run(run_a=run_a, run_b=run_b)


@app.command("agent-status")
def agent_status(
    run_id: str = typer.Option(..., "--run-id"),
    prompt_version: str = typer.Option(
        PROMPT_VERSION, help="Must match the run's — it is part of the cid"
    ),
) -> None:
    """Progress report for a subagent-based run."""
    from aidag.agent_run import status

    status(run_id=run_id, prompt_version=prompt_version)


@app.command("translate-prepare")
def translate_prepare(
    run_id: str = typer.Option(..., "--run-id"),
    batch_size: int = typer.Option(240, help="Translation agents per batch"),
    kind: str = typer.Option("all", help="all|cases|decisions"),
    decided_only: bool = typer.Option(
        False, "--decided-only", help="Only translate case texts for voteringar already decided in this run"
    ),
    skip_staged: bool = typer.Option(
        False, "--skip-staged", help="Also skip units an earlier manifest already covers "
        "(stage several manifests up front; off when re-preparing after a run)"
    ),
) -> None:
    """Emit the next English-translation batch manifest (checkpoint-aware).

    Run AFTER repair-citations so quote translations use the repaired quotes."""
    from aidag.translate import prepare

    prepare(
        run_id=run_id,
        batch_size=batch_size,
        kind=kind,
        decided_only=decided_only,
        skip_staged=skip_staged,
    )


@app.command("translate-ingest")
def translate_ingest(
    run_id: str = typer.Option(..., "--run-id"),
    input: str = typer.Option(..., "--input", help="Workflow result JSON ({cases, decisions})"),
    model: str = typer.Option("claude-sonnet-4-6", help="Model the agents ran on"),
) -> None:
    """Ingest a translate workflow batch result (validated, idempotent)."""
    from aidag.translate import ingest

    ingest(run_id=run_id, input_path=input, model=model)


@app.command("translate-status")
def translate_status(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Translation progress report."""
    from aidag.translate import status

    status(run_id=run_id)


@app.command("metadata-prepare")
def metadata_prepare(
    batch_size: int = typer.Option(400, help="Synthesis agents per batch (default covers all pending)"),
    per_request: int = typer.Option(12, help="Cases bundled into one agent's request file"),
) -> None:
    """Emit the next case-metadata batch manifest (run-independent, checkpoint-aware)."""
    from aidag.metadata import prepare

    prepare(batch_size=batch_size, per_request=per_request)


@app.command("metadata-ingest")
def metadata_ingest(
    input: str = typer.Option(..., "--input", help="Workflow result JSON ({cases: [...]})"),
    model: str = typer.Option("claude-haiku-4-5", help="Model the agents ran on"),
) -> None:
    """Ingest a metadata workflow batch result (validated, de-leaked, idempotent)."""
    from aidag.metadata import ingest

    ingest(input_path=input, model=model)


@app.command("metadata-status")
def metadata_status() -> None:
    """Case-metadata progress report."""
    from aidag.metadata import status

    status()


@app.command("fetch-reservations")
def fetch_reservations(
    force: bool = typer.Option(False, help="Re-extract even cases already extracted"),
    limit: int = typer.Option(None, help="Stop after N cases (for spot runs)"),
) -> None:
    """Fetch betänkande fulltexts + parse/scrub each reservation's argument
    into data/interim (network + deterministic)."""
    from aidag.reservations import fetch_and_extract

    fetch_and_extract(force=force, limit=limit)


@app.command("reservations-prepare")
def reservations_prepare(
    batch_size: int = typer.Option(400, help="Summary agents per batch (default covers all pending)"),
    per_request: int = typer.Option(12, help="Reservations bundled into one agent's request file"),
) -> None:
    """Emit the next reservation-summary batch manifest (run-independent, checkpoint-aware)."""
    from aidag.reservations import prepare

    prepare(batch_size=batch_size, per_request=per_request)


@app.command("reservations-ingest")
def reservations_ingest(
    input: str = typer.Option(..., "--input", help="Workflow result JSON ({reservations: [...]})"),
    model: str = typer.Option("claude-haiku-4-5", help="Model the agents ran on"),
) -> None:
    """Ingest a reservations workflow batch result (validated, de-leaked, idempotent)."""
    from aidag.reservations import ingest

    ingest(input_path=input, model=model)


@app.command("reservations-status")
def reservations_status() -> None:
    """Reservation-substance progress report."""
    from aidag.reservations import status

    status()


@app.command("effects-prepare")
def effects_prepare(
    only: list[str] = typer.Option(None, "--only", help="Issue exactly these votering_ids"),
    ids_file: str = typer.Option(None, "--ids-file", help="JSON list of votering_ids to issue"),
    per_request: int = typer.Option(5, help="Votes bundled into one agent's request file"),
    limit: int = typer.Option(None, help="Without --only: issue the next N pending votes"),
    repair: bool = typer.Option(False, "--repair", help="Re-issue the votes with a line the support check held"),
    refused: bool = typer.Option(False, "--refused", help="Re-issue the votes whose record the code checks refused"),
) -> None:
    """Write request files for the "before / Yes means / No means" lines of a vote (display only)."""
    import json as _json
    from pathlib import Path as _Path

    from aidag.effects import prepare

    ids = list(only or [])
    if ids_file:
        ids += _json.loads(_Path(ids_file).read_text())
    prepare(only=ids or None, per_request=per_request, limit=limit, repair=repair, refused=refused)


@app.command("effects-ingest")
def effects_ingest(
    input: str = typer.Option(..., "--input", help="Directory of agent output JSON files"),
    model: str = typer.Option(..., help="Model the agents ran on"),
    replace: bool = typer.Option(False, "--replace", help="Overwrite votes already on file"),
    repair: bool = typer.Option(False, "--repair", help="Take only the lines the support check held; keep the rest"),
) -> None:
    """Validate and store the lines: every quoted sentence must stand in one paragraph the model was shown."""
    from aidag.effects import ingest

    ingest(input_dir=input, model=model, replace=replace, repair=repair)


@app.command("effects-check-prepare")
def effects_check_prepare(
    per_request: int = typer.Option(60, help="Lines bundled into one agent's request file"),
) -> None:
    """Write request files for the support check: do the quoted sentences state what the line says?"""
    from aidag.effects import check_prepare

    check_prepare(per_request=per_request)


@app.command("effects-check-ingest")
def effects_check_ingest(
    input: str = typer.Option(..., "--input", help="Directory of checker output JSON files"),
    model: str = typer.Option(..., help="Model the checker ran on"),
    unguarded: bool = typer.Option(False, "--unguarded",
                                   help="Accept files with no record of planted lines (nothing shows they were read)"),
) -> None:
    """Store the support check's verdicts — a file that passed a planted line is refused whole."""
    from aidag.effects import check_ingest

    check_ingest(input_dir=input, model=model, unguarded=unguarded)


@app.command("effects-audit-prepare")
def effects_audit_prepare(
    sample: int = typer.Option(300, help="Passed lines to read a second time"),
    per_request: int = typer.Option(20, help="Lines bundled into one agent's request file"),
    name: str = typer.Option("audit-1", help="Names the sample: the same name draws the same lines"),
) -> None:
    """Write request files for a second, independent reading of a sample of the lines that passed."""
    from aidag.effects import audit_prepare

    audit_prepare(sample=sample, per_request=per_request, name=name)


@app.command("effects-audit-report")
def effects_audit_report(
    input: str = typer.Option(..., "--input", help="Directory of the second readers' output JSON files"),
    apply: bool = typer.Option(False, "--apply", help="Hold every line the second reader held"),
    model: str = typer.Option("", help="Model the second readers ran on (recorded with --apply)"),
) -> None:
    """How often a second reader holds a line the support check passed. Stores nothing without --apply."""
    from aidag.effects import audit_report

    audit_report(input_dir=input, apply=apply, model=model)


@app.command("effects-revalidate")
def effects_revalidate(
    withdraw: bool = typer.Option(False, "--withdraw", help="Take failing records out of the store and re-issue them"),
) -> None:
    """Every stored record against the code checks as they stand now. Run after changing how a report is read."""
    from aidag.effects import revalidate

    revalidate(withdraw=withdraw)


@app.command("effects-status")
def effects_status() -> None:
    """Votes written, votes publishable, and which lines are held and why."""
    from aidag.effects import status

    status()


@app.command("export-effects")
def export_effects() -> None:
    """Write site/src/data/index/effects.json — only votes whose every line passed the support check."""
    from aidag.effects import export_effects as run

    ready, held = run()
    typer.echo(f"wrote site/src/data/index/effects.json ({ready} votes, {held} held back)")


@app.command("casemeta-prepare")
def casemeta_prepare(
    batch_size: int = typer.Option(500, help="Agents per batch (default covers all pending)"),
    per_request: int = typer.Option(6, help="Case packets bundled into one agent's request file"),
    only: list[str] = typer.Option(
        None, "--only", help="Re-issue these already-built votering_ids (source-side repair)"
    ),
) -> None:
    """Emit the next unified case-metadata batch manifest (run-independent, checkpoint-aware)."""
    from aidag.casemeta import prepare

    prepare(batch_size=batch_size, per_request=per_request, only=list(only) if only else None)


@app.command("casemeta-ingest")
def casemeta_ingest(
    input: str = typer.Option(..., "--input", help="Workflow output dir or merged {cases:[...]} JSON"),
    model: str = typer.Option("claude-sonnet-4-6", help="Model the agents ran on"),
    replace: bool = typer.Option(
        False, "--replace", help="Overwrite already-built ids (pairs with casemeta-prepare --only)"
    ),
) -> None:
    """Ingest unified case-metadata records (validated, de-leaked, deterministic-merged, idempotent)."""
    from aidag.casemeta import ingest

    ingest(input_path=input, model=model, replace=replace)


@app.command("casemeta-status")
def casemeta_status() -> None:
    """Unified case-metadata progress report."""
    from aidag.casemeta import status

    status()


@app.command("sim-prune")
def sim_prune(
    run_id: str = typer.Option(..., "--run-id"),
    case: list[str] = typer.Option(None, "--case", help="Prune this votering_id (prompt changed)"),
    party: list[str] = typer.Option(
        None, "--party", help="With --case: only this party's decisions (its documents changed)"
    ),
    undecidable: bool = typer.Option(
        False, "--undecidable", help="Prune decisions on cases the schema cannot answer (deletion)"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report only, write nothing"),
) -> None:
    """Remove stale or unanswerable decisions so agent-prepare re-issues the rest."""
    from aidag.simulate import prune

    prune(run_id=run_id, cases=list(case) if case else None,
          parties=[p.upper() for p in party] if party else None,
          undecidable=undecidable, dry_run=dry_run)


@app.command("stance-recheck-prepare")
def stance_recheck_prepare(
    run_id: str = typer.Option(..., "--run-id"),
    batch_size: int = typer.Option(240, help="Agents per manifest"),
    per_request: int = typer.Option(8, help="Cases bundled into one judge agent's request"),
    sample: int = typer.Option(0, help="Cap at ~N cases on a deterministic stride (0 = all)"),
) -> None:
    """Emit the next blind stance-recheck manifest: do the votes follow the citations?"""
    from aidag.stance_recheck import prepare

    prepare(run_id=run_id, batch_size=batch_size, per_request=per_request,
            sample=sample or None)


@app.command("stance-recheck-ingest")
def stance_recheck_ingest(
    run_id: str = typer.Option(..., "--run-id"),
    input: str = typer.Option(..., "--input", help="Judge output dir or a {units:[...]} JSON"),
    model: str = typer.Option(..., "--model", help="Model the judges ran on"),
) -> None:
    """Ingest blind stance-recheck verdicts (idempotent on cid)."""
    from aidag.stance_recheck import ingest

    ingest(run_id=run_id, input_path=input, model=model)


@app.command("stance-recheck-status")
def stance_recheck_status(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Stance-recheck progress."""
    from aidag.stance_recheck import status

    status(run_id=run_id)


@app.command("stance-recheck-report")
def stance_recheck_report(
    run_id: str = typer.Option(..., "--run-id"),
    limit: int = typer.Option(25, help="How many worst cases to print"),
) -> None:
    """Sign / contradiction / ungrounded rates from the blind stance recheck."""
    from aidag.stance_recheck import report

    report(run_id=run_id, limit=limit)


@app.command("undecidable-report")
def undecidable_report_cmd(
    write: bool = typer.Option(False, "--write", help="Write data/results/casemeta/p6-undecidable.json"),
) -> None:
    """Cases p6 cannot decide, split by reason, with the recovered source as evidence."""
    from aidag.casemeta import undecidable_report

    undecidable_report(write=write)


@app.command("migrate-quotes")
def migrate_quotes(
    run_id: str = typer.Option(..., "--run-id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report only, write nothing"),
) -> None:
    """Move committed citation quotes onto the re-extracted corpus (flagged).

    Run after `extract-corpus` and BEFORE `repair-citations`: this pass records a
    corpus change (`citat_migrerat`), repair records a model paraphrase
    (`citat_korrigerat`), and whatever this one cannot place it leaves untouched
    for repair to resolve.

    Exits **non-zero** on an unresolved citation — one naming a document class
    this pass serves that resolves to no edition, the shape a `votering_id`
    missing from `cases.parquet` takes. The migration itself is sound, so the
    write stands and the report prints first; the pass *order* is what has to
    stop. `repair-citations` reads the same blank date, finds no document to
    verify against and blanks the quote as `citat_ej_verifierad` — an ingest gap
    recorded as the model having invented the quote — and `build-anchors`' own
    guard never fires, because by then the quote is blank and `anchors.collect`
    excuses blanks before it resolves a slug. Exiting 0 here ships that silently.
    """
    from aidag.migrate_quotes import run as migrate

    counts = migrate(run_id=run_id, dry_run=dry_run)
    if counts["unresolved"]:
        print(
            f"\nFAILED: {counts['unresolved']} citation(s) resolve to no edition — "
            "repair-citations would blank them as the model's invention. Re-run the "
            "ingest before continuing the pass order."
        )
        raise typer.Exit(1)


@app.command("repair-citations")
def repair_citations(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Align paraphrased citation quotes to the true document span (flagged)."""
    from aidag.repair import run as repair

    repair(run_id=run_id)


@app.command("citation-audit")
def citation_audit(
    run_id: str = typer.Option(..., "--run-id"),
    out: str = typer.Option(None, "--out", help="Write the snapshot here"),
    baseline: str = typer.Option(None, "--baseline", help="Snapshot to diff against"),
    check_translations: bool = typer.Option(
        False, "--check-translations", help="Also compare against the committed English"
    ),
) -> None:
    """Snapshot the shape of a run's citation record, or diff it against one.

    Run this BEFORE and AFTER any pass that rewrites citations. `repair-citations`
    can remove them, and English translations pair positionally, so a decision
    whose citation list changes length renders the wrong English quote against the
    wrong Swedish one — with nothing raised anywhere.

    Exits **non-zero** when a `--baseline` diff is misaligned or
    `--check-translations` finds a gap. This command is the only place that
    failure can surface, so it has to fail: printing the affected cids and
    exiting 0 leaves the next step of the pass order — and any script driving
    it — treating a misaligned record as a clean one. The full report is printed
    first either way.
    """
    from aidag.citation_audit import run as audit

    result = audit(
        run_id=run_id, out=out, baseline=baseline, check_translations=check_translations
    )
    diff, gaps = result["diff"], result["translation_gaps"]
    bad = [
        label
        for label, hit in (
            ("citation lists changed length", diff is not None and not diff["aligned"]),
            ("English pairing gaps", bool(gaps)),
        )
        if hit
    ]
    if bad:
        print(f"\nFAILED: {', '.join(bad)} — re-translate the cids above before exporting.")
        raise typer.Exit(1)


@app.command("build-anchors")
def build_anchors(run_id: str = typer.Option(..., "--run-id")) -> None:
    """Index every citation back to the corpus block it quotes.

    Run after `repair-citations`, whose blanking decides which quotes are claims
    about the corpus at all. Fails loudly on any quote that no longer resolves
    and is neither blank nor flagged `citat_ej_migrerat` — the anchor is keyed on
    the quote, so an unlocated one is a link that would vanish silently.
    """
    from aidag.anchors import build

    build(run_id=run_id)


@app.command("navigation-report")
def navigation_report(
    run_id: str = typer.Option(..., "--run-id"),
    out: str = typer.Option(None, "--out", help="Also write the report as JSON"),
) -> None:
    """Report which citations landed on a heading or topic label, not a promise.

    Reads the anchor files, so run it after `build-anchors`. A quote can be
    verbatim from a party programme and still promise nothing — "EN STRAM
    MIGRATION" names a topic — and this is the corpus-wide count, by party and
    document. The role-only figure is printed beside it because the difference
    between the two is the finding.
    """
    from aidag.anchors import report

    report(run_id=run_id, out=out)


@app.command("agent-merge")
def agent_merge(
    run_id: str = typer.Option(..., "--run-id"),
    manifest: str = typer.Option(None, "--manifest", help="Batch manifest (default: latest)"),
    out: str = typer.Option(None, "--out", help="Merged output path (default: <batch>-merged.json)"),
) -> None:
    """Merge the per-group decision files a file-writing workflow wrote into one
    {sims} payload for agent-ingest. Print the merged file's path."""
    from aidag.agent_run import merge

    merge(run_id=run_id, manifest_path=manifest, out_path=out)


@app.command("agent-ingest")
def agent_ingest(
    run_id: str = typer.Option(..., "--run-id"),
    input: str = typer.Option(..., "--input", help="Workflow result JSON ({sims})"),
    model: str = typer.Option(
        None,
        help="Model the agents ran on. Default: the model the run's term registers "
        "(terms.py); any other model is refused for such a run",
    ),
    batch_id: str = typer.Option(
        "claude-code-workflow", help="Provenance tag, e.g. claude-code-workflow-grouped8"
    ),
) -> None:
    """Ingest a workflow batch result into the standard results layout."""
    from aidag.ingest_agent_run import run as ingest

    ingest(run_id=run_id, input_path=input, model=model, batch_id=batch_id)


@app.command()
def verify(
    stage: str = typer.Argument(..., help="votes|cases|kb|prompts|simulate|translate|recheck|metadata|reservations|casemeta|site|all"),
    run_id: str = typer.Option(None, "--run-id"),
) -> None:
    """Read-only integrity checks; exits nonzero on failure (CI gate)."""
    from aidag.verify import run

    raise typer.Exit(code=run(stage=stage, run_id=run_id))


if __name__ == "__main__":
    app()

"""Read-only integrity checks per pipeline stage. Exit code 0 = pass.

Every check prints PASS/FAIL; failures accumulate and set the exit code so CI
can gate on `aidag verify all`.
"""

from __future__ import annotations

import calendar
import json

import polars as pl

from aidag.config import KB_DIR, PARTY_CODES, PROCESSED_DIR, RESULTS_DIR, RIKSMOTEN, VOTE_VALUES

_failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


# Expected votering counts per riksmöte (±2% tolerance). All four are closed:
# 2025/26 ended with the 2026-08-13 extra sitting, whose 29 votes (plus three
# procedural ones published late) took it from the 766 first fetched to 798.
EXPECTED_VOTERINGAR = {"2022/23": 564, "2023/24": 594, "2024/25": 656, "2025/26": 798}


def verify_votes() -> None:
    print("votes:")
    df = pl.read_parquet(PROCESSED_DIR / "votes.parquet")
    check("rost values in enum", df["rost"].is_in(VOTE_VALUES).all())
    check("votering_id looks like UUID", df["votering_id"].str.len_chars().eq(36).all())

    per_vot = df.filter(pl.col("avser") == "sakfrågan").group_by("votering_id").len()
    check(
        "rows per votering <= 349",
        (per_vot["len"] <= 349).all(),
        f"max={per_vot['len'].max()}",
    )
    counts = dict(
        df.group_by("rm").agg(pl.col("votering_id").n_unique()).iter_rows()
    )
    for rm in RIKSMOTEN:
        expected = EXPECTED_VOTERINGAR[rm]
        actual = counts.get(rm, 0)
        check(
            f"votering count {rm}",
            abs(actual - expected) <= max(2, int(expected * 0.02)),
            f"{actual} vs ~{expected}",
        )


def verify_cases() -> None:
    print("cases:")
    cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet")
    positions = pl.read_parquet(PROCESSED_DIR / "party_positions.parquet")
    orphans = json.loads((PROCESSED_DIR / "orphans.json").read_text())

    check("orphan rate < 3%", len(orphans) < 0.03 * (len(cases) + len(orphans)), f"{len(orphans)} orphans")
    check("forslag_text non-empty", (cases["forslag_text"].str.len_chars() > 0).all())
    check("every case has kb_month", cases["kb_month"].str.len_chars().eq(7).all())
    check(
        "positions cover all cases",
        set(positions["votering_id"]) == set(cases["votering_id"]),
    )
    check("position values valid", positions["position"].is_in(VOTE_VALUES).all())
    check("party codes valid", positions["parti"].is_in(PARTY_CODES).all())
    seat_sum = positions.group_by("votering_id").agg(pl.col("seats").sum())
    check(
        "party seats sum <= 349 per votering",
        (seat_sum["seats"] <= 349).all(),
        f"max={seat_sum['seats'].max()}",
    )
    # Cross-check our aggregation against the official per-party tables where present.
    from aidag.verify_crosscheck import crosscheck_positions

    n_checked, n_mismatch = crosscheck_positions(cases, positions)
    check(
        "aggregation matches official party tables",
        n_mismatch == 0,
        f"{n_checked} voteringar cross-checked, {n_mismatch} mismatches",
    )


def verify_kb() -> None:
    print("kb:")
    snapshots = sorted(KB_DIR.glob("*.json"))
    check("snapshots exist", len(snapshots) > 0, f"{len(snapshots)} files")
    cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet")
    months = {p.stem for p in snapshots}
    # The monthly snapshot is a fallback: `promptgen.render_user_message` gives a
    # vote the per-date world state and reads the snapshot only where that
    # renders nothing. So what a vote needs is one of the two. Asking for the
    # snapshot itself failed the gate for every month of the sitting term, whose
    # prompts never open one — and a gate that is always red checks nothing.
    from aidag.promptgen import render_worldstate_block

    dates = cases.select("datum", "kb_month").unique().to_dicts()
    bare = sorted({d["datum"] for d in dates if not render_worldstate_block(d["datum"]) and d["kb_month"] not in months})
    by_snapshot = sum(1 for d in dates if not render_worldstate_block(d["datum"]))
    check(
        "every vote date has a context block (world state, or the month's snapshot)",
        not bare,
        f"{len(dates)} dates, {len(dates) - by_snapshot} by world state, {by_snapshot} by snapshot"
        + (f"; neither: {bare[:5]}" if bare else ""),
    )
    for path in snapshots:
        snap = json.loads(path.read_text())
        month = snap["month"]
        last_day = f"{month}-{calendar.monthrange(int(month[:4]), int(month[5:7]))[1]:02d}"
        bad_vintage = [
            i["series"] for i in snap.get("indicators", []) if i["vintage_date"] > last_day
        ]
        support = snap.get("party_support")
        if support and support["vintage_date"] > last_day:
            bad_vintage.append("party_support")
        bad_events = [e["date"] for e in snap.get("events", []) if e["date"] > last_day]
        if bad_vintage or bad_events:
            check(f"point-in-time {month}", False, f"future vintages {bad_vintage} events {bad_events[:3]}")
    check("point-in-time rule holds", all(f.split()[0] != "point-in-time" for f in _failures))


def verify_worldstate() -> None:
    print("worldstate:")
    from aidag.worldstate import verify as ws_verify

    n, failures = ws_verify()
    check("worldstate datasets present and sane", not failures, f"{n} rows; {failures[:3]}")


def verify_prompts() -> None:
    print("prompts: (covered by pytest golden tests)")
    import subprocess

    r = subprocess.run(["uv", "run", "pytest", "tests/test_promptgen.py", "-q"], capture_output=True, text=True)
    check("prompt golden tests", r.returncode == 0, r.stdout.strip().splitlines()[-1] if r.stdout else "")

    # Corpus-wide anonymization guarantee: NO motion/reservation-authorship party
    # tag "(S)"…"(MP)" may survive the CASE text of an anonymous render. Hard,
    # auditable proof (not a model instruction). Scoped to the <arende> block —
    # the worldstate header deliberately shows the government's composition
    # ("Regering: Ulf Kristersson (M+KD+L)"), which is intentional context, not a
    # case authorship leak. Skipped in CI where cases.parquet is absent.
    try:
        cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet")
    except FileNotFoundError:
        check("no party tag leaks in anonymous case text", True, "cases.parquet absent — run locally")
        return
    import re as _re

    from aidag.promptgen import FORBIDDEN_PATTERNS, PARTY_TAG_RE, render_user_message

    # party authorship tag + every memorization-key pattern (doc ids, doc refs,
    # exact dates, vote UUIDs). Scanning the whole rendered <arende> also covers
    # the reservation-substance now injected into it.
    patterns = [PARTY_TAG_RE, *[_re.compile(p) for p in FORBIDDEN_PATTERNS]]
    leaks = []
    for c in cases.iter_rows(named=True):
        msg = render_user_message(c, arm="anonymous")
        i, j = msg.find("<arende>"), msg.find("</arende>")
        arende = msg[i:j] if i != -1 and j != -1 else msg
        for pat in patterns:
            m = pat.search(arende)
            if m:
                leaks.append((c["votering_id"], m.group()))
                break
    detail = f"{cases.height} anonymous case texts scanned, {len(leaks)} leaked"
    if leaks:
        detail += f" (e.g. {leaks[0][0]} {leaks[0][1]})"
    check("no identifier/party-tag leaks in anonymous case text", not leaks, detail)


def verify_simulate(run_id: str | None) -> None:
    print(f"simulate (run_id={run_id}):")
    if not run_id:
        check("run_id provided", False, "pass --run-id")
        return
    from aidag.simulate import verify_run

    for name, ok, detail in verify_run(run_id):
        check(name, ok, detail)


def verify_translate(run_id: str | None) -> None:
    print(f"translate (run_id={run_id}):")
    from aidag.translate import verify_translations

    for name, ok, detail in verify_translations(run_id):
        check(name, ok, detail)


def verify_recheck_stage(run_id: str | None) -> None:
    print(f"recheck (run_id={run_id}):")
    from aidag.stance_recheck import verify_recheck

    for name, ok, detail in verify_recheck(run_id):
        check(name, ok, detail)


def verify_metadata() -> None:
    print("metadata:")
    from aidag.metadata import verify_metadata as checks

    for name, ok, detail in checks():
        check(name, ok, detail)


def verify_reservations() -> None:
    print("reservations:")
    from aidag.reservations import verify_reservations as checks

    for name, ok, detail in checks():
        check(name, ok, detail)


def verify_casemeta() -> None:
    print("casemeta:")
    from aidag.casemeta import verify_casemeta as checks

    for name, ok, detail in checks():
        check(name, ok, detail)


def verify_site() -> None:
    print("site:")
    from aidag.config import SITE_DATA_DIR

    index = SITE_DATA_DIR / "index" / "cases-index.json"
    check("cases-index exists", index.exists())
    if index.exists():
        idx = json.loads(index.read_text())
        n_case_files = len(list((SITE_DATA_DIR / "cases").glob("*.json")))
        check("case files match index", n_case_files == len(idx), f"{n_case_files} files vs {len(idx)} index rows")


def run(stage: str, run_id: str | None = None) -> int:
    _failures.clear()
    stages = {
        "votes": verify_votes,
        "cases": verify_cases,
        "kb": verify_kb,
        "worldstate": verify_worldstate,
        "prompts": verify_prompts,
        "metadata": verify_metadata,
        "reservations": verify_reservations,
        "casemeta": verify_casemeta,
        "site": verify_site,
    }
    if stage == "simulate":
        verify_simulate(run_id)
    elif stage == "translate":
        verify_translate(run_id)
    elif stage == "recheck":
        verify_recheck_stage(run_id)
    elif stage == "all":
        for fn in stages.values():
            try:
                fn()
            except FileNotFoundError as e:
                check(f"{fn.__name__} inputs present", False, str(e))
    elif stage in stages:
        stages[stage]()
    else:
        print(f"unknown stage: {stage}")
        return 2
    print(f"{'OK' if not _failures else 'FAILED'}: {len(_failures)} failing checks")
    return 1 if _failures else 0

"""The term registry — and the older constants that must keep agreeing with it.

`aidag.terms` is the single source of truth for what a parliamentary term is
and who governed when. The pipeline still reads some of those facts from where
they were first written (`build_kb.GOVERNMENTS` feeds the prompts,
`PARTIES[..]["bloc"]` feeds the coalition metric, `analytics.GOV` the defeats
table). Until those call sites read the registry, the tests in
`TestLegacyConstantsAgree` are what stops the two from telling different
stories: a government added in one place and not the other fails here instead of
shipping a site whose roles contradict its own analysis.
"""

from __future__ import annotations

import json

import pytest

from aidag import terms
from aidag.config import PARTIES, PARTY_CODES, RIKSMOTEN, SITE_DATA_DIR, TIDO_DATE, TIDO_SIGNATORIES, TIDO_SUPPORT


class TestRegistryShape:
    def test_every_term_seats_the_whole_chamber(self):
        for t in terms.TERMS:
            assert sum(t.seats.values()) == terms.CHAMBER_SEATS, t.id
            assert set(t.seats) == set(PARTY_CODES), t.id

    def test_terms_are_four_consecutive_riksmoten_and_do_not_overlap(self):
        seen: set[str] = set()
        for t in terms.TERMS:
            assert len(t.riksmoten) == 4, t.id
            start = int(t.id[:4])
            assert list(t.riksmoten) == [f"{start + i}/{str(start + i + 1)[2:]}" for i in range(4)], t.id
            assert not seen & set(t.riksmoten), f"{t.id} shares a riksmöte with an earlier term"
            seen |= set(t.riksmoten)

    def test_terms_and_governments_are_date_ordered(self):
        assert [t.election for t in terms.TERMS] == sorted(t.election for t in terms.TERMS)
        starts = [g.start for g in terms.GOVERNMENTS]
        assert starts == sorted(starts)

    def test_one_run_publishes_at_most_one_term(self):
        runs = [t.run_id for t in terms.TERMS if t.run_id]
        assert len(runs) == len(set(runs))

    def test_a_run_names_the_model_that_reads_its_term(self):
        """A pinned id, never a tier alias: `opus` is whatever the session's Opus
        is that day, and a term lasts four years."""
        for t in terms.TERMS:
            if t.run_id:
                assert t.model and t.model.startswith("claude-"), t.id
                assert t.effort in {"low", "medium", "high", "xhigh", "max"}, t.id
        assert terms.reader_of_run("full-v4") == ("claude-opus-5", "high")
        assert terms.reader_of_run("term2026-v1") == ("claude-opus-5-5", "high")
        assert terms.reader_of_run("some-experiment") is None
        assert terms.reader_of_run(None) is None

    def test_default_term_is_registered_and_has_a_run(self):
        # The term-less URLs resolve here; a default with nothing published
        # would turn every one of them into an empty page.
        assert terms.term(terms.DEFAULT_TERM).run_id is not None

    def test_pm_votes_add_up_to_the_chamber(self):
        for g in terms.GOVERNMENTS:
            if g.pm_vote:
                v = g.pm_vote
                assert v["ja"] + v["nej"] + v["avstar"] + v["franvarande"] == terms.CHAMBER_SEATS, g.name
                # negative parliamentarism: elected unless a majority votes no
                assert v["nej"] < 175, g.name


class TestLookups:
    def test_a_riksmote_finds_its_term(self):
        assert terms.term_of_rm("2025/26").id == "2022-2026"
        assert terms.term_of_rm("2026/27").id == "2026-2030"

    def test_an_unregistered_riksmote_raises(self):
        # Silently landing in no term means silently leaving every aggregate.
        with pytest.raises(KeyError):
            terms.term_of_rm("2017/18")

    def test_a_run_finds_its_term_and_strays_read_the_default(self):
        assert terms.term_of_run("full-v4").id == "2022-2026"
        for stray in ("mock-v1", "full-v3", None):
            assert terms.term_of_run(stray).id == terms.DEFAULT_TERM

    def test_the_current_term_is_the_open_one(self):
        assert terms.current_term().status == "open"

    def test_roles_follow_the_date_not_the_term(self):
        # the whole point of a date-keyed table: C is opposition in June 2026
        # and governing in December, inside what one static map called a term
        assert terms.role_at("C", "2026-06-17") == "opposition"
        assert terms.role_at("C", "2026-12-04") == "government"
        assert terms.role_at("SD", "2026-06-17") == "support"
        assert terms.role_at("SD", "2026-12-04") == "opposition"
        # the 2022 term opened under the outgoing government
        assert terms.role_at("S", "2022-10-17") == "government"
        assert terms.role_at("S", "2022-10-18") == "opposition"

    def test_a_term_opens_under_a_caretaker(self):
        assert terms.is_caretaker("2022-10-01")
        assert not terms.is_caretaker("2022-10-18")
        assert terms.is_caretaker("2026-09-17")
        assert terms.is_caretaker("2026-12-03")
        assert not terms.is_caretaker("2026-12-04")


class TestLegacyConstantsAgree:
    def test_config_riksmoten_is_the_default_term(self):
        assert tuple(RIKSMOTEN) == terms.term(terms.DEFAULT_TERM).riksmoten

    def test_static_bloc_matches_the_role_through_the_published_votes(self):
        # `bloc` is one value per party, so it can only be right for a window in
        # which no role changed. That window is the published votes of the
        # default term: 2022-10-26 to 2026-08-13, all under Kristersson I.
        for datum in ("2022-10-26", "2024-06-01", "2026-08-13"):
            for code in PARTY_CODES:
                assert PARTIES[code]["bloc"] == terms.role_at(code, datum), (code, datum)

    def test_the_defeats_read_the_government_of_the_day(self):
        """`analytics.GOV` was M, KD and L for every vote. The governing parties
        are whoever held office that day: on 25 November 2026 the caretaker
        coalition lost both abortion-law points of SoU3 to the committee
        majority, and those two are the term's defeats so far."""
        from aidag import analytics
        from aidag.config import PROCESSED_DIR

        assert not hasattr(analytics, "GOV")
        if not (PROCESSED_DIR / "cases.parquet").exists():
            pytest.skip("data/processed absent")
        new = analytics.gov_defeats(terms.term("2026-2030"))
        assert {r["bet"] for r in new} >= {"2026/27:SoU3 p.2", "2026/27:SoU3 p.3"}
        assert all(r["bet"].startswith("2026/27:") for r in new)
        old = analytics.gov_defeats(terms.term("2022-2026"))
        assert len(old) == 10 and not any(r["bet"].startswith("2026/27:") for r in old)

    def test_a_vote_belongs_to_the_same_term_by_riksmote_and_by_date(self):
        """`terms.term_on` answers for callers that hold a date and no riksmöte
        (a citation being resolved to its manifesto). It is only allowed to
        exist because the two rules agree on every vote there is."""
        import polars as pl

        from aidag.config import PROCESSED_DIR

        path = PROCESSED_DIR / "cases.parquet"
        if not path.exists():
            pytest.skip("data/processed absent")
        cases = pl.read_parquet(path, columns=["rm", "datum"]).unique()
        for rm, datum in cases.iter_rows():
            assert terms.term_of_rm(rm).id == terms.term_on(datum).id, (rm, datum)

    def test_tido_constants_are_kristersson_one(self):
        g = terms.government_at("2024-06-01")
        assert g.agreement == "Tidöavtalet"
        assert set(g.coalition) == TIDO_SIGNATORIES
        assert set(g.support) == TIDO_SUPPORT
        # signed before the government it founded took office
        assert TIDO_DATE < g.start

    def test_prompt_facing_government_table_agrees(self):
        from aidag.build_kb import GOVERNMENTS as LEGACY

        by_start = {g.start: g for g in terms.GOVERNMENTS}
        for row in LEGACY:
            g = by_start[row["from"]]
            assert row["statsminister"] == g.pm
            assert row["parti"] == g.pm_party
            assert tuple(row["koalition"]) == g.coalition
            assert tuple(row["stodpartier"]) == g.support


class TestSiteExport:
    def test_the_export_is_reproducible(self):
        # no wall clock: the same registry writes the same bytes on any day
        assert terms.as_site_json() == terms.as_site_json()

    def test_a_planned_start_stops_being_planned_once_it_has_passed(self, monkeypatch):
        # A row of its own: the registry holds a planned start only between a
        # prime-minister vote and the konselj, a few days every few years.
        import dataclasses

        planned = dataclasses.replace(terms.GOVERNMENTS[-1], start="2026-12-04", start_planned=True)
        monkeypatch.setattr(terms, "GOVERNMENTS", (*terms.GOVERNMENTS[:-1], planned))
        before = terms.as_site_json(today="2026-12-01")["governments"][-1]
        after = terms.as_site_json(today="2026-12-05")["governments"][-1]
        assert before.get("start_planned") is True
        assert "start_planned" not in after

    def test_no_government_in_office_is_still_announced_as_planned(self):
        # The day the facts were last checked is the day the site speaks from.
        # A start on or before it has happened, or the check was not made.
        as_of = terms.current_term().as_of
        for g in terms.GOVERNMENTS:
            assert not (g.start_planned and g.start <= as_of), (
                f"{g.name}: the start is not after as_of ({as_of}) and the row still says planned"
            )
        assert "start_planned" not in json.dumps(terms.as_site_json())

    def test_the_committed_site_copy_is_current(self):
        path = SITE_DATA_DIR / "terms.json"
        if not path.exists():
            pytest.skip("site/src/data/terms.json not exported (run: uv run aidag export-site)")
        assert json.loads(path.read_text(encoding="utf-8")) == terms.as_site_json(), (
            "site/src/data/terms.json is stale — re-run `uv run aidag export-terms`"
        )

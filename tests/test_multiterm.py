"""More than one Riksdag in one pipeline — the rules that keep the terms apart.

`cases.parquet` holds every term. What a run decides, what an export writes and
what the world-state layer may change each stop at one term, and each of these
tests is a way that boundary was crossed (or would have been) with nothing raised.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import polars as pl
import pytest

from aidag import terms
from aidag.config import PROCESSED_DIR, RESULTS_DIR, SITE_DATA_DIR

CASES = PROCESSED_DIR / "cases.parquet"
needs_data = pytest.mark.skipif(not CASES.exists(), reason="data/processed absent — run locally")


class TestARunDecidesItsOwnTerm:
    @needs_data
    def test_a_run_reads_only_the_votes_of_its_term(self):
        from aidag.agent_run import _load_cases

        for t in terms.TERMS:
            if not t.run_id:
                continue
            rms = {c["rm"] for c in _load_cases(t.run_id)}
            assert rms and rms <= set(t.riksmoten), (t.id, rms)

    @needs_data
    def test_the_closed_run_did_not_grow_when_the_next_term_arrived(self):
        """`agent-status --run-id full-v4` counted every vote in the file. With
        the 2026/27 votes in it, the closed run would have read 120 decisions
        short and `agent-prepare` would have issued them — under the 2022
        manifestos, to a run that is closed."""
        from aidag.agent_run import _load_cases

        assert len(_load_cases("full-v4")) == 2568

    @needs_data
    def test_a_run_no_term_names_reads_the_default_term(self):
        from aidag.agent_run import _load_cases

        default = set(terms.term(terms.DEFAULT_TERM).riksmoten)
        assert {c["rm"] for c in _load_cases("some-experiment")} <= default

    @needs_data
    def test_until_holds_back_the_month_still_running(self):
        from aidag.agent_run import _load_cases

        run = terms.term("2026-2030").run_id
        november = _load_cases(run, until="2026-11-30")
        assert november and max(c["datum"] for c in november) <= "2026-11-30"
        assert len(_load_cases(run)) > len(november)


class TestOneModelReadsATerm:
    """2022–2026 was read by claude-opus-5 and 2026–2030 is read by
    claude-opus-5-5. Each id is valid and each is wrong for the other term, and
    the model used to be typed from memory at three points of a run."""

    def test_ingest_books_a_registered_run_under_its_terms_model(self):
        from aidag.ingest_agent_run import resolve_model

        assert resolve_model("term2026-v1", None) == "claude-opus-5-5"
        assert resolve_model("full-v4", None) == "claude-opus-5"
        assert resolve_model("full-v4", "claude-opus-5") == "claude-opus-5"

    def test_ingest_refuses_the_other_terms_model(self):
        from aidag.ingest_agent_run import resolve_model

        with pytest.raises(SystemExit, match="claude-opus-5-5"):
            resolve_model("term2026-v1", "claude-opus-5")
        with pytest.raises(SystemExit, match="claude-opus-5 "):
            resolve_model("full-v4", "claude-opus-5-5")

    def test_a_run_no_term_registers_has_to_say_what_it_ran_on(self):
        """`--model` used to default to claude-sonnet-4-6, so a forgotten flag
        booked a batch under a model that never saw it."""
        from aidag.ingest_agent_run import resolve_model

        with pytest.raises(SystemExit, match="--model"):
            resolve_model("some-experiment", None)
        assert resolve_model("some-experiment", "claude-sonnet-5") == "claude-sonnet-5"

    def test_prepare_prints_the_workflow_line_with_the_terms_model(self, tmp_path):
        from aidag.agent_run import workflow_call

        line = workflow_call(tmp_path / "batch-001.json", terms.reader_of_run("term2026-v1"))
        assert 'model: "claude-opus-5-5", effort: "high"' in line
        assert str((tmp_path / "batch-001.json").resolve()) in line

    def test_the_closed_runs_decisions_all_carry_its_model(self):
        sim_dir = RESULTS_DIR / "simulations" / "full-v4"
        if not sim_dir.exists():
            pytest.skip("data/results absent")
        models = {
            json.loads(line)["model"]
            for path in sim_dir.glob("*.jsonl")
            for line in path.read_text().splitlines()
            if line.strip()
        }
        assert models == {terms.term("2022-2026").model}

    @pytest.mark.parametrize(
        "manifest_model, launched, runs",
        [
            ("claude-opus-5-5", "claude-opus-5-5", True),
            ("claude-opus-5-5", "claude-opus-5", False),  # last term's model
            ("claude-opus-5-5", "opus", False),  # an alias is not the pinned id
            (None, "claude-opus-5", True),  # a manifest from before the registry had one
        ],
    )
    def test_the_workflow_runs_a_manifest_only_on_its_terms_model(
        self, manifest_model, launched, runs
    ):
        """The script itself, run under node with the workflow hooks stubbed: a
        launch on another model has to stop before one group agent starts."""
        node = shutil.which("node")
        if not node:
            pytest.skip("node not installed")
        script = Path(__file__).parent.parent / "scripts" / "grouped_batch_workflow.js"
        manifest = {
            "run_id": "term2026-v1", "prompt_version": "p6", "n_sims": 2,
            "cases_dir": "/x/agentrun/cases", "groups_dir": "/x/agentrun/groups",
            "system_dir": "/x/agentrun/system", "out_dir": "/x/agentrun/out",
            "items": [{"kind": "simgroup", "party": "S", "sys": "s.txt", "gf": "g-0001.json", "n": 2}],
        }
        if manifest_model:
            manifest["model"] = manifest_model
        harness = """
const fs = require('fs')
const src = fs.readFileSync(process.argv[1], 'utf8').replace(/^export const meta/m, 'const meta')
const manifest = JSON.parse(process.argv[2])
const args = { manifestPath: '/x/agentrun/batches/batch-001.json', model: process.argv[3], effort: 'high' }
let groupAgents = 0
const agent = async (_prompt, opts) => {
  if (opts.label === 'load-manifest') return manifest
  groupAgents += 1
  return null
}
const parallel = (thunks) => Promise.all(thunks.map((t) => t().catch(() => null)))
const pipeline = async (items, ...stages) => Promise.all(items.map(async (item, i) => {
  let r = item
  for (const stage of stages) r = await stage(r, item, i)
  return r
}))
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', src)(
  args, agent, parallel, pipeline, () => {}, () => {},
).then(
  () => console.log(JSON.stringify({ ran: true, groupAgents })),
  (e) => console.log(JSON.stringify({ ran: false, groupAgents, error: String(e.message || e) })),
)
"""
        out = subprocess.run(
            [node, "-e", harness, str(script), json.dumps(manifest), launched],
            capture_output=True, text=True, timeout=60,
        )
        result = json.loads(out.stdout.strip().splitlines()[-1])
        if runs:
            assert result["groupAgents"] == 1, result
        else:
            assert result == {
                "ran": False, "groupAgents": 0, "error": result["error"],
            } and "claude-opus-5-5" in result["error"], result


class TestWorldStateOnlyGrows:
    """`worldstate.append_only` — the context of a committed decision is the
    block its date rendered that day, and the sources revise their history."""

    IND = {"series": pl.Utf8, "period": pl.Utf8, "value": pl.Float64, "vintage_date": pl.Utf8}
    EV = {"date": pl.Utf8, "weight": pl.Int64, "text": pl.Utf8}

    def _frames(self):
        from aidag.worldstate import append_only

        ind_old = pl.DataFrame(
            [("kpi", "2026-07", 2.1, "2026-08-14"), ("kpi", "2026-08", 2.3, "2026-09-12")],
            schema=self.IND, orient="row",
        )
        ev_old = pl.DataFrame(
            [("2026-08-01", 2, "b"), ("2026-08-01", 2, "a"), ("2026-08-13", 1, "c")],
            schema=self.EV, orient="row",
        )
        ind_new = pl.DataFrame(
            [
                ("kpi", "2026-07", 9.9, "2026-08-14"),   # history revised at the source
                ("kpi", "2026-09", 2.0, "2026-10-13"),   # a later period
                ("bnp", "2026-Q3", 0.4, "2026-11-28"),   # a series not held before
            ],
            schema=self.IND, orient="row",
        )
        ev_new = pl.DataFrame(
            [("2026-08-01", 3, "rewritten"), ("2026-11-04", 1, "new"), ("2026-10-02", 1, "newer-first")],
            schema=self.EV, orient="row",
        )
        return append_only(ind_old, ev_old, ind_new, ev_new), ind_old, ev_old

    def test_a_revised_figure_does_not_replace_the_one_held(self):
        (ind, _ev), _old, _ = self._frames()
        held = ind.filter((pl.col("series") == "kpi") & (pl.col("period") == "2026-07"))
        assert held["value"].to_list() == [2.1]

    def test_later_periods_and_new_series_are_added(self):
        (ind, _ev), _old, _ = self._frames()
        assert set(zip(ind["series"], ind["period"])) == {
            ("kpi", "2026-07"), ("kpi", "2026-08"), ("kpi", "2026-09"), ("bnp", "2026-Q3"),
        }

    def test_standing_events_keep_their_rows_and_their_order(self):
        # `worldstate_for` breaks ties in weight and date by position, so the
        # standing rows must stay where they are, not merely stay present
        (_ind, ev), _, ev_old = self._frames()
        assert ev.head(len(ev_old)).equals(ev_old)

    def test_only_events_after_the_last_held_day_are_added(self):
        (_ind, ev), _, ev_old = self._frames()
        added = ev.tail(len(ev) - len(ev_old))
        assert added["text"].to_list() == ["newer-first", "new"]   # by date
        assert "rewritten" not in ev["text"].to_list()


class TestTheSiteHoldsEveryTermSideBySide:
    """`export-site` writes one term per run and leaves the others standing."""

    def _index(self):
        path = SITE_DATA_DIR / "index" / "cases-index.json"
        if not path.exists():
            pytest.skip("site data not exported (run: uv run aidag export-site)")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_every_case_file_is_in_the_index_and_every_row_has_its_file(self):
        """The export used to empty `cases/` before writing, so the two could not
        disagree. Written additively they can — a stray file is a page nothing
        links to, a row without one is a build that fails."""
        index = self._index()
        on_disk = {p.stem for p in (SITE_DATA_DIR / "cases").glob("*.json")}
        assert on_disk == {r["id"] for r in index}

    def test_every_row_belongs_to_a_registered_term_and_is_listed_oldest_first(self):
        index = self._index()
        for r in index:
            terms.term_of_rm(r["rm"])   # raises on a riksmöte no term registers
        keys = [(r["datum"], r["id"]) for r in index]
        assert keys == sorted(keys)

    def test_aggregates_of_one_term_count_no_vote_of_another(self):
        index = self._index()
        by_term: dict[str, int] = {}
        for r in index:
            by_term[terms.term_of_rm(r["rm"]).id] = by_term.get(terms.term_of_rm(r["rm"]).id, 0) + 1
        for term_id in by_term:
            path = SITE_DATA_DIR / "aggregates" / term_id / "pairs_matrix.json"
            assert path.exists(), f"{term_id}: votes on the site but no vote aggregates"
            per_rm = json.loads(path.read_text(encoding="utf-8"))["per_rm"]
            assert set(per_rm) <= set(terms.term(term_id).riksmoten), term_id

    def test_meta_names_one_run_per_analysed_term(self):
        index = self._index()
        meta = json.loads((SITE_DATA_DIR / "meta.json").read_text(encoding="utf-8"))
        analysed = {terms.term_of_rm(r["rm"]).id for r in index if r["hasAi"]}
        assert set(meta["runs"]) == analysed
        for term_id, run in meta["runs"].items():
            assert terms.term_of_run(run).id == term_id
        assert meta["n_cases"] == len(index)

    def test_another_terms_citation_index_is_left_standing(self, tmp_path, monkeypatch):
        """The site holds one citation index. Exporting the sitting term must not
        write its run's index over the closed term's — that would take every
        citation panel of 2022–2026 off the document pages."""
        from aidag import anchors, export_site

        site = tmp_path / "site" / "src" / "data"
        blocks = tmp_path / "blocks"
        (site / "corpus" / "anchors").mkdir(parents=True)
        blocks.mkdir()
        standing = {"slug": "doc", "run_id": terms.term(terms.DEFAULT_TERM).run_id, "blocks": {}}
        (site / "corpus" / "anchors" / "doc.json").write_text(json.dumps(standing))
        monkeypatch.setattr(export_site, "SITE_DATA_DIR", site)
        monkeypatch.setattr("aidag.config.BLOCKS_DIR", blocks)
        # a run of the other term WITH an index of its own: the dangerous case
        other = terms.term("2026-2030").run_id
        monkeypatch.setattr(anchors, "anchors_dir", lambda run_id: tmp_path)
        monkeypatch.setattr(anchors, "load", lambda run_id: pytest.fail("the other term's index was read"))

        assert export_site.export_blocks_and_anchors(other) == 0
        assert json.loads((site / "corpus" / "anchors" / "doc.json").read_text()) == standing


class TestAVoteWithoutAnalysisSaysWhy:
    """A vote with no plan-vs-vote comparison is waiting for its month, or can
    never be compared. The vote page said "not made for this vote yet" for all of
    them — on three votes of a term that is closed, and on two of the sitting
    term that had no counter-proposal to take a stance on."""

    def _evidence(self):
        path = RESULTS_DIR / "casemeta" / "p6-undecidable.json"
        if not path.exists():
            pytest.skip("data/results absent")
        return json.loads(path.read_text(encoding="utf-8"))["cases"]

    @needs_data
    def test_the_committed_evidence_is_what_the_prompt_can_and_cannot_decide(self):
        """The site's reasons are read from this file, so it may not lag: it held
        ten cases, seven of which had been decided since a later extraction
        recovered their counter-proposal."""
        from aidag.casemeta import load_casemeta
        from aidag.promptgen import p6_decidable

        built = load_casemeta()
        cases = pl.read_parquet(CASES).to_dicts()
        cannot = {
            c["votering_id"]
            for c in cases
            if c["votering_id"] in built and not p6_decidable(c, "anonymous")
        }
        assert {c["votering_id"] for c in self._evidence()} == cannot

    def test_only_a_vote_with_no_decision_is_listed(self, tmp_path, monkeypatch):
        """A stale entry may not mark an analysed vote as uncomparable."""
        from aidag import export_site

        evidence = self._evidence()
        monkeypatch.setattr(export_site, "SITE_DATA_DIR", tmp_path)
        (tmp_path / "index").mkdir()
        ids = [c["votering_id"] for c in evidence]
        index = [{"id": ids[0], "hasAi": True}] + [{"id": i, "hasAi": False} for i in ids[1:]]
        written = export_site.write_uncompared(index)
        assert ids[0] not in written and set(written) == set(ids[1:])
        assert json.loads((tmp_path / "index" / "uncompared.json").read_text()) == dict(
            sorted(written.items())
        )

    def test_the_site_copy_lists_every_unanalysed_vote_of_a_closed_term(self):
        """In a closed term nothing is still to come, so every vote without
        analysis has to carry its reason."""
        index_path = SITE_DATA_DIR / "index" / "cases-index.json"
        listed_path = SITE_DATA_DIR / "index" / "uncompared.json"
        if not index_path.exists() or not listed_path.exists():
            pytest.skip("site data not exported")
        index = json.loads(index_path.read_text(encoding="utf-8"))
        listed = json.loads(listed_path.read_text(encoding="utf-8"))
        closed = {rm for t in terms.TERMS if t.status == "closed" for rm in t.riksmoten}
        without = {r["id"] for r in index if not r["hasAi"]}
        assert set(listed) <= without
        assert {r["id"] for r in index if not r["hasAi"] and r["rm"] in closed} <= set(listed)
        assert set(listed.values()) <= {"no_nej_side", "contradictory_bundle"}


class TestTheGateReadsWhatThePromptReads:
    """`aidag verify all` is the release gate, and it was red for a reason that
    was not a fault: it asked for a monthly snapshot per vote month, and the
    sitting term's months have none because their prompts never read one."""

    @needs_data
    def test_a_vote_needs_the_world_state_or_the_snapshot_not_both(self, capsys):
        from aidag import verify

        before = list(verify._failures)
        try:
            verify.verify_kb()
        finally:
            failed = verify._failures[len(before):]
            del verify._failures[len(before):]
        out = capsys.readouterr().out
        assert "every vote date has a context block" in out
        assert not [f for f in failed if "context block" in f], out

    @needs_data
    def test_the_sitting_term_is_covered_by_the_world_state(self):
        from aidag.promptgen import render_worldstate_block

        cases = pl.read_parquet(CASES)
        open_rms = [rm for t in terms.TERMS if t.status == "open" for rm in t.riksmoten]
        dates = cases.filter(pl.col("rm").is_in(open_rms))["datum"].unique().to_list()
        assert dates and all(render_worldstate_block(d) for d in dates)

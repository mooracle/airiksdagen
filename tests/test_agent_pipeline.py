"""Guards for the subagent full-run path: ingest validation, citation repair,
and keeping the workflow script's schemas in sync with the pipeline's."""

from pathlib import Path

import pytest

from aidag.corpus import docs_for_version
from aidag.ingest_agent_run import parse_sim
from aidag.promptgen import DECISION_SCHEMA
from aidag.repair import repair_decision

WORKFLOW_JS = Path(__file__).parent.parent / "scripts" / "agent_batch_workflow.js"

DECISION_PAYLOAD = {
    "rost": "Ja",
    "confidence": "high",
    "coverage": "explicit",
    "motivering": "Testmotivering.",
    "citations": [],
    "omvarld": {"paverkar": False, "faktorer": []},
    "flags": [],
}

KNOWN_VIDS = {"11111111-1111-1111-1111-111111111111"}
GOOD_CID = "S:11111111-1111-1111-1111-111111111111:p4:anonymous"


def _sim(cid: str, **extra) -> dict:
    return {"cid": cid, "decision": dict(DECISION_PAYLOAD), **extra}


class TestParseSim:
    def test_valid(self):
        d = parse_sim(_sim(GOOD_CID), "full-v1", "sonnet", KNOWN_VIDS)
        assert d.parti == "S"
        assert d.arm == "anonymous"
        assert d.prompt_version == "p4"

    def test_unknown_party_rejected(self):
        with pytest.raises(ValueError, match="unknown party"):
            parse_sim(
                _sim("XX:11111111-1111-1111-1111-111111111111:p4:anonymous"),
                "full-v1", "sonnet", KNOWN_VIDS,
            )

    def test_unknown_votering_rejected(self):
        with pytest.raises(ValueError, match="not in cases"):
            parse_sim(
                _sim("S:22222222-2222-2222-2222-222222222222:p4:anonymous"),
                "full-v1", "sonnet", KNOWN_VIDS,
            )

    def test_cid_item_field_mismatch_rejected(self):
        # a transcription typo that desyncs cid from the item fields must not ingest
        with pytest.raises(ValueError, match="disagrees"):
            parse_sim(_sim(GOOD_CID, party="M"), "full-v1", "sonnet", KNOWN_VIDS)

    def test_malformed_cid_rejected(self):
        with pytest.raises(ValueError):
            parse_sim(_sim("S:only-two-parts"), "full-v1", "sonnet", KNOWN_VIDS)


class TestRepairDecision:
    CORPUS = {"valmanifest": "Vi vill sänka skatten på arbete och pension."}

    def test_verbatim_untouched(self):
        d = {"citations": [{"document": "valmanifest", "quote": "sänka skatten på arbete"}], "flags": []}
        assert repair_decision(d, self.CORPUS) == (1, 0, 0)
        assert d["flags"] == []

    def test_paraphrase_repaired_and_flagged(self):
        d = {
            "citations": [{"document": "valmanifest", "quote": "Vi vill sänka skatt på arbete och pensioner."}],
            "flags": [],
        }
        ok, fixed, failed = repair_decision(d, self.CORPUS)
        assert (ok, fixed, failed) == (0, 1, 0)
        assert "citat_korrigerat" in d["flags"]
        assert d["citations"][0]["quote"] in "Vi vill sänka skatten på arbete och pension."

    def test_unknown_document_flagged_not_skipped(self):
        # a citation into a document the agent never had must surface in verify,
        # not silently pass through repair
        d = {"citations": [{"document": "partiprogram", "quote": "något helt annat"}], "flags": []}
        ok, fixed, failed = repair_decision(d, self.CORPUS)
        assert (ok, fixed, failed) == (0, 0, 1)
        assert "citat_ej_verifierat" in d["flags"]


class TestKnownUnrecoverableCitations:
    """The one case where a high-scoring span is the wrong answer.

    `best_span` scores fixed-width word windows, so it cannot tell a typo from a
    column boundary: on the quotes Task 3 measured as unplaceable it returns the
    neighbouring column and scores it well over the 0.75 bar. Run against full-v4
    without the allowlist it took all 98 of them, and the result is verbatim in
    the served document and is not what the party wrote.

    The fixture is that real failure, shortened — `ING` is the fragment of the
    next column that the extraction interleaves into the sentence.
    """

    CORPUS = {
        "valmanifest": (
            "Vi ser människors behov av välfärd och vi ser företagaren vars ING "
            "affärsidéer gör det möjligt att betala för välfärden."
        )
    }
    QUOTE = (
        "Vi ser människors behov av välfärd och vi ser företagaren vars "
        "affärsidéer gör det möjligt att betala"
    )
    SLUG = "valmanifest-2022-kd"

    @pytest.fixture
    def resolves(self, monkeypatch):
        """Pin slug resolution so the guard is tested, not `program_at`'s dates."""
        import aidag.migrate_quotes as mq

        monkeypatch.setattr(mq, "resolve_slug", lambda kind, code, datum, quote="": self.SLUG)

    def _decision(self, quote=None):
        return {
            "parti": "KD",
            "citations": [{"document": "valmanifest", "quote": quote or self.QUOTE}],
            "flags": [],
        }

    def _known(self, quote=None):
        from aidag.simulate import _normalize_ws

        return {(self.SLUG, _normalize_ws(quote or self.QUOTE))}

    def test_unguarded_it_splices_in_the_neighbouring_column(self):
        """Not a hypothetical — this is what the pass did before the guard."""
        d = self._decision()
        assert repair_decision(d, self.CORPUS) == (0, 1, 0)
        assert "ING" in d["citations"][0]["quote"]
        assert "citat_korrigerat" in d["flags"]

    def test_a_listed_quote_is_blanked_rather_than_rewritten(self, resolves):
        d = self._decision()
        assert repair_decision(d, self.CORPUS, "2023-04-12", self._known()) == (0, 0, 1)
        assert d["citations"][0]["quote"] == ""
        assert d["citations"][0]["quote_ej_verifierad"] == self.QUOTE
        assert d["flags"] == ["citat_ej_verifierat"]

    def test_the_agents_exact_words_survive_the_blanking(self, resolves):
        """`citat_korrigerat` would have claimed the model paraphrased. It did
        not — so the record has to keep what it actually wrote."""
        d = self._decision()
        repair_decision(d, self.CORPUS, "2023-04-12", self._known())
        assert d["citations"][0]["quote_ej_verifierad"] == self.QUOTE
        assert "citat_korrigerat" not in d["flags"]

    def test_an_unlisted_quote_in_the_same_document_still_repairs(self, resolves):
        d = self._decision()
        assert repair_decision(d, self.CORPUS, "2023-04-12", self._known("något annat")) == (
            0,
            1,
            0,
        )
        assert "citat_korrigerat" in d["flags"]

    def test_a_pre_p6_decision_is_never_offered_the_allowlist(self):
        """The list describes the RE-EXTRACTED geometry, and p4/p5 never read it.

        `documents_for()` serves those runs `data/corpus/frozen/` — bytes this
        extraction did not touch — so a paraphrase there is a paraphrase, and
        blanking it as "the corpus could not be read" is the same misattribution
        the allowlist exists to prevent, running the other way. `repair.run`
        gates on the version that `migrate_quotes.run` gates on.
        """
        from aidag.migrate_quotes import MIGRATED_FROM

        assert "p5" < MIGRATED_FROM <= "p6"
        # what run() passes for a pre-p6 decision: no allowlist at all
        d = self._decision()
        assert repair_decision(d, self.CORPUS, "2023-04-12", None) == (0, 1, 0)
        assert "citat_korrigerat" in d["flags"]

    def test_a_listed_quote_that_starts_resolving_is_left_alone(self, resolves):
        """The ratchet: if a re-extraction ever places one of these, the exact
        branch fires first and the allowlist never sees it. A stale entry can
        therefore not blank a quote that has become verifiable."""
        quote = "Vi ser människors behov av välfärd"
        d = self._decision(quote)
        assert repair_decision(d, self.CORPUS, "2023-04-12", self._known(quote)) == (1, 0, 0)
        assert d["citations"][0]["quote"] == quote
        assert d["flags"] == []

    def test_a_document_class_outside_the_migration_is_not_consulted(self, monkeypatch):
        """`resolve_slug` returns None for budgetmotioner and Tidöavtalet — they
        were never re-extracted, so nothing about them can be on the list."""
        import aidag.migrate_quotes as mq

        monkeypatch.setattr(mq, "resolve_slug", lambda kind, code, datum, quote="": None)
        d = self._decision()
        assert repair_decision(d, self.CORPUS, "2023-04-12", self._known()) == (0, 1, 0)


class TestRepairRefusesAnEmptyRun:
    """`repair.run` writes the committed record; a missing run must not read as clean."""

    def test_a_run_that_does_not_exist_is_refused(self, tmp_path, monkeypatch):
        """The all-zero line an already-verbatim run prints is the same line a
        typoed `--run-id` prints, and only one of them opened the record."""
        import aidag.repair as repair

        monkeypatch.setattr(repair, "RESULTS_DIR", tmp_path)
        with pytest.raises(FileNotFoundError, match="nothing to repair"):
            repair.run("no-such-run")

    def test_an_empty_run_directory_is_refused_too(self, tmp_path, monkeypatch):
        import aidag.repair as repair

        monkeypatch.setattr(repair, "RESULTS_DIR", tmp_path)
        (tmp_path / "simulations" / "empty-run").mkdir(parents=True)
        with pytest.raises(FileNotFoundError, match="nothing to repair"):
            repair.run("empty-run")

    def test_a_real_run_still_walks_the_write_path(self, tmp_path, monkeypatch):
        """The refusal must not be the only thing `run()` can do.

        A guard that returns early on every input passes both tests above and
        rewrites nothing, so this walks the loop the guard stands in front of:
        one shard in, one shard out, atomically, with the unverifiable quote
        withdrawn into its sidecar.
        """
        import json

        import aidag.repair as repair
        from aidag.config import PROCESSED_DIR

        if not (PROCESSED_DIR / "cases.parquet").exists():
            # gitignored, so CI reaches this test with no data tree
            pytest.skip("cases.parquet not built (run: uv run aidag build-cases)")
        monkeypatch.setattr(repair, "RESULTS_DIR", tmp_path)
        shard = tmp_path / "simulations" / "test-run" / "KD.jsonl"
        shard.parent.mkdir(parents=True)
        d = {
            "parti": "KD",
            "votering_id": "NO-SUCH-VOTE",  # dates to "", so no document resolves
            "prompt_version": "p6",
            "arm": "anonymous",
            "flags": [],
            "citations": [{"document": "partiprogram", "princip": "p0", "quote": "Ett löfte."}],
        }
        shard.write_text(json.dumps(d, ensure_ascii=False) + "\n", encoding="utf-8")
        repair.run("test-run")
        rows = [json.loads(line) for line in shard.read_text().splitlines()]
        assert len(rows) == 1
        assert rows[0]["citations"][0]["quote"] == ""
        assert rows[0]["citations"][0]["quote_ej_verifierad"] == "Ett löfte."
        assert list(shard.parent.glob("*.tmp")) == []


class TestWorkflowScriptSync:
    """The workflow script duplicates pipeline schemas in JS; these tripwires
    catch the copies drifting apart."""

    def test_document_enum_matches(self):
        src = WORKFLOW_JS.read_text()
        assert "'partiprogram'" not in src, "js schema allows citing a document never provided"
        assert "enum: ['valmanifest', 'tidoavtalet']" in src
        py_enum = DECISION_SCHEMA["properties"]["citations"]["items"]["properties"]["document"]["enum"]
        assert py_enum == ["valmanifest", "tidoavtalet"]

    def test_grouped_js_document_enum_is_version_gated(self):
        """The grouped script serves both p4 and p5, so its citable-document set
        must come FROM the manifest — a permissive union would let a p4 agent
        cite a partiprogram it was never given."""
        src = (WORKFLOW_JS.parent / "grouped_batch_workflow.js").read_text()
        for version in ("p4", "p5"):
            js_enum = "', '".join(docs_for_version(version))
            assert f"{version}: ['{js_enum}']" in src, f"js DOCS_BY_VERSION drifted from corpus.py for {version}"
        assert "DOCS_BY_VERSION[promptVersion]" in src, "schema not derived from the manifest"
        assert "unknown prompt_version" in src, "missing fail-fast on an unknown prompt version"

    def test_required_fields_match(self):
        src = WORKFLOW_JS.read_text()
        js_required = "', '".join(DECISION_SCHEMA["required"])
        assert f"required: ['{js_required}']" in src

    def test_manifest_count_check_present(self):
        src = WORKFLOW_JS.read_text()
        assert "n_sims" in src, "manifest transcription count check missing"

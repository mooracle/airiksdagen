"""index/decisions.json — the documents each committee report treats.

The site types a decision (government bill, government report, members' motions)
from this file, and it exists because the obvious source is wrong:
`cases.parquet`'s `references` stops at 20 documents with the motions first, so
the proposition a report was written to decide is what falls off the end.
"""

from __future__ import annotations

import json

import pytest

from aidag import export_site
from aidag.config import RAW_DIR, SITE_DATA_DIR


def _ref(dok_id: str, typ: str, namn: str, referenstyp: str = "behandlar") -> dict:
    return {
        "referenstyp": referenstyp,
        "ref_dok_id": dok_id,
        "ref_dok_typ": typ,
        "ref_dok_dokumentnamn": namn,
    }


def _write(raw, dok_id: str, refs) -> None:
    d = raw / "dokumentstatus"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{dok_id}.json").write_text(
        json.dumps({"dokumentstatus": {"dokument": {"dok_id": dok_id}, "dokreferens": {"referens": refs}}})
    )


@pytest.fixture
def raw(tmp_path, monkeypatch):
    monkeypatch.setattr(export_site, "RAW_DIR", tmp_path)
    return tmp_path


class TestDecisionDocuments:
    def test_the_proposition_is_counted_however_many_motions_precede_it(self, raw):
        # The defect: 30 motions, then the bill. Capped at 20 it is a motions report.
        refs = [_ref(f"M{i}", "mot", "Motion") for i in range(30)] + [_ref("P1", "prop", "Proposition")]
        _write(raw, "HD01UbU30", refs)
        assert export_site.decision_documents(["HD01UbU30"]) == {"HD01UbU30": {"mot": 30, "prop": 1}}

    def test_a_skrivelse_is_not_a_proposition(self, raw):
        # Both arrive as ref_dok_typ "prop"; only the document name tells an
        # account from a proposal.
        _write(raw, "A", [_ref("S1", "prop", "Regeringens skrivelse"), _ref("M1", "mot", "Motion")])
        assert export_site.decision_documents(["A"]) == {"A": {"mot": 1, "skr": 1}}

    def test_only_documents_under_consideration_count(self, raw):
        _write(raw, "A", [
            _ref("M1", "mot", "Motion"),
            _ref("X1", "prot", "Riksdagens protokoll", referenstyp="protokollbeslut"),
            {"referenstyp": "behandlar", "ref_dok_typ": "mot"},  # no id: not a document
        ])
        assert export_site.decision_documents(["A"]) == {"A": {"mot": 1}}

    def test_a_document_listed_twice_is_one_document(self, raw):
        _write(raw, "A", [_ref("M1", "mot", "Motion"), _ref("M1", "mot", "Motion")])
        assert export_site.decision_documents(["A"]) == {"A": {"mot": 1}}

    def test_a_single_reference_arrives_as_an_object_not_a_list(self, raw):
        _write(raw, "A", _ref("P1", "prop", "Proposition"))
        assert export_site.decision_documents(["A"]) == {"A": {"prop": 1}}

    def test_a_report_that_treats_nothing_still_gets_a_row(self, raw):
        # EU subsidiarity checks: no references at all. An empty row is "other";
        # a missing row is an export that stopped half-way.
        d = raw / "dokumentstatus"
        d.mkdir(parents=True)
        (d / "A.json").write_text(json.dumps({"dokumentstatus": {"dokreferens": None}}))
        assert export_site.decision_documents(["A"]) == {"A": {}}

    def test_a_missing_report_stops_the_export(self, raw):
        _write(raw, "A", [_ref("M1", "mot", "Motion")])
        with pytest.raises(SystemExit, match="B"):
            export_site.decision_documents(["A", "B"])


class TestExport:
    def test_without_the_raw_tree_the_committed_file_is_left_alone(self, raw, tmp_path, monkeypatch):
        site = tmp_path / "site"
        (site / "index").mkdir(parents=True)
        (site / "index" / "decisions.json").write_text('{"KEEP": {"mot": 1}}\n')
        monkeypatch.setattr(export_site, "SITE_DATA_DIR", site)
        assert export_site.export_decision_docs(["A"]) is None
        assert json.loads((site / "index" / "decisions.json").read_text()) == {"KEEP": {"mot": 1}}

    def test_it_writes_one_report_per_line(self, raw, tmp_path, monkeypatch):
        site = tmp_path / "site"
        monkeypatch.setattr(export_site, "SITE_DATA_DIR", site)
        _write(raw, "B", [_ref("P1", "prop", "Proposition")])
        _write(raw, "A", [_ref("M1", "mot", "Motion")])
        assert export_site.export_decision_docs(["B", "A"]) == 2
        text = (site / "index" / "decisions.json").read_text()
        assert text == '{\n "A": {"mot": 1},\n "B": {"prop": 1}\n}\n'

    def test_the_committed_site_copy_is_current(self):
        path = SITE_DATA_DIR / "index" / "decisions.json"
        if not path.exists() or not (RAW_DIR / "dokumentstatus").is_dir():
            pytest.skip("needs the committed index and the local raw tree")
        committed = json.loads(path.read_text(encoding="utf-8"))
        assert committed == export_site.decision_documents(committed), (
            "site/src/data/index/decisions.json is stale — re-run `uv run aidag export-decision-docs`"
        )

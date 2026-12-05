"""The derived corpus: blocks on disk, and the .txt that must be a function of them.

Everything here runs against the committed artifacts rather than re-extracting
the PDFs. That is deliberate — what these tests are for is the guarantee that
`data/corpus/<slug>.txt` is exactly what `data/corpus/blocks/<slug>.json`
serializes, and re-deriving both from the source would test the extractor
against itself and prove nothing about what is committed.

The two interlocks are tested on their error paths, because that is the only
path that matters: a guard that has never refused anything is a guard nobody has
checked.
"""

import json
import re

import pytest

from aidag import corpus, docx
from aidag import extract_corpus as ec
from aidag.config import BLOCKS_DIR, CORPUS_DIR, FROZEN_DIR


def _blocks(slug: str) -> list[docx.Block]:
    path = BLOCKS_DIR / f"{slug}.json"
    if not path.exists():
        pytest.skip(f"{path} not built (run: uv run aidag extract-corpus)")
    return [docx.Block(**b) for b in json.loads(path.read_text())["blocks"]]


def _committed(slug: str) -> str:
    return (CORPUS_DIR / f"{slug}.txt").read_text(encoding="utf-8")


SLUGS = ec.cited_slugs()


class TestScope:
    def test_the_scope_is_every_document_p6_can_cite(self):
        """Eight valmanifest per registered term + 15 partiprogram editions + the
        second documents of the two parties whose plan is two texts."""
        from aidag import terms

        assert len(ec.manifesto_slugs()) == 8 * len(terms.TERMS)
        assert len(ec.program_slugs()) == 15
        assert len(SLUGS) == 33
        assert set(SLUGS) == (
            set(ec.manifesto_slugs()) | set(ec.program_slugs()) | set(ec.supplement_slugs())
        )

    def test_the_documents_full_v4_cites_are_pinned(self):
        """The 23 whose bytes 78,534 committed citations are substrings of. A
        later manifesto is read the revised way; none of these may be."""
        assert len(ec.PINNED) == 23 and ec.PINNED < set(SLUGS)
        assert {s for s in SLUGS if s not in ec.PINNED} == {
            f"valmanifest-2026-{c.lower()}" for c in ec.PARTY_CODES
        } | set(ec.supplement_slugs())

    def test_the_out_of_scope_documents_are_untouched(self):
        """Budgetmotioner and Tidöavtalet have no source PDF this path can read.

        They keep their current extraction AND their current rendering, so their
        text must still be byte-identical to the frozen copy.
        """
        others = [
            p for p in sorted(CORPUS_DIR.glob("*.txt")) if p.stem not in set(SLUGS)
        ]
        assert len(others) == 17
        for path in others:
            assert path.read_bytes() == (FROZEN_DIR / path.name).read_bytes(), path.name

    @pytest.mark.parametrize("slug", SLUGS)
    def test_every_cited_document_has_blocks(self, slug):
        assert ec.blocks_path(slug).exists(), f"{slug}: no blocks — run extract-corpus"


class TestDerivedText:
    """The .txt is a function of the blocks, or it is not derived at all."""

    @pytest.mark.parametrize("slug", SLUGS)
    def test_the_committed_text_is_what_the_blocks_serialize(self, slug):
        blocks = _blocks(slug)
        header = _committed(slug).split("\n", 1)[0]
        assert ec.text_from_blocks(blocks, header) == _committed(slug)

    @pytest.mark.parametrize("slug", SLUGS)
    def test_it_round_trips_through_normalize_modulo_the_drop_set(self, slug):
        """`normalize()` on a derived document is a no-op on prose characters.

        Not a no-op: it still strips the provenance header, the digit-only lines
        and the undecodable display-font lines. That is the whole drop set, and
        what is left has to be the block text unchanged — otherwise the served
        text holds a string that exists in no block, which the anchor index
        could never resolve.
        """
        blocks = _blocks(slug)
        expected = "\n".join(b.text for b in blocks if not ec.normalize_drops(b.text))
        assert corpus.normalize(_committed(slug)) == expected

    @pytest.mark.parametrize("slug", SLUGS)
    def test_the_provenance_header_survives(self, slug):
        """export_site re-attaches it and doctext.parseProvenance renders it."""
        first = _committed(slug).split("\n", 1)[0]
        assert re.fullmatch(r"<!--\s.+\s-->", first), slug
        assert corpus.normalize(_committed(slug)).splitlines()[0] != first

    def test_the_drop_set_is_page_numbers_and_unreadable_headings_only(self):
        """Whatever normalize drops from a block must be one of those two things.

        Asserted on the REASON, not the role: a role allowlist wide enough to
        hold the roles a page number actually carries (`caption`, `toc`) says
        nothing about whether the block held prose, so a drop regex that widened
        far enough to swallow a paragraph would still pass it.
        """
        dropped = [
            b
            for slug in SLUGS
            for b in _blocks(slug)
            if ec.normalize_drops(b.text)
        ]
        assert dropped, "nothing is dropped — the round-trip proves nothing"
        for b in dropped:
            page_number = not re.search(r"[^\W\d_]", b.text, re.UNICODE)
            unreadable = docx._broken_font_line(b.text)  # noqa: SLF001
            assert page_number or unreadable, f"{b.role}: {b.text!r}"
            # an unreadable heading is kept as a block and roled as one, so the
            # page can surface it as a placeholder rather than lose it silently
            assert not unreadable or b.role == "unreadable", b.text

    def test_mp2013_unreadable_headings_are_kept_as_blocks(self):
        """Dropped from the served text, surfaced on the page as placeholders."""
        blocks = _blocks("partiprogram-mp-2013")
        unreadable = [b for b in blocks if b.role == "unreadable"]
        assert len(unreadable) >= 40
        assert all(ec.normalize_drops(b.text) for b in unreadable)

    def test_no_block_is_empty_and_ids_are_unique(self):
        for slug in SLUGS:
            blocks = _blocks(slug)
            assert all(b.text.strip() for b in blocks), slug
            assert len({b.id for b in blocks}) == len(blocks), slug


class TestRevisedReading:
    """The documents extracted after full-v4 are read with four rules the pinned
    23 are not (`docx.extract(revised=True)`). Each was a defect found in one of
    the 2026 manifestos, and each is held here on the committed blocks — the
    extraction is offline and deterministic, so the blocks are its output."""

    @staticmethod
    def _blocks(code: str) -> list[dict]:
        path = BLOCKS_DIR / f"valmanifest-2026-{code}.json"
        return json.loads(path.read_text(encoding="utf-8"))["blocks"]

    def test_a_list_marker_set_in_a_symbol_font_opens_an_item(self):
        # KD sets each pledge behind an arrow from SymbolMT, on a line of its own.
        # Read as text the arrow is an "à" on the end of the item before it;
        # dropped, 112 pledges ran together into paragraphs of 1,250 characters.
        blocks = self._blocks("kd")
        assert sum(b["role"] == "bullet" for b in blocks) == 112
        assert not any(b["text"].rstrip().endswith("à") for b in blocks)

    def test_a_bullet_set_as_its_own_run_joins_the_line_beside_it(self):
        # M sets 325 bullets as separate runs; alone, each was a one-character block.
        blocks = self._blocks("m")
        assert not any(b["text"].strip() in {"•", "●", "▪"} for b in blocks)
        assert sum(b["role"] == "bullet" for b in blocks) >= 250

    def test_a_bold_opening_line_stays_with_its_sentence(self):
        # S sets the first line of each pledge in bold. Split at the weight change
        # 52 pledges were cut after that line, some inside a word.
        blocks = self._blocks("s")
        assert sum(b["role"] == "label" for b in blocks) <= 6
        assert not any("tidöparti" in b["text"] and b["text"].rstrip().endswith("tidöparti") for b in blocks)

    def test_unmapped_glyphs_do_not_cost_the_line(self):
        # two U+0007 on a line made `corpus.normalize()` drop it as a broken
        # display font: 13 lines of S's manifesto
        for code in ("s", "m", "sd", "c", "v", "kd", "mp", "l"):
            assert not any(ord(ch) < 32 for b in self._blocks(code) for ch in b["text"]), code

    def test_a_refrain_keeps_every_copy(self):
        blocks = self._blocks("mp")
        assert sum(b["text"] == "Sverige vinner på att" for b in blocks) == 14


class TestEquivalenceGuard:
    """The 8 manifestos change source rendition — /txt to /pdf. Guard it."""

    @pytest.mark.parametrize("slug", ec.manifesto_slugs())
    def test_every_manifesto_lands_inside_the_band(self, slug):
        assert ec.check_equivalence(slug, _blocks(slug)) == pytest.approx(1.0, abs=0.05)

    def test_chart_furniture_is_not_counted_against_the_band(self):
        """valmanifest-m reads 1.06 on raw words and 0.995 on prose.

        Its 753 words of chart axis ticks, figure sources and rotated margin
        stamps are text the /txt rendition simply does not carry. Counting them
        would size the tolerance by one document's infographics rather than by
        whether SND is serving the same document twice.
        """
        blocks = _blocks("valmanifest-2022-m")
        frozen = len(ec._HEADER.sub("", ec.frozen_text("valmanifest-2022-m")).split())
        raw = sum(len(b.text.split()) for b in blocks)
        assert raw / frozen > 1 + ec.WORD_TOLERANCE
        assert ec.prose_words(blocks) / frozen == pytest.approx(0.995, abs=0.01)

    def test_a_rendition_missing_half_the_document_is_refused(self):
        blocks = _blocks("valmanifest-2022-kd")
        with pytest.raises(ValueError, match="not the same document"):
            ec.check_equivalence("valmanifest-2022-kd", blocks[: len(blocks) // 2])

    def test_an_empty_extraction_is_refused(self):
        with pytest.raises(ValueError, match="not the same document"):
            ec.check_equivalence("valmanifest-2022-kd", [])


class TestInterlocks:
    def test_a_document_with_no_frozen_copy_is_never_rewritten(self, tmp_path, monkeypatch):
        """The pre-p6 bytes are what full-v2 and full-v3 verify against.

        Rewriting a .txt before that copy exists would invalidate their
        citations with nothing left to compare against, so the check comes
        first and the file is left alone.
        """
        monkeypatch.setattr(ec, "FROZEN_DIR", tmp_path)
        before = (CORPUS_DIR / "valmanifest-2022-kd.txt").read_bytes()
        with pytest.raises(FileNotFoundError, match="no frozen copy"):
            ec.extract_slug("valmanifest-2022-kd")
        assert (CORPUS_DIR / "valmanifest-2022-kd.txt").read_bytes() == before

    def test_an_out_of_scope_slug_is_rejected(self):
        with pytest.raises(ValueError, match="not one of the 33 cited"):
            ec.run(slug="tidoavtalet-2022")
        with pytest.raises(ValueError, match="not one of the 33 cited"):
            ec.run(slug="budgetmotion-v-202223")

    def test_force_does_not_re_download_the_pdf_a_block_file_derives_from(self, capsys):
        """`fetch-corpus --force` correctly refuses to rewrite the derived .txt.

        It must refuse the PDF under it for the same reason: replacing those
        bytes with today's edition leaves blocks/ describing a document no longer
        on disk, and nothing raises — `extract-corpus` reads this cache and
        `source_pdf_bytes()` never fetches, precisely so an extraction cannot
        pick up a different edition.
        """
        from aidag import fetch_corpus

        slug = "partiprogram-kd-2015"
        if not fetch_corpus.cached_pdf(slug).exists():
            pytest.skip("PDF cache not populated")
        before = fetch_corpus.cached_pdf(slug).read_bytes()

        class ExplodingClient:
            def get(self, url):
                raise AssertionError(f"--force must not re-fetch {url}")

        got = fetch_corpus._fetch_pdf(ExplodingClient(), slug, "https://example.invalid", True)
        assert got == before
        assert "--force ignored" in capsys.readouterr().out
        assert fetch_corpus.cached_pdf(slug).read_bytes() == before

    def test_force_does_not_rewrite_a_txt_that_derives_from_blocks(self, capsys):
        """The other half of the same pin, and the one CLAUDE.md states outright.

        Both fetchers consult `_skip_derived` BEFORE the force check, because a
        derived .txt is a function of `blocks/<slug>.json`: rewriting it from a
        fresh `pdf_to_text()` desynchronises the text agents are served from the
        structure the site renders and `build-anchors` indexes, with the block
        file still claiming to describe it.
        """
        from aidag import fetch_corpus
        from aidag.config import CORPUS_DIR

        for slug in ("valmanifest-2022-kd", "partiprogram-kd-2015"):
            if not ec.blocks_path(slug).exists():
                pytest.skip("blocks not built (run: uv run aidag extract-corpus)")
            assert fetch_corpus.is_derived_from_blocks(slug)
            assert fetch_corpus._skip_derived(CORPUS_DIR / f"{slug}.txt")
        assert "extract-corpus --force" in capsys.readouterr().out

        # a document with no block file is still fetchable — the guard has to
        # name the 23, not switch fetching off
        assert not fetch_corpus.is_derived_from_blocks("budgetmotion-v-202223")
        assert not fetch_corpus._skip_derived(CORPUS_DIR / "budgetmotion-v-202223.txt")

    def test_force_leaves_the_derived_manifesto_txt_byte_identical(self, capsys):
        """The guard runs ahead of the force check, so no network call happens."""
        from aidag import fetch_corpus
        from aidag.config import CORPUS_DIR

        path = CORPUS_DIR / fetch_corpus.manifesto_filename("KD")
        if not ec.blocks_path(path.stem).exists() or not path.exists():
            pytest.skip("blocks not built (run: uv run aidag extract-corpus)")
        before = path.read_bytes()

        class ExplodingClient:
            def get(self, url):
                raise AssertionError(f"--force must not re-fetch {url}")

        fetch_corpus.fetch_manifesto(ExplodingClient(), "KD", True)
        assert path.read_bytes() == before
        assert "derived from blocks/" in capsys.readouterr().out

    def test_an_existing_extraction_is_not_redone_without_force(self, capsys):
        # guarded like _blocks(): without the committed block file this stops
        # being a skip test and becomes a real extraction that rewrites
        # data/corpus/valmanifest-2022-kd.txt in the working tree
        if not ec.blocks_path("valmanifest-2022-kd").exists():
            pytest.skip("blocks not built (run: uv run aidag extract-corpus)")
        assert ec.run(slug="valmanifest-2022-kd") == []
        assert "skipping" in capsys.readouterr().out


class TestProvenance:
    def test_a_programme_keeps_the_header_fetch_corpus_wrote(self):
        """Same document, same adoption date, same URL — only a better extractor."""
        from aidag.config import PARTY_PROGRAMS

        v = PARTY_PROGRAMS["KD"][0]
        header = ec.provenance("partiprogram-kd-2015", "pdf")
        assert v["title"] in header and v["from"] in header and v["url"] in header

    def test_a_manifesto_records_which_rendition_it_came_from(self):
        """The 8 manifestos are the documents whose SOURCE changed here."""
        pdf = ec.provenance("valmanifest-2022-kd", "pdf")
        assert "PDF-rendition" in pdf and pdf.endswith("/v/2022/pdf -->")
        text = ec.provenance("valmanifest-2022-c", "text")
        assert "textrendition" in text and text.endswith("/v/2022/txt -->")

    def test_the_outline_only_manifesto_says_so_on_disk(self):
        """valmanifest-2022-c has no text layer; its blocks come from SND's /txt."""
        meta = json.loads(ec.blocks_path("valmanifest-2022-c").read_text())
        assert meta["source"] == "text"
        assert "no usable text layer" in meta["note"]
        assert "textrendition" in _committed("valmanifest-2022-c").split("\n", 1)[0]


class TestSecondDocuments:
    """Two parties' plan is two texts, and one term is read against both.

    `config.PLAN_SUPPLEMENTS`: the Moderates' action programme (with the
    idéprogram it *is* the party programme, in the party's own words) and SD's
    September manifesto (the corpus held only the July platform SND files).
    2026–2030 is served them; 2022–2026 was decided without them and is not
    re-run, so it must never be shown as read against them.
    """

    SUPPLEMENTS = ec.supplement_slugs()
    SECOND = [("M", "handlingsprogram-m-2025", "partiprogram"),
              ("SD", "valmanifest-2026-sd-september", "valmanifest")]

    def test_the_registry_is_the_two_documents(self):
        from aidag import terms
        from aidag.config import PLAN_SUPPLEMENTS

        assert self.SUPPLEMENTS == ["handlingsprogram-m-2025", "valmanifest-2026-sd-september"]
        for d in PLAN_SUPPLEMENTS.values():
            # the kind an agent cites it as is one the p6 schema already names
            assert d["part_of"] in corpus.DOCS_P6
            assert set(d["terms"]) <= {t.id for t in terms.TERMS}
            assert "2022-2026" not in d["terms"], "the closed term was not re-run"

    @pytest.mark.parametrize("slug", SUPPLEMENTS)
    def test_the_cached_pdf_is_the_registered_edition(self, slug):
        import hashlib

        from aidag.config import PLAN_SUPPLEMENTS
        from aidag.fetch_corpus import cached_pdf

        pdf = cached_pdf(slug)
        assert pdf.exists(), f"{pdf}: run `uv run aidag fetch-corpus`"
        assert hashlib.sha256(pdf.read_bytes()).hexdigest() == PLAN_SUPPLEMENTS[slug]["sha256"]

    @pytest.mark.parametrize("slug", SUPPLEMENTS)
    def test_the_committed_blocks_are_what_the_pdf_extracts_to(self, slug):
        """The quotes of a term rest on these bytes from the day it is served."""
        blocks, meta = ec.extract_one(slug)
        on_disk = json.loads(ec.blocks_path(slug).read_text())
        assert on_disk["blocks"] == [b.to_dict() for b in blocks]
        assert on_disk["source"] == "pdf" and on_disk["pages"] == meta["pages"]

    def test_the_action_programme_says_it_was_adopted(self):
        """The file on the party's site is named 'Proposition 1' — the board's
        proposal — and that name alone would not make it the party's programme."""
        text = corpus.normalize(_committed("handlingsprogram-m-2025"))
        assert "Antagen vid Moderaternas arbetsstämma, Västerås, 23-26 oktober 2025" in text
        # the running head of all 84 inner pages is furniture, not 84 lines of text
        assert text.count("Proposition 1 - Moderaternas handlingsprogram") == 0
        assert 28_000 < len(text.split()) < 31_000

    def test_the_september_manifesto_is_the_68_reforms(self):
        blocks = json.loads(ec.blocks_path("valmanifest-2026-sd-september").read_text())["blocks"]
        assert sum(1 for b in blocks if b["role"] == "h2") == 68
        # and it is another text than the platform the corpus holds as SD's manifesto
        held = corpus.normalize(_committed("valmanifest-2026-sd"))
        paras = [b["text"] for b in blocks if b["role"] == "para"]
        assert len(paras) > 60 and not [p for p in paras if p in held]

    @pytest.mark.parametrize("code,slug,kind", SECOND)
    def test_the_sitting_term_is_read_against_both(self, code, slug, kind):
        docs = corpus.documents_for(code, "2026-11-25", "2026/27", "", "p6")
        kinds = [k for k, _tag, _text in docs]
        assert sorted(kinds) == sorted(["valmanifest", "partiprogram", kind])
        # the second of a kind follows the first, under the same tag, told apart by `del`
        first, second = [(tag, text) for k, tag, text in docs if k == kind]
        assert " del=" not in first[0] and " del=" in second[0]
        assert first[0].split(" ")[0] == second[0].split(" ")[0]
        assert second[1] == corpus.normalize(_committed(slug))
        # and a quote of either is a quote of that kind
        both = corpus.texts_by_kind(code, "2026-11-25", "2026/27", "", "p6")[kind]
        assert first[1] in both and second[1] in both

    @pytest.mark.parametrize("code,slug,kind", SECOND)
    def test_the_closed_term_is_not(self, code, slug, kind):
        """Every date of 2022–2026 on which the text already existed. M's
        programme predates ten months of that term; a rule by date alone would
        claim 755 decisions were shown it."""
        own = [
            b["text"]
            for b in json.loads(ec.blocks_path(slug).read_text())["blocks"]
            if b["role"] == "para" and len(b["text"]) > 200
        ]
        for datum in ("2025-10-27", "2026-06-17", "2026-08-13"):
            docs = corpus.documents_for(code, datum, "2025/26", "", "p6")
            assert [k for k, _tag, _text in docs] == ["valmanifest", "partiprogram"]
            shown = "\n".join(text for _k, _tag, text in docs)
            assert not [p for p in own[:40] if p in shown]
            assert corpus.supplements_at(code, datum, "2025/26") == []

    def test_no_other_party_and_no_other_key_moved(self):
        for code in ec.PARTY_CODES:
            n = len(corpus.documents_for(code, "2026-11-25", "2026/27", "", "p6"))
            assert n == (3 if code in ("M", "SD") else 2), code
        assert corpus.context_key("M", "2026-11-25", "2026/27", "", "p6") == "M-2021-m2026-hp2025-tido"
        assert corpus.context_key("SD", "2026-11-25", "2026/27", "", "p6") == "SD-2023-m2026-vm0907-tido"
        assert corpus.context_key("S", "2026-11-25", "2026/27", "", "p6") == "S-2025-m2026"
        assert corpus.context_key("M", "2026-06-17", "2025/26", "", "p6") == "M-2021-tido"

    @pytest.mark.parametrize("code,slug,kind", SECOND)
    def test_a_quote_finds_its_own_document(self, code, slug, kind):
        """A citation records the kind and the quote. Where a kind is two
        documents the quote decides, and only there."""
        from aidag.migrate_quotes import resolve_slug

        first = resolve_slug(kind, code, "2026-11-25")
        assert first and first != slug
        para = next(
            b["text"]
            for b in json.loads(ec.blocks_path(slug).read_text())["blocks"]
            if b["role"] == "para" and len(b["text"]) > 200
        )
        assert resolve_slug(kind, code, "2026-11-25", para[:160]) == slug
        own = next(
            b["text"]
            for b in json.loads(ec.blocks_path(first).read_text())["blocks"]
            if b["role"] == "para" and len(b["text"]) > 200
        )
        assert resolve_slug(kind, code, "2026-11-25", own[:160]) == first
        # in the closed term the same words are a quote of nothing but the first
        assert resolve_slug(kind, code, "2026-06-17", para[:160]) != slug

    def test_an_unregistered_edition_is_refused(self, monkeypatch):
        from aidag import fetch_corpus

        monkeypatch.setattr(fetch_corpus, "source_pdf_bytes", lambda slug: b"%PDF-1.6 another edition")
        with pytest.raises(ValueError, match="not the registered edition"):
            ec.extract_slug("handlingsprogram-m-2025")


class TestAKindCanBeTwoDocuments:
    """`{kind: text for ...}` keeps the last of a kind. Both readers of what a
    party was shown were built that way, and with a second document every quote
    from the first would have failed as invented — or been rewritten as a
    paraphrase of the second."""

    def test_verification_and_repair_read_every_document_of_a_kind(self):
        import inspect

        from aidag import repair, simulate

        for module in (simulate, repair):
            src = inspect.getsource(module)
            assert "texts_by_kind(" in src and "documents_for(" not in src, module.__name__

    def test_a_quote_from_the_first_document_still_verifies(self):
        both = corpus.texts_by_kind("M", "2026-11-25", "2026/27", "", "p6")["partiprogram"]
        for slug in ("partiprogram-m-2021", "handlingsprogram-m-2025"):
            lines = [x for x in corpus.normalize(_committed(slug)).split("\n") if len(x) > 200]
            assert lines[3] in both


class TestTheExportSaysWhichDocument:
    """The site links a quote to the page that holds it and has no text to look
    in, so the export decides — and only for a quote of a second document."""

    def _para(self, slug):
        return next(
            b["text"]
            for b in json.loads(ec.blocks_path(slug).read_text())["blocks"]
            if b["role"] == "para" and len(b["text"]) > 200
        )[:160]

    def test_a_quote_of_the_second_document_is_marked(self):
        from aidag.export_site import second_document

        for code, slug, kind in TestSecondDocuments.SECOND:
            cit = {"document": kind, "quote": self._para(slug)}
            assert second_document(cit, code, "2026-11-25") == slug

    def test_nothing_else_is(self):
        from aidag.export_site import second_document

        own = {"document": "partiprogram", "quote": self._para("partiprogram-m-2021")}
        assert second_document(own, "M", "2026-11-25") is None
        theirs = {"document": "partiprogram", "quote": self._para("handlingsprogram-m-2025")}
        # the closed term, a withdrawn quote, a vote without a date, another party
        assert second_document(theirs, "M", "2026-06-17") is None
        assert second_document({**theirs, "quote": ""}, "M", "2026-11-25") is None
        assert second_document(theirs, "M", "") is None
        assert second_document(theirs, "S", "2026-11-25") is None

    def test_the_site_is_told_which_terms_were_read_against_it(self):
        from aidag.config import PLAN_SUPPLEMENTS, SITE_DATA_DIR

        meta = json.loads((SITE_DATA_DIR / "meta.json").read_text())
        if "plan_supplements" not in meta:
            pytest.skip("site data predates the second documents (run: uv run aidag export-site)")
        assert set(meta["plan_supplements"]) == set(PLAN_SUPPLEMENTS)
        for slug, d in meta["plan_supplements"].items():
            assert d["terms"] == list(PLAN_SUPPLEMENTS[slug]["terms"])

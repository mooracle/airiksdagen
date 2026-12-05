"""Which documents a party may see on a given date — the one place that decides.

The prompt builder, the citation repairer and the verify gate all ask this
module, so they cannot drift apart: if a document was never in context, a
citation to it is a memory leak and verify must fail it.

Two rules, both point-in-time:

  adoption gate   a document is visible only from its own adoption/submission
                  date onward. A party programme adopted in 2025 was written
                  after (and partly because of) the votes we reconstruct, so a
                  2023 vote must not see it — while a 2025 vote legitimately
                  should. Tidöavtalet already worked this way; p5 applies the
                  same rule to programmes and shadow budgets.

  own-motion gate a party voting on its OWN shadow budget must not be shown it.
                  That is the answer, not a source — the same reason reservation
                  authorship is scrubbed. Nine case x party pairs in the term.

p4 (the full-v2 corpus) is valmanifest + Tidöavtalet only, and is frozen: its
bytes are the exact inputs the committed decisions were generated from.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from aidag.config import (
    BUDGET_MOTIONS,
    CORPUS_DIR,
    FROZEN_DIR,
    PARTY_PROGRAMS,
    PLAN_SUPPLEMENTS,
    RAW_DIR,
    TIDO_DATE,
    TIDO_SIGNATORIES,
    TIDO_SUPPORT,
    version_ge,
)

# Document kinds an agent may cite, per prompt version. The decision schema's
# enum is built from this — an agent can only name a document it was given.
DOCS_P4 = ("valmanifest", "tidoavtalet")
DOCS_P5 = ("valmanifest", "tidoavtalet", "partiprogram", "budgetmotion")
# p6: the party's OWN durable plan only, and the same KIND of source for every
# party. The shadow budget is an annual tactical reply to the government's
# budget and only opposition parties write one; Tidöavtalet is the coalition
# bargain, so giving it to M/KD/L/SD pre-loads the governing line for exactly
# the parties whose plan-vs-behaviour gap the run is meant to measure.
DOCS_P6 = ("valmanifest", "partiprogram")


def docs_for_version(prompt_version: str) -> tuple[str, ...]:
    if version_ge(prompt_version, "p6"):
        return DOCS_P6
    return DOCS_P5 if version_ge(prompt_version, "p5") else DOCS_P4


def manifesto_year(rm: str, datum: str) -> int:
    """The election whose manifesto a vote is read against: its own term's.

    By riksmöte, which is what places a vote in a term. A caller with no
    riksmöte to give (the mock run, a test) is answered by date.
    """
    from aidag import terms

    return (terms.term_of_rm(rm) if rm else terms.term_on(datum)).manifesto_year


def tido_applies(code: str, datum: str) -> bool:
    return code in (TIDO_SIGNATORIES | TIDO_SUPPORT) and datum >= TIDO_DATE


def program_at(code: str, datum: str) -> dict | None:
    """The party's programme standing on `datum` — the latest one adopted by then."""
    standing = [v for v in PARTY_PROGRAMS.get(code, []) if v["from"] <= datum]
    return standing[-1] if standing else None


def supplements_at(code: str, datum: str, rm: str = "") -> list[tuple[str, dict]]:
    """The party's second documents for this vote — `config.PLAN_SUPPLEMENTS`.

    Three conditions: it is this party's, it existed by the day of the vote, and
    the vote's term is one whose run was decided with it. The third is not a
    date. M's action programme was adopted in October 2025 and 2022–2026 has
    ten more months of votes after that, read without it and not re-run; a rule
    by date alone would say those 755 decisions were shown a text they were not.
    """
    if not (datum or rm):
        return []
    from aidag import terms

    term = (terms.term_of_rm(rm) if rm else terms.term_on(datum)).id
    return [
        (slug, d)
        for slug, d in PLAN_SUPPLEMENTS.items()
        if d["code"] == code and d["from"] <= datum and term in d["terms"]
    ]


def budget_at(code: str, rm: str, datum: str) -> dict | None:
    """The party's shadow budget for this riksmöte, if already submitted."""
    b = BUDGET_MOTIONS.get((code, rm))
    if b and b["from"] <= datum:
        return b
    return None


@lru_cache(maxsize=1)
def _references_by_case() -> dict[str, set[str]]:
    """votering_id -> every dok_id the betänkande handles, from the RAW json.

    Deliberately NOT read from cases.parquet: extract_references() truncates at
    20 and 1,443 of 2,539 cases sit at that ceiling, so a party's own budget
    motion can silently fall off the list — and the exclusion would then leak it.
    """
    out: dict[str, set[str]] = {}
    for path in (RAW_DIR / "dokumentstatus").glob("*.json"):
        try:
            ds = json.loads(path.read_text())["dokumentstatus"]
        except Exception:
            continue
        refs = ds.get("dokreferens", {}).get("referens") or []
        if isinstance(refs, dict):
            refs = [refs]
        dok_ids = {r.get("ref_dok_id") for r in refs if r.get("ref_dok_id")}
        uf = ds.get("dokutskottsforslag", {}).get("utskottsforslag") or []
        if isinstance(uf, dict):
            uf = [uf]
        for u in uf:
            # raw json holds the id lowercased; cases.parquet uppercases it
            if vid := u.get("votering_id"):
                out.setdefault(vid.upper(), set()).update(dok_ids)
    return out


def budget_excluded(code: str, rm: str, votering_id: str, datum: str) -> bool:
    """True when this division is voting on the party's own shadow budget."""
    b = budget_at(code, rm, datum)
    if not b:
        return False
    return b["dok_id"] in _references_by_case().get(votering_id, set())


# PDF display fonts encode fi/fl/ff as single ligature glyphs (U+FB00-06). NFC is
# canonical and leaves them, so an agent quoting "uppfinningsrikedom" would fail
# verify against a corpus that stores "uppﬁnningsrikedom". Folded explicitly, and
# BEFORE the hyphenation join below, so a word broken right after a ligature
# ("upp-\nﬁnning") still rejoins to one word.
_LIGATURES = str.maketrans(
    {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}
)


def _broken_font_line(s: str) -> bool:
    """A line dominated by control or Latin-Extended-A/B glyphs.

    The residue of a heading set in a display font with no ToUnicode map: PyMuPDF
    reads its glyph ids as gibberish codepoints ('ƞřƞÒĲÒĉéù@'). mp-2013's 50
    section headings are the only case in the corpus; the body prose is intact.
    These character ranges never occur in the clean Swedish/English of these
    documents, so >=2 on one line is a reliable, prose-safe signal.
    """
    return (
        sum(
            (c < " " and c != "\t") or "\x7f" <= c <= "\x9f" or "Ā" <= c <= "ɏ"
            for c in s
        )
        >= 2
    )


def normalize(text: str) -> str:
    """Serve-time cleanup applied to every p5+ document.

    Done here, not in the files, for two reasons. The pre-p6 corpus is frozen —
    its bytes are the exact inputs full-v2's and full-v3's committed decisions
    came from — and everything that needs to know what an agent saw (the prompt
    builder, the citation repairer, the verify gate) already routes through
    documents_for(), so normalizing here means they cannot disagree about it.

    Strips the header comment, the source's page furniture, and the artifacts
    that break verbatim citation: an agent quotes what it is shown, and
    repair-citations requires the quote to be an exact substring of it.

    On the 23 documents `extract-corpus` now derives from blocks this is a no-op
    **on prose characters** — docx.clean_line and docx.join_lines already do the
    NFC folding, the ligature folding, the soft-hyphen closing and the dot-leader
    removal, so nothing here can move a character a citation might quote. It is
    emphatically not the identity, and three things still go:

      * the provenance comment (re-attached by export_site for the source credit)
      * digit-only lines, which are page numbers and rules
      * `_broken_font_line` lines — mp-2013's undecodable display headings, kept
        in the blocks as role `unreadable` and dropped from the served text

    That is the exact drop set the block -> .txt round-trip is asserted modulo.
    """
    text = re.sub(r"^<!--.*?-->\n", "", text, flags=re.S)
    text = unicodedata.normalize("NFC", text)
    text = text.replace("­", "").replace("​", "").replace(" ", " ")
    text = text.translate(_LIGATURES)                         # fi/fl/ff ligature glyphs
    text = re.sub(r"(?<=\w)¬(?=\w)", "", text)                # stray NOT SIGN inside a word
    text = re.sub(r"(\w)-\s*\n\s*(?=[a-zåäö])", r"\1", text)   # hyphenation across a line break
    text = re.sub(r"\.{4,}\s*\d*", " ", text)                  # table-of-contents dot leaders
    text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(
        s for line in text.splitlines()
        if (s := line.strip())
        and not re.fullmatch(r"[\d\s.,%‑‒–—•·|-]+", s)
        and not _broken_font_line(s)
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@lru_cache(maxsize=128)
def _text(filename: str, clean: bool = False, frozen: bool = False) -> str:
    """One corpus document, from the live files or from the frozen pre-p6 copies.

    `frozen` is not an optimisation or a fallback: below p6 it is the only
    correct source. Structured extraction rewrites 23 of these files, and the
    committed p4/p5 decisions were generated from the bytes that stood before
    it — `verify simulate` checks each citation is an exact substring of what
    the agent was shown, so serving a re-extracted file to an old run would fail
    citations that were never wrong.

    Deliberately no "use frozen/ if it exists" rule. All 40 documents are frozen,
    including the 17 this change never touches, so the version test decides the
    directory on its own and cannot be wrong about which files moved.
    """
    path = (FROZEN_DIR if frozen else CORPUS_DIR) / filename
    raw = path.read_text().lstrip("﻿").strip()
    return normalize(raw) if clean else raw


def documents_for(
    code: str, datum: str, rm: str, votering_id: str, prompt_version: str
) -> list[tuple[str, str, str]]:
    """(document_kind, xml_tag_body, text) for everything this party may see now.

    Ordered stable-prefix-first so the party corpus caches well: manifesto,
    programme, Tidöavtalet, then the budget (the only part that varies by case).
    """
    from aidag.fetch_corpus import budget_filename, program_filename

    # Below p6 the corpus is frozen: full-v2 (p4) and full-v3 (p5) were generated
    # from the pre-extraction bytes and their citations verify against them.
    old = not version_ge(prompt_version, "p6")

    year = manifesto_year(rm, datum)
    if not version_ge(prompt_version, "p5"):
        docs = [
            ("valmanifest", f"valmanifest_{year}",
             _text(f"valmanifest-{year}-{code.lower()}.txt", frozen=old))
        ]
        if tido_applies(code, datum):
            docs.append(("tidoavtalet", "tidoavtalet", _text("tidoavtalet-2022.txt", frozen=old)))
        return docs

    # p5+: every document is normalized on the way out (see normalize()).
    docs: list[tuple[str, str, str]] = [
        ("valmanifest", f"valmanifest_{year}",
         _text(f"valmanifest-{year}-{code.lower()}.txt", True, old))
    ]

    if version_ge(prompt_version, "p6"):
        # own durable plan only — symmetric across all eight parties. A second
        # document of a kind follows the first of that kind: same tag, told
        # apart by `del`, and cited under the same kind (the schema names kinds).
        second = supplements_at(code, datum, rm)

        def parts(kind: str, tag: str) -> list[tuple[str, str, str]]:
            return [
                (kind, f'{tag} del="{d["label"]}" {d["dated"]}="{d["from"]}"',
                 _text(f"{slug}.txt", True, old))
                for slug, d in second
                if d["part_of"] == kind
            ]

        docs += parts("valmanifest", f"valmanifest_{year}")
        if prog := program_at(code, datum):
            docs.append((
                "partiprogram",
                f'partiprogram antaget="{prog["from"]}"',
                _text(program_filename(code, prog), True, old),
            ))
        docs += parts("partiprogram", "partiprogram")
        return docs

    if prog := program_at(code, datum):
        docs.append((
            "partiprogram",
            f'partiprogram antaget="{prog["from"]}"',
            _text(program_filename(code, prog), True, old),
        ))
    if tido_applies(code, datum):
        docs.append(("tidoavtalet", "tidoavtalet", _text("tidoavtalet-2022.txt", True, old)))
    if (b := budget_at(code, rm, datum)) and not budget_excluded(code, rm, votering_id, datum):
        docs.append((
            "budgetmotion",
            f'budgetmotion beteckning="{b["bet"]}"',
            _text(budget_filename(code, rm), True, old),
        ))
    return docs


def texts_by_kind(
    code: str, datum: str, rm: str, votering_id: str, prompt_version: str
) -> dict[str, str]:
    """What this party was shown, as one string per document KIND.

    A citation names a kind and a quote, so this is what a quote is checked
    against. A kind can be two documents (`supplements_at`): built as
    `{kind: text for ...}`, the second would replace the first, and every quote
    from the first would fail as invented — or be "repaired" as a paraphrase.
    """
    out: dict[str, str] = {}
    for kind, _tag, text in documents_for(code, datum, rm, votering_id, prompt_version):
        out[kind] = f"{out[kind]}\n\n{text}" if kind in out else text
    return out


def context_key(code: str, datum: str, rm: str, votering_id: str, prompt_version: str) -> str:
    """Identity of a party's context. Cases sharing it share one system prompt,
    which is what lets grouped agents batch and the prompt cache hit."""
    if not version_ge(prompt_version, "p5"):
        return f"{code}-{'tido' if tido_applies(code, datum) else 'base'}"
    prog = program_at(code, datum)
    parts = [code, prog["from"][:4] if prog else "noprog"]
    # The manifesto is part of the context too. 2022 is left unmarked so the
    # keys of the committed runs stay what they were.
    if (year := manifesto_year(rm, datum)) != 2022:
        parts.append(f"m{year}")
    # ...and so is a second document: cases with and without it must not share
    # a system prompt. Absent for every party and date that has none, so no
    # other key moves.
    if version_ge(prompt_version, "p6"):
        parts += [d["key"] for _slug, d in supplements_at(code, datum, rm)]
    if tido_applies(code, datum):
        parts.append("tido")
    if (b := budget_at(code, rm, datum)) and not budget_excluded(code, rm, votering_id, datum):
        parts.append(b["bet"].replace("/", "").replace(":", "-"))
    return "-".join(parts)

"""What a vote decides — "before the vote / Yes means / No means" for a reader who
has not read the committee report.

Three layers, kept apart on purpose:

* The **kind** of thing a side does — the law changes, the government is asked
  to act, nothing changes — is read off the formal wording by code
  (`effect_kind`). It is the part an outsider most often gets wrong: nine in ten
  of the 2022–2026 votes are a Yes to *rejecting motions*, and nine in ten
  counter-proposals are a `tillkännagivande`, a request to the government that
  changes no law by itself. A model is not asked to decide this.
* The **plain lines** are written by a model from the vote's own section of the
  report. Every line carries one to three sentences copied from what the model
  was shown, and `validate_record` settles what code can: each sentence stands
  word for word inside one paragraph, and comes from a part of the report that
  can carry that line (`section_lines`).
* The **support check** (`check_prepare` / `check_ingest`) asks a second model,
  shown only a line and its quoted sentences, whether the sentences state
  everything the line says. A substring test cannot know that, and it is where
  the first cut failed: with one sentence allowed per line, 26 of 55 lines said
  more than their sentence did. A vote is exported only when every one of its
  lines has passed, as written.

Display only. Nothing here reaches the analysis agents: these texts name what a
side wins, and `promptgen` builds its case message from the casemeta `agent`
fields alone.

The report is parsed by **paragraph**, not from tag-stripped prose. The older
parsers (`committee._plain`, `casemeta._plain`) replace every tag with a space,
which splits a word wherever the Riksdag's export closes a span mid-word — and
it does so at every soft hyphen ("bearbetnings­koncession" arrives as three
tokens). That is harmless for a model reading for substance and fatal for a
sentence a reader is told is verbatim.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date

import polars as pl

from aidag.config import INTERIM_DIR, PROCESSED_DIR, RESULTS_DIR, SITE_DATA_DIR
from aidag.reservations import FETCH_CACHE, _read_jsonl, fetch_fulltext

EFFECTS_DIR = RESULTS_DIR / "effects"
INTERIM = INTERIM_DIR / "effects"

BOX = "Utskottets förslag i korthet"
SECTION_CAP = 30_000
RESERVATION_CAP = 5_000
TEXT_MAX = 340


def cases_path():
    return EFFECTS_DIR / "cases.jsonl"


def load_effects() -> dict[str, dict]:
    return {r["votering_id"]: r for r in _read_jsonl(cases_path())}


# ---------------------------------------------------------------------------
# the report as paragraphs
# ---------------------------------------------------------------------------
_BLOCK_RE = re.compile(r"<(p|h[1-6])\b([^>]*)>(.*?)</\1>", re.S | re.I)
_CLASS_RE = re.compile(r'class="([^"]*)"')


def paragraphs(fulltext: str) -> list[dict]:
    """Every paragraph and heading of the report, in order, as clean text.

    Inline tags are removed without leaving a space and soft hyphens are dropped,
    so a word the export split across spans comes back whole. `raw` is the same
    paragraph with its soft hyphens and no-break spaces left in — the text a
    browser has to match when a quote is deep-linked (`fragment_for`).
    """
    doc = html.unescape(fulltext)
    out: list[dict] = []
    for m in _BLOCK_RE.finditer(doc):
        inner = re.sub(r"<br\s*/?>", " ", m.group(3), flags=re.I)
        raw = html.unescape(re.sub(r"<[^>]+>", "", inner))
        text = re.sub(r"\s+", " ", raw.replace("\u00ad", "").replace("\u00a0", " ")).strip()
        if not text:
            continue
        cls = _CLASS_RE.search(m.group(2))
        out.append({"tag": m.group(1).lower(), "cls": cls.group(1) if cls else "", "text": text,
                    "raw": re.sub(r"[ \t\r\n]+", " ", raw).strip()})
    return out


# The standard subheadings of a section. 120-odd times a report sets one in a
# body style — "NormalIndent", or no class at all — and a heading nobody
# recognises leaves everything under it in the zone before: the committee's
# position read as the account of the motions (2024/25:UU14), or the motions
# read as background.
_STANDARD_HEAD_RE = re.compile(
    r"^(Motionerna|Motionen|Följdmotionerna|Följdmotionen|Bakgrund|Propositionen|Skrivelsen"
    r"|Utskottets (ställningstagande|bedömning|överväganden))$")
_BODY_CLS = ("", "NormalIndent", "NormalLeft")
# …and the other way round: a paragraph set in a heading style is still a
# paragraph. 2023/24:UbU10 sets a 354-character account of a motion in R4; as a
# heading it could not be quoted, and the sentence copied from it was "not found".
_TWO_SENTENCES_RE = re.compile(r"[a-zåäö)]\. [A-ZÅÄÖ]")


def _styled_head(p: dict) -> bool:
    return p["tag"] != "p" or bool(re.fullmatch(r"R\d", p["cls"]))


def _is_subhead(p: dict) -> bool:
    if _styled_head(p):
        return not _TWO_SENTENCES_RE.search(p["text"])
    # Recognising "Motionerna" alone is worse than recognising nothing: in a
    # report with no heading styles at all (2025/26:MJU10) the "Gällande ordning"
    # that follows it then stays a paragraph, and the law is zoned as the motions.
    text = p["text"]
    return (p["cls"] in _BODY_CLS and len(text) <= 60 and text[-1:] not in ".:;,"
            and bool(_STANDARD_HEAD_RE.match(text) or _BACKGROUND_RE.match(text)))


_CHAPTER_END = re.compile(r"^(Reservationer|Reservation|Särskilda yttranden|Särskilt yttrande)$")


def _considerations_end(paras: list[dict], first_box: int) -> int:
    """Index where the committee's considerations stop and the reservations begin."""
    for i in range(first_box, len(paras)):
        if _CHAPTER_END.match(paras[i]["text"]) or paras[i]["cls"] in ("Bilagerubrik", "Bilaga"):
            return i
    return len(paras)


def sections(paras: list[dict]) -> list[dict]:
    """The report's considerations, cut at every "Utskottets förslag i korthet" box.

    Each section is the heading over the box, the box, and everything down to the
    next section — the bill or the background, the motions, and the committee's
    position. `res` is the set of reservation numbers the box points to
    ("Jämför reservation 5 (V, MP)"), which is what ties a vote to its section.
    """
    starts = [i for i, p in enumerate(paras) if p["text"] == BOX]
    if not starts:
        return []
    stop = _considerations_end(paras, starts[0])
    starts = [s for s in starts if s < stop]
    heads = [max(s - 1, 0) for s in starts]
    out = []
    for k, s in enumerate(starts):
        end = heads[k + 1] if k + 1 < len(starts) else stop
        j = s + 1
        boxed = paras[s]["cls"].startswith("Normalruta")
        while j < end and j < s + 12:
            p = paras[j]
            if boxed and not p["cls"].startswith("Normalruta"):
                break
            if not boxed and (_styled_head(p) or _is_subhead(p)):
                break
            j += 1
        box = " ".join(p["text"] for p in paras[s + 1 : j])
        ref = re.search(r"[Jj]ämför reservation(?:erna)?(.*?)(?:särskil|$)", box, re.S)
        res = {int(n) for n in re.findall(r"(\d+)\s*\(", ref.group(1))} if ref else set()
        out.append({
            "heading": paras[heads[k]]["text"] if heads[k] < s else "",
            "box": box,
            "res": res,
            "body": paras[j:end],
        })
    return out


_RES_TITLE = re.compile(
    r"^(?P<title>.+?)(?:,\s*punkt\s*(?P<punkt>\d+))?\s*\((?P<partier>[^)]+)\)(?P<motiv>\s*[–-]\s*motiveringen)?$"
)
_RES_CHAPTER = re.compile(r"^Reservation(er)?$")
_AFTER_RES = re.compile(r"^(Särskilda yttranden|Särskilt yttrande)$")


def _reservation_chapter(paras: list[dict]) -> tuple[int, int]:
    """Bounds of the "Reservationer" chapter — (0, 0) when the report has none.

    The bounds matter: "Särskilda yttranden" follow in the same numbered
    "N. title, punkt N (party)" form, and read as reservations they overwrite
    reservation 1, 2, 3 with statements that propose nothing.

    Six reports of näringsutskottet put a spacer paragraph (class `Mellanrum`,
    text "XX") between the chapter heading and the first number. Read as "not a
    reservation chapter", it cost 19 votes their counter-proposal. The spacer is
    stepped over here and nowhere else: the same class carries real paragraphs
    in other reports, so it cannot be dropped from the text.
    """
    def opens(i: int) -> bool:
        j = i + 2 if i + 2 < len(paras) and paras[i + 1]["cls"] == "Mellanrum" else i + 1
        return j < len(paras) and (
            paras[j]["cls"] == "Reservationsrubrik" or bool(re.fullmatch(r"\d+\.", paras[j]["text"])))

    start = next(
        (i for i, p in enumerate(paras)
         if _RES_CHAPTER.match(p["text"]) and not p["cls"].startswith("TOC") and p["cls"] != "Reservationshnvisning"
         and opens(i)),
        None,
    )
    if start is None:
        return 0, 0
    end = next(
        (i for i in range(start + 1, len(paras))
         if (_AFTER_RES.match(paras[i]["text"]) and not paras[i]["cls"].startswith("TOC"))
         or paras[i]["cls"] in ("Bilagerubrik", "Bilaga")),
        len(paras),
    )
    return start, end


def reservations(paras: list[dict]) -> dict[int, dict]:
    """Reservation number → its formal wording and its reasoning.

    `wording` is what the reservation would have the Riksdag decide ("Riksdagen
    ställer sig bakom det som anförs i reservationen … och tillkännager detta för
    regeringen"). The older `casemeta.parse_reservations_indexed` returns the
    reasoning only, which is why the kind of a counter-proposal could not be read
    from it. A report with a single reservation leaves it unnumbered, and one
    with a single point leaves the point out of the title; both are number 1 /
    punkt None here.
    """
    lo, hi = _reservation_chapter(paras)
    chapter = paras[lo + 1 : hi]
    classed = any(p["cls"] == "Reservationsrubrik" for p in chapter)
    starts = [
        j for j, p in enumerate(chapter)
        if (p["cls"] == "Reservationsrubrik" if classed
            else bool(j and re.fullmatch(r"\d+\.", chapter[j - 1]["text"]) and _RES_TITLE.match(p["text"])))
    ]
    out: dict[int, dict] = {}
    for k, j in enumerate(starts):
        m = _RES_TITLE.match(chapter[j]["text"])
        if not m:
            continue
        numbered = j > 0 and re.fullmatch(r"\d+\.", chapter[j - 1]["text"])
        nr = int(chapter[j - 1]["text"].rstrip(".")) if numbered else k + 1
        end = starts[k + 1] if k + 1 < len(starts) else len(chapter)
        texts = [p["text"] for p in chapter[j + 1 : end]]
        if texts and k + 1 < len(starts) and re.fullmatch(r"\d+\.", texts[-1]):
            texts = texts[:-1]  # the next reservation's number
        lyd = next((i for i, t in enumerate(texts) if "borde ha följande lydelse" in t), None)
        st = next((i for i, t in enumerate(texts) if t == "Ställningstagande"), None)
        wording = " ".join(texts[lyd + 1 : st if st is not None else len(texts)]) if lyd is not None else ""
        out[nr] = {
            "nr": nr,
            "title": m.group("title"),
            "punkt": int(m.group("punkt")) if m.group("punkt") else None,
            "partier": [x.strip() for x in m.group("partier").split(",")],
            "reasoning_only": bool(m.group("motiv")),
            "wording": wording,
            "text": "\n".join(texts[st + 1 :]) if st is not None else "",
        }
    return out


# ---------------------------------------------------------------------------
# what a side does, read off its formal wording
# ---------------------------------------------------------------------------
KINDS = (
    "law", "amend", "reject_bill", "proceeds", "budget", "budget_alt", "request", "approval",
    "eu_opinion", "noted", "no_change", "other",
)


def effect_kind(wording: str) -> str:
    """The kind of decision a formal wording is, read on its own.

    Ordered by what a reader would call the decision: a wording that adopts a law
    and also rejects motions is a law. `amend` is a wording that passes one thing
    while turning another of the government's down — a counter-proposal's way of
    passing a bill in part. Budget comes before law because the budget decisions
    adopt tax laws in the same breath, and "the law changes" is not what a reader
    would call the state budget.

    `relate_kinds` then adjusts the two sides against each other; two kinds
    (`proceeds`, `budget_alt`) exist only there.
    """
    t = re.sub(r"\s+", " ", wording or "")
    adopts = bool(re.search(r"\bantar\b", t))
    budget = bool(re.search(
        r"\banvisar\b|utgiftsram|utgiftstak|godkänner beräkningen|ändringsbudget|ändrade ramar|ändrade anslag", t))
    approves = bool(re.search(r"\bgodkänner\b|\bmedger\b|\bbemyndigar\b", t))
    rejects_bill = bool(re.search(
        r"avslår (regeringens|riksdagsstyrelsens) (lag)?förslag|avslår proposition|avslår .{0,80}förslag(et)? till lag|"
        r"förkastar|godtar inte", t))
    if budget:
        # also when it strikes part of the government's proposal: `relate_kinds`
        # tells the committee's budget from a counter-proposal's
        return "budget"
    if rejects_bill and (adopts or approves):
        return "amend"
    if rejects_bill:
        return "reject_bill"
    if adopts and re.search(r"\blag\b|vilande förslag|lagförslag|riksdagsordning", t):
        return "law"
    if re.search(r"tillkännager detta för", t):
        return "request"
    if re.search(r"motiverat yttrande", t):
        # "beslutar att inte lämna ett motiverat yttrande" is the opposite decision
        return "no_change" if re.search(r"\binte lämna\b", t) else "eu_opinion"
    if approves:
        return "approval"
    if re.search(r"lägger .{0,80}till handlingarna", t):
        return "noted"
    if re.search(r"\bavslår\b", t):
        return "no_change"
    return "other"


def relate_kinds(yes: str, no: list[str]) -> tuple[str, list[str]]:
    """The two sides' kinds, adjusted for what each means against the other.

    Read alone, three labels come out false:

    * A point headed "Avslag på propositionen" has the committee *rejecting the
      motion that would stop the bill*. Its wording only rejects motions, but
      "nothing changes" is the opposite of what a Yes does there: the bill goes
      ahead and is adopted under another point. → `proceeds`.
    * Against a budget, a counter-proposal that sets its own frames or passes the
      government's with parts struck is a different budget, not a stopped one. →
      `budget_alt`.
    * A counter-proposal of the same kind as the committee's (both adopt the law,
      both give the consent) differs in the text or the terms — "med den
      ändringen att …". → `amend`. Two requests stay two requests: they ask the
      government for different things.
    """
    if yes == "no_change" and "reject_bill" in no:
        yes = "proceeds"
    out = []
    for k in no:
        if yes == "budget" and k in ("budget", "amend", "law"):
            k = "budget_alt"
        elif k == yes and k in ("law", "approval"):
            k = "amend"
        out.append(k)
    return yes, out


def _alts(case: dict) -> list[dict]:
    alts = case["alternatives"]
    if isinstance(alts, str):
        alts = json.loads(alts)
    return [a for a in alts if a.get("alt_id") != "utskottet"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def section_for(case: dict, secs: list[dict]) -> tuple[dict | None, str]:
    """The section of the report a vote belongs to, and how it was found.

    The box's own "Jämför reservation N" is the tie when the vote has a
    reservation — the report's cross-reference, not a similarity score. Without
    one, the section headed like the vote; then the section naming the most of
    the motions the vote decides.
    """
    nums = {int(a["alt_id"][4:]) for a in _alts(case) if re.fullmatch(r"res-\d+", a.get("alt_id") or "")}
    hits = [s for s in secs if nums & s["res"]]
    if hits:
        return max(hits, key=lambda s: len(nums & s["res"])), "reservation"
    rubrik = _norm(case.get("rubrik")).casefold()
    for s in secs:
        if rubrik and _norm(s["heading"]).casefold() == rubrik:
            return s, "heading"
    want = set(re.findall(r"\d{4}/\d{2}:[A-Za-zÅÄÖåäö]*\d+", case.get("forslag_text") or ""))
    if want:
        def cover(s: dict) -> int:
            body = " ".join(p["text"] for p in s["body"])
            return sum(1 for w in want if w in body)
        best = max(secs, key=cover, default=None)
        if best is not None and cover(best) > 0:
            return best, "motions"
    if len(secs) == 1:
        return secs[0], "only"
    return None, "none"


def _level(p: dict) -> int:
    """Depth of a subheading: R3/h3 is the first level under a section's own heading."""
    m = re.fullmatch(r"R(\d)", p["cls"])
    n = int(m.group(1)) if m else (int(p["tag"][1]) if p["tag"] != "p" else 3)
    return min(max(n, 3), 6)


CUT = "[…]"


def render_section(sec: dict, cap: int = SECTION_CAP) -> str:
    """The section as the model reads it and as `validate_record` checks it.

    One paragraph per line, and a subheading keeps its depth ("## Motionerna",
    "### Fiskekvoter") — `section_lines` needs the depth to tell where the
    account of the motions ends. Over the cap the middle goes: the box and the
    bill or background open a section and the committee's position closes it;
    the long run of motions in between is what a general-motions report can spare.
    The subheadings the close stands under are repeated after the cut mark.
    """
    lines = [f"# {sec['heading']}", f"[{BOX}] {sec['box']}"]
    for p in sec["body"]:
        lines.append(f"{'#' * (_level(p) - 1)} {p['text']}" if _is_subhead(p) else p["text"])
    text = "\n".join(lines)
    if len(text) <= cap:
        return text
    head, tail = int(cap * 0.6), int(cap * 0.4)
    close = text[-tail:].split("\n", 1)[-1]
    heads = _open_heads(text[: len(text) - len(close)])
    return text[:head].rsplit("\n", 1)[0] + f"\n{CUT}\n" + "".join(h + "\n" for h in heads) + close


def _open_heads(text: str) -> list[str]:
    """The subheadings still open at the end of `text`, outermost first.

    Repeated after a cut so the close of a section is not orphaned. A committee
    position longer than the kept tail lost its "Utskottets ställningstagande"
    heading to the cut, and the committee's own conclusion then stood in no
    zone at all — refused as a source for the very side it speaks for.
    """
    stack: list[tuple[int, str]] = []
    for line in text.split("\n"):
        if m := re.match(r"^(#{2,6}) ", line):
            while stack and stack[-1][0] >= len(m.group(1)):
                stack.pop()
            stack.append((len(m.group(1)), line))
    return [line for _level, line in stack]


# Whose voice a paragraph is in. Only two subheadings are read as roles: the
# account of the motions, which is the proposers' case retold, and the
# committee's own position. Everything else is background.
_ROLES = (
    ("motions", re.compile(r"^(Följdmotion|Motion)(en|er|erna)?\b")),
    ("position", re.compile(r"^Utskottets (ställningstagande|bedömning|överväganden)")),
)
# A subheading that says in its own words that what follows is the state of
# things, not anybody's case. It ends the account of the motions at any depth:
# 85 reports set "Gällande rätt", "Tidigare behandling" and "Pågående arbete" one
# step *below* "Motionerna" although they are its siblings, and read by depth
# alone the law itself was zoned as a proposer's description of it — which
# refused the `before` lines that quoted exactly the right paragraph.
_BACKGROUND_RE = re.compile(
    r"^(Bakgrund|Rättslig bakgrund|Gällande (rätt|ordning|bestämmelser|regler|lagstiftning)"
    r"|Nuvarande (ordning|regler|reglering)|Tidigare (riksdags)?behandling"
    r"|Pågående (arbete|arbeten|beredning)|Kompletterande (information|uppgifter|upplysningar))\b")


def section_lines(section: str) -> list[tuple[str, str]]:
    """(zone, paragraph) for every quotable line of a rendered section.

    Zones: `box`, `background`, `motions`, `position`, and `unknown` for what
    follows a cut until the next subheading says where we are. A role
    subheading holds through deeper subheadings and ends at the next one of its
    own depth or shallower — "### Krav på måttfullhet" under "## Motionerna" is
    still the motions. Two exceptions, both read off the heading's own words
    (`_BACKGROUND_RE`): "### Gällande rätt" ends the motions at any depth, and
    "### Motioner" under "## Tidigare riksdagsbehandling" is the committee's
    account of what the Riksdag did with earlier motions, not these ones.
    """
    out: list[tuple[str, str]] = []
    zone, at, named_background = "background", 0, False
    for line in section.split("\n"):
        if m := re.match(r"^(#{2,6}) (.*)$", line):
            level, text = len(m.group(1)), m.group(2)
            named = next((z for z, rx in _ROLES if rx.match(text)), None)
            if _BACKGROUND_RE.match(text) and (zone != "position" or level <= at):
                zone, at, named_background = "background", level, True
            elif named == "motions" and named_background and level > at:
                pass
            elif named:
                zone, at, named_background = named, level, False
            elif level <= at or zone == "unknown":
                zone, at, named_background = "background", level, False
            continue
        if line.startswith("# "):
            continue
        if line == CUT:
            zone, at, named_background = "unknown", 0, False
            continue
        if line.startswith(f"[{BOX}] "):
            out.append(("box", line[len(BOX) + 3 :]))
            continue
        out.append((zone, line))
    return out


def build_packet(case: dict, paras: list[dict]) -> dict:
    """Everything one vote's lines are written from, and checked against."""
    secs = sections(paras)
    ress = reservations(paras)
    sec, how = section_for(case, secs)
    flags: list[str] = []
    if sec is None:
        flags.append("no section found for this vote")
    wording = _norm(case.get("forslag_text"))
    yes_kind = effect_kind(wording)
    no = []
    for a in _alts(case):
        alt_id = a.get("alt_id") or ""
        r = ress.get(int(alt_id[4:])) if re.fullmatch(r"res-\d+", alt_id) else None
        if r is None:
            flags.append(f"{alt_id}: no reservation text")
            no.append({"alt_id": alt_id, "kind": "other", "wording": "", "text": ""})
            continue
        if r["punkt"] is not None and r["punkt"] != case["punkt"]:
            flags.append(f"{alt_id}: reservation is on punkt {r['punkt']}, vote on punkt {case['punkt']}")
        no.append({
            "alt_id": alt_id,
            "kind": effect_kind(r["wording"]),
            "wording": r["wording"],
            "text": r["text"][:RESERVATION_CAP],
        })
    yes_kind, no_kinds = relate_kinds(yes_kind, [n["kind"] for n in no])
    for n, k in zip(no, no_kinds):
        n["kind"] = k
    return {
        "votering_id": case["votering_id"],
        "bet": f"{case['rm']}:{case['beteckning']}",
        "punkt": case["punkt"],
        "rubrik": case["rubrik"],
        "dok_titel": case.get("dok_titel"),
        "yes": {"kind": yes_kind, "wording": wording},
        "no": no,
        "section": render_section(sec) if sec else "",
        "section_by": how,
        "flags": flags,
    }


def build_packets(votering_ids: list[str]) -> list[dict]:
    cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet")
    rows = {r["votering_id"]: r for r in cases.filter(pl.col("votering_id").is_in(votering_ids)).to_dicts()}
    if missing := [v for v in votering_ids if v not in rows]:
        raise ValueError(f"{len(missing)} votering_id(s) not in cases.parquet: {missing[:5]}")
    parsed: dict[str, list[dict]] = {}
    out = []
    for vid in votering_ids:
        row = rows[vid]
        if row["dok_id"] not in parsed:
            parsed[row["dok_id"]] = paragraphs(fetch_fulltext(row["dok_id"]))
        out.append(build_packet(row, parsed[row["dok_id"]]))
    return out


# ---------------------------------------------------------------------------
# the request
# ---------------------------------------------------------------------------
KIND_GLOSS = {
    "law": "a law is adopted — the law changes",
    "amend": "the proposal passes, but only in part, with a different text, or on other terms",
    "reject_bill": "the government's proposal is turned down — the rules in force stay",
    "proceeds": "the attempt to stop the government's bill fails, so the bill goes ahead (it is "
                "adopted under another point of the same report); say what the bill then changes",
    "budget": "money is allocated or a budget frame is set",
    "budget_alt": "a different budget: the counter-proposal's own frames, or the government's "
                  "budget with parts struck or changed; say what differs",
    "request": "a tillkännagivande: the Riksdag asks the government to act. It changes NO law by "
               "itself; a law changes only if the government later proposes one and the Riksdag adopts it",
    "approval": "the Riksdag approves something (an agreement, guidelines, a plan)",
    "eu_opinion": "the Riksdag tells the EU institutions that a draft EU law breaks the subsidiarity principle",
    "noted": "a report is filed without further action",
    "no_change": "motions are rejected — nothing changes",
    "other": "none of the usual kinds — describe exactly what the wording says",
}

MAX_SOURCES = 3

OUTPUT_SCHEMA_HINT = {
    "votering_id": "<copied>",
    "before": {"sv": "…", "en": "…", "sources": ["<sentence copied from `section`>"]},
    "yes": {"sv": "…", "en": "…", "sources": ["<sentence copied from `section` or `yes.wording`>"]},
    "no": [{"alt_id": "res-N", "sv": "…", "en": "…",
            "sources": ["<sentence copied from that alternative's `text` or `wording`>", "<a second one if the line needs it>"]}],
    "in_force": "YYYY-MM-DD or null",
}

INSTRUCTIONS = (
    "You are writing short lines about ONE vote in the Swedish Riksdag, for a reader who has "
    "never read a committee report and does not know the jargon. Each unit gives you: `rubrik` "
    "(what the vote is headed), `yes` (the committee's proposal: its formal `wording` and its "
    "`kind`), `no` (each counter-proposal: `wording`, `kind`, and the reasoning `text`), and "
    "`section` (the part of the committee report about this vote, one paragraph per line: a box "
    "summarising the committee's proposal, then the bill or the background, the motions, and the "
    "committee's position; lines starting with # are headings; a line `[…]` marks where a long "
    "section was shortened, and the headings the rest stands under are repeated after it). The "
    "section often covers more than this vote; use only what bears on it.\n\n"
    "Write:\n"
    "- before: the rule or the state of things on the exact point this vote is about, as it "
    "stood when the vote was held. The page heads this line 'Before the vote'. One sentence, two "
    "at most. If the section does not say, return null for the whole field; never fill it from "
    "your own knowledge.\n"
    "- yes: what the committee's proposal means. Lead with the consequence.\n"
    "- no: one entry per counter-proposal in `no`, copying its alt_id: what that counter-proposal "
    "means.\n"
    "- in_force: the date a law change is proposed to take effect, as YYYY-MM-DD, only if the "
    "section states it for the proposal this vote is about; otherwise null. Do not also write "
    "the date into a line.\n\n"
    "The `kind` of each side is decided already and your line must agree with it:\n"
    + "".join(f"  {k}: {v}.\n" for k, v in KIND_GLOSS.items())
    + "For kind `request`, say that the Riksdag asks (or tells) the government to do the thing — "
    "NEVER that the thing is introduced, banned or changed. The page prints its own standard note "
    "that a request changes no law by itself, so do not write that sentence yourself. For kind "
    "`no_change`, say what is NOT introduced or what stays, in concrete terms, not merely "
    "'nothing changes'. The page prints the kind as a label over your line, so a line that only "
    "restates it ('the government's proposal is not adopted', 'the motions are rejected') tells "
    "the reader nothing: for a rejected bill or motion say WHAT is then not introduced, and quote "
    "the sentence that states what it would have introduced — from `section` when the "
    "counter-proposal's own text does not say it.\n"
    "Open every line with what then applies in the real world, not with the procedure: not "
    "'The motions are rejected…' or 'The Riksdag approves the proposal…' but 'No general ban "
    "is introduced…', 'Uranium may be mined…'.\n\n"
    "QUOTE EVERYTHING. Each line carries `sources`: one to three sentences copied from the "
    "input. Every statement in the line — each fact, number, date, condition, example, exception "
    "and reason — must be stated in one of them. If you cannot quote a sentence that states "
    "something, leave it out: a shorter line that is fully quoted is right, and a fuller one "
    "that is not is thrown away. A second reader checks every line against its quoted sentences "
    "and the vote's heading alone, without the report and without any knowledge of the subject. "
    "What you need not "
    "quote is only what the kind already says: that a request asks the government, that a "
    "rejected motion or bill leaves the rules as they are.\n"
    "Do not turn something proposed, planned, claimed or under inquiry into a fact: 'the "
    "government proposed 200 million' is not 'there is 200 million'. The same goes for a view: "
    "'utskottet anser att reglerna är tillräckliga' is not 'reglerna är tillräckliga' — say "
    "whose view it is ('utskottet anser att …') or leave it out. Do not widen or narrow "
    "what a sentence says.\n\n"
    "Rules:\n"
    "1. State only what the text you were given says. No downstream effects, no predictions, "
    "no evaluation, nothing from your own knowledge.\n"
    "2. Plain words. At most 40 words per line in each language. Where a technical term cannot "
    "be avoided, explain it in a few words. No document numbers, no paragraph references.\n"
    "3. Name no party and no person — the page labels the sides itself.\n"
    "4. Do not say or hint which side won.\n"
    "5. Present tense, and no word that ties the line to the reader's own day: never 'i dag', "
    "'idag', 'i nuläget', 'numera', 'today', 'currently', 'at present'. The vote may be years "
    "old when it is read. Write 'förbudet står kvar' / 'the ban stays', not 'som i dag'.\n"
    "6. `sources`: each one a whole sentence copied character for character, Swedish as written "
    "— never translated, shortened, joined or repaired — and lying inside ONE paragraph (one "
    "line of the input). Not a sentence that only introduces a list and ends in a colon. They "
    "are checked by machine as exact substrings.\n"
    "   - before: only from the background, the description of the rules in force, or the "
    "committee's own text. Never from the account of the motions (under a 'Motionerna' / "
    "'Motionen' heading, or a sentence saying what 'motionärerna' think), and never from a "
    "reservation.\n"
    "   - yes: ALWAYS at least one sentence from the box, the bill's description or the "
    "committee's position (or from `yes.wording`) — also when the vote only rejects motions: "
    "quote the box sentence that says what the Riksdag rejects, and add the motion sentence "
    "that says what was asked. A `yes` quoted from the motions alone is refused.\n"
    "   - no: at least one sentence from that alternative's own `text` or `wording`.\n"
    "7. sv and en for every line; the Swedish is the original and the English says the same, no "
    "more and no less. Use: the Riksdag, the government, the committee, counter-proposal.\n"
    "Copy votering_id. Return {\"cases\": [record, …]} with one record per unit."
)

REPAIR_NOTE = (
    "This unit is a REPAIR. `feedback` lists lines written earlier whose quoted sentences did "
    "not state everything the line said; `not_stated` is the part a second reader could not "
    "find. Rewrite those lines. Look first for a sentence that states the part, anywhere you "
    "are allowed to quote from, and add it to `sources`; leave the part out only when no "
    "sentence states it. Keep the line in plain words: do not swap an everyday word for the "
    "report's own term or abbreviation to make it match a sentence ('automatiska "
    "hastighetskameror' must not become 'ATK-kameror') — the second reader accepts plainer "
    "words than the sentence uses. Return the whole record as usual; lines not listed in "
    "`feedback` are kept as they were whatever you return for them."
)


REFUSED_NOTE = (
    "This unit was written once before and REFUSED by an automatic check, so nobody has read "
    "it. `refused` lists the reasons, each naming the line it is about (`before`, `yes`, "
    "`no[alt_id]`). Write the whole record again so that none of them applies. 'none from the "
    "committee's own text or the bill' means every sentence quoted for `yes` came from the "
    "account of the motions: quote at least one from the box, the committee's position or "
    "`yes.wording` — the box sentence saying what the Riksdag rejects will do. 'none from the "
    "counter-proposal itself' means a `no` entry quoted only the section: at least one of its "
    "sentences must come from that alternative's own `text` or `wording`. 'rests on the "
    "account of a motion' means `before` quoted the motions: quote the rule from the "
    "background or the committee's text, or return null for `before`."
)


def refused_path():
    return INTERIM / "refused.json"


def load_refused() -> dict[str, list[str]]:
    return json.loads(refused_path().read_text()) if refused_path().exists() else {}


def checks_path():
    return EFFECTS_DIR / "checks.jsonl"


def record_lines(rec: dict) -> list[tuple[str, str | None, dict]]:
    """(slot, kind, line) for every line of a stored record, in page order."""
    out: list[tuple[str, str | None, dict]] = []
    if rec.get("before"):
        out.append(("before", None, rec["before"]))
    out.append(("yes", rec["yes"]["kind"], rec["yes"]))
    out += [(f"no:{n['alt_id']}", n["kind"], n) for n in rec["no"]]
    return out


def line_key(votering_id: str, slot: str, line: dict) -> str:
    """Identity of one line *as written*: a rewritten line is a line nobody has checked."""
    body = json.dumps([line["sv"], line["en"], line["sources"]], ensure_ascii=False)
    return f"{votering_id}:{slot}:{hashlib.sha256(body.encode()).hexdigest()[:12]}"


# Which reading of a line a verdict was given under. A verdict belongs to the
# instructions it was reached by as much as to the words it was reached on:
# version 2 gave the reader the vote's heading (version 1 held some lines for
# naming the vote's subject and passed others that did the same) and stopped a
# view passing as a fact ("utskottet anser att X" read as "X"). A verdict of an
# earlier version counts as no verdict, and is replaced when the line is read again.
CHECK_VERSION = 2


def load_checks(every_version: bool = False) -> dict[str, dict]:
    """key → verdict, for the current reading of a line unless `every_version`."""
    return {r["key"]: r for r in _read_jsonl(checks_path())
            if every_version or r.get("v", 1) == CHECK_VERSION}


def line_state(rec: dict, checks: dict[str, dict]) -> dict[str, str]:
    """slot → `supported`, `unchecked`, or the reason the line is held."""
    out = {}
    for slot, _kind, line in record_lines(rec):
        c = checks.get(line_key(rec["votering_id"], slot, line))
        if c is None:
            out[slot] = "unchecked"
        elif c["verdict"] != "supported":
            out[slot] = c["verdict"]
        elif not c.get("en_same", True):
            out[slot] = "en_differs"
        else:
            out[slot] = "supported"
    return out


def publishable(rec: dict, checks: dict[str, dict]) -> bool:
    return all(v == "supported" for v in line_state(rec, checks).values())


def _pending_ids() -> list[str]:
    done = set(load_effects())
    allc = pl.read_parquet(PROCESSED_DIR / "cases.parquet").sort("datum", "votering_id")
    return [v for v in allc["votering_id"].to_list() if v not in done]


def _feedback(rec: dict, checks: dict[str, dict]) -> list[dict]:
    out = []
    for slot, _kind, line in record_lines(rec):
        c = checks.get(line_key(rec["votering_id"], slot, line))
        if c is None or (c["verdict"] == "supported" and c.get("en_same", True)):
            continue
        out.append({
            "slot": slot, "sv": line["sv"], "en": line["en"], "sources": line["sources"],
            "not_stated": c.get("added") or [],
            **({"english_differs": True} if not c.get("en_same", True) else {}),
        })
    return out


def prepare(only: list[str] | None = None, per_request: int = 5, limit: int | None = None,
            repair: bool = False, refused: bool = False) -> None:
    """Write self-contained request files, one agent each.

    `only` names the votes to (re-)issue; without it the next `limit` pending
    votes go out. `repair` instead re-issues every vote on file with a line the
    support check did not pass, and hands the writer what the check could not
    find. `refused` re-issues the votes whose last record the code checks threw
    out; whenever such a vote goes out it carries those reasons, so the same
    mistake is not simply made again. A vote whose section could not be found
    is held back and named — a line written without the section has nothing to
    be checked against.
    """
    feedback: dict[str, list[dict]] = {}
    reasons = {} if repair else {v: e for v, e in load_refused().items() if v not in load_effects()}
    if repair:
        checks = load_checks()
        for vid, rec in load_effects().items():
            if only and vid not in only:
                continue
            if fb := _feedback(rec, checks):
                feedback[vid] = fb
        ids = sorted(feedback)
    elif refused:
        ids = sorted(v for v in reasons if not only or v in only)
    else:
        ids = list(only) if only else _pending_ids()[: limit or None]
    if not ids:
        print("nothing to repair" if repair else "nothing refused is waiting" if refused
              else "nothing pending — effects complete")
        return
    packets = build_packets(ids)
    held = [p for p in packets if not p["section"]]
    packets = [p for p in packets if p["section"]]
    for p in held:
        print(f"  held back, no section: {p['bet']} p.{p['punkt']} {p['votering_id']}")
    (INTERIM / "reqs").mkdir(parents=True, exist_ok=True)
    existing = sorted((INTERIM / "reqs").glob("batch-*.json"))
    n = int(existing[-1].stem.split("-")[1]) + 1 if existing else 1
    for i in range(0, len(packets), per_request):
        units = [
            {**{k: p[k] for k in ("votering_id", "rubrik", "dok_titel", "yes", "no", "section")},
             **({"feedback": feedback[p["votering_id"]]} if repair else {}),
             **({"refused": reasons[p["votering_id"]]} if p["votering_id"] in reasons else {})}
            for p in packets[i : i + per_request]
        ]
        note = REPAIR_NOTE if repair else REFUSED_NOTE if any("refused" in u for u in units) else ""
        req = INTERIM / "reqs" / f"batch-{n:03d}-{i // per_request:04d}.json"
        req.write_text(json.dumps(
            {"instructions": INSTRUCTIONS + ("\n\n" + note if note else ""),
             "schema_example": OUTPUT_SCHEMA_HINT, "units": units},
            ensure_ascii=False, indent=1))
        print(f"  {req}  ({len(units)} votes, {sum(len(u['section']) for u in units):,} chars)")
    print(f"effects: {len(packets)} votes in {-(-len(packets) // per_request)} request file(s), prefix batch-{n:03d}-")


# ---------------------------------------------------------------------------
# validation and ingest
# ---------------------------------------------------------------------------
_PARTY_RE = re.compile(
    r"\((?:S|M|SD|C|V|KD|L|MP)\)|Socialdemokrat|Moderat(?:erna|a samlings)|Sverigedemokrat|Centerpartiet|"
    r"Vänsterpartiet|Kristdemokrat|Liberalerna|Miljöpartiet|Social Democrat|Sweden Democrat|"
    r"Centre Party|Left Party|Christian Democrat|Green Party|the Moderates|the Liberals"
)
_RESULT_RE = re.compile(
    r"\b(röstade|biföll|bifölls|antogs|avslogs|vann|was adopted|was rejected|were rejected|won the vote|voted for|voted against)\b",
    re.I,
)
# A line is read years after the vote; "today" on a 2022 page is a claim about 2026.
_NOW_RE = re.compile(
    r"\b(i dag|idag|i nuläget|numera|för närvarande|today|currently|at present|nowadays)\b", re.I)
# A sentence that reports what a motion's authors hold is their case, not the state of the law.
_MOTION_VOICE_RE = re.compile(
    r"\b[Mm]otionär(en|erna|ens|ernas)?\b|\b[Ii] (kommitté|parti|fler|följd)?motion(en|erna)?\b|\b[Ee]nligt motion")
# …unless the committee is the one stating it. "Utskottet kan i likhet med
# motionärerna konstatera att riksdagen 2009 bemyndigade regeringen …", in the
# committee's own position, is the committee establishing a fact and naming who
# else has; refused as a motion's account, two votes could get no card at all.
_COMMITTEE_STATES_RE = re.compile(r"\bi likhet med motionär\w+ konstatera|\b[Ss]om konstateras av motionär")
# Who a request is addressed to. Case-insensitive, and it has to be: the plain
# way to write one opens with the word — "Regeringen ombeds utreda …" — and a
# lowercase-only pattern refused 70 of the first 1,465 records for saying who is
# asked at the start of the sentence instead of in the middle of it.
_ASKED_RE = re.compile(r"regeringen|riksdagsstyrelsen", re.I)
_SV_MONTHS = ("januari", "februari", "mars", "april", "maj", "juni", "juli", "augusti",
              "september", "oktober", "november", "december")


def _sv_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {_SV_MONTHS[d.month - 1]} {d.year}"


def _committee_voice(source: str, zones: frozenset[str]) -> bool:
    """Whether a sentence can carry the Yes side: the committee's own text or the bill.

    The box, the formal wording and the committee's position are its voice by
    where they stand, whatever they mention — "utskottet avstyrker förslaget i
    motionen" names the motion and is still the committee speaking. Reading the
    motion-voice pattern over those too refused 3 of the first 115 records for
    quoting the committee's own rejection. Background text counts unless the
    sentence reports what a motion's authors hold.
    """
    if zones & {"box", "wording", "position"}:
        return True
    return "background" in zones and not _MOTION_VOICE_RE.search(source)


def _zones_of(source: str, lines: list[tuple[str, str]]) -> frozenset[str]:
    """Every zone with a paragraph that holds this sentence whole — empty if none does.

    All of them, not the first: a reservation repeats the motion it stands on,
    and the account of the motions comes earlier in the text. Read as "found in
    the motions", a sentence quoted from the reservation itself was refused as
    not the counter-proposal's own — twice for the same vote, the second time
    after the writer had been told to fix what was not wrong.
    """
    s = _norm(source)
    return frozenset(zone for zone, text in lines if s in _norm(text))


def _check_line(name: str, line, lines: list[tuple[str, str]],
                errors: list[str]) -> list[tuple[str, frozenset[str]]]:
    """Checks every part of one line; returns [(source, zones)] for the voice rules."""
    if not isinstance(line, dict):
        errors.append(f"{name}: missing")
        return []
    for lang in ("sv", "en"):
        txt = line.get(lang)
        if not isinstance(txt, str) or not txt.strip():
            errors.append(f"{name}.{lang}: empty")
            continue
        if len(txt) > TEXT_MAX:
            errors.append(f"{name}.{lang}: {len(txt)} characters, over {TEXT_MAX}")
        if _PARTY_RE.search(txt):
            errors.append(f"{name}.{lang}: names a party")
        # `before` is the state of things when the vote was held: "the directive
        # was adopted in 2019" is its subject, not this vote's outcome.
        if name != "before" and _RESULT_RE.search(txt):
            errors.append(f"{name}.{lang}: states a result")
        if m := _NOW_RE.search(txt):
            errors.append(f"{name}.{lang}: '{m.group(0)}' ties the line to the reader's day")
    sources = line.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES \
            or not all(isinstance(s, str) for s in sources):
        errors.append(f"{name}.sources: needs one to {MAX_SOURCES} sentences")
        return []
    if len({_norm(s) for s in sources}) != len(sources):
        errors.append(f"{name}.sources: the same sentence twice")
    found = []
    for i, src in enumerate(sources):
        s = _norm(src)
        if len(s) < 25:
            errors.append(f"{name}.sources[{i}]: too short to be a sentence")
        elif s.endswith(":"):
            errors.append(f"{name}.sources[{i}]: only introduces a list")
        elif not (zones := _zones_of(s, lines)):
            errors.append(f"{name}.sources[{i}]: not found inside one paragraph of the text the model was shown")
        else:
            found.append((s, zones))
    return found


def validate_record(rec: dict, packet: dict) -> list[str]:
    """Every reason a record cannot go on to the support check. Empty means it can.

    What code can settle is settled here: each quoted sentence stands word for
    word inside one paragraph the model was shown, and comes from a part of the
    report that can carry the line —

    * `before` never from the account of the motions or a sentence reporting
      what their authors hold: a proposer's description of the law is their case;
    * `yes` at least once from outside the motions;
    * `no` at least once from that reservation itself.

    Whether the sentences *state what the line says* is not something a
    substring test can know; that is the support check (`check_prepare`).
    """
    errors: list[str] = []
    section = section_lines(packet["section"])
    if rec.get("before") is not None:
        for src, zones in _check_line("before", rec["before"], section, errors):
            own = "position" in zones and _COMMITTEE_STATES_RE.search(src)
            if zones <= {"motions", "unknown"} or (_MOTION_VOICE_RE.search(src) and not own):
                errors.append("before.sources: rests on the account of a motion, not on the rules in force")
    yes_lines = section + [("wording", packet["yes"]["wording"])]
    yes_found = _check_line("yes", rec.get("yes"), yes_lines, errors)
    if yes_found and not any(_committee_voice(s, z) for s, z in yes_found):
        errors.append("yes.sources: none from the committee's own text or the bill")
    want = [n["alt_id"] for n in packet["no"]]
    got = [n.get("alt_id") for n in rec.get("no") or [] if isinstance(n, dict)]
    if got != want:
        errors.append(f"no: alternatives {got}, expected {want}")
    else:
        for n, alt in zip(rec["no"], packet["no"]):
            own = [("reservation", t) for t in alt["text"].split("\n") if t] + [("reservation", alt["wording"])]
            found = _check_line(f"no[{n['alt_id']}]", n, section + own, errors)
            if found and not any("reservation" in z for _s, z in found):
                errors.append(f"no[{n['alt_id']}].sources: none from the counter-proposal itself")
            if alt["kind"] == "request" and isinstance(n.get("sv"), str) and not _ASKED_RE.search(n["sv"]):
                errors.append(f"no[{n['alt_id']}]: a request that does not say who is asked")
    if packet["yes"]["kind"] == "request" and isinstance((rec.get("yes") or {}).get("sv"), str) \
            and not _ASKED_RE.search(rec["yes"]["sv"]):
        errors.append("yes: a request that does not say who is asked")
    if (iso := rec.get("in_force")) is not None:
        try:
            if _sv_date(iso) not in _norm(packet["section"]):
                errors.append(f"in_force: {iso} is not a date the section states")
        except (TypeError, ValueError):
            errors.append(f"in_force: {iso!r} is not a date")
    return errors


def _clean_line(line: dict) -> dict:
    return {"sv": line["sv"].strip(), "en": line["en"].strip(), "sources": [_norm(s) for s in line["sources"]]}


def _keep_passed(rec: dict, old: dict, state: dict[str, str]) -> dict:
    """A repair record with every line that had passed put back as it stands on file.

    Done before the record is validated, not after: a writer told that the
    other lines "are kept whatever you return for them" returns them empty, and
    a record judged whole was then refused for lines nobody asked it to write.
    """
    line = lambda x: {k: x[k] for k in ("sv", "en", "sources")}  # noqa: E731
    given = {n.get("alt_id"): n for n in rec.get("no") or [] if isinstance(n, dict)}
    yes_kept = state["yes"] == "supported"
    return {
        **rec,
        "before": (line(old["before"]) if old.get("before") else None)
        if state.get("before", "supported") == "supported" else rec.get("before"),
        "yes": line(old["yes"]) if yes_kept else rec.get("yes"),
        "no": [{"alt_id": o["alt_id"], **line(o)} if state[f"no:{o['alt_id']}"] == "supported"
               else given.get(o["alt_id"], {"alt_id": o["alt_id"]}) for o in old["no"]],
        "in_force": old.get("in_force") if yes_kept else rec.get("in_force"),
    }


def _unmark(rec: dict) -> dict:
    """The record with our own box marker taken off the front of a quoted sentence.

    `render_section` opens the box line with "[Utskottets förslag i korthet] "
    so the writer can tell it from the body. It is a label of ours, not a word
    of the report, and a writer who copies the line "character for character"
    copies the label too: 17 of the first 1,465 records were refused for a
    sentence that was verbatim after it. Only that exact prefix is removed —
    nothing else about a quoted sentence is repaired, here or anywhere.
    """
    mark = f"[{BOX}] "

    def line(ln):
        if not isinstance(ln, dict) or not isinstance(ln.get("sources"), list):
            return ln
        return {**ln, "sources": [x[len(mark):] if isinstance(x, str) and x.startswith(mark) else x
                                  for x in ln["sources"]]}

    return {**rec, "before": line(rec.get("before")), "yes": line(rec.get("yes")),
            "no": [line(n) for n in rec["no"]] if isinstance(rec.get("no"), list) else rec.get("no")}


def _records_in(f) -> list[dict]:
    """The records of one output file — none, and a line saying so, if it is not one.

    An output directory also collects what the agents leave behind: a writer
    that builds its answer record by record saves each one as its own JSON
    file. Read as `{"cases": […]}` such a file handed its *keys* on as records,
    and one of them stopped the ingest of 755 others.
    """
    try:
        data = json.loads(f.read_text())
    except (ValueError, UnicodeDecodeError):
        print(f"  skipped {f.name}: not JSON")
        return []
    rows = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        print(f"  skipped {f.name}: not a file of records")
        return []
    good = [_unmark(r) for r in rows if isinstance(r, dict) and isinstance(r.get("votering_id"), str)]
    if len(good) != len(rows):
        print(f"  {f.name}: {len(rows) - len(good)} entr(ies) that are not records, left out")
    return good


def ingest(input_dir: str, model: str, replace: bool = False, repair: bool = False) -> None:
    """Validate agent output against freshly rebuilt packets, and store what passes.

    The packet is rebuilt here rather than read back from the request file: it is
    a pure function of the vote and the report, and a request file is something an
    agent had write access to. With `repair`, only the lines the support check
    did not pass are taken from the new output; a line that passed stays as it
    was, so a repair cannot unsettle what was already checked.
    """
    from pathlib import Path

    recs: list[dict] = []
    for f in sorted(Path(input_dir).glob("*.json")):
        recs.extend(_records_in(f))
    if not recs:
        raise SystemExit(f"effects-ingest: no records under {input_dir}")
    packets = {p["votering_id"]: p for p in build_packets([r["votering_id"] for r in recs])}
    have = load_effects()
    checks = load_checks() if repair else {}
    kept, refused = [], 0
    reasons = load_refused()
    for rec in recs:
        vid = rec["votering_id"]
        if vid in have and not (replace or repair):
            continue
        packet = packets[vid]
        if repair and vid in have:
            rec = _keep_passed(rec, have[vid], line_state(have[vid], checks))
        if errors := validate_record(rec, packet):
            refused += 1
            if vid not in have:
                reasons[vid] = errors
            print(f"  REFUSED {packet['bet']} p.{packet['punkt']} {vid}")
            for e in errors:
                print(f"     {e}")
            continue
        new = {
            "votering_id": vid,
            "before": _clean_line(rec["before"]) if rec.get("before") else None,
            "yes": {"kind": packet["yes"]["kind"], **_clean_line(rec["yes"])},
            "no": [{"alt_id": n["alt_id"], "kind": alt["kind"], **_clean_line(n)}
                   for n, alt in zip(rec["no"], packet["no"])],
            "in_force": rec.get("in_force"),
            "section_by": packet["section_by"],
            "model": model,
        }
        if repair and vid in have:
            old, state = have[vid], line_state(have[vid], checks)
            if state.get("before", "supported") == "supported":
                new["before"] = old.get("before")
            if state["yes"] == "supported":
                new["yes"] = old["yes"]
            new["no"] = [o if state[f"no:{o['alt_id']}"] == "supported" else n
                         for o, n in zip(old["no"], new["no"])]
            new["in_force"] = old.get("in_force") if new["yes"] is old["yes"] else new["in_force"]
        kept.append(new)
    EFFECTS_DIR.mkdir(parents=True, exist_ok=True)
    fresh = {r["votering_id"]: r for r in kept}
    merged = {**have, **fresh} if (replace or repair) else {**fresh, **have}
    with cases_path().open("w", encoding="utf-8") as fh:
        for vid in sorted(merged):
            fh.write(json.dumps(merged[vid], ensure_ascii=False) + "\n")
    INTERIM.mkdir(parents=True, exist_ok=True)
    refused_path().write_text(json.dumps(
        {v: e for v, e in sorted(reasons.items()) if v not in merged}, ensure_ascii=False, indent=1))
    print(f"effects-ingest: {len(kept)} kept, {refused} refused, {len(merged)} on file")


def revalidate(withdraw: bool = False) -> dict[str, list[str]]:
    """Every stored record against the code checks as they stand today.

    A record is validated once, when it is ingested, by the reading of the
    report that held that hour. The reading was corrected several times during
    the first full run — a heading set in body style, a paragraph set in a
    heading style, a box that ran on into the motions — and a correction that
    stops refusing good records can also turn up a stored one that only the
    fault let through: one record quoted "Motionerna Lawen Redar m.fl. (S) vill
    …", a heading glued to the paragraph under it by our own joining.

    With `withdraw` such a record leaves the store and joins the refused list
    with its reasons, so the next `prepare` sends it back to the writer.
    """
    recs = load_effects()
    packets = {p["votering_id"]: p for p in build_packets(sorted(recs))}
    bad = {vid: errs for vid in sorted(recs) if (errs := validate_record(recs[vid], packets[vid]))}
    for vid, errs in bad.items():
        print(f"  {vid}")
        for e in errs:
            print(f"     {e}")
    if withdraw and bad:
        with cases_path().open("w", encoding="utf-8") as fh:
            for vid in sorted(recs):
                if vid not in bad:
                    fh.write(json.dumps(recs[vid], ensure_ascii=False) + "\n")
        INTERIM.mkdir(parents=True, exist_ok=True)
        refused_path().write_text(json.dumps({**load_refused(), **bad}, ensure_ascii=False, indent=1))
    print(f"effects-revalidate: {len(recs)} records, {len(bad)} no longer pass the code checks"
          + (", withdrawn for re-issue" if withdraw and bad else ""))
    return bad


# ---------------------------------------------------------------------------
# the support check — do the quoted sentences state what the line says?
# ---------------------------------------------------------------------------
# What the kind of a decision already says, and a line therefore need not quote.
FRAMES = {
    "before": "The line describes the rule or the state of things before the vote. Everything in it must be stated.",
    "law": "Given: the proposal becomes law. Check what the law is said to do.",
    "amend": "Given: the proposal passes with a change. Check what is said about the proposal and about the change.",
    "reject_bill": "Given: the government's proposal is turned down, so what it would have introduced does not "
                   "happen and the rules in force stay. Check WHAT is said not to happen or to stay.",
    "proceeds": "Given: the government's bill goes ahead. Check what the bill is said to do.",
    "budget": "Given: a budget decision is taken. Check the amounts and what is said to be funded or changed.",
    "budget_alt": "Given: a different budget is adopted instead. Check what is said to differ.",
    "request": "Given: the Riksdag asks (or tells) the government to do something. Check WHAT the government is asked to do.",
    "approval": "Given: the Riksdag gives its approval. Check what is said to be approved, and on what terms.",
    "eu_opinion": "Given: the Riksdag sends a reasoned opinion to the EU institutions. Check what it is said to object to.",
    "noted": "Given: a report is filed without further action. Check anything else the line says.",
    "no_change": "Given: motions are rejected, so what they ask for does not happen and things stay as they are. "
                 "Check WHAT is said not to happen or to stay.",
    "other": "Nothing is given. Everything in the line must be stated.",
}

CHECK_INSTRUCTIONS = (
    "Each item is one line that a website shows about a vote in the Swedish Riksdag, together "
    "with the sentences from the committee report that the line is said to rest on. You see "
    "nothing else of the report or the vote. Decide whether the quoted sentences STATE "
    "everything the line states. Use nothing you know about the subject — if a detail is true "
    "but no quoted sentence states it, it is not stated.\n\n"
    "Two things are given and need not be found in the sentences. Everything else must be.\n"
    "- `frame`: what the kind of decision already says.\n"
    "- `subject`: what the vote is headed, and the title of the report it belongs to. The line "
    "may NAME this subject where a quoted sentence only points at it ('detta', 'förslaget', "
    "'motionen', 'frågan'). Only the name is given: whatever the line says ABOUT the subject "
    "must be stated by a sentence, and a detail that appears in `subject` alone is not "
    "stated.\n\n"
    "A line MAY: shorten, simplify, use plainer words, drop details, explain a technical term in "
    "a few words, and say that the rules in force stay when the frame says so.\n"
    "A line MAY NOT: add a detail, example, number, date, condition, exception, reason or "
    "consequence that no sentence states; turn something proposed, planned, claimed or under "
    "inquiry into a fact; state as a fact what a sentence gives as somebody's view — 'utskottet "
    "anser att reglerna är tillräckliga' states that the committee considers them sufficient, "
    "not that they are, so a line saying 'the rules are sufficient' adds; widen or narrow what "
    "a sentence says; rest on a sentence that only introduces a list.\n\n"
    "For each item, in this order:\n"
    "1. `claims`: split `line_sv` into its separate statements — most lines make two or more; "
    "for each give `claim` (the words of the line) and `stated` (true only if a quoted sentence "
    "states it, or the frame gives it).\n"
    "2. `added`: the words of the line that no sentence states — empty if none.\n"
    "3. `verdict`: `supported` if every claim is stated; `adds` if the main content is stated "
    "but something is added; `not_supported` if the main content of the line is not in the "
    "sentences.\n"
    "4. `en_same`: true if `line_en` says the same as `line_sv`, no more and no less.\n"
    "Be strict. A line that reads as plausible is not thereby supported. A few items are "
    "planted: a real line paired with sentences from a different report, which therefore do "
    "not state it. They show that every item was read, and a file that passes one is thrown "
    "away whole. So is a file whose entries were filled in by a loop instead of written out "
    "one by one: no line split into its statements is how that shows. "
    "Return {\"items\": [{\"id\": …, \"claims\": […], \"added\": […], \"verdict\": …, \"en_same\": …}, …]} "
    "with one entry per item, ids copied."
)

VERDICTS = ("supported", "adds", "not_supported")
# A file of at least this many lines in which this share came back unsplit was
# not judged line by line. Measured, not a round number: 65% is the most an
# honest file has shown, 100% is what both scripted ones did.
UNSPLIT = (20, 0.9)


def _votes(votering_ids: list[str]) -> dict[str, tuple[str, str]]:
    """votering_id → (what the vote is headed with the title of its report, the report's id).

    The first is all the checker is told of the vote; the second is how a
    planted line is given sentences that cannot be its own.
    """
    if not votering_ids:
        return {}
    cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet",
                            columns=["votering_id", "rubrik", "dok_titel", "dok_id"])
    rows = {r["votering_id"]: r for r in cases.filter(pl.col("votering_id").is_in(votering_ids)).to_dicts()}
    if missing := [v for v in votering_ids if v not in rows]:
        raise ValueError(f"{len(missing)} votering_id(s) not in cases.parquet: {missing[:5]}")
    out = {}
    for vid, r in rows.items():
        rubrik, titel = _norm(r.get("rubrik")), _norm(r.get("dok_titel"))
        subject = rubrik if not titel or titel.casefold() == rubrik.casefold() else f"{rubrik} — {titel}"
        out[vid] = (subject, r["dok_id"])
    return out


def canaries_path():
    return INTERIM / "check" / "canaries.json"


def load_canaries() -> dict[str, list[str]]:
    return json.loads(canaries_path().read_text()) if canaries_path().exists() else {}


def _long_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{6,}", text.casefold())}


def _planted(name: str, taken: set[str], pool: list[dict], n: int) -> list[dict]:
    """`n` lines that cannot be supported: a real line with another report's sentences.

    The first time this pass ran as a workflow, one checker in ten wrote a
    script stamping all sixty of its items `supported` and reported sixty
    judged. Nothing in a verdict file tells a read line from an unread one —
    most lines do pass — so every request file now carries a few items whose
    right answer is known: the line is one vote's, the quoted sentences come
    from a different report, and no reading of them states it. A file that
    passes one was not read and is refused whole (`check_ingest`).

    Chosen by hash of the file's name, so a request can be rebuilt; `before`
    lines first, because nothing about them is given by a frame. The item is
    shaped and keyed exactly like the real ones around it.
    """
    def order(salt: str, rows: list[dict]) -> list[dict]:
        return sorted(rows, key=lambda r: hashlib.sha256(f"{name}:{salt}:{r['key']}".encode()).hexdigest())

    out: list[dict] = []
    # a line the file does not already carry, where there is one: the same line
    # twice, once with its own sentences, invites comparing the two
    lines = [r for r in pool if r["key"] not in taken] or pool
    for k in range(n):
        ranked = order(f"line{k}", lines)
        ranked = [r for r in ranked if r["slot"] == "before"] + [r for r in ranked if r["slot"] != "before"]
        for a in ranked:
            # Another report is not enough: two reports on defence both speak of
            # nuclear weapons, and sentences from one half-state a line about the
            # other. So the sentences must also share no long word with the line.
            words = _long_words(a["line"]["sv"])
            b = next((r for r in order(f"src{k}", pool)
                      if r["report"] != a["report"] and r["subject"] != a["subject"]
                      and not words & _long_words(" ".join(r["line"]["sources"]))), None)
            if b is None or any(c["line_sv"] == a["line"]["sv"] for c in out):
                continue
            fake = {"sv": a["line"]["sv"], "en": a["line"]["en"], "sources": b["line"]["sources"]}
            out.append({
                "id": line_key(a["vid"], a["slot"], fake),
                "frame": FRAMES["before" if a["slot"] == "before" else a["kind"]],
                "subject": a["subject"],
                "line_sv": fake["sv"], "line_en": fake["en"], "sources": fake["sources"],
            })
            break
    return out


def check_prepare(per_request: int = 60) -> None:
    """Request files for every line on file that has not been checked as written.

    Each file also carries planted lines (`_planted`): two where it holds twenty
    lines or more, one below that, none when every line on file is from one
    report. Which ids were planted is written beside the requests, and
    `check_ingest` reads it from there.
    """
    checks = load_checks()
    recs = load_effects()
    votes = _votes(list(recs))
    items, pool = [], []
    for vid, rec in sorted(recs.items()):
        subject, report = votes[vid]
        for slot, kind, line in record_lines(rec):
            key = line_key(vid, slot, line)
            pool.append({"key": key, "vid": vid, "slot": slot, "kind": kind, "line": line,
                         "subject": subject, "report": report})
            if key in checks:
                continue
            items.append({
                "id": key,
                "frame": FRAMES["before" if slot == "before" else kind],
                "subject": subject,
                "line_sv": line["sv"], "line_en": line["en"], "sources": line["sources"],
            })
    if not items:
        print("effects-check: every line on file is checked")
        return
    out = INTERIM / "check"
    out.mkdir(parents=True, exist_ok=True)
    existing = sorted(out.glob("batch-*.json"))
    n = int(existing[-1].stem.split("-")[1]) + 1 if existing else 1
    canaries = load_canaries()
    planted_total = 0
    for i in range(0, len(items), per_request):
        req = out / f"batch-{n:03d}-{i // per_request:04d}.json"
        chunk = list(items[i : i + per_request])
        planted = _planted(req.name, {c["id"] for c in chunk}, pool, 2 if len(chunk) >= 20 else 1)
        for c in planted:
            at = int(hashlib.sha256(f"{req.name}:{c['id']}".encode()).hexdigest(), 16) % (len(chunk) + 1)
            chunk.insert(at, c)
        canaries[req.name] = [c["id"] for c in planted]
        planted_total += len(planted)
        req.write_text(json.dumps({"instructions": CHECK_INSTRUCTIONS, "items": chunk}, ensure_ascii=False, indent=1))
        print(f"  {req}  ({len(chunk) - len(planted)} lines, {len(planted)} planted)")
    canaries_path().write_text(json.dumps(canaries, ensure_ascii=False, indent=1))
    print(f"effects-check: {len(items)} lines in {-(-len(items) // per_request)} request file(s), "
          f"{planted_total} planted, prefix batch-{n:03d}-")


def _lines_on_file() -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    """key → (vote, slot) and key → the line's Swedish, for every line on file as written."""
    current, wording = {}, {}
    for vid, rec in load_effects().items():
        for slot, _k, line in record_lines(rec):
            current[line_key(vid, slot, line)] = (vid, slot)
            wording[line_key(vid, slot, line)] = _norm(line["sv"])
    return current, wording


def _read_verdicts(f, planted: list[str] | None, wording: dict[str, str], unguarded: bool) -> tuple[list[dict], str]:
    """One verdict file: its entries for real lines, or none and why it is refused.

    A verdict file is taken whole or not at all. It is refused when it passed a
    planted line, when it does not answer one, and — unless `unguarded` — when
    there is no record of what was planted in it, since a file nobody can test
    proves nothing about having been read.

    It is also refused when it shows no work. The second checker to cut the
    corner read its file, found both planted lines, and then filled in the other
    fifty-seven with a loop: one claim each, the whole line, `stated: true`.
    Planted lines cannot catch that, but the shape can — in the files judged
    line by line, between none and two thirds of the lines came back as a
    single claim; in both scripted ones, all of them (`UNSPLIT`).
    """
    try:
        data = json.loads(f.read_text())
    except (ValueError, UnicodeDecodeError):
        return [], "not JSON"
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [], "not a file of verdicts"
    items = [it for it in rows if isinstance(it, dict)]
    if planted is None and not unguarded:
        return [], "no record of the lines planted in it, so nothing shows it was read"
    got = {it.get("id"): it for it in items}
    passed = [k for k in planted or [] if k not in got or got[k].get("verdict") not in ("adds", "not_supported")]
    if passed:
        return [], f"passed or skipped {len(passed)} of {len(planted)} planted line(s)"
    judged = [it for it in items if it.get("id") in wording]
    whole = [it for it in judged
             if isinstance(it.get("claims"), list) and len(it["claims"]) == 1
             and isinstance(it["claims"][0], dict)
             and _norm(str(it["claims"][0].get("claim") or "")) == wording[it["id"]]]
    if len(judged) >= UNSPLIT[0] and len(whole) >= UNSPLIT[1] * len(judged):
        return [], (f"{len(whole)} of {len(judged)} lines came back as one claim, the line itself — "
                    f"filled in by a loop, not judged line by line")
    return [it for it in items if it.get("id") not in (planted or [])], ""


def _verdict(it: dict) -> tuple[str, list[str], bool] | None:
    """(verdict, what was added, English says the same) — None when the entry shows no work.

    The line has to come back split into claims, each marked stated or not.
    `supported` beside a claim marked not stated is held as `adds`, like
    `supported` beside a non-empty `added`.
    """
    claims = it.get("claims")
    if it.get("verdict") not in VERDICTS or not isinstance(it.get("en_same"), bool) \
            or not isinstance(claims, list) or not claims \
            or not all(isinstance(c, dict) and isinstance(c.get("stated"), bool) for c in claims):
        return None
    added = [a for a in it.get("added") or [] if isinstance(a, str) and a.strip()]
    added += [c.get("claim") for c in claims
              if not c["stated"] and isinstance(c.get("claim"), str) and c["claim"] not in added]
    return ("adds" if it["verdict"] == "supported" and added else it["verdict"]), added, it["en_same"]


def check_ingest(input_dir: str, model: str, unguarded: bool = False) -> None:
    """Store verdicts for lines that are still on file exactly as they were judged.

    A file `_read_verdicts` refuses stores nothing: its lines stay unchecked and
    the next `check_prepare` issues them again.
    """
    from pathlib import Path

    current, wording = _lines_on_file()
    checks = load_checks(every_version=True)
    canaries = load_canaries()
    taken = stale = bad = refused = 0
    for f in sorted(Path(input_dir).glob("*.json")):
        items, why = _read_verdicts(f, canaries.get(f.name), wording, unguarded)
        if why:
            refused += 1
            print(f"  REFUSED {f.name}: {why} — none of its verdicts is stored")
            continue
        for it in items:
            key = it.get("id")
            if key not in current:
                stale += 1
                continue
            if (v := _verdict(it)) is None:
                bad += 1
                print(f"  malformed verdict for {key}")
                continue
            vid, slot = current[key]
            checks[key] = {"key": key, "votering_id": vid, "slot": slot, "verdict": v[0],
                           "added": v[1], "en_same": v[2], "model": model, "v": CHECK_VERSION}
            taken += 1
    EFFECTS_DIR.mkdir(parents=True, exist_ok=True)
    with checks_path().open("w", encoding="utf-8") as fh:
        for key in sorted(checks):
            fh.write(json.dumps(checks[key], ensure_ascii=False) + "\n")
    print(f"effects-check-ingest: {taken} verdicts stored, {stale} for lines no longer on file, "
          f"{bad} malformed, {refused} file(s) refused")


# ---------------------------------------------------------------------------
# the audit — a second, independent reading of lines that passed
# ---------------------------------------------------------------------------
def audit_prepare(sample: int = 300, per_request: int = 20, name: str = "audit-1") -> None:
    """Request files for a second reading of a sample of the lines that passed.

    The support check is one reader per line. Planted lines show a file was
    read and the claim split shows it was read line by line; neither says how
    often a careful reader lets a real addition through. This does: a fresh
    reader, the same instructions, a third of the lines per file, on lines
    drawn by hash of `name` — and `audit_report` counts how often it disagrees.

    `audit_report` stores nothing unless asked to. Asked (`apply`), it holds
    every line the second reader held — a hold overrules a pass, never the
    other way round, so a second reading can only take lines off the site.
    """
    checks, recs = load_checks(), load_effects()
    votes = _votes(list(recs))
    pool = []
    for vid, rec in sorted(recs.items()):
        subject, report = votes[vid]
        for slot, kind, line in record_lines(rec):
            pool.append({"key": line_key(vid, slot, line), "vid": vid, "slot": slot, "kind": kind, "line": line,
                         "subject": subject, "report": report})
    passed = [r for r in pool if (c := checks.get(r["key"])) and c["verdict"] == "supported" and c.get("en_same", True)]
    chosen = sorted(passed, key=lambda r: hashlib.sha256(f"{name}:{r['key']}".encode()).hexdigest())[:sample]
    if not chosen:
        print("effects-audit: no line on file has passed the support check")
        return
    out = INTERIM / "audit"
    out.mkdir(parents=True, exist_ok=True)
    canaries = load_canaries()
    for i in range(0, len(chosen), per_request):
        req = out / f"{name}-{i // per_request:04d}.json"
        chunk = [{"id": r["key"], "frame": FRAMES["before" if r["slot"] == "before" else r["kind"]],
                  "subject": r["subject"], "line_sv": r["line"]["sv"], "line_en": r["line"]["en"],
                  "sources": r["line"]["sources"]} for r in chosen[i : i + per_request]]
        planted = _planted(req.name, {c["id"] for c in chunk}, pool, 1)
        for c in planted:
            chunk.insert(int(hashlib.sha256(f"{req.name}:{c['id']}".encode()).hexdigest(), 16) % (len(chunk) + 1), c)
        canaries[req.name] = [c["id"] for c in planted]
        req.write_text(json.dumps({"instructions": CHECK_INSTRUCTIONS, "items": chunk}, ensure_ascii=False, indent=1))
    (INTERIM / "check").mkdir(parents=True, exist_ok=True)
    canaries_path().write_text(json.dumps(canaries, ensure_ascii=False, indent=1))
    print(f"effects-audit: {len(chosen)} of {len(passed)} passed lines in "
          f"{-(-len(chosen) // per_request)} request file(s), prefix {name}-, under {out}")


def audit_report(input_dir: str, apply: bool = False, model: str = "") -> dict:
    """How often a second reader disagrees with a line the first one passed.

    The first audit read 300 of 4,679 passed lines again and held 13 (4.3%).
    Read one by one, none invented anything: four name a thing the quoted
    sentence only points at (a theatre, a convention, an authority, a law), two
    carry a detail from the surrounding text, two shift the strength of what is
    said ("skulle kunna ha ansvar" told as "med ansvar"), two have English that
    drops a word, three are arguable. That is the size and the kind of what one
    reader lets through.

    With `apply`, each held line gets the second reader's verdict, and so goes
    back to the writer with the next `prepare(repair=True)`.
    """
    from pathlib import Path

    current, wording = _lines_on_file()
    canaries = load_canaries()
    recs = load_effects()
    read = agree = refused = 0
    differs: list[dict] = []
    for f in sorted(Path(input_dir).glob("*.json")):
        items, why = _read_verdicts(f, canaries.get(f.name), wording, unguarded=False)
        if why:
            refused += 1
            print(f"  REFUSED {f.name}: {why}")
            continue
        for it in items:
            key = it.get("id")
            if key not in current or (v := _verdict(it)) is None:
                continue
            read += 1
            if v[0] == "supported" and v[2]:
                agree += 1
                continue
            vid, slot = current[key]
            line = next(ln for s, _k, ln in record_lines(recs[vid]) if s == slot)
            differs.append({"key": key, "verdict": v[0] if v[0] != "supported" else "en_differs",
                            "added": v[1], "sv": line["sv"], "sources": line["sources"],
                            "check": {"key": key, "votering_id": vid, "slot": slot, "verdict": v[0], "added": v[1],
                                      "en_same": v[2], "model": model, "v": CHECK_VERSION, "second_reading": True}})
    print(f"effects-audit: {read} lines read a second time, {agree} passed again, {len(differs)} held"
          + (f" ({len(differs) / read:.1%})" if read else "") + f", {refused} file(s) refused")
    for d in differs:
        print(f"  {d['verdict']:<13} {d['key']}")
        print(f"     line:  {d['sv']}")
        print(f"     added: {'; '.join(d['added']) or '—'}")
    if apply and differs:
        checks = load_checks(every_version=True)
        checks.update({d["key"]: d["check"] for d in differs})
        with checks_path().open("w", encoding="utf-8") as fh:
            for key in sorted(checks):
                fh.write(json.dumps(checks[key], ensure_ascii=False) + "\n")
        print(f"effects-audit: {len(differs)} line(s) now held on the second reading")
    return {"read": read, "agree": agree, "differs": differs, "refused": refused}


def status() -> None:
    from collections import Counter

    total = pl.read_parquet(PROCESSED_DIR / "cases.parquet").height
    recs, checks = load_effects(), load_checks()
    lines = Counter(v for rec in recs.values() for v in line_state(rec, checks).values())
    ready = sum(publishable(rec, checks) for rec in recs.values())
    print(f"effects: {len(recs)}/{total} votes written, {ready} publishable, {len(recs) - ready} held")
    print("  lines: " + ", ".join(f"{n} {k}" for k, n in sorted(lines.items())))
    for vid, rec in sorted(recs.items()):
        held = {s: v for s, v in line_state(rec, checks).items() if v != "supported"}
        if held:
            print(f"  held {vid}: " + ", ".join(f"{s} {v}" for s, v in held.items()))


# ---------------------------------------------------------------------------
# the link from a quoted sentence to its place in the Riksdag's own report
# ---------------------------------------------------------------------------
# A character the published page carries and the clean sentence does not: a soft
# hyphen, a zero-width mark, or any space that is not a plain one.
_UNSAFE = re.compile("[­​-‏⁠﻿]|[^\\S ]")
_BLOCK_TAG = re.compile(
    r"</?(p|h[1-6]|div|table|thead|tbody|tr|td|th|li|ul|ol|dl|dt|dd|body|html|head|section|blockquote|pre|hr)\b[^>]*>",
    re.I)


def page_text(fulltext: str) -> str:
    """The report as a browser reads it for a text fragment: one block per line.

    Inside a block this is `paragraphs()`' `raw` — tags gone without a space,
    soft hyphens and no-break spaces left in. It also keeps what `paragraphs()`
    skips (a table cell with no paragraph in it), because an earlier occurrence
    of a phrase anywhere on the page is where the browser would stop.
    """
    doc = re.sub(r"<(style|script)\b.*?</\1>", "", html.unescape(fulltext), flags=re.S | re.I)
    doc = re.sub(r"<br\s*/?>", " ", doc, flags=re.I)
    doc = _BLOCK_TAG.sub("\n", doc)
    doc = html.unescape(re.sub(r"<[^>]+>", "", doc))
    return "\n".join(re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in doc.split("\n"))


def _raw_span(raw: str, sentence: str) -> str | None:
    """The stretch of a published paragraph that reads as `sentence` once cleaned."""
    chars, at = [], []
    for k, ch in enumerate(raw):
        if ch == "­":
            continue
        ch = " " if ch.isspace() else ch
        if ch == " " and (not chars or chars[-1] == " "):
            continue
        chars.append(ch)
        at.append(k)
    i = "".join(chars).find(sentence)
    return raw[at[i] : at[i + len(sentence) - 1] + 1] if i >= 0 and sentence else None


def _first(phrase: str, page: str, start: int = 0) -> int:
    """Where a browser first finds `phrase` from `start` on: whole words only."""
    m = re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)").search(page, start)
    return m.start() if m else -1


def fragment_for(source: str, paras: list[dict], page: str | None = None) -> list[str] | None:
    """The words to open the report at this sentence — `[start]`, `[start, end]`, or None.

    A text fragment (`#:~:text=start,end`) is matched against the page's own
    characters, first occurrence first. Two things follow, and the first cut got
    one of them:

    * A word the page breaks with a soft hyphen or joins with a no-break space
      cannot be searched for as the clean sentence spells it. So the words are
      taken from the published paragraph, and only stretches free of such
      characters are used — the first clean run of words in the sentence and the
      last, wherever they fall. The first cut tried one fixed place (the first
      five words and the last four) and gave up when a soft hyphen stood there:
      one quoted sentence in ten went out with no link.
    * The browser stops at the FIRST place the opening words occur. "Utskottet
      föreslår att riksdagen antar" opens a sentence in the summary, in the box
      and in the position; a link built from the third opens the report at the
      first, with everything between marked. So an opening is used only if its
      first occurrence on the page is in this sentence, and a close only if its
      first occurrence after that is this sentence's. The first cut did not look.

    None when no such words exist; the quote is then shown without a link, which
    is better than a link to the wrong place.
    """
    s = _norm(source)
    raw = next((r for p in paras if s in p["text"] and (r := _raw_span(p["raw"], s))), None)
    if raw is None:
        return None
    page = "\n".join(p["raw"] for p in paras) if page is None or raw not in page else page
    here = page.find(raw)
    words = raw.split(" ")
    clean = [not _UNSAFE.search(w) for w in words]
    offset = lambda k: len(" ".join(words[:k])) + (1 if k else 0)  # noqa: E731

    if len(words) <= 8 and all(clean) and _first(raw, page) == here:
        return [raw]
    # Any place in the sentence will do for the opening, the earliest first: two
    # sentences of a report often share their first dozen words ("Utskottet
    # föreslår att riksdagen antar regeringens förslag till lag om ändring i …").
    for a in range(len(words)):
        for n in (5, 4, 3):
            if a + n > len(words) or not all(clean[a : a + n]):
                continue
            start = " ".join(words[a : a + n])
            if _first(start, page) != here + offset(a):
                continue
            after = here + offset(a) + len(start)
            for b in range(len(words), max(len(words) - 8, a + n), -1):
                for m in (4, 3, 2):
                    if b - m < a + n or not all(clean[b - m : b]):
                        continue
                    end = " ".join(words[b - m : b])
                    if _first(end, page, after) == here + offset(b - m):
                        return [start, end]
    return None


def export_effects() -> tuple[int, int]:
    """Write `index/effects.json` for the site — one vote per line.

    Only votes whose every line passed the support check as written. A vote
    with one line still unchecked or held is left out whole: the page then
    reads as it did before the layer existed, which is better than a card with
    a hole in it or a line nobody has checked.

    Each quoted sentence is exported with `frag`, the words its link is built
    from (`fragment_for`). That needs the report on disk; where it is absent the
    sentence is exported unlinked, never fetched.
    """
    recs, checks = load_effects(), load_checks()
    out = SITE_DATA_DIR / "index" / "effects.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    ready = [vid for vid in sorted(recs) if publishable(recs[vid], checks)]
    dok = {}
    if ready:
        cases = pl.read_parquet(PROCESSED_DIR / "cases.parquet", columns=["votering_id", "dok_id"])
        dok = dict(cases.filter(pl.col("votering_id").is_in(ready)).iter_rows())
    parsed: dict[str, tuple[list[dict], str]] = {}

    def report_of(vid: str) -> tuple[list[dict], str]:
        d = dok.get(vid)
        if d not in parsed:
            path = FETCH_CACHE / f"{d}.text"
            text = path.read_text() if d and path.exists() else ""
            parsed[d] = (paragraphs(text), page_text(text))
        return parsed[d]

    def line(vid: str, ln: dict | None) -> dict | None:
        if ln is None:
            return None
        return {**ln, "sources": [{"text": s, "frag": fragment_for(s, *report_of(vid))} for s in ln["sources"]]}

    rows = []
    for vid in ready:
        r = recs[vid]
        row = {"before": line(vid, r.get("before")), "yes": line(vid, r["yes"]),
               "no": [line(vid, n) for n in r["no"]], "in_force": r.get("in_force")}
        rows.append(f" {json.dumps(vid)}: {json.dumps(row, ensure_ascii=False)}")
    out.write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8")
    return len(ready), len(recs) - len(ready)

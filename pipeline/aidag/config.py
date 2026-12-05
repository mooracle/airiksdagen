"""Central configuration: paths, constants, party metadata, model settings."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
INTERIM_DIR = DATA_DIR / "interim"
CORPUS_DIR = DATA_DIR / "corpus"
# Source PDFs for the party documents, cached beside the text extracted from them.
# COMMITTED (~24 MB), on the same reasoning as the .txt files and the already-committed
# tidoavtalet-2022.pdf: the 15 programme URLs point at live party sites that have
# each replaced these editions at least once, so an uncached document is one site
# redesign away from unreproducible. Extraction reads this cache when it is present,
# which is what lets the corpus be rebuilt offline and byte-for-byte.
PDF_DIR = CORPUS_DIR / "pdf"
# The corpus text as it stood before structured extraction replaced it. Serves
# every prompt version below p6 (see corpus._text): full-v2's p4 decisions and
# full-v3's p5 decisions were generated from these exact bytes and their
# citations verify against them, so re-extraction must not move them. Holds all
# 40 documents, not only the 23 that change — an unconditional rule cannot be
# wrong about which file was touched, and a conditional fallback can.
FROZEN_DIR = CORPUS_DIR / "frozen"
# Structured extraction output, one file per slug:
#   {slug, source, pages, dropped, blocks: [{id, role, page, size, bold, text}]}
# `source` is 'pdf' except valmanifest-2022-c ('text' — its PDF has no text layer);
# `dropped` is the running-header audit trail. The .txt beside it is DERIVED from
# `blocks`, so text and structure cannot drift.
BLOCKS_DIR = CORPUS_DIR / "blocks"
KB_DIR = DATA_DIR / "kb" / "snapshots"
RESULTS_DIR = DATA_DIR / "results"
SITE_DATA_DIR = REPO_ROOT / "site" / "src" / "data"

# Riksmöten covered by the 2022–2026 electoral period.
RIKSMOTEN = ["2022/23", "2023/24", "2024/25", "2025/26"]

# Bulk vote dumps, one per riksmöte. Källa: Sveriges riksdag.
VOTERING_ZIP_URL = "https://data.riksdagen.se/dataset/votering/votering-{rm}.json.zip"
DOKUMENTSTATUS_URL = "https://data.riksdagen.se/dokumentstatus/{dok_id}.json"

# SND (Swedish National Data Service, Univ. of Gothenburg) Vivill archive, which
# holds the valmanifest of every election for all eight parties under a Public
# Domain Mark. `{year}` is the election year — the term registry's
# `manifesto_year` — so a second term is an argument here and not a second URL.
# Two RENDITIONS of the same document, not two documents: /txt is what the p4-p6
# corpus was built from and what the committed citations verify against, /pdf
# carries the font metrics and column geometry that structured extraction needs.
# Swapping one for the other is a source change and is guarded where it happens,
# never done implicitly.
SND_TXT_URL = "https://snd.se/sv/vivill/file/{code}/v/{year}/txt"
MANIFESTO_PDF_URL = "https://snd.se/sv/vivill/file/{code}/v/{year}/pdf"
# SND's own text rendition of a manifesto first extracted after p6. The 2022
# manifestos keep theirs in `frozen/`, where it also serves the older prompt
# versions; a later manifesto has no pre-p6 text, so its rendition lives here
# and does one job: the yardstick the PDF extraction is checked against (and the
# source of the blocks where a PDF has no text layer).
RENDITION_DIR = CORPUS_DIR / "rendition"

def rm_slug(rm: str) -> str:
    """'2022/23' -> '202223' (used in dump filenames)."""
    return rm.replace("/", "")

# The eight Riksdag parties of the 2022–2026 period.
# Colors follow common Swedish media conventions.
PARTIES: dict[str, dict] = {
    "S":  {"name": "Socialdemokraterna",   "color": "#E8112d", "bloc": "opposition"},
    "M":  {"name": "Moderaterna",          "color": "#52BDEC", "bloc": "government"},
    "SD": {"name": "Sverigedemokraterna",  "color": "#DDDD00", "bloc": "support"},
    "C":  {"name": "Centerpartiet",        "color": "#009933", "bloc": "opposition"},
    "V":  {"name": "Vänsterpartiet",       "color": "#9B1C2E", "bloc": "opposition"},  # deep crimson — kept distinct from S's bright red (#E8112d) for chart/CVD legibility
    "KD": {"name": "Kristdemokraterna",    "color": "#000077", "bloc": "government"},
    "MP": {"name": "Miljöpartiet",         "color": "#83CF39", "bloc": "opposition"},
    "L":  {"name": "Liberalerna",          "color": "#006AB3", "bloc": "government"},
}
PARTY_CODES = list(PARTIES)

# Riksdagen's code for a seated member sitting outside every party group (a
# "politisk vilde"). Not a party: it has no programme, no line, and no colour,
# so it never belongs in PARTIES and nothing party-keyed should carry it.
#
# It does belong in every count of the *chamber*. Nine such members cast 7,642
# votes across 2,204 divisions of the 2022-2026 corpus, and because they only
# ever matter where the margin is one or two, dropping them does not blur a
# result — it inverts it. Filtering them out reported ten one-vote government
# wins as defeats. See analytics._chamber_totals.
NO_PARTY = "-"

# Hemicycle seating order, left to right (conventional political ordering).
# Independents sort after every party (export_site.seat_array default), so the
# party blocks stay contiguous and they sit at the end of the arc.
HEMICYCLE_ORDER = ["V", "S", "MP", "C", "L", "KD", "M", "SD"]

# Tidöavtalet applies to the governing side from its signing date onward.
TIDO_DATE = "2022-10-14"
TIDO_SIGNATORIES = {"M", "KD", "L"}   # governing parties bound by the agreement
TIDO_SUPPORT = {"SD"}                  # support party to the agreement

# --- p5 context arm: each party's OWN long-form documents, date-gated ---------
#
# The p4 corpus (valmanifest + Tidöavtalet) is thin for the opposition: MP has
# 3,681 words and 29% of its votes come back coverage="not_covered". p5 adds two
# document classes, each visible ONLY from its own publication date onward — the
# same rule Tidöavtalet already follows via tido_applies().
#
# Why date-gating rather than one cutoff: a party programme adopted in 2025 was
# written AFTER (and partly BECAUSE OF) the votes we are reconstructing, so
# showing it to a 2023 vote leaks the outcome. But by 2025 it genuinely is the
# party's position. Gating on adoption date gives "the real state of the party"
# at each moment with no leakage in either direction.
#
# Party programmes (partiprogram / principprogram / idéprogram) — the party's
# foundational document, 5-20x its election manifesto. Every party gets its own
# and no one else's, so the coalition line is never handed to a party that is
# not bound by it.
#
# TRAP: S/M keep their programme on their own domain, but SD, KD, MP, L and V
# have all since REPLACED theirs, and their live sites now serve POST-election
# text. Scraping a party site for "the" programme silently violates the vintage
# rule. SND (Swedish National Data Service, Univ. of Gothenburg) archives the
# 2022-era versions the parties removed.
#
# Each entry: versions ordered oldest-first; `from` is the adoption date and a
# version is visible to votes on or after it.
# `from` is the ADOPTION date, never the file's publication date — L's 2023 PDF
# was posted 15 months after the landsmöte that amended it, and KD's in 2026.
# Where only the congress week is known, we gate on its END date: that can lag
# reality by a day or two but can never leak forward.
PARTY_PROGRAMS: dict[str, list[dict]] = {
    "S":  [{"title": "Ett program för förändring", "from": "2013-04-07",
            "url": "https://www.socialdemokraterna.se/download/18.12ce554f16be946d04640b87/1568881590520/ett-program-for-forandring_2013.pdf"},
           # re-adopted at the Göteborg congress, 28 May-1 Jun 2025
           {"title": "Socialdemokraternas partiprogram 2025", "from": "2025-06-01",
            "url": "https://www.socialdemokraterna.se/download/18.66b0e5c8197581879ca15ce/1749742402637/Socialdemokraternas%20partiprogram%202025.pdf"}],
    "M":  [{"title": "Frihet och ansvar – Ett moderat idéprogram för 2020-talet", "from": "2021-10-01",
            "url": "https://moderaterna.se/app/uploads/2022/01/Ideprogram_digitalt_9dec.pdf"}],
    "SD": [{"title": "Sverigedemokraternas principprogram 2019", "from": "2019-11-01",
            "url": "https://snd.se/sv/vivill/file/sd/c/2019/pdf"},
           # revised at Landsdagarna, Västerås, 23-26 Nov 2023
           {"title": "Sverigedemokraternas principprogram 2023", "from": "2023-11-26",
            "url": "https://www.sd.se/wp-content/uploads/2024/01/sverigedemokraternas-principprogram-2023-1.pdf"}],
    "C":  [{"title": "En hållbar framtid – Våra idéer gör skillnad", "from": "2013-03-01",
            "url": "https://snd.se/sv/vivill/file/c/i/2013/pdf"}],
    "V":  [{"title": "Vänsterpartiets partiprogram", "from": "2016-05-08",
            "url": "https://www.vansterpartiet.se/wp-content/uploads/2022/07/partiprogram_v-1jun2017.pdf"},
           # first full re-adoption since 2004 — congress, Jönköping, 8-12 May 2024
           {"title": "Vänsterpartiets partiprogram 2024", "from": "2024-05-12",
            "url": "https://www.vansterpartiet.se/wp-content/uploads/2024/11/partiprogram_2024_skrivare.pdf"}],
    "KD": [{"title": "Principprogram", "from": "2015-10-01",
            "url": "https://snd.se/sv/vivill/file/kd/c/2015/pdf"},
           # riksting 2025 "Ärende 30 – Uppdatering av principprogrammet": an
           # amendment, 96% identical to 2015, but it rewrites NATO/värnplikt,
           # citizenship and migration — the sections that matter most here.
           {"title": "Principprogram (rev. 2025)", "from": "2025-11-16",
            "url": "https://kristdemokraterna.se/download/18.7932b3db19c9887db6c221c/1773136182639/Principprogram%20hemsida.pdf"}],
    "MP": [{"title": "Miljöpartiets partiprogram", "from": "2013-01-01",
            "url": "https://www.mp.se/wp-content/uploads/2022/03/miljopartiets_partiprogram_lagupplost_2013.pdf"},
           # congress, Västerås, 17-19 Oct 2025
           {"title": "Miljöpartiets partiprogram 2025", "from": "2025-10-19",
            "url": "https://www.mp.se/wp-content/uploads/2025/12/miljopartiets-partiprogram-2025.pdf"}],
    # L amends rather than re-adopts; three consolidations span the term.
    "L":  [{"title": "Frihet i globaliseringens tid (uppdaterat t.o.m. 2021)", "from": "2021-11-21",
            "url": "https://www.liberalerna.se/wp-content/uploads/liberalernas-partiprogram-2022-1.pdf"},
           # landsmöte, Linköping, 17-19 Nov 2023
           {"title": "Liberalernas partiprogram (uppdateringar 2015–2023)", "from": "2023-11-19",
            "url": "https://www.liberalerna.se/wp-content/uploads/liberalernas-partiprogram-2022docx-komprimerad.pdf"},
           # landsmöte, Karlstad, 21-23 Nov 2025
           {"title": "Liberalernas partiprogram 2025", "from": "2025-11-23",
            "url": "https://www.liberalerna.se/wp-content/uploads/liberalernas-partiprogram-2025.pdf"}],
}

# A plan in more than one document. PARTY_PROGRAMS holds one programme per
# party and date and the manifesto is one file per party and election; two
# parties have a second text that does not replace the first.
#
#   M   says of its action programme that it "utgör tillsammans med
#       idéprogrammet Moderaternas partiprogram" (moderaterna.se). Adopted at
#       the arbetsstämma in Västerås, 23–26 October 2025 — the cover says so —
#       and dated to the end of the meeting like every other programme. The
#       corpus held the idéprogram alone: half of the programme by the party's
#       own account, and the half without the policy.
#   SD  went to the 2026 election on two national texts with no sentence in
#       common: "Valplattform 2026" of July, which SND Vivill files as the
#       party's manifesto and `valmanifest-2026-sd` therefore holds, and
#       "Valmanifest 2026" of 7 September — 68 numbered reforms, twice the
#       words.
#
# `terms` is the third condition beside the party and the date, and it is not
# derived from either: A TERM IS SERVED A DOCUMENT WHEN ITS RUN WAS DECIDED
# WITH IT. Found on 2026-12-04, with 2022–2026 closed and one month of
# 2026–2030 decided:
#
#   - 2022–2026 is not re-run (decided by the user, 2026-12-04, "at least for
#     now"). By its date M's programme belongs to that term's last ten months
#     too — 755 of M's decisions fall on votes from 26 October 2025 — and they
#     stand as read against the manifesto and the idéprogram. Listing that
#     term here without re-running those 755 would tell `verify simulate`, the
#     document pages and `/om/` that they were read against a text no agent
#     of that run was shown.
#   - 2026–2030 is served both, from its first vote: November 2026 was re-run
#     for M and SD the day the texts came in.
#
# A later term is added when it opens — the manifesto part by then belongs to
# another election; the programme part stays until the party replaces it.
#
# What was looked at and left out: S's "Valplattform" of February 2026 is four
# pages that the September "Valprogram" (held) supersedes; the "Valplattform
# 2026" on centerpartiet.se is Region Jönköping's; V presented a short
# manifesto on 8 September 2026 beside its congress platform (held) and it was
# not found on the party's site.
#
# `part_of` is the document kind an agent cites it as: the decision schema
# names kinds, and a kind of its own for one party would change the schema for
# all eight. `label` and `dated` go on the block's tag so two blocks of one
# kind can be told apart; `key` goes in the context key; `sha256` is the
# edition that was read.
PLAN_SUPPLEMENTS: dict[str, dict] = {
    "handlingsprogram-m-2025": {
        "code": "M", "part_of": "partiprogram", "terms": ("2026-2030",),
        "label": "handlingsprogram", "dated": "antaget", "from": "2025-10-26", "key": "hp2025",
        "title": "Rikare och tryggare – Moderaternas handlingsprogram",
        "url": "https://moderaterna.se/app/uploads/2026/09/Proposition-1-Moderaternas-Handlingsprogram.pdf",
        "sha256": "2522df3cbcd83969fdb45c893717aed2324fc36e2b67cad380b778b579a71311",
    },
    "valmanifest-2026-sd-september": {
        "code": "SD", "part_of": "valmanifest", "terms": ("2026-2030",),
        "label": "valmanifest 7 september", "dated": "presenterat", "from": "2026-09-07", "key": "vm0907",
        "title": "Trygg, fri, svensk – Sverigedemokraternas valmanifest 2026",
        "url": "https://www.sd.se/wp-content/uploads/2026/09/valmanifest-2026.pdf",
        "sha256": "7ebe576c2cd22a0a59ada68aace0a439a795c7c33dcdcf0fd145d1dc588e6e75",
    },
}

# Shadow budgets (budgetmotioner). ONLY S, V, C and MP file one — M/KD/L present
# the actual budgetproposition, and SD (the Tidö support party) backs it rather
# than tabling an alternative. So the four parties with a shadow budget are
# exactly the four with the thinnest manifestos.
#
# LEAK: on the FiU1 divisions the chamber votes on these very motions. A party
# shown its own budget while voting on it has been handed the answer — the same
# reason reservation authorship is scrubbed. budget_excluded_for() drops it for
# precisely those cases, keyed on dok_id from the RAW dokumentstatus references
# (cases.parquet truncates its reference list at 20 and cannot be trusted here).
BUDGET_MOTIONS: dict[tuple[str, str], dict] = {
    ("V",  "2022/23"): {"dok_id": "HA021299", "bet": "2022/23:1299", "from": "2022-11-22"},
    ("S",  "2022/23"): {"dok_id": "HA022074", "bet": "2022/23:2074", "from": "2022-11-23"},
    ("C",  "2022/23"): {"dok_id": "HA022180", "bet": "2022/23:2180", "from": "2022-11-23"},
    ("MP", "2022/23"): {"dok_id": "HA022275", "bet": "2022/23:2275", "from": "2022-11-23"},
    ("V",  "2023/24"): {"dok_id": "HB022385", "bet": "2023/24:2385", "from": "2023-10-05"},
    ("S",  "2023/24"): {"dok_id": "HB022654", "bet": "2023/24:2654", "from": "2023-10-05"},
    ("MP", "2023/24"): {"dok_id": "HB022689", "bet": "2023/24:2689", "from": "2023-10-05"},
    ("C",  "2023/24"): {"dok_id": "HB022733", "bet": "2023/24:2733", "from": "2023-10-05"},
    ("V",  "2024/25"): {"dok_id": "HC021924", "bet": "2024/25:1924", "from": "2024-10-03"},
    ("C",  "2024/25"): {"dok_id": "HC022962", "bet": "2024/25:2962", "from": "2024-10-04"},
    ("S",  "2024/25"): {"dok_id": "HC023199", "bet": "2024/25:3199", "from": "2024-10-04"},
    ("MP", "2024/25"): {"dok_id": "HC023220", "bet": "2024/25:3220", "from": "2024-10-04"},
    ("V",  "2025/26"): {"dok_id": "HD022792", "bet": "2025/26:2792", "from": "2025-10-06"},
    ("S",  "2025/26"): {"dok_id": "HD023551", "bet": "2025/26:3551", "from": "2025-10-07"},
    ("MP", "2025/26"): {"dok_id": "HD023770", "bet": "2025/26:3770", "from": "2025-10-07"},
    ("C",  "2025/26"): {"dok_id": "HD023811", "bet": "2025/26:3811", "from": "2025-10-07"},
}
BUDGET_PARTIES = {"S", "V", "C", "MP"}

VOTE_VALUES = ["Ja", "Nej", "Avstår", "Frånvarande"]

# Simulation defaults. Pilot runs one arm per model; full run picks by eval.
DEFAULT_MODEL = "claude-opus-4-8"
PILOT_MODELS = ["claude-opus-4-8", "claude-sonnet-4-6"]
# p1 = pilot (motivering <=200 words); p2 = short motivering (2-4 sentences);
# p3 = p2 + decisive-first citations with "princip" labels;
# p4 = p3 + per-date worldstate context with structured omvarld references
# p5 = p4 + each party's OWN long-form documents, date-gated: partiprogram (all
#      parties, version rolls over mid-term) and budgetmotion (S/V/C/MP only).
#      p4 starved the opposition — MP reasoned from 3,681 words and returned
#      not_covered on 29% of its votes. See docs/orchestration-full-v3.md.
# p6 = policy-first. Asks only for a stance on the reservation's demand
#      (`hallning`) and derives the vote from it in code; `rost` is gone, because
#      asking a party programme to forecast floor tactics is a category error.
#      Narrows the citable set to the party's own plan (valmanifest +
#      partiprogram — no Tidöavtalet, no budgetmotion), adds
#      `plan_tacker_utskottets_skal`, requires >=1 citation on every decision,
#      and renders the case block from the casemeta brief.
#      See docs/orchestration-full-v4.md.
# p6 is CURRENT. p4/p5 are kept only so the older committed runs still verify —
# pass --prompt-version explicitly when touching full-v3 or earlier. The version
# is part of the cid, so a stale default here makes `agent-status` report 0 done
# and makes `agent-prepare` build manifests for the wrong schema.
PROMPT_VERSION = "p6"
BATCH_CHUNK_SIZE = 300


def version_ge(prompt_version: str, base: str) -> bool:
    """True when `prompt_version` is `base` or newer, ordering `pN` NUMERICALLY.

    Every gate in the pipeline is a version comparison — which corpus directory a
    run is served (`corpus.documents_for`), which schema it is prompted with
    (`promptgen`), whether `migrate-quotes` and `build-anchors` touch it, whether
    `repair-citations` may apply the known-unrecovered allowlist. Comparing the
    raw strings reads `"p10" < "p6"` as True, so the first two-digit version would
    be served `data/corpus/frozen/`, skipped by both citation passes and denied
    the allowlist — silently, and with `verify simulate` still green, because it
    would be checked against the same frozen bytes it was prompted with. The
    failure would surface only as "the new run has no anchors and no citation
    panels", four passes downstream of the cause.

    Anything that is not `pN` — `mock.PROMPT_VERSION` is the only one — sorts
    below every real version, which is what the string comparison already did and
    what the mock run relies on (it reads the frozen corpus).
    """
    return _version_key(prompt_version) >= _version_key(base)


def _version_key(prompt_version: str) -> tuple[int, str]:
    m = re.fullmatch(r"p(\d+)", prompt_version)
    return (int(m.group(1)), "") if m else (-1, prompt_version)

RIKSDAG_ATTRIBUTION = "Källa: Sveriges riksdag"

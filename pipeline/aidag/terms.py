"""Parliamentary terms — the one registry every term-dependent fact is read from.

A term (mandatperiod) is the four riksmöten between two ordinary elections. The
project started as one term and hard-coded what was true of it: the riksmöten,
the manifesto year, who governed, who supported them. This module is where those
facts live now, so that a second and a third term are rows here rather than a
search for literals.

Two kinds of fact, and they are deliberately not the same shape:

* **Per term** — riksmöten, election, seats, manifesto year, published run. A
  vote belongs to a term by its *riksmöte*, never by its date: the boundary is
  exact and every case already carries one.
* **Per date** — the government in office, and from it each party's role. This
  cannot be a per-term constant. A term opens under the outgoing government as a
  caretaker (five weeks in 2022, eleven in 2026), and 2018–2022 changed
  arrangement four times. `role_at()` therefore always means the role on the day
  of the vote.

The rule the registry exists to enforce: **nothing is pooled across terms.** The
plan a party is read against changes at each election and so do the roles, so a
rate computed over two terms mixes two yardsticks. One run per term; every
aggregate is computed inside one term; `term_of_run()` is how a run finds its.

`export_site` writes `as_site_json()` to `site/src/data/terms.json`, and the
site reads nothing else about terms. `tests/test_terms.py` pins the older
constants that still serve the pipeline (`build_kb.GOVERNMENTS`,
`PARTIES[..]["bloc"]`, `analytics.GOV`, `TIDO_*`) to this registry, so the two
cannot drift apart while they coexist.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Government:
    """One government, from the day it took office.

    `start` is the skifteskonselj, not the prime-minister vote (`elected`): the
    outgoing government is still in office in between. `caretaker_from` is the
    day the prime minister asked to be dismissed after losing an election; the
    government stays on as an övergångsregering until the next one starts, so it
    is a property of this row and not a row of its own.
    """

    name: str
    pm: str
    pm_party: str
    coalition: tuple[str, ...]
    start: str
    support: tuple[str, ...] = ()
    agreement: str | None = None
    elected: str | None = None
    # the prime-minister vote: chamber totals and the Riksdag's own votering id
    pm_vote: dict | None = None
    caretaker_from: str | None = None
    # `start` is the Riksdag's announced schedule and had not happened when the
    # row was written. Checked by `as_site_json(today=...)`, never trusted blind.
    start_planned: bool = False


@dataclass(frozen=True)
class Term:
    id: str
    election: str
    riksmoten: tuple[str, ...]
    # seats won at the election — the stable figure. Members who later left
    # their party group still vote; they are in the per-vote seat arrays.
    seats: dict[str, int]
    manifesto_year: int
    # the published run for this term; None until one exists
    run_id: str | None
    # 'closed': every votering of the term is in. 'open': the term is running.
    status: str
    # for an open term, the day its facts were last checked against the sources
    as_of: str | None = None
    sources: tuple[str, ...] = ()


# Date-ordered. One list for all terms, because a government does not respect
# the boundary: Kristersson I governed all of 2022–2026 and then sat as caretaker
# for the first eleven weeks of 2026–2030.
GOVERNMENTS: tuple[Government, ...] = (
    Government(
        name="Andersson",
        pm="Magdalena Andersson",
        pm_party="S",
        coalition=("S",),
        start="2021-11-30",
        caretaker_from="2022-09-15",
    ),
    Government(
        name="Kristersson I",
        pm="Ulf Kristersson",
        pm_party="M",
        coalition=("M", "KD", "L"),
        support=("SD",),
        agreement="Tidöavtalet",
        elected="2022-10-17",
        pm_vote={"votering": "2022/23:1017-1", "ja": 176, "nej": 173, "avstar": 0, "franvarande": 0},
        start="2022-10-18",
        caretaker_from="2026-09-17",
    ),
    Government(
        name="Kristersson II",
        pm="Ulf Kristersson",
        pm_party="M",
        coalition=("M", "KD", "L", "C"),
        # SD abstained in the vote and went into opposition with no agreement on
        # policy or budget, so there is no support party to record.
        elected="2026-11-30",
        pm_vote={"votering": "2026/27:1130-1", "ja": 127, "nej": 158, "avstar": 63, "franvarande": 1},
        start="2026-12-04",
        start_planned=True,
    ),
)

TERMS: tuple[Term, ...] = (
    Term(
        id="2022-2026",
        election="2022-09-11",
        riksmoten=("2022/23", "2023/24", "2024/25", "2025/26"),
        seats={"S": 107, "SD": 73, "M": 68, "V": 24, "C": 24, "KD": 19, "MP": 18, "L": 16},
        manifesto_year=2022,
        run_id="full-v4",
        status="closed",
        sources=(
            "https://data.riksdagen.se/votering/ (2022/23:1017-1, statsministeromröstning)",
        ),
    ),
    Term(
        id="2026-2030",
        election="2026-09-13",
        riksmoten=("2026/27", "2027/28", "2028/29", "2029/30"),
        seats={"S": 99, "M": 70, "SD": 62, "V": 30, "C": 25, "KD": 22, "MP": 22, "L": 19},
        manifesto_year=2026,
        run_id=None,
        status="open",
        as_of="2026-12-01",
        sources=(
            "https://data.riksdagen.se/votering/ (2026/27:1130-1, statsministeromröstning)",
            "https://sv.wikipedia.org/wiki/Regeringsbildningen_i_Sverige_efter_valet_2026",
        ),
    ),
)

# The term the site's term-less URLs resolve to. It stays on the last closed
# term until the running one holds enough votes for its rates to mean something;
# moving it is this one line and no URL changes with it.
DEFAULT_TERM = "2022-2026"

CHAMBER_SEATS = 349


def term(term_id: str) -> Term:
    for t in TERMS:
        if t.id == term_id:
            return t
    raise KeyError(f"unknown term {term_id!r} — known: {[t.id for t in TERMS]}")


def term_of_rm(rm: str) -> Term:
    """The term a riksmöte belongs to. Raises on one no term claims, because a
    vote that silently lands in no term is a vote that silently leaves every
    aggregate."""
    for t in TERMS:
        if rm in t.riksmoten:
            return t
    raise KeyError(f"riksmöte {rm!r} belongs to no registered term")


def term_of_run(run_id: str | None) -> Term:
    """The term a run publishes. A run that no term names (mock-v1, the older
    full-v1…v3, an AI-less export) reads the default term: every one of them was
    made over the 2022–2026 votes."""
    for t in TERMS:
        if run_id is not None and t.run_id == run_id:
            return t
    return term(DEFAULT_TERM)


def current_term() -> Term:
    """The sitting Riksdag: the open term, or the newest one if none is open."""
    open_terms = [t for t in TERMS if t.status == "open"]
    return open_terms[-1] if open_terms else TERMS[-1]


def government_at(datum: str) -> Government:
    """The government in office on `datum` (ISO date)."""
    in_office = [g for g in GOVERNMENTS if g.start <= datum]
    if not in_office:
        raise KeyError(f"no government registered on {datum}")
    return in_office[-1]


def is_caretaker(datum: str) -> bool:
    g = government_at(datum)
    return g.caretaker_from is not None and datum >= g.caretaker_from


def role_at(party: str, datum: str) -> str:
    """'government' | 'support' | 'opposition' on the day of a vote.

    A caretaker government keeps its coalition as 'government' — it still holds
    the offices — and callers that need the distinction ask `is_caretaker()`.
    """
    g = government_at(datum)
    if party in g.coalition:
        return "government"
    if party in g.support:
        return "support"
    return "opposition"


def _government_json(g: Government, today: str | None) -> dict:
    out = {
        "name": g.name,
        "pm": g.pm,
        "pm_party": g.pm_party,
        "coalition": list(g.coalition),
        "support": list(g.support),
        "agreement": g.agreement,
        "elected": g.elected,
        "pm_vote": g.pm_vote,
        "start": g.start,
        "caretaker_from": g.caretaker_from,
    }
    # Only while the date is still ahead: once it has passed, the flag would
    # keep saying "planned" about something that either happened or did not.
    if g.start_planned and (today is None or g.start > today):
        out["start_planned"] = True
    return out


def as_site_json(today: str | None = None) -> dict:
    """The registry as the site reads it (`site/src/data/terms.json`).

    `today` only decides whether a scheduled start is still labelled as planned.
    It defaults to the open term's `as_of`, so the export is reproducible: the
    same registry writes the same bytes on any day.
    """
    cur = current_term()
    today = today or cur.as_of
    return {
        "default": DEFAULT_TERM,
        "current": cur.id,
        "chamber_seats": CHAMBER_SEATS,
        "terms": [
            {
                "id": t.id,
                "election": t.election,
                "riksmoten": list(t.riksmoten),
                "seats": t.seats,
                "manifesto_year": t.manifesto_year,
                "run_id": t.run_id,
                "status": t.status,
                "as_of": t.as_of,
                "sources": list(t.sources),
            }
            for t in TERMS
        ],
        "governments": [_government_json(g, today) for g in GOVERNMENTS],
    }

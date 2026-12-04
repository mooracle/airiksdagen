"""The "before the vote / Yes means / No means" layer — what a vote decides.

Four things here failed once, silently, while this was being built:

* "Särskilda yttranden" are numbered and titled exactly like reservations, and
  read as reservations they overwrote reservation 1, 2, 3 with statements that
  propose nothing — 136 votes pointed at the wrong text and 178 counter-proposals
  lost their wording, with nothing raised.
* A wording read alone gives a false label where its meaning depends on the
  other side: "Avslag på propositionen" rejects only a motion, and "nothing
  changes" is the opposite of what a Yes does there.
* A quoted sentence that is word for word in the report proves the sentence,
  not the line. With one sentence allowed per line, 26 of the first 55 lines
  said more than their sentence did, and every one of them passed the substring
  test. Hence several sentences per line, the voice rules, and the support check.
* "Today" under a vote from 2022 is a claim about the day the page is read.
"""

from __future__ import annotations

import json

import pytest

from aidag import effects as E
from aidag.config import PROCESSED_DIR, RAW_DIR


def p(text: str, cls: str = "", tag: str = "p") -> str:
    c = f' class="{cls}"' if cls else ""
    return f"<{tag}{c}><span>{text}</span></{tag}>"


def report(*blocks: str) -> str:
    """A report as the Riksdag serves it: the HTML escaped inside an XML field."""
    import html

    return "<dokumentstatus><html>" + html.escape("\n".join(blocks)) + "</html></dokumentstatus>"


REPORT = report(
    p("Utskottets överväganden", "Avsnittsrubrik"),
    p("Förbud mot brytning", tag="h2"),
    p("Utskottets förslag i korthet", "Normalrutafet"),
    p("Riksdagen avslår motionsyrkanden om ett förbud.", "Normalruta"),
    p("Jämför reservation 2 (V, MP) och särskilt yttrande 1 (S).", "Normalrutaindrag"),
    p("Propositionen", "R3"),
    p("Sedan den 1 juli 2022 gäller ett lämplighetskrav för den som vill bryta."),
    p("Motionerna", "R3"),
    p("I kommittémotion 2025/26:56 av B m.fl. (V) yrkande 2 föreslås ett nationellt förbud mot brytning."),
    p("Miljörisker", "R4"),
    p("Brytningen innebär oacceptabla risker för miljön och lagens krav räcker inte till."),
    p("Utskottets ställningstagande", "R3"),
    p("Utskottet anser att ett generellt förbud inte är motiverat."),
    p("Det kommunala vetot", tag="h2"),
    p("Utskottets förslag i korthet", "Normalrutafet"),
    p("Riksdagen avslår motionsyrkanden om vetot.", "Normalruta"),
    p("Jämför reservation 1 (S).", "Normalrutaindrag"),
    p("Utskottets ställningstagande", "R3"),
    p("Utskottet delar regeringens bedömning."),
    p("Reservationer", "Avsnittsrubrik"),
    p("1.", "NormalNoll"),
    p("Det kommunala vetot, punkt 3 (S)", "Reservationsrubrik"),
    p("av A (S)."),
    p("Förslag till riksdagsbeslut", "R4"),
    p("Vi anser att förslaget till riksdagsbeslut under punkt 3 borde ha följande lydelse:"),
    p("Riksdagen avslår regeringens förslag."),
    p("Ställningstagande", "R4"),
    p("Vi anser att vetot ska vara kvar."),
    p("2.", "NormalNoll"),
    p("Förbud mot brytning, punkt 4 (V, MP)", "Reservationsrubrik"),
    p("av B (V) och C (MP)."),
    p("Förslag till riksdagsbeslut", "R4"),
    p("Vi anser att förslaget till riksdagsbeslut under punkt 4 borde ha följande lydelse:"),
    p("Riksdagen ställer sig bakom det som anförs i reservationen och tillkännager detta för regeringen."),
    p("Ställningstagande", "R4"),
    p("Vi anser att regeringen bör återkomma med ett förslag om ett nationellt förbud."),
    p("Särskilda yttranden", "Avsnittsrubrik"),
    p("1.", "NormalNoll"),
    p("Förbud mot brytning, punkt 4 (S)", "Srskiltyttranderubrik"),
    p("A (S) anför:"),
    p("Vi avstår från att reservera oss."),
    p("Bilaga 1", "Bilaga"),
    p("Förteckning över behandlade förslag"),
)

CASE = {
    "votering_id": "V4", "rm": "2025/26", "beteckning": "NU7", "punkt": 4, "dok_id": "X",
    "rubrik": "Förbud mot brytning", "dok_titel": "Uran",
    "forslag_text": "Riksdagen avslår motionerna\n\n2025/26:56 av B m.fl. (V) yrkande 2.",
    "alternatives": json.dumps([
        {"alt_id": "utskottet", "text": "…"},
        {"alt_id": "res-2", "text": "Reservation 2", "source_partier": ["V", "MP"]},
    ]),
}


class TestParagraphs:
    def test_a_word_split_across_spans_at_a_soft_hyphen_comes_back_whole(self):
        # As served: "bearbetnings</span><span>&#xad;</span><span>koncession". Tags
        # replaced by spaces, the older parsers return three tokens.
        raw = report("<p><span>bearbetnings</span><span>&#xad;</span><span>koncession för uran</span></p>")
        assert [x["text"] for x in E.paragraphs(raw)] == ["bearbetningskoncession för uran"]

    def test_the_text_as_published_is_kept_beside_the_clean_text(self):
        raw = report("<p><span>bearbetnings</span><span>&#xad;</span><span>koncession för&#xa0;uran</span></p>")
        assert E.paragraphs(raw)[0]["raw"] == "bearbetnings\u00adkoncession för\u00a0uran"

    def test_class_and_tag_survive_and_empty_paragraphs_do_not(self):
        raw = report(p("Rubrik", tag="h2"), "<p>&#xa0;</p>", p("Text", "R3"))
        assert [(x["tag"], x["cls"], x["text"]) for x in E.paragraphs(raw)] == [("h2", "", "Rubrik"), ("p", "R3", "Text")]


class TestSections:
    def test_a_section_is_tied_to_the_reservations_its_box_names(self):
        secs = E.sections(E.paragraphs(REPORT))
        assert [(s["heading"], s["res"]) for s in secs] == [("Förbud mot brytning", {2}), ("Det kommunala vetot", {1})]

    def test_a_special_statement_named_in_the_box_is_not_a_reservation(self):
        # "Jämför reservation 2 (V, MP) och särskilt yttrande 1 (S)" — the 1 is not ours.
        assert E.sections(E.paragraphs(REPORT))[0]["res"] == {2}

    def test_the_considerations_stop_where_the_reservations_begin(self):
        last = E.sections(E.paragraphs(REPORT))[-1]
        assert [x["text"] for x in last["body"]] == ["Utskottets ställningstagande", "Utskottet delar regeringens bedömning."]

    def test_a_vote_finds_its_section_through_its_reservation(self):
        sec, how = E.section_for(CASE, E.sections(E.paragraphs(REPORT)))
        assert (sec["heading"], how) == ("Förbud mot brytning", "reservation")

    def test_without_a_reservation_the_heading_decides(self):
        case = {**CASE, "rubrik": "Det kommunala vetot", "alternatives": json.dumps([{"alt_id": "utskottet"}])}
        sec, how = E.section_for(case, E.sections(E.paragraphs(REPORT)))
        assert (sec["heading"], how) == ("Det kommunala vetot", "heading")


class TestReservations:
    def test_wording_and_reasoning_are_kept_apart(self):
        r = E.reservations(E.paragraphs(REPORT))[2]
        assert r["punkt"] == 4 and r["partier"] == ["V", "MP"]
        assert r["wording"].startswith("Riksdagen ställer sig bakom")
        assert r["text"] == "Vi anser att regeringen bör återkomma med ett förslag om ett nationellt förbud."

    def test_a_special_statement_does_not_overwrite_the_reservation_with_its_number(self):
        # The defect: "Särskilda yttranden" restart at "1." in the same form.
        r = E.reservations(E.paragraphs(REPORT))
        assert sorted(r) == [1, 2]
        assert r[1]["title"] == "Det kommunala vetot" and r[1]["wording"] == "Riksdagen avslår regeringens förslag."

    def test_a_single_reservation_is_unnumbered_and_may_name_no_point(self):
        raw = report(
            p("Reservation", "Avsnittsrubrik"),
            p("Vilande förslag (V)", "Reservationsrubrik"),
            p("Förslag till riksdagsbeslut", "R4"),
            p("Jag anser att förslaget till riksdagsbeslut borde ha följande lydelse:"),
            p("Riksdagen förkastar det vilande förslaget."),
            p("Ställningstagande", "R4"),
            p("Terroristbrottslighet hotar vår demokrati."),
            p("Bilaga 1", "Bilaga"),
        )
        r = E.reservations(E.paragraphs(raw))
        assert list(r) == [1] and r[1]["punkt"] is None and r[1]["wording"] == "Riksdagen förkastar det vilande förslaget."

    def test_a_spacer_under_the_chapter_heading_does_not_hide_the_chapter(self):
        # Six reports of näringsutskottet put a "Mellanrum" paragraph between
        # "Reservationer" and "1."; all their reservations went unread and 19
        # votes had a counter-proposal with no text.
        raw = report(
            p("Reservationer", "Avsnittsrubrik"),
            p("XX", "Mellanrum"),
            p("1.", "NormalNoll"),
            p("Nätfrågor, punkt 2 (C)", "Reservationsrubrik"),
            p("Förslag till riksdagsbeslut", "R4"),
            p("Jag anser att förslaget till riksdagsbeslut under punkt 2 borde ha följande lydelse:"),
            p("Riksdagen ställer sig bakom det som anförs i reservationen och tillkännager detta för regeringen."),
            p("Ställningstagande", "R4"),
            p("Elnätet behöver byggas ut snabbare."),
            p("Bilaga 1", "Bilaga"),
        )
        r = E.reservations(E.paragraphs(raw))
        assert list(r) == [1] and r[1]["punkt"] == 2 and r[1]["text"] == "Elnätet behöver byggas ut snabbare."

    def test_the_spacer_class_is_not_dropped_from_the_text(self):
        # The same class carries real paragraphs in other reports.
        raw = report(p("Vi anser att producenterna ska betala.", "Mellanrum"))
        assert [x["text"] for x in E.paragraphs(raw)] == ["Vi anser att producenterna ska betala."]


class TestEffectKind:
    @pytest.mark.parametrize("wording, kind", [
        ("Riksdagen avslår motionerna 2025/26:56 av B m.fl. (V) yrkande 2.", "no_change"),
        ("Riksdagen antar regeringens förslag till 1. lag om ändring i miljöbalken. Därmed bifaller riksdagen "
         "proposition 2024/25:203 och avslår motionerna 2025/26:56.", "law"),
        ("Riksdagen antar slutligt det vilande förslaget i bilaga 2 till lag om ändring i regeringsformen.", "law"),
        ("Riksdagen ställer sig bakom det som anförs i reservationen och tillkännager detta för regeringen. "
         "Därmed bifaller riksdagen motion 2022/23:11.", "request"),
        ("Riksdagen avslår regeringens förslag. Därmed bifaller riksdagen motionerna 2023/24:2745.", "reject_bill"),
        ("Riksdagen förkastar det vilande förslaget i bilaga 2 till lag om ändring i regeringsformen.", "reject_bill"),
        ("Riksdagen 1. antar regeringens förslag till lag om skatt på kemikalier, 2. avslår regeringens förslag "
         "till lag om ändring i lagen om skatt på avfall.", "amend"),
        ("Riksdagen fastställer utgiftstak för staten och beslutar om fördelning av utgifter på utgiftsområden "
         "(utgiftsramar) samt antar regeringens förslag till lag om ändring i inkomstskattelagen.", "budget"),
        ("Riksdagen medger att regeringen ställer en svensk väpnad styrka till förfogande.", "approval"),
        ("Riksdagen lägger skrivelse 2023/24:20 till handlingarna.", "noted"),
        ("Riksdagen beslutar att lämna ett motiverat yttrande till Europaparlamentets ordförande.", "eu_opinion"),
        ("Riksdagen beslutar att inte lämna ett motiverat yttrande och lägger utlåtandet till handlingarna.", "no_change"),
        ("", "other"),
    ])
    def test_the_kind_is_read_off_the_wording(self, wording, kind):
        assert E.effect_kind(wording) == kind

    def test_every_kind_has_a_gloss_for_the_model(self):
        assert set(E.KINDS) == set(E.KIND_GLOSS)


class TestRelateKinds:
    def test_refusing_to_stop_a_bill_is_not_nothing_changes(self):
        # "Avslag på propositionen": the committee rejects the motion to reject.
        assert E.relate_kinds("no_change", ["reject_bill"]) == ("proceeds", ["reject_bill"])

    def test_a_counter_budget_is_a_different_budget(self):
        assert E.relate_kinds("budget", ["budget"]) == ("budget", ["budget_alt"])
        assert E.relate_kinds("budget", ["reject_bill"]) == ("budget", ["reject_bill"])

    def test_adopting_the_same_bill_differently_is_an_amendment(self):
        assert E.relate_kinds("law", ["law"]) == ("law", ["amend"])
        assert E.relate_kinds("approval", ["approval"]) == ("approval", ["amend"])

    def test_two_requests_stay_two_requests(self):
        assert E.relate_kinds("request", ["request"]) == ("request", ["request"])

    def test_the_ordinary_case_is_left_alone(self):
        assert E.relate_kinds("no_change", ["request"]) == ("no_change", ["request"])


def _packet() -> dict:
    return E.build_packet(CASE, E.paragraphs(REPORT))


def _record() -> dict:
    return {
        "votering_id": "V4",
        "before": {"sv": "Den som vill bryta måste visa sig lämplig.", "en": "An applicant must show they are suitable.",
                   "sources": ["Sedan den 1 juli 2022 gäller ett lämplighetskrav för den som vill bryta."]},
        "yes": {"sv": "Inget generellt förbud införs.", "en": "No general ban is introduced.",
                "sources": ["Utskottet anser att ett generellt förbud inte är motiverat."]},
        "no": [{"alt_id": "res-2", "sv": "Riksdagen uppmanar regeringen att föreslå ett förbud.",
                "en": "The Riksdag asks the government to propose a ban.",
                "sources": ["Vi anser att regeringen bör återkomma med ett förslag om ett nationellt förbud."]}],
        "in_force": None,
    }


MOTION_1 = "I kommittémotion 2025/26:56 av B m.fl. (V) yrkande 2 föreslås ett nationellt förbud mot brytning."
MOTION_2 = "Brytningen innebär oacceptabla risker för miljön och lagens krav räcker inte till."


class TestPacket:
    def test_kinds_and_texts(self):
        pk = _packet()
        assert pk["yes"]["kind"] == "no_change" and pk["section_by"] == "reservation" and pk["flags"] == []
        assert [(n["alt_id"], n["kind"]) for n in pk["no"]] == [("res-2", "request")]
        assert pk["section"].startswith("# Förbud mot brytning\n[Utskottets förslag i korthet] Riksdagen avslår")
        assert "## Propositionen" in pk["section"]

    def test_a_subheading_keeps_its_depth(self):
        # "### Miljörisker" under "## Motionerna" is still the motions; without the
        # depth it would read as a new part of the report.
        assert "\n## Motionerna\n" in _packet()["section"] and "\n### Miljörisker\n" in _packet()["section"]

    def test_every_paragraph_is_in_a_zone(self):
        zones = dict((text, zone) for zone, text in E.section_lines(_packet()["section"]))
        assert zones["Sedan den 1 juli 2022 gäller ett lämplighetskrav för den som vill bryta."] == "background"
        assert zones[MOTION_1] == "motions" and zones[MOTION_2] == "motions"
        assert zones["Utskottet anser att ett generellt förbud inte är motiverat."] == "position"
        assert "box" in zones.values() and not any(t.startswith("#") for t in zones)

    def test_what_follows_a_cut_is_in_no_zone_until_a_subheading_says(self):
        lines = E.section_lines("# H\n[Utskottets förslag i korthet] B\n## Motionerna\nm\n[…]\nx\n## Utskottets ställningstagande\ny")
        assert lines == [("box", "B"), ("motions", "m"), ("unknown", "x"), ("position", "y")]

    def test_a_heading_that_names_the_law_ends_the_motions_at_any_depth(self):
        # 2025/26:CU20 sets "Gällande ordning" one step below "Motionerna" though
        # it is its sibling; read by depth alone the law was the proposers' case,
        # and a `before` line quoting it was refused for resting on a motion.
        lines = E.section_lines(
            "# H\n## Motionerna\nm\n### Krav på måttfullhet\nm2\n### Gällande ordning\nlag\n"
            "#### Vattentjänstlagen\nlag2\n### Pågående arbete\narb\n## Utskottets ställningstagande\ny")
        assert lines == [("motions", "m"), ("motions", "m2"), ("background", "lag"), ("background", "lag2"),
                         ("background", "arb"), ("position", "y")]

    def test_motions_under_earlier_treatment_are_the_committees_account(self):
        # "Tidigare riksdagsbehandling › Motioner" says what the Riksdag did with
        # earlier motions; a later "Motionerna" at its own depth is these ones.
        lines = E.section_lines("# H\n## Tidigare riksdagsbehandling\n### Motioner\nförr\n## Motionerna\nnu")
        assert lines == [("background", "förr"), ("motions", "nu")]

    def test_a_background_heading_inside_the_committees_position_stays_its_position(self):
        lines = E.section_lines("# H\n## Utskottets ställningstagande\ny\n### Bakgrund\ny2\n## Bakgrund\nb")
        assert lines == [("position", "y"), ("position", "y2"), ("background", "b")]

    def test_a_standard_heading_set_in_body_style_is_still_a_heading(self):
        # 2024/25:UU14 sets "Utskottets ställningstagande" in NormalIndent, and a
        # report with no heading styles at all sets "Gällande ordning" the same way:
        # recognising "Motionerna" alone would zone the law as the motions.
        plain = lambda text, cls="": {"tag": "p", "cls": cls, "text": text, "raw": text}
        assert E._is_subhead(plain("Utskottets ställningstagande", "NormalIndent"))
        assert E._is_subhead(plain("Motionerna")) and E._is_subhead(plain("Gällande ordning"))
        assert E._is_subhead(plain("Bakgrund och pågående arbete"))
        assert not E._is_subhead(plain("Bakgrund till förslaget är att reglerna har ändrats."))
        assert not E._is_subhead(plain("Motionerna", "TOC3"))

    def test_a_paragraph_set_in_a_heading_style_is_still_a_paragraph(self):
        # 2023/24:UbU10: 354 characters of a motion's account in R4. As a heading it
        # could not be quoted, and the sentence copied from it was "not found".
        r4 = lambda text: {"tag": "p", "cls": "R4", "text": text, "raw": text}
        assert not E._is_subhead(r4("I motion 2023/24:1 anser motionärerna att x ska gälla. Enligt motionärerna ska y framgå."))
        assert E._is_subhead(r4("Uppdrag till Boverket att utreda hur gränsvärden för byggnaders klimatpåverkan kan påskyndas"))

    def test_a_reservation_on_another_point_is_flagged(self):
        pk = E.build_packet({**CASE, "punkt": 9}, E.paragraphs(REPORT))
        assert any("punkt 4" in f for f in pk["flags"])

    def test_an_oversized_section_keeps_its_opening_and_its_close(self):
        sec = {"heading": "H", "box": "B", "res": set(),
               "body": [{"tag": "p", "cls": "", "text": f"stycke {i} " + "x" * 200} for i in range(400)]}
        text = E.render_section(sec, cap=5_000)
        assert len(text) <= 5_100 and text.startswith("# H\n[") and "\n[…]\n" in text and text.endswith("x" * 200)
        assert "stycke 399 " in text and "stycke 200 " not in text

    def test_the_close_of_a_cut_section_keeps_the_headings_it_stands_under(self):
        # A committee position longer than the kept tail lost its heading to the
        # cut; its conclusion then stood in no zone and was refused for the side
        # it speaks for.
        para = lambda t: {"tag": "p", "cls": "", "text": t}  # noqa: E731
        head = lambda t, c="R3": {"tag": "p", "cls": c, "text": t}  # noqa: E731
        body = ([head("Motionerna")] + [para(f"motion {i} " + "x" * 200) for i in range(30)]
                + [head("Utskottets ställningstagande"), head("Elnät", "R4")]
                + [para(f"skäl {i} " + "y" * 200) for i in range(30)]
                + [para("Utskottet avstyrker motionerna.")])
        text = E.render_section({"heading": "H", "box": "B", "res": set(), "body": body}, cap=5_000)
        assert "\n[…]\n## Utskottets ställningstagande\n### Elnät\n" in text
        zones = dict((t, z) for z, t in E.section_lines(text))
        assert zones["Utskottet avstyrker motionerna."] == "position" and "unknown" not in zones.values()

    def test_a_heading_closed_before_the_cut_is_not_repeated(self):
        assert E._open_heads("# H\n## Motionerna\n### Skatt\nm\n## Bakgrund\nb") == ["## Bakgrund"]


class TestValidate:
    def test_a_grounded_record_passes(self):
        assert E.validate_record(_record(), _packet()) == []

    def test_before_may_be_absent(self):
        assert E.validate_record({**_record(), "before": None}, _packet()) == []

    def test_a_sentence_that_is_not_in_the_text_is_refused(self):
        rec = _record()
        rec["yes"]["sources"] = ["Utskottet anser att ett generellt förbud inte är nödvändigt."]
        assert any("yes.sources[0]: not found" in e for e in E.validate_record(rec, _packet()))

    def test_a_sentence_must_lie_inside_one_paragraph(self):
        # Two real sentences, adjacent in the text, quoted as one: neither a
        # reader nor a deep link can find that as a single passage.
        rec = _record()
        rec["yes"]["sources"] = [MOTION_2 + " Utskottet anser att ett generellt förbud inte är motiverat."]
        assert any("not found inside one paragraph" in e for e in E.validate_record(rec, _packet()))

    def test_a_line_may_rest_on_three_sentences_and_no_more(self):
        rec = _record()
        rec["yes"]["sources"] = ["Utskottet anser att ett generellt förbud inte är motiverat.", MOTION_1]
        assert E.validate_record(rec, _packet()) == []
        rec["yes"]["sources"] = []
        assert any("yes.sources: needs one to 3" in e for e in E.validate_record(rec, _packet()))
        rec["yes"]["sources"] = ["Utskottet anser att ett generellt förbud inte är motiverat."] * 2
        assert any("the same sentence twice" in e for e in E.validate_record(rec, _packet()))

    def test_before_cannot_rest_on_the_account_of_a_motion(self):
        # A proposer's description of the law is their case, not the law. The
        # second sentence carries no "motionärerna" — only its place says whose it is.
        for src in (MOTION_1, MOTION_2):
            rec = _record()
            rec["before"]["sources"] = [src]
            assert any("before.sources: rests on the account of a motion" in e for e in E.validate_record(rec, _packet())), src

    def test_the_committee_stating_a_fact_may_name_the_movers(self):
        # "Utskottet kan i likhet med motionärerna konstatera att …" in the
        # committee's own position is the committee establishing it. The same
        # words under "Motionerna" are still the motions, and "motionärerna
        # anser" in the position is still their view.
        own = "Utskottet kan i likhet med motionärerna konstatera att riksdagen 2009 bemyndigade regeringen att sälja bolaget."
        view = "Motionärerna anser att riksdagen 2009 bemyndigade regeringen att sälja bolaget."
        errors = lambda raw, src: E.validate_record(
            {**_record(), "before": {"sv": "Riksdagen bemyndigade 2009 regeringen att sälja bolaget.",
                                     "en": "In 2009 the Riksdag authorised the government to sell the company.",
                                     "sources": [src]}},
            E.build_packet(CASE, E.paragraphs(raw)))
        motion = ["before.sources: rests on the account of a motion, not on the rules in force"]
        position = "Utskottet anser att ett generellt förbud inte är motiverat."
        assert errors(REPORT.replace(position, position + "</p><p>" + own), own) == []
        assert errors(REPORT.replace(position, position + "</p><p>" + view), view) == motion
        assert errors(REPORT.replace(MOTION_1, MOTION_1 + "</p><p>" + own), own) == motion

    def test_the_committee_side_needs_a_sentence_that_is_not_the_motions(self):
        rec = _record()
        rec["yes"]["sources"] = [MOTION_1]
        assert any("yes.sources: none from the committee" in e for e in E.validate_record(rec, _packet()))

    def test_the_committees_own_position_carries_its_side_even_when_it_names_the_motion(self):
        # "…förslaget i motionen avstyrks" is the committee speaking. Reading the
        # motion-voice pattern over the position refused 3 of the first 115
        # records for quoting the committee's own rejection.
        own = "Utskottet finner inte skäl att ställa sig bakom förslaget i motionen om ett förbud."
        raw = REPORT.replace("Utskottet anser att ett generellt förbud inte är motiverat.", own)
        rec = _record()
        rec["yes"]["sources"] = [own, MOTION_1]
        assert E.validate_record(rec, E.build_packet(CASE, E.paragraphs(raw))) == []

    def test_background_that_reports_the_motions_authors_does_not_carry_the_committee_side(self):
        told = "Enligt motionärerna räcker lagens krav inte till för att skydda miljön."
        raw = REPORT.replace("Sedan den 1 juli 2022 gäller ett lämplighetskrav för den som vill bryta.", told)
        rec = {**_record(), "before": None}
        rec["yes"]["sources"] = [told]
        assert any("yes.sources: none from the committee" in e
                   for e in E.validate_record(rec, E.build_packet(CASE, E.paragraphs(raw))))

    def test_the_committee_side_cannot_quote_the_reservation(self):
        rec = _record()
        rec["yes"]["sources"] = list(rec["no"][0]["sources"])
        assert any("yes.sources[0]: not found" in e for e in E.validate_record(rec, _packet()))

    def test_a_counter_proposal_needs_a_sentence_of_its_own(self):
        rec = _record()
        rec["no"][0]["sources"] = [MOTION_1]
        assert any("none from the counter-proposal itself" in e for e in E.validate_record(rec, _packet()))
        rec["no"][0]["sources"] = [MOTION_1, "Vi anser att regeringen bör återkomma med ett förslag om ett nationellt förbud."]
        assert E.validate_record(rec, _packet()) == []

    def test_a_reservation_that_repeats_the_motion_is_still_quoted_from_itself(self):
        # The account of the motions comes first in the text and often carries
        # the same sentence. Taking the first place a sentence is found, the
        # reservation's own words were refused as "the motions" — twice for one
        # vote, the second time after the writer had done what was asked.
        own = "Vi anser att regeringen bör återkomma med ett förslag om ett nationellt förbud."
        raw = REPORT.replace(MOTION_2, "Motionen lyder så här. " + own)
        pk = E.build_packet(CASE, E.paragraphs(raw))
        assert E._zones_of(own, E.section_lines(pk["section"])) == {"motions"}
        assert E.validate_record(_record(), pk) == []

    def test_a_sentence_that_only_introduces_a_list_is_refused(self):
        raw = REPORT.replace("Utskottet anser att ett generellt förbud inte är motiverat.",
                             "Utskottet anser att regeringen bör vidta följande åtgärder:")
        rec = _record()
        rec["yes"]["sources"] = ["Utskottet anser att regeringen bör vidta följande åtgärder:"]
        errors = E.validate_record(rec, E.build_packet(CASE, E.paragraphs(raw)))
        assert any("only introduces a list" in e for e in errors)

    def test_a_line_cannot_say_today(self):
        rec = _record()
        rec["before"]["sv"] = "Den som vill bryta måste i dag visa sig lämplig."
        rec["yes"]["en"] = "No general ban is introduced; the rules stay as they are today."
        errors = E.validate_record(rec, _packet())
        assert any("before.sv: 'i dag'" in e for e in errors) and any("yes.en: 'today'" in e for e in errors)

    def test_a_request_must_say_who_is_asked(self):
        # The misreading the layer exists to prevent: a tillkännagivande told as a ban.
        rec = _record()
        rec["no"][0]["sv"] = "Brytning i alunskiffer förbjuds i hela landet."
        assert any("does not say who is asked" in e for e in E.validate_record(rec, _packet()))

    def test_a_request_may_open_with_who_is_asked(self):
        # "Regeringen ombeds …" is the plain way to write one, and a
        # lowercase-only pattern refused 70 of the first 1,465 records for it.
        rec = _record()
        rec["no"][0]["sv"] = "Regeringen ombeds återkomma med ett förslag om ett nationellt förbud."
        assert not any("who is asked" in e for e in E.validate_record(rec, _packet()))

    def test_a_line_naming_a_party_or_a_result_is_refused(self):
        rec = _record()
        rec["yes"]["en"] = "The Left Party's ban was rejected."
        errors = E.validate_record(rec, _packet())
        assert any("names a party" in e for e in errors) and any("states a result" in e for e in errors)

    def test_before_may_say_what_was_adopted_earlier(self):
        # Refused once as "states a result": a directive "som antogs 2019" is
        # the rule in force, not the outcome of this vote.
        rec = _record()
        rec["before"]["sv"] = "Lämplighetskravet, som antogs 2022, gäller den som vill bryta."
        rec["before"]["en"] = "The suitability requirement, which was adopted in 2022, applies to an applicant."
        assert E.validate_record(rec, _packet()) == []

    def test_the_alternatives_must_be_exactly_the_votes_own(self):
        rec = _record()
        rec["no"][0]["alt_id"] = "res-1"
        assert any(e.startswith("no: alternatives") for e in E.validate_record(rec, _packet()))

    def test_a_date_in_force_must_be_one_the_section_states(self):
        assert any("in_force" in e for e in E.validate_record({**_record(), "in_force": "2026-01-01"}, _packet()))
        assert E.validate_record({**_record(), "in_force": "2022-07-01"}, _packet()) == []


class TestRefused:
    """A record the code checks threw out goes back with the reasons, not blind."""

    @pytest.fixture
    def tree(self, tmp_path, monkeypatch):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        monkeypatch.setattr(E, "build_packets", lambda ids: [_packet() for _ in ids])
        return tmp_path

    def _ingest(self, tree, rec: dict) -> None:
        out = tree / "out"
        out.mkdir(exist_ok=True)
        (out / "a.json").write_text(json.dumps({"cases": [rec]}))
        E.ingest(str(out), model="m")

    def test_the_reasons_are_kept_and_handed_to_the_next_writer(self, tree):
        bad = _record()
        bad["yes"]["sources"] = [MOTION_1]
        self._ingest(tree, bad)
        assert any("none from the committee" in e for e in E.load_refused()["V4"])
        E.prepare(refused=True)
        req = json.loads(next((tree / "interim" / "reqs").glob("*.json")).read_text())
        assert any("none from the committee" in e for e in req["units"][0]["refused"])
        assert "REFUSED by an automatic check" in req["instructions"]

    def test_a_vote_that_then_passes_is_no_longer_waiting(self, tree, capsys):
        bad = _record()
        bad["yes"]["sources"] = [MOTION_1]
        self._ingest(tree, bad)
        self._ingest(tree, _record())
        assert E.load_refused() == {} and "V4" in E.load_effects()
        E.prepare(refused=True)
        assert "nothing refused is waiting" in capsys.readouterr().out

    def test_a_stray_file_in_the_output_directory_does_not_stop_the_ingest(self, tree, capsys):
        # A writer that builds its answer record by record leaves each one
        # beside the result as its own JSON file; so do scripts and notes.
        out = tree / "out"
        out.mkdir()
        (out / "write-0127-r0.json").write_text(json.dumps(_record()))          # one bare record
        (out / "notes.json").write_text("not json at all")
        (out / "z.json").write_text(json.dumps({"cases": [_record(), "stray", {"no": []}]}))
        E.ingest(str(out), model="m")
        text = capsys.readouterr().out
        assert "V4" in E.load_effects() and "1 kept, 0 refused" in text
        assert "skipped write-0127-r0.json" in text and "skipped notes.json" in text and "2 entr(ies)" in text

    def test_our_own_box_marker_is_taken_off_a_quoted_sentence_and_nothing_else_is(self, tree, capsys):
        # The writer is shown the box line as "[Utskottets förslag i korthet] …"
        # and told to copy character for character; 17 records copied the label.
        rec = _record()
        box = next(t for z, t in E.section_lines(_packet()["section"]) if z == "box")
        sentence = box.split(". ")[0] + "."
        rec["yes"]["sources"] = [f"[{E.BOX}] {sentence}"]
        self._ingest(tree, rec)
        assert "REFUSED" not in capsys.readouterr().out
        assert E.load_effects()["V4"]["yes"]["sources"] == [sentence]
        # a marker anywhere else, or any other bracket, is not ours to remove
        assert E._unmark({"yes": {"sources": [f"Se [{E.BOX}] ovan."]}, "no": []})["yes"]["sources"] == [f"Se [{E.BOX}] ovan."]

    def test_a_stored_record_is_held_to_the_checks_as_they_stand(self, tree, capsys):
        # Validated once, at ingest, by the reading of the report that held then.
        self._ingest(tree, _record())
        assert E.revalidate() == {}
        rec = E.load_effects()["V4"]
        rec["yes"]["sources"] = ["Motionerna " + MOTION_1]      # a heading glued to the paragraph under it
        E.cases_path().write_text(json.dumps(rec, ensure_ascii=False) + "\n")
        assert "not found inside one paragraph" in " ".join(E.revalidate()["V4"])
        assert "V4" in E.load_effects()                          # looking changes nothing
        E.revalidate(withdraw=True)
        assert "V4" not in E.load_effects() and "V4" in E.load_refused()
        E.prepare(refused=True)
        req = json.loads(next((tree / "interim" / "reqs").glob("*.json")).read_text())
        assert req["units"][0]["refused"]

    def test_a_first_issue_carries_no_such_note(self, tree):
        E.prepare(only=["V4"])
        req = json.loads(next((tree / "interim" / "reqs").glob("*.json")).read_text())
        assert "refused" not in req["units"][0] and "REFUSED" not in req["instructions"]


class TestRepairIngest:
    """A repair replaces the held lines and nothing else — whatever comes back for the rest."""

    @pytest.fixture
    def tree(self, tmp_path, monkeypatch):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        monkeypatch.setattr(E, "build_packets", lambda ids: [_packet() for _ in ids])
        out = tmp_path / "out"
        out.mkdir()
        (out / "a.json").write_text(json.dumps({"cases": [_record()]}))
        E.ingest(str(out), model="m")
        rec = E.load_effects()["V4"]
        verdicts = _verdicts(rec, yes="adds")
        E.EFFECTS_DIR.mkdir(parents=True, exist_ok=True)
        E.checks_path().write_text("".join(json.dumps(v) + "\n" for v in verdicts.values()))
        return tmp_path

    def _repair(self, tree, rec: dict) -> None:
        out = tree / "fix"
        out.mkdir(exist_ok=True)
        (out / "a.json").write_text(json.dumps({"cases": [rec]}))
        E.ingest(str(out), model="m", repair=True)

    def test_lines_left_empty_by_the_writer_do_not_sink_the_repair(self, tree, capsys):
        # The defect: told the other lines are kept whatever it returns, a
        # writer returned them empty, and the record was refused whole.
        fix = _record()
        fix["yes"] = {"sv": "Inget förbud införs.", "en": "No ban is introduced.",
                      "sources": ["Utskottet anser att ett generellt förbud inte är motiverat."]}
        fix["before"] = None
        fix["no"] = [{"alt_id": "res-2", "sv": "", "en": "", "sources": []}]
        self._repair(tree, fix)
        assert "REFUSED" not in capsys.readouterr().out
        rec = E.load_effects()["V4"]
        assert rec["yes"]["sv"] == "Inget förbud införs."
        assert rec["before"]["sv"] == _record()["before"]["sv"] and rec["no"][0]["sv"] == _record()["no"][0]["sv"]

    def test_a_line_that_had_passed_cannot_be_rewritten_by_a_repair(self, tree):
        fix = _record()
        fix["no"][0]["sv"] = "Riksdagen uppmanar regeringen att förbjuda all gruvdrift."
        self._repair(tree, fix)
        assert E.load_effects()["V4"]["no"][0]["sv"] == _record()["no"][0]["sv"]

    def test_the_held_line_itself_is_still_checked(self, tree, capsys):
        fix = _record()
        fix["yes"]["sources"] = ["En mening som inte står i betänkandet alls, någonstans."]
        self._repair(tree, fix)
        assert "REFUSED" in capsys.readouterr().out
        assert E.load_effects()["V4"]["yes"]["sv"] == _record()["yes"]["sv"]


def _stored() -> dict:
    rec = _record()
    return {"votering_id": "V4", "before": rec["before"], "yes": {"kind": "no_change", **rec["yes"]},
            "no": [{"kind": "request", **rec["no"][0]}], "in_force": None}


CLAIM = {"claim": "Inget förbud införs.", "stated": True}


def _verdicts(rec: dict, **by_slot: str) -> dict:
    """Checks for every line of a stored record: supported unless a slot says otherwise."""
    out = {}
    for slot, _kind, line in E.record_lines(rec):
        key = E.line_key(rec["votering_id"], slot, line)
        out[key] = {"key": key, "verdict": by_slot.get(slot.replace(":", "_").replace("-", "_"), "supported"),
                    "added": [], "en_same": True, "v": E.CHECK_VERSION}
    return out


class TestSupportCheck:
    def test_a_vote_is_publishable_only_when_every_line_passed(self):
        rec = _stored()
        assert E.publishable(rec, _verdicts(rec))
        assert not E.publishable(rec, {})
        assert E.line_state(rec, _verdicts(rec, yes="adds")) == {
            "before": "supported", "yes": "adds", "no:res-2": "supported"}
        assert not E.publishable(rec, _verdicts(rec, no_res_2="not_supported"))

    def test_a_rewritten_line_is_a_line_nobody_has_checked(self):
        # The verdict belongs to the words that were judged, not to the slot.
        rec = _stored()
        checks = _verdicts(rec)
        rec["yes"] = {**rec["yes"], "sv": "Inget generellt förbud införs, och kraven skärps."}
        assert E.line_state(rec, checks)["yes"] == "unchecked" and not E.publishable(rec, checks)
        rec = _stored()
        rec["yes"] = {**rec["yes"], "sources": [MOTION_1]}
        assert E.line_state(rec, checks)["yes"] == "unchecked"

    def test_english_that_says_something_else_holds_the_line(self):
        rec = _stored()
        checks = _verdicts(rec)
        checks[E.line_key("V4", "yes", rec["yes"])]["en_same"] = False
        assert E.line_state(rec, checks)["yes"] == "en_differs"

    @pytest.fixture
    def on_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        monkeypatch.setattr(E, "_votes", lambda ids: {v: ("Förbud mot brytning — Uran", "X") for v in ids})
        (tmp_path / "results").mkdir()
        E.cases_path().write_text(json.dumps(_stored(), ensure_ascii=False) + "\n")
        return tmp_path

    def _requests(self, tree) -> list[dict]:
        return [i for f in sorted((tree / "interim" / "check").glob("batch-*.json"))
                for i in json.loads(f.read_text())["items"]]

    def test_the_checker_is_shown_the_line_its_sentences_and_the_heading_and_nothing_else(self, on_file):
        E.check_prepare()
        items = self._requests(on_file)
        assert [set(i) for i in items] == [{"id", "frame", "subject", "line_sv", "line_en", "sources"}] * 3
        assert items[1]["frame"] == E.FRAMES["no_change"] and items[2]["frame"] == E.FRAMES["request"]
        # The heading is all it learns of the vote: version 1 gave it nothing,
        # held some lines for naming what the vote was about, and passed others.
        assert {i["subject"] for i in items} == {"Förbud mot brytning — Uran"}
        blob = json.dumps(items, ensure_ascii=False)
        assert "Reservation" not in blob and "NU7" not in blob and "lämplighetskrav" in blob

    def test_the_heading_is_given_as_a_name_and_a_view_is_not_a_fact(self):
        # Both rules live in the instructions and nowhere else; a rewrite that
        # drops either goes back to the reading version 1 gave.
        assert "`subject`" in E.CHECK_INSTRUCTIONS and "Only the name is given" in E.CHECK_INSTRUCTIONS
        assert "somebody's view" in E.CHECK_INSTRUCTIONS and "utskottet anser att" in E.CHECK_INSTRUCTIONS
        assert "utskottet anser att" in E.INSTRUCTIONS

    def test_a_verdict_reached_under_an_earlier_reading_is_no_verdict(self, on_file):
        rec = _stored()
        old = {k: {kk: vv for kk, vv in v.items() if kk != "v"} for k, v in _verdicts(rec).items()}
        E.checks_path().write_text("".join(json.dumps(v) + "\n" for v in old.values()))
        assert E.load_checks() == {} and len(E.load_checks(every_version=True)) == 3
        assert not E.publishable(rec, E.load_checks())
        E.check_prepare()
        assert len(self._requests(on_file)) == 3  # every line goes out again

    def test_reading_a_line_again_replaces_the_earlier_verdict_and_leaves_the_others(self, on_file):
        rec = _stored()
        old = {k: {kk: vv for kk, vv in v.items() if kk != "v"} for k, v in _verdicts(rec).items()}
        E.checks_path().write_text("".join(json.dumps(v) + "\n" for v in old.values()))
        keys = [E.line_key("V4", slot, line) for slot, _k, line in E.record_lines(rec)]
        (on_file / "out").mkdir()
        (on_file / "out" / "a.json").write_text(json.dumps({"items": [
            {"id": keys[0], "claims": [CLAIM], "added": [], "verdict": "supported", "en_same": True}]}))
        E.check_ingest(str(on_file / "out"), model="m", unguarded=True)
        every = E.load_checks(every_version=True)
        assert set(E.load_checks()) == {keys[0]} and set(every) == set(keys)
        assert every[keys[0]]["v"] == E.CHECK_VERSION and "v" not in every[keys[1]]

    def test_a_repair_is_told_to_keep_plain_words(self):
        assert "plain words" in E.REPAIR_NOTE and "ATK-kameror" in E.REPAIR_NOTE

    def test_verdicts_are_stored_for_lines_still_on_file_and_a_pass_with_additions_is_not_a_pass(self, tmp_path, monkeypatch):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        (tmp_path / "results").mkdir()
        rec = _stored()
        E.cases_path().write_text(json.dumps(rec, ensure_ascii=False) + "\n")
        keys = [E.line_key("V4", slot, line) for slot, _k, line in E.record_lines(rec)]
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "a.json").write_text(json.dumps({"items": [
            {"id": keys[0], "claims": [CLAIM], "added": [], "verdict": "supported", "en_same": True},
            {"id": keys[1], "claims": [CLAIM], "added": ["och kraven skärps"], "verdict": "supported", "en_same": True},
            {"id": "V4:yes:000000000000", "claims": [CLAIM], "added": [], "verdict": "supported", "en_same": True},
            {"id": keys[2], "claims": [CLAIM], "added": [], "verdict": "fine", "en_same": True},
        ]}, ensure_ascii=False))
        E.check_ingest(str(tmp_path / "out"), model="m", unguarded=True)
        checks = E.load_checks()
        assert set(checks) == set(keys[:2])
        assert checks[keys[0]]["verdict"] == "supported" and checks[keys[1]]["verdict"] == "adds"
        assert E.line_state(rec, checks) == {"before": "supported", "yes": "adds", "no:res-2": "unchecked"}

    def test_every_kind_has_a_frame_for_the_checker(self):
        assert set(E.FRAMES) == set(E.KINDS) | {"before"}

    def test_a_verdict_has_to_show_its_work(self, on_file, capsys):
        # `supported` with no claims is a stamp, and `supported` beside a claim
        # marked as not stated contradicts itself.
        rec = _stored()
        keys = [E.line_key("V4", slot, line) for slot, _k, line in E.record_lines(rec)]
        (on_file / "out").mkdir()
        (on_file / "out" / "a.json").write_text(json.dumps({"items": [
            {"id": keys[0], "claims": [], "added": [], "verdict": "supported", "en_same": True},
            {"id": keys[1], "claims": [CLAIM, {"claim": "kraven skärps", "stated": False}], "added": [],
             "verdict": "supported", "en_same": True},
            {"id": keys[2], "claims": [CLAIM], "added": [], "verdict": "supported", "en_same": True},
        ]}, ensure_ascii=False))
        E.check_ingest(str(on_file / "out"), model="m", unguarded=True)
        checks = E.load_checks()
        assert keys[0] not in checks and "malformed" in capsys.readouterr().out
        assert checks[keys[1]]["verdict"] == "adds" and checks[keys[1]]["added"] == ["kraven skärps"]
        assert checks[keys[2]]["verdict"] == "supported"


class TestPlantedLines:
    """A checker that stamps its whole file `supported` is caught by lines that cannot be.

    Not a thought experiment: on the first run of this pass as a workflow, one
    checker of ten wrote a script that marked all sixty of its items supported
    and reported sixty judged.
    """

    OTHER = {
        "votering_id": "V9", "before": None,
        "yes": {"kind": "law", "sv": "Hyresgäster får rätt att hyra ut i andra hand i två år.",
                "en": "Tenants get the right to sublet for two years.",
                "sources": ["Utskottet föreslår att en hyresgäst ska få upplåta sin lägenhet i andra hand i två år."]},
        "no": [], "in_force": None,
    }

    @pytest.fixture
    def tree(self, tmp_path, monkeypatch):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        monkeypatch.setattr(E, "_votes", lambda ids: {
            v: (("Förbud mot brytning — Uran", "X") if v == "V4" else ("Andrahandsuthyrning — Hyresrätt", "Y"))
            for v in ids})
        (tmp_path / "results").mkdir()
        E.cases_path().write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in (_stored(), self.OTHER)))
        E.check_prepare()
        return tmp_path

    def _request(self, tree) -> tuple[str, list[dict], list[str]]:
        f = next((tree / "interim" / "check").glob("batch-*.json"))
        return f.name, json.loads(f.read_text())["items"], E.load_canaries()[f.name]

    def _answer(self, tree, name: str, items: list[dict], verdict_of) -> None:
        (tree / "out").mkdir(exist_ok=True)
        (tree / "out" / name).write_text(json.dumps({"items": [
            {"id": i["id"], "claims": [{"claim": i["line_sv"], "stated": verdict_of(i) == "supported"}],
             "added": [], "verdict": verdict_of(i), "en_same": True} for i in items]}, ensure_ascii=False))
        E.check_ingest(str(tree / "out"), model="m")

    def test_a_planted_line_is_a_real_line_with_another_reports_sentences(self, tree):
        name, items, planted = self._request(tree)
        assert len(items) == 4 + len(planted) and len(planted) == 1
        fake = next(i for i in items if i["id"] in planted)
        real = {i["line_sv"]: i for i in items if i["id"] not in planted}
        own = real[fake["line_sv"]]
        assert fake["sources"] != own["sources"] and fake["subject"] == own["subject"] and fake["frame"] == own["frame"]
        # …and those sentences are another vote's, from another report
        assert any(fake["sources"] == i["sources"] and i["subject"] != fake["subject"] for i in real.values())
        # shaped and keyed like the lines around it; nothing marks it
        assert set(fake) == set(own) and fake["id"].split(":")[:2] == own["id"].split(":")[:2]
        assert "planted" in E.CHECK_INSTRUCTIONS

    def test_the_planted_sentences_share_no_long_word_with_the_line(self, tree):
        # Two reports on defence both speak of nuclear weapons; sentences from
        # one half-state a line about the other, and a careful reader may pass it.
        name, items, planted = self._request(tree)
        fake = next(i for i in items if i["id"] in planted)
        assert not E._long_words(fake["line_sv"]) & E._long_words(" ".join(fake["sources"]))

    def test_a_file_that_passes_one_is_refused_whole(self, tree, capsys):
        name, items, planted = self._request(tree)
        self._answer(tree, name, items, lambda i: "supported")
        assert E.load_checks() == {} and "REFUSED" in capsys.readouterr().out
        E.check_prepare()  # every line goes out again
        assert len(list((tree / "interim" / "check").glob("batch-*.json"))) == 2

    def test_a_file_that_skips_one_is_refused_too(self, tree):
        name, items, planted = self._request(tree)
        self._answer(tree, name, [i for i in items if i["id"] not in planted], lambda i: "supported")
        assert E.load_checks() == {}

    def test_a_file_that_holds_it_is_stored_without_it(self, tree, capsys):
        name, items, planted = self._request(tree)
        self._answer(tree, name, items, lambda i: "not_supported" if i["id"] in planted else "supported")
        checks = E.load_checks()
        assert len(checks) == 4 and not set(planted) & set(checks)
        assert "4 verdicts stored, 0 for lines no longer on file" in capsys.readouterr().out
        assert all(E.publishable(r, checks) for r in E.load_effects().values())

    def test_a_file_nobody_planted_anything_in_is_refused_unless_asked_for(self, tree, capsys):
        name, items, planted = self._request(tree)
        real = [i for i in items if i["id"] not in planted]
        (tree / "out").mkdir()
        (tree / "out" / "elsewhere.json").write_text(json.dumps({"items": [
            {"id": i["id"], "claims": [CLAIM], "added": [], "verdict": "supported", "en_same": True} for i in real]}))
        E.check_ingest(str(tree / "out"), model="m")
        assert E.load_checks() == {} and "no record" in capsys.readouterr().out
        E.check_ingest(str(tree / "out"), model="m", unguarded=True)
        assert len(E.load_checks()) == 4

    def test_a_file_filled_in_by_a_loop_is_refused_even_when_it_caught_the_planted_lines(self, tmp_path, monkeypatch, capsys):
        # The second corner cut: the checker read its file, found both planted
        # lines, and filled the rest in with one claim each — the whole line.
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        (tmp_path / "results").mkdir()
        recs = [{**self.OTHER, "votering_id": f"V{n}",
                 "yes": {**self.OTHER["yes"], "sv": f"Hyresgäster får rätt att hyra ut i andra hand i {n} år."}}
                for n in range(20)]
        E.cases_path().write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
        keys = {E.line_key(r["votering_id"], "yes", r["yes"]): r["yes"]["sv"] for r in recs}
        (tmp_path / "out").mkdir()

        def answer(claims_of) -> None:
            (tmp_path / "out" / "a.json").write_text(json.dumps({"items": [
                {"id": k, "claims": claims_of(sv), "added": [], "verdict": "supported", "en_same": True}
                for k, sv in keys.items()]}, ensure_ascii=False))
            E.check_ingest(str(tmp_path / "out"), model="m", unguarded=True)

        answer(lambda sv: [{"claim": sv, "stated": True}])
        assert E.load_checks() == {} and "filled in by a loop" in capsys.readouterr().out
        # judged line by line, some lines are one statement and most are not
        answer(lambda sv: [{"claim": sv, "stated": True}] if sv.endswith(" 3 år.") else
               [{"claim": "Hyresgäster får rätt att hyra ut i andra hand", "stated": True},
                {"claim": sv.split(" i ")[-1], "stated": True}])
        assert len(E.load_checks()) == 20

    def test_a_second_reading_counts_disagreement_and_stores_nothing(self, tree, capsys):
        name, items, planted = self._request(tree)
        self._answer(tree, name, items, lambda i: "not_supported" if i["id"] in planted else "supported")
        before = E.checks_path().read_text()
        E.audit_prepare(sample=3, per_request=20, name="audit-t")
        req = next((tree / "interim" / "audit").glob("audit-t-*.json"))
        asked = json.loads(req.read_text())["items"]
        fake = set(E.load_canaries()[req.name])
        assert len(asked) == 3 + len(fake) and len(fake) == 1
        real = [i for i in asked if i["id"] not in fake]
        (tree / "second").mkdir()
        (tree / "second" / req.name).write_text(json.dumps({"items": [
            {"id": i["id"], "claims": [{"claim": i["line_sv"], "stated": i["id"] not in fake and i is not real[0]}],
             "added": [], "en_same": True,
             "verdict": "not_supported" if i["id"] in fake else "adds" if i is real[0] else "supported"}
            for i in asked]}, ensure_ascii=False))
        result = E.audit_report(str(tree / "second"))
        assert (result["read"], result["agree"], len(result["differs"])) == (3, 2, 1)
        assert result["differs"][0]["key"] == real[0]["id"] and E.checks_path().read_text() == before
        # the same name draws the same lines
        E.audit_prepare(sample=3, per_request=20, name="audit-t")
        assert json.loads(req.read_text())["items"] == asked
        # asked to, a hold overrules the pass — and only a hold is ever stored
        vid = real[0]["id"].split(":")[0]
        assert E.publishable(E.load_effects()[vid], E.load_checks())
        E.audit_report(str(tree / "second"), apply=True, model="m")
        checks = E.load_checks()
        assert checks[real[0]["id"]]["verdict"] == "adds" and checks[real[0]["id"]]["second_reading"]
        assert not E.publishable(E.load_effects()[vid], checks)
        assert sum(1 for c in checks.values() if c.get("second_reading")) == 1

    def test_one_report_on_file_plants_nothing_and_says_so(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(E, "EFFECTS_DIR", tmp_path / "results")
        monkeypatch.setattr(E, "INTERIM", tmp_path / "interim")
        monkeypatch.setattr(E, "_votes", lambda ids: {v: ("Förbud mot brytning — Uran", "X") for v in ids})
        (tmp_path / "results").mkdir()
        E.cases_path().write_text(json.dumps(_stored(), ensure_ascii=False) + "\n")
        E.check_prepare()
        assert "0 planted" in capsys.readouterr().out and list(E.load_canaries().values()) == [[]]


class TestFragment:
    """The words a quoted sentence's link to the Riksdag's report is built from."""

    SENT = "Sedan den 1 juli 2022 gäller ett lämplighetskrav för den som vill bryta i alunskiffer."

    def _frag(self, *paragraphs_html: str, source: str | None = None):
        text = report(*(f"<p>{h}</p>" for h in paragraphs_html))
        return E.fragment_for(source or self.SENT, E.paragraphs(text), E.page_text(text))

    def test_a_plain_sentence_opens_on_its_first_words_and_closes_on_its_last(self):
        assert self._frag(self.SENT) == ["Sedan den 1 juli 2022", "vill bryta i alunskiffer."]

    def test_a_short_sentence_is_its_own_fragment(self):
        assert self._frag("Riksdagen avslår regeringens förslag.", source="Riksdagen avslår regeringens förslag.") \
            == ["Riksdagen avslår regeringens förslag."]

    def test_a_soft_hyphen_in_the_middle_does_not_matter(self):
        assert self._frag(self.SENT.replace("lämplighetskrav", "lämplighets&#xad;krav")) \
            == ["Sedan den 1 juli 2022", "vill bryta i alunskiffer."]

    def test_a_soft_hyphen_in_the_last_word_moves_the_close_to_the_words_before_it(self):
        # The first cut tried the last four words, found one broken, and gave
        # the sentence no link at all: one quoted sentence in ten.
        assert self._frag(self.SENT.replace("alunskiffer", "alun&#xad;skiffer")) \
            == ["Sedan den 1 juli 2022", "som vill bryta i"]

    def test_a_no_break_space_in_the_opening_moves_it_past_the_date(self):
        assert self._frag(self.SENT.replace("1 juli", "1&#160;juli")) \
            == ["2022 gäller ett lämplighetskrav för", "vill bryta i alunskiffer."]

    def test_the_words_are_the_pages_own_characters(self):
        for frag in (self._frag(self.SENT.replace("alunskiffer", "alun&#xad;skiffer")),
                     self._frag(self.SENT.replace("1 juli", "1&#160;juli"))):
            assert all("\u00ad" not in part and "\u00a0" not in part and part in self.SENT for part in frag)

    def test_an_opening_that_occurs_earlier_on_the_page_is_not_used(self):
        # A browser stops at the first place the opening words occur. Built from
        # "Utskottet föreslår att riksdagen antar", the link to the third such
        # sentence opens the report at the first.
        first = "Utskottet föreslår att riksdagen antar regeringens förslag till lag om ändring i miljöbalken."
        ours = "Utskottet föreslår att riksdagen antar regeringens förslag till lag om ändring i minerallagen i dag."
        frag = self._frag(first, ours, source=ours)
        page = E.page_text(report(f"<p>{first}</p>", f"<p>{ours}</p>"))
        # The two share their first twelve words, so the opening comes from further in.
        assert frag == ["lag om ändring i minerallagen", "i dag."]
        assert page.find(frag[0]) > page.find(ours)

    def test_a_close_that_occurs_before_this_sentences_own_is_not_used(self):
        # After the opening, a browser takes the first place the closing words
        # occur. "gälla i hela landet" closes the first clause too, so the close
        # moves in until it is words only the end of the sentence has.
        ours = ("Regeringen föreslår att en ny lag ska gälla i hela landet, "
                "och kommunerna menar att den bör gälla i hela landet")
        assert self._frag(ours, source=ours) == ["Regeringen föreslår att en ny", "bör gälla i hela"]

    def test_an_earlier_occurrence_outside_any_paragraph_still_counts(self):
        # `paragraphs()` does not read a bare table cell; the browser does.
        text = report("<table><tr><td>Sedan den 1 juli 2022</td></tr></table>", f"<p>{self.SENT}</p>")
        frag = E.fragment_for(self.SENT, E.paragraphs(text), E.page_text(text))
        assert frag is not None and frag[0] != "Sedan den 1 juli 2022"

    def test_a_sentence_with_no_usable_words_gets_no_link(self):
        broken = "Det&#160;gäller&#160;alla&#160;som&#160;vill&#160;bryta&#160;i&#160;alun&#xad;skiffer&#160;i&#160;landet."
        assert self._frag(broken, source="Det gäller alla som vill bryta i alunskiffer i landet.") is None

    def test_a_sentence_the_report_does_not_hold_gets_no_link(self):
        assert E.fragment_for(self.SENT, [], "") is None
        assert self._frag("Något annat står här i stället.") is None


needs_data = pytest.mark.skipif(
    not (PROCESSED_DIR / "cases.parquet").exists() or not (RAW_DIR / "betankande").is_dir(),
    reason="needs cases.parquet and the local report cache",
)


@pytest.fixture(scope="module")
def packets():
    """The parser against all 883 reports of 2022–2026."""
    import polars as pl

    from aidag.reservations import fetch_fulltext

    out, parsed = [], {}
    for case in pl.read_parquet(PROCESSED_DIR / "cases.parquet").to_dicts():
        if case["dok_id"] not in parsed:
            parsed[case["dok_id"]] = E.paragraphs(fetch_fulltext(case["dok_id"]))
        out.append(E.build_packet(case, parsed[case["dok_id"]]))
    return out


@needs_data
class TestCorpus:
    def test_no_vote_is_tied_to_a_reservation_on_another_point(self, packets):
        wrong = [p["bet"] for p in packets if any("reservation is on punkt" in f for f in p["flags"])]
        assert wrong == []

    def test_nearly_every_vote_finds_its_section(self, packets):
        assert sum(1 for p in packets if not p["section"]) <= 1

    def test_nine_counter_proposals_in_ten_are_requests(self, packets):
        kinds = [n["kind"] for p in packets for n in p["no"]]
        assert kinds.count("request") / len(kinds) > 0.88
        assert kinds.count("other") <= 20  # the 19 whose reservation text is not recovered

    def test_nine_votes_in_ten_are_a_yes_to_rejecting_motions(self, packets):
        assert sum(1 for p in packets if p["yes"]["kind"] == "no_change") / len(packets) > 0.88

// "Before the vote / Yes means / No means" — the committed export, checked from
// the site's side.
//
// The pipeline validates each line against the committee report before it is
// stored, and exports a vote only when a second reader has confirmed every line
// against its quoted sentences (`uv run pytest tests/test_effects.py`). What it
// cannot see is the site: a kind with no label renders as a raw key, a
// counter-proposal the page cannot name renders without saying whose it is, and
// the deep link to a quoted sentence is built here, in TypeScript.
import test from 'node:test';
import assert from 'node:assert/strict';

const { getEffects, getCase, getIndex, fragmentOf, EFFECT_KINDS } = await import('../src/lib/data.ts');
const { ui } = await import('../src/i18n/ui.ts');

const effects = getEffects();
const ids = Object.keys(effects);
const linesOf = (fx) => [fx.before, fx.yes, ...fx.no].filter(Boolean);

test('every kind the pipeline can emit has a label in both languages', () => {
  for (const lang of ['sv', 'en']) {
    for (const k of EFFECT_KINDS) assert.ok(ui[lang][`fx.kind.${k}`], `${lang}: fx.kind.${k}`);
  }
});

test('every row belongs to an exported vote and uses a known kind', () => {
  const votes = new Set(getIndex().map((r) => r.id));
  for (const id of ids) {
    const fx = effects[id];
    assert.ok(votes.has(id), `${id} is not an exported vote`);
    for (const side of [fx.yes, ...fx.no]) assert.ok(EFFECT_KINDS.includes(side.kind), `${id}: kind "${side.kind}"`);
  }
});

test('every line is there in both languages and rests on one to three quoted sentences', () => {
  for (const id of ids) {
    for (const line of linesOf(effects[id])) {
      assert.ok(line.sv.trim() && line.en.trim(), `${id}: a line missing in one language`);
      assert.ok(line.sources.length >= 1 && line.sources.length <= 3, `${id}: ${line.sources.length} quoted sentences`);
      for (const s of line.sources) {
        assert.ok(s.text.trim().length >= 25, `${id}: a quoted sentence too short to be one`);
        assert.ok(s.frag === null || Array.isArray(s.frag), `${id}: a quoted sentence without its link words`);
        assert.ok(!s.text.trim().endsWith(':'), `${id}: a quoted sentence that only introduces a list`);
      }
    }
  }
});

test('no line says "today": it is read years after the vote', () => {
  const now = /\b(i dag|idag|i nuläget|numera|för närvarande|today|currently|at present|nowadays)\b/i;
  for (const id of ids) {
    for (const line of linesOf(effects[id])) {
      assert.doesNotMatch(line.sv, now, `${id}: ${line.sv}`);
      assert.doesNotMatch(line.en, now, `${id}: ${line.en}`);
    }
  }
});

test('each counter-proposal is one the vote page already names', () => {
  for (const id of ids) {
    const alts = new Set(getCase(id).alternatives.map((a) => a.alt_id));
    for (const n of effects[id].no) assert.ok(alts.has(n.alt_id), `${id}: ${n.alt_id} is not an alternative of this vote`);
  }
});

test('a request never reads as the thing itself being decided', () => {
  // The misreading this card exists to prevent. The pipeline refuses such a
  // line; this holds the committed file to the same rule.
  for (const id of ids) {
    const fx = effects[id];
    for (const side of [fx.yes, ...fx.no]) {
      if (side.kind === 'request') assert.match(side.sv, /regeringen|riksdagsstyrelsen/i, `${id}: a request that does not say who is asked`);
    }
  }
});

test('a link to the report is built from words of the quoted sentence, in order', () => {
  // The pipeline chooses the words against the published page (soft hyphens,
  // first occurrence — effects.fragment_for) and the site only encodes them. So
  // what can go wrong here is the hand-over: words that are not the sentence's
  // own, a close that comes before its opening, or an encoding the browser
  // reads as something else (a trailing hyphen is a prefix marker).
  let linked = 0, all = 0;
  for (const id of ids) {
    assert.ok(getCase(id).fulltext_url, `${id}: no report to link to`);
    for (const line of linesOf(effects[id])) {
      for (const s of line.sources) {
        all++;
        if (s.frag === null) continue;
        linked++;
        assert.ok(s.frag.length === 1 || s.frag.length === 2, `${id}: ${s.frag.length} parts`);
        const at = s.frag.map((part) => s.text.indexOf(part));
        assert.ok(at.every((i) => i >= 0), `${id}: not the sentence's own words: ${s.frag.join(' | ')}`);
        if (s.frag.length === 2) {
          assert.ok(s.text.lastIndexOf(s.frag[1]) >= at[0] + s.frag[0].length, `${id}: the close overlaps the opening`);
        }
        for (const part of s.frag) assert.doesNotMatch(part, /[\u00ad\u00a0]/, `${id}: a character the clean sentence does not have`);
        const encoded = fragmentOf(s.frag);
        assert.doesNotMatch(encoded, /-/, `${id}: a literal hyphen in the directive`);
        assert.deepEqual(encoded.split(',').map((x) => decodeURIComponent(x)), s.frag, `${id}: ${s.text.slice(0, 60)}`);
      }
    }
  }
  // 98.8% on the first 220 votes; the old fixed-position rule gave 90%.
  assert.ok(linked / all > 0.95, `${linked} of ${all} quoted sentences have a link`);
});

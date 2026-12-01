import type { APIRoute } from 'astro';
import { getMeta } from '../../../lib/data';
import { decisionsOfTerm, termsWithVotes } from '../../../lib/votes';

/**
 * The vote browser's index: /data/votes/<term>.<lang>.json.
 *
 * One file per term and language, so the browser loads only the term it is
 * showing and only the titles it will draw — the old single index carried both
 * languages of every row for every visitor. Built from the same derivation as
 * the static pages (`lib/votes.ts`), so a title or a count here cannot disagree
 * with the page it links to.
 *
 * Rows are positional arrays to keep it small; the shape is documented where it
 * is read, in CaseBrowser.astro.
 *
 *   d: [dok_id, bet, datum, utskott, area, kind, title]
 *   v: [id, decision index, punkt, title, ja, nej, miss[], missx[], flip, hasAi, search]
 */
const LANGS = ['sv', 'en'] as const;

export function getStaticPaths() {
  return [...termsWithVotes()].flatMap((term) =>
    LANGS.map((lang) => ({ params: { file: `${term}.${lang}` }, props: { term, lang } })),
  );
}

export const GET: APIRoute = ({ props }) => {
  const { term, lang } = props as { term: string; lang: (typeof LANGS)[number] };
  const decisions = decisionsOfTerm(term);
  const d = decisions.map((x) => [x.dok_id, x.bet, x.datum, x.utskott, x.area ?? '', x.kind, x.title[lang] || x.title.sv]);
  const v = decisions.flatMap((x, i) =>
    x.votes.map((r) => [
      r.id, i, r.punkt, r.title[lang] || r.title.sv, r.ja, r.nej,
      r.miss, r.missx, r.flip ? 1 : 0, r.hasAi ? 1 : 0, r.search,
    ]),
  );
  const areas = Object.fromEntries(
    Object.entries(getMeta().policy_areas ?? {}).map(([code, l]) => [code, l[lang]]),
  );
  return new Response(JSON.stringify({ term, lang, areas, d, v }), {
    headers: { 'Content-Type': 'application/json' },
  });
};

/**
 * Topic (policy-area) URL slugs.
 *
 * The data keys a topic by a stable code (`education`); a URL should read in the
 * page's own language (`/amne/utbildning/`, `/en/topics/education/`). This is the
 * one table that maps between the three. It has no imports on purpose:
 * `i18n/ui.ts` pulls it in to localise paths, and `astro.config.mjs` loads that
 * file before any of the site's data exists.
 *
 * A code missing here has no page — `tests/terms.test.mjs` fails if the export
 * ever carries a policy area this table does not name.
 */
export const TOPIC_SLUGS: Record<string, { sv: string; en: string }> = {
  labor: { sv: 'arbetsmarknad', en: 'labour-market' },
  civil: { sv: 'civilratt-och-bostader', en: 'civil-law-housing' },
  finance: { sv: 'ekonomi-och-finans', en: 'economy-finance' },
  defense: { sv: 'forsvar', en: 'defence' },
  justice: { sv: 'rattsvasende', en: 'justice' },
  culture: { sv: 'kultur', en: 'culture' },
  constitution: { sv: 'konstitution', en: 'constitution' },
  environment: { sv: 'miljo-och-jordbruk', en: 'environment-agriculture' },
  business: { sv: 'naringsliv-och-energi', en: 'business-energy' },
  migration: { sv: 'migration-och-socialforsakring', en: 'migration-social-insurance' },
  tax: { sv: 'skatter', en: 'taxation' },
  health: { sv: 'halsa-och-socialtjanst', en: 'health-social-services' },
  transport: { sv: 'transport-och-infrastruktur', en: 'transport-infrastructure' },
  education: { sv: 'utbildning', en: 'education' },
  foreign: { sv: 'utrikes', en: 'foreign-affairs' },
  ovrigt: { sv: 'ovrigt', en: 'other' },
};

/** Canonical (Swedish) slug for a policy-area code. */
export const topicSlug = (code: string): string | null => TOPIC_SLUGS[code]?.sv ?? null;

/** Policy-area code for a canonical (Swedish) slug. */
export function topicCode(svSlug: string): string | null {
  for (const [code, s] of Object.entries(TOPIC_SLUGS)) if (s.sv === svSlug) return code;
  return null;
}

/** sv slug → en slug and back, for path localisation. Unknown slugs pass through. */
export function topicSlugTo(lang: 'sv' | 'en', slug: string): string {
  const from = lang === 'en' ? 'sv' : 'en';
  for (const s of Object.values(TOPIC_SLUGS)) if (s[from] === slug) return s[lang];
  return slug;
}

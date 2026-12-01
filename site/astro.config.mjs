// @ts-check
import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

import { localizedSlugs, canonicalSlugs } from './src/i18n/ui.ts';
import { siteLastmod } from './src/lib/lastmod.ts';

// null when the date can't be established — the sitemap then omits <lastmod>
// rather than publish a guess Google would learn to distrust.
const LASTMOD = siteLastmod();

const SITE = (process.env.SITE_URL ?? 'https://airiksdagen.se').replace(/\/$/, '');

/** Pair every URL with its counterpart. @astrojs/sitemap's own `i18n` option
 * keys locales off a path segment, so with prefixDefaultLocale:false it can
 * only ever match the Swedish root — hence building the alternates here. */
function alternates(url) {
  const p = new URL(url).pathname;
  const isEn = p === '/en' || p === '/en/' || p.startsWith('/en/');
  const svPath = isEn ? canonicalSlugs(p.slice(3) || '/') : p;
  const enPath = `/en${localizedSlugs('en', svPath)}`;
  // Language-only codes, matching the <link rel="alternate"> tags Base.astro
  // emits: Google merges the sitemap and in-page annotations, so `sv-SE`/`en-US`
  // here against `sv`/`en` there reads as two conflicting sets. Language-only is
  // also the truthful target — the English version is for English speakers, not
  // for the US. x-default mirrors the page tags and points at the Swedish original.
  return [
    { lang: 'sv', url: `${SITE}${svPath}` },
    { lang: 'en', url: `${SITE}${enPath}` },
    { lang: 'x-default', url: `${SITE}${svPath}` },
  ];
}

export default defineConfig({
  site: process.env.SITE_URL ?? 'https://airiksdagen.se',
  base: process.env.SITE_BASE ?? '/',
  output: 'static',
  integrations: [
    sitemap({
      // /embed/* are noindex iframe widgets that duplicate the case pages.
      // Listing noindex URLs in a sitemap is a contradiction Search Console
      // reports as "Submitted URL marked noindex", so keep them out.
      //
      // The term-less /analys/ is the default term's analysis under a second
      // address: it declares /analys/<term>/ as its canonical, and a sitemap
      // that lists a URL which points away from itself is the same
      // contradiction. The termed page is listed; this one is not.
      filter: (page) => !page.includes('/embed/') && !/\/(analys|en\/analysis)\/$/.test(new URL(page).pathname),
      ...(LASTMOD ? { lastmod: new Date(LASTMOD) } : {}),
      serialize: (item) => ({ ...item, links: alternates(item.url) }),
    }),
  ],
  i18n: {
    defaultLocale: 'sv',
    locales: ['sv', 'en'],
    routing: {
      prefixDefaultLocale: false,
    },
  },
  build: {
    concurrency: 4,
  },
});

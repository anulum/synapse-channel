// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — cockpit locale selection and message formatting

import {
  ENGLISH,
  type Catalogue,
  type MessageKey,
} from "./i18n/catalogues/english";
import { FRENCH } from "./i18n/catalogues/french";
import { GERMAN } from "./i18n/catalogues/german";
import { SLOVAK } from "./i18n/catalogues/slovak";
import { SPANISH } from "./i18n/catalogues/spanish";

export const SUPPORTED_LOCALES = ["en", "sk", "de", "es", "fr"] as const;
export type CockpitLocale = (typeof SUPPORTED_LOCALES)[number];
export type { MessageKey };

export const LOCALE_PREFERENCE_KEY = "cockpit-locale";

export const CATALOGUES: Readonly<Record<CockpitLocale, Catalogue>> = {
  en: ENGLISH,
  sk: SLOVAK,
  de: GERMAN,
  es: SPANISH,
  fr: FRENCH,
};

function normaliseLocale(candidate: string): CockpitLocale | null {
  const base = candidate.trim().toLowerCase().split("-")[0];
  return base === "en" || base === "sk" || base === "de" || base === "es" || base === "fr"
    ? base
    : null;
}

export function resolveLocale(
  search: string,
  stored: string | null,
  browserLanguages: readonly string[],
): CockpitLocale {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const explicit = normaliseLocale(params.get("lang") ?? "");
  if (explicit !== null) return explicit;
  const preferred = normaliseLocale(stored ?? "");
  if (preferred !== null) return preferred;
  for (const candidate of browserLanguages) {
    const locale = normaliseLocale(candidate);
    if (locale !== null) return locale;
  }
  return "en";
}

export function searchWithLocale(search: string, locale: CockpitLocale): string {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  params.set("lang", locale);
  return `?${params.toString()}`;
}

export function formatMessage(
  locale: CockpitLocale,
  key: MessageKey,
  values: Readonly<Record<string, string | number>> = {},
): string {
  return formatCatalogueMessage(CATALOGUES[locale], key, values);
}

export type PluralCategory = "zero" | "one" | "two" | "few" | "many" | "other";

export interface PluralForms {
  readonly one: string;
  readonly few?: string;
  readonly many?: string;
  readonly other: string;
}

export type PluralKey =
  | "fleet.summary.identities"
  | "fleet.summary.messages"
  | "fleet.summary.troubledLinks"
  | "fleet.detail.identities"
  | "fleet.detail.claims"
  | "fleet.flow.flowCount";

export const PLURAL_CATALOGUES: Readonly<Record<CockpitLocale, Readonly<Record<PluralKey, PluralForms>>>> = {
  en: {
    "fleet.summary.identities": { one: "{count} identity", other: "{count} identities" },
    "fleet.summary.messages": { one: "{count} message", other: "{count} messages" },
    "fleet.summary.troubledLinks": { one: "{count} troubled link", other: "{count} troubled links" },
    "fleet.detail.identities": { one: "{count} identity", other: "{count} identities" },
    "fleet.detail.claims": { one: "{count} claim", other: "{count} claims" },
    "fleet.flow.flowCount": { one: "{count} flow", other: "{count} flows" },
  },
  sk: {
    "fleet.summary.identities": {
      one: "{count} identita",
      few: "{count} identity",
      many: "{count} identity",
      other: "{count} identít",
    },
    "fleet.summary.messages": {
      one: "{count} správa",
      few: "{count} správy",
      many: "{count} správy",
      other: "{count} správ",
    },
    "fleet.summary.troubledLinks": {
      one: "{count} problematické spojenie",
      few: "{count} problematické spojenia",
      many: "{count} problematického spojenia",
      other: "{count} problematických spojení",
    },
    "fleet.detail.identities": {
      one: "{count} identita",
      few: "{count} identity",
      many: "{count} identity",
      other: "{count} identít",
    },
    "fleet.detail.claims": {
      one: "{count} claim",
      few: "{count} claimy",
      many: "{count} claimu",
      other: "{count} claimov",
    },
    "fleet.flow.flowCount": {
      one: "{count} tok",
      few: "{count} toky",
      many: "{count} toku",
      other: "{count} tokov",
    },
  },
  de: {
    "fleet.summary.identities": { one: "{count} Identität", other: "{count} Identitäten" },
    "fleet.summary.messages": { one: "{count} Nachricht", other: "{count} Nachrichten" },
    "fleet.summary.troubledLinks": {
      one: "{count} problematische Verbindung",
      other: "{count} problematische Verbindungen",
    },
    "fleet.detail.identities": { one: "{count} Identität", other: "{count} Identitäten" },
    "fleet.detail.claims": { one: "{count} Claim", other: "{count} Claims" },
    "fleet.flow.flowCount": { one: "{count} Fluss", other: "{count} Flüsse" },
  },
  es: {
    "fleet.summary.identities": { one: "{count} identidad", other: "{count} identidades" },
    "fleet.summary.messages": { one: "{count} mensaje", other: "{count} mensajes" },
    "fleet.summary.troubledLinks": {
      one: "{count} enlace problemático",
      other: "{count} enlaces problemáticos",
    },
    "fleet.detail.identities": { one: "{count} identidad", other: "{count} identidades" },
    "fleet.detail.claims": { one: "{count} claim", other: "{count} claims" },
    "fleet.flow.flowCount": { one: "{count} flujo", other: "{count} flujos" },
  },
  fr: {
    "fleet.summary.identities": { one: "{count} identité", other: "{count} identités" },
    "fleet.summary.messages": { one: "{count} message", other: "{count} messages" },
    "fleet.summary.troubledLinks": {
      one: "{count} liaison problématique",
      other: "{count} liaisons problématiques",
    },
    "fleet.detail.identities": { one: "{count} identité", other: "{count} identités" },
    "fleet.detail.claims": { one: "{count} claim", other: "{count} claims" },
    "fleet.flow.flowCount": { one: "{count} flux", other: "{count} flux" },
  },
};

const PLURAL_RULES_CACHE = new Map<CockpitLocale, Intl.PluralRules>();

function pluralRulesFor(locale: CockpitLocale): Intl.PluralRules {
  let cached = PLURAL_RULES_CACHE.get(locale);
  if (cached === undefined) {
    cached = new Intl.PluralRules(locale);
    PLURAL_RULES_CACHE.set(locale, cached);
  }
  return cached;
}

/** Return the CLDR plural category for ``count`` in ``locale``. */
export function selectPluralCategory(locale: CockpitLocale, count: number): Intl.LDMLPluralRule {
  return pluralRulesFor(locale).select(count);
}

function interpolateTemplate(
  template: string,
  values: Readonly<Record<string, string | number>>,
): string {
  return template.replace(/\{([A-Za-z0-9_]+)\}/gu, (match, name: string) =>
    Object.hasOwn(values, name) ? String(values[name]) : match,
  );
}

/** Format a count-dependent phrase using native ``Intl.PluralRules`` CLDR selection. */
export function formatPlural(
  locale: CockpitLocale,
  key: PluralKey,
  count: number,
  values: Readonly<Record<string, string | number>> = {},
): string {
  const forms = PLURAL_CATALOGUES[locale][key];
  const category = selectPluralCategory(locale, count);
  const template =
    category === "one"
      ? forms.one
      : category === "few" && forms.few !== undefined
        ? forms.few
        : category === "many" && forms.many !== undefined
          ? forms.many
          : forms.other;
  return interpolateTemplate(template, { ...values, count });
}

/** Format a Unix epoch timestamp (milliseconds) as HH:MM:SS in the explicit cockpit locale. */
export function formatCockpitTimeMs(ms: number, locale: CockpitLocale = "en"): string {
  return new Date(ms).toLocaleTimeString(locale, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/** Format a Unix epoch timestamp (seconds) as HH:MM:SS in the explicit cockpit locale. */
export function formatCockpitTime(tsSeconds: number, locale: CockpitLocale = "en"): string {
  return formatCockpitTimeMs(tsSeconds * 1000, locale);
}

/** Format a Unix epoch timestamp (seconds) as DD/MM HH:MM[:SS] in the explicit cockpit locale. */
export function formatCockpitShortDateTime(
  tsSeconds: number,
  locale: CockpitLocale = "en",
  includeSeconds = false,
): string {
  return new Date(tsSeconds * 1000).toLocaleString(locale, {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    ...(includeSeconds ? { second: "2-digit" } : {}),
    hour12: false,
  });
}

/** Format an epoch-ms number or ISO string as date + time in the explicit cockpit locale. */
export function formatCockpitDateTimeMs(
  value: number | string,
  locale: CockpitLocale = "en",
): string {
  return new Date(value).toLocaleString(locale, {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/** Format a Unix epoch timestamp (seconds) as date + time in the explicit cockpit locale. */
export function formatCockpitDateTime(tsSeconds: number, locale: CockpitLocale = "en"): string {
  return formatCockpitDateTimeMs(tsSeconds * 1000, locale);
}

/** Runtime fallback protects partial future catalogues while compile-time parity stays strict today. */
export function formatCatalogueMessage(
  catalogue: Partial<Catalogue>,
  key: MessageKey,
  values: Readonly<Record<string, string | number>> = {},
): string {
  const template = catalogue[key] ?? ENGLISH[key];
  return interpolateTemplate(template, values);
}

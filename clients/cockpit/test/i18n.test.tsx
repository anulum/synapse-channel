// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — typed cockpit localisation tests

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { AttentionQueue } from "../src/components/AttentionQueue";
import { Palette } from "../src/components/Palette";
import { RoleBadge } from "../src/components/RoleBadge";
import { SelectionBar } from "../src/components/SelectionBar";
import { ToastStack } from "../src/components/ToastStack";
import { CockpitI18nProvider, useCockpitI18n } from "../src/context/CockpitI18n";
import { UNAVAILABLE_DASHBOARD_ACCESS } from "../src/lib/access";
import {
  CATALOGUES,
  formatCatalogueMessage,
  formatCockpitDateTime,
  formatCockpitTime,
  formatMessage,
  formatPlural,
  LOCALE_PREFERENCE_KEY,
  PLURAL_CATALOGUES,
  resolveLocale,
  searchWithLocale,
  selectPluralCategory,
  type MessageKey,
  type PluralKey,
} from "../src/lib/i18n";

afterEach(() => {
  cleanup();
  localStorage.clear();
  history.replaceState(null, "", "/cockpit/");
  document.documentElement.removeAttribute("lang");
});

function Probe(): React.JSX.Element {
  const { locale, setLocale, t } = useCockpitI18n();
  return (
    <div>
      <output aria-label="locale">{locale}</output>
      <output>{t("hud.transport", { status: "gap detected" })}</output>
      <button type="button" onClick={() => setLocale(locale === "en" ? "sk" : "en")}>switch</button>
    </div>
  );
}

describe("cockpit localisation", () => {
  it("keeps every translated catalogue in exact key parity", () => {
    expect(Object.keys(CATALOGUES.sk).sort()).toEqual(Object.keys(CATALOGUES.en).sort());
    expect(Object.keys(CATALOGUES.de).sort()).toEqual(Object.keys(CATALOGUES.en).sort());
    expect(Object.keys(CATALOGUES.es).sort()).toEqual(Object.keys(CATALOGUES.en).sort());
    expect(Object.keys(CATALOGUES.fr).sort()).toEqual(Object.keys(CATALOGUES.en).sort());
  });

  it("keeps interpolation placeholders identical in every catalogue", () => {
    const placeholders = (value: string): readonly string[] =>
      [...value.matchAll(/\{([A-Za-z0-9_]+)\}/gu)].map((match) => match[1] ?? "").sort();
    const keys = Object.keys(CATALOGUES.en) as MessageKey[];
    for (const catalogue of Object.values(CATALOGUES)) {
      for (const key of keys) {
        expect(placeholders(catalogue[key]), key).toEqual(placeholders(CATALOGUES.en[key]));
      }
    }
  });

  it("resolves URL, stored preference, browser locale, then English in that order", () => {
    expect(resolveLocale("?lang=sk", "en", ["en-US"])).toBe("sk");
    expect(resolveLocale("?lang=de", "sk", ["en-US"])).toBe("de");
    expect(resolveLocale("?lang=es", "de", ["en-US"])).toBe("es");
    expect(resolveLocale("?lang=fr", "SK-sk", ["en-US"])).toBe("fr");
    expect(resolveLocale("?lang=it", "FR-fr", ["de-CH"])).toBe("fr");
    expect(resolveLocale("", null, ["es-MX", "en-US"])).toBe("es");
    expect(resolveLocale("", null, ["fr-CH", "en-US"])).toBe("fr");
    expect(resolveLocale("", null, ["it-CH"])).toBe("en");
  });

  it("preserves unrelated URL state when setting a locale", () => {
    expect(searchWithLocale("?panel=fleet&task=T-1", "sk")).toBe("?panel=fleet&task=T-1&lang=sk");
    expect(searchWithLocale("", "en")).toBe("?lang=en");
  });

  it("formats values, preserves unknown placeholders, and falls back to English", () => {
    expect(formatMessage("sk", "hud.transport", { status: "stream" })).toBe("Živý transport: stream");
    expect(formatMessage("de", "hud.transport", { status: "gap detected" })).toBe("Live-Transport: gap detected");
    expect(formatMessage("es", "hud.transport", { status: "poll fallback" })).toBe("Transporte en directo: poll fallback");
    expect(formatMessage("fr", "hud.transport", { status: "poll fallback" })).toBe("Transport en direct : poll fallback");
    expect(formatMessage("en", "hud.transport")).toBe("Live transport: {status}");
    expect(formatCatalogueMessage({}, "hud.live")).toBe("live");
    expect(formatMessage("sk", "tabs.loadingPanel")).toBe("načítava sa panel…");
  });

  it("keeps translated protocol outcomes and setup placeholders literal", () => {
    for (const locale of ["de", "es", "fr"] as const) {
      const outcomes = formatMessage(locale, "guide.topic.actions.body");
      for (const token of [
        "accepted",
        "delivered",
        "undelivered",
        "denied",
        "rejected",
        "rate-limited",
        "unreachable",
      ]) expect(outcomes).toContain(token);
      expect(formatMessage(locale, "setup.profile.durableHelp")).toContain("<HUB_DB_PATH>");
      expect(formatMessage(locale, "setup.profile.protectedHelp")).toContain("<OWNER_ONLY_ACCESS_POLICY_PATH>");
    }
  });

  it("persists a choice, updates the URL and html lang, and follows history navigation", async () => {
    history.replaceState(null, "", "/cockpit/?panel=fleet&lang=sk");
    render(<CockpitI18nProvider><Probe /></CockpitI18nProvider>);
    expect(screen.getByLabelText("locale").textContent).toBe("sk");
    expect(document.documentElement.lang).toBe("sk");

    await userEvent.click(screen.getByRole("button", { name: "switch" }));
    expect(screen.getByLabelText("locale").textContent).toBe("en");
    expect(localStorage.getItem(LOCALE_PREFERENCE_KEY)).toBe("en");
    expect(location.search).toContain("panel=fleet");
    expect(location.search).toContain("lang=en");

    history.pushState(null, "", "/cockpit/?lang=sk");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByText("Živý transport: gap detected")).toBeTruthy();
  });

  it("selects CLDR Slovak one/few/other plurals and keeps all plural catalogues in parity", () => {
    const enKeys = Object.keys(PLURAL_CATALOGUES.en).sort() as PluralKey[];
    for (const locale of ["sk", "de", "es", "fr"] as const) {
      expect(Object.keys(PLURAL_CATALOGUES[locale]).sort()).toEqual(enKeys);
    }
    expect(formatPlural("sk", "fleet.summary.identities", 0)).toBe("0 identít");
    expect(formatPlural("sk", "fleet.summary.identities", 1)).toBe("1 identita");
    expect(formatPlural("sk", "fleet.summary.identities", 2)).toBe("2 identity");
    expect(formatPlural("sk", "fleet.summary.identities", 4)).toBe("4 identity");
    expect(formatPlural("sk", "fleet.summary.identities", 5)).toBe("5 identít");
    expect(formatPlural("sk", "fleet.summary.messages", 1)).toBe("1 správa");
    expect(formatPlural("sk", "fleet.summary.messages", 3)).toBe("3 správy");
    expect(formatPlural("sk", "fleet.summary.messages", 7)).toBe("7 správ");
    expect(formatPlural("sk", "fleet.summary.troubledLinks", 1)).toBe("1 problematické spojenie");
    expect(formatPlural("sk", "fleet.summary.troubledLinks", 2)).toBe("2 problematické spojenia");
    expect(formatPlural("sk", "fleet.summary.troubledLinks", 5)).toBe("5 problematických spojení");
    expect(formatPlural("en", "fleet.summary.identities", 1)).toBe("1 identity");
    expect(formatPlural("en", "fleet.summary.identities", 2)).toBe("2 identities");
    expect(formatPlural("de", "fleet.summary.messages", 1)).toBe("1 Nachricht");
    expect(formatPlural("de", "fleet.summary.messages", 2)).toBe("2 Nachrichten");
    expect(formatMessage("sk", "guide.panel.attention.body")).not.toContain("missing waiters");
    expect(formatMessage("sk", "guide.panel.attention.body")).not.toContain("health score");
    expect(formatCockpitTime(1_700_000_000, "sk")).toMatch(/\d{2}:\d{2}:\d{2}/u);
    expect(formatCockpitDateTime(1_700_000_000, "sk")).toBeTruthy();
  });

  it("keeps each visible HUD label inside its accessible name in every locale (WCAG 2.5.3)", () => {
    const pairs = [
      ["hud.openGuide", "hud.guide"],
      ["hud.openSetup", "hud.setup"],
      ["hud.switchDark", "hud.dark"],
      ["hud.switchLight", "hud.light"],
    ] as const;
    for (const locale of ["en", "sk", "de", "es", "fr"] as const) {
      for (const [name, visible] of pairs) {
        const accessibleName = formatMessage(locale, name).toLocaleLowerCase(locale);
        const label = formatMessage(locale, visible).toLocaleLowerCase(locale);
        expect(accessibleName, `${locale} ${name}`).toContain(label);
      }
    }
  });

  it("uses the CLDR many form where a locale has one and falls back to other where it has none", () => {
    expect(selectPluralCategory("sk", 1.5)).toBe("many");
    expect(formatPlural("sk", "fleet.summary.messages", 1.5)).toBe("1.5 správy");
    expect(formatPlural("sk", "fleet.detail.claims", 2.5)).toBe("2.5 claimu");
    expect(selectPluralCategory("fr", 1_000_000)).toBe("many");
    expect(PLURAL_CATALOGUES.fr["fleet.summary.messages"].many).toBeUndefined();
    expect(formatPlural("fr", "fleet.summary.messages", 1_000_000)).toBe("1000000 messages");
    expect(selectPluralCategory("es", 1_000_000)).toBe("many");
    expect(formatPlural("es", "fleet.summary.messages", 1_000_000)).toBe("1000000 mensajes");
  });

  it("localises primary shell, command, alert, and attention components under ?lang=sk", () => {
    history.replaceState(null, "", "/cockpit/?lang=sk");
    render(
      <CockpitI18nProvider>
        <RoleBadge access={UNAVAILABLE_DASHBOARD_ACCESS} onChangeAccess={() => {}} />
        <SelectionBar
          selection={{ kind: "task", id: "T-1" }}
          focus="alpha"
          window={null}
          onClearSelection={() => {}}
          onClearFocus={() => {}}
          onClearWindow={() => {}}
        />
        <AttentionQueue items={[]} connected />
        <Palette open commands={[]} onClose={() => {}} onRun={() => {}} />
        <ToastStack
          toasts={[
            { id: "t1", severity: "ok", text: "1" },
            { id: "t2", severity: "ok", text: "2" },
            { id: "t3", severity: "ok", text: "3" },
            { id: "t4", severity: "ok", text: "4" },
            { id: "t5", severity: "ok", text: "5" },
          ]}
          onDismiss={() => {}}
        />
      </CockpitI18nProvider>,
    );
    expect(screen.getByText("prístup nedostupný")).toBeTruthy();
    expect(screen.getByText("aktívny kontext")).toBeTruthy();
    expect(screen.getByRole("button", { name: "zrušiť všetko" })).toBeTruthy();
    expect(screen.getByText("Front pozornosti")).toBeTruthy();
    expect(screen.getByRole("dialog", { name: "Paleta príkazov" })).toBeTruthy();
    expect(screen.getByText("žiadny zodpovedajúci príkaz")).toBeTruthy();
    expect(screen.getByText("+1 ďalších")).toBeTruthy();
  });
});

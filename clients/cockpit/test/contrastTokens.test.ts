// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — WCAG 2.2 AA contrast, rem-type, and forced-colors token tests

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const TOKENS_CSS = readFileSync(resolve(import.meta.dirname, "../src/styles/tokens.css"), "utf8");
const GLOBAL_CSS = readFileSync(resolve(import.meta.dirname, "../src/styles/global.css"), "utf8");

function extractVars(block: string): Record<string, string> {
  const vars: Record<string, string> = {};
  for (const match of block.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gu)) {
    const name = match[1];
    const raw = match[2];
    if (name !== undefined && raw !== undefined) {
      vars[name] = raw.replace(/\/\*.*?\*\//gu, "").trim();
    }
  }
  return vars;
}

function parseHexRgb(hex: string): readonly [number, number, number] {
  const clean = hex.trim();
  const match = /^#([0-9a-f]{6})$/iu.exec(clean);
  if (match === null || match[1] === undefined) {
    throw new Error(`Expected 6-digit hex colour, got ${hex}`);
  }
  const value = Number.parseInt(match[1], 16);
  return [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff];
}

function relativeLuminance(hex: string): number {
  const channels = parseHexRgb(hex).map((channel) => {
    const srgb = channel / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0]! + 0.7152 * channels[1]! + 0.0722 * channels[2]!;
}

function contrastRatio(fg: string, bg: string): number {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  const [bright, dark] = l1 >= l2 ? [l1, l2] : [l2, l1];
  return (bright + 0.05) / (dark + 0.05);
}

describe("cockpit WCAG 2.2 AA design tokens", () => {
  const darkMatch = /:root\s*\{([^}]+)\}/u.exec(TOKENS_CSS);
  const lightMatch = /:root\[data-theme="light"\]\s*\{([^}]+)\}/u.exec(TOKENS_CSS);

  it("keeps every text and severity-text token at >= 4.5:1 across all surfaces in both themes", () => {
    expect(darkMatch?.[1]).toBeTruthy();
    expect(lightMatch?.[1]).toBeTruthy();
    const themes = [
      ["dark", extractVars(darkMatch![1]!)],
      ["light", extractVars(lightMatch![1]!)],
    ] as const;
    const surfaces = ["--bg", "--panel", "--panel-2"] as const;
    const textTokens = [
      "--ink",
      "--ink-dim",
      "--ink-faint",
      "--sev-ok-text",
      "--sev-warn-text",
      "--sev-crit-text",
    ] as const;

    for (const [themeName, vars] of themes) {
      for (const surface of surfaces) {
        const bg = vars[surface];
        expect(bg, `${themeName} ${surface}`).toBeTruthy();
        for (const fgToken of textTokens) {
          const fg = vars[fgToken];
          expect(fg, `${themeName} ${fgToken}`).toBeTruthy();
          const ratio = contrastRatio(fg!, bg!);
          expect(
            ratio,
            `${themeName} ${fgToken} (${fg}) on ${surface} (${bg}) measured ${ratio.toFixed(2)}:1 (< 4.5:1)`,
          ).toBeGreaterThanOrEqual(4.5);
        }
      }
    }
  });

  it("sets critical text in the text token, never in the fill red that sits under AA", () => {
    const darkVars = extractVars(darkMatch![1]!);
    expect(contrastRatio(darkVars["--sev-crit"]!, darkVars["--panel"]!)).toBeLessThan(4.5);
    const fillAsText = [...GLOBAL_CSS.matchAll(/(?<![-\w])color:\s*var\(--(?:critical|sev-crit)\)/gu)];
    expect(fillAsText.map((match) => match[0])).toEqual([]);
    expect(GLOBAL_CSS).toContain("color: var(--sev-crit-text);");
  });

  it("defines every typography token in relative rem units and supports forced-colors", () => {
    expect(darkMatch?.[1]).toBeTruthy();
    const darkVars = extractVars(darkMatch![1]!);
    const fontKeys = Object.keys(darkVars).filter((key) => key.startsWith("--fs-"));
    expect(fontKeys.length).toBeGreaterThanOrEqual(6);
    for (const key of fontKeys) {
      expect(darkVars[key], `${key} must scale with rem`).toMatch(/^[0-9.]+rem$/u);
    }
    expect(TOKENS_CSS).toContain("@media (forced-colors: active)");
  });
});

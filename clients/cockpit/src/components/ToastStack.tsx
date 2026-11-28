// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the toast stack: transitions, said once, out of the way

import type { JSX } from "react";
import { useCockpitI18n } from "../context/CockpitI18n";
import type { Toast } from "../lib/toasts";

/** How many toasts show at once; older lower-severity ones wait underneath. */
const SHOWN = 4;

const SEVERITY_RANK: Readonly<Record<Toast["severity"], number>> = {
  crit: 0,
  warn: 1,
  ok: 2,
};

interface ToastStackProps {
  readonly toasts: readonly Toast[];
  readonly onDismiss: (id: string) => void;
}

/**
 * Bottom-left, screen-reader-announced, colour + glyph redundant. Critical
 * alerts sort ahead of warnings/info, announce assertively (`role="alert"`),
 * and stay until dismissed; lower-severity transitions announce politely.
 */
export function ToastStack({ toasts, onDismiss }: ToastStackProps): JSX.Element | null {
  const { t } = useCockpitI18n();
  if (toasts.length === 0) return null;
  const prioritised = [...toasts].sort(
    (left, right) => SEVERITY_RANK[left.severity] - SEVERITY_RANK[right.severity],
  );
  const shown = prioritised.slice(0, SHOWN);
  const queued = prioritised.length - shown.length;
  const criticalShown = shown.filter((toast) => toast.severity === "crit");
  const politeShown = shown.filter((toast) => toast.severity !== "crit");
  const dismissTitle = t("toast.dismiss");

  const renderToast = (toast: Toast): JSX.Element => (
    <button
      key={toast.id}
      type="button"
      className={`toast toast--${toast.severity}`}
      onClick={() => onDismiss(toast.id)}
      title={dismissTitle}
    >
      <span className="toast__glyph" aria-hidden="true">
        {toast.severity === "crit" ? "●" : toast.severity === "warn" ? "!" : "✓"}
      </span>
      {toast.text}
    </button>
  );

  return (
    <div className="toasts">
      {criticalShown.length > 0 && (
        <div className="toasts__group" role="alert" aria-live="assertive" aria-atomic="false">
          {criticalShown.map(renderToast)}
        </div>
      )}
      {(politeShown.length > 0 || queued > 0) && (
        <div className="toasts__group" role="status" aria-live="polite" aria-atomic="false">
          {politeShown.map(renderToast)}
          {queued > 0 && (
            <span className="toast toast--more">{t("toast.more", { count: queued })}</span>
          )}
        </div>
      )}
    </div>
  );
}

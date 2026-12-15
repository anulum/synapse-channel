// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the fleet roster panel: who is present and what they hold

import type { JSX } from "react";
import { memo } from "react";

import { Ident } from "./Ident";

import { useCockpitI18n } from "../context/CockpitI18n";
import type { MessageKey } from "../lib/i18n";
import { rosterInspectName, rosterName, rosterProject, type RosterEntry, type RowStatus } from "../lib/roster";
import type { SeatState } from "../types";
import { identityMatchesSelection } from "../lib/selection";
import type { CockpitSelection } from "../lib/workspace";
import { ScopeTag } from "./ScopeTag";

/** Glyph per status — redundant with colour and row order, never colour alone. */
const STATUS_GLYPH: Record<RowStatus, string> = {
  conflict: "▲",
  stale: "!",
  holding: "●",
  idle: "·",
};

/** What each seat state says, and what it does not. */
const SEAT_LABEL_KEYS: Readonly<Record<SeatState, MessageKey>> = {
  listening: "roster.seat.listening",
  "active, not listening": "roster.seat.activeNotListening",
  silent: "roster.seat.silent",
  observed: "roster.seat.observed",
};

const SEAT_TITLE_KEYS: Readonly<Record<Exclude<SeatState, "listening">, MessageKey>> = {
  "active, not listening": "roster.seatTitle.activeNotListening",
  silent: "roster.seatTitle.silent",
  observed: "roster.seatTitle.observed",
};

const STATUS_WORD_KEYS: Readonly<Record<RowStatus, MessageKey>> = {
  conflict: "roster.status.conflict",
  stale: "roster.status.stale",
  holding: "roster.status.holding",
  idle: "roster.status.idle",
};

/** How many held paths a row shows before collapsing the tail into a count. */
const PATHS_SHOWN = 3;

/** The identity as a row draws it: the last segment large, the project under it. */
function RosterIdentity({ agent }: { readonly agent: string }): JSX.Element {
  const team = rosterProject(agent);
  // The space keeps the name and the project two words for readers of the text;
  // the column layout does not draw it.
  return <>
    <Ident className="roster-row__name" value={rosterName(agent)} />
    {team !== "" && <>{" "}<span className="roster-row__project">{team}</span></>}
  </>;
}

/** The row's claim count, roles, seat state and the hub's deaf judgement. */
function RosterMeta({ entry }: { readonly entry: RosterEntry }): JSX.Element {
  const { plural, t } = useCockpitI18n();
  const claimCount = entry.activeClaims.length + entry.staleClaims.length;
  return (
    <span className="roster-row__meta">
      {claimCount > 0 ? (
        <span className="roster-row__count">{plural("fleet.detail.claims", claimCount)}</span>
      ) : (
        <span className="roster-row__count roster-row__count--none">{t("roster.noClaims")}</span>
      )}
      {entry.roles.map((role) => (
        <span
          key={role}
          className="roster-row__tag roster-row__tag--role"
          title={t("roster.roleTitle", { role })}
        >
          {role}
        </span>
      ))}
      {entry.seat !== "listening" && (
        <span
          className={`roster-row__tag${entry.seat === "active, not listening" ? " roster-row__tag--warn" : ""}`}
          title={t(SEAT_TITLE_KEYS[entry.seat])}
        >
          {t(SEAT_LABEL_KEYS[entry.seat])}
        </span>
      )}
      {entry.deaf !== null && (
        <span className="roster-row__tag roster-row__tag--warn" title={t("roster.deafTitle")}>
          {t("roster.deaf")}
        </span>
      )}
    </span>
  );
}

/** The paths the identity holds, the first few by name and the rest as a count. */
function RosterPaths({ paths }: { readonly paths: readonly string[] }): JSX.Element | null {
  const { t } = useCockpitI18n();
  if (paths.length === 0) return null;
  const shown = paths.slice(0, PATHS_SHOWN);
  const overflow = paths.length - shown.length;
  return (
    <ul className="roster-row__paths">
      {shown.map((path) => (
        <li key={path} className="roster-row__path" title={path}>
          {path}
        </li>
      ))}
      {overflow > 0 && <li className="roster-row__path roster-row__path--more">{t("roster.morePaths", { count: overflow })}</li>}
    </ul>
  );
}

interface RosterRowProps {
  readonly entry: RosterEntry;
  /** Opens the agent detail drawer. */
  readonly onInspect?: ((name: string) => void) | undefined;
  readonly selected: boolean;
}

function RosterRow({ entry, onInspect, selected }: RosterRowProps): JSX.Element {
  const { t } = useCockpitI18n();
  const identity = <RosterIdentity agent={entry.agent} />;
  return (
    <li
      className={`roster-row roster-row--${entry.status}${entry.seat === "listening" ? "" : " roster-row--not-listening"}${onInspect !== undefined ? " roster-row--link" : ""}${selected ? " context-match" : ""}`}
      aria-current={selected ? "true" : undefined}
      title={`${entry.agent} — ${t(STATUS_WORD_KEYS[entry.status])} · ${t(SEAT_LABEL_KEYS[entry.seat])}`}
    >
      <span className="roster-row__glyph" aria-hidden="true">
        {STATUS_GLYPH[entry.status]}
      </span>
      {onInspect === undefined ? <span className="roster-row__id">{identity}</span> : (
        <button
          type="button"
          className="roster-row__id roster-row__inspect"
          aria-label={rosterInspectName(entry.agent)}
          aria-haspopup="dialog"
          onClick={() => onInspect(entry.agent)}
        >{identity}</button>
      )}
      <RosterMeta entry={entry} />
      <RosterPaths paths={entry.paths} />
    </li>
  );
}

interface FleetRosterProps {
  readonly roster: readonly RosterEntry[];
  /** Number of `-rx` waiters folded out of the primary rows, if any. */
  readonly waiters: number;
  /** Presence holders the headline counts; they never get a row. */
  readonly presenceHolders?: number;
  /** Opens the agent detail drawer. */
  readonly onInspect?: ((name: string) => void) | undefined;
  /** Shared cockpit entity selected in the URL. */
  readonly selection?: CockpitSelection | null;
}

function FleetRosterView({
  roster,
  waiters,
  presenceHolders = 0,
  onInspect,
  selection = null,
}: FleetRosterProps): JSX.Element {
  const { t } = useCockpitI18n();
  const live = roster.filter((entry) => entry.seat === "listening").length;

  return (
    <section className="panel" aria-label={t("roster.aria")}>
      <div className="panel__head">
        <span>{t("roster.title")}</span>
        <ScopeTag snapshot />
        <span className="panel__count">{live}</span>
        {waiters > 0 && <span className="panel__sub">{t("roster.waiting", { count: waiters })}</span>}
        {presenceHolders > 0 && (
          <span className="panel__sub" title={t("roster.presenceTitle")}>
            {t("roster.presenceHolders", { count: presenceHolders })}
          </span>
        )}
      </div>
      <div className="panel__body" tabIndex={0}>
        {roster.length === 0 ? (
          <p className="panel__placeholder">{t("roster.empty")}</p>
        ) : (
          <ul className="roster">
            {roster.map((entry) => (
              <RosterRow
                key={entry.agent}
                entry={entry}
                onInspect={onInspect}
                selected={identityMatchesSelection(entry.agent, selection)}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

/** Memoised: re-renders only when its own data changes, not on the 1 s clock. */
export const FleetRoster = memo(FleetRosterView);

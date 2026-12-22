// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the command palette: the whole cockpit from the keyboard

import type { JSX, RefObject } from "react";
import { useEffect, useRef, useState } from "react";

import { useCockpitI18n } from "../context/CockpitI18n";
import { useDialogFocusTrap } from "../hooks/useDialogFocusTrap";
import type { MessageKey } from "../lib/i18n";
import { OperatorTaskForm, type OperatorTaskMode } from "./OperatorTaskForm";
import {
  matchCommands,
  sendOperatorMessage,
  type Command,
  type OperatorSendResult,
} from "../lib/palette";

type Translator = (
  key: MessageKey,
  values?: Readonly<Record<string, string | number>>,
) => string;

function sendResultLine(result: OperatorSendResult, t: Translator): string {
  if (result.kind === "sent")
    return result.detail === ""
      ? t("palette.result.sent")
      : t("palette.result.sentDetail", { detail: result.detail });
  if (result.kind === "undelivered")
    return result.detail === ""
      ? t("palette.result.undelivered")
      : t("palette.result.undeliveredDetail", { detail: result.detail });
  if (result.kind === "not-armed") return t("palette.result.notArmed");
  if (result.kind === "refused") return t("palette.result.refused", { reason: result.reason });
  if (result.kind === "unconfirmed")
    return t("operatorTask.result.unconfirmed", { detail: result.detail });
  return t("palette.result.failed", { message: result.message });
}

interface PaletteProps {
  readonly open: boolean;
  readonly commands: readonly Command[];
  readonly onClose: () => void;
  /** Executes a chosen non-write command. */
  readonly onRun: (command: Command) => void;
  /** Opens the governed message form with one exact recipient prefilled. */
  readonly compose?: { readonly to: string; readonly nonce: number } | null;
  /** Fallback element to restore focus to when closing if opener disconnected. */
  readonly returnFocusRef?: RefObject<HTMLElement | null>;
}

/**
 * Ctrl/Cmd+K. Navigation commands dispatch to the caller and close. Governed
 * message/task commands open focused forms and state the hub's outcome —
 * including "not armed", which is a fact about dashboard posture, not success.
 */
export function Palette({
  open,
  commands,
  onClose,
  onRun,
  compose = null,
  returnFocusRef,
}: PaletteProps): JSX.Element | null {
  const { t } = useCockpitI18n();
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const [composing, setComposing] = useState<"message" | OperatorTaskMode | null>(null);
  const [to, setTo] = useState("");
  const [text, setText] = useState("");
  const [outcome, setOutcome] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);

  useDialogFocusTrap(open, dialogRef, returnFocusRef);

  useEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
      setComposing(compose === null ? null : "message");
      setTo(compose?.to ?? "");
      setText("");
      setOutcome(null);
      setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [open, compose?.nonce, compose?.to]);

  // Escape closes wherever focus sits — a palette that only closes from its
  // own input is a trap after tabbing to a button.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  const matches = matchCommands(commands, query);
  const clamped = Math.min(cursor, Math.max(0, matches.length - 1));

  const choose = (command: Command): void => {
    if (command.kind === "operator-message") {
      setComposing("message");
      setOutcome(null);
      return;
    }
    if (command.kind === "operator-task-declare") {
      setComposing("declare");
      setOutcome(null);
      return;
    }
    if (command.kind === "operator-task-update") {
      setComposing("update");
      setOutcome(null);
      return;
    }
    onRun(command);
    onClose();
  };
  const taskIds = commands
    .filter((command) => command.kind === "inspect-task")
    .map((command) => command.subject);

  const submitSend = (): void => {
    setOutcome(t("palette.relaying"));
    void sendOperatorMessage(to, text).then((result) => setOutcome(sendResultLine(result, t)));
  };

  return (
    <div className="drawer-veil" onClick={onClose}>
      <div
        ref={dialogRef}
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label={t("palette.aria")}
        tabIndex={-1}
        onClick={(click) => click.stopPropagation()}
      >
        {composing === null ? (
          <>
            <input
              ref={inputRef}
              className="palette__input"
              value={query}
              placeholder={t("palette.searchPlaceholder")}
              aria-label={t("palette.searchLabel")}
              onChange={(change) => {
                setQuery(change.target.value);
                setCursor(0);
              }}
              onKeyDown={(key) => {
                if (key.key === "ArrowDown") {
                  key.preventDefault();
                  setCursor((current) => Math.min(current + 1, matches.length - 1));
                } else if (key.key === "ArrowUp") {
                  key.preventDefault();
                  setCursor((current) => Math.max(current - 1, 0));
                } else if (key.key === "Enter") {
                  const chosen = matches[clamped];
                  if (chosen !== undefined) choose(chosen);
                } else if (key.key === "Escape") onClose();
              }}
            />
            <ul className="palette__list" role="listbox" aria-label={t("palette.aria")}>
              {matches.length === 0 && (
                <li className="palette__empty" role="none">
                  {t("palette.empty")}
                </li>
              )}
              {matches.map((command, index) => (
                <li key={command.id} role="none">
                  <button
                    type="button"
                    role="option"
                    aria-selected={index === clamped}
                    className={`palette__item${index === clamped ? " palette__item--active" : ""}${
                      command.kind.startsWith("operator-") ? " palette__item--write" : ""
                    }`}
                    onMouseEnter={() => setCursor(index)}
                    onClick={() => choose(command)}
                  >
                    {command.title}
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : composing === "message" ? (
          <div className="palette__compose">
            <span className="palette__compose-head">{t("palette.composeHead")}</span>
            <input
              className="palette__input"
              value={to}
              placeholder={t("palette.recipientPlaceholder")}
              aria-label={t("palette.recipientLabel")}
              onChange={(change) => setTo(change.target.value)}
            />
            <input
              className="palette__input"
              value={text}
              placeholder={t("palette.textPlaceholder")}
              aria-label={t("palette.textLabel")}
              onChange={(change) => setText(change.target.value)}
              onKeyDown={(key) => {
                if (key.key === "Enter" && to.trim() !== "" && text.trim() !== "") submitSend();
                if (key.key === "Escape") onClose();
              }}
            />
            <div className="palette__compose-row">
              <button
                type="button"
                className="log-controls__toggle"
                disabled={to.trim() === "" || text.trim() === ""}
                onClick={submitSend}
              >
                {t("palette.send")}
              </button>
              <button type="button" className="panel__clear" onClick={() => setComposing(null)}>
                {t("palette.back")}
              </button>
              {outcome !== null && <span className="palette__outcome">{outcome}</span>}
            </div>
          </div>
        ) : (
          <OperatorTaskForm mode={composing} taskIds={taskIds} onBack={() => setComposing(null)} />
        )}
      </div>
    </div>
  );
}

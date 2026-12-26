/**
 * What a page shows when the bridge answers `428 captcha_required` (integrations/php/StepUpGuard.php): the
 * challenge it names, traded for a short-lived pass (`submit`); api.ts then repeats the request. Kept free of
 * api.ts, which calls it.
 */
import { mountCaptcha } from "./captcha";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { t } from "./i18n";
import { icon } from "./icons";

export interface StepUpChallenge {
  provider: string;
  site_key: string;
  action?: string;
}

class StepUpCancelled extends Error {
  public constructor() {
    super(t("Potwierdź, że nie jesteś robotem."));
  }
}

/** Resolves once a pass was granted; rejects with StepUpCancelled when the person closes the dialog. */
export function runStepUp(challenge: StepUpChallenge, submit: (token: string) => Promise<void>): Promise<void> {
  const widget = mountCaptcha(challenge.provider, challenge.site_key);
  if (!widget) return Promise.reject(new StepUpCancelled());
  const action = challenge.action ?? "step_up";

  return new Promise<void>((resolve, reject) => {
    const status = el("p", { className: "step-up__status", attrs: { role: "status", "aria-live": "polite" } });
    const proceed = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("check"), t("Dalej"));
    const cancel = el("button", { className: "button button--ghost", attrs: { type: "button" } }, t("Anuluj"));
    let passed = false;
    let finished = false;
    const dialog = createDialog(
      {
        title: t("Chwila sprawdzenia"),
        className: "dialog--step-up",
        panelClass: "step-up",
        insists: true,
        closed: () => {
          finished = true;
          if (passed) resolve();
          else reject(new StepUpCancelled());
        }
      },
      el("div", { className: "step-up__body" },
        el("p", { className: "muted", text: widget.interactive
          ? t("Dużo się dzieje z tego konta lub adresu. Rozwiąż wyzwanie, a dokończymy to, co robisz.")
          : t("Dużo się dzieje z tego konta lub adresu. Przeglądarka rozwiązuje krótkie zadanie — dokończymy to, co robisz, za moment.") }),
        widget.element,
        status,
        el("div", { className: "step-up__actions" }, cancel, ...(widget.interactive ? [proceed] : []))
      ));
    // Proof of work and v3 have no button of their own; after a failure they get
    // one, so the person can try again instead of only cancel.
    const offerRetry = (): void => {
      if (widget.interactive || proceed.isConnected) return;
      proceed.replaceChildren(icon("check"), t("Spróbuj ponownie"));
      cancel.after(proceed);
    };
    const attempt = async (): Promise<void> => {
      proceed.disabled = true;
      // Proof of work shows its own progress line; a second one would only repeat it.
      status.textContent = widget.interactive ? t("Sprawdzanie…") : "";
      try {
        const token = await widget.token(action);
        if (finished) return;
        if (token === "") {
          status.textContent = widget.interactive ? t("Najpierw rozwiąż wyzwanie.") : t("Nie udało się sprawdzić przeglądarki. Spróbuj ponownie.");
          offerRetry();
          return;
        }
        await submit(token);
        passed = true;
        dialog.close();
      } catch {
        if (finished) return;
        status.textContent = t("Weryfikacja antybotowa nie powiodła się. Spróbuj ponownie.");
        // A widget's token was spent by the failed attempt; proof of work starts again on the retry.
        if (widget.interactive) widget.reset();
        offerRetry();
      } finally {
        proceed.disabled = false;
      }
    };
    proceed.addEventListener("click", () => {
      if (!widget.interactive) widget.reset();
      void attempt();
    });
    cancel.addEventListener("click", dialog.close);
    dialog.open(widget.interactive ? null : cancel);
    if (!widget.interactive) void attempt();
  });
}

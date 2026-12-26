import { applyImport, discardImport, failureText, ratingsExportUrl, resolveImportEntry, startImport } from "../../shared/api";
import { el } from "../../shared/dom";
import { formatCount } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { ImportStatus, LibraryKind } from "../../shared/types";

/** What an applied import changed: a new playlist, or the ratings of one library. */
export interface ImportApplied {
  mediaKind: LibraryKind;
  collectionId?: number;
}

/**
 * Take your ratings and favourites away as a spreadsheet. The file identifies each entry by catalogue id, so
 * importing it back restores exactly what it says, and it names no file on disk.
 */
export function ratingsExportPanel(): HTMLElement {
  // Two formats because they are for two different readers: a spreadsheet opens the CSV, and JSON keeps the types
  // a rating actually has (a number, and a boolean) instead of flattening everything to text.
  const csv = el("a", {
    className: "button button--secondary",
    attrs: { href: ratingsExportUrl("csv"), download: "", rel: "nofollow" }
  });
  csv.append(icon("archive"), el("span", { text: t("Pobierz oceny (CSV)") }));
  const json = el("a", {
    className: "button button--secondary",
    attrs: { href: ratingsExportUrl("json"), download: "", rel: "nofollow" }
  });
  json.append(icon("file"), el("span", { text: t("Pobierz oceny (JSON)") }));
  return el("article", { className: "panel account-panel" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: t("Oceny i ulubione") })),
    el("p", { className: "muted", text: t("Twoje oceny i ulubione. CSV otworzysz w arkuszu, JSON jest dla innych programów. Wczytanie takiego pliku z powrotem przywraca dokładnie to samo.") }),
    el("div", { className: "account-panel__actions" }, csv, json)
  );
}

/** Upload a playlist or a ratings file, then agree to what it turned out to mean. Nothing an uploaded file says is written on its own. */
export function importPanel(onApplied: (applied: ImportApplied) => Promise<void>): HTMLElement {
  // The same shape the cover picker uses: a real drop zone over a hidden native input.
  const file = el("input", {
    className: "cover-editor__input",
    attrs: { type: "file", accept: ".m3u,.m3u8,.xspf,.csv,.json", tabindex: "-1" }
  }) as HTMLInputElement;
  const dropLabel = el("strong", { text: t("Przeciągnij plik tutaj") });
  const dropHint = el("span", { text: t("albo kliknij, aby wybrać M3U, XSPF, CSV lub JSON") });
  const dropZone = el(
    "div",
    {
      className: "cover-editor__dropzone import-form__drop",
      attrs: { tabindex: "0", role: "button", "aria-label": t("Wybierz lub upuść plik") }
    },
    el("span", { className: "cover-editor__upload-icon" }, icon("file")),
    dropLabel,
    dropHint,
    file
  );
  const showChosen = (): void => {
    const chosen = file.files?.[0];
    dropLabel.textContent = chosen ? chosen.name : t("Przeciągnij plik tutaj");
    dropHint.textContent = chosen
      ? t("{size} kB, kliknij, aby wybrać inny", { size: Math.max(1, Math.round(chosen.size / 1024)) })
      : t("albo kliknij, aby wybrać M3U, XSPF, CSV lub JSON");
  };
  file.addEventListener("change", showChosen);
  dropZone.addEventListener("click", () => file.click());
  dropZone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      file.click();
    }
  });
  for (const name of ["dragenter", "dragover"]) {
    dropZone.addEventListener(name, (event) => {
      event.preventDefault();
      dropZone.classList.add("is-dragging");
    });
  }
  for (const name of ["dragleave", "drop"]) {
    dropZone.addEventListener(name, () => dropZone.classList.remove("is-dragging"));
  }
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    const dropped = (event as DragEvent).dataTransfer?.files?.[0];
    if (!dropped) return;
    const carrier = new DataTransfer();
    carrier.items.add(dropped);
    file.files = carrier.files;
    showChosen();
  });
  const kind = el("select", { className: "input", attrs: { "aria-label": t("Biblioteka") } },
    el("option", { text: t("Muzyka"), attrs: { value: "music" } }),
    el("option", { text: t("Filmy"), attrs: { value: "movies" } })
  ) as HTMLSelectElement;
  const upload = el("button", { className: "button button--primary", attrs: { type: "button" } },
    icon("archive"), el("span", { text: t("Wczytaj plik") }));
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const host = el("div", { className: "stack" });

  const render = (state: ImportStatus): void => {
    const counts = state.counts;
    const summary = el("p", { className: "muted", text: t(
      "Dopasowane: {matched} · Do rozstrzygnięcia: {ambiguous} · Nieodnalezione: {missing} · Pominięte: {skipped}",
      { matched: counts.matched, ambiguous: counts.ambiguous, missing: counts.missing, skipped: counts.skipped }
    ) });
    const name = el("input", {
      className: "input",
      attrs: { type: "text", maxlength: "191", placeholder: t("Nazwa playlisty") }
    }) as HTMLInputElement;
    name.value = state.collection_name ?? "";

    const rows = state.entries
      .filter((entry) => entry.state === "ambiguous" || entry.state === "missing")
      .map((entry) => {
        const card = el("article", { className: "panel admin-lookup" });
        const choices = entry.candidates.map((candidate) => {
          const take = el("button", { className: "button button--primary", attrs: { type: "button" } },
            icon("check"), el("span", { text: t("To ten") }));
          take.addEventListener("click", () => {
            card.setAttribute("aria-busy", "true");
            void resolveImportEntry(entry.id, "choose", candidate.id)
              .then(() => card.replaceChildren(
                el("p", { className: "form-status", text: t("Wybrano: {title}", { title: candidate.title }) })
              ))
              .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zapisać wyboru.")); })
              .finally(() => card.removeAttribute("aria-busy"));
          });
          return el("div", { className: "admin-lookup__candidate" },
            el("div", { className: "admin-lookup__candidate-copy" },
              el("strong", { text: candidate.title || t("(bez tytułu)") }),
              candidate.artist ? el("span", { className: "muted", text: candidate.artist }) : null,
              // The folder, not the whole path: enough to tell two files with the
              // same name apart without printing the library's layout.
              candidate.folder ? el("small", { className: "muted", text: candidate.folder }) : null
            ),
            take
          );
        });
        const skip = el("button", { className: "button button--secondary", attrs: { type: "button" } },
          icon("close"), el("span", { text: t("Pomiń tę pozycję") }));
        skip.addEventListener("click", () => {
          void resolveImportEntry(entry.id, "skip")
            .then(() => card.replaceChildren(el("p", { className: "form-status", text: t("Pominięto.") })))
            .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zapisać wyboru.")); });
        });
        card.replaceChildren(
          el("header", { className: "admin-lookup__heading" },
            el("div", {}, el("h3", { text: entry.label })),
            el("span", { className: "admin-lookup__badge", text: entry.state === "ambiguous"
              ? t("kilka pasujących") : t("nie znaleziono") })
          ),
          choices.length > 0
            ? el("div", { className: "admin-lookup__candidates" }, ...choices)
            : el("p", { className: "empty-copy", text: t("W bibliotece nie ma pliku o tej nazwie.") }),
          el("footer", { className: "admin-lookup__footer" }, skip)
        );
        return card;
      });

    const save = el("button", { className: "button button--primary", attrs: { type: "button" } },
      icon("check"), el("span", { text: state.kind === "ratings" ? t("Zapisz oceny") : t("Utwórz playlistę") }));
    save.addEventListener("click", () => {
      save.disabled = true;
      status.textContent = t("Zapisywanie…");
      void applyImport(state.id, state.kind === "playlist" ? name.value : undefined)
        .then((result) => {
          host.replaceChildren(el("p", {
            className: "form-status",
            text: tn(result.written, { one: "Zapisano {count} pozycję.", few: "Zapisano {count} pozycje.", many: "Zapisano {count} pozycji." })
          }));
          status.textContent = "";
          // The page hears what changed and repaints that much; this panel keeps
          // saying what was written instead of being rebuilt out from under it.
          void onApplied({ mediaKind: state.media_kind, collectionId: result.collection_id }).catch(() => undefined);
        })
        .catch((error: unknown) => {
          status.textContent = failureText(error, t("Nie udało się zapisać importu."));
          save.disabled = false;
        });
    });
    const drop = el("button", { className: "button button--secondary", attrs: { type: "button" } },
      icon("close"), el("span", { text: t("Odrzuć import") }));
    drop.addEventListener("click", () => {
      void discardImport(state.id)
        .then(() => { host.replaceChildren(); status.textContent = t("Import odrzucony."); })
        .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się odrzucić importu.")); });
    });

    host.replaceChildren(
      summary,
      ...(state.truncated
        ? [el("p", {
            className: "notice notice--error",
            text: t("Plik był za długi. Wczytano pierwsze 5000 pozycji.")
          })]
        : []),
      ...(state.entries_truncated
        ? [el("p", {
            className: "notice notice--info",
            text: t("Na liście poniżej jest pierwsze {limit} pozycji. Liczniki obejmują wszystkie.", {
              limit: formatCount(state.entries_limit ?? state.entries.length)
            })
          })]
        : []),
      ...(state.kind === "playlist"
        ? [el("label", { className: "field" }, el("span", { className: "field__label", text: t("Nazwa playlisty") }), name)]
        : []),
      ...(rows.length > 0
        ? [el("p", { className: "muted", text: t("Te pozycje wymagają Twojej decyzji:") }), ...rows]
        : []),
      el("div", { className: "account-panel__actions" }, save, drop)
    );
  };

  upload.addEventListener("click", () => {
    const chosen = file.files?.[0];
    if (!chosen) {
      status.textContent = t("Najpierw wybierz plik.");
      return;
    }
    upload.disabled = true;
    status.textContent = t("Wczytywanie…");
    void startImport(chosen, kind.value as LibraryKind)
      .then((state) => { status.textContent = ""; render(state); })
      .catch((error: unknown) => {
        status.textContent = failureText(error, t("Nie udało się wczytać pliku."));
      })
      .finally(() => { upload.disabled = false; });
  });

  return el("article", { className: "panel account-panel" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: t("Wczytaj playlistę lub oceny") })),
    el("p", { className: "muted", text: t("Pliki M3U, XSPF, CSV i JSON. Nic się nie zapisze, dopóki nie potwierdzisz, a pozycje, które pasują do kilku plików, pokażą się do wyboru.") }),
    dropZone,
    el("div", { className: "import-form" },
      el("label", { className: "field" },
        el("span", { className: "field__label", text: t("Biblioteka") }), kind),
      upload
    ),
    status,
    host
  );
}

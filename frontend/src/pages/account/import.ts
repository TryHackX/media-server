import { applyImport, discardImport, failureText, getImport, getImports, ratingsExportUrl, resolveImportEntry, startImport } from "../../shared/api";
import { confirmDialog } from "../../shared/confirm";
import { el } from "../../shared/dom";
import { field } from "../../shared/fields";
import { formatBytes, formatCount, formatDateTime } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import { canAccessLibrary } from "../../shared/permissions";
import type { ImportEntry, ImportStatus, LibraryKind, SessionResponse } from "../../shared/types";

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
export function importPanel(session: SessionResponse, onApplied: (applied: ImportApplied) => Promise<void>): HTMLElement {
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
    ...([["music", t("Muzyka")], ["movies", t("Filmy")]] as const)
      .filter(([library]) => canAccessLibrary(session, library))
      .map(([library, label]) => el("option", { text: label, attrs: { value: library } })));
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const waiting = el("div", { className: "stack" });
  const host = el("div", { className: "stack" });
  let mostBytes = Infinity;
  /** The import on screen; the others wait on the list. */
  let open: number | null = null;

  const press = (className: string, glyph: IconName, label: string, run: (button: HTMLButtonElement) => Promise<unknown>, failed: string): HTMLButtonElement => {
    const button = el("button", { className: `button ${className}`, attrs: { type: "button" } }, icon(glyph), el("span", { text: label }));
    button.addEventListener("click", () => {
      button.disabled = true;
      status.textContent = "";
      void run(button)
        .catch((error: unknown) => { status.textContent = failureText(error, failed); })
        .finally(() => { button.disabled = false; });
    });
    return button;
  };
  const drop = (id: number, name: string): HTMLButtonElement => press("button--secondary", "close", t("Odrzuć import"), async () => {
    if (!await confirmDialog({
      title: t("Odrzucić import?"), message: t("Z pliku „{name}” nic nie zostanie zapisane, a dokonane wybory przepadną.", { name }), confirmLabel: t("Odrzuć import"), danger: true
    })) return;
    await discardImport(id);
    if (open === id) close();
    status.textContent = t("Import odrzucony.");
    await listWaiting();
  }, t("Nie udało się odrzucić importu."));
  const close = (): void => {
    open = null;
    host.replaceChildren();
  };

  /** What was uploaded and not finished: a page that was closed or a second file must not lose an hour of choosing. */
  const listWaiting = async (): Promise<void> => {
    const { pending, max_bytes } = await getImports();
    mostBytes = max_bytes;
    const others = pending.filter(({ id }) => id !== open);
    waiting.replaceChildren(...(others.length === 0 ? [] : [
      el("h3", { text: t("Niedokończone importy") }),
      el("div", { className: "account-sessions" }, ...others.map((row) => el("div", { className: "account-sessions__row import-form__waiting" },
        el("div", { className: "account-sessions__copy" },
          el("strong", { text: row.source_name }),
          el("span", { text: `${row.kind === "ratings" ? t("Oceny") : t("Playlista")} · ${tn(row.total_entries, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" })}` }),
          el("small", { text: formatDateTime(row.created_at) })),
        el("div", { className: "import-form__actions" },
          press("button--secondary", "arrow", t("Wróć do importu"), async () => { show(await getImport(row.id)); await listWaiting(); }, t("Nie udało się wczytać importu.")),
          drop(row.id, row.source_name)))))
    ]));
  };

  const show = (state: ImportStatus, wanted = state.collection_name ?? ""): void => {
    open = state.id;
    const summary = el("p", { className: "muted" });
    const count = (): void => {
      summary.textContent = t("Dopasowane: {matched} · Do rozstrzygnięcia: {ambiguous} · Nieodnalezione: {missing} · Pominięte: {skipped}", {
        matched: formatCount(state.counts.matched), ambiguous: formatCount(state.counts.ambiguous), missing: formatCount(state.counts.missing), skipped: formatCount(state.counts.skipped)
      });
    };
    count();
    const name = el("input", { className: "input", attrs: { type: "text", maxlength: "191", placeholder: t("Nazwa playlisty") } });
    name.value = wanted;

    const questions = el("div", { className: "stack" });
    const decide = async (entry: ImportEntry, card: HTMLElement, decision: Promise<{ state: "matched" | "skipped" }>, said: string): Promise<void> => {
      const decided = (await decision).state;
      state.counts[entry.state] -= 1;
      state.counts[decided] += 1;
      entry.state = decided;
      count();
      card.replaceChildren(el("p", { className: "form-status", text: said }));
      const next = questions.querySelector<HTMLButtonElement>("button");
      if (next) next.focus();
      // The server sends so many at a time, the open ones first.
      else if (state.counts.ambiguous > 0) show(await getImport(state.id), name.value);
      else save.focus();
    };
    const question = (entry: ImportEntry): HTMLElement => {
      const card = el("article", { className: "panel stack" });
      const failed = t("Nie udało się zapisać wyboru.");
      card.append(
        el("h3", { text: entry.label }),
        el("div", { className: "account-sessions" }, ...entry.candidates.map((candidate) => el("div", { className: "account-sessions__row" },
          el("div", { className: "account-sessions__copy" },
            el("strong", { text: candidate.title || t("(bez tytułu)") }),
            candidate.artist ? el("span", { text: candidate.artist }) : null,
            // The folder, not the whole path: enough to tell two files with the
            // same name apart without printing the library's layout.
            candidate.folder ? el("small", { text: candidate.folder }) : null),
          press("button--primary", "check", t("To ten"), () =>
            decide(entry, card, resolveImportEntry(entry.id, "choose", candidate.id), t("Wybrano: {title}", { title: candidate.title })), failed)))),
        press("button--secondary", "close", t("Pomiń tę pozycję"), () => decide(entry, card, resolveImportEntry(entry.id, "skip"), t("Pominięto.")), failed));
      return card;
    };
    questions.append(...state.entries.filter((entry) => entry.state === "ambiguous").map(question));

    const missing = state.entries.filter((entry) => entry.state === "missing");
    const unseen = state.counts.missing - missing.length;
    const save = press("button--primary", "check", state.kind === "ratings" ? t("Zapisz oceny") : t("Utwórz playlistę"), async () => {
      const left = state.counts.ambiguous;
      if (left > 0 && !await confirmDialog({
        title: t("Zapisać bez wyboru?"), confirmLabel: t("Zapisz"),
        message: tn(left, {
          one: "{count} pozycja czeka na Twój wybór i nie zostanie zapisana.",
          few: "{count} pozycje czekają na Twój wybór i nie zostaną zapisane.",
          many: "{count} pozycji czeka na Twój wybór i nie zostanie zapisanych."
        })
      })) return;
      status.textContent = t("Zapisywanie…");
      const result = await applyImport(state.id, state.kind === "playlist" ? name.value : undefined);
      close();
      status.textContent = [
        tn(result.written, { one: "Zapisano {count} pozycję.", few: "Zapisano {count} pozycje.", many: "Zapisano {count} pozycji." }),
        result.duplicates > 0
          ? tn(result.duplicates, { one: "Pominięto {count} powtórkę.", few: "Pominięto {count} powtórki.", many: "Pominięto {count} powtórek." }) : ""
      ].join(" ").trim();
      // The page hears what changed and repaints that much; this panel keeps
      // saying what was written instead of being rebuilt out from under it.
      void onApplied({ mediaKind: state.media_kind, collectionId: result.collection_id }).catch(() => undefined);
      await listWaiting();
    }, t("Nie udało się zapisać importu."));

    host.replaceChildren(
      el("h3", { text: state.source_name }),
      summary,
      ...(state.truncated
        ? [el("p", { className: "notice notice--error", text: t("Plik był za długi. Wczytano pierwsze {count} pozycji.", { count: formatCount(state.total_entries) }) })] : []),
      ...(state.kind === "playlist" ? [field(t("Nazwa playlisty"), name)] : []),
      ...(questions.childElementCount > 0 ? [el("p", { className: "muted", text: t("Te pozycje wymagają Twojej decyzji:") }), questions] : []),
      ...(missing.length > 0
        ? [el("details", {},
            el("summary", { text: t("Czego nie ma w bibliotece ({count})", { count: formatCount(state.counts.missing) }) }),
            el("ul", { className: "import-form__missing" }, ...missing.map((entry) => el("li", { text: entry.label })),
              unseen > 0 ? el("li", { className: "muted", text: t("i jeszcze {count}", { count: formatCount(unseen) }) }) : null))] : []),
      el("div", { className: "account-panel__actions" }, save, drop(state.id, state.source_name))
    );
  };

  const upload = press("button--primary", "archive", t("Wczytaj plik"), async () => {
    const chosen = file.files?.[0];
    if (!chosen) {
      status.textContent = t("Najpierw wybierz plik.");
      return;
    }
    if (chosen.size > mostBytes) {
      status.textContent = t("Plik jest za duży. Serwer przyjmie najwyżej {size}.", { size: formatBytes(mostBytes) });
      return;
    }
    status.textContent = t("Wczytywanie…");
    show(await startImport(chosen, kind.value as LibraryKind));
    status.textContent = "";
    await listWaiting();
  }, t("Nie udało się wczytać pliku."));
  void listWaiting().catch(() => undefined);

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
    host,
    waiting
  );
}

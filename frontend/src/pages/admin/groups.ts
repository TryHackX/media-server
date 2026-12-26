import { deletePermissionGroup, failureText, savePermissionGroup } from "../../shared/api";
import { confirmDialog } from "../../shared/confirm";
import { el } from "../../shared/dom";
import { checkbox, field, fieldChanges, numberInput, toggle } from "../../shared/fields";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, PermissionGroup, RolePermissions } from "../../shared/types";
import { outcomeLine, rowList, sectionHeading, sectionPanel, type Panel, type Row, type Section } from "./parts";

/** Rights in the order an operator thinks about them; the names mirror PermissionGroups::FLAGS. */
function rights(): Array<[string, Array<[keyof RolePermissions, string]>]> {
  return [
    [t("Biblioteki"), [
      ["can_access_music", t("Dostęp do muzyki")],
      ["can_access_movies", t("Dostęp do filmów")],
      ["can_stream_compat", t("Tryb zgodny wideo (transkodowanie FFmpeg)")]
    ]],
    [t("Pobieranie"), [
      ["can_download_file", t("Pojedyncze pliki")],
      ["can_download_selection", t("Zaznaczone pliki i wyniki wyszukiwania")],
      ["can_download_folder", t("Cały folder lub playlista")],
      ["can_download_library", t("Cała biblioteka (korzeń)")]
    ]],
    [t("Działania"), [
      ["can_rate", t("Ocenianie")],
      ["can_favorite", t("Ulubione")],
      ["can_edit_metadata", t("Edycja tagów i okładek")]
    ]],
    [t("Społeczność"), [
      ["can_create_collections", t("Tworzenie kolekcji")],
      ["can_browse_collections", t("Przeglądanie kolekcji innych")],
      ["can_browse_profiles", t("Przeglądanie profili")],
      ["can_share", t("Udostępnianie linków")]
    ]]
  ];
}

interface Entry {
  group: PermissionGroup;
  /** Every group: where the members of a removed one can go. */
  all: Array<Pick<PermissionGroup, "id" | "name">>;
}

function groupCard(entry: Entry, panel: Panel): Row<Entry> {
  let { group, all } = entry;
  const head = el("header", { className: "admin-user__identity" });
  const body = el("div", { className: "admin-user__controls" });
  const outcome = outcomeLine("admin-user__message");
  const save = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("check"), t("Zapisz"));
  const target = el("select", { className: "input input--compact", attrs: { "aria-label": t("Przenieś członków do") } });
  const remove = el("button", { className: "button button--danger", attrs: { type: "button" } }, icon("close"), t("Usuń"));
  let changes = fieldChanges(body);
  let read = (): Partial<PermissionGroup> => ({});

  const drawHead = (): void => head.replaceChildren(
    el("span", { className: "user-chip__avatar", text: group.name.slice(0, 1).toUpperCase() }),
    el("div", {}, el("strong", { text: group.name }), el("small", {
      text: `${group.slug} · ${tn(group.members, { one: "{count} konto", few: "{count} konta", many: "{count} kont" })}`
    })),
    el("span", {
      className: `status-pill status-pill--${group.is_system ? "muted" : "success"}`,
      text: group.is_system ? t("Systemowa") : t("Własna")
    })
  );
  const drawFields = (): void => {
    const name = el("input", { className: "input", attrs: { type: "text", maxlength: 64, required: true, value: group.name } });
    const description = el("input", { className: "input", attrs: { type: "text", maxlength: 255, value: group.description, placeholder: t("Do czego służy ta grupa") } });
    const streams = numberInput(group.max_concurrent_streams, 0, 10000);
    const downloads = numberInput(group.download_limit, 0, 10000);
    const downloadWindow = numberInput(group.download_window_minutes || 60, 1, 10080);
    const concurrentDownloads = numberInput(group.max_concurrent_downloads, 0, 10000);
    // The server puts whatever is typed here ("MP3, .flac; mkv") in order.
    const extensions = el("input", {
      className: "input",
      attrs: { type: "text", maxlength: 255, value: group.download_extensions ?? "", placeholder: t("np. mp3, flac, mkv — puste = bez ograniczeń") }
    });
    const boxes = new Map<keyof RolePermissions, HTMLInputElement>();
    body.replaceChildren(
      ...(group.slug === "guest" ? [el("p", {
        className: "muted",
        text: t("To grupa dla wspólnego konta: kto się na nie zaloguje, nie zmieni hasła, adresu ani weryfikacji dwuetapowej. Osobnym osobom daj konta w innej grupie.")
      })] : []),
      field(t("Nazwa"), name),
      field(t("Opis"), description),
      el("div", { className: "admin-group__flags" }, ...rights().map(([title, flags]) => el("fieldset", { className: "admin-group__flag-set" },
        el("legend", { text: title }),
        ...flags.map(([right, label]) => {
          const box = checkbox(group[right]);
          boxes.set(right, box);
          return toggle(box, label);
        })))),
      el("div", { className: "admin-group__limits" },
        field(t("Równoczesne strumienie trybu zgodnego (0 = bez limitu)"), streams),
        field(t("Pobrań w oknie (0 = bez limitu)"), downloads),
        field(t("Okno limitu pobrań (minuty)"), downloadWindow),
        field(t("Równoczesne pobrania (0 = bez limitu)"), concurrentDownloads),
        field(t("Dozwolone rozszerzenia plików"), extensions)
      )
    );
    read = () => ({
      id: group.id,
      name: name.value.trim(),
      description: description.value.trim(),
      max_concurrent_streams: Number(streams.value) || 0,
      download_limit: Number(downloads.value) || 0,
      download_window_minutes: Math.max(1, Math.min(10080, Number(downloadWindow.value) || 60)),
      max_concurrent_downloads: Number(concurrentDownloads.value) || 0,
      download_extensions: extensions.value,
      ...Object.fromEntries(Array.from(boxes, ([right, box]) => [right, box.checked]))
    });
    changes = fieldChanges(body);
  };

  save.addEventListener("click", () => {
    save.disabled = true;
    outcome.say(t("Zapisywanie…"));
    void savePermissionGroup(read())
      .then((groups) => {
        outcome.say(t("Zapisano"), "success");
        changes.keep();
        panel.groupsSaved(groups);
      })
      .catch((error: unknown) => outcome.say(failureText(error, t("Nie udało się zapisać grupy.")), "error"))
      .finally(() => { save.disabled = false; });
  });
  remove.addEventListener("click", () => {
    void confirmDialog({
      title: t("Usunąć grupę?"),
      message: t("Usunąć grupę „{name}”? {members}", {
        name: group.name,
        members: group.members === 0 ? t("Nie ma w niej żadnego konta.") : tn(group.members, {
          one: "{count} konto trafi do wybranej grupy.",
          few: "{count} konta trafią do wybranej grupy.",
          many: "{count} kont trafi do wybranej grupy."
        })
      }),
      confirmLabel: t("Usuń"),
      danger: true
    }).then(async (agreed) => {
      if (!agreed) return;
      remove.disabled = true;
      try {
        panel.groupsSaved(await deletePermissionGroup(group.id, Number(target.value) || null));
        await panel.refresh();
      } catch (error) {
        outcome.say(failureText(error, t("Nie udało się usunąć grupy.")), "error");
      } finally {
        remove.disabled = false;
      }
    });
  });

  const update = (next: Entry): void => {
    ({ group, all } = next);
    drawHead();
    const chosen = target.value;
    target.replaceChildren(...all.filter(({ id }) => id !== group.id).map(({ id, name }) =>
      el("option", { text: name, attrs: { value: String(id), selected: String(id) === chosen } })));
    if (!changes.changed()) drawFields();
  };
  update(entry);
  return {
    element: el("article", { className: "admin-user admin-group" }, head, body, el("footer", { className: "admin-user__footer" },
      // Members have to land somewhere, so removing a group always names where.
      group.is_system ? el("span") : el("div", { className: "admin-group__remove" }, target, remove),
      outcome.element, save)),
    update,
    unsaved: () => changes.changed()
  };
}

export function groupsSection(panel: Panel, data: AdminData): Section {
  const host = el("div", { className: "admin-users admin-users--groups" });
  const list = rowList<Entry>(host, ({ group }) => group.id, (entry) => groupCard(entry, panel));
  const update = ({ groups }: AdminData): void => {
    const all = groups.map(({ id, name }) => ({ id, name }));
    list.show(groups.map((group) => ({ group, all })));
  };
  update(data);

  const name = el("input", { className: "input", attrs: { type: "text", maxlength: 64, required: true, placeholder: t("np. Rodzina") } });
  const outcome = outcomeLine();
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("user"), t("Dodaj grupę"));
  const create = el("form", { className: "admin-create" },
    field(t("Nazwa nowej grupy"), name),
    el("div", { className: "admin-create__actions" }, submit, outcome.element));
  create.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    outcome.say(t("Tworzenie…"));
    // A new group is allowed nothing; its rights are given on purpose.
    void savePermissionGroup({ name: name.value.trim(), description: "" })
      .then((groups) => {
        name.value = "";
        outcome.say(t("Grupa utworzona. Zaznacz, co jej wolno."), "success");
        panel.groupsSaved(groups);
      })
      .catch((error: unknown) => outcome.say(failureText(error, t("Nie udało się utworzyć grupy.")), "error"))
      .finally(() => { submit.disabled = false; });
  });
  return {
    element: sectionPanel(
      sectionHeading(t("Uprawnienia"), t("Grupy uprawnień"), t("Twórz własne grupy z własnym zestawem praw i limitów, a potem przypisuj do nich konta.")),
      create, host),
    update,
    unsaved: () => list.unsaved()
  };
}

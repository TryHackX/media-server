import "../styles/core.css";

import { apiBase } from "../shared/config";
import { adoptIsoTimes } from "../shared/datetime";
import { el, requireRoot } from "../shared/dom";
import { saveFile } from "../shared/download";
import { ApiError, failureText, reach } from "../shared/failure";
import { downloadsText, formatDateTime, formatDuration } from "../shared/format";
import { icon, primeIconFont } from "../shared/icons";
import { convertedUrl } from "../shared/audio-kinds";
import { loadLanguage, t, tn, visitorLanguage } from "../shared/i18n";
import { RenewedSource } from "../shared/renewed-source";
import { walkWithArrows } from "../shared/spatial-nav";
import type { GuestTarget } from "../shared/types";
import { restCursor } from "../shared/viewer/resting-cursor";

// A visitor has no account to read a language from, so this page follows the browser, exactly as the sign-in page does.
primeIconFont();
walkWithArrows();

// English words are a chunk of their own (i18n-en/), waited for before anything is drawn.
document.documentElement.lang = await loadLanguage(visitorLanguage());
document.title = `${t("Udostępnione")} · TryHackX Media`;

/**
 * What somebody without an account sees when they open a shared link. Deliberately not the application: no shell,
 * no navigation, no session, no player dock.
 */

interface GuestItem {
  id: number;
  title: string;
  artist: string | null;
  media_kind: string;
  duration_ms: number;
}

interface GuestView {
  label: string;
  target_kind: GuestTarget;
  expires_at: string;
  max_downloads: number;
  downloads_used: number;
  items: GuestItem[];
  /** How many files the link covers; the list stops earlier when `truncated`. */
  total?: number;
  truncated?: boolean;
  /** What to show with every file of a link that asked for a password. */
  pass?: string;
}

interface GuestTransfer {
  url: string;
  name: string;
  media_kind: string;
}

/** Behind the "#" the key is sent to nobody; an older `?token=` is moved there before a reload writes it into a log again. */
function takeKey(): string {
  const old = new URLSearchParams(window.location.search).get("token");
  if (old !== null) window.history.replaceState(null, "", `${window.location.pathname}#${old}`);
  return window.location.hash.slice(1);
}
const token = takeKey();

let pass: string | undefined;

async function ask<T>(action: string, payload: Record<string, unknown> = {}, signal?: AbortSignal): Promise<T> {
  const response = await reach(`${apiBase}?action=${action}`, {
    method: "POST",
    ...(signal ? { signal } : {}),
    credentials: "omit",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ token, pass, ...payload })
  });
  if (!response.ok) {
    const refusal = await response.json().catch(() => ({}));
    throw new ApiError(response.status, typeof refusal.message === "string" ? refusal.message : undefined);
  }
  return adoptIsoTimes((await response.json()) as T);
}

function transfer(itemId: number, inline: boolean, signal?: AbortSignal): Promise<{ transfer: GuestTransfer }> {
  return ask<{ transfer: GuestTransfer }>("guest_file", { media_item_id: itemId, inline }, signal);
}

/** Asks for the password of the link until one is right. */
function unlock(host: HTMLElement): Promise<GuestView> {
  const password = el("input", { className: "input", attrs: { type: "password", required: true, autocomplete: "off", "aria-label": t("Hasło") } });
  const open = el("button", { className: "button button--primary", attrs: { type: "submit" } }, t("Otwórz"));
  const status = el("p", { className: "form-status is-error", attrs: { role: "status" } });
  const form = el("form", { className: "guest-password" },
    el("h1", { text: t("Ten link jest chroniony hasłem") }),
    el("p", { className: "muted", text: t("Hasło zna osoba, która dała Ci ten link.") }),
    el("div", { className: "guest-password__row" }, password, open), status);
  host.replaceChildren(form);
  password.focus();
  return new Promise((opened, refused) => {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      open.disabled = true;
      ask<{ guest: GuestView }>("guest", { password: password.value }).then(({ guest }) => {
        form.remove();
        opened(guest);
      }, (error: unknown) => {
        open.disabled = false;
        if (error instanceof ApiError && error.status === 404) {
          form.remove();
          refused(error);
          return;
        }
        status.textContent = error instanceof ApiError && error.status === 401 ? t("To nie jest hasło do tego linku.") : failureText(error, t("Nie udało się otworzyć linku."));
        password.select();
      });
    });
  });
}

export async function mount(): Promise<void> {
  const root = requireRoot();
  const host = el("main", { className: "guest-page" });
  root.replaceChildren(host);
  if (!token) {
    host.append(el("div", { className: "notice notice--error", text: t("Ten link wygasł albo nie istnieje.") }));
    return;
  }

  let view: GuestView;
  try {
    view = await ask<{ guest: GuestView }>("guest").then(({ guest }) => guest, (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) return unlock(host);
      throw error;
    });
    pass = view.pass;
  } catch (error) {
    host.append(el("div", { className: "notice notice--error", text: failureText(error, t("Ten link wygasł albo nie istnieje.")) }));
    return;
  }

  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const stage = el("div", { className: "guest-player" });
  restCursor(stage);
  const playingNow = el("p", { className: "guest-player__title" });
  /** The film or track of a link that opens just one: the page itself is about it, so it needs no list. */
  const only = view.target_kind === "item" ? view.items[0] : undefined;
  const details = (item: GuestItem): string => [item.artist, item.duration_ms ? formatDuration(item.duration_ms) : ""].filter(Boolean).join(" · ");
  document.title = `${view.label} · TryHackX Media`;
  const budget = (): string => downloadsText(view.downloads_used, view.max_downloads);
  const total = view.total ?? view.items.length;
  const meta = el("p", { className: "muted", text: [
    only ? details(only) : tn(total, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" }),
    t("ważny do {when}", { when: formatDateTime(view.expires_at) }),
    budget()
  ].filter(Boolean).join(" · ") });
  // The server lists the first part of a large share; say so instead of
  // letting the visitor take it for everything.
  const cut = view.truncated
    ? el("p", { className: "muted", text: t("Na liście jest pierwsze {shown} z {total} pozycji.", {
        shown: String(view.items.length), total: String(total)
      }) })
    : null;

  let playing: GuestItem | null = null;
  /** Recordings this browser did not play as they are; the server turns them into what it does. */
  const foreign = new Set<number>();
  const playableUrl = (item: GuestItem, url: string): string => foreign.has(item.id) ? convertedUrl(url) : url;
  /**
   * One element per kind for the whole visit. A phone lets a page start sound without a touch
   * only on an element a finger has started already: a new one for each track stopped an album
   * after its first.
   */
  const player = (kind: "audio" | "video"): { media: HTMLMediaElement; source: RenewedSource } => {
    const media = el(kind, { className: "guest-player__media", attrs: { controls: true, playsinline: true } });
    const source = new RenewedSource(media, {
      address: (signal) => transfer(playing!.id, true, signal).then((answer) => playableUrl(playing!, answer.transfer.url)),
      unplayable: () => {
        if (kind === "audio" && !foreign.has(playing!.id)) {
          foreign.add(playing!.id);
          void play(playing!);
          return;
        }
        status.textContent = t("Tego pliku nie udało się odtworzyć w tej przeglądarce. Spróbuj go pobrać.");
      },
      pictureless: () => { status.textContent = t("Ta przeglądarka nie pokazuje obrazu tego filmu. Spróbuj go pobrać."); },
      refused: (error) => { status.textContent = failureText(error, t("Nie udało się odtworzyć.")); },
      unreachable: () => { status.textContent = t("Brak połączenia z serwerem. Próbuję ponownie…"); },
      resumed: () => { status.textContent = ""; }
    });
    return { media, source };
  };
  const players = { audio: player("audio"), video: player("video") };
  // A shared playlist plays through, like a playlist: the next title on the
  // list follows, of the same kind — an album goes on, a film does not start
  // another film unasked.
  players.audio.media.addEventListener("ended", () => {
    const following = playing ? view.items[view.items.indexOf(playing) + 1] : undefined;
    if (following?.media_kind === "audio") void play(following);
  });

  /** Only the newest press of "play" may put a file on the page. */
  let playRequest = 0;
  const play = async (item: GuestItem): Promise<void> => {
    const request = ++playRequest;
    status.textContent = t("Przygotowywanie…");
    const { media, source } = players[item.media_kind === "video" ? "video" : "audio"];
    try {
      const answer = await transfer(item.id, true);
      if (request !== playRequest) return;
      for (const other of Object.values(players)) {
        if (other.media === media) continue;
        other.source.stop();
        other.media.pause();
      }
      playing = item;
      source.start(playableUrl(item, answer.transfer.url));
      if (media.parentElement !== stage) stage.replaceChildren(...(only ? [] : [playingNow]), media);
      playingNow.textContent = item.title;
      for (const row of Array.from(host.querySelectorAll<HTMLElement>(".guest-item"))) {
        if (row.dataset.itemId === String(item.id)) row.setAttribute("aria-current", "true");
        else row.removeAttribute("aria-current");
      }
      status.textContent = "";
      await media.play().catch((error: unknown) => {
        if (request === playRequest && error instanceof DOMException && error.name === "NotAllowedError") status.textContent = t("Naciśnij odtwarzanie.");
      });
    } catch (error) {
      if (request !== playRequest) return;
      status.textContent = failureText(error, t("Nie udało się odtworzyć."));
    }
  };

  const download = async (item: GuestItem): Promise<void> => {
    status.textContent = t("Przygotowywanie…");
    try {
      const answer = await transfer(item.id, false);
      await saveFile(answer.transfer.url);
      view.downloads_used += 1;
      meta.textContent = meta.textContent!.replace(/[^·]+$/, " " + budget());
      if (view.downloads_used >= view.max_downloads) for (const button of host.querySelectorAll(".guest-item__save")) button.remove();
      status.textContent = "";
    } catch (error) {
      status.textContent = failureText(error, t("Nie udało się pobrać pliku."));
    }
  };

  const controls = (item: GuestItem): HTMLElement => {
    const listen = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("play"), el("span", { text: t("Odtwórz") }));
    listen.addEventListener("click", () => void play(item));
    const save = view.downloads_used >= view.max_downloads ? null
      : el("button", { className: "icon-button guest-item__save", attrs: { type: "button", "aria-label": t("Pobierz {title}", { title: item.title }) } }, icon("download"));
    save?.addEventListener("click", () => void download(item));
    return el("div", { className: "guest-item__actions" }, listen, save);
  };
  const what = only
    ? only.media_kind === "video" ? t("Udostępniony film") : t("Udostępniony utwór")
    : view.target_kind === "collection" ? t("Udostępniona playlista") : t("Udostępniony folder");

  host.append(
    el("header", { className: "guest-header" },
      el("span", { className: "eyebrow", text: what }),
      el("h1", { text: view.label }),
      meta,
      cut,
      only ? controls(only) : null,
      status
    ),
    stage,
    ...(only ? [] : [el("ol", { className: "guest-list" }, ...view.items.map((item) =>
      el("li", { className: "guest-item", dataset: { itemId: item.id } },
        el("div", { className: "guest-item__copy" }, el("strong", { text: item.title }), el("span", { text: details(item) })),
        controls(item))))]),
    el("footer", { className: "guest-footer" },
      el("p", { className: "muted", text: t("Ten link został udostępniony przez właściciela biblioteki. Nie wymaga konta i przestanie działać po upływie ważności.") }))
  );
}

void mount();

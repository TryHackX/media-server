import { apiBase, appUrl } from "./config";
import { adoptIsoTimes } from "./datetime";
import { hasTouchScreen } from "./device-label";
import { ApiError, failureText, isUnanswered, reach } from "./failure";
import { currentLanguage, t } from "./i18n";
import { Outbox } from "./outbox";
import { askForPassword, askToSignIn } from "./password-dialogs";
import type { RepeatMode, ShuffleMode } from "./player-state";
import { runStepUp, type StepUpChallenge } from "./step-up";
import { showToast } from "./toast";
import type {
  AccountData,
  AccountEntryFilter,
  AccountEntryPage,
  AccountEntrySort,
  ActiveSession,
  ActivityPage,
  Duplicates,
  HealthRow, SubtitleCacheStatus,
  AdminSettings,
  AdminData,
  ArchiveTransfer,
  BackupState,
  CollectionItemSort,
  CollectionPage,
  CollectionQueueFavorite,
  CollectionQueueRating,
  CollectionRatingSummary,
  CollectionRules,
  CollectionSort,
  DigestFrequency,
  DigestSubscription,
  EmptyLibrary,
  FileTransfer,
  GuestLink,
  GuestLinkRow,
  GuestTarget,
  HouseLinkRow,
  HomeData,
  ImportStatus,
  PendingImport,
  LibraryFilterOptions,
  LibraryFilters,
  ItemWords,
  LibraryKind,
  LibraryPage,
  LibrarySort,
  MediaItem,
  PermissionGroup,
  PlaybackQueueDevice,
  QueuePage,
  QueueSourceState,
  ProfileSuggestion,
  RatingSummary,
  ServerStats,
  SessionResponse,
  SignInStep,
  StepUpSubject,
  TitleLookupFolderPage,
  TwoFactorSetup,
  TwoFactorStatus,
  TitleLookupFolderWork,
  TitleLookupPage,
  UpNext,
  UserCollection,
  UserPreferences,
  UserRole
} from "./types";
import type { OriginalFilm } from "./viewer/beside";
import type { RememberedTracks, SubtitleShift, TrackWords } from "./viewer/track-choice";

export { ApiError, failureText, isAborted } from "./failure";

let csrfToken: string | null = null;
/** Null on the sign-in page. */
let account: SessionResponse["user"] | null = null;

interface Sending {
  keepalive?: boolean;
  /** Nobody pressed anything, so a session that ended must not stop what plays. */
  background?: boolean;
  /** A 401 is about a wrong password, not about the session. */
  plain?: boolean;
  signal?: AbortSignal;
}

interface Refusal {
  error: string;
  message?: string;
  retry_after?: number;
  captcha?: StepUpChallenge;
  csrf_token?: string;
  two_factor?: boolean;
}

async function refusalOf(response: Response): Promise<Refusal> {
  if (response.status >= 500 && response.status !== 503) return { error: "" };
  const body = (await response.json().catch(() => null)) as Partial<Refusal> | null;
  return { ...body, error: typeof body?.error === "string" ? body.error : "", message: typeof body?.message === "string" ? body.message.trim() : undefined };
}

/** For a 401 only: a 403 is an answer about one thing and must throw nobody out. */
let redirectingToLogin = false;
function sessionExpired(): void {
  const login = appUrl("login/");
  if (redirectingToLogin || window.location.pathname === login) return;
  redirectingToLogin = true;
  // Come back to the page they were on once they are signed in again — the
  // hash included: it names the open section of the account page and the panel.
  const next = window.location.pathname + window.location.search + window.location.hash;
  window.location.assign(`${login}?next=${encodeURIComponent(next)}`);
}

const questions = new Map<string, Promise<boolean>>();

function once(name: string, question: () => Promise<boolean>): Promise<boolean> {
  let asked = questions.get(name);
  if (!asked) {
    asked = question().finally(() => questions.delete(name));
    questions.set(name, asked);
  }
  return asked;
}

async function signInAgain(): Promise<boolean> {
  const signedIn = await once("sign in", () => askToSignIn({
    username: account?.username ?? "",
    async look() {
      const state = await getAuthState();
      return {
        who: !state.authenticated ? "nobody" : state.user_id === account?.id ? "same" : "other",
        provider: state.captcha.login ? state.captcha.provider : ""
      };
    },
    password: (username, password, captchaToken) => signIn(username, password, captchaToken),
    code: (code) => signInSecondFactor(code)
  }, (error) => error instanceof ApiError && error.status === 401 ? t("Nieprawidłowy login lub hasło.") : failureText(error, t("Błąd komunikacji z serwerem"))));
  if (signedIn) void outbox.flush();
  return signedIn;
}

/** Each is used once for a request, or two answers that refuse each other would repeat it for ever. */
const remedies: Record<string, (refusal: Refusal, sending: Sending) => Promise<boolean>> = {
  captcha_required: ({ captcha, csrf_token }) => {
    if (csrf_token) csrfToken = csrf_token;
    // The CSP of the application's pages admits no other site's script; the sign-in page can show such a puzzle.
    if (account !== null && captcha?.provider !== "pow") return Promise.resolve(false);
    return captcha ? once("captcha", () => runStepUp(captcha, (token) => post("captcha_pass", { token })).then(() => true, () => false)) : Promise.resolve(false);
  },
  async csrf_invalid(_refusal, sending) {
    const state = await getAuthState();
    if (account === null) return true;
    if (!state.authenticated) return sending.background ? sessionEnded() : signInAgain();
    if (state.user_id === account.id) return true;
    window.location.reload();
    return new Promise<boolean>(() => undefined);
  },
  confirm_password: ({ two_factor: twoFactor }) => once("password", () => askForPassword(
    twoFactor === true,
    (password, code) => post("confirm_password", { password, code }),
    (error) => failureText(error, t("Błąd komunikacji z serwerem"))
  )),
  authentication_required: (_refusal, sending) => sending.background ? sessionEnded() : signInAgain()
};

let endSaid = false;
async function sessionEnded(): Promise<boolean> {
  if (endSaid) return false;
  endSaid = true;
  showToast(t("Sesja wygasła, więc nic się teraz nie zapisuje."), "error", {
    label: t("Zaloguj się"),
    run: () => void signInAgain()
  });
  return false;
}

async function request<T>(url: string, init: RequestInit = {}, sending: Sending = {}, tried: readonly string[] = []): Promise<T> {
  const writes = init.method === "POST";
  const response = await reach(url, {
    ...init,
    ...(sending.keepalive ? { keepalive: true } : {}),
    credentials: "same-origin",
    headers: { Accept: "application/json", ...init.headers, ...(writes ? { "X-CSRF-Token": csrfToken ?? "" } : {}) }
  });
  // Every time in the answer as the instant the bridge named (shared/datetime.ts).
  if (response.ok) return adoptIsoTimes((await response.json()) as T);
  const refusal = await refusalOf(response);
  const signedOut = response.status === 401 && !sending.plain;
  const remedy = sending.keepalive || tried.includes(refusal.error) || (response.status === 401 && !(signedOut && writes)) ? undefined : remedies[refusal.error];
  if (remedy && await remedy(refusal, sending)) return request<T>(url, init, sending, [...tried, refusal.error]);
  if (signedOut && !writes && !sending.background) sessionExpired();
  throw new ApiError(response.status, refusal.message, refusal.error, refusal.retry_after);
}

const GUEST_PREFERENCES = "media-guest-preferences";

function guestPreferences(): Partial<UserPreferences> {
  try {
    return JSON.parse(localStorage.getItem(GUEST_PREFERENCES) ?? "{}") as Partial<UserPreferences>;
  } catch {
    return {};
  }
}

export async function getSession(): Promise<SessionResponse> {
  const session = await request<SessionResponse>(`${apiBase}?action=session`);
  csrfToken = session.csrf_token;
  account = session.user;
  endSaid = false;
  if (account.is_guest) Object.assign(session.preferences ?? {}, guestPreferences());
  void outbox.flush();
  return session;
}

/** What was done while the server could not be reached, told when it can be. */
const outbox = new Outbox(() => `media-outbox-v1:${account?.id ?? 0}`, (action, body) =>
  post(action, body, { background: true }).then(() => true, (error: unknown) => !isForLater(error, true)));
window.addEventListener("online", () => void outbox.flush());

/** Whether the same request may be taken another time: nobody answered, the server is out of order, or, unasked, nobody is signed in. */
function isForLater(error: unknown, background: boolean): boolean {
  return isUnanswered(error) || (error instanceof ApiError && (error.status >= 500 || (background && error.status === 401)));
}

/** Tell the server now or, when that cannot be, later: null then. A shared account has nothing to keep. */
async function tell<T>(action: string, body: object, slot: string, sending: Sending = {}): Promise<T | null> {
  const keeps = account?.is_guest === false;
  // A page that is going away will not see the answer, so it is kept first, and let go when the answer comes after all.
  const kept = keeps && sending.keepalive ? outbox.keep(action, body, slot) : null;
  try {
    const answer = await post<T>(action, body, sending);
    if (kept) outbox.drop(kept);
    void outbox.flush();
    return answer;
  } catch (error) {
    if (!keeps || !isForLater(error, sending.background === true)) {
      if (kept) outbox.drop(kept);
      throw error;
    }
    if (!kept) outbox.keep(action, body, slot);
    return null;
  }
}

export interface AuthState {
  authenticated: boolean;
  user_id: number | null;
  registration_enabled: boolean;
  requires_activation: boolean;
  /** False: letters stay in files on the server, and a new account waits for an operator. */
  sends_mail: boolean;
  /** `login`/`register`: the form carries the provider's widget every time. */
  captcha: { provider: string; site_key: string; login: boolean; register: boolean };
  csrf_token: string;
}

/**
 * Read the public sign-in state. This is the one endpoint that answers before an account exists in the session, so
 * it also supplies the CSRF token the sign-in and sign-up forms post with.
 */
export async function getAuthState(): Promise<AuthState> {
  const state = await request<AuthState>(`${apiBase}?action=auth_state`);
  csrfToken = state.csrf_token;
  return state;
}

/**
 * The first step of signing in. With two-factor sign-in on, the answer is not a session but `two_factor`: "code"
 * (ask for a code) or "setup" (an administrator who must set it up now — the secret comes along);
 * signInSecondFactor() ends it.
 */
export async function signIn(username: string, password: string, captchaToken = "", untilClosed = false): Promise<SignInStep> {
  const response = await post<SignInStep & { csrf_token?: string }>("login", {
    username,
    password,
    captcha_token: captchaToken,
    until_closed: untilClosed,
    touch: hasTouchScreen()
  }, { plain: true });
  // Signing in rotates the session, so adopt the token issued with it.
  if (typeof response.csrf_token === "string") csrfToken = response.csrf_token;
  endSaid = false;
  return response;
}

/** The second step: a code from the app, or a recovery code. Recovery codes come back once, after a forced setup. */
export async function signInSecondFactor(code: string): Promise<{ recovery_codes?: string[] }> {
  const response = await post<{ csrf_token?: string; recovery_codes?: string[] }>("login_2fa", { code, touch: hasTouchScreen() }, { plain: true });
  if (typeof response.csrf_token === "string") csrfToken = response.csrf_token;
  return response;
}

export async function getTwoFactor(): Promise<TwoFactorStatus> {
  const response = await request<{ twofa: TwoFactorStatus }>(`${apiBase}?action=twofa`);
  return response.twofa;
}

/** Start setting up: the password first; the secret and its otpauth:// address come back. */
export async function beginTwoFactor(currentPassword: string): Promise<TwoFactorSetup> {
  return post<TwoFactorSetup>("twofa_begin", { current_password: currentPassword });
}

/** Turn it on with the first code from the app; the recovery codes are shown once. */
export async function confirmTwoFactor(code: string): Promise<string[]> {
  const response = await post<{ recovery_codes: string[] }>("twofa_confirm", { code });
  return response.recovery_codes;
}

export async function disableTwoFactor(currentPassword: string, code: string): Promise<void> {
  await post<{ twofa: TwoFactorStatus }>("twofa_disable", { current_password: currentPassword, code });
}

export async function regenerateRecoveryCodes(currentPassword: string, code: string): Promise<string[]> {
  const response = await post<{ recovery_codes: string[] }>("twofa_recovery", { current_password: currentPassword, code });
  return response.recovery_codes;
}

/** An operator switches 2FA off for an account that lost its phone and its codes. */
export async function resetUserTwoFactor(userId: number): Promise<boolean> {
  const response = await post<{ removed: boolean }>("admin_user_twofa_reset", { user_id: userId });
  return response.removed;
}

/** Asks for a link for a new password by mail. The answer never says whether the address has an account. */
export async function forgottenPassword(email: string): Promise<void> {
  await post<{ success: true }>("password_forgotten", { email });
}

/** Whose password the link sets; with a new password, sets it. */
export async function passwordByLink(token: string, password?: string, again?: string): Promise<string> {
  return (await post<{ username: string }>("password_link", { token, ...(password === undefined ? {} : { password, password_confirm: again }) })).username;
}

export async function signUp(
  username: string,
  email: string,
  password: string,
  captchaToken?: string
): Promise<{ status: string; spooled: boolean }> {
  return post<{ status: string; spooled: boolean }>("register", {
    username,
    email,
    password,
    language: currentLanguage(),
    captcha_token: captchaToken ?? ""
  });
}

export async function activateAccount(token: string): Promise<{ username: string }> {
  return post<{ username: string }>("activate", { token });
}

export async function resendActivation(email: string): Promise<void> {
  await post<{ success: boolean }>("resend_activation", { email });
}

export async function browseLibrary(
  kind: LibraryKind,
  directoryId: number | null,
  queryText = "",
  page = 1,
  limit = 48,
  sort: LibrarySort = "title_asc",
  randomSeed = "",
  filters: LibraryFilters = {},
  /** Lets the caller give the request up: a listing nobody is waiting for any more. */
  signal?: AbortSignal
): Promise<LibraryPage | EmptyLibrary> {
  const query = new URLSearchParams({
    action: "browse",
    kind,
    page: String(page),
    limit: String(limit),
    sort
  });
  for (const [name, value] of Object.entries(filters)) {
    if (value) query.set(name, value);
  }
  // The seed keeps a random folder order stable while paging; a new seed reshuffles.
  if (sort === "random") {
    query.set("random_seed", randomSeed);
  }
  if (directoryId !== null) {
    query.set("directory_id", String(directoryId));
  }
  if (queryText.trim()) {
    query.set("query", queryText.trim());
  }
  const response = await request<{ library: LibraryPage | EmptyLibrary }>(`${apiBase}?${query}`, { signal });
  return response.library;
}

/** One file and the folder it lies in, for a link to a single title. */
export function getLibraryItem(kind: LibraryKind, id: number): Promise<{ item: MediaItem; directory_id: number | null }> {
  return request(`${apiBase}?${new URLSearchParams({ action: "item", kind, id: String(id) })}`);
}

/** Which part of a listing: from a place in it, or the window a track stands in (`offset` then answers for a track that is not there). */
export interface ListingPlace {
  offset: number;
  around?: number;
}

/** A window of a folder's tracks in the order they play: the listing's own, or a shuffle of it. */
export async function getQueuePage(
  directoryId: number,
  place: ListingPlace,
  options: { query?: string; filters?: LibraryFilters; sort?: LibrarySort; shuffleMode?: ShuffleMode; shuffleSeed?: string } = {}
): Promise<QueuePage> {
  const shuffleMode = options.shuffleMode ?? "off";
  const query = new URLSearchParams({
    action: "queue",
    kind: "music",
    directory_id: String(directoryId),
    offset: String(place.offset),
    limit: "160",
    sort: options.sort ?? "path_asc",
    shuffle_mode: shuffleMode,
    shuffle_seed: shuffleMode === "off" ? "" : (options.shuffleSeed ?? "")
  });
  for (const [name, value] of Object.entries(options.filters ?? {})) {
    if (value) query.set(name, value);
  }
  if (options.query?.trim()) query.set("query", options.query.trim());
  if (place.around !== undefined) query.set("around", String(place.around));
  const response = await request<{ queue: QueuePage }>(apiBase + "?" + query);
  return response.queue;
}

/**
 * What follows a film that has just reached its end. `next` is only ever the following episode of a series — the
 * one the player may roll into on its own.
 */
export async function getUpNext(mediaItemId: number, limit = 8): Promise<UpNext> {
  const query = new URLSearchParams({ action: "up_next", media_item_id: String(mediaItemId), limit: String(limit) });
  const response = await request<{ up_next: UpNext }>(`${apiBase}?${query}`);
  return response.up_next;
}

/** Which picture filters this library can offer, counted from the catalogue. */
export async function getLibraryFilters(kind: LibraryKind): Promise<LibraryFilterOptions> {
  const query = new URLSearchParams({ action: "library_filters", kind });
  const response = await request<{ filters: LibraryFilterOptions }>(`${apiBase}?${query}`);
  return response.filters;
}

/** The picture of a file. `revision` names the cover somebody gave it, so that another one has another address. */
export function previewUrl(mediaItemId: number, revision?: string | null, small = false): string {
  const query = new URLSearchParams({ action: "preview", media_item_id: String(mediaItemId), ...(revision ? { revision } : {}), ...(small ? { small: "1" } : {}) });
  return `${apiBase}?${query}`;
}

/**
 * The same for a card, as attributes of an image: the browser takes the small copy where it is enough. On a phone a card is
 * `onPhone` wide, said a little short of the truth so that a sharp screen settles for the small one too.
 */
export function cardPicture(mediaItemId: number, revision?: string | null, onPhone = "40vw"): { src: string; srcset: string; sizes: string } {
  const src = previewUrl(mediaItemId, revision);
  return { src, srcset: `${previewUrl(mediaItemId, revision, true)} 480w, ${src} 960w`, sizes: `(max-width: 40rem) ${onPhone}, 20rem` };
}

/** `keepalive` lets a request outlive the page that started it — the browser finishes it after the tab is gone. */
async function post<T>(action: string, payload: unknown, sending: Sending = {}): Promise<T> {
  if (!csrfToken) {
    await getAuthState();
  }
  return request<T>(`${apiBase}?action=${encodeURIComponent(action)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: sending.signal
  }, sending);
}

export async function createFileTransfer(mediaItemId: number, inline: boolean, signal?: AbortSignal): Promise<FileTransfer> {
  const response = await post<{ transfer: FileTransfer }>("file", {
    media_item_id: mediaItemId,
    inline
  }, { signal });
  return response.transfer;
}

/** A film played as it is, with what the server knows of the subtitle files beside it. */
export function createOriginalFilm(mediaItemId: number): Promise<{ transfer: FileTransfer } & OriginalFilm> {
  return post("file", { media_item_id: mediaItemId, inline: true });
}

/** A film's ticket for compatibility mode, and the tracks this account watches the film's folder with. */
export function createStereoTransfer(mediaItemId: number, signal?: AbortSignal): Promise<{ transfer: FileTransfer; tracks: RememberedTracks; shifts?: SubtitleShift[] }> {
  return post("stereo", { media_item_id: mediaItemId }, { signal });
}

/** Subtitles made for another release of this film come this much later (or earlier) for this account from now on. */
export async function rememberShift(mediaItemId: number, track: TrackWords, shiftMs: number): Promise<void> {
  await post("subtitle_shift", { media_item_id: mediaItemId, track, shift_ms: shiftMs }, { background: true });
}

/** What the next film of the folder is to start with. */
export async function rememberTracks(mediaItemId: number, tracks: Partial<RememberedTracks>): Promise<void> {
  await post("track_choice", { media_item_id: mediaItemId, ...tracks }, { background: true });
}

export async function createArchiveTransfer(
  mediaItemIds: number[],
  downloadName: string
): Promise<ArchiveTransfer> {
  const response = await post<{ transfer: ArchiveTransfer }>("archive", {
    media_item_ids: mediaItemIds,
    download_name: downloadName
  });
  return response.transfer;
}

/** What a searched or filtered listing holds, as one ZIP. */
export async function createSearchArchive(
  kind: LibraryKind,
  directoryId: number,
  query: string,
  filters: LibraryFilters,
  downloadName: string
): Promise<ArchiveTransfer> {
  const response = await post<{ transfer: ArchiveTransfer }>("search_archive", {
    kind, directory_id: directoryId, query, filters, download_name: downloadName
  });
  return response.transfer;
}

export async function createDirectoryArchive(
  kind: LibraryKind,
  directoryId: number,
  downloadName: string
): Promise<ArchiveTransfer> {
  const response = await post<{ transfer: ArchiveTransfer }>("directory_archive", {
    kind,
    directory_id: directoryId,
    download_name: downloadName
  });
  return response.transfer;
}

/** The account's stars or heart for a title. Without a connection they are taken as given, and told when it is back. */
export async function updateRating(item: MediaItem, changes: { rating?: number | null; favorite?: boolean }): Promise<RatingSummary> {
  const response = await tell<{ rating: RatingSummary }>("rating", { media_item_id: item.id, ...changes }, `${Object.keys(changes).join()} ${item.id}`);
  if (response) return response.rating;
  showToast(t("Brak połączenia. Zapisze się, gdy wróci."));
  return {
    user_rating: changes.rating === undefined ? item.rating : changes.rating, user_favorite: changes.favorite ?? item.favorite,
    avg_rating: item.avg_rating, rating_count: item.rating_count, favorite_count: item.favorite_count
  };
}

/**
 * Stars for the playlist itself — the choosing, not the songs. Passing null clears the vote, the way clicking the
 * same star twice does for a track.
 */
export async function rateCollection(
  collectionId: number,
  rating: number | null
): Promise<CollectionRatingSummary> {
  const response = await post<{ rating: CollectionRatingSummary }>("collection_rating", {
    collection_id: collectionId,
    rating
  });
  return response.rating;
}

/**
 * Hand one folder, playlist, film or track to somebody without an account. The token comes back exactly once — it is stored
 * only as a hash, so a link that is not copied now cannot be recovered later, only reissued.
 */
export async function createGuestLink(request: {
  target_kind: GuestTarget;
  target_id: number;
  days: number;
  max_downloads: number;
  /** Empty for none. */
  password: string;
}): Promise<GuestLink> {
  const response = await post<{ link: GuestLink }>("guest_link_create", request);
  return response.link;
}

/** Everybody's links, for the administrator: those that still open something, or all of them. */
export async function getHouseLinks(open: boolean, page: number): Promise<{ links: HouseLinkRow[]; total: number }> {
  return request(`${apiBase}?${new URLSearchParams({ action: "admin_guest_links", open: open ? "1" : "0", page: String(page) })}`);
}

export async function closeHouseLink(linkId: number): Promise<void> {
  await post<{ success: true }>("admin_guest_link_revoke", { link_id: linkId });
}

/** The links this account handed out: every one that still opens something, and the last `limit` of the others. */
export async function getGuestLinks(): Promise<{ links: GuestLinkRow[]; total: number; limit: number }> {
  return request(apiBase + "?action=guest_links");
}

export async function revokeGuestLink(linkId: number): Promise<void> {
  await post<{ success: true }>("guest_link_revoke", { link_id: linkId });
}

export async function revokeAllGuestLinks(): Promise<void> {
  await post<{ success: true }>("guest_link_revoke", { all: true });
}

/** The weekly "what is new in the library" subscription. */
export async function getDigest(): Promise<DigestSubscription> {
  const response = await request<{ digest: DigestSubscription }>(apiBase + "?action=digest");
  return response.digest;
}

export async function setDigestFrequency(frequency: DigestFrequency): Promise<DigestSubscription> {
  const response = await post<{ success: true; digest: DigestSubscription }>("digest_subscribe", { frequency });
  return response.digest;
}

/** Run the digest now (administrators): ignores the weekly wait, not the choice. */
export async function sendDigestNow(): Promise<{ sent: number; skipped: number; empty: number; failed?: number; failed_recipients?: string[]; spooled: boolean }> {
  return post<{ sent: number; skipped: number; empty: number; spooled: boolean }>("digest_send", {});
}

/** Sessions that are open right now. An administrator may name an account; anybody else gets their own, whatever they ask for. */
export async function getActiveSessions(userId?: number): Promise<ActiveSession[]> {
  const query = new URLSearchParams({ action: "sessions" });
  if (userId) query.set("user_id", String(userId));
  const response = await request<{ sessions: ActiveSession[] }>(apiBase + "?" + query);
  return response.sessions;
}

/**
 * Close one session, or every session of an account except this browser. It takes effect on the closed session's
 * next request to the server — there is no way to reach into another browser and end it sooner.
 */
export async function revokeSession(
  target: { fingerprint: string } | { others: true; userId?: number }
): Promise<number> {
  const response = await post<{ success: true; closed: number }>("session_revoke",
    "fingerprint" in target
      ? { fingerprint: target.fingerprint }
      : { others: true, ...(target.userId ? { user_id: target.userId } : {}) });
  return response.closed;
}

/** Every device of this account and what it has in its player. */
export async function getPlaybackQueues(deviceId: string): Promise<PlaybackQueueDevice[]> {
  const query = new URLSearchParams({ action: "playback_queues", device_id: deviceId });
  const response = await request<{ devices: PlaybackQueueDevice[] }>(apiBase + "?" + query);
  return response.devices;
}

/**
 * Tell the server what this device is playing. The answer names the device that took this queue over, when one did
 * — that is how a handover reaches a player that has no socket to listen on: it finds out from the save it was
 * making anyway.
 */
export async function savePlaybackQueue(
  state: {
    device_id: string;
    device_label: string;
    source: QueueSourceState | null;
    offset: number;
    total: number;
    media_item_id: number | null;
    position_ms: number;
    is_playing: boolean;
    repeat: RepeatMode;
    context: string;
  },
  options: { keepalive?: boolean } = {}
): Promise<{ success: true; yielded_to: string | null }> {
  return post<{ success: true; yielded_to: string | null }>("playback_queue_save", state, { ...options, background: true });
}

/** Take another device's queue over; the state comes back as it was claimed. */
export async function claimPlaybackQueue(
  deviceId: string,
  deviceLabel: string,
  fromDeviceId: string
): Promise<PlaybackQueueDevice> {
  const response = await post<{ queue: PlaybackQueueDevice }>("playback_queue_claim", {
    device_id: deviceId,
    device_label: deviceLabel,
    from_device_id: fromDeviceId
  });
  return response.queue;
}

/** Removes another device's stored queue from the list ("Zapomnij to urządzenie"). */
export async function forgetPlaybackQueue(deviceId: string, forgetDeviceId: string): Promise<void> {
  await post<{ success: true; forgotten: boolean }>("playback_queue_forget", {
    device_id: deviceId,
    forget_device_id: forgetDeviceId
  });
}

/** A starred visualizer preset: its identifier and the name the panel showed for it. */
export interface VisualizerFavorite {
  id: string;
  label: string;
}

/**
 * The account's favourite visualizer presets, by visualizer, in the order they were starred.
 * `stored` false: a guest, or an install before migration 040 — the browser keeps them instead.
 */
export async function getVisualizerFavorites(): Promise<{ stored: boolean; favorites: Record<string, VisualizerFavorite[]> }> {
  const query = new URLSearchParams({ action: "visualizer_favorites" });
  return request<{ stored: boolean; favorites: Record<string, VisualizerFavorite[]> }>(apiBase + "?" + query);
}

/** Star or unstar presets of one visualizer; the answer is its list as it now stands. */
export async function saveVisualizerFavorites(
  visualizerId: string,
  presets: readonly { id: string; label: string; favorite: boolean }[]
): Promise<VisualizerFavorite[]> {
  const response = await post<{ success: true; favorites: VisualizerFavorite[] }>("visualizer_favorites_save", {
    visualizer_id: visualizerId,
    presets
  });
  return response.favorites;
}

/** `leaving`: the page is going away, and the request has to outlive it. */
export async function recordPlayback(
  mediaItemId: number,
  event: "start" | "progress" | "complete",
  positionMs = 0,
  leaving = false
): Promise<void> {
  // Every beginning counts; of the places only the last one does.
  const slot = event === "start" ? `start ${mediaItemId} ${Date.now()}` : `place ${mediaItemId}`;
  await tell("playback", { media_item_id: mediaItemId, event, position_ms: Math.max(0, Math.round(positionMs)) }, slot, { keepalive: leaving, background: true });
}

/** Changes only the fields it is given (empty text means none), or takes every change back with `restore`; the words shown from now on. */
export async function saveMetadata(mediaItemId: number, changes: Partial<Record<keyof ItemWords, string>> | { restore: true }): Promise<ItemWords> {
  return (await post<{ metadata: ItemWords }>("metadata", { media_item_id: mediaItemId, ...changes })).metadata;
}

export async function getAccount(username?: string): Promise<AccountData> {
  const query = new URLSearchParams({ action: "account" });
  if (username) query.set("username", username);
  const response = await request<{ account: AccountData }>(`${apiBase}?${query}`);
  return response.account;
}

export async function searchProfiles(queryText: string, signal?: AbortSignal): Promise<ProfileSuggestion[]> {
  const query = new URLSearchParams({ action: "profile_search", query: queryText });
  const response = await request<{ profiles: ProfileSuggestion[] }>(`${apiBase}?${query}`, { signal });
  return response.profiles;
}

export async function setProfileVisibility(isPublic: boolean): Promise<{ success: true; is_public: boolean }> {
  return post<{ success: true; is_public: boolean }>("profile_visibility", { is_public: isPublic });
}

/** Saves only what is named; the rest stays as another device may have set it since this page was opened. */
export async function saveUserPreferences(preferences: Partial<UserPreferences>): Promise<UserPreferences> {
  // The server remembers nothing for a shared account, so what this browser chose before goes with the new choice.
  const earlier = account?.is_guest ? guestPreferences() : {};
  const changed = { ...earlier, ...preferences, ...(earlier.queue || preferences.queue ? { queue: { ...earlier.queue, ...preferences.queue } } : {}) };
  const response = await post<{ success: true; preferences: UserPreferences }>("account_preferences", { preferences: changed });
  if (account?.is_guest) {
    try { localStorage.setItem(GUEST_PREFERENCES, JSON.stringify(response.preferences)); } catch { /* pamięć przeglądarki może być niedostępna */ }
  }
  return response.preferences;
}

export interface AccountEntriesWanted {
  section: "recent" | "favorites" | "rated";
  kind: LibraryKind;
  sort: AccountEntrySort;
  filter: AccountEntryFilter;
  query: string;
  page: number;
  limit: number;
  username: string;
  randomSeed: string;
}

export async function getAccountEntries({ randomSeed, page, limit, ...wanted }: AccountEntriesWanted): Promise<AccountEntryPage> {
  const query = new URLSearchParams({ action: "account_entries", ...wanted, page: String(page), limit: String(limit) });
  if (wanted.sort === "random") query.set("random_seed", randomSeed);
  return (await request<{ entries: AccountEntryPage }>(`${apiBase}?${query}`)).entries;
}

/**
 * The start page: the libraries, the title to carry on with and every shelf, in one request. With `shelf` only
 * that shelf comes back (for "Zobacz wszystkie", up to 60 cards, and for a re-roll); `seed` names the draw of the
 * random shelves and of "Zaskocz mnie" — the same seed is the same draw.
 */
export async function getHome(options: { limit?: number; shelf?: string; seed?: string; signal?: AbortSignal } = {}): Promise<HomeData> {
  const query = new URLSearchParams({ action: "home" });
  if (options.limit !== undefined) query.set("limit", String(options.limit));
  if (options.shelf) query.set("shelf", options.shelf);
  if (options.seed) query.set("seed", options.seed);
  const response = await request<{ home: HomeData }>(`${apiBase}?${query}`, { signal: options.signal });
  return response.home;
}

/**
 * "Nie proponuj": never offer this file or folder on the start page again (or,
 * with `hidden` false, offer it again). Answers with how many are hidden now.
 */
export async function dismissHomeCard(key: string, hidden = true): Promise<number> {
  const response = await post<{ success: true; dismissed_count: number }>("home_dismiss", { key, hidden });
  return response.dismissed_count;
}

/** Offer again everything this account has asked not to be offered. */
export async function restoreHomeCards(): Promise<void> {
  await post<{ success: true; dismissed_count: number }>("home_dismiss", { reset: true });
}

/** Take a title off the "continue" shelves (or put it back) without touching its play history. */
export async function dismissContinue(mediaItemId: number, hidden = true): Promise<void> {
  await post<{ success: true; hidden: boolean }>("continue_dismiss", {
    media_item_id: mediaItemId,
    hidden
  });
}

export async function getCollections(
  kind?: LibraryKind,
  options: {
    owner?: "mine" | "others" | "all"; visibility?: "private" | "public" | "all"; sort?: CollectionSort;
    /** Without stars, plays, covers and the size of a smart list: that takes the server a while for each smart one. */
    namesOnly?: boolean;
  } = {}
): Promise<UserCollection[]> {
  const query = new URLSearchParams({ action: "collections" });
  if (kind) query.set("kind", kind);
  query.set("owner", options.owner ?? "mine");
  query.set("visibility", options.visibility ?? "all");
  query.set("sort", options.sort ?? "updated_desc");
  if (options.namesOnly) query.set("names", "1");
  const response = await request<{ collections: UserCollection[] }>(apiBase + "?" + query);
  return response.collections;
}

/**
 * One page of a playlist.
 *
 * `sort` orders the whole playlist server-side; "random" carries a seed so the
 * order survives paging. The player pages a shuffled queue by absolute `offset`,
 * which then wins over `page`.
 */
export async function getCollection(
  collectionId: number,
  page = 1,
  limit = 100,
  options: { sort?: CollectionItemSort; shuffleSeed?: string; signal?: AbortSignal } & Partial<ListingPlace> = {}
): Promise<CollectionPage> {
  const sort = options.sort ?? (options.shuffleSeed ? "random" : "position");
  const query = new URLSearchParams({
    action: "collection",
    collection_id: String(collectionId),
    page: String(page),
    limit: String(limit),
    sort,
    shuffle_seed: sort === "random" ? (options.shuffleSeed ?? "") : "",
    offset: String(options.offset ?? 0)
  });
  if (options.around !== undefined) query.set("around", String(options.around));
  const response = await request<{ collection: CollectionPage }>(apiBase + "?" + query, { signal: options.signal });
  return response.collection;
}

/** The playlist's own cover; 404 when it has none, which the card treats as "try the next". */
export function collectionPreviewUrl(collectionId: number, revision = ""): string {
  const query = new URLSearchParams({ action: "collection_preview", collection_id: String(collectionId) });
  if (revision) query.set("revision", revision);
  return `${apiBase}?${query}`;
}

/** Passing null removes the own cover and restores the one drawn from the tracks. */
export async function saveCollectionArtwork(collectionId: number, dataUrl: string | null): Promise<void> {
  await post<{ success: true }>("collection_artwork", { collection_id: collectionId, data_url: dataUrl });
}

export async function createCollectionArchive(
  collectionId: number,
  downloadName: string
): Promise<ArchiveTransfer> {
  const response = await post<{ transfer: ArchiveTransfer }>("collection_archive", {
    collection_id: collectionId,
    download_name: downloadName
  });
  return response.transfer;
}

export async function createCollection(payload: {
  name: string;
  description?: string;
  media_kind: LibraryKind;
  rules: CollectionRules | null;
  queue_rating?: CollectionQueueRating;
  queue_favorite?: CollectionQueueFavorite;
}): Promise<number> {
  const response = await post<{ success: true; id: number }>("collection_create", payload);
  return response.id;
}

/** How many items the rules find for whoever asks; nothing is saved. */
export async function countByRules(mediaKind: LibraryKind, rules: CollectionRules, signal: AbortSignal): Promise<number> {
  return (await post<{ count: number }>("collection_count", { media_kind: mediaKind, rules }, { signal })).count;
}

export async function updateCollection(
  collectionId: number,
  changes: {
    name?: string;
    description?: string;
    queue_rating?: CollectionQueueRating;
    queue_favorite?: CollectionQueueFavorite;
    rules?: CollectionRules;
  }
): Promise<void> {
  await post<{ success: true }>("collection_update", { collection_id: collectionId, ...changes });
}

/** Swap one item with its neighbour — O(1) server-side, no full-list rewrite. */
/** The item it changed places with, or null at the edge of the list. */
export async function moveCollectionItem(
  collectionId: number,
  mediaItemId: number,
  direction: "up" | "down"
): Promise<number | null> {
  const response = await post<{ success: true; neighbour_id: number | null }>("collection_move", {
    collection_id: collectionId,
    media_item_id: mediaItemId,
    direction
  });
  return response.neighbour_id;
}

export async function deleteCollection(collectionId: number): Promise<void> {
  await post<{ success: true }>("collection_delete", { collection_id: collectionId });
}

/** Files picked one by one, in their order, or a whole folder. */
export type PickedItems = { media_item_ids: number[] } | { kind: LibraryKind; directory_id: number };

/** Puts files on a list, at its end, or takes them off; which of them really came or went, for taking it back. */
export async function setCollectionItems(collectionId: number, what: PickedItems, included: boolean): Promise<number[]> {
  return (await post<{ changed: number[] }>("collection_item", { collection_id: collectionId, ...what, included })).changed;
}

/** Gives files a heart or takes it away; which of them changed. */
export async function setFavorites(mediaItemIds: number[], favorite: boolean): Promise<number[]> {
  return (await post<{ changed: number[] }>("favorites", { media_item_ids: mediaItemIds, favorite })).changed;
}

/** The words the files of an album share. Null is what the file itself says, and empty is none. */
export type SharedWords = Partial<Record<"artist" | "album" | "year" | "genre", string | null>>;
export type Correction = SharedWords & { media_item_ids: number[] };

/** Gives many files the same words; the answer takes it back. */
export async function correctMany(changes: Correction[]): Promise<Correction[]> {
  return (await post<{ before: Correction[] }>("corrections", { changes })).before;
}

export async function setCollectionShared(collectionId: number, shared: boolean): Promise<void> {
  await post<{ success: true }>("collection_share", { collection_id: collectionId, shared });
}

/** The mark of the cover that is there now, or null when it is the file's own again. */
export async function saveArtwork(mediaItemId: number, dataUrl: string | null): Promise<string | null> {
  return (await post<{ artwork_revision: string | null }>("artwork", { media_item_id: mediaItemId, data_url: dataUrl })).artwork_revision;
}

/** One page of the audit trail, newest first. */
export async function getActivity(
  options: { event?: string; actor?: number | null; page?: number; limit?: number } = {}
): Promise<ActivityPage> {
  const query = new URLSearchParams({
    action: "admin_activity",
    page: String(options.page ?? 1),
    limit: String(options.limit ?? 25)
  });
  if (options.event) query.set("event", options.event);
  if (options.actor) query.set("actor", String(options.actor));
  const response = await request<{ activity: ActivityPage }>(`${apiBase}?${query}`);
  return response.activity;
}

/**
 * Addresses of the two export downloads. Both files carry item identifiers rather than paths — they restore into
 * this server exactly and tell nobody how the library is arranged on disk.
 */
export function collectionExportUrl(collectionId: number, format: "m3u" | "xspf"): string {
  return `${apiBase}?action=collection_export&collection_id=${collectionId}&format=${format}`;
}

/** The CSV is written for the spreadsheet of whoever reads the page: a Polish one splits its columns at semicolons. */
export function ratingsExportUrl(format: "csv" | "json" = "csv"): string {
  return `${apiBase}?action=ratings_export&format=${format}${currentLanguage() === "pl" ? "&separator=semicolon" : ""}`;
}

/** Hand an uploaded playlist or ratings file to the server. */
export async function startImport(
  file: File,
  mediaKind: LibraryKind
): Promise<ImportStatus> {
  const packed = typeof CompressionStream === "function";
  const bytes = new Uint8Array(await (packed ? new Response(file.stream().pipeThrough(new CompressionStream("gzip"))) : file).arrayBuffer());
  let binary = "";
  // Chunked, because spreading a two-megabyte array into String.fromCharCode
  // overflows the argument list.
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  const response = await post<{ import: ImportStatus }>("import_start", {
    content: btoa(binary),
    packed,
    source_name: file.name,
    media_kind: mediaKind
  });
  return response.import;
}

/** The uploads this account has not finished with, and the largest file the server takes. */
export async function getImports(): Promise<{ pending: PendingImport[]; max_bytes: number }> {
  return (await request<{ imports: { pending: PendingImport[]; max_bytes: number } }>(`${apiBase}?action=imports`)).imports;
}

export async function getImport(importId: number): Promise<ImportStatus> {
  return (await request<{ imports: ImportStatus }>(`${apiBase}?action=imports&import_id=${importId}`)).imports;
}

export async function resolveImportEntry(
  entryId: number,
  decision: "choose" | "skip",
  mediaItemId?: number
): Promise<{ success: boolean; state: "matched" | "skipped" }> {
  return post("import_resolve", {
    entry_id: entryId,
    decision,
    ...(mediaItemId === undefined ? {} : { media_item_id: mediaItemId })
  });
}

export async function applyImport(
  importId: number,
  name?: string
): Promise<{ success: boolean; kind: string; collection_id?: number; written: number; duplicates: number }> {
  return post("import_apply", { import_id: importId, ...(name ? { name } : {}) });
}

export async function discardImport(importId: number): Promise<{ success: boolean }> {
  return post("import_discard", { import_id: importId });
}

/** The same queue read as folders instead of as works. */
export async function getTitleFolders(status = "review"): Promise<TitleLookupFolderPage> {
  const response = await request<{ folders: TitleLookupFolderPage }>(
    `${apiBase}?action=admin_title_folders&status=${encodeURIComponent(status)}`
  );
  return response.folders;
}

/** The individual works inside a folder, so a year can be typed per episode. */
export async function getTitleFolderWorks(
  folder: string,
  status = "review"
): Promise<{ folder: string; works: TitleLookupFolderWork[]; total?: number; truncated?: boolean }> {
  const query = new URLSearchParams({
    action: "admin_title_folder_works",
    folder,
    status
  });
  const response = await request<{
    works: { folder: string; works: TitleLookupFolderWork[]; total?: number; truncated?: boolean };
  }>(`${apiBase}?${query}`);
  return response.works;
}

export async function decideTitleFolder(payload: {
  folder: string;
  status?: string;
  genres?: number[];
  year?: number | null;
  /** Years typed against individual works, keyed by lookup id. */
  years?: Record<number, number>;
}): Promise<{ success: boolean; works: number; files: number; closed: boolean }> {
  return post("admin_title_folder_decide", payload);
}

export async function getTitleLookups(
  options: { status?: string; page?: number; limit?: number } = {}
): Promise<TitleLookupPage> {
  const query = new URLSearchParams({
    action: "admin_title_lookups",
    status: options.status ?? "review",
    page: String(options.page ?? 1),
    limit: String(options.limit ?? 25)
  });
  const response = await request<{ lookups: TitleLookupPage }>(`${apiBase}?${query}`);
  return response.lookups;
}

/**
 * Settle one uncertain lookup. "confirm" takes one of the candidates the matcher weighed, "manual" sets the genres
 * and year by hand, and "skip" says this work has no external genre — all three write 'manual' as the source,
 * which is what stops a later run from quietly undoing the decision.
 */
export async function decideTitleLookup(payload: {
  id: number;
  decision: "confirm" | "skip" | "manual";
  filmweb_id?: number;
  genres?: number[];
  year?: number | null;
}): Promise<{ success: boolean; status: string; closed: boolean }> {
  // Through post(), not request(): post() is what carries the CSRF header, and
  // a write that goes without it is refused with a 403.
  return post("admin_title_lookup_decide", payload);
}

export async function getAdmin(): Promise<AdminData> {
  const response = await request<{ admin: AdminData }>(`${apiBase}?action=admin`);
  return response.admin;
}

/** The parts of the panel's data that move while a scan or a metadata batch runs. */
type IndexingStatus = Pick<AdminData, "catalog" | "scans" | "metadata" | "metadata_failures">;

/** Whether the bridge answers the small status action; unknown until it has been asked once. */
let indexingStatusOffered: boolean | null = null;

/** What the Indexing section re-reads every few seconds while it is open. */
export async function getIndexingStatus(): Promise<IndexingStatus> {
  if (indexingStatusOffered !== false) {
    try {
      const response = await request<{ indexing?: IndexingStatus }>(`${apiBase}?action=admin_indexing_status`, {}, { background: true });
      if (response.indexing && Array.isArray(response.indexing.catalog) && Array.isArray(response.indexing.scans)) {
        indexingStatusOffered = true;
        return response.indexing;
      }
      indexingStatusOffered = false;
    } catch (error) {
      if (!(error instanceof ApiError) || ![400, 404, 405].includes(error.status)) throw error;
      indexingStatusOffered = false;
    }
  }
  return getAdmin();
}

export async function savePermissionGroup(group: Partial<PermissionGroup>): Promise<PermissionGroup[]> {
  const response = await post<{ groups: PermissionGroup[] }>("admin_group_save", group);
  return response.groups;
}

export async function deletePermissionGroup(id: number, replacementId: number | null): Promise<PermissionGroup[]> {
  const response = await post<{ groups: PermissionGroup[] }>("admin_group_delete", {
    id,
    replacement_id: replacementId
  });
  return response.groups;
}

/** Save some settings. Whatever is left out stays as it is on the server. Returns them as stored, so callers adopt what the server decided. */
export async function saveAdminSettings(settings: Partial<AdminSettings>): Promise<AdminSettings> {
  const response = await post<{ success: true; settings: AdminSettings }>("admin_settings", settings);
  return response.settings;
}

/** Lift a step-up pause or block (and forget its counts); returns the list as it now stands. */
export async function releaseStepUp(subject: string): Promise<StepUpSubject[]> {
  const response = await post<{ stepup: StepUpSubject[] }>("admin_stepup_release", { subject });
  return response.stepup;
}

/** How checking one folder ended: `started` is still at it. */
export interface FolderCheck { status: "completed" | "started" | "already_running" | "failed"; new?: number; updated?: number; moved?: number; missing?: number }

export async function checkFolder(kind: LibraryKind, directoryId: number): Promise<FolderCheck> {
  return (await post<{ scan: FolderCheck }>("admin_scan", { kind, directory_id: directoryId })).scan;
}

export async function startCatalogScan(root: string, kind: string): Promise<void> {
  await post<{ scan: { status: string; root: string } }>("admin_scan", { root, kind });
}

export async function startMetadataWorker(limit: number): Promise<{ status: string }> {
  const response = await post<{ metadata: { status: string } }>("admin_metadata", { limit });
  return response.metadata;
}

export async function askForBackup(operation: "start" | "status"): Promise<BackupState> {
  return (await post<{ backup: BackupState }>("admin_backup", { operation })).backup;
}

export async function getServerHealth(): Promise<HealthRow[]> {
  return (await request<{ health: { rows: HealthRow[] } }>(`${apiBase}?action=admin_health`)).health.rows;
}

export async function getDuplicates(page: number): Promise<Duplicates> {
  return (await request<{ duplicates: Duplicates }>(`${apiBase}?action=admin_duplicates&page=${page}`)).duplicates;
}

/**
 * Queue failed metadata readings again — one file's, or all of them (`null`) —
 * and start the worker on them. `requeued` is how many jobs went back.
 */
export async function retryMetadata(mediaItemId: number | null): Promise<{
  requeued: number;
  metadata: { status: string } | null;
}> {
  return post<{ requeued: number; metadata: { status: string } | null }>(
    "admin_metadata_retry",
    mediaItemId === null ? {} : { media_item_id: mediaItemId }
  );
}

/** Look up genre and release year for the next batch of films and series. */
export async function startTitleWorker(limit = 50, root = "movies"): Promise<{ status: string }> {
  const response = await post<{ title_worker: { status: string } }>("admin_title_worker", { limit, root });
  return response.title_worker;
}

/** What the server did over the last `hours`, one sample a minute. */
export async function serverStats(hours: number): Promise<ServerStats> {
  const response = await post<{ stats: ServerStats }>("admin_stats", { hours }, { background: true });
  return response.stats;
}

export async function subtitleCacheStatus(): Promise<SubtitleCacheStatus> {
  const response = await post<{ subtitles: SubtitleCacheStatus }>("admin_subtitles", { operation: "status" });
  return response.subtitles;
}

export async function startSubtitleCache(payload: { root: string; mode: "missing" | "refresh" }): Promise<SubtitleCacheStatus> {
  const response = await post<{ subtitles: SubtitleCacheStatus }>("admin_subtitles", { operation: "start", ...payload });
  return response.subtitles;
}

/**
 * The permission group is the single source of truth for an account's rights;
 * the "guest" nature of an account is simply membership of the system guest group.
 */
/** Makes an account: with a password, or for somebody who sets their own through the link in the answer. */
export async function createUser(payload: {
  username: string;
  role: UserRole;
  permission_group_id: number;
} & ({ password: string; password_confirm: string } | { invite: true })): Promise<string | undefined> {
  return (await post<{ success: true; id: number; link?: string }>("admin_user_create", payload)).link;
}

/** A new link through which somebody sets the password of their account; the one before it stops working. */
export async function makePasswordLink(userId: number): Promise<string> {
  return (await post<{ link: string }>("admin_user_password_link", { user_id: userId })).link;
}

export async function updateUser(payload: {
  user_id: number;
  role: UserRole;
  is_active?: boolean;
  /** Blocks the account (true) or lifts a block (false); a pending account is blocked only this way. */
  disabled?: boolean;
  permission_group_id: number;
  password?: string;
  password_confirm?: string;
}): Promise<{ is_active?: boolean; disabled?: boolean }> {
  // The state the server settled on: an unticked box disables an active
  // account but leaves a pending one pending, so the card repaints from this.
  return post<{ success: true; is_active?: boolean; disabled?: boolean }>("admin_user_update", payload);
}

export async function activateUser(userId: number): Promise<void> {
  await post<{ success: true }>("admin_user_activate", { user_id: userId });
}

/** What deleting an account takes with it (UserAdmin::deleteUser). */
interface AccountFootprint {
  ratings: number;
  favorites: number;
  collections: number;
  collection_votes: number;
  history: number;
  guest_links: number;
  sessions: number;
}

/** Counted only: nothing is deleted. */
export async function previewUserDeletion(userId: number): Promise<AccountFootprint> {
  const response = await post<{ success: true; removes: AccountFootprint }>("admin_user_delete", { user_id: userId, dry_run: true });
  return response.removes;
}

/** Deletes the account and everything that is its own; `confirmUsername` is its name, typed. */
export async function deleteUser(userId: number, confirmUsername: string): Promise<AccountFootprint> {
  const response = await post<{ success: true; removed: AccountFootprint }>("admin_user_delete", { user_id: userId, confirm_username: confirmUsername });
  return response.removed;
}

export async function resendUserActivation(userId: number): Promise<{ spooled: boolean }> {
  return post<{ success: true; spooled: boolean }>("admin_user_resend_activation", { user_id: userId });
}

export async function changePassword(
  currentPassword: string,
  newPassword: string,
  newPasswordConfirm: string
): Promise<{ guest_links: number }> {
  return post<{ success: true; guest_links: number }>("account_password", {
    current_password: currentPassword,
    new_password: newPassword,
    new_password_confirm: newPasswordConfirm
  });
}

/** Success only means the request was accepted; the address changes after the mailed link is opened. */
/** Signing in with a phone, on the screen that shows the code: a new one, and what became of it. */
export function askForDeviceCode(): Promise<{ code: string; expires_in: number }> {
  return post("device_code", { touch: hasTouchScreen() }, { plain: true });
}
export function collectDeviceSignIn(): Promise<{ state: "waiting" | "expired" | "refused" | "signed_in" }> {
  return post("device_code_state", { touch: hasTouchScreen() }, { plain: true });
}

/** The same on the phone: what the code belongs to, and the answer. */
export function lookAtDevice(code: string): Promise<{ device: string; nearby: boolean }> {
  return post("device_login", { code });
}
export async function answerDevice(code: string, allow: boolean): Promise<void> {
  await post("device_login", { code, allow });
}

export async function requestEmailChange(
  email: string,
  currentPassword: string
): Promise<{ spooled: boolean }> {
  return post<{ success: true; spooled: boolean }>("account_email_request", {
    email,
    current_password: currentPassword
  });
}

export async function confirmEmailChange(token: string): Promise<{ username: string }> {
  return post<{ success: true; username: string }>("email_change_confirm", { token });
}

export async function logout(): Promise<void> {
  try {
    await post<{ success: true }>("logout", {}, { background: true });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
  }
  csrfToken = null;
}

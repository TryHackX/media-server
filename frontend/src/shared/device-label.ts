/**
 * What this browser is called in the device list of the playback queue. The name is kept in this browser, not with
 * the account: it belongs to the device, which is the whole point of having it.
 */
import { t } from "./i18n";

const LABEL_KEY = "media-device-label";
/** What the bridge stores: `device_label` is checked with `strlen`, so 64 bytes, not characters. */
const LABEL_MAX_BYTES = 64;
const TELEVISION = "Telewizor";
const UNKNOWN = "Nieznane urządzenie";

const listeners = new Set<() => void>();

/**
 * A name as the bridge will take it: one line, single spaces, at most 64 bytes. A name over the limit would be
 * refused by the bridge, and a refused queue save is silent — that device would simply stop showing up on the
 * others.
 */
export function normaliseDeviceLabel(value: string): string {
  const clean = value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  const encoder = new TextEncoder();
  let fitted = "";
  let used = 0;
  for (const character of clean) {
    used += encoder.encode(character).length;
    if (used > LABEL_MAX_BYTES) break;
    fitted += character;
  }
  return fitted.trim();
}

/**
 * The name read from a user agent, coarse on purpose: anything finer would be
 * guesswork dressed up as fact. The list of sessions reads the same ones
 * (LegacySessionBridge::deviceLabel, tests/device-names.json). An iPad signs
 * itself as a Mac; that it is one shows only in the screen it has.
 */
export function agentLabel(agent: string, touch: boolean): string {
  if (/Tizen|Web0S|SMART-?TV|BRAVIA|Google ?TV|Android TV|CrKey|\bAFT[A-Z]/i.test(agent)) return TELEVISION;
  const system = /Android/i.test(agent) ? "Android"
    : /iPhone|iPod/i.test(agent) ? "iPhone"
      : /iPad/i.test(agent) ? "iPad"
        : /Windows/i.test(agent) ? "Windows"
          : /CrOS/.test(agent) ? "Chromebook"
            : /Mac OS X/i.test(agent) ? (touch ? "iPad" : "macOS")
              : /Linux/i.test(agent) ? "Linux"
                : UNKNOWN;
  const browser = /Edg(A|iOS)?\//.test(agent) ? "Edge"
    : /OP[RT]\//.test(agent) ? "Opera"
      : /SamsungBrowser\//.test(agent) ? "Samsung Internet"
        : /(Firefox|FxiOS)\//.test(agent) ? "Firefox"
          : /(Chrome|CriOS)\//.test(agent) ? "Chrome"
            : /Safari\//.test(agent) ? "Safari"
              : "";
  return browser ? `${system} · ${browser}` : system;
}

/** A television, or something else with no pointer at all: it is steered with arrows. */
export const isTelevision = (): boolean => agentLabel(navigator.userAgent ?? "", false) === TELEVISION || window.matchMedia("(any-pointer: none)").matches;

/** Whether this is an iPad's screen or a phone's rather than a computer's. */
export const hasTouchScreen = (): boolean => navigator.maxTouchPoints > 1;

/** A stored name in the reader's language: the two words of ours are kept in Polish. */
export function deviceName(label: string): string {
  const word = [TELEVISION, UNKNOWN].find((ours) => label === ours || label.startsWith(`${ours} · `));
  return word ? t(word) + label.slice(word.length) : label || t(UNKNOWN);
}

/** The name somebody gave this browser, or "" when it has none of its own. */
export function ownDeviceLabel(): string {
  try {
    return normaliseDeviceLabel(localStorage.getItem(LABEL_KEY) ?? "");
  } catch {
    return "";
  }
}

/**
 * Rename this browser; an empty name gives it back the one read from its user agent.
 *
 * Returns the name now stored ("" for none). Whoever listens — the queue writer —
 * hears of it at once, so the other devices see the new name without waiting for
 * the next track change.
 */
export function setDeviceLabel(value: string): string {
  const own = normaliseDeviceLabel(value);
  try {
    if (own) localStorage.setItem(LABEL_KEY, own);
    else localStorage.removeItem(LABEL_KEY);
  } catch {
    // Storage can be unavailable (private mode, blocked site data). The rename
    // then does not stick, because there is nowhere to keep it.
  }
  for (const listener of listeners) listener();
  return ownDeviceLabel();
}

export function onDeviceLabelChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

import type { KeyedCaptchaProvider } from "./types";

const KEYED: readonly string[] = ["recaptcha", "recaptcha_v3", "hcaptcha", "turnstile"] satisfies KeyedCaptchaProvider[];

export interface CaptchaKeyFields {
  site: string;
  /** Always empty for a stored key: the server never sends one back. */
  secret: string;
}

export function isKeyedProvider(provider: string): provider is KeyedCaptchaProvider {
  return KEYED.includes(provider);
}

/**
 * The two key fields of the panel, shared by every provider that needs keys: what they show when
 * another provider is chosen, and what a save sends - only the keys somebody really changed.
 */
export class CaptchaKeys {
  private readonly typed = new Map<KeyedCaptchaProvider, CaptchaKeyFields>();
  private stored: Partial<Record<KeyedCaptchaProvider, string>>;
  private current: KeyedCaptchaProvider | null = null;

  public constructor(stored: Partial<Record<KeyedCaptchaProvider, string>>) {
    this.stored = stored;
  }

  /** What the fields hold for the provider just chosen; `fields` is what stood in them until now. */
  public choose(provider: string, fields: CaptchaKeyFields): CaptchaKeyFields {
    this.keep(fields);
    this.current = isKeyedProvider(provider) ? provider : null;
    if (this.current === null) return { site: "", secret: "" };
    return this.typed.get(this.current) ?? { site: this.stored[this.current] ?? "", secret: "" };
  }

  /** The settings to send, by name, and the providers whose stored key a save would remove. */
  public changes(fields: CaptchaKeyFields): { patch: Record<string, string>; removed: KeyedCaptchaProvider[] } {
    this.keep(fields);
    const patch: Record<string, string> = {};
    const removed: KeyedCaptchaProvider[] = [];
    for (const [provider, { site, secret }] of this.typed) {
      const before = this.stored[provider] ?? "";
      if (site !== before) {
        patch[`captcha_site_key_${provider}`] = site;
        if (site === "") removed.push(provider);
      }
      if (secret !== "") patch[`captcha_secret_key_${provider}`] = secret;
    }
    return { patch, removed };
  }

  /** The server has the keys now: forget what was typed. */
  public saved(stored: Partial<Record<KeyedCaptchaProvider, string>>): void {
    this.stored = { ...this.stored, ...stored };
    this.typed.clear();
    this.current = null;
  }

  private keep(fields: CaptchaKeyFields): void {
    if (this.current !== null) this.typed.set(this.current, { site: fields.site.trim(), secret: fields.secret });
  }
}

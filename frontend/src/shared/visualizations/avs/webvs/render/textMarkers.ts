/**
 * The markers of AVS's Text ($(title), $(playpos), $(playlen), $(reg00) … $(reg99)) as r_text.cpp
 * fills them in. Pure: the tests run it with plain Node.
 */

/** What the markers read. */
export interface MarkerSource {
    /** The song as Winamp's window named it, "Artist - Title"; "" without one. */
    title: string;
    /** Seconds into the track and its length. */
    position: number;
    duration: number;
    /** A global register, reg00 … reg99, by its number. */
    register(index: number): number;
}

/** A time as "%d:%02d", and `digits` digits of the second after it, cut, not rounded. */
function time(seconds: number, digits: number): string {
    const ms = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds * 1000 + 1e-6)) : 0;
    const whole = Math.floor(ms / 1000);
    const text = `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
    return digits ? `${text}.${String(ms % 1000).padStart(3, "0").slice(0, digits)}` : text;
}

/** C's atoi. */
const atoi = (text: string): number => Number.parseInt(text, 10) || 0;

/** C's printf("%…f"), `format` the width and the precision ("4.1", "04.1", "1.0", ".2"). */
function float(value: number, format: string): string {
    const [, zero, width, , precision] = /^(0?)(\d*)(\.(\d*))?/.exec(format)!;
    const digits = precision === undefined ? 6 : Math.min(20, atoi(precision));
    return (Number.isFinite(value) ? value : 0).toFixed(digits).padStart(Math.min(64, atoi(width!)), zero ? "0" : " ");
}

/**
 * A word with its markers filled in; a marker AVS did not know, or one never closed, stays as it is
 * written. Everything between a known one and its bracket goes, as AVS skipped it.
 */
export function fillMarkers(word: string, source: MarkerSource): string {
    return word.replace(/\$\((?:(playpos|playlen)([^)]*)|(title)([^)]*)|reg(\d\d)([^)]*))\)/gi, (_, clock, clockRest, title, titleRest, register, registerRest) => {
        if (clock) {
            const digits = clockRest.startsWith(".") ? Math.max(0, Math.min(3, atoi(clockRest.slice(1)))) : 0;
            // Winamp gave the length in whole seconds.
            return clock.toLowerCase() === "playpos" ? time(source.position, digits) : time(Math.floor(source.duration), digits);
        }
        if (title) {
            // ":n" kept the song's number in Winamp's playlist, which there is none of here.
            const most = titleRest.startsWith(":") ? atoi(titleRest.slice(1).replace(/^n/i, "")) : 0;
            return most > 0 ? source.title.slice(0, most) : source.title;
        }
        const format = registerRest.startsWith(":") ? /^[\d.]{0,16}/.exec(registerRest.slice(1))![0] : "";
        return float(source.register(atoi(register)), format);
    });
}

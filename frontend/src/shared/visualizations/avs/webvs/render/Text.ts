// @ts-nocheck — part of this project's webvs fork (MIT), not upstream.
/**
 * Render / Text, after Nullsoft's vis_avs r_text.cpp (BSD licence).
 *
 * The preset's text is a list of words (";" separated in AVS); one is shown at
 * a time and the next one comes every `normSpeed` frames, or on a beat for
 * `onBeatSpeed` frames. Blank frames between words, a random word, a random
 * place, an outline or a shadow as AVS offered them; the track's title and
 * times and the preset's registers where the text has markers for them
 * (textMarkers.ts). The word is drawn with the browser's canvas into a texture
 * and blended onto the frame where it has ink, as AVS did with GDI.
 */
import { avsFrame } from "../avsWindow";
import { cRand } from "../avsRandom";
import Component from "../Component";
import { parseColorNorm, WebGLVarType } from "../utils";
import ShaderProgram from "../webgl/ShaderProgram";
import { blendGlsl, simpleBlend } from "../avsSupport";
import { fillMarkers } from "./textMarkers";

const WEIGHTS = {
    DONTCARE: 400, THIN: 100, EXTRALIGHT: 200, LIGHT: 300, REGULAR: 400,
    MEDIUM: 500, SEMIBOLD: 600, BOLD: 700, EXTRABOLD: 800, BLACK: 900,
};

function css(hex): string {
    const [r, g, b] = parseColorNorm(hex || "#ffffff");
    return `rgb(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)})`;
}

export default class Text extends Component {
    public static componentName: string = "Text";
    public static componentTag: string = "render";

    private program: ShaderProgram;
    private canvas: HTMLCanvasElement;
    private context: CanvasRenderingContext2D;
    private texture: WebGLTexture;
    private words: string[];
    private word: number;
    private frames: number;
    private beatFrames: number;
    private oddEven: number;
    private place: { align: string; baseline: string; x: number; y: number };
    private drawn: string;

    public init() {
        const opts = this.opts;
        const text = Array.isArray(opts.text) ? opts.text : String(opts.text ?? "").split(";");
        this.words = text.map((word) => String(word ?? ""));
        if (this.words.length === 0) {
            this.words = [""];
        }
        this.word = 0;
        this.frames = 0;
        this.beatFrames = 0;
        this.oddEven = 0;
        this.place = this.fixedPlace();
        this.drawn = null;
        this.canvas = document.createElement("canvas");
        this.context = this.canvas.getContext("2d");
        const gl = this.main.getRctx().getGl();
        this.texture = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, this.texture);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        this.program = new ShaderProgram(this.main.getRctx(), {
            bindings: { uniforms: { text: { name: "u_text", valueType: WebGLVarType.TEXTURE2D } } },
            fragmentShader: `
                uniform sampler2D u_text;
                ${blendGlsl(simpleBlend(opts.blendMode))}
                void main() {
                    vec3 color = getSrcColor().rgb;
                    vec4 ink = texture2D(u_text, vec2(v_position.x, 1.0 - v_position.y));
                    setFragColor(vec4(mix(color, blendAvs(color, ink.rgb), ink.a), 1.0));
                }
            `,
            swapFrame: true,
        });
    }

    public draw() {
        const opts = this.opts;
        const beat = this.main.getAnalyser().isBeat();
        const onBeat = Boolean(opts.onBeat);
        const normSpeed = Math.max(1, Number(opts.normSpeed) || 1);
        const onBeatSpeed = Math.max(1, Number(opts.onBeatSpeed) || 1);
        const words = this.words;

        const advance = (!onBeat && this.frames >= normSpeed) || (onBeat && beat && !this.beatFrames);
        if (advance) {
            if (!(opts.insertBlanks && !(this.oddEven % 2))) {
                this.word = opts.randomWord ? cRand() % words.length : (this.word + 1) % words.length;
            }
            this.oddEven = (this.oddEven + 1) % 2;
        }
        if (onBeat && beat && !this.beatFrames) {
            this.beatFrames = onBeatSpeed;
        }
        const text = opts.insertBlanks && !this.oddEven ? "" : this.filled(words[this.word]);
        if ((!onBeat && this.frames >= normSpeed) || (onBeat && beat && this.beatFrames === onBeatSpeed)) {
            this.frames = 0;
            this.place = opts.randomPosition ? this.randomPlace(text) : this.fixedPlace();
        }
        if (!(onBeat && !this.beatFrames) && text) {
            this.render(text);
            this.program.run(this.parent.getTSM(), { text: this.texture });
        }
        if (!onBeat) {
            this.frames++;
        }
        if (onBeat && this.beatFrames) {
            this.beatFrames--;
        }
    }

    public destroy() {
        super.destroy();
        if (this.program) {
            this.program.destroy();
        }
        if (this.texture) {
            this.main.getRctx().getGl().deleteTexture(this.texture);
        }
    }

    private filled(word: string): string {
        if (!word.includes("$(")) {
            return word;
        }
        const track = this.main.getTrack();
        const playback = this.main.getPlayback();
        const registers = this.main.getRegisterBank();
        return fillMarkers(word, {
            duration: playback ? playback.duration : 0,
            position: playback ? playback.position : 0,
            register: (index) => Number(registers[`reg${String(index).padStart(2, "0")}`]) || 0,
            title: track ? [track.artist, track.title].filter(Boolean).join(" - ") : "",
        });
    }

    private font(): string {
        const opts = this.opts;
        const height = Math.abs(Number(opts.fontHeight) || 0) || 24;
        const size = Math.max(6, Math.round(height * avsFrame(this.main).scale));
        const weight = WEIGHTS[String(opts.weight || "").toUpperCase()] || 400;
        const family = String(opts.fontName || "").replace(/["\\]/g, "").trim() || "Arial";
        return `${opts.italic ? "italic " : ""}${weight} ${size}px "${family}", sans-serif`;
    }

    private fixedPlace() {
        const opts = this.opts;
        const align = { LEFT: "left", CENTER: "center", RIGHT: "right" }[String(opts.horizontalAlign || "").toUpperCase()] || "center";
        const baseline = { TOP: "top", CENTER: "middle", BOTTOM: "bottom" }[String(opts.verticalAlign || "").toUpperCase()] || "middle";
        return { align, baseline, x: Number(opts.shiftX) || 0, y: Number(opts.shiftY) || 0 };
    }

    /** AVS: left/top aligned at a random percentage that keeps the word on screen. */
    private randomPlace(text: string) {
        const gl = this.main.getRctx().getGl();
        const width = gl.drawingBufferWidth;
        const height = gl.drawingBufferHeight;
        this.context.font = this.font();
        const metrics = this.context.measureText(text || " ");
        const textHeight = (metrics.actualBoundingBoxAscent || 0) + (metrics.actualBoundingBoxDescent || 0);
        const room = (used, total) => Math.max(1, Math.floor(((total - used) / total) * 100));
        return {
            align: "left",
            baseline: "top",
            x: metrics.width < width ? cRand() % room(metrics.width, width) : 0,
            y: textHeight < height ? cRand() % room(textHeight, height) : 0,
        };
    }

    private render(text: string) {
        const gl = this.main.getRctx().getGl();
        const width = gl.drawingBufferWidth;
        const height = gl.drawingBufferHeight;
        const key = `${text}|${width}x${height}|${this.place.align}|${this.place.baseline}|${this.place.x}|${this.place.y}`;
        if (key === this.drawn) {
            return;
        }
        this.drawn = key;
        const canvas = this.canvas;
        if (canvas.width !== width || canvas.height !== height) {
            canvas.width = width;
            canvas.height = height;
        }
        const context = this.context;
        const opts = this.opts;
        context.clearRect(0, 0, width, height);
        context.font = this.font();
        context.textAlign = this.place.align;
        context.textBaseline = this.place.baseline;
        // The shift is a signed percentage of the window, cut to whole pixels as r_text.cpp does.
        const x = (this.place.align === "left" ? 0 : this.place.align === "right" ? width : width / 2) + Math.trunc((this.place.x * width) / 100);
        const y = (this.place.baseline === "top" ? 0 : this.place.baseline === "bottom" ? height : height / 2) + Math.trunc((this.place.y * height) / 100);
        const { scale } = avsFrame(this.main);
        const edge = Math.max(1, Math.round((Number(opts.outlineShadowSize) || 1) * scale));
        // Underline and strikeout go with every copy of the word, as GDI's fonts carried them.
        const metrics = opts.underline || opts.strikeOut ? context.measureText(text) : null;
        const thick = Math.max(1, Math.round((Math.abs(Number(opts.fontHeight) || 0) || 24) * scale / 14));
        const write = (px: number, py: number) => {
            context.fillText(text, px, py);
            if (!metrics) {
                return;
            }
            const left = px - (metrics.actualBoundingBoxLeft || 0);
            const base = py - (metrics.alphabeticBaseline || 0);
            const length = (metrics.actualBoundingBoxLeft || 0) + (metrics.actualBoundingBoxRight || metrics.width);
            if (opts.underline) {
                context.fillRect(left, base + thick, length, thick);
            }
            if (opts.strikeOut) {
                context.fillRect(left, base - thick * 4, length, thick);
            }
        };
        if (opts.outline) {
            context.fillStyle = css(opts.outlineColor);
            for (const [dx, dy] of [[-1, -1], [0, -1], [1, -1], [1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0]]) {
                write(x + dx * edge, y + dy * edge);
            }
        } else if (opts.shadow) {
            context.fillStyle = css(opts.outlineColor);
            write(x + edge, y + edge);
        }
        context.fillStyle = css(opts.color);
        write(x, y);
        gl.bindTexture(gl.TEXTURE_2D, this.texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, canvas);
    }
}

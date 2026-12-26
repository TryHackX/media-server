// @ts-nocheck — vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import { logShaderError } from "../utils";
import Buffer from "./Buffer";

/** Fork: a linked program, where its variables are, and how many effects draw with it now. */
export interface ILinkedProgram {
    locations: {[key: string]: number | WebGLUniformLocation};
    program: WebGLProgram;
    users: number;
}

/** Programs kept for the presets to come; 253 presets in a row needed 353 of them. */
const KEPT_PROGRAMS = 512;

/**
 * Rendering Context wraps WebGLRenderingContext and
 * a cache for shared Buffers.
 */
export default class RenderingContext {
    private buffers: {[name: string]: Buffer} = {};
    private programs: Map<string, ILinkedProgram> = new Map();
    private spares: {[type: number]: WebGLTexture[]} = {};
    /**
     * Creates a new RenderingContext
     * @param gl the WebGLRenderingContext to be used
     */
    constructor(private gl: WebGLRenderingContext) {}

    /**
     * Returns the WebGLRenderingContext
     */
    public getGl(): WebGLRenderingContext {
        return this.gl;
    }

    /**
     * Caches given buffer in this context
     * @param name cache key for the buffer
     * @param buffer the buffer to be cached
     */
    public cacheBuffer(name: string, buffer: Buffer) {
        this.buffers[name] = buffer;
    }

    /**
     * Returns a buffer that was previously cached with a
     * [[RenderingContext.cacheBuffer]] call
     * @param name cache key
     */
    public getBuffer(name: string): Buffer {
        return this.buffers[name];
    }

    /**
     * Fork: the program of these two shaders, linked once for every effect that has the same ones, in
     * this preset and in those that follow: of the programs presets build, 93 in 100 are repeats.
     * Whoever takes it gives it back with [[RenderingContext.releaseProgram]].
     */
    public takeProgram(vertexSrc: string, fragmentSrc: string): ILinkedProgram {
        const key = vertexSrc + "\0" + fragmentSrc;
        const linked = this.programs.get(key) || { locations: {}, program: this.linkProgram(vertexSrc, fragmentSrc), users: 0 };
        linked.users++;
        // Last in the map: the first to go is the one unused for the longest.
        this.programs.delete(key);
        this.programs.set(key, linked);
        for (const [other, { program, users }] of this.programs) {
            if (this.programs.size <= KEPT_PROGRAMS) {
                break;
            }
            if (!users) {
                this.gl.deleteProgram(program);
                this.programs.delete(other);
            }
        }
        return linked;
    }

    public releaseProgram(linked: ILinkedProgram) {
        linked.users--;
    }

    /**
     * Fork: a texture of the frame's size.
     * @param type the type of its values, e.g. UNSIGNED_BYTE
     */
    public frameTexture(type: number): WebGLTexture {
        const gl = this.gl;
        const texture = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.drawingBufferWidth, gl.drawingBufferHeight, 0, gl.RGBA, type, null);
        return texture;
    }

    /** Fork: a frame texture for a while; whoever takes it gives it back. What is on it is anybody's. */
    public takeSpare(type: number): WebGLTexture {
        return (this.spares[type] || []).pop() || this.frameTexture(type);
    }

    public giveSpare(type: number, texture: WebGLTexture) {
        (this.spares[type] = this.spares[type] || []).push(texture);
    }

    /** Fork: the frame has another size. */
    public dropSpares() {
        for (const textures of Object.values(this.spares)) {
            for (const texture of textures) {
                this.gl.deleteTexture(texture);
            }
        }
        this.spares = {};
    }

    private linkProgram(vertexSrc: string, fragmentSrc: string): WebGLProgram {
        const gl = this.gl;
        const shaders = [this.compileShader(vertexSrc, gl.VERTEX_SHADER), this.compileShader(fragmentSrc, gl.FRAGMENT_SHADER)];
        const program = gl.createProgram();
        for (const shader of shaders) {
            gl.attachShader(program, shader);
        }
        gl.linkProgram(program);
        const failed = !gl.getProgramParameter(program, gl.LINK_STATUS);
        const reason = failed && gl.getProgramInfoLog(program);
        for (const shader of shaders) {
            gl.deleteShader(shader);
        }
        if (failed) {
            gl.deleteProgram(program);
            throw new Error("Program link Error: " + reason);
        }
        return program;
    }

    private compileShader(shaderSrc: string, type: number): WebGLShader {
        const gl = this.gl;
        const shader = gl.createShader(type);
        gl.shaderSource(shader, shaderSrc);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
            const reason = gl.getShaderInfoLog(shader);
            logShaderError(shaderSrc, reason);
            gl.deleteShader(shader);
            throw new Error("Shader compilation Error: " + reason);
        }
        return shader;
    }

    public destroy() {
        for (const { program } of this.programs.values()) {
            this.gl.deleteProgram(program);
        }
        this.programs.clear();
        this.dropSpares();
        for (const bufName in this.buffers) {
            if (!this.buffers.hasOwnProperty(bufName)) {
                continue;
            }
            this.buffers[bufName].destroy();
        }
    }
}

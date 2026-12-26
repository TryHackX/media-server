// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import AnalyserAdapter from "./analyser/AnalyserAdapter";
import ComponentRegistry from "./ComponentRegistry";
import Model from "./Model";
import type { MirrorStatics } from "./trans/mirrorFade";
import ResourceManager from "./ResourceManager";
import CopyProgram from "./webgl/CopyProgram";
import RenderingContext from "./webgl/RenderingContext";
import TextureSetManager from "./webgl/TextureSetManager";

/**
 * Interface for [[Main]] like objects. This is
 * used by Components to refer to main, avoiding circular references
 */
export default interface IMain extends Model {
    /** Fork: render pixels for one of AVS's window (avsWindow.ts). */
    avsScale: number;
    /** Fork: what Set Render Mode said, until its list or the frame ends; null is AVS's default. */
    avsRenderMode: { blend: string; lineSize: number; adjust: number } | null;
    /** Fork: the buffers this preset has saved; AVS reads any other as missing. */
    avsWrittenBuffers: Set<string>;
    /** Fork: the next effect works on the processor's frame too (cpuFrameRun.ts). */
    avsCpuRunNext: boolean;
    /** Fork: the fade the preset's Mirrors share, as r_mirror.cpp's statics. */
    avsMirrorStatics: MirrorStatics | null;
    /** Fork: the frame's time where the player gives one, else the clock counts. */
    avsFrameTime?: number;
    /** Fork: the wait before the next frame a Framerate Limiter asked for, in ms. */
    avsFrameInterval: number;
    /** Fork: the picture the last preset left, for the first frame of this one; dropCarried() lets it go. */
    avsCarried: WebGLTexture | null;
    dropCarried(): void;
    /** Fork: where the track stands and how long it is, and what it is called; null outside the player. */
    getPlayback(): { position: number; duration: number } | null;
    getTrack(): { title: string; artist: string } | null;
    /**
     * Returns the rendering context for webgl rendering
     */
    getRctx(): RenderingContext;
    /**
     * Returns the Resource Manager that manages media resources
     */
    getRsrcMan(): ResourceManager;
    /**
     * Returns A shader program that can be used to copy frames
     */
    getCopier(): CopyProgram;
    /**
     * Returns the analyser instance that's used to get music data
     * for the visualization
     */
    getAnalyser(): AnalyserAdapter;
    /**
     * Returns a registry of [[Component]] classes that will be used
     * to create preset effects
     */
    getComponentRegistry(): ComponentRegistry;
    /**
     * Returns a TextureSetManager for global temporary textures, that can
     * be shared between components.
     */
    getTempTSM(): TextureSetManager;
    /**
     * Returns register bank, a map of shared register values available
     * in EEL code in components.
     */
    getRegisterBank(): {[key: string]: number};
    /**
     * Returns the timestamp at which this instance was constructed
     */
    getBootTime(): number;
}

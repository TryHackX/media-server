// @ts-nocheck — vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import clone from "lodash-es/clone";
import extend from "lodash-es/extend";
import isArray from "lodash-es/isArray";
import pickBy from "lodash-es/pickBy";
import { FILE_LIMIT_MS } from "../../fetching";
import Model from "./Model";

/**
 * Defines a resource pack. Resource Packs
 * can be added to resource manager.
 */
export interface IPack {
    /**
     * Name of the Resource Pack
     */
    name: string;
    /**
     * Fork: where each file of the pack is, by its name.
     */
    uris: {[fileName: string]: string};
}

/**
 * ResourceManager manages async loading and caching of resources.
 *
 * ResourceManager Basically, it maintains a map of fileNames to URI for
 * the resource. When a request for resource fileName is received, the uri is looked up
 * and the file is either async loaded or served from cache. This also manages
 * a ready state with callbacks that tells when one or more resources are being loaded and
 * when all resources are ready.
 */
export default class ResourceManager extends Model {
    public ready: boolean = true;
    private packs: IPack[];
    private uris: {[key: string]: string} = {};
    private images: {[key: string]: HTMLImageElement} = {};
    /** Fork: the images on their way, each fetched once, with everyone who asked for it. */
    private waitImages = new Map<string, { image: HTMLImageElement; asked: ((image: HTMLImageElement) => void)[] }>();

    constructor(packs: IPack | IPack[]) {
        super();
        if (packs) {
            if (!isArray(packs)) {
                packs = [packs];
            }
            this.packs = packs;
        } else {
            this.packs = [];
        }
        this.clear();
    }

    /**
     * Register a filename and a URI in the resource manager.
     *
     * @param fileName name of the file or map of filename: uri.
     * @param uri uri when string fileName is specified
     */
    public registerUri(fileName: string | any, uri?: string) {
        if (typeof fileName === "string" && typeof uri === "string") {
            this.uris[fileName] = uri;
        } else {
            const inputUris = fileName;
            extend(this.uris, inputUris);
        }
    }

    /**
     * Returns the attributes for this ResourceManager
     *
     * @param key the name of the attribute. Only `"uris"` is acceptable.
     */
    public get(key: string) {
        if (key === "uris") {
            return this.uris;
        }
    }

    /**
     * Returns JSON representation of the resource manager
     */
    public toJSON() {
        return {
            uris: clone(this.uris),
        };
    }

    /**
     * Clears state, uri mappings and caches. Browser caches still apply.
     *
     * @param keys the keys which should be cleared. Default clears everything.
     */
    public clear(keys: string[] = null) {
        for (const { image } of this.waitImages.values()) {
            image.onload = null;
            image.onerror = null;
        }
        this.waitImages.clear();
        if (keys) {
            const pickPredicate = (val, key) => keys.indexOf(key) === -1;
            this.uris = pickBy(this.uris, pickPredicate);
            this.images = pickBy(this.images, pickPredicate);
        } else {
            this.uris = {};
            this.images = {};
        }
        this.ready = true;
    }

    /** Fork: whether a bitmap of this name is known (getImage stands a sprite in otherwise). */
    public hasImage(fileName: string): boolean {
        return Boolean(this._getUri(fileName));
    }

    /**
     * Loads an Image resource.
     *
     * @param fileName fileName of the image to be returned
     * @param success handler that'll be called with it, at once when it is here already
     * @param keep Fork: false for one that goes to the graphics card and is not needed again; the
     *             browser still has the file
     */
    public getImage(fileName: string, success: (image: HTMLImageElement) => void, keep: boolean = true): void {
        if (Object.hasOwn(this.images, fileName)) {
            success(this.images[fileName]);
            return;
        }
        const coming = this.waitImages.get(fileName);
        if (coming) {
            coming.asked.push(success);
            return;
        }

        // Fork: pack bitmaps are not shipped with the presets; a built-in sprite stands in.
        const uri = this._getUri(fileName) || this._getUri("avsres_texer_circle_heavyblur_21x21.bmp");
        if (!uri) {
            throw new Error("Unknown image file " + fileName);
        }
        const image = new Image();
        if (uri.indexOf("data:") !== 0) {
            // add cross origin attribute for
            // remote images
            image.crossOrigin = "anonymous";
        }
        const asked = [success];
        const end = (loaded: boolean) => {
            // Fork: the image stays cached for later presets, its handlers must not: they hold the
            // components that asked (Texer II …), and with them that whole preset, for the page's life.
            image.onload = null;
            image.onerror = null;
            if (loaded) {
                if (keep) {
                    this.images[fileName] = image;
                }
                for (const each of asked) {
                    try {
                        each(image);
                    } catch (error) {
                        // tslint:disable-next-line:no-console
                        console.warn("AVS: a bitmap could not be used", fileName, error);
                    }
                }
            }
            this.waitImages.delete(fileName);
            if (!this.waitImages.size) {
                this.ready = true;
                this.emit("ready");
            }
        };
        image.onload = () => end(true);
        // Fork: a bitmap that fails to load (404, network) is left out and the
        // frame goes on without it. Before, the loader waited for it for ever,
        // and the whole visualizer stood still on a black frame.
        image.onerror = () => end(false);
        this.waitImages.set(fileName, { image, asked });
        if (this.waitImages.size === 1) {
            this.ready = false;
            this.emit("wait");
        }
        image.src = uri;
        // Fork: a connection that hangs counts as a failure in the end.
        window.setTimeout(() => image.onerror?.(null), FILE_LIMIT_MS);
    }

    protected setAttribute(key: string, value: any, options: any) {
        if (key === "uris") {
            this.uris = value;
            return true;
        }
        return false;
    }

    private _getUri(fileName: string): string {
        if (Object.hasOwn(this.uris, fileName)) {
            return this.uris[fileName];
        }
        // Fork: AVS opened its bitmaps on Windows, where file names ignore case
        // ("raz_sonic_01.BMP" finds Raz_sonic_01.bmp).
        const wanted = String(fileName || "").toLowerCase();
        for (let i = this.packs.length - 1; i >= 0; i--) {
            const uris = this.packs[i].uris;
            const match = Object.hasOwn(uris, fileName) ? fileName
                : Object.keys(uris).find((name) => name.toLowerCase() === wanted);
            if (match) {
                return uris[match];
            }
        }
    }
}

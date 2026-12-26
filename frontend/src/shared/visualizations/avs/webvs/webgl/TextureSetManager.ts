// @ts-nocheck — vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import isNumber from "lodash-es/isNumber";
import isString from "lodash-es/isString";
import isUndefined from "lodash-es/isUndefined";
import RenderingContext from "./RenderingContext";
import ShaderProgram from "./ShaderProgram";

interface ITextureNameMeta {
    refCount: number;
    index: number;
}

/**
 * TextureSetManager maintains a set of named/indexed textures and optionally, a
 * FrameBuffer for offscreen rendering.
 */
export default class TextureSetManager {
    private rctx: RenderingContext;
    private copier: ShaderProgram;
    private initTexCount: number;
    private hasFrameBuffer: boolean;
    private framebuffer: WebGLFramebuffer;
    private names: {[key: string]: ITextureNameMeta};
    private textures: (WebGLTexture | null)[];
    private freed: number[];
    private curTex: number;
    private oldTexture: WebGLTexture;
    private oldFrameBuffer: WebGLFramebuffer;
    private isRenderTarget: boolean;
    private textureType: number;
    private borrows: boolean;

    /**
     * Creates a new TextureSetManager
     * @param rctx the rendering context in which the textures and buffers will be created
     * @param copier an instance of a copier program
     * @param hasFrameBuffer if true, then a FrameBuffer is also created
     * @param texCount initial number of textures
     * @param textureType Fork: the textures' type, UNSIGNED_BYTE unless a preset asks for
     *                    a half-float frame (mscopes/gl.ts frameTextureType)
     * @param borrows Fork: the second of its two textures is there only while the set is the render
     *                target, from those the context lends: a preset with 187 effect lists needs one
     *                more than its lists are deep, not 187 more
     */
    constructor(rctx: RenderingContext, copier: ShaderProgram, hasFrameBuffer: boolean = false, texCount: number = 2,
                textureType?: number, borrows: boolean = false) {
        this.rctx = rctx;
        this.copier = copier;
        this.initTexCount = texCount;
        this.hasFrameBuffer = hasFrameBuffer;
        this.textureType = textureType || rctx.getGl().UNSIGNED_BYTE;
        this.borrows = borrows;
        this.init();
    }

    /** Fork: the type of this set's textures. */
    public getTextureType(): number {
        return this.textureType;
    }

    /**
     * Adds the texture
     * @param name name of the texture
     */
    public addTexture(name?: string): number {
        if (name && name in this.names) {
            this.names[name].refCount++;
            return this.names[name].index;
        }
        const texture = this.rctx.frameTexture(this.textureType);
        const index = this.freed.length ? this.freed.pop() : this.textures.length;
        this.textures[index] = texture;
        if (name) {
            this.names[name] = { index, refCount: 1 };
        }
        return index;
    }

    /**
     * Fork: lets a named texture go. Its place in the set stays, for the next one: the others are
     * known by their numbers too.
     * @param name name of the texture
     */
    public freeTexture(name: string) {
        const meta = this.names[name];
        if (meta) {
            this.rctx.getGl().deleteTexture(this.textures[meta.index]);
            this.textures[meta.index] = null;
            this.freed.push(meta.index);
            delete this.names[name];
        }
    }

    /**
     * Sets the current texture as the frame buffer attachment. If `hasFrameBuffer` is true
     * then the FrameBuffer manager is bound and the texture is set as the frame buffer attachment.
     * @param texName name of the texture to set as target. If undefined then we cycle
     *                through to next texture
     */
    public setAsRenderTarget(texName?: string) {
        const gl = this.rctx.getGl();
        const curFrameBuffer = gl.getParameter(gl.FRAMEBUFFER_BINDING) as WebGLFramebuffer;
        if (!this.hasFrameBuffer) {
            if (!curFrameBuffer) {
                throw new Error("Cannot set texture when current rendertarget is the default FrameBuffer");
            }
            this.oldTexture = gl.getFramebufferAttachmentParameter(
                                  gl.FRAMEBUFFER,
                                  gl.COLOR_ATTACHMENT0,
                                  gl.FRAMEBUFFER_ATTACHMENT_OBJECT_NAME);
        } else {
            this.oldFrameBuffer = curFrameBuffer;
            gl.bindFramebuffer(gl.FRAMEBUFFER, this.framebuffer);
        }
        this.isRenderTarget = true;
        if (this.borrows) {
            this.textures[1 - this.curTex] = this.rctx.takeSpare(this.textureType);
        }
        if (!isUndefined(texName)) {
            this.switchTexture(texName);
        } else {
            const texture = this.textures[this.curTex];
            gl.framebufferTexture2D(gl.FRAMEBUFFER,
                                    gl.COLOR_ATTACHMENT0,
                                    gl.TEXTURE_2D,
                                    texture, 0);
        }
    }

    /**
     * Restores the texture attachment or framebuffer that was set
     * with a previous call to [[TextureSetManager.setAsRenderTarget]]
     */
    public unsetAsRenderTarget() {
        const gl = this.rctx.getGl();
        if (!this.hasFrameBuffer) {
            gl.framebufferTexture2D(gl.FRAMEBUFFER,
                                    gl.COLOR_ATTACHMENT0,
                                    gl.TEXTURE_2D,
                                    this.oldTexture, 0);
            this.oldTexture = null;
        } else {
            gl.bindFramebuffer(gl.FRAMEBUFFER, this.oldFrameBuffer);
            this.oldFrameBuffer = null;
        }
        this.isRenderTarget = false;
        if (this.borrows) {
            this.rctx.giveSpare(this.textureType, this.textures[1 - this.curTex]);
            this.textures[1 - this.curTex] = null;
        }
    }

    /**
     * Returns the current texture.
     *
     * TextureSetManager has this notion of current texture
     * that it can cycle through the set of all textures.
     */
    public getCurrentTexture(): WebGLTexture {
        return this.textures[this.curTex];
    }

    /**
     * Returns the texture at given index or with given nam,e
     * @param nameorIndex name of index of the texture to be returned
     */
    public getTexture(nameOrIndex: string | number): WebGLTexture {
        const index = this.findIndex(nameOrIndex);
        return this.textures[index];
    }

    /**
     * Fork: hands the current texture over to the caller, who deletes it (Main keeps the root's
     * last frame for the next preset, Main.loadPreset). The set is about to be destroyed: its
     * slot is left empty, so destroy() does not delete the texture.
     */
    public detachCurrentTexture(): WebGLTexture {
        const texture = this.textures[this.curTex];
        this.textures[this.curTex] = null;
        return texture;
    }

    /**
     * Copies previous texture into current texture.
     */
    public copyOver() {
        const texCount = this.textures.length;
        const prevTexture = this.textures[(texCount + this.curTex - 1) % texCount];
        this.copier.run(null, {srcTexture: prevTexture});
    }

    /**
     * Sets the current texture and sets it as the current frame buffer attachment
     * @param nameOrIndex name or index of the texture. If undefined then we cycle through
     *                    to next texture
     */
    public switchTexture(nameOrIndex: string | number = (this.curTex + 1) % this.textures.length) {
        if (!this.isRenderTarget) {
            throw new Error("Cannot switch texture when not set as rendertarget");
        }
        const gl = this.rctx.getGl();
        this.curTex = this.findIndex(nameOrIndex);
        const texture = this.textures[this.curTex];
        gl.framebufferTexture2D(gl.FRAMEBUFFER,
                                gl.COLOR_ATTACHMENT0,
                                gl.TEXTURE_2D, texture, 0);
    }

    /**
     * Resizes all textures
     */
    public resize() {
        // TODO: investigate chrome warning: INVALID_OPERATION: no texture
        const gl = this.rctx.getGl();
        for (const texture of this.textures) {
            if (!texture) {
                continue;
            }
            gl.bindTexture(gl.TEXTURE_2D, texture);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.drawingBufferWidth,
                          gl.drawingBufferHeight, 0, gl.RGBA, this.textureType, null);
        }
    }

    /**
     * Destroys all texture and framebuffer
     */
    public destroy() {
        const gl = this.rctx.getGl();
        for (const texture of this.textures) {
            gl.deleteTexture(texture);
        }
        if (this.hasFrameBuffer) {
            gl.deleteFramebuffer(this.framebuffer);
        }
    }

    private init() {
        const gl = this.rctx.getGl();

        if (this.hasFrameBuffer) {
            this.framebuffer = gl.createFramebuffer();
        }

        this.names = {};
        this.textures = [];
        this.freed = [];
        for (let i = 0; i < this.initTexCount; i++) {
            if (this.borrows && i) {
                this.textures.push(null);
            } else {
                this.addTexture();
            }
        }
        this.curTex = 0;
        this.isRenderTarget = false;
    }

    private findIndex(arg: string | number): number {
        let index;
        if (isString(arg) && arg in this.names) {
            index = this.names[arg].index;
        } else if (isNumber(arg) && arg >= 0 && arg < this.textures.length) {
            index = arg;
        } else {
            // Fork: no console.log of every texture first. The kept buffers (avsSupport.ts) and
            // Buffer Save ask for a name to learn it is not there yet, a normal step, not an error.
            throw new Error("Unknown texture '" + arg + "'");
        }
        return index;
    }
}

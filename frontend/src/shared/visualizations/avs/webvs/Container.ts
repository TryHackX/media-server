// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import { apeComponentType } from "./ape/apeHost";
import { fromConverter } from "./converterCompat";
import Component, { IContainer } from "./Component";
import IMain from "./IMain";
import TextureSetManager from "./webgl/TextureSetManager";

/**
 * A Base class for all Components that have a sub component.
 *
 * Manages, cloning and component tree operations.
 */
export default abstract class Container extends Component implements IContainer {
    protected components: Component[];
    private tsm: TextureSetManager;

    /**
     * See [[Component.constructor]]
     */
    constructor(main: IMain, parent: IContainer, opts: any) {
        super(main, parent, opts);
        delete this.opts.components;
    }

    /**
     * Returns the TextSetManager for this component.
     *
     * A container inherits TextureSetManager from it's own parent
     * unless explicitly overridden by Subclass
     */
    public getTSM(): TextureSetManager {
        return this.tsm;
    }

    /**
     * Initializes Container. Please override to implement component specific initialization
     *
     * Container init basically instantiates all subcomponents from the `components` option.
     * It also initializes the TextureSetManager to the parent's.
     */
    public init() {
        const components = [];
        try {
            for (const opts of this.opts.components || []) {
                // Fork: a vendor port of an APE replaces the engine's stand-in for it (apeHost.ts).
                const componentClass = this.main.getComponentRegistry().getComponentClass(apeComponentType(opts));
                if (!componentClass) {
                    // tslint:disable-next-line:no-console
                    console.warn(`Unknown ComponentClass: ${opts.type}. Skipping.`);
                    continue;
                }
                components.push(new componentClass(this.main, this, fromConverter(opts)));
            }
        } catch (error) {
            // Fork: one that cannot be built takes those before it along, with their textures.
            for (const component of components) {
                component.destroy();
            }
            throw error;
        }
        this.components = components;
        this.tsm = this.parent && this.parent.getTSM();
    }

    /**
     * Destroy all subcomponents and itself.
     */
    public destroy() {
        super.destroy();
        for (const component of this.components) {
            component.destroy();
        }
    }

    /**
     * sets the frambuffer manager for this container
     * @param tsm the frambuffermanager
     */
    protected setTSM(tsm: TextureSetManager) {
        this.tsm = tsm;
    }
}

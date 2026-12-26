// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import defaults from "lodash-es/defaults";
import isUndefined from "lodash-es/isUndefined";
import omit from "lodash-es/omit";
import IMain from "./IMain";
import Model from "./Model";
import TextureSetManager from "./webgl/TextureSetManager";

/**
 * Component Class Constructor interface. This declares static member
 * and constructor signature for a Component class constructor
 */
export interface IComponentConstructor {
    /**
     * Component class constructor
     */
    new(main: IMain, parent: IContainer, opts: any): Component;

    /**
     * Returns the name of the component
     */
    getComponentName(): string;

    /**
     * Returns a string tag that categorizes the component. e.g. trans, render
     */
    getComponentTag(): string;
}

/**
 * Conainer interface. This declares members for
 * Container Components. see [[Container]] for more details.
 */
export interface IContainer extends Component {
    getTSM(): TextureSetManager;
}

/**
 * Base class for all Components.
 *
 * Webvs renders visualizations by layering different Components or effects
 * one after the other. Each Component type will have a different rendering
 * behaviour which can be configured through the component options. Some
 * components may have sub components, in which case the rendering of all
 * the subcomponents is modified/controlled in some manner by the parent.
 * eg. [[EffectList]], which renders a set of components into a separate
 * buffer which is then blended back into the main render.
 */
export default abstract class Component extends Model {
    /**
     * Returns the name of the component
     */
    public static getComponentName(): string {
        return this.componentName;
    }

    /**
     * Returns a string tag that categorizes the component. e.g. trans, render
     */
    public static getComponentTag(): string {
        return this.componentTag;
    }

    /**
     * Name of the component.
     */
    protected static componentName: string = "Component";

    /**
     * A string tag that categorizes the component. e.g. trans, render
     */
    protected static componentTag: string = "";

    /**
     * Default options for this component
     */
    protected static defaultOptions: any = {};

    public ["constructor"]: typeof Component;

    /**
     * current options of the component
     */
    protected opts: any;
    /**
     * The main instance that manages this component
     */
    protected main: IMain;
    /**
     * The parent component that manages this component
     */
    protected parent: IContainer;

    private enabled: boolean;

    /**
     * Constructs new Component. Components are usually instantated by a [[Container]] component
     * or [[Main]] in the case of the root [[EffectList]].
     * @param main the main object that manages this component
     * @param parent the parent that manages this component
     * @param options the initial options for this component
     */
    constructor(main: IMain, parent: IContainer, options: any) {
        super();
        this.main = main;
        this.parent = parent;

        this.enabled = isUndefined(options.enabled) ? true : options.enabled;

        this.opts = omit(options, ["id", "enabled"]);

        const defaultOptions = this.constructor.defaultOptions;
        if (defaultOptions) {
            this.opts = defaults(this.opts, defaultOptions);
        }

        try {
            this.init();
        } catch (error) {
            // Fork: nobody will ever destroy what was never finished; it must not listen on.
            this.stopListening();
            throw error;
        }
    }

    /**
     * Initializes the component. Override this method to add initialization for the
     * component.
     */
    public abstract init();

    /**
     * Performs drawing operations. Override to implement drawing for this component.
     * Typically you'd make some WebGL operations to render to the framebuffer manager
     * of this components parent.
     */
    public abstract draw();

    /**
     * Returns whether this component is enabled or not
     */
    public isEnabled(): boolean {
        return this.enabled;
    }

    /**
     * Destroys and cleansup resources. Please override to
     * cleanup component specific resources.
     */
    public destroy() {
        this.stopListening();
    }
}

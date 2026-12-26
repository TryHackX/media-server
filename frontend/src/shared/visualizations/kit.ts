/** What the visualizer panel needs and the dock does not, fetched the first time the panel is opened: the visualizers there are, the engine that runs them, the search across their presets. */
export { VisualizerEngine } from "./engine";
export { canonicalVisualizerId } from "./internal-plugin";
export { PresetSearch } from "./preset-catalogs";
export { orderedVisualizerPlugins } from "./registry";
export { hideRudeNames } from "./rude-names";

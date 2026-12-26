// @ts-nocheck — vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
// Fork: the bitmaps, webvs's own and those of the preset packs, come from the build (scripts/avs-presets.mjs).
import { images, resources } from "virtual:avs-presets";

const builtinResourcePack = {
    name: "Builtin",
    uris: Object.fromEntries(images.map(([name, digest]) => [name, `${resources}${digest}/${encodeURIComponent(name)}`])),
};
export default builtinResourcePack;

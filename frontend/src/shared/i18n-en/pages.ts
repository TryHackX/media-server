import app from "./app";
import genres from "./genres";
import server from "./server";

/** What every page has, fetched before the first thing drawn; the panel and the visualizers bring their own (i18n.ts). */
export default { ...app, ...server, ...genres };

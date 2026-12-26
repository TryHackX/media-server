// @ts-nocheck — part of this project's webvs fork (MIT), not upstream.
/**
 * Builds Movement tables off the page (see Movement.ts): a 1280×720 table runs
 * the preset's code almost a million times, which would stop the picture for
 * most of a second. Jobs run in order; one cancelled before it begins never does.
 */
import { buildMovementTable, scatterPoints, tableTextureData } from "./movementTable";

const scope = self as any;

/** What compiled code asks the engine for; the table is built silent and still. */
function workerMain(w: number, h: number) {
    const silence = new Float32Array(576);
    return {
        getAnalyser: () => ({
            getSpectrum: () => silence,
            getWaveform: () => silence,
            isBeat: () => false,
        }),
        getBootTime: () => Date.now(),
        getRctx: () => ({ getGl: () => ({ drawingBufferHeight: h, drawingBufferWidth: w }) }),
        getRegisterBank: () => ({}),
    };
}

function build({ id, effect, w, h, options, points }) {
    try {
        const table = buildMovementTable(effect, w, h, options, workerMain(w, h));
        if (!table) {
            scope.postMessage({ endless: true, id });
            return;
        }
        const data = tableTextureData(table.entries, table.subpixel, w, h);
        const scatter = points ? scatterPoints(data, w, h) : null;
        scope.postMessage({ data, id, points: scatter, subpixel: table.subpixel },
            scatter ? [data.buffer, scatter.buffer] : [data.buffer]);
    } catch (error) {
        scope.postMessage({ error: String(error), id });
    }
}

/** The jobs not begun. Between two of them the messages that came meanwhile are read. */
let jobs = [];

function next() {
    const job = jobs.shift();
    if (job) {
        build(job);
        setTimeout(next, 0);
    }
}

scope.onmessage = (event) => {
    const message = event.data || {};
    if (message.cancel) {
        jobs = jobs.filter(({ id }) => id !== message.cancel);
        return;
    }
    jobs.push(message);
    if (jobs.length === 1) {
        setTimeout(next, 0);
    }
};

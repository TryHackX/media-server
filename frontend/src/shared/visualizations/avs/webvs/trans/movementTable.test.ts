import assert from "node:assert/strict";
import test from "node:test";

import { clock } from "../../../../../../scripts/test-fakes.mjs";

const { buildMovementTable } = await import("./movementTable.ts");
const switches = globalThis as { __avsEelWasm?: boolean; __avsEelWasmStats?: Record<string, number> };

const table = (code: string, rect: boolean, wasm: boolean): Int32Array => {
    switches.__avsEelWasm = wasm;
    const bank: Record<string, number> = { reg05: 3 };
    const main = { getAnalyser: () => ({}), getBootTime: () => 0, getRegisterBank: () => bank, getRctx: () => ({ getGl: () => ({ drawingBufferWidth: 64, drawingBufferHeight: 48 }) }) };
    try {
        return buildMovementTable(32767, 64, 48, { code, dialect: "ns-eel", rect, sh: 48, subpixel: true, sw: 64, wrap: false }, main)!.entries;
    } finally {
        delete switches.__avsEelWasm;
    }
};

test("a table comes out the same in WebAssembly, which it has from the second pixel on", () => {
    const codes: [string, boolean][] = [
        ["x=x*0.9+sin(y*3)*0.1; y=y*0.95", true],
        ["d=d*0.9; r=r+0.1*sin(d*6)", false],
        // What one pixel leaves the next one finds: from the very first.
        ["k=k+1; x=x+sin(k*0.01)*0.1; reg05=reg05+1; y=y+reg05*0.00001", true],
        ["t=if(equal(t,0),x,t); x=x-t*0.001; d=d*1.01", true]
    ];
    for (const [code, rect] of codes) {
        const closures = table(code, rect, false);
        switches.__avsEelWasmStats = {};
        assert.deepEqual(table(code, rect, true), closures, code);
        assert.equal(switches.__avsEelWasmStats.wasm, 1, `${code}: ran as WebAssembly`);
    }
});

test("of jobs cancelled before they begin the worker does none", async () => {
    const sent: { id: number }[] = [];
    const worker: { onmessage: ((event: object) => void) | null; postMessage(message: { id: number }): void } = {
        onmessage: null, postMessage: (message) => { sent.push(message); }
    };
    Object.assign(globalThis, { self: worker });
    await import("./movementWorker.ts");
    const options = { code: "x=x*0.9", dialect: "ns-eel", rect: true, sh: 48, subpixel: true, sw: 64, wrap: false };
    for (let id = 1; id <= 20; id++) {
        if (id > 1) worker.onmessage!({ data: { cancel: id - 1 } });
        worker.onmessage!({ data: { id, effect: 32767, w: 64, h: 48, options, points: false } });
    }
    await clock.pass(200, 10);
    assert.deepEqual(sent.map(({ id }) => id), [20]);
    worker.onmessage!({ data: { id: 21, effect: 32767, w: 64, h: 48, options, points: false } });
    worker.onmessage!({ data: { id: 22, effect: 32767, w: 64, h: 48, options, points: false } });
    await clock.pass(200, 10);
    assert.deepEqual(sent.map(({ id }) => id), [20, 21, 22]);
});

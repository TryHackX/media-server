import assert from "node:assert/strict";
import test from "node:test";

import "../../../../../../scripts/test-hooks.mjs";

const { default: compileExpr } = await import("./compileExpr.ts");

const main = () => ({
  getAnalyser: () => ({ getSpectrum: () => new Float32Array(576), getWaveform: () => new Float32Array(576), isBeat: () => false }),
  getBootTime: () => Date.now(),
  getRctx: () => ({ getGl: () => ({ drawingBufferHeight: 480, drawingBufferWidth: 640 }) }),
  getRegisterBank: () => ({})
});
type Instance = Record<string, unknown> & { setup(main: object): void; init(): void; perFrame(): void };
const compile = (code: object): Instance => {
  const instance = compileExpr(code, ["init", "onBeat", "perFrame"], [], []).codeInst as unknown as Instance;
  instance.setup(main());
  return instance;
};

/** Everything of its own a code instance has under a name preset code could write. */
function ownNames(): string[] {
  const names = new Set<string>();
  for (let object: object | null = compile({ perFrame: "x=1" }); object; object = Object.getPrototypeOf(object)) {
    for (const name of Object.getOwnPropertyNames(object)) if (/^[a-z_][a-z0-9_]*$/.test(name)) names.add(name);
  }
  // Those are AVS's own variables, or the code's.
  for (const name of ["w", "h", "cid", "x"]) names.delete(name);
  return [...names];
}

test("a preset may call its variables what the engine calls its own things", () => {
  const names = ownNames();
  for (const known of ["init", "setup", "analyser", "compiled", "constructor", "__proto__"]) assert.ok(names.includes(known), known);
  for (const dialect of ["ns-eel", "eel2"]) {
    for (const name of names) {
      // In ns-eel the name of a function was never a variable's.
      if (dialect === "ns-eel" && ["rand", "getosc", "gettime"].includes(name)) continue;
      const code = compile({ init: "", perFrame: `${name} = ${name} + 1; x = ${name}; y = y + getosc(0.5, 0.1, 0) + 1`, _dialect: dialect });
      code.init();
      for (let frame = 0; frame < 3; frame += 1) code.perFrame();
      assert.deepEqual([code.x, code.y], [3, 3], `${name}, ${dialect}`);
      code.setup(main());
    }
  }
});

test("code that waits for its init to be 0 starts", () => {
  const code = compile({ perFrame: "if(equal(init,0),exec2(assign(n,800),assign(init,1)),0)" });
  code.perFrame();
  assert.equal(code.n, 800);
});

test("a call to something AVS has no function for leaves out its section, not the preset", () => {
  for (const call of ["select(1,2,3)", "constructor(1)", "__proto__(1)", "toString(1)"]) {
    for (const dialect of ["ns-eel", "eel2"]) {
      const code = compile({ init: `x = ${call};`, perFrame: "y = y + 1;", _dialect: dialect });
      code.init();
      code.perFrame();
      assert.equal(code.y, 1, `${call}, ${dialect}`);
    }
  }
});

test("a mistake in one section of an effect leaves its other sections alone", () => {
  const code = compile({ onBeat: 'say "hi"', perFrame: "y = y + 1;", _dialect: "eel2" });
  code.perFrame();
  assert.deepEqual([code.y, (code.compiled as Record<string, boolean>).onBeat], [1, false]);
});

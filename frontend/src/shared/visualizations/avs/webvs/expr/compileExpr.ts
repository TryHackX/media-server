// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import {noop} from "../utils";
import * as Ast from "./Ast";
import CodeInstance from "./CodeInstance";
import { namesOf, nodes } from "./walk";
// Fork: the pegjs grammar is replaced by eel-wasm's parser, and per-frame code is
// compiled to closures instead of `new Function` (see ../../eel.ts).
import { compileProgram, EXTRA_FUNCTIONS, parse } from "../../eel";
// Fork: the same sections as WebAssembly once they first run, where it can mirror them exactly.
import { attachWasm } from "../../eel-wasm-backend";
import { bindAudioVariables } from "../mscopes/audioVars";

/** The code of an effect, ready to run: `sections` name the pieces it calls, those without code do nothing. */
export default function compileExpr(codeSrc: {[name: string]: unknown}, sections: string[]): CodeInstance {
    const codeStrings: {[name: string]: string} = {};
    for (const name in codeSrc) {
        // Fork: webvsc keeps bookkeeping such as `_hidden` beside the code sections.
        if (!codeSrc.hasOwnProperty(name) || name.startsWith("_")) {
            continue;
        }
        let source = codeSrc[name];
        if (Array.isArray(source)) {
            source = source.join("\n");
        }
        // Fork: webvsc keeps flags such as `enabled: true` among the code sections.
        if (typeof source === "boolean") {
            continue;
        }
        // Fork: white space as AVS has it. String.trim also takes a no-break space, which is the
        // byte 0xA0 to ns-eel: a section that begins with such a note (Tuggummi's " scope code ;")
        // lost it and failed on "scope code" (ns-eel-syntax.ts).
        // Fork: webvsc leaves some empty sections as null or numbers.
        const codeString = String(source ?? "").replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
        if (codeString.length === 0) {
            continue;
        }
        codeStrings[name] = codeString;
    }

    // 1) Parse the code
    // Fork: the dialect Main.loadPreset found for the preset (eel2-parser.ts presetEelDialect).
    const dialect = (codeSrc as {_dialect?: unknown})._dialect === "eel2" ? "eel2" : "ns-eel";
    // Fork: a preset's code (Main.loadPreset or Movement marked its dialect) compiles as in AVS,
    // a whole section or nothing; this project's own scripts (mscopes) keep what reads.
    const strict = typeof (codeSrc as {_dialect?: unknown})._dialect === "string";
    const codeAst = parseCode(codeStrings, dialect, strict);
    // 2) Generate code
    const codeInst = new CodeInstance([...namesOf(Object.values(codeAst)).registers]);
    for (const variable of namesOf(sections.map((name) => codeAst[name]).filter(Boolean)).variables) {
        codeInst[variable] = 0;
    }
    for (const name of sections) {
        codeInst[name] = codeAst[name] ? compileProgram(codeAst[name]) : noop;
    }
    // Fork: mscopes' extra audio variables (kick, level, …) for scripts that read them unassigned.
    bindAudioVariables(codeInst, codeAst);
    // Fork: the sections AVS compiled to code at all. NSEEL_code_compile gave no handle for an
    // empty section or a failed one, and effects such as Dynamic Shift test the handle.
    (codeInst as any).compiled = Object.fromEntries(sections.map((name) => {
        const ast = codeAst[name] as any;
        return [name, Boolean(ast && ast.statements && ast.statements.length > 0)];
    }));
    attachWasm(codeInst, codeAst, sections);
    return codeInst;
}

interface ICodeAst {[name: string]: Ast.Program; }

function parseCode(codeSrc: {[name: string]: string}, dialect: "ns-eel" | "eel2", strict: boolean): ICodeAst {
    const codeAst: ICodeAst = {}; // abstract syntax tree
    for (const name in codeSrc) {
        if (!codeSrc.hasOwnProperty(name)) {
            continue;
        }
        try {
            // Fork: EEL2's functions are callable from every section of the effect.
            const siblings = Object.keys(codeSrc).filter((other) => other !== name).map((other) => codeSrc[other]);
            const program = parse(codeSrc[name], { dialect, siblings, strict }) as Ast.Program;
            // Fork: a statement that does not compile — an unknown function (a preset's typo like
            // log13) or a wrong count of arguments — does not lose the preset. In a preset's code
            // the section is then no code, as AVS's compiler returned none for it
            // (NSEEL_code_compile); elsewhere only that statement is left out.
            if (strict && program.statements.some((statement) => statementProblem(statement))) {
                program.statements = [];
            } else {
                program.statements = program.statements.filter((statement) => !statementProblem(statement));
            }
            codeAst[name] = program;
        } catch (e) {
            throw new Error("Error parsing " + name + " (" + e.line + ":" + e.column + ")" + " : " + e);
        }
    }
    return codeAst;
}

type ArgLength = number | {min: number};
const funcArgLengths: {[funcName: string]: ArgLength} = {
    above: 2,
    abs: 1,
    acos: 1,
    asin: 1,
    atan: 1,
    atan2: 2,
    band: 2,
    below: 2,
    bnot: 1,
    bor: 2,
    ceil: 1,
    cos: 1,
    equal: 2,
    floor: 1,
    getosc: 3,
    gettime: 1,
    if: 3,
    invsqrt: 1,
    log: 1,
    max: 2,
    min: 2,
    pow: 2,
    rand: 1,
    sin: 1,
    sqr: 1,
    sqrt: 1,
    tan: 1,
};

Object.assign(funcArgLengths, EXTRA_FUNCTIONS);

/** Fork: what would make a call fail to compile (unknown function, wrong argument count), or null. */
function callProblem(ast: Ast.FuncCall): string | null {
    if (!Object.hasOwn(funcArgLengths, ast.funcName)) {
        return "Unknown function " + ast.funcName;
    }
    const requiredArgLength = funcArgLengths[ast.funcName];
    if (typeof requiredArgLength === "number") {
        if (ast.args.length !== requiredArgLength) {
            return ast.funcName + " accepts " + requiredArgLength + " arguments";
        }
    } else if (requiredArgLength.min) {
        if (ast.args.length < requiredArgLength.min) {
            return ast.funcName + " accepts atleast " + requiredArgLength.min + " arguments";
        }
    }
    return null;
}

/** Fork: the first call in a statement that would not compile, or null. */
function statementProblem(statement: Ast.Statement): string | null {
    for (const node of nodes(statement)) {
        const problem = node instanceof Ast.FuncCall && callProblem(node);
        if (problem) {
            return problem;
        }
    }
    return null;
}

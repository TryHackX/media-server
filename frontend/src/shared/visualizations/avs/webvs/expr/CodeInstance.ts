// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
import AnalyserAdapter from "../analyser/AnalyserAdapter";
import { avsFrame } from "../avsWindow";
import IMain from "../IMain";

/** The code of an effect and the values of its variables, which are its properties. */
export default class CodeInstance {
    [variable: string]: unknown;
    public w: number;
    public h: number;
    /** What the code itself reads (eel.ts). */
    public bootTime: number;
    public analyser: AnalyserAdapter;
    public registerBank: {[name: string]: number};
    public playback: () => { position: number; duration: number } | null;

    constructor(private registerUsages: string[]) {}

    // initializes this codeinstance
    public setup(main: IMain) {
        this.registerBank = main.getRegisterBank();
        this.bootTime = main.getBootTime();
        // Fork: read when the code asks, so a player attached later still counts.
        this.playback = () => main.getPlayback?.() ?? null;
        this.analyser = main.getAnalyser();
        this.updateDimVars(main);

        // clear all used registers
        for (const name of this.registerUsages) {
            this.registerBank[name] ??= 0;
        }
    }

    // Fork: the size of AVS's window (avsWindow.ts).
    public updateDimVars(main: IMain) {
        const { avsW, avsH } = avsFrame(main);
        this.w = avsW;
        this.h = avsH;
    }
}

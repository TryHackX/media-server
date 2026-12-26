/** C's (int) of a double as x86 converts it: towards zero; NaN and what is out of range give 0x80000000. */
export function cInt(value: number): number {
    return value > -2147483649 && value < 2147483648 ? Math.trunc(value) | 0 : -2147483648;
}

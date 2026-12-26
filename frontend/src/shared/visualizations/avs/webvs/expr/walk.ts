/** The code tree of EEL (Ast.ts), read node by node. */
import * as Ast from "./Ast";

type Node = Ast.Program | Ast.Statement;

/** Every node of these trees, each before what it holds, in the order they are written. */
export function* nodes(...trees: readonly (Node | undefined)[]): Generator<Node> {
    const waiting = [...trees].reverse();
    while (waiting.length) {
        const node = waiting.pop();
        if (!node) continue;
        yield node;
        if (node instanceof Ast.Program) waiting.push(...[...node.statements].reverse());
        else if (node instanceof Ast.Assignment) waiting.push(node.expr, node.lhs);
        else if (node instanceof Ast.BinaryExpr) waiting.push(node.rightOperand, node.leftOperand);
        else if (node instanceof Ast.UnaryExpr) waiting.push(node.operand);
        else if (node instanceof Ast.FuncCall) waiting.push(...[...node.args].reverse());
    }
}

/** The variables and registers these programs name, and the variables they write (by `=` or assign()). */
export function namesOf(programs: readonly Ast.Program[]): { variables: Set<string>; registers: Set<string>; assigned: Set<string> } {
    const names = { variables: new Set<string>(), registers: new Set<string>(), assigned: new Set<string>() };
    for (const node of nodes(...programs)) {
        if (node instanceof Ast.PrimaryExpr) {
            if (node.type === Ast.PrimaryExprType.ID) names.variables.add(node.value);
            else if (node.type === Ast.PrimaryExprType.REG) names.registers.add(node.value);
        } else if (node instanceof Ast.Assignment) {
            names.assigned.add(node.lhs.value);
        } else if (node instanceof Ast.FuncCall && node.funcName === "assign" && node.args[0] instanceof Ast.PrimaryExpr) {
            names.assigned.add(node.args[0].value);
        }
    }
    return names;
}

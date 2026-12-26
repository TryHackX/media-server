/**
 * Audio nodes that are lent and given back. Chrome never lets go of an analyser that was once
 * connected, nor of a script processor: each new one is about half a megabyte until the page is
 * loaded again, and a visualizer that changes by itself made a hundred an hour. So one given back
 * serves whoever comes next. Only the place that took a node may give it back.
 */
const spareAnalysers = new WeakMap<BaseAudioContext, AnalyserNode[]>();
const spareProcessors = new WeakMap<BaseAudioContext, ScriptProcessorNode[]>();

function keep<Node extends AudioNode>(spare: WeakMap<BaseAudioContext, Node[]>, node: Node): void {
  const nodes = spare.get(node.context) ?? [];
  if (!nodes.includes(node)) nodes.push(node);
  spare.set(node.context, nodes);
}

/** An analyser listening to `source` (to its `output`th channel, for a splitter), which remembers nothing of what it heard before. */
export function takeAnalyser(source: AudioNode, fftSize: number, smoothing: number, output = 0): AnalyserNode {
  const node = spareAnalysers.get(source.context)?.pop() ?? source.context.createAnalyser();
  // Another size is what empties an analyser's memory of the sound before.
  node.fftSize = 32;
  node.fftSize = fftSize;
  node.smoothingTimeConstant = smoothing;
  // The Web Audio defaults: the one before may have set its own.
  node.minDecibels = -100;
  node.maxDecibels = -30;
  source.connect(node, output);
  return node;
}

export function giveAnalyser(source: AudioNode, node: AnalyserNode): void {
  try {
    source.disconnect(node);
  } catch { /* already disconnected */ }
  node.disconnect();
  keep(spareAnalysers, node);
}

/** A processor that hears both channels in blocks of 1024 samples; the taker connects it. */
export function takeProcessor(context: BaseAudioContext): ScriptProcessorNode {
  return spareProcessors.get(context)?.pop() ?? context.createScriptProcessor(1024, 2, 1);
}

export function giveProcessor(node: ScriptProcessorNode): void {
  node.onaudioprocess = null;
  node.disconnect();
  keep(spareProcessors, node);
}

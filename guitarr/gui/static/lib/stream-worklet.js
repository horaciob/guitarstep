// Audio thread: hands the raw input (the guitar's channel, no effects) to the page in blocks,
// each with the index of its first sample and when it came in on the audio clock (`at`: later than the index says if
// the computer skipped some audio). Loaded by views/stream.js.
class StreamCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.channel = (options && options.processorOptions && options.processorOptions.channel) || 0;
    this.block = new Float32Array(2048);
    this.fill = 0;
    this.index = 0;                 // samples sent so far
  }

  process(inputs) {
    const ch = inputs[0] && (inputs[0][this.channel] || inputs[0][0]);
    if (!ch) return true;
    let i = 0;
    while (i < ch.length) {
      const n = Math.min(ch.length - i, this.block.length - this.fill);
      if (!this.fill) this.at = currentTime + i / sampleRate;
      this.block.set(ch.subarray(i, i + n), this.fill);
      this.fill += n;
      i += n;
      if (this.t0 === undefined) this.t0 = currentTime;   // when sample 0 came in, on the context's clock
      if (this.fill === this.block.length) {
        this.port.postMessage({ start: this.index, samples: this.block, t0: this.t0, at: this.at }, [this.block.buffer]);
        this.index += this.fill;
        this.block = new Float32Array(2048);
        this.fill = 0;
      }
    }
    return true;
  }
}

registerProcessor("stream-capture", StreamCapture);

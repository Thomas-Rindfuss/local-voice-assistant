// Runs in the browser's audio thread: gathers the microphone's sound into pieces of 512 samples.
registerProcessor("mic", class extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Int16Array(512); this.n = 0; }
  process([input]) {
    const x = input[0]; if (!x) return true;
    for (const v of x) {
      this.buf[this.n++] = Math.max(-1, Math.min(1, v)) * 32767;
      if (this.n === 512) { this.port.postMessage(this.buf.slice()); this.n = 0; }
    }
    return true;
  }
});

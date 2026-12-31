// Runs in the browser's audio thread: passes the microphone's sound on in pieces.
registerProcessor("mic", class extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(2048); this.n = 0; }
  process([input]) {
    if (!input[0]) return true;
    for (const v of input[0]) {
      this.buf[this.n++] = v;
      if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice()); this.n = 0; }
    }
    return true;
  }
});

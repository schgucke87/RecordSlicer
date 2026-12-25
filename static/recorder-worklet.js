class Tap extends AudioWorkletProcessor {
  constructor(o) { super(); this.ch = o.processorOptions.ch; this.size = 4096; this.buf = new Float32Array(this.size * this.ch); this.n = 0; this.on = false;
    this.port.onmessage = e => { if (e.data === 'stop') { this.port.postMessage({pcm: this.buf.slice(0, this.n * this.ch), rec: this.on, end: true}); this.on = false; this.n = 0; } else { this.on = e.data === 'start'; this.n = 0; } }; }
  process([inp]) {
    const len = 128;
    for (let i = 0; i < len; i++) {
      for (let c = 0; c < this.ch; c++) this.buf[this.n * this.ch + c] = inp.length ? (inp[c] || inp[0])[i] : 0;
      if (++this.n === this.size) { this.port.postMessage({pcm: this.buf.slice(), rec: this.on}); this.n = 0; }
    }
    return true;
  }
}
registerProcessor('tap', Tap);

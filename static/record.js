'use strict';
// Aufnahme über den Audio-Eingang; Blöcke gehen laufend zum Server.
class Recorder {
  constructor(onLevel) { this.onLevel = onLevel; this.queue = []; this.offset = 0; this.frames = 0; this.quiet = 0; this.state = 'off'; }
  async open(deviceId, sr) {
    await this.close();
    const stream = this.stream = await navigator.mediaDevices.getUserMedia({audio: {deviceId: deviceId ? {exact: deviceId} : undefined,
      channelCount: {ideal: 2}, sampleRate: {ideal: sr}, echoCancellation: false, noiseSuppression: false, autoGainControl: false}});
    this.ctx = new AudioContext({sampleRate: sr});
    await this.ctx.audioWorklet.addModule('recorder-worklet.js');
    this.ch = Math.min(2, stream.getAudioTracks()[0].getSettings().channelCount || 2); this.sr = this.ctx.sampleRate;
    this.node = new AudioWorkletNode(this.ctx, 'tap', {numberOfOutputs: 1, channelCount: this.ch, channelCountMode: 'explicit', processorOptions: {ch: this.ch}});
    this.ctx.createMediaStreamSource(stream).connect(this.node); this.node.connect(this.ctx.destination); // gibt nur Stille aus
    this.node.port.onmessage = e => this.data(e.data);
    stream.getAudioTracks()[0].onended = () => { if (this.state === 'rec') this.onLost?.(); };
    this.state = 'on';
  }
  data({pcm, rec, end}) {
    const pk = [0, 0]; let sum = 0;
    for (let i = 0; i < pcm.length; i++) { const v = Math.abs(pcm[i]); sum += v * v; if (v > pk[i % this.ch]) pk[i % this.ch] = v; }
    if (this.ch === 1) pk[1] = pk[0];
    if (rec && pcm.length) {
      this.frames += pcm.length / this.ch; this.queue.push(pcm); this.send();
      this.quiet = Math.sqrt(sum / pcm.length) < .003 ? this.quiet + pcm.length / this.ch / this.sr : 0; // -50 dB
      if (Math.max(...pk) > .1) this.heard = true;
    }
    if (pcm.length) this.onLevel(pk);
    if (end) this.ended?.();
  }
  start(url) { this.url = url; this.queue = []; this.offset = this.frames = this.quiet = 0; this.heard = false; this.failed = null; this.state = 'rec'; this.node.port.postMessage('start'); }
  send() { // höchstens eine Übertragung gleichzeitig; Fehler lassen die Warteschlange stehen
    if (this.busy) return;
    this.busy = true;
    this.sending = this.drain().catch(e => { this.failed = e.message; }).finally(() => { this.busy = false; });
  }
  async drain() {
    while (this.queue.length >= (this.state === 'rec' ? 12 : 1)) {
      const part = this.queue.slice(0, 64), body = new Blob(part);
      for (let i = 0; ; i++) {
        const r = await fetch(`${this.url}/chunk?offset=${this.offset}`, {method: 'POST', body}).catch(() => null);
        if (r?.ok) { this.failed = null; break; }
        if (r && r.status < 500 && r.status !== 429) throw new Error('Der Server nimmt die Aufnahme nicht an (Fehler ' + r.status + ').');
        this.failed = 'Verbindung zum Server gestört. Die Aufnahme läuft im Browser weiter.';
        await new Promise(f => setTimeout(f, Math.min(5000, 500 * 2 ** i)));
      }
      this.offset += body.size; this.queue.splice(0, part.length);
    }
  }
  async stop() {
    await new Promise(f => { this.ended = f; this.node.port.postMessage('stop'); setTimeout(f, 2000); });
    this.state = 'on';
    await this.sending; this.send(); await this.sending;
    if (this.queue.length || this.offset !== this.frames * this.ch * 4) throw new Error(this.failed || 'Die Aufnahme wurde nicht vollständig übertragen.');
  }
  async close() { this.stream?.getTracks().forEach(t => { t.onended = null; t.stop(); }); if (this.ctx) await this.ctx.close().catch(() => {}); this.ctx = this.stream = null; this.state = 'off'; }
}

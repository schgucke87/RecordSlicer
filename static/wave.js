'use strict';
// Wellenform mit Übersicht, Zoom und ziehbaren Titelgrenzen.
class Wave {
  constructor(over, main, cb) {
    this.over = over; this.main = main; this.cb = cb;
    this.levels = []; this.dur = 1; this.t0 = 0; this.t1 = 1; this.pos = 0; this.segs = []; this.names = []; this.sel = -1;
    this.edit = true; this.drag = null; this.dirty = true;
    main.addEventListener('wheel', e => this.wheel(e), {passive: false});
    main.addEventListener('pointerdown', e => this.down(e));
    main.addEventListener('pointermove', e => this.move(e));
    main.addEventListener('pointerup', e => this.up(e));
    main.addEventListener('pointercancel', e => this.up(e));
    over.addEventListener('pointerdown', e => { over.setPointerCapture(e.pointerId); this.jump(e); });
    over.addEventListener('pointermove', e => { if (e.buttons) this.jump(e); });
    this.ro = new ResizeObserver(() => { this.ovc = null; this.redraw(); });
    this.ro.observe(main); this.ro.observe(over);
  }
  destroy() { this.ro.disconnect(); }
  load(buf, block, sr, dur) {
    // Pyramide: jede Stufe fasst 4 Blöcke der vorigen zusammen
    let a = new Int8Array(buf), step = block / sr;
    this.levels = [{a, step}];
    while (a.length > 4 * 2000) {
      const n = Math.ceil(a.length / 16), b = new Int8Array(n * 4);
      for (let i = 0; i < n; i++) {
        let l = 127, L = -127, r = 127, R = -127;
        for (let j = i * 16; j < Math.min(a.length, i * 16 + 16); j += 4) {
          if (a[j] < l) l = a[j]; if (a[j + 1] > L) L = a[j + 1];
          if (a[j + 2] < r) r = a[j + 2]; if (a[j + 3] > R) R = a[j + 3];
        }
        b.set([l, L, r, R], i * 4);
      }
      a = b; step *= 4; this.levels.push({a, step});
    }
    this.dur = dur; this.minSpan = Math.min(dur, 0.5); this.view(0, dur); this.ovc = null;
  }
  view(a, b) {
    const span = Math.min(this.dur, Math.max(this.minSpan || .5, b - a));
    a = Math.max(0, Math.min(a, this.dur - span));
    this.t0 = a; this.t1 = a + span; this.redraw();
  }
  zoom(f, t) { t ??= this.pos >= this.t0 && this.pos <= this.t1 ? this.pos : (this.t0 + this.t1) / 2;
    this.view(t - (t - this.t0) * f, t + (this.t1 - t) * f); }
  center(t, span) { span ??= this.t1 - this.t0; this.view(t - span / 2, t + span / 2); }
  follow(t) { this.pos = t; if (!this.drag && (t < this.t0 || t > this.t1)) { const s = this.t1 - this.t0; this.view(t - s * .05, t + s * .95); } this.redraw(); }
  redraw() { if (!this.raf) this.raf = requestAnimationFrame(() => { this.raf = 0; this.draw(); }); }
  ctx(c) {
    const d = devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
    if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) { c.width = Math.round(w * d); c.height = Math.round(h * d); }
    const x = c.getContext('2d'); x.setTransform(d, 0, 0, d, 0, 0); return [x, w, h];
  }
  bars(x, w, h, t0, t1, color, top = 0) {
    if (!this.levels.length) return;
    const per = (t1 - t0) / w; let lv = this.levels[0];
    for (const l of this.levels) if (l.step <= per) lv = l;
    const {a, step} = lv, n = a.length / 4, q = (h - top) / 4;
    x.fillStyle = color; x.beginPath();
    for (let i = 0; i < w; i++) {
      const p = Math.floor((t0 + i * per) / step), e = Math.max(p + 1, Math.floor((t0 + (i + 1) * per) / step));
      if (p >= n) break;
      for (const c of [0, 2]) {
        let lo = 127, hi = -127;
        for (let k = p; k < e && k < n; k++) { if (a[k * 4 + c] < lo) lo = a[k * 4 + c]; if (a[k * 4 + c + 1] > hi) hi = a[k * 4 + c + 1]; }
        const m = top + q * (c ? 3 : 1), y = m - hi / 127 * q * .95, b = m - lo / 127 * q * .95;
        x.rect(i, y, 1, Math.max(1, b - y));
      }
    }
    x.fill();
  }
  X(t) { return (t - this.t0) / (this.t1 - this.t0) * this.main.clientWidth; }
  T(e) { const r = this.main.getBoundingClientRect(); return this.t0 + (e.clientX - r.left) / r.width * (this.t1 - this.t0); }
  draw() {
    if (!this.main.isConnected) return;
    let [x, w, h] = this.ctx(this.main);
    x.fillStyle = '#1d2124'; x.fillRect(0, 0, w, h);
    const H = 24;
    this.segs.forEach((s, i) => {
      const a = this.X(s.start), b = this.X(s.end); if (b < 0 || a > w) return;
      x.fillStyle = i === this.sel ? '#3b474e' : i % 2 ? '#262c30' : '#2e363b'; x.fillRect(a, 0, b - a, h);
    });
    this.bars(x, w, h, this.t0, this.t1, '#a9bcc6', H);
    // Zeitraster
    const span = this.t1 - this.t0, st = [.1, .5, 1, 5, 10, 30, 60, 300, 600].find(s => span / s * 70 < w) || 600;
    x.font = '11px "Helvetica Neue",Arial,sans-serif'; x.fillStyle = '#8b989f';
    for (let t = Math.ceil(this.t0 / st) * st; t < this.t1; t += st) { const p = this.X(t); x.fillRect(p, h - 5, 1, 5); x.fillText(clock(t, st < 1 ? 1 : 0), p + 3, h - 3); }
    // Titelköpfe und Grenzen
    x.font = '13px "Helvetica Neue",Arial,sans-serif';
    this.segs.forEach((s, i) => {
      const a = this.X(s.start), b = this.X(s.end); if (b < -10 || a > w + 10) return;
      x.save(); x.beginPath(); x.rect(Math.max(0, a), 0, Math.max(0, Math.min(w, b) - Math.max(0, a) - 3), H); x.clip();
      x.fillStyle = '#eef2f4'; x.fillText(this.names[i] || '', Math.max(0, a) + 9, 16); x.restore();
      x.strokeStyle = x.fillStyle = '#f2c230'; x.lineWidth = 1.5; x.setLineDash(s.sure === false ? [5, 4] : []);
      for (const [p, d] of [[a, 1], [b, -1]]) {
        x.beginPath(); x.moveTo(p, 0); x.lineTo(p, h); x.stroke();
        if (this.edit) { x.beginPath(); x.moveTo(p, 0); x.lineTo(p + 8 * d, 0); x.lineTo(p, 11); x.fill(); }
      }
      x.setLineDash([]);
    });
    const p = this.X(this.pos); x.fillStyle = '#fff'; x.fillRect(p - .75, 0, 1.5, h);

    [x, w, h] = this.ctx(this.over);
    if (!this.ovc && this.levels.length && w) {
      const d = devicePixelRatio || 1; this.ovc = Object.assign(document.createElement('canvas'), {width: w * d, height: h * d});
      const o = this.ovc.getContext('2d'); o.scale(d, d); o.fillStyle = '#1d2124'; o.fillRect(0, 0, w, h); this.bars(o, w, h, 0, this.dur, '#7f929c');
    }
    if (this.ovc) x.drawImage(this.ovc, 0, 0, w, h);
    const f = w / this.dur;
    x.fillStyle = 'rgba(12,15,17,.6)'; x.fillRect(0, 0, this.t0 * f, h); x.fillRect(this.t1 * f, 0, w, h);
    x.fillStyle = '#f2c230'; for (const s of this.segs) { x.fillRect(s.start * f, 0, 1, h); x.fillRect(s.end * f - 1, 0, 1, h); }
    x.fillStyle = '#fff'; x.fillRect(this.pos * f - .75, 0, 1.5, h);
  }
  hit(e) {
    if (!this.edit) return null;
    const px = e.clientX - this.main.getBoundingClientRect().left, lim = e.pointerType === 'touch' ? 16 : 7;
    let best = null, d = lim;
    this.segs.forEach((s, i) => { for (const k of ['start', 'end']) { const q = Math.abs(this.X(s[k]) - px); if (q < d) { d = q; best = {i, k}; } } });
    return best;
  }
  down(e) {
    if (e.button) return;
    this.main.setPointerCapture(e.pointerId);
    const h = this.hit(e);
    if (h) {
      const s = this.segs, t = s[h.i][h.k], mv = [h];
      // Gemeinsame Grenze bewegt beide Titel, mit Alt nur einen
      if (!e.altKey) {
        const o = h.k === 'start' ? {i: h.i - 1, k: 'end'} : {i: h.i + 1, k: 'start'};
        if (s[o.i] && Math.abs(s[o.i][o.k] - t) < .002) mv.push(o);
      }
      this.cb.begin(); this.drag = {mv, moved: false};
    } else this.drag = {pan: e.clientX, t0: this.t0, t1: this.t1, moved: false};
  }
  move(e) {
    const d = this.drag;
    if (!d) { this.main.style.cursor = this.hit(e) ? 'ew-resize' : ''; return; }
    if (d.mv) {
      let t = this.T(e), lo = 0, hi = this.dur;
      for (const {i, k} of d.mv) {
        if (k === 'start') { hi = Math.min(hi, this.segs[i].end - .1); if (!d.mv[1] && i) lo = this.segs[i - 1].end; }
        else { lo = Math.max(lo, this.segs[i].start + .1); if (!d.mv[1] && this.segs[i + 1]) hi = this.segs[i + 1].start; }
      }
      t = Math.max(lo, Math.min(hi, t));
      for (const {i, k} of d.mv) { this.segs[i][k] = t; this.segs[i].sure = true; }
      d.moved = true; this.cb.dragging(); this.redraw();
    } else if (d.moved || Math.abs(e.clientX - d.pan) > 4) {
      d.moved = true; const s = (d.pan - e.clientX) / this.main.clientWidth * (d.t1 - d.t0); this.view(d.t0 + s, d.t1 + s);
    }
  }
  up(e) {
    const d = this.drag; this.drag = null; if (!d) return;
    if (d.mv) this.cb.change(d.moved); else if (!d.moved && e.type === 'pointerup') this.cb.seek(this.T(e));
  }
  jump(e) { const r = this.over.getBoundingClientRect(), t = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * this.dur; this.center(t); this.cb.seek(t); }
  wheel(e) {
    e.preventDefault();
    if (Math.abs(e.deltaX) > Math.abs(e.deltaY) || e.shiftKey) { const s = (e.deltaX || e.deltaY) / this.main.clientWidth * (this.t1 - this.t0); this.view(this.t0 + s, this.t1 + s); }
    else this.zoom(Math.exp(Math.max(-60, Math.min(60, e.deltaY)) * .004), this.T(e));
  }
  quietest(t, r = .5) { // leiseste Stelle in der Nähe, über ca. 30 ms gemittelt
    const {a, step} = this.levels[0], n = a.length / 4, k = Math.max(1, Math.round(.03 / step));
    let best = t, m = Infinity;
    for (let i = Math.max(0, Math.floor((t - r) / step)); i < Math.min(n - k, (t + r) / step); i++) {
      let s = 0; for (let j = i; j < i + k; j++) s += a[j * 4 + 1] - a[j * 4] + a[j * 4 + 3] - a[j * 4 + 2];
      const c = (i + k / 2) * step; s += Math.abs(c - t) * .01; if (s < m) { m = s; best = c; }
    }
    return best;
  }
}
function clock(t, dec = 0) {
  if (t == null || isNaN(t)) return '';
  const f = 10 ** dec; t = Math.round(t * f) / f;
  const m = Math.floor(t / 60), s = (t - m * 60).toFixed(dec);
  return m + ':' + s.padStart(dec ? dec + 3 : 2, '0');
}
function unclock(s) {
  const p = String(s).trim().replace(',', '.').split(':');
  if (!p[0] || p.some(x => x === '' || isNaN(x) || x < 0)) return null;
  return p.reduce((a, x) => a * 60 + Number(x), 0);
}

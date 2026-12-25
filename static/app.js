'use strict';
// Die AGPL verlangt, dass Nutzer an den Quellcode der laufenden Fassung kommen
const SOURCE = 'https://github.com/schgucke87/RecordSlicer';
const $ = s => document.querySelector(s), main = $('#main'), player = $('#player');
const STEPS = [['aufnahme', 'Aufnahme'], ['titel', 'Titelliste'], ['schnitt', 'Schneiden'], ['klang', 'Säubern'], ['export', 'Export']];
const S = {album: null, step: '', rec: null, wave: null, settings: {}, peaks: {}, undo: [], redo: [], jobs: {}, query: null};
let recorder = null, leave = [];

// ---------- Helfer ----------
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'value' || k === 'checked' || k === 'disabled') e[k] = v;
    else e.setAttribute(k === 'cls' ? 'class' : k, v === true ? '' : v);
  }
  e.append(...kids.flat().filter(x => x != null && x !== false)); return e;
}
const btn = (t, f, cls, p) => h('button', {type: 'button', onclick: f, cls, ...p}, t);
const field = (l, el, cls) => h('label', {cls: 'f ' + (cls || '')}, l, el);
const check = (l, v, f, p) => h('label', {cls: 'c'}, h('input', {type: 'checkbox', checked: v, onchange: e => f(e.target.checked), ...p}), l);
const select = (opts, v, f) => { const s = h('select', {onchange: e => f(e.target.value)}, opts.map(([a, b]) => h('option', {value: a}, b))); s.value = v; return s; };
function toast(t, err) { const e = h('div', {cls: err ? 'err' : ''}, t); $('#toasts').append(e); setTimeout(() => e.remove(), err ? 9000 : 4000); }
async function api(path, method = 'GET', body) {
  const raw = body instanceof Blob;
  let r;
  try { r = await fetch('/api' + path, {method, body: body === undefined ? undefined : raw ? body : JSON.stringify(body), headers: body === undefined || raw ? {} : {'Content-Type': 'application/json'}}); }
  catch { throw new Error('Der Server ist nicht erreichbar.'); }
  if (!r.ok) { const d = await r.json().catch(() => ({})); throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : 'Fehler ' + r.status), {status: r.status}); }
  return r.headers.get('content-type')?.includes('json') ? r.json() : r;
}
const guard = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message, true); } };
const A = p => '/albums/' + S.album.id + (p || '');
const disc = () => { const t = document.createElement('template'); t.innerHTML = '<svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="49" fill="#2a3034"/><g fill="none" stroke="#434d53"><circle cx="50" cy="50" r="42"/><circle cx="50" cy="50" r="35"/><circle cx="50" cy="50" r="28"/></g><circle cx="50" cy="50" r="17" fill="#f2c230"/><circle cx="50" cy="50" r="2" fill="#1d2124"/></svg>'; return t.content.firstChild; };
const cover = (id, v) => v ? h('img', {cls: 'sleeve', src: `/api/albums/${id}/cover?v=${v}`, alt: ''}) : h('div', {cls: 'sleeve'}, disc());

function dialog(title, body, actions) {
  return new Promise(res => {
    const d = $('#dlg'), done = v => { d.onclose = null; d.close(); res(v); };
    d.replaceChildren(h('h2', {}, title), ...[body].flat(), h('div', {cls: 'row', style: 'margin-top:18px'}, actions.map(([t, v, c]) => btn(t, () => done(typeof v === 'function' ? v() : v), c))));
    d.onclose = () => res(null); d.showModal();
  });
}
const confirmBox = (t, text, yes) => dialog(t, h('p', {}, text), [[yes, true, 'main'], ['Abbrechen', null]]);

// ---------- Speichern ----------
let saveTimer = 0, saving = Promise.resolve();
function save() { clearTimeout(saveTimer); saveTimer = setTimeout(flush, 500); }
function flush() {
  if (!saveTimer) return saving;
  clearTimeout(saveTimer); saveTimer = 0;
  const id = S.album.id, body = JSON.parse(JSON.stringify(S.album));
  return saving = saving.then(() => api('/albums/' + id, 'PUT', body)).catch(e => { toast('Nicht gespeichert: ' + e.message, true); });
}
addEventListener('beforeunload', e => {
  if (recorder?.state === 'rec') e.preventDefault();
  if (saveTimer) { fetch('/api' + A(), {method: 'PUT', body: JSON.stringify(S.album), keepalive: true}); saveTimer = 0; }
});
async function reload() { await flush(); S.album = await api(A()); }

// ---------- Aufgaben ----------
async function follow(job, box, label) {
  const id = S.album?.id, bar = h('progress', {max: 1, value: 0}), txt = h('div', {cls: 'small soft'}, label);
  box?.replaceChildren(txt, bar);
  for (let miss = 0; ;) {
    await new Promise(f => setTimeout(f, 400));
    try { job = await api('/jobs/' + job.id); miss = 0; } catch (e) { if (++miss > 8 || e.status === 404) throw e; continue; }
    bar.value = job.progress; txt.textContent = `${label}: ${job.note ? job.note + ', ' : ''}${Math.round(job.progress * 100)} %`;
    if (job.state === 'error') throw new Error(job.error);
    if (job.state === 'done') return {result: job.result, here: S.album?.id === id};
  }
}

// ---------- Navigation ----------
function header() {
  $('#top').replaceChildren(btn('RecordSlicer', () => go(''), 'brand'),
    S.album ? h('nav', {'aria-label': 'Arbeitsschritte'}, STEPS.map(([k, n], i) => h('button', {type: 'button', 'aria-current': S.step === k ? 'step' : null, onclick: () => go(S.album.id + '/' + k)}, `${i + 1}  ${n}`))) : '',
    btn('Einstellungen', openSettings, 'plain end'));
}
const go = p => { if (location.hash === '#' + p) route(); else location.hash = p; };
let last = '';
async function route() {
  if (recorder?.state === 'rec') { if (location.hash !== last) { history.replaceState(null, '', last || '#'); toast('Bitte zuerst die Aufnahme stoppen.', true); } return; }
  last = location.hash;
  const [id, step] = location.hash.slice(1).split('/');
  leave.splice(0).forEach(f => f()); player.pause();
  try {
    if (S.album) await flush();
    if (!id) { S.album = null; S.step = ''; header(); return await library(); }
    if (S.album?.id !== id) { S.undo = []; S.redo = []; S.rec = null; S.peaks = {}; S.query = null; }
    S.album = await api('/albums/' + id);
    S.step = STEPS.some(s => s[0] === step) ? step : 'aufnahme';
    if (!S.album.recordings.some(r => r.id === S.rec && r.status === 'ready')) S.rec = S.album.recordings.find(r => r.status === 'ready')?.id || null;
    header(); main.replaceChildren(); ({aufnahme: pageRecord, titel: pageTracks, schnitt: () => pageEditor(false), klang: () => pageEditor(true), export: pageExport})[S.step]();
  } catch (e) { main.replaceChildren(h('p', {cls: 'bad'}, e.message), btn('Zur Sammlung', () => go(''))); }
}
addEventListener('hashchange', route);
const title = () => [S.album.meta.artist, S.album.meta.album].filter(Boolean).join(' – ') || 'Neue Platte';
const head = (t, ...x) => h('div', {cls: 'head'}, h('div', {}, h('h1', {}, t || title())), ...x);
const next = (step, t) => btn(t, () => go(S.album.id + '/' + step), 'main end');

async function openSettings() {
  const s = S.settings = await api('/settings');
  const inp = h('input', {type: 'password', autocomplete: 'off', placeholder: s.has_token ? 'Token ist hinterlegt' : 'Token einfügen', disabled: s.token_from_env});
  const v = await dialog('Einstellungen', [field('Discogs-Token', inp),
    h('p', {cls: 'small soft', style: 'margin-top:8px'}, s.token_from_env ? 'Das Token ist über die Umgebungsvariable DISCOGS_TOKEN gesetzt.' : ['Auf ', h('a', {href: 'https://www.discogs.com/settings/developers', target: '_blank', rel: 'noopener'}, 'discogs.com/settings/developers'), ' „Generate new token“ wählen und hier einfügen. Es bleibt auf deinem Server.']),
    h('p', {cls: 'small soft'}, 'RecordSlicer ist freie Software unter der AGPL-3.0. ', h('a', {href: SOURCE, target: '_blank', rel: 'noopener'}, 'Quellcode'))],
    s.token_from_env ? [['Schließen', null]] : [['Speichern', () => inp.value.trim(), 'main'], ['Abbrechen', null]]);
  if (v) await guard(async () => { S.settings = await api('/settings', 'PUT', {discogs_token: v}); toast('Token gespeichert'); })();
}

// ---------- Sammlung ----------
async function library() {
  const list = await api('/albums');
  const add = guard(async () => go((await api('/albums', 'POST')).id + '/aufnahme'));
  if (!list.length) return main.replaceChildren(h('div', {style: 'max-width:560px;padding:6vh 0'}, h('h1', {style: 'margin-bottom:12px'}, 'Noch keine Platten digitalisiert'),
    h('p', {}, 'Nimm eine Plattenseite auf oder importiere eine vorhandene Aufnahme. Titel, Laufzeiten und Cover kommen von Discogs.'), btn('Neue Platte', add, 'main')));
  const q = h('input', {type: 'search', placeholder: 'Sammlung durchsuchen', 'aria-label': 'Sammlung durchsuchen', style: 'max-width:260px', oninput: () => draw()});
  const grid = h('div', {cls: 'shelf'});
  const draw = () => grid.replaceChildren(...list.filter(a => (a.artist + ' ' + a.album).toLowerCase().includes(q.value.toLowerCase())).map(a => h('div', {cls: 'rec'},
    h('button', {type: 'button', cls: 'open', onclick: () => go(a.id + '/' + (!a.recordings ? 'aufnahme' : !a.tracks ? 'titel' : 'schnitt'))}, cover(a.id, a.cover), h('b', {}, a.album || 'Neue Platte'),
      h('span', {cls: 'soft'}, a.artist || new Date(a.created * 1000).toLocaleDateString('de')), h('div', {cls: 'small soft'}, a.exported ? 'Exportiert' : a.recordings ? 'In Arbeit' : 'Ohne Aufnahme')),
    btn('Löschen', guard(async () => { if (await confirmBox('Platte löschen?', `„${a.album || 'Neue Platte'}“ wird mit allen Aufnahmen gelöscht. Das lässt sich nicht rückgängig machen.`, 'Löschen')) { await api('/albums/' + a.id, 'DELETE'); library(); } }), 'del'))));
  draw(); main.replaceChildren(h('div', {cls: 'head'}, h('h1', {}, 'Sammlung'), q, btn('Neue Platte', add, 'main end')), grid);
}

// ---------- 1 Aufnahme ----------
const sidesOf = () => [...new Set(S.album.tracks.map(t => t.side))];
function pageRecord() {
  const list = h('ul', {cls: 'recs'}), up = h('div');
  const upload = guard(async files => {
    for (const f of files) {
      const bar = h('progress', {max: 1, value: 0}), line = h('div', {style: 'margin-top:12px'}, h('div', {cls: 'small'}, 'Hochladen: ' + f.name), bar); up.append(line);
      try {
        const job = await new Promise((ok, no) => {
          const x = new XMLHttpRequest(); x.open('POST', `/api${A('/recordings')}?name=${encodeURIComponent(f.name)}`);
          x.upload.onprogress = e => { bar.value = e.loaded / e.total; }; x.onerror = () => no(new Error('Hochladen fehlgeschlagen: ' + f.name));
          x.onload = () => x.status < 300 ? ok(JSON.parse(x.response)) : no(new Error('Hochladen fehlgeschlagen (' + x.status + ')')); x.send(f);
        });
        const r = await follow(job, line, f.name); if (r.here) { await reload(); draw(); }
      } catch (e) { toast(e.message, true); if (S.album) { await reload(); draw(); } }
      line.remove();
    }
  });
  const pick = h('input', {type: 'file', accept: 'audio/*,.flac,.wav,.aif,.aiff,.w64,.wv,.ape', multiple: true, hidden: true, onchange: e => { upload([...e.target.files]); e.target.value = ''; }});
  const drop = h('div', {cls: 'drop', ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'),
    ondrop: e => { e.preventDefault(); drop.classList.remove('over'); upload([...e.dataTransfer.files]); }}, h('p', {style: 'margin-inline:auto'}, 'WAV, FLAC, AIFF oder MP3 hierher ziehen'), btn('Dateien wählen', () => pick.click()), pick);
  function draw() {
    const rs = S.album.recordings, sides = sidesOf();
    list.replaceChildren(...rs.map((r, i) => {
      const box = h('div');
      const opts = [...new Set([...(sides.length ? sides : 'ABCDEFGH'.slice(0, Math.max(2, rs.length + 1)).split('')), ...r.sides])];
      if (r.status === 'busy') box.append(h('div', {cls: 'small soft'}, 'Wird verarbeitet …'));
      if (r.status === 'interrupted') box.append(h('p', {cls: 'small'}, 'Diese Aufnahme wurde unterbrochen. ' + (r.error || '')), btn('Aufnahme retten', guard(async () => { await follow(await api(A(`/live/${r.id}/finish`), 'POST'), box, 'Retten'); await reload(); draw(); })));
      if (r.status === 'error') box.append(h('p', {cls: 'small bad'}, 'Import fehlgeschlagen: ' + r.error));
      return h('li', {}, h('div', {cls: 'row'}, h('input', {cls: 'grow', value: r.name, 'aria-label': 'Name der Aufnahme', onchange: e => { r.name = e.target.value; save(); }}),
        btn('↑', () => { rs.splice(i - 1, 0, rs.splice(i, 1)[0]); save(); draw(); }, 'plain', {disabled: !i, 'aria-label': 'Nach oben'}),
        btn('Löschen', guard(async () => { if (await confirmBox('Aufnahme löschen?', `„${r.name}“ und ihre Schnittmarken werden gelöscht.`, 'Löschen')) { await flush(); S.album = await api(A('/recordings/' + r.id), 'DELETE'); draw(); } }), 'plain')),
        r.status === 'ready' && h('div', {cls: 'row small', style: 'margin-top:8px'}, h('span', {cls: 'soft num'}, `${clock(r.duration)}, ${(r.sr / 1000).toLocaleString('de')} kHz, Spitze ${r.peak > 0 ? (20 * Math.log10(r.peak)).toFixed(1).replace('.', ',') : '–∞'} dB`), r.peak >= .999 && h('span', {cls: 'bad'}, 'Übersteuert'),
          h('span', {cls: 'end'}, 'Seite'), opts.map(s => btn(s || '–', e => { r.sides = r.sides.includes(s) ? r.sides.filter(x => x !== s) : opts.filter(x => x === s || r.sides.includes(x)); e.target.setAttribute('aria-pressed', r.sides.includes(s)); save(); }, 'chip', {'aria-pressed': String(r.sides.includes(s))}))), box);
    }));
    if (!rs.length) list.append(h('li', {cls: 'soft'}, 'Noch keine Aufnahme. Eine Datei pro Plattenseite ist ideal, mehrere Seiten in einer Datei gehen auch.'));
  }
  draw(); if (S.album.recordings.some(r => r.status === 'busy')) {
    const t = setInterval(async () => { try { const a = await api(A()); if (!a.recordings.some(r => r.status === 'busy')) { clearInterval(t); await reload(); draw(); } } catch {} }, 1500); leave.push(() => clearInterval(t));
  }
  main.append(head(null, next('titel', 'Weiter zur Titelliste')), h('div', {cls: 'cols'},
    h('section', {cls: 'panel'}, h('h2', {}, 'Aufnahmen dieser Platte'), list, up), h('div', {style: 'display:grid;gap:20px'}, h('section', {cls: 'panel'}, h('h2', {}, 'Datei importieren'), drop), recordPanel(draw))));
}
function recordPanel(done) {
  const box = h('section', {cls: 'panel'}, h('h2', {}, 'Vom Plattenspieler aufnehmen'));
  if (!navigator.mediaDevices?.getUserMedia) { box.append(h('p', {cls: 'soft'}, 'Browser erlauben die Aufnahme nur über HTTPS oder auf localhost. Der Dateiimport funktioniert immer.')); return box; }
  let dev = localStorage.dev || '', sr = +(localStorage.sr || 48000), auto = localStorage.auto !== '0', stopping = false;
  const body = h('div'); box.append(body);
  const L = h('i'), R = h('i'), time = h('div', {cls: 'time'}, '0:00'), pk = h('span', {cls: 'small num'}), warn = h('div', {cls: 'small bad'}); let max = 0;
  const level = p => {
    [L, R].forEach((e, i) => { const db = 20 * Math.log10(p[i] + 1e-6); e.style.transform = `scaleX(${Math.max(0, 1 + db / 60)})`; e.className = p[i] > .89 ? 'hot' : ''; });
    max = Math.max(max, ...p); pk.textContent = 'Spitze ' + (20 * Math.log10(max + 1e-6)).toFixed(1).replace('.', ',') + ' dB' + (max >= .999 ? ', übersteuert' : ''); pk.className = 'small num ' + (max >= .999 ? 'bad' : '');
    if (recorder?.state === 'rec') { time.textContent = clock(recorder.frames / recorder.sr); warn.textContent = recorder.failed || ''; if (auto && recorder.heard && recorder.quiet > 25) stop(); }
  };
  const open = guard(async () => {
    recorder ||= new Recorder(level); recorder.onLevel = level;
    try { await recorder.open(dev, sr); } catch (e) { throw new Error(e.name === 'NotAllowedError' ? 'Der Zugriff auf den Audio-Eingang wurde nicht erlaubt.' : 'Der Audio-Eingang lässt sich nicht öffnen: ' + e.message); }
    const ds = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput'); max = 0;
    body.replaceChildren(h('div', {cls: 'row'}, h('div', {cls: 'grow'}, field('Eingang', select(ds.map(d => [d.deviceId, d.label || 'Eingang']), dev || ds[0]?.deviceId, v => { localStorage.dev = dev = v; open(); }))),
      field('Abtastrate', select([[44100, '44,1 kHz'], [48000, '48 kHz'], [96000, '96 kHz']], sr, v => { localStorage.sr = sr = +v; open(); }))),
      h('div', {style: 'margin:14px 0'}, h('div', {cls: 'meter'}, L), h('div', {cls: 'meter'}, R), h('div', {cls: 'row'}, pk, btn('Zurücksetzen', () => { max = 0; }, 'plain small')), h('p', {cls: 'small soft'}, 'Lauteste Stelle der Platte auf etwa −6 dB einpegeln.')),
      h('div', {cls: 'row'}, btn('Aufnahme starten', start, 'main'), check('Nach 25 s Stille stoppen', auto, v => { auto = v; localStorage.auto = v ? 1 : 0; })));
  });
  const start = guard(async () => {
    await flush(); const {id} = await api(A('/live'), 'POST', {sr: recorder.sr, ch: recorder.ch}); recorder.rid = id; max = 0; stopping = false;
    recorder.start('/api' + A('/live/' + id)); recorder.onLost = () => { toast('Der Audio-Eingang wurde getrennt.', true); stop(); };
    body.replaceChildren(time, h('div', {style: 'margin:12px 0'}, h('div', {cls: 'meter'}, L), h('div', {cls: 'meter'}, R), pk, warn), btn('Aufnahme stoppen', () => stop(), 'main'));
  });
  const stop = guard(async () => {
    if (stopping) return; stopping = true; body.replaceChildren(h('p', {}, 'Letzte Daten werden übertragen …'));
    try { await recorder.stop(); await follow(await api(A(`/live/${recorder.rid}/finish`), 'POST'), body, 'Aufnahme sichern'); }
    finally { await reload(); done(); idle(); }
  });
  const idle = () => { recorder?.close(); body.replaceChildren(h('p', {cls: 'soft'}, 'Verstärker oder USB-Plattenspieler am Rechner anschließen, auf dem dieser Browser läuft.'), btn('Audio-Eingang öffnen', open)); };
  idle(); leave.push(() => recorder?.close()); return box;
}

// ---------- 2 Titelliste ----------
function pageTracks() {
  const a = S.album, m = a.meta, res = h('div'), form = h('section', {cls: 'panel'});
  const q = h('input', {type: 'search', value: S.query ?? [m.artist, m.album].filter(Boolean).join(' '), placeholder: 'Künstler und Titel, Barcode, Katalognummer oder Discogs-Link', 'aria-label': 'Discogs-Suche'});
  let vinyl = true;
  const item = r => h('li', {}, h('button', {type: 'button', onclick: e => use(r.id, e.currentTarget)}, r.thumb ? h('img', {src: r.thumb, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer'}) : h('div', {cls: 'ph'}),
    h('div', {}, h('b', {}, r.title), h('div', {cls: 'small soft'}, [r.year, r.country, r.label, r.catno].filter(Boolean).join(', ')), h('div', {cls: 'small soft'}, r.format))));
  const search = guard(async (page = 1) => {
    S.query = q.value.trim(); if (!S.query) return;
    if (page === 1) res.replaceChildren(h('p', {cls: 'soft', style: 'margin-top:12px'}, 'Suche läuft …'));
    try {
      const d = await api(`/discogs/search?q=${encodeURIComponent(S.query)}&vinyl=${+vinyl}&page=${page}`);
      let ul = res.querySelector('ul'); res.querySelector('.more')?.remove();
      if (page === 1) { ul = h('ul', {cls: 'results'}); res.replaceChildren(d.results.length ? ul : h('p', {cls: 'soft', style: 'margin-top:12px'}, 'Nichts gefunden. Weniger Wörter oder die Katalognummer helfen oft.')); }
      ul.append(...d.results.map(item)); if (d.pages > page) res.append(btn('Mehr Treffer', () => search(page + 1), 'more'));
    } catch (e) { if (page === 1) res.replaceChildren(h('p', {cls: 'bad', style: 'margin-top:12px'}, e.message), /Token/.test(e.message) ? btn('Einstellungen öffnen', openSettings) : ''); else throw e; }
  });
  const use = guard(async (id, el) => {
    el.disabled = true;
    try {
      const r = await api('/discogs/release/' + id);
      if (a.tracks.some(t => t.title) && !await confirmBox('Titelliste ersetzen?', 'Albumdaten und Titel werden durch die Angaben von Discogs ersetzt. Schnittmarken bleiben erhalten.', 'Ersetzen')) return;
      a.meta = {...r.meta, comment: a.meta.comment || ''}; a.tracks = r.tracks; assignSides(); save(); await flush();
      if (r.image) try { a.cover = (await api(A('/cover?url=' + encodeURIComponent(r.image)), 'POST')).cover; } catch (e) { toast(e.message, true); }
      drawForm(); main.querySelector('h1').textContent = title(); toast(r.durations_borrowed ? 'Übernommen. Fehlende Laufzeiten stammen vom Master-Eintrag.' : r.tracks.some(t => !t.duration) ? 'Übernommen. Discogs kennt hier nicht alle Laufzeiten.' : 'Titelliste übernommen');
    } finally { el.disabled = false; }
  });
  function drawForm() {
    const m = a.meta, inp = (k, l, cls) => field(l, h('input', {value: m[k] || '', onchange: e => { m[k] = e.target.value.trim(); save(); }}), cls);
    const file = h('input', {type: 'file', accept: 'image/jpeg,image/png', hidden: true, onchange: guard(async e => { if (e.target.files[0]) { a.cover = (await api(A('/cover'), 'POST', e.target.files[0])).cover; drawForm(); } })});
    const cell = (t, k, o = {}) => h('td', {style: o.w ? 'width:' + o.w : ''}, h('input', {value: o.get ? o.get(t) : t[k] || '', 'aria-label': o.l, placeholder: o.ph, onchange: e => { if (o.set) o.set(t, e.target.value, e.target); else t[k] = e.target.value.trim(); save(); }}));
    form.replaceChildren(h('div', {cls: 'coverbox'}, h('div', {}, cover(a.id, a.cover), btn('Bild wählen', () => file.click()), file),
      h('div', {cls: 'meta'}, inp('artist', 'Künstler', 'w3'), inp('album', 'Album', 'w3'), inp('year', 'Jahr'), inp('label', 'Label'), inp('catno', 'Katalognummer'), inp('genre', 'Genre'), inp('style', 'Stil'), inp('country', 'Land'), inp('comment', 'Kommentar', 'w6'), h('div', {cls: 'w6'}, check('Kompilation mit verschiedenen Künstlern', !!m.compilation, v => { m.compilation = v; save(); })))),
    h('div', {cls: 'scroll'}, h('table', {}, h('thead', {}, h('tr', {}, ['Position', 'Titel', 'Künstler', 'Länge', ''].map(x => h('th', {}, x)))), h('tbody', {}, a.tracks.map((t, i) => h('tr', {},
      cell(t, 'position', {w: '80px', l: 'Position', set: (t, v) => { t.position = v.trim(); const s = v.match(/^\s*([A-Za-z]{1,2})(?=[\d.\-\s]|$)/); t.side = s ? s[1].toUpperCase() : ''; }}), cell(t, 'title', {l: 'Titel'}), cell(t, 'artist', {w: '26%', l: 'Künstler', ph: m.artist}),
      cell(t, 'duration', {w: '76px', l: 'Länge', get: t => clock(t.duration), set: (t, v, el) => { t.duration = unclock(v) || null; el.value = clock(t.duration); }}),
      h('td', {style: 'width:40px'}, btn('×', () => { a.tracks.splice(i, 1); save(); drawForm(); }, 'plain', {'aria-label': 'Titel entfernen'}))))))),
    h('div', {cls: 'row', style: 'margin-top:12px'}, btn('Titel hinzufügen', () => { const l = a.tracks.at(-1), side = l?.side ?? 'A', n = a.tracks.filter(t => t.side === side).length + 1; a.tracks.push({position: side + n, side, title: '', artist: '', duration: null}); save(); drawForm(); form.querySelector('tbody tr:last-child td:nth-child(2) input').focus(); }),
      m.release_id && h('a', {href: 'https://www.discogs.com/release/' + encodeURIComponent(m.release_id), target: '_blank', rel: 'noopener', cls: 'small end'}, 'Bei Discogs ansehen')));
  }
  drawForm();
  main.append(head(null, next('schnitt', 'Weiter zum Schneiden')), h('div', {cls: 'cols wide'}, form, h('section', {cls: 'panel'}, h('h2', {}, 'Discogs'),
    h('form', {onsubmit: e => { e.preventDefault(); search(); }}, h('div', {cls: 'row', style: 'flex-wrap:nowrap'}, q, h('button', {cls: 'main'}, 'Suchen')), h('div', {style: 'margin-top:10px'}, check('Nur Vinyl', true, v => { vinyl = v; }))), res)));
}
function assignSides() { // Seiten der Reihe nach auf die Aufnahmen verteilen
  const s = sidesOf(), rs = S.album.recordings; if (!rs.length) return;
  const per = Math.ceil(s.length / rs.length); rs.forEach((r, i) => { r.sides = s.slice(i * per, i * per + per); });
}

// ---------- 3 + 4 Schneiden / Säubern ----------
const rec = () => S.album.recordings.find(r => r.id === S.rec);
const tracksOf = r => S.album.tracks.filter(t => r.sides.includes(t.side));
function trackFor(r, i) { // n-ter Titel der Aufnahme, notfalls neu anlegen
  const tr = tracksOf(r);
  while (tr.length <= i) {
    const side = r.sides.at(-1) ?? (r.sides = ['A'])[0], l = tr.at(-1), n = S.album.tracks.filter(t => t.side === side).length + 1;
    const t = {position: side + n, side, title: '', artist: '', duration: null};
    S.album.tracks.splice(l ? S.album.tracks.indexOf(l) + 1 : S.album.tracks.length, 0, t); tr.push(t);
  }
  return tr[i];
}
function pageEditor(cleaning) {
  const ready = S.album.recordings.filter(r => r.status === 'ready');
  if (!ready.length) return main.append(head(), h('p', {}, 'Für diesen Schritt fehlt noch eine Aufnahme.'), btn('Zur Aufnahme', () => go(S.album.id + '/aufnahme'), 'main'));
  const r = rec(), over = h('canvas', {cls: 'over'}), wave = h('canvas', {cls: 'wave'}), time = h('div', {cls: 'time'}, '0:00.0'), play = btn('Abspielen', toggle, 'main'), below = h('div');
  let stopAt = null, prev = null, stale = false;
  const snap = () => JSON.stringify({t: S.album.tracks, s: r.segments});
  const begin = () => { S.undo.push({id: r.id, d: snap()}); if (S.undo.length > 100) S.undo.shift(); S.redo = []; };
  const sync = () => { W.segs = r.segments; const tr = tracksOf(r); W.names = r.segments.map((s, i) => tr[i] ? `${tr[i].position ? tr[i].position + '  ' : ''}${tr[i].title || 'Ohne Titel'}` : 'Ohne Titel'); W.redraw(); };
  const changed = () => { save(); sync(); if (!cleaning) table(); };
  const W = S.wave = new Wave(over, wave, {begin, dragging: () => { sync(); times(); }, change: m => { if (m) changed(); else S.undo.pop(); }, seek: t => { stopAt = null; seek(t); }});
  W.edit = !cleaning; leave.push(() => { W.destroy(); stopPreview(); });

  // Wiedergabe
  const url = c => `/api${A('/recordings/' + r.id)}/audio?clean=${c ? 1 : 0}&v=${r.cleaned?.at || 0}`;
  let clean = !!(r.cleaned && r.use_clean);
  const source = c => { const t = player.currentTime || 0, on = !player.paused; clean = c; player.src = url(c); player.currentTime = t; if (on) player.play(); };
  player.src = url(clean); player.currentTime = 0;
  function seek(t) { t = Math.max(0, Math.min(r.duration - .01, t)); player.currentTime = t; W.follow(t); tick(); }
  function playFrom(a, b) { stopPreview(); seek(a); stopAt = b ?? null; player.play().catch(e => { if (e.name !== 'AbortError') toast('Wiedergabe nicht möglich: ' + e.message, true); }); }
  function toggle() { if (prev) return stopPreview(); if (player.paused) playFrom(player.currentTime); else player.pause(); }
  const state = () => { play.textContent = player.paused && !prev ? 'Abspielen' : 'Anhalten'; };
  function tick() { const t = player.currentTime; time.textContent = clock(t, 1); const i = r.segments.findIndex(s => t >= s.start && t < s.end); if (i !== W.sel) { W.sel = i; W.redraw(); below.querySelectorAll('tbody tr').forEach((e, k) => e.classList.toggle('cur', k === i)); } }
  let raf = 0; const loop = () => { raf = requestAnimationFrame(loop); if (!player.paused) { if (stopAt != null && player.currentTime >= stopAt) { player.pause(); stopAt = null; } W.follow(player.currentTime); tick(); } };
  loop(); player.onplay = player.onpause = state; leave.push(() => { cancelAnimationFrame(raf); player.onplay = player.onpause = null; player.pause(); });

  // Bearbeiten
  const pos = () => player.currentTime;
  function split() {
    const t = pos(), i = r.segments.findIndex(s => t > s.start + .1 && t < s.end - .1);
    if (i < 0) return toast('Hier liegt kein Titel, der sich teilen lässt.');
    begin(); const s = r.segments[i]; r.segments.splice(i, 1, {start: s.start, end: t, sure: true}, {start: t, end: s.end, sure: true}); trackFor(r, r.segments.length - 1); changed();
  }
  function merge(i) { // Grenze vor Titel i entfernen
    if (i < 1) return; begin(); r.segments[i - 1].end = r.segments[i].end; r.segments.splice(i, 1);
    const l = tracksOf(r)[r.segments.length]; if (l && !l.title && !l.duration) S.album.tracks.splice(S.album.tracks.indexOf(l), 1); changed();
  }
  function hist(from, to) { const i = from.findLastIndex(u => u.id === r.id); if (i < 0) return; const [u] = from.splice(i, 1), d = JSON.parse(u.d); to.push({id: r.id, d: snap()}); S.album.tracks = d.t; r.segments = d.s; changed(); }
  const near = () => { let b = null; r.segments.forEach((s, i) => ['start', 'end'].forEach(k => { const d = Math.abs(s[k] - pos()); if (!b || d < b.d) b = {d, i, k, t: s[k]}; })); return b; };
  function quiet() {
    const b = near(); if (!b || b.d > 3) return toast('Den Abspielpunkt zuerst neben eine Schnittmarke setzen.');
    const t = W.quietest(b.t); begin(); r.segments.forEach(s => { if (Math.abs(s.start - b.t) < .002 && t < s.end - .1) { s.start = t; s.sure = true; } if (Math.abs(s.end - b.t) < .002 && t > s.start + .1) { s.end = t; s.sure = true; } }); changed(); seek(t);
  }
  const detect = guard(async (useTracks, keep) => {
    await flush(); const seg = await api(A(`/recordings/${r.id}/detect`), 'POST', {use_tracks: useTracks, keep_gaps: keep});
    begin(); r.segments = seg; if (seg.length) trackFor(r, seg.length - 1); W.view(0, W.dur); changed();
    const u = seg.filter(s => !s.sure).length; toast(`${seg.length} Titel gefunden` + (u ? `, davon ${u} bitte prüfen` : ''));
  });
  const onkey = e => {
    if ($('#dlg').open || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'checkbox' && e.target.type !== 'range') return;
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && k === 'z' && !cleaning) { e.preventDefault(); e.shiftKey ? hist(S.redo, S.undo) : hist(S.undo, S.redo); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (k === ' ') { e.preventDefault(); e.stopPropagation(); e.target.blur?.(); toggle(); } else if (k === 'arrowleft' || k === 'arrowright') { if (e.target.type === 'range') return; e.preventDefault(); seek(pos() + (k === 'arrowleft' ? -1 : 1) * (e.shiftKey ? .1 : 5)); }
    else if (k === '+') W.zoom(.5); else if (k === '-') W.zoom(2);
    else if (!cleaning && k === 's') split(); else if (!cleaning && k === 'q') quiet();
  };
  addEventListener('keydown', onkey, true); leave.push(() => removeEventListener('keydown', onkey, true));

  // Titeltabelle
  let inputs = [];
  const times = () => inputs.forEach(([a, b, l], i) => { const s = r.segments[i]; if (s) { a.value = clock(s.start, 2); b.value = clock(s.end, 2); l.textContent = clock(s.end - s.start); } });
  function table() {
    const tr = tracksOf(r); inputs = [];
    const rows = r.segments.map((s, i) => {
      const t = tr[i], j = i && Math.abs(r.segments[i - 1].end - s.start) < .002;
      const edge = k => h('input', {cls: 'num', 'aria-label': k === 'start' ? 'Beginn' : 'Ende', onchange: e => {
        const v = unclock(e.target.value), p = r.segments[i - 1], n = r.segments[i + 1], old = s[k];
        const ok = v != null && (k === 'start' ? v < s.end - .1 && (!p || v >= (j ? p.start + .1 : p.end)) : v > s.start + .1 && v <= r.duration + .01 && (!n || v <= (Math.abs(n.start - old) < .002 ? n.end - .1 : n.start)));
        if (!ok) { times(); return toast('Diese Zeit überschneidet sich mit einem anderen Titel.', true); }
        begin(); if (k === 'start' && j) p.end = v; if (k === 'end' && n && Math.abs(n.start - old) < .002) n.start = v; s[k] = v; s.sure = true; changed(); }});
      const a = edge('start'), b = edge('end'), l = h('span', {cls: 'num'}); inputs.push([a, b, l]);
      const off = t?.duration ? s.end - s.start - t.duration : 0;
      return h('tr', {cls: (s.sure === false ? 'check ' : '') + (i === W.sel ? 'cur' : '')}, h('td', {style: 'width:52px'}, t?.position || ''),
        h('td', {style: 'min-width:180px'}, h('input', {value: t?.title || '', 'aria-label': 'Titel', placeholder: 'Ohne Titel', onchange: e => { trackFor(r, i).title = e.target.value.trim(); save(); sync(); }})),
        h('td', {style: 'width:92px'}, a), h('td', {style: 'width:92px'}, b), h('td', {style: 'width:64px'}, l), h('td', {cls: 'num soft', style: 'width:110px'}, t?.duration ? clock(t.duration) + (Math.abs(off) > 4 + t.duration * .04 ? ` (${off > 0 ? '+' : '−'}${Math.round(Math.abs(off))} s)` : '') : ''),
        h('td', {style: 'white-space:nowrap;text-align:right'}, s.sure === false && h('span', {cls: 'small'}, 'Prüfen '), btn('Anfang', () => { W.center(s.start, 12); playFrom(j ? Math.max(0, s.start - 3) : s.start, s.start + 5); }, 'plain'), btn('Ende', () => { W.center(s.end, 12); playFrom(Math.max(s.start, s.end - 6), s.end + (r.segments[i + 1]?.start === s.end ? 2 : 0)); }, 'plain'),
          i ? btn('Verbinden', () => merge(i), 'plain', {title: 'Mit dem vorigen Titel verbinden'}) : btn('Verbinden', null, 'plain', {disabled: true})));
    });
    const miss = tr.slice(r.segments.length), hasList = tr.some(t => t.title || t.duration);
    let keep = localStorage.keep !== '0';
    below.replaceChildren(h('div', {cls: 'row', style: 'margin-bottom:14px'}, hasList && btn(`Nach Titelliste schneiden (${tr.length})`, () => detect(true, keep), 'main'), btn(hasList ? 'Nur nach Pausen suchen' : 'Titel automatisch finden', () => detect(false, keep), hasList ? '' : 'main'),
      check('Pausen zwischen den Titeln behalten', keep, v => { keep = v; localStorage.keep = v ? 1 : 0; })), 
      h('div', {cls: 'panel scroll'}, h('table', {}, h('thead', {}, h('tr', {}, ['', 'Titel', 'Beginn', 'Ende', 'Länge', 'Discogs', ''].map(x => h('th', {}, x)))), h('tbody', {}, rows)),
        miss.length ? h('p', {cls: 'small', style: 'margin:12px 0 0'}, `Noch ohne Bereich: ${miss.map(t => t.title || t.position).join(', ')}`) : ''),
      h('p', {cls: 'small soft', style: 'margin-top:12px;max-width:none'}, h('kbd', {}, 'Leertaste'), ' Abspielen  ', h('kbd', {}, 'S'), ' Teilen  ', h('kbd', {}, 'Q'), ' Nächste Marke auf die leiseste Stelle  ', h('kbd', {}, '←'), ' ', h('kbd', {}, '→'), ' 5 s springen, mit Umschalt 0,1 s  ', h('kbd', {}, 'Strg Z'), ' Rückgängig. Mausrad zoomt. Mit Alt löst sich eine Marke vom Nachbartitel.'));
    times();
  }

  // Säubern
  function stopPreview() { if (prev) { prev.pause(); URL.revokeObjectURL(prev.src); prev = null; state(); } }
  function cleanPanel() {
    const c = r.clean, box = h('div', {style: 'margin-top:14px'}), info = h('p', {cls: 'small soft', style: 'margin:10px 0 0'}, 'Die Vorschau spielt 15 Sekunden ab dem Abspielpunkt.');
    const slide = (k, l, min, max, step, fmt, hint) => { const o = h('span', {cls: 'num end', style: 'color:var(--ink)'}, fmt(c[k])); return h('div', {style: 'margin-bottom:16px'}, h('label', {}, h('div', {cls: 'row'}, h('b', {}, l), o), h('input', {type: 'range', min, max, step, value: c[k], oninput: e => { c[k] = +e.target.value; o.textContent = fmt(c[k]); save(); mark(); }})), h('div', {cls: 'small soft'}, hint)); };
    const status = h('div', {cls: 'small'}), ab = h('div', {cls: 'row', style: 'margin-top:12px'});
    const PK = ['declick', 'rumble', 'hum', 'hiss', 'floor'];
    function mark() {
      stale = r.cleaned && PK.some(k => r.cleaned.params[k] !== c[k]);
      status.replaceChildren(!r.cleaned ? 'Diese Seite ist noch im Original.' : stale ? 'Die Einstellungen haben sich seit dem letzten Säubern geändert.' : `Gesäubert, ${r.cleaned.clicks.toLocaleString('de')} Knackser repariert.`);
      ab.replaceChildren(...(r.cleaned ? [btn('Original', () => { source(false); mark(); }, 'chip', {'aria-pressed': String(!clean)}), btn('Gesäubert', () => { source(true); mark(); }, 'chip', {'aria-pressed': String(clean)}), check('Beim Export verwenden', r.use_clean, v => { r.use_clean = v; save(); })] : []));
    }
    const preview = diff => guard(async () => {
      stopPreview(); player.pause(); info.textContent = 'Vorschau wird berechnet …';
      const t = pos(), res = await api(A(`/recordings/${r.id}/preview`), 'POST', {start: t, clean: c, diff}); const b = await res.blob(); if (S.wave !== W) return;
      prev = new Audio(URL.createObjectURL(b)); prev.onended = stopPreview; await prev.play(); state(); info.textContent = `${diff ? 'Zu hören ist nur, was entfernt wird.' : 'Zu hören ist das gesäuberte Ergebnis.'} ${res.headers.get('X-Clicks')} Knackser in diesem Ausschnitt.`;
    });
    const run = guard(async e => {
      const b = e.currentTarget; b.disabled = true;
      try { await flush(); const x = await follow(await api(A(`/recordings/${r.id}/clean`), 'POST'), box, 'Säubern'); if (!x.here) return; await reload(); if (S.wave === W && S.step === 'klang') route(); else if (S.step === 'schnitt') route(); }
      finally { b.disabled = false; box.replaceChildren(); }
    });
    below.replaceChildren(h('div', {cls: 'cols'}, h('section', {cls: 'panel'},
      slide('declick', 'Knackser', 0, 10, 1, v => v ? v : 'Aus', 'Ab etwa 6 können harte Schlagzeuganschläge leiden.'), slide('rumble', 'Rumpeln', 0, 60, 5, v => v ? 'unter ' + v + ' Hz' : 'Aus', 'Entfernt Trittschall und Laufgeräusche unterhalb des Basses.'),
      slide('hiss', 'Rauschen', 0, 20, 1, v => v ? v + ' dB' : 'Aus', 'Sparsam einsetzen, sonst klingt es dumpf.'), slide('floor', 'Rauschpegel', -80, -30, 1, v => v + ' dB', 'Wie laut die leere Rille rauscht. Wirkt nur mit eingeschalteter Rauschminderung.'), check('Netzbrummen entfernen (50 Hz)', c.hum, v => { c.hum = v; save(); mark(); })),
    h('section', {cls: 'panel'}, h('h2', {}, 'Anhören und anwenden'), h('div', {cls: 'row'}, btn('Vorschau', preview(false)), btn('Nur das Entfernte', preview(true))), info, h('hr', {style: 'border:0;border-top:1px solid var(--line);margin:16px 0'}),
      status, ab, h('div', {cls: 'row', style: 'margin-top:14px'}, btn('Ganze Seite säubern', run, 'main'), S.album.recordings.length > 1 && btn('Einstellungen für alle Seiten', () => { S.album.recordings.forEach(x => { x.clean = {...c}; }); save(); toast('Auf alle Seiten übertragen'); })), box, h('p', {cls: 'small soft', style: 'margin:14px 0 0'}, 'Das Original bleibt immer erhalten.'))));
    mark();
  }

  main.append(head(null, cleaning ? next('export', 'Weiter zum Export') : next('klang', 'Weiter zum Säubern')),
    ready.length > 1 && h('div', {cls: 'tabs'}, ready.map(x => btn(`${x.sides.join('/') || '–'}  ${x.name}`, () => { S.rec = x.id; route(); }, 'chip', {'aria-pressed': String(x.id === r.id)}))) || '',
    h('div', {cls: 'deck'}, over, wave, h('div', {cls: 'bar'}, play, time, !cleaning && btn('Hier teilen', split), !cleaning && btn('Rückgängig', () => hist(S.undo, S.redo)), !cleaning && btn('Wiederholen', () => hist(S.redo, S.undo)), h('span', {cls: 'end'}), btn('Kleiner', () => W.zoom(2)), btn('Größer', () => W.zoom(.5)), btn('Ganze Seite', () => W.view(0, W.dur)))), below);
  cleaning ? cleanPanel() : table();
  guard(async () => { S.peaks[r.id] ||= await (await api(A(`/recordings/${r.id}/peaks`))).arrayBuffer(); W.load(S.peaks[r.id], r.block, r.sr, r.duration); sync(); })();
}

// ---------- 5 Export ----------
function pageExport() {
  const a = S.album, o = Object.assign({format: 'flac', bits: 24, rate: 0, quality: 320, normalize: 'album', target: -1, pattern: '{nr} - {titel}', to_music: false}, JSON.parse(localStorage.export || '{}'));
  const keep = () => { localStorage.export = JSON.stringify(o); draw(); }, set = (k, n) => v => { o[k] = n ? +v : v; keep(); };
  const opts = h('div'), box = h('div', {style: 'margin-top:14px'}), out = h('div'), list = [];
  a.recordings.filter(r => r.status === 'ready').forEach(r => { const tr = tracksOf(r); r.segments.forEach((s, i) => list.push({t: tr[i], s, r})); });
  const warn = [];
  if (!a.meta.artist || !a.meta.album) warn.push('Künstler oder Album fehlen noch.');
  const nt = list.filter(x => !x.t?.title).length; if (nt) warn.push(`${nt} Bereich${nt > 1 ? 'e haben' : ' hat'} noch keinen Titel.`);
  const un = list.filter(x => x.s.sure === false).length; if (un) warn.push(`${un} Schnittmarke${un > 1 ? 'n sind' : ' ist'} noch als „Prüfen“ gekennzeichnet.`);
  const used = a.recordings.filter(r => r.status === 'ready').reduce((n, r) => n + Math.min(r.segments.length, tracksOf(r).length), 0); if (used < a.tracks.length) warn.push(`${a.tracks.length - used} Titel der Liste haben keinen Bereich in einer Aufnahme.`);
  function draw() {
    const lossless = ['flac', 'alac', 'wav'].includes(o.format);
    opts.replaceChildren(h('div', {cls: 'meta'}, field('Format', select([['flac', 'FLAC'], ['alac', 'Apple Lossless'], ['wav', 'WAV'], ['mp3', 'MP3'], ['m4a', 'AAC']], o.format, set('format')), 'w3'),
      lossless ? field('Auflösung', select([[24, '24 Bit'], [16, '16 Bit']], o.bits, set('bits', 1)), 'w3') : field('Qualität', select([[320, '320 kbit/s'], [256, '256 kbit/s'], [192, '192 kbit/s'], ...(o.format === 'mp3' ? [[0, 'V0 (variabel)']] : [])], o.format === 'm4a' && !o.quality ? (o.quality = 256) : o.quality, set('quality', 1)), 'w3'),
      field('Abtastrate', select([[0, 'Wie Aufnahme'], [96000, 'Höchstens 96 kHz'], [48000, 'Höchstens 48 kHz'], [44100, 'Höchstens 44,1 kHz']], o.rate, set('rate', 1)), 'w3'), field('Lautstärke', select([['album', 'Ganzes Album auf −1 dB'], ['track', 'Jeden Titel auf −1 dB'], ['none', 'Unverändert']], o.normalize, set('normalize')), 'w3'),
      field('Dateiname', h('input', {value: o.pattern, onchange: e => { o.pattern = e.target.value.trim() || '{nr} - {titel}'; keep(); }}), 'w6')), h('p', {cls: 'small soft', style: 'margin-top:8px'}, 'Platzhalter: {nr} {titel} {kuenstler} {album} {jahr} {position} {platte}'), S.settings.music_dir ? check('In die Musikbibliothek auf dem Server kopieren', o.to_music, set('to_music')) : '');
  }
  const done = x => out.replaceChildren(x ? h('div', {style: 'margin-top:18px'}, h('p', {}, `${x.folder}: ${x.files.length} Dateien, ${(x.size / 1e6).toFixed(0)} MB` + (x.to_music ? '. Liegt auch in der Musikbibliothek.' : '')), h('a', {cls: 'btn main', href: `/api${A('/export.zip')}?v=${Date.now()}`}, 'ZIP herunterladen')) : '');
  const run = guard(async e => {
    const b = e.currentTarget; b.disabled = true; out.replaceChildren();
    try {
      await flush(); let j;
      try { j = await api(A('/export'), 'POST', o); } catch (x) { if (x.status !== 409 || !o.to_music || !/Musikbibliothek/.test(x.message)) throw x; if (!await confirmBox('Album überschreiben?', x.message + ' Gleichnamige Dateien werden ersetzt.', 'Überschreiben')) return; j = await api(A('/export'), 'POST', {...o, overwrite: true}); }
      const x = await follow(j, box, 'Export'); if (x.here && S.step === 'export') done(x.result);
    } finally { b.disabled = false; box.replaceChildren(); }
  });
  draw(); done(a.export); api('/settings').then(s => { S.settings = s; draw(); }).catch(() => {});
  main.append(head(), h('div', {cls: 'cols wide'}, h('section', {cls: 'panel'}, h('h2', {}, `${list.length} Titel, ${clock(list.reduce((n, x) => n + x.s.end - x.s.start, 0))}`),
    warn.length ? h('div', {style: 'margin-bottom:12px'}, warn.map(w => h('div', {cls: 'bad small'}, w))) : '', h('div', {cls: 'scroll'}, h('table', {}, h('tbody', {}, list.map((x, i) => h('tr', {}, h('td', {cls: 'num soft', style: 'width:40px'}, i + 1), h('td', {style: 'padding:7px 6px'}, x.t?.title || 'Ohne Titel', x.t?.artist && x.t.artist !== a.meta.artist ? h('span', {cls: 'soft'}, '  ' + x.t.artist) : ''), h('td', {cls: 'small soft'}, x.r.use_clean && x.r.cleaned ? 'Gesäubert' : 'Original'), h('td', {cls: 'num', style: 'text-align:right'}, clock(x.s.end - x.s.start)))))))),
  h('section', {cls: 'panel'}, h('h2', {}, 'Dateien erzeugen'), opts, h('div', {style: 'margin-top:16px'}, btn('Exportieren', run, 'main', {disabled: !list.length})), box, out)));
}
route();

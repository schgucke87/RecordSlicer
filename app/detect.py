"""Titelgrenzen finden: Pausen aus der Hüllkurve, abgeglichen mit Discogs-Laufzeiten."""
import numpy as np
from scipy.ndimage import median_filter

from .audio import ENV_RATE

SKIP_COST = 0.2   # je Sekunde Musik, die keinem Titel zugeordnet würde
MIN_TRACK = 20.0  # kürzere Titel nur, wenn Discogs es so sagt


def _gaps(env):
    """Kandidaten (Pausenbeginn, Pausenende, Güte, echte Pause?) und Aktivzeit."""
    e = median_filter(env, size=15, mode="nearest")  # Knackser in Pausen ignorieren
    n = len(e)
    real = e[e > -100]
    if not len(real):
        real = e
    floor = float(np.percentile(real, 0.5))
    music = float(np.median(real))
    thr = floor + min(10.0, max(2.0, 0.35 * (music - floor)))
    quiet = e < thr
    # lokaler Musikpegel: Median über 20 s, grob abgetastet
    grid = np.arange(0, n, ENV_RATE)
    loc = np.interp(np.arange(n), grid, [
        np.median(e[max(0, g - 500):g + 500]) for g in grid])
    active = np.concatenate([[0], np.cumsum(~quiet)]) / ENV_RATE

    edges = np.flatnonzero(np.diff(np.concatenate([[0], quiet.astype(int), [0]])))
    c = []
    for a, b in zip(edges[::2], edges[1::2]):
        length = (b - a) / ENV_RATE
        if length < 0.3:
            continue
        depth = max(loc[a:b].max(), music) - e[a:b].min()
        c.append((a, b, 6 * min(1, length / 1.5) * min(1, depth / 15), True))
    step = int(1.5 * ENV_RATE)
    for a in range(0, n, step):  # Ersatzkandidaten für nahtlose Übergänge
        i = a + int(np.argmin(e[a:a + step]))
        if not quiet[i]:
            c.append((i, i, 1.5 * float(np.clip((loc[i] - e[i]) / 20, 0, 1)), False))
    c += [(0, 0, 0.0, False), (n, n, 0.0, False)]
    c.sort(key=lambda t: (t[0], t[1]))
    gs, ge, sc, ok = (np.array(v) for v in zip(*c))
    return gs / ENV_RATE, ge / ENV_RATE, sc.astype(float), ok, active


def detect(env, tracks=None, keep_gaps=True):
    """tracks: [{'duration': s|None, 'side': 'A'}] in Reihenfolge, oder leer.

    Ergebnis: [{'start', 'end', 'sure'}]
    """
    env = np.asarray(env, dtype="float32")
    total = len(env) / ENV_RATE
    gs, ge, sc, ok, act = _gaps(env)

    def acts(t):
        return act[np.minimum((t * ENV_RATE).round().astype(int), len(act) - 1)]

    if not tracks:
        idx = [i for i in range(len(gs)) if ok[i] and sc[i] >= 3 and ge[i] - gs[i] >= 0.8]
        pairs, cur = [], next((i for i in idx if gs[i] < 0.5), 0)
        for i in idx:
            if gs[i] - ge[cur] >= MIN_TRACK:
                pairs.append((cur, i))
                cur = i
        last = len(gs) - 1
        if total - ge[cur] >= MIN_TRACK or not pairs:
            pairs.append((cur, last))
        return _segments(pairs, gs, ge, ok, total, keep_gaps, [True] * len(pairs))

    # Dynamische Programmierung: Titel j beginnt am Ende von Pause a, endet am
    # Anfang von Pause b. Nur beim Plattenwenden darf dazwischen etwas liegen.
    lo = gs[None, :] - ge[:, None]              # Länge ohne Pause [a, b]
    hi = ge[None, :] - ge[:, None]              # Länge mit Pause
    bad = lo <= 0.5
    a_s, a_e = acts(gs), acts(ge)
    start = 0.5 * sc - SKIP_COST * a_e          # erster Titel
    back, jump = [], []
    N = len(tracks)
    for j, t in enumerate(tracks):
        d = t.get("duration")
        if d:
            tol = 1.5 + 0.02 * d
            dev = np.maximum(0, np.maximum(lo - d, d - hi)) / tol
            pen = 2 * np.minimum(dev, 1) + 0.5 * dev
        else:
            pen = np.where(lo < MIN_TRACK, 8.0, 0.0)
        score = start[:, None] - pen
        score[bad] = -1e9
        back.append(score.argmax(0))
        end = score.max(0) + sc
        if j == N - 1:
            break
        if tracks[j + 1].get("side") != t.get("side"):
            # Wenden: von Pause g' zu späterer Pause g springen
            v = end + SKIP_COST * a_s
            best = np.maximum.accumulate(v)
            src = np.maximum.accumulate(np.where(v >= best, np.arange(len(v)), 0))
            start = best - SKIP_COST * a_e + 0.5 * sc
            jump.append(src)
        else:
            start = end
            jump.append(np.arange(len(end)))
    b = int(np.argmax(end - SKIP_COST * (act[-1] - a_s)))
    pairs = []
    for j in range(N - 1, -1, -1):
        a = int(back[j][b])
        pairs.append((a, b))
        if j:
            b = int(jump[j - 1][a])
    pairs.reverse()
    sure = []
    for (a, b), t in zip(pairs, tracks):
        d = t.get("duration")
        dev = max(0, gs[b] - ge[a] - d, d - (ge[b] - ge[a])) if d else 0
        sure.append(dev <= 4 + 0.04 * (d or 0) and gs[b] > ge[a])
    return _segments(pairs, gs, ge, ok, total, keep_gaps, sure)


def _segments(pairs, gs, ge, ok, total, keep_gaps, sure):
    out = []
    for k, (a, b) in enumerate(pairs):
        s = max(gs[a], ge[a] - 0.15)            # kleiner Vorlauf vor dem Einsatz
        joined = k + 1 < len(pairs) and pairs[k + 1][0] == b
        nxt = max(gs[b], ge[b] - 0.15)
        if joined and (keep_gaps or not ok[b]):
            e = nxt
        else:                                   # Ausklang nicht abschneiden
            e = min(nxt if joined else ge[b], gs[b] + (0.5 if joined else 1.0))
        first_ok = ok[a] or ge[a] < 1
        last_ok = ok[b] or gs[b] > total - 1
        out.append({"start": round(float(s), 3), "end": round(float(min(e, total)), 3),
                    "sure": bool(sure[k] and first_ok and last_ok)})
    return [s for s in out if s["end"] > s["start"]]

"""Knackser entfernen.

Musik lässt sich lokal gut durch ein autoregressives Modell vorhersagen, ein Knackser
nicht. Wo der Vorhersagefehler ausreißt, werden die Samples verworfen und so ersetzt,
dass der Fehler des Modells minimal wird (Least-Squares-AR-Interpolation).
"""
import numpy as np
from scipy.linalg import LinAlgError, solve_toeplitz
from scipy.signal import lfilter

MAX_MS = 4.0  # längere Störungen sind eher Schlagzeug als Knackser


def threshold(strength):
    return float(np.interp(strength, [1, 5, 10], [40, 14, 6]))


def _model(x, order):
    n = len(x)
    w = x * np.hanning(n)
    size = 1 << (2 * n - 1).bit_length()
    s = np.abs(np.fft.rfft(w, size)) ** 2
    r = np.fft.irfft(s)[:order + 1]
    if r[0] < 1e-12:
        return None
    r[0] *= 1 + 1e-9
    try:
        return np.concatenate([[1.0], -solve_toeplitz(r[:-1], r[1:])])
    except LinAlgError:
        return None


def _spans(e_f, e_b, thr, low, order, limit):
    """Störungen als (Anfang, Ende).

    Ausschläge über thr lösen aus, danach wächst die Stelle, solange der Fehler über
    low liegt. Der Vorwärtsfehler zeigt den Anfang, der Rückwärtsfehler das Ende.
    """
    hit = np.flatnonzero((e_f > thr) | (e_b > thr))
    if not len(hit):
        return
    weak = np.flatnonzero((e_f > low) | (e_b > low))
    for g in np.split(weak, np.flatnonzero(np.diff(weak) > 12) + 1):
        lo, hi = g[0], g[-1] + 1
        if not ((hit >= lo) & (hit < hi)).any():
            continue
        ff, bb = np.flatnonzero(e_f[lo:hi] > low), np.flatnonzero(e_b[lo:hi] > low)
        if len(ff) and len(bb) and ff[0] <= bb[-1]:
            lo, hi = lo + ff[0], lo + bb[-1] + 1
        lo, hi = lo - 2, hi + 2
        if hi - lo <= limit:
            yield lo, hi


def _merge(spans, lo, hi, limit):
    """Neue Stelle einfügen; überlappende zusammenfassen, solange sie kurz bleiben."""
    out = []
    for a, b in spans:
        if b < lo or a > hi:
            out.append((a, b))
        elif max(b, hi) - min(a, lo) <= limit:
            lo, hi = min(a, lo), max(b, hi)
        else:
            return spans
    return sorted([*out, (lo, hi)])


def declick(x, sr, strength):
    """x: 1-D float64. Liefert (Ergebnis, Anzahl reparierter Stellen)."""
    order = 180  # lang genug, um auch tiefe Töne über die Lücke zu tragen
    thr_k = threshold(strength)
    limit = int(sr * MAX_MS / 1000)
    n, hop, pad = len(x), int(sr * 0.05), max(int(sr * 0.0125), limit + 2 * order)
    y = np.asarray(x, dtype="float64").copy()
    count = 0
    for s in range(0, n, hop):
        a0, b0 = max(0, s - pad), min(n, s + hop + pad)
        if b0 - a0 < 8 * order:
            break
        seg = y[a0:b0]
        spans = []
        for it in range(4):
            # Knackser verfälschen das Modell. Darum abwechselnd reparieren und das
            # Modell aus dem reparierten Signal neu schätzen.
            a = _model(seg, order)
            if a is None:
                break
            if it < 2:
                ef = np.abs(lfilter(a, 1, seg))
                eb = np.abs(lfilter(a, 1, seg[::-1])[::-1])
                ef[:order] = 0
                eb[-order:] = 0
                sigma = max(np.median(ef) / 0.6745, 2e-6)
                for lo, hi in _spans(ef, eb, thr_k * sigma, 4 * sigma, order, limit):
                    # jede Stelle gehört genau zu dem Block, in dem sie beginnt
                    if s <= a0 + lo < s + hop and lo >= order and hi <= len(seg) - order:
                        spans = _merge(spans, lo, hi, limit)
            if not spans:
                break
            ac = np.correlate(a, a, "full")
            for lo, hi in spans:
                m = hi - lo
                known = seg[lo - order:hi + order].copy()
                known[order:-order] = 0
                col = np.zeros(m)
                k = min(m, order + 1)
                col[:k] = ac[order:order + k]
                try:
                    seg[lo:hi] = solve_toeplitz(col, -np.convolve(known, ac, "valid"))
                except LinAlgError:
                    pass
        count += len(spans)
    return y, count

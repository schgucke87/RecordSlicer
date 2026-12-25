"""Import, Wellenform, Restaurierung und Export. Alle Schwerarbeit macht ffmpeg."""
import multiprocessing
import os
import re
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt

from .declick import declick

ENV_RATE = 50  # Hüllkurvenwerte pro Sekunde


class AudioError(Exception):
    pass


def run_ffmpeg(args, duration=None, progress=None):
    """Startet ffmpeg und meldet den Fortschritt (0..1)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
           "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile("w+") as err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True)
        for line in p.stdout:
            m = re.match(r"out_time_us=(\d+)", line)
            if m and duration and progress:
                progress(min(1.0, int(m[1]) / 1e6 / duration))
        if p.wait():
            err.seek(0)
            raise AudioError(err.read()[-600:].strip() or "ffmpeg ist fehlgeschlagen")


def probe_duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def to_working_wav(src, dst, raw=None, progress=None):
    """Beliebige Quelle -> 24-Bit-WAV in Original-Abtastrate, höchstens Stereo."""
    pre = ["-f", "f32le", "-ar", str(raw["sr"]), "-ac", str(raw["ch"])] if raw else []
    dur = src.stat().st_size / (4 * raw["sr"] * raw["ch"]) if raw else probe_duration(src)
    run_ffmpeg([*pre, "-i", str(src), "-map", "0:a:0", "-af",
                "aformat=channel_layouts=mono|stereo", "-c:a", "pcm_s24le",
                "-rf64", "auto", str(dst)], dur, progress)


def analyse(wav, peaks_path, env_path):
    """Schreibt Spitzenwerte (int8: Lmin,Lmax,Rmin,Rmax je Block) und Hüllkurve in dB."""
    with sf.SoundFile(str(wav)) as f:
        sr, ch, frames = f.samplerate, f.channels, f.frames
        if frames < sr:
            raise AudioError("Die Aufnahme ist kürzer als eine Sekunde.")
        block = 512 if sr > 50000 else 256
        hop = sr // ENV_RATE
        # Rumpeln und Höhenrauschen sollen die Pausenerkennung nicht stören
        sos = butter(2, [150, min(7000, sr * 0.45)], "bandpass", fs=sr, output="sos")
        zi = np.zeros((sos.shape[0], 2))
        size = block * hop  # durch beide teilbar
        size *= max(1, (1 << 20) // size)
        env, peak = [], 0.0
        with open(peaks_path, "wb") as out:
            for x in f.blocks(size, dtype="float32", always_2d=True):
                peak = max(peak, float(np.abs(x).max()))
                st = x if ch == 2 else np.repeat(x[:, :1], 2, axis=1)
                n = -(-len(st) // block)
                p = np.zeros((n * block, 2), "float32")
                p[:len(st)] = st
                p = p.reshape(n, block, 2)
                mm = np.stack([p.min(1), p.max(1)], axis=2).reshape(n, 4)
                out.write(np.clip(np.round(mm * 127), -127, 127).astype("int8").tobytes())
                y, zi = sosfilt(sos, x.mean(1).astype("float64"), zi=zi)
                k = len(y) // hop
                if k:
                    env.append(np.sqrt((y[:k * hop].reshape(k, hop) ** 2).mean(1)))
    e = np.concatenate(env)
    np.save(env_path, (20 * np.log10(e + 1e-6)).astype("float32"))
    return {"sr": sr, "ch": ch, "frames": frames, "duration": frames / sr,
            "peak": peak, "block": block}


def clean_filters(p):
    """Einstellungen -> ffmpeg-Filterkette (ohne Entknacksen, das macht declick.py)."""
    f = []
    r = float(p.get("rumble") or 0)
    if r > 0:
        f.append(f"highpass=f={r:g}:poles=2")
    if p.get("hum"):
        f += [f"bandreject=f={h}:width_type=q:width=30" for h in (50, 100, 150)]
    h = float(p.get("hiss") or 0)
    if h > 0:
        f.append(f"afftdn=nr={h:g}:nf={float(p.get('floor') or -60):g}")
    return f


def render_range(src, params, a, b):
    """Gefilterte Samples [a, b) als float32-Array, zeitlich deckungsgleich zum Original."""
    with sf.SoundFile(str(src)) as f:
        sr, ch = f.samplerate, f.channels
        b = min(b, f.frames)
        pre = min(a, 2 * sr)  # Vorlauf: Filter einschwingen lassen
        f.seek(a - pre)
        x = f.read(b - a + pre + sr, dtype="float32", always_2d=True)
    clicks = 0
    strength = float(params.get("declick") or 0)
    if strength > 0:
        x = x.copy()
        for c in range(ch):
            y, k = declick(x[:, c].astype("float64"), sr, strength)
            x[:, c] = y
            clicks += k
    filters = clean_filters(params)
    if not filters:
        return x[pre:pre + b - a], clicks
    # afftdn verzögert um 25 ms, alle anderen Filter sind latenzfrei
    lag = sr // 40 if any(f.startswith("afftdn") for f in filters) else 0
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(sr),
         "-ac", str(ch), "-i", "pipe:0", "-af",
         ",".join(["aformat=sample_fmts=dblp", "apad=pad_dur=1", *filters]),
         "-f", "f32le", "pipe:1"], input=x.astype("<f4").tobytes(), capture_output=True)
    if r.returncode:
        raise AudioError(r.stderr[-600:].decode(errors="replace"))
    y = np.frombuffer(r.stdout, "<f4").reshape(-1, ch)[pre + lag:pre + lag + b - a]
    if len(y) != b - a:
        raise AudioError("Filter lieferte eine falsche Länge")
    return y, clicks


def is_active(params):
    return float(params.get("declick") or 0) > 0 or bool(clean_filters(params))


def clean(src, dst, params, progress=None):
    """Ganze Seite filtern; Blöcke laufen parallel auf allen Kernen."""
    if not is_active(params):
        raise AudioError("Es ist kein Filter eingeschaltet.")
    info = sf.info(str(src))
    step = 30 * info.samplerate
    starts = range(0, info.frames, step)
    workers = os.cpu_count() or 2
    clicks = 0
    with sf.SoundFile(str(dst), "w", info.samplerate, info.channels, "PCM_24",
                      format="RF64" if info.frames * info.channels * 3 > 4e9 else "WAV") as out, \
            ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
        for i in range(0, len(starts), workers):  # gruppenweise, damit der RAM klein bleibt
            jobs = [pool.submit(render_range, src, params, a, min(a + step, info.frames))
                    for a in starts[i:i + workers]]
            for j in jobs:
                y, k = j.result()
                clicks += k
                out.write(np.clip(y, -1, 1))
            if progress:
                progress(min(1, (i + workers) / len(starts)))
    return clicks


def peak_of(wav, start, end):
    m = 0.0
    with sf.SoundFile(str(wav)) as f:
        a, b = int(start * f.samplerate), int(end * f.samplerate)
        f.seek(min(a, f.frames))
        for x in f.blocks(1 << 18, frames=max(0, min(b, f.frames) - a), dtype="float32"):
            m = max(m, float(np.abs(x).max()))
    return m


FORMATS = {"flac": "flac", "mp3": "mp3", "m4a": "m4a", "alac": "m4a", "wav": "wav"}


def encode_segment(wav, dst, start, end, *, fmt, bits=24, rate=0, quality=320,
                   gain=1.0, fade_in=0.0, fade_out=0.0, progress=None):
    """Schneidet samplegenau [start, end) aus und kodiert."""
    with sf.SoundFile(str(wav)) as f:
        sr, ch = f.samplerate, f.channels
        a = max(0, round(start * sr))
        b = min(f.frames, round(end * sr))
        n = b - a
        if n <= 0:
            raise AudioError("Leerer Titelbereich")
        out_sr = int(rate) if rate and int(rate) < sr else sr
        af = []
        if fmt == "mp3" and out_sr > 48000:  # mehr kann MP3 nicht
            out_sr = 44100 if out_sr % 44100 == 0 else 48000
        if fmt == "m4a" and out_sr > 96000:
            out_sr = 88200 if out_sr % 44100 == 0 else 96000
        lossless = fmt in ("flac", "alac", "wav")
        if out_sr != sr or (lossless and bits == 16):
            opt = f"aresample={out_sr}"
            if lossless and bits == 16:
                opt += ":osf=s16:dither_method=triangular"
            af = ["-af", opt]
        codec = {
            "flac": ["-c:a", "flac", "-compression_level", "8", "-sample_fmt",
                     "s16" if bits == 16 else "s32"],
            "alac": ["-c:a", "alac", "-sample_fmt", "s16p" if bits == 16 else "s32p"],
            "wav": ["-c:a", "pcm_s16le" if bits == 16 else "pcm_s24le"],
            "mp3": ["-c:a", "libmp3lame", "-id3v2_version", "3",
                    *(["-q:a", "0"] if quality == 0 else ["-b:a", f"{quality}k"])],
            "m4a": ["-c:a", "aac", "-b:a", f"{quality or 256}k"],
        }[fmt]
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "f32le",
                 "-ar", str(sr), "-ac", str(ch), "-i", "pipe:0", *af, *codec, str(dst)],
                stdin=subprocess.PIPE, stderr=err)
            f.seek(a)
            pos, fi, fo = 0, int(fade_in * sr), int(fade_out * sr)
            try:
                for x in f.blocks(1 << 18, frames=n, dtype="float32", always_2d=True):
                    i = np.arange(pos, pos + len(x))
                    g = np.full(len(x), gain, "float32")
                    if fi and pos < fi:
                        g *= np.clip(i / fi, 0, 1)
                    if fo and pos + len(x) > n - fo:
                        g *= np.clip((n - i) / fo, 0, 1)
                    p.stdin.write((x * g[:, None]).astype("<f4").tobytes())
                    pos += len(x)
                    if progress:
                        progress(pos / n)
                p.stdin.close()
            except BrokenPipeError:
                pass
            if p.wait():
                err.seek(0)
                raise AudioError(err.read()[-600:].decode(errors="replace"))

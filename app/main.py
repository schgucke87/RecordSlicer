"""RecordSlicer: Server. Alles liegt als Dateien unter DATA_DIR, eine Datenbank gibt es nicht."""
import base64
import json
import os
import re
import secrets
import shutil
import threading
import time
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import audio, detect, discogs, tags

DATA = Path(os.environ.get("DATA_DIR", "data")).resolve()
MUSIC = Path(os.environ["MUSIC_DIR"]).resolve() if os.environ.get("MUSIC_DIR") else None
PASSWORD = os.environ.get("APP_PASSWORD", "")
ALBUMS = DATA / "albums"
ALBUMS.mkdir(parents=True, exist_ok=True)
SETTINGS = DATA / "settings.json"

app = FastAPI(title="RecordSlicer", docs_url=None, redoc_url=None, openapi_url=None)
lock = threading.RLock()
pool = ThreadPoolExecutor(2)
jobs: dict[str, dict] = {}

DEFAULT_CLEAN = {"declick": 3, "rumble": 20, "hum": False, "hiss": 0, "floor": -60}


@app.middleware("http")
async def guard(req: Request, call_next):
    if PASSWORD:
        ok = False
        h = req.headers.get("authorization", "")
        if h.startswith("Basic "):
            try:
                pw = base64.b64decode(h[6:]).split(b":", 1)[1]
                ok = secrets.compare_digest(pw, PASSWORD.encode())
            except (ValueError, IndexError):
                pass
        if not ok:
            return Response("Anmeldung nötig", 401, {"WWW-Authenticate": 'Basic realm="RecordSlicer"'})
    # Schreibzugriffe von fremden Webseiten abweisen
    if req.method != "GET" and req.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return Response("Fremder Ursprung", 403)
    r = await call_next(req)
    if not req.url.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.exception_handler(discogs.DiscogsError)
@app.exception_handler(audio.AudioError)
async def known_error(_, e):
    return JSONResponse({"detail": str(e)}, 502 if isinstance(e, discogs.DiscogsError) else 400)


# ---------- Ablage ----------

def write_json(path, d):
    t = path.with_suffix(".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    t.replace(path)


def adir(aid):
    if not re.fullmatch(r"[0-9a-f]{12}", aid) or not (ALBUMS / aid / "album.json").exists():
        raise HTTPException(404, "Album nicht gefunden")
    return ALBUMS / aid


def load(aid):
    with lock:
        return json.loads((adir(aid) / "album.json").read_text())


def save(a):
    with lock:
        write_json(ALBUMS / a["id"] / "album.json", a)


def rec_of(a, rid):
    for r in a["recordings"]:
        if r["id"] == rid:
            return r
    raise HTTPException(404, "Aufnahme nicht gefunden")


def patch_rec(aid, rid, **kw):
    with lock:
        a = load(aid)
        rec_of(a, rid).update(kw)
        save(a)
        return a


def settings():
    try:
        return json.loads(SETTINGS.read_text())
    except FileNotFoundError:
        return {}


def token():
    return os.environ.get("DISCOGS_TOKEN") or settings().get("discogs_token", "")


# ---------- Hintergrundaufgaben ----------

def start_job(kind, aid, fn, rid=None):
    j = {"id": uuid.uuid4().hex[:12], "kind": kind, "album": aid, "rec": rid,
         "state": "running", "progress": 0.0, "note": "", "result": None, "error": ""}
    with lock:
        for k in [k for k, v in jobs.items() if v["state"] != "running"][:-50]:
            del jobs[k]
        jobs[j["id"]] = j

    def work():
        try:
            j["result"] = fn(lambda p, note=None: j.update(progress=p, note=note or j["note"]))
            j["state"] = "done"
        except Exception as e:
            if not isinstance(e, audio.AudioError):
                traceback.print_exc()
            j.update(state="error", error=str(e) or type(e).__name__)
    pool.submit(work)
    return j


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    if jid not in jobs:
        raise HTTPException(404, "Aufgabe nicht gefunden")
    return jobs[jid]


def album_busy(aid):
    return any(j["album"] == aid and j["state"] == "running" for j in jobs.values())


# ---------- Einstellungen ----------

@app.get("/api/settings")
def get_settings():
    return {"has_token": bool(token()), "token_from_env": bool(os.environ.get("DISCOGS_TOKEN")),
            "music_dir": bool(MUSIC)}


@app.put("/api/settings")
async def put_settings(req: Request):
    t = str((await req.json()).get("discogs_token", "")).strip()
    if t and not re.fullmatch(r"[A-Za-z0-9]{20,80}", t):
        raise HTTPException(400, "Das sieht nicht wie ein Discogs-Token aus.")
    SETTINGS.touch(mode=0o600)
    SETTINGS.chmod(0o600)
    SETTINGS.write_text(json.dumps({"discogs_token": t}))
    return get_settings()


# ---------- Alben ----------

@app.get("/api/albums")
def list_albums():
    out = []
    for p in ALBUMS.glob("*/album.json"):
        a = json.loads(p.read_text())
        out.append({"id": a["id"], "created": a["created"], "artist": a["meta"].get("artist", ""),
                    "album": a["meta"].get("album", ""), "year": a["meta"].get("year", ""),
                    "cover": a.get("cover", 0), "recordings": len(a["recordings"]),
                    "tracks": len(a["tracks"]), "exported": a.get("exported", 0)})
    return sorted(out, key=lambda x: -x["created"])


@app.post("/api/albums")
def new_album():
    a = {"id": uuid.uuid4().hex[:12], "created": time.time(), "meta": {}, "tracks": [],
         "recordings": [], "cover": 0}
    (ALBUMS / a["id"]).mkdir()
    save(a)
    return a


@app.get("/api/albums/{aid}")
def get_album(aid: str):
    return load(aid)


META = ("artist", "album", "year", "genre", "style", "label", "catno", "country",
        "format", "release_id", "comment")


def clean_params(p):
    def num(k, lo, hi):
        try:
            return min(hi, max(lo, float(p.get(k, DEFAULT_CLEAN[k]))))
        except (TypeError, ValueError):
            return DEFAULT_CLEAN[k]
    return {"declick": num("declick", 0, 10), "rumble": num("rumble", 0, 80),
            "hum": bool(p.get("hum")), "hiss": num("hiss", 0, 24), "floor": num("floor", -80, -30)}


@app.put("/api/albums/{aid}")
async def put_album(aid: str, req: Request):
    """Übernimmt nur, was der Browser bearbeiten darf."""
    b = await req.json()
    with lock:
        a = load(aid)
        try:
            m = b["meta"]
            a["meta"] = {k: str(m.get(k) or "").strip()[:2000] for k in META}
            a["meta"]["compilation"] = bool(m.get("compilation"))
            a["tracks"] = [{
                "position": str(t.get("position") or "")[:20], "side": str(t.get("side") or "")[:4],
                "title": str(t.get("title") or "")[:500], "artist": str(t.get("artist") or "")[:500],
                "duration": float(t["duration"]) if t.get("duration") else None}
                for t in b["tracks"][:300]]
            new = {r["id"]: r for r in b["recordings"]}
            for r in a["recordings"]:
                if (n := new.get(r["id"])) is None:
                    continue
                r["name"] = str(n["name"])[:200]
                r["sides"] = [str(s)[:4] for s in n["sides"]]
                r["use_clean"] = bool(n.get("use_clean"))
                r["clean"] = clean_params(n.get("clean") or {})
                if r["status"] == "ready":
                    seg = [{"start": max(0.0, float(s["start"])),
                            "end": min(r["duration"], float(s["end"])),
                            "sure": bool(s.get("sure", True))} for s in n["segments"][:300]]
                    r["segments"] = [s for s in seg if s["end"] > s["start"]]
            order = {r["id"]: i for i, r in enumerate(b["recordings"])}
            a["recordings"].sort(key=lambda r: order.get(r["id"], 999))
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(400, f"Ungültige Albumdaten: {e!r}")
        save(a)
    return {"ok": True}


@app.delete("/api/albums/{aid}")
def del_album(aid: str):
    d = adir(aid)
    if album_busy(aid):
        raise HTTPException(409, "Für dieses Album läuft noch eine Aufgabe.")
    shutil.rmtree(d)
    return {"ok": True}


# ---------- Aufnahmen ----------

def next_side(a):
    used = {s for r in a["recordings"] for s in r["sides"]}
    known = list(dict.fromkeys(t["side"] for t in a["tracks"]))
    for s in known + [chr(65 + i) for i in range(26)]:
        if s not in used:
            return [s]
    return ["Z"]


def add_rec(aid, name, status):
    rid = uuid.uuid4().hex[:12]
    with lock:
        a = load(aid)
        a["recordings"].append({"id": rid, "name": name[:200], "status": status, "error": "",
                                "sides": next_side(a), "segments": [], "use_clean": False,
                                "clean": dict(DEFAULT_CLEAN), "cleaned": None})
        save(a)
    return rid


def convert(aid, rid, src, raw=None):
    d = ALBUMS / aid

    def fn(progress):
        try:
            audio.to_working_wav(src, d / f"{rid}.wav", raw, lambda p: progress(p * .7, "Umwandeln"))
            progress(.75, "Wellenform berechnen")
            info = audio.analyse(d / f"{rid}.wav", d / f"{rid}.peaks", d / f"{rid}.env.npy")
        except Exception as e:
            # Eine mitgeschnittene Aufnahme nie wegwerfen, sie ist nicht wiederholbar
            patch_rec(aid, rid, status="interrupted" if raw else "error", error=str(e)[-300:])
            if not raw:
                src.unlink(missing_ok=True)
            raise
        patch_rec(aid, rid, status="ready", error="", **info,
                  segments=[{"start": 0, "end": info["duration"], "sure": True}])
        src.unlink(missing_ok=True)
    return start_job("import", aid, fn, rid)


@app.post("/api/albums/{aid}/recordings")
async def upload(aid: str, name: str, req: Request):
    d = adir(aid)
    tmp = d / f"upload-{uuid.uuid4().hex}.part"
    try:
        with open(tmp, "wb") as f:
            async for chunk in req.stream():
                await run_in_threadpool(f.write, chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    rid = add_rec(aid, Path(name).stem, "busy")
    return convert(aid, rid, tmp)


@app.post("/api/albums/{aid}/live")
async def live_start(aid: str, req: Request):
    b = await req.json()
    sr, ch = int(b["sr"]), int(b["ch"])
    if not 8000 <= sr <= 384000 or ch not in (1, 2):
        raise HTTPException(400, "Ungültiges Aufnahmeformat")
    d = adir(aid)
    rid = add_rec(aid, "Aufnahme " + time.strftime("%d.%m. %H:%M"), "recording")
    (d / f"{rid}.raw").touch()
    patch_rec(aid, rid, raw={"sr": sr, "ch": ch})
    return {"id": rid}


@app.post("/api/albums/{aid}/live/{rid}/chunk")
async def live_chunk(aid: str, rid: str, offset: int, req: Request):
    """Position statt Anhängen: ein wiederholter Block überschreibt sich selbst."""
    d = adir(aid)
    if rec_of(load(aid), rid)["status"] != "recording":
        raise HTTPException(409, "Die Aufnahme ist bereits beendet.")
    body = await req.body()
    p = d / f"{rid}.raw"
    if offset < 0 or offset > p.stat().st_size:
        raise HTTPException(409, "Lücke im Datenstrom")
    with open(p, "r+b") as f:
        f.seek(offset)
        f.write(body)
    return {"ok": True}


@app.post("/api/albums/{aid}/live/{rid}/finish")
def live_finish(aid: str, rid: str):
    with lock:
        r = rec_of(load(aid), rid)
        if r["status"] not in ("recording", "interrupted"):
            raise HTTPException(409, "Die Aufnahme ist bereits beendet.")
        patch_rec(aid, rid, status="busy")
    return convert(aid, rid, adir(aid) / f"{rid}.raw", r["raw"])


@app.delete("/api/albums/{aid}/recordings/{rid}")
def del_rec(aid: str, rid: str):
    d = adir(aid)
    if album_busy(aid):
        raise HTTPException(409, "Für dieses Album läuft noch eine Aufgabe.")
    with lock:
        a = load(aid)
        r = rec_of(a, rid)
        a["recordings"].remove(r)
        save(a)
    for p in d.glob(f"{r['id']}.*"):
        p.unlink()
    return a


def ready(aid, rid):
    r = rec_of(load(aid), rid)
    if r["status"] != "ready":
        raise HTTPException(409, "Die Aufnahme ist noch nicht bereit.")
    return r


@app.get("/api/albums/{aid}/recordings/{rid}/peaks")
def peaks(aid: str, rid: str):
    r = ready(aid, rid)
    return FileResponse(adir(aid) / f"{r['id']}.peaks", media_type="application/octet-stream")


@app.get("/api/albums/{aid}/recordings/{rid}/audio")
def get_audio(aid: str, rid: str, clean: int = 0):
    r = ready(aid, rid)
    if clean and not r["cleaned"]:
        raise HTTPException(404, "Noch keine gesäuberte Fassung")
    return FileResponse(adir(aid) / f"{r['id']}{'.clean' if clean else ''}.wav", media_type="audio/wav")


@app.post("/api/albums/{aid}/recordings/{rid}/detect")
async def find_tracks(aid: str, rid: str, req: Request):
    b = await req.json()
    a, r = load(aid), ready(aid, rid)
    tr = [t for t in a["tracks"] if t["side"] in r["sides"]] if b.get("use_tracks", True) else []
    env = np.load(adir(aid) / f"{r['id']}.env.npy")
    return await run_in_threadpool(detect.detect, env, tr, bool(b.get("keep_gaps", True)))


@app.post("/api/albums/{aid}/recordings/{rid}/preview")
async def preview(aid: str, rid: str, req: Request):
    """Kurzer Ausschnitt: gesäubert oder nur das, was entfernt wurde."""
    b = await req.json()
    r = ready(aid, rid)
    src = adir(aid) / f"{r['id']}.wav"
    params = clean_params(b.get("clean") or {})
    sr = r["sr"]
    a = int(min(max(0, float(b.get("start", 0))), max(0, r["duration"] - 1)) * sr)
    e = min(r["frames"], a + 15 * sr)

    def fn():
        y, clicks = audio.render_range(src, params, a, e)
        if b.get("diff"):
            with sf.SoundFile(str(src)) as f:
                f.seek(a)
                y = f.read(e - a, dtype="float32", always_2d=True) - y
        out = adir(aid) / f"preview-{uuid.uuid4().hex}.tmp"
        sf.write(str(out), np.clip(y, -1, 1), sr, subtype="PCM_24", format="WAV")
        data = out.read_bytes()
        out.unlink()
        return data, clicks
    data, clicks = await run_in_threadpool(fn)
    return Response(data, media_type="audio/wav", headers={"X-Clicks": str(clicks)})


@app.post("/api/albums/{aid}/recordings/{rid}/clean")
def do_clean(aid: str, rid: str):
    r = ready(aid, rid)
    if any(j["rec"] == rid and j["state"] == "running" for j in jobs.values()):
        raise HTTPException(409, "Diese Seite wird gerade schon gesäubert.")
    d, params = adir(aid), r["clean"]

    def fn(progress):
        tmp = d / f"{r['id']}.clean.part"
        try:
            n = audio.clean(d / f"{r['id']}.wav", tmp, params, progress)
            tmp.replace(d / f"{r['id']}.clean.wav")
        finally:
            tmp.unlink(missing_ok=True)
        patch_rec(aid, rid, cleaned={"params": params, "clicks": n, "at": time.time()}, use_clean=True)
        return {"clicks": n}
    return start_job("clean", aid, fn, rid)


# ---------- Discogs und Cover ----------

@app.get("/api/discogs/search")
async def d_search(q: str, vinyl: int = 1, page: int = 1):
    if not token() and not discogs.parse_ref(q):
        raise HTTPException(400, "Für die Suche braucht Discogs ein Token. Bitte in den Einstellungen eintragen.")
    return await discogs.search(token(), q, bool(vinyl), page)


@app.get("/api/discogs/release/{rid}")
async def d_release(rid: int):
    return await discogs.release(token(), rid)


def store_cover(aid, data):
    if not tags.image_mime(data):
        raise HTTPException(400, "Bitte ein JPEG- oder PNG-Bild verwenden.")
    if len(data) > 15_000_000:  # FLAC-Bildblöcke fassen höchstens 16 MB
        raise HTTPException(400, "Das Bild ist größer als 15 MB.")
    with lock:
        a = load(aid)
        (adir(aid) / "cover").write_bytes(data)
        a["cover"] = int(time.time() * 1000)
        save(a)
    return {"cover": a["cover"]}


@app.post("/api/albums/{aid}/cover")
async def put_cover(aid: str, req: Request, url: str = ""):
    adir(aid)
    return store_cover(aid, await discogs.image(token(), url) if url else await req.body())


@app.get("/api/albums/{aid}/cover")
def get_cover(aid: str):
    p = adir(aid) / "cover"
    if not p.exists():
        raise HTTPException(404, "Kein Cover")
    b = p.read_bytes()
    return Response(b, media_type=tags.image_mime(b), headers={"Cache-Control": "max-age=31536000"})


# ---------- Export ----------

def safe(s):
    s = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", s).strip().rstrip(". ")
    s = s.encode()[:180].decode(errors="ignore").strip()
    return "_" if s in ("", ".", "..") else s


def plan(a):
    """Bereiche den Titeln zuordnen: der n-te Bereich ist der n-te Titel der Seite."""
    out = []
    for r in a["recordings"]:
        if r["status"] != "ready":
            continue
        tr = [t for t in a["tracks"] if t["side"] in r["sides"]]
        for i, s in enumerate(r["segments"]):
            t = tr[i] if i < len(tr) else {"title": "", "artist": "", "position": "", "side": ""}
            nxt = r["segments"][i + 1] if i + 1 < len(r["segments"]) else None
            prev = r["segments"][i - 1] if i else None
            out.append({"rec": r, "seg": s, "t": t,
                        "join_in": bool(prev and abs(prev["end"] - s["start"]) < .002),
                        "join_out": bool(nxt and abs(nxt["start"] - s["end"]) < .002)})
    # Zwei Seiten je Platte: A/B = 1, C/D = 2 ...
    letters = [x["t"]["side"] for x in out]
    by_letter = all(re.fullmatch(r"[A-Z]", s) for s in letters)
    for i, x in enumerate(out, 1):
        x["no"] = i
        x["disc"] = (ord(x["t"]["side"]) - 65) // 2 + 1 if by_letter else 1
    return out


@app.post("/api/albums/{aid}/export")
async def export(aid: str, req: Request):
    o = await req.json()
    fmt = o.get("format", "flac")
    if fmt not in audio.FORMATS:
        raise HTTPException(400, "Unbekanntes Format")
    bits = 16 if o.get("bits") == 16 else 24
    rate = int(o.get("rate") or 0)
    quality = int(o.get("quality", 320))
    if rate not in (0, 44100, 48000, 96000) or quality not in (0, 128, 192, 256, 320):
        raise HTTPException(400, "Ungültige Exporteinstellung")
    norm = o.get("normalize", "album")
    target = 10 ** (min(0.0, float(o.get("target", -1))) / 20)
    pattern = str(o.get("pattern") or "{nr} - {titel}")
    to_music = bool(o.get("to_music")) and MUSIC is not None
    a = load(aid)
    items = plan(a)
    if not items:
        raise HTTPException(400, "Es gibt noch keine Titel zum Exportieren.")
    if any(j["album"] == aid and j["kind"] == "export" and j["state"] == "running" for j in jobs.values()):
        raise HTTPException(409, "Der Export läuft bereits.")
    m, d = a["meta"], adir(aid)
    folder = safe(f"{m.get('artist') or 'Unbekannt'} - {m.get('album') or 'Ohne Titel'}"
                  + (f" ({m['year']})" if m.get("year") else ""))
    dest = MUSIC / safe(m.get("artist") or "Unbekannt") / folder if to_music else None
    if dest and dest.exists() and any(dest.iterdir()) and not o.get("overwrite"):
        raise HTTPException(409, f"„{folder}“ gibt es in der Musikbibliothek schon.")
    cover = (d / "cover").read_bytes() if (d / "cover").exists() else None

    def src(x):
        r = x["rec"]
        return d / (f"{r['id']}.clean.wav" if r["use_clean"] and r["cleaned"] else f"{r['id']}.wav")

    def fn(progress):
        tmp = d / "export.part"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        peaks_ = []
        if norm in ("album", "track"):
            for x in items:
                progress(0, "Pegel messen")
                peaks_.append(audio.peak_of(src(x), x["seg"]["start"], x["seg"]["end"]))
        multi = len({x["disc"] for x in items}) > 1
        discs = max(x["disc"] for x in items)
        names = set()
        for i, x in enumerate(items):
            t, s = x["t"], x["seg"]
            title = t["title"] or f"Titel {x['no']}"
            progress(i / len(items), title)
            pk = (max(peaks_) if norm == "album" else peaks_[i]) if peaks_ else 0
            vals = {"nr": f"{x['no']:02d}", "titel": title, "position": t["position"],
                    "kuenstler": t["artist"] or m.get("artist", ""), "album": m.get("album", ""),
                    "jahr": m.get("year", ""), "platte": str(x["disc"]) if multi else ""}
            name = safe(re.sub(r"\{(\w+)\}", lambda k: vals.get(k[1], k[0]), pattern))
            if name.lower() in names:
                name = f"{name} ({x['no']})"
            names.add(name.lower())
            out = tmp / f"{name}.{audio.FORMATS[fmt]}"
            audio.encode_segment(
                src(x), out, s["start"], s["end"], fmt=fmt, bits=bits, rate=rate, quality=quality,
                gain=target / pk if pk > 1e-4 else 1.0,
                fade_in=0 if x["join_in"] else .02, fade_out=0 if x["join_out"] else .4,
                progress=lambda p: progress((i + p) / len(items)))
            tags.write(out, m, {"title": title, "artist": t["artist"], "position": t["position"],
                                "no": x["no"], "total": len(items), "disc": x["disc"],
                                "discs": discs}, cover)
        if cover:
            (tmp / ("cover.png" if tags.image_mime(cover) == "image/png" else "cover.jpg")).write_bytes(cover)
        progress(1, "Verpacken")
        files = sorted(tmp.iterdir())
        with zipfile.ZipFile(d / "export.zip.part", "w", zipfile.ZIP_STORED) as z:
            for f in files:
                z.write(f, f"{folder}/{f.name}")
        (d / "export.zip.part").replace(d / "export.zip")
        if dest:
            dest.mkdir(parents=True, exist_ok=True)
            for f in files:
                shutil.copyfile(f, dest / f.name)
        res = {"folder": folder, "files": [f.name for f in files], "to_music": bool(dest),
               "size": (d / "export.zip").stat().st_size}
        shutil.rmtree(tmp)
        with lock:
            b = load(aid)
            b["exported"], b["export"] = time.time(), res
            save(b)
        return res
    return start_job("export", aid, fn)


@app.get("/api/albums/{aid}/export.zip")
def get_zip(aid: str):
    p = adir(aid) / "export.zip"
    if not p.exists():
        raise HTTPException(404, "Noch nichts exportiert")
    return FileResponse(p, filename=load(aid)["export"]["folder"] + ".zip")


# Nach einem Neustart laufen keine Aufgaben mehr: hängende Zustände auflösen
for _p in ALBUMS.glob("*/album.json"):
    _a = json.loads(_p.read_text())
    _hit = False
    for _r in _a["recordings"]:
        if _r["status"] in ("busy", "recording"):
            _raw = (_p.parent / f"{_r['id']}.raw").exists()
            _r["status"] = "interrupted" if _raw else "error"
            _r["error"] = "" if _raw else "Der Import wurde durch einen Neustart unterbrochen."
            _hit = True
    if _hit:
        write_json(_p, _a)
    for _f in _p.parent.glob("upload-*.part"):
        _f.unlink()

app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "static", html=True))

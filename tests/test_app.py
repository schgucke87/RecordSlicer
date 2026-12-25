import io
import os
import tempfile
import time
import zipfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["MUSIC_DIR"] = tempfile.mkdtemp()
os.environ["DISCOGS_TOKEN"] = "x" * 40

import httpx
import mutagen
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app import audio, detect, discogs, main

SR = 44100
JPG = b"\xff\xd8\xff\xe0" + b"0" * 100
RELEASE = {
    "id": 42, "title": "Testplatte", "year": 1979, "country": "Germany", "master_id": 7,
    "artists": [{"name": "Die Band (2)", "join": "&"}, {"name": "Gast", "anv": "DJ Gast"}],
    "labels": [{"name": "Label (3)", "catno": "ABC 123"}], "genres": ["Rock", "Folk, World, & Country"],
    "styles": ["Krautrock"], "formats": [{"name": "Vinyl", "descriptions": ["LP", "Album"]}],
    "images": [{"type": "primary", "uri": "https://i.discogs.com/a.jpg"}],
    "tracklist": [
        {"type_": "heading", "title": "Seite Eins", "position": "", "duration": ""},
        {"type_": "track", "position": "A1", "title": "Erstes", "duration": "0:40"},
        {"type_": "track", "position": "A2", "title": "Zweites", "duration": ""},
        {"type_": "index", "position": "", "title": "Suite", "duration": "", "sub_tracks": [
            {"type_": "track", "position": "B1", "title": "Teil 1", "duration": "0:30"},
            {"type_": "track", "position": "B2", "title": "Teil 2", "duration": "0:35"}]}]}


def handler(req):
    p = req.url.path
    if p == "/releases/42":
        return httpx.Response(200, json=RELEASE)
    if p == "/masters/7":
        return httpx.Response(200, json={"main_release": 42, "tracklist": [
            {"type_": "track", "position": "A2", "title": "Zweites", "duration": "0:50"}]})
    if p == "/database/search":
        return httpx.Response(200, json={"pagination": {"pages": 1}, "results": [
            {"id": 42, "title": "Die Band - Testplatte", "format": ["Vinyl", "LP"], "label": ["Label"],
             "barcode_query": req.url.params.get("barcode")}]})
    if req.url.host == "i.discogs.com":
        return httpx.Response(200, content=JPG, headers={"content-type": "image/jpeg"})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def fake_discogs(monkeypatch):
    monkeypatch.setattr(discogs, "_client", lambda t: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))


@pytest.fixture
def c():
    return TestClient(main.app)


def side(durs, gap=2.0, lead=3.0, tail=4.0, sr=SR, seed=0, noise=.001):
    """Synthetische Plattenseite. Rückgabe: Signal, [(Anfang, Ende)]."""
    r = np.random.default_rng(seed)
    parts, pos, t = [np.zeros(int(lead * sr))], [], lead
    for k, d in enumerate(durs):
        n = int(d * sr)
        s = np.arange(n) / sr
        x = sum(.08 * np.sin(2 * np.pi * f * s) for f in (220 + 30 * k, 440 + 7 * k, 1500))
        x = x * (.6 + .4 * np.sin(2 * np.pi * s / 7)) + .03 * r.normal(size=n)
        parts.append(x * np.minimum(1, np.minimum(s / .02, (d - s) / 1.0)))
        pos.append((t, t + d))
        t += d
        g = gap if k < len(durs) - 1 else tail
        parts.append(np.zeros(int(g * sr)))
        t += g
    x = np.concatenate(parts)
    x = np.stack([x, x * .9], 1) + r.normal(size=(len(x), 2)) * noise
    return x.astype("float32"), pos


def wait(c, j):
    for _ in range(600):
        j = c.get(f"/api/jobs/{j['id']}").json()
        if j["state"] != "running":
            assert j["state"] == "done", j["error"]
            return j
        time.sleep(.05)
    raise AssertionError("Zeitüberschreitung")


def wav_bytes(x, sr=SR):
    b = io.BytesIO()
    sf.write(b, x, sr, format="WAV", subtype="PCM_24")
    return b.getvalue()


def env_of(x, tmp_path, sr=SR):
    sf.write(tmp_path / "a.wav", x, sr, subtype="PCM_24")
    audio.analyse(tmp_path / "a.wav", tmp_path / "p", tmp_path / "e.npy")
    return np.load(tmp_path / "e.npy")


def check(segs, pos, tol=.6):
    assert len(segs) == len(pos), segs
    for s, (a, _) in zip(segs, pos):
        assert abs(s["start"] - a) < tol, (segs, pos)


def test_detect_without_list(tmp_path):
    x, pos = side([40, 30, 55])
    check(detect.detect(env_of(x, tmp_path)), pos)


def test_detect_with_inexact_durations(tmp_path):
    x, pos = side([40, 30, 55, 25])
    segs = detect.detect(env_of(x, tmp_path), [
        {"duration": d, "side": "A"} for d in (42, 29, 58, 26)])
    check(segs, pos)
    assert all(s["sure"] for s in segs)
    assert segs[0]["end"] == segs[1]["start"]
    cut = detect.detect(env_of(x, tmp_path), [{"duration": None, "side": "A"}] * 4, keep_gaps=False)
    check(cut, pos)
    assert cut[0]["end"] < cut[1]["start"] - .5


def test_detect_ignores_break_inside_track(tmp_path):
    x, pos = side([30, 30, 40])  # Pause zwischen 1 und 2 gehört zum ersten Titel
    segs = detect.detect(env_of(x, tmp_path), [
        {"duration": 62, "side": "A"}, {"duration": 40, "side": "A"}])
    check(segs, [(pos[0][0], pos[1][1]), pos[2]])


def test_detect_segue_uses_durations_and_warns(tmp_path):
    x, pos = side([40, 50], gap=0)
    n = int((pos[0][1] - 1) * SR)  # Ausklang auffüllen: keine Pause mehr hörbar
    x[n:n + 2 * SR] = x[n - 2 * SR:n]
    segs = detect.detect(env_of(x, tmp_path), [
        {"duration": 40, "side": "A"}, {"duration": 50, "side": "A"}])
    check(segs, pos, 3)
    assert not segs[0]["sure"]


def test_detect_side_flip(tmp_path):
    a, pa = side([40, 30])
    b, pb = side([35, 45], seed=2)
    r = np.random.default_rng(5)
    thump = np.zeros((20 * SR, 2), "float32") + r.normal(size=(20 * SR, 2)).astype("float32") * .001
    for t in (4, 12):
        thump[t * SR:t * SR + SR // 2] += r.normal(size=(SR // 2, 2)).astype("float32") * .2
    x = np.concatenate([a, thump, b])
    off = (len(a) + len(thump)) / SR
    segs = detect.detect(env_of(x, tmp_path), [
        {"duration": d, "side": s} for d, s in ((40, "A"), (30, "A"), (35, "B"), (45, "B"))])
    check(segs, pa + [(s + off, e + off) for s, e in pb])
    assert segs[1]["end"] < pa[1][1] + 2


@pytest.mark.parametrize("sr", [44100, 96000])
def test_clean_keeps_timing_and_removes_clicks(tmp_path, sr):
    x, _ = side([31], sr=sr, noise=.0003)
    y = x.copy()
    r = np.random.default_rng(1)
    at = r.integers(5 * sr, 30 * sr, 60)
    for p in at:
        y[p:p + 12] += r.choice([-.5, .5])
    sf.write(tmp_path / "in.wav", y, sr, subtype="PCM_24")
    n = audio.clean(tmp_path / "in.wav", tmp_path / "out.wav", {"declick": 5, "hiss": 6})
    z, _ = sf.read(tmp_path / "out.wav", dtype="float32")
    assert len(z) == len(x) and n >= 100
    before = max(np.abs(y[p:p + 12] - x[p:p + 12]).max() for p in at)
    after = np.median([np.abs(z[p:p + 12] - x[p:p + 12]).max() for p in at])
    assert after < before / 4
    k = slice(12 * sr, 13 * sr)
    lags = np.fft.irfft(np.fft.rfft(z[k][:, 0]) * np.conj(np.fft.rfft(x[k][:, 0])))
    assert lags.argmax() == 0


def test_discogs_parsing(c):
    assert discogs.parse_ref("https://www.discogs.com/de/release/249504-Rick-Astley") == ("release", 249504)
    assert discogs.parse_ref("[m7]") == ("master", 7)
    assert discogs.parse_ref("Kraftwerk Autobahn") is None
    assert [discogs.side_of(p) for p in ("A1", "B", "AA2", "C2.a", "1-03", "5", "")] == \
        ["A", "B", "AA", "C", "", "", ""]
    r = c.get("/api/discogs/release/42").json()
    assert r["meta"]["artist"] == "Die Band & DJ Gast"
    assert r["meta"]["label"] == "Label"
    assert [t["title"] for t in r["tracks"]] == ["Erstes", "Zweites", "Suite: Teil 1", "Suite: Teil 2"]
    assert [t["duration"] for t in r["tracks"]] == [40, 50, 30, 35] and r["durations_borrowed"]
    assert c.get("/api/discogs/search", params={"q": "Die Band"}).json()["results"][0]["id"] == 42
    assert c.get("/api/discogs/search", params={"q": "m7"}).json()["results"][0]["id"] == 42
    a = c.post("/api/albums").json()["id"]
    assert c.post(f"/api/albums/{a}/cover", params={"url": "https://evil.example/x"}).status_code == 502


@pytest.mark.parametrize("fmt,ext", [("flac", "flac"), ("mp3", "mp3"), ("m4a", "m4a"),
                                     ("alac", "m4a"), ("wav", "wav")])
def test_whole_workflow(c, fmt, ext):
    a = c.post("/api/albums").json()
    aid = a["id"]
    x, pos = side([40, 50])
    wait(c, c.post(f"/api/albums/{aid}/recordings", params={"name": "Seite A.wav"}, content=wav_bytes(x)).json())
    rel = c.get("/api/discogs/release/42").json()
    a = c.get(f"/api/albums/{aid}").json()
    a.update(meta=rel["meta"], tracks=rel["tracks"])
    r = a["recordings"][0]
    assert r["sides"] == ["A"] and abs(r["duration"] - len(x) / SR) < .01
    assert c.put(f"/api/albums/{aid}", json=a).status_code == 200
    assert c.post(f"/api/albums/{aid}/cover", params={"url": rel["image"]}).status_code == 200
    segs = c.post(f"/api/albums/{aid}/recordings/{r['id']}/detect", json={}).json()
    check(segs, pos)
    r["segments"] = segs
    c.put(f"/api/albums/{aid}", json=a)
    u = f"/api/albums/{aid}/recordings/{r['id']}/audio"
    part = c.get(u, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and len(part.content) == 100
    o = {"format": fmt, "bits": 16, "to_music": fmt == "flac"}
    j = wait(c, c.post(f"/api/albums/{aid}/export", json=o).json())
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/albums/{aid}/export.zip").content))
    names = [n for n in z.namelist() if n.endswith(ext)]
    assert [n.split("/")[1] for n in names] == [f"01 - Erstes.{ext}", f"02 - Zweites.{ext}"]
    d = tempfile.mkdtemp()
    f = mutagen.File(z.extract(names[1], d))
    assert abs(f.info.length - (segs[1]["end"] - segs[1]["start"])) < .1
    txt = str(dict(f.tags))
    for want in ("Zweites", "Die Band & DJ Gast", "Testplatte", "1979", "ABC 123", "42", "A2"):
        assert want in txt, want
    if fmt == "flac":
        assert f["genre"] == ["Rock", "Folk, World, & Country"]
        assert f.info.bits_per_sample == 16 and f["tracknumber"] == ["2"] and f.pictures[0].data == JPG
        y, _ = sf.read(z.extract(names[0], d))
        y2, _ = sf.read(z.extract(names[1], d))
        assert 0.85 < max(abs(y).max(), abs(y2).max()) < .9
        assert len(y) + len(y2) == round(segs[1]["end"] * SR) - round(segs[0]["start"] * SR)
        assert c.post(f"/api/albums/{aid}/export", json=o).status_code == 409


def test_live_recording_survives_retry_and_restart(c):
    aid = c.post("/api/albums").json()["id"]
    x, _ = side([25])
    raw = x.astype("<f4").tobytes()
    rid = c.post(f"/api/albums/{aid}/live", json={"sr": SR, "ch": 2}).json()["id"]
    u = f"/api/albums/{aid}/live/{rid}"
    h = 8 * SR
    for o in (0, h, h, 2 * h):  # ein Block doppelt gesendet
        assert c.post(f"{u}/chunk", params={"offset": o}, content=raw[o:o + h]).status_code == 200
    assert c.post(f"{u}/chunk", params={"offset": 9 * h}, content=b"x").status_code == 409
    main.patch_rec(aid, rid, status="interrupted")
    wait(c, c.post(f"{u}/finish").json())
    r = c.get(f"/api/albums/{aid}").json()["recordings"][0]
    assert r["status"] == "ready" and r["frames"] == 3 * SR


def test_guards(c, monkeypatch):
    for u in ("/..%2fapp%2fmain.py", "/%2e%2e/app/main.py", "/api/albums/..%2f..%2fsettings.json"):
        assert c.get(u).status_code == 404
    assert c.get("/api/albums/ZZ").status_code == 404
    assert c.post("/api/albums", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert main.safe("../a/b:c?") == ".._a_b_c_" and main.safe("..") == "_"
    assert "x" * 40 not in c.get("/api/settings").text
    monkeypatch.setattr(main, "PASSWORD", "geheim")
    assert c.get("/api/albums").status_code == 401
    assert c.get("/api/albums", auth=("", "geheim")).status_code == 200

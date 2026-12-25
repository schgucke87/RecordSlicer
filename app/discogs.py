"""Discogs-Anbindung. Läuft über den Server, damit das Token nie im Browser landet."""
import re
from urllib.parse import urlparse

import httpx

API = "https://api.discogs.com"
UA = "RecordSlicer/1.0"


class DiscogsError(Exception):
    pass


def _client(token):
    h = {"User-Agent": UA, "Accept": "application/vnd.discogs.v2.plaintext+json"}
    if token:
        h["Authorization"] = f"Discogs token={token}"
    return httpx.AsyncClient(headers=h, timeout=20, follow_redirects=True)


async def _get(token, path, **params):
    try:
        async with _client(token) as c:
            r = await c.get(API + path, params=params)
    except httpx.HTTPError as e:
        raise DiscogsError(f"Discogs ist nicht erreichbar ({type(e).__name__}).")
    if r.status_code == 401:
        raise DiscogsError("Discogs verlangt ein gültiges Token. Bitte in den Einstellungen eintragen.")
    if r.status_code == 404:
        raise DiscogsError("Diesen Eintrag gibt es bei Discogs nicht.")
    if r.status_code == 429:
        raise DiscogsError("Zu viele Anfragen an Discogs. Bitte eine Minute warten.")
    if r.is_error:
        raise DiscogsError(f"Discogs meldet Fehler {r.status_code}.")
    try:
        return r.json()
    except ValueError:
        raise DiscogsError("Discogs hat keine lesbare Antwort geliefert.")


def parse_ref(q):
    """Release-/Master-Link oder [r123] erkennen -> ('release'|'master', id)"""
    m = re.search(r"discogs\.com/(?:[a-z_]+/)?(?:.*?/)?(release|master)/(\d+)", q)
    if m:
        return m[1], int(m[2])
    m = re.fullmatch(r"\s*\[?([rm])(\d+)\]?\s*", q)
    return ({"r": "release", "m": "master"}[m[1]], int(m[2])) if m else None


async def search(token, q, vinyl=True, page=1):
    ref = parse_ref(q)
    if ref:
        kind, rid = ref
        if kind == "master":
            rid = (await _get(token, f"/masters/{rid}"))["main_release"]
        r = await _get(token, f"/releases/{rid}")
        return {"pages": 1, "results": [{
            "id": rid, "title": f"{artists(r.get('artists'))} - {r.get('title', '')}",
            "year": r.get("year") or "", "country": r.get("country", ""),
            "label": ", ".join(x["name"] for x in r.get("labels", [])[:1]),
            "catno": ", ".join(x.get("catno", "") for x in r.get("labels", [])[:1]),
            "format": ", ".join(formats(r)), "thumb": r.get("thumb", "")}]}
    p = {"type": "release", "per_page": 30, "page": page}
    digits = re.sub(r"[\s-]", "", q)
    if re.fullmatch(r"\d{11,14}", digits):
        p["barcode"] = digits
    else:
        p["q"] = q
    if vinyl:
        p["format"] = "Vinyl"
    d = await _get(token, "/database/search", **p)
    return {"pages": d.get("pagination", {}).get("pages", 1), "results": [{
        "id": x["id"], "title": x.get("title", ""), "year": x.get("year", ""),
        "country": x.get("country", ""), "label": (x.get("label") or [""])[0],
        "catno": x.get("catno", ""),
        "format": ", ".join(dict.fromkeys(x.get("format") or [])),
        "thumb": x.get("thumb", "")} for x in d.get("results", [])]}


def formats(r):
    out = []
    for f in r.get("formats", []):
        out += [f.get("name", ""), *f.get("descriptions", [])]
    return [x for x in dict.fromkeys(out) if x]


def artists(lst):
    """Discogs-Künstlerliste -> Text; Namensvariante bevorzugt, '(2)'-Zähler entfernt."""
    out = ""
    for i, a in enumerate(lst or []):
        name = a.get("anv") or re.sub(r"\s\(\d+\)$", "", a.get("name", ""))
        out += name
        if i < len(lst) - 1:
            j = (a.get("join") or "").strip() or ","
            out += ", " if j == "," else f" {j} "
    return out


def seconds(s):
    p = (s or "").strip().split(":")
    if not all(x.isdigit() for x in p):
        return None
    n = 0
    for x in p:
        n = n * 60 + int(x)
    return n or None


def side_of(pos):
    """'A1'->'A', 'B'->'B', 'AA2'->'AA', 'C2.a'->'C', '1-03'/'5'->''"""
    m = re.match(r"\s*([A-Za-z]{1,2})(?=[\d.\-\s]|$)", pos or "")
    return m[1].upper() if m else ""


def flat_tracks(r):
    out = []

    def add(t, prefix="", inherit=None):
        art = artists(t.get("artists")) or inherit or ""
        title = t.get("title", "").strip()
        out.append({"position": t.get("position", ""), "side": side_of(t.get("position")),
                    "title": f"{prefix}: {title}" if prefix else title,
                    "artist": art, "duration": seconds(t.get("duration"))})

    for t in r.get("tracklist", []):
        kind = t.get("type_", "track")
        if kind == "heading":
            continue
        subs = [s for s in t.get("sub_tracks", []) if s.get("type_", "track") == "track"]
        if kind == "index" and subs:
            own = {s.get("position", "") for s in subs}
            # Eigene Laufzeit am Obertitel oder nur a/b-Unterteilung: ein Titel
            if seconds(t.get("duration")) or all(re.search(r"\d\.?[a-z]$", p) for p in own):
                m = dict(t)
                m["position"] = t.get("position") or re.sub(r"\.?[a-z]$", "", subs[0].get("position", ""))
                if not seconds(t.get("duration")):
                    ds = [seconds(s.get("duration")) for s in subs]
                    tot = sum(ds) if all(ds) else 0
                    m["duration"] = f"{tot // 60}:{tot % 60:02d}" if tot else ""
                add(m)
            else:
                for s in subs:
                    add(s, t.get("title", "").strip(), artists(t.get("artists")))
        else:
            add(t)
    return out


def _norm(s):
    return re.sub(r"[\W_]+", "", s.lower())


async def release(token, rid):
    r = await _get(token, f"/releases/{int(rid)}")
    tracks = flat_tracks(r)
    borrowed = False
    if any(not t["duration"] for t in tracks) and r.get("master_id"):
        # Fehlende Laufzeiten vom Master-Eintrag übernehmen, wenn die Titel passen
        try:
            m = flat_tracks(await _get(token, f"/masters/{r['master_id']}"))
            by = {_norm(t["title"]): t["duration"] for t in m if t["duration"]}
            for t in tracks:
                if not t["duration"] and by.get(_norm(t["title"])):
                    t["duration"] = by[_norm(t["title"])]
                    borrowed = True
        except DiscogsError:
            pass
    lab = (r.get("labels") or [{}])[0]
    imgs = r.get("images") or []
    img = next((i for i in imgs if i.get("type") == "primary"), imgs[0] if imgs else {})
    names = [a.get("name", "") for a in r.get("artists", [])]
    va = names == ["Various"]
    return {
        "meta": {
            "artist": "Various Artists" if va else artists(r.get("artists")),
            "album": r.get("title", ""), "year": str(r.get("year") or ""),
            "genre": "; ".join(r.get("genres", [])), "style": "; ".join(r.get("styles", [])),
            "label": re.sub(r"\s\(\d+\)$", "", lab.get("name", "")),
            "catno": "" if lab.get("catno", "").lower() == "none" else lab.get("catno", ""),
            "country": r.get("country", ""), "format": ", ".join(formats(r)),
            "release_id": str(r.get("id", rid)), "compilation": va},
        "tracks": tracks, "image": img.get("uri", ""), "durations_borrowed": borrowed}


async def image(token, url):
    u = urlparse(url)
    if u.scheme != "https" or not (u.hostname or "").endswith(".discogs.com"):
        raise DiscogsError("Bildadresse gehört nicht zu Discogs.")
    try:
        async with _client(token) as c:
            r = await c.get(url, headers={"Accept": "image/*"})
    except httpx.HTTPError:
        raise DiscogsError("Cover konnte nicht geladen werden.")
    if r.is_error or not r.headers.get("content-type", "").startswith("image/"):
        raise DiscogsError("Cover konnte nicht geladen werden.")
    return r.content

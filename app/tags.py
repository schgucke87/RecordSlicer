"""Metadaten in FLAC, MP3, M4A (AAC/ALAC) und WAV schreiben."""
from mutagen import id3
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE


def image_mime(b):
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def _split(s):
    return [x.strip() for x in (s or "").split(";") if x.strip()]


def write(path, m, t, cover=None):
    """m: Album-Metadaten, t: title, artist, no, total, disc, discs, position"""
    ext = path.suffix.lower()
    artist = t["artist"] or m.get("artist", "")
    extra = {"LABEL": m.get("label"), "CATALOGNUMBER": m.get("catno"),
             "RELEASECOUNTRY": m.get("country"), "MEDIA": "Vinyl",
             "DISCOGS_RELEASE_ID": m.get("release_id"), "VINYLTRACK": t["position"]}
    extra = {k: v for k, v in extra.items() if v}
    mime = image_mime(cover) if cover else None

    if ext == ".flac":
        f = FLAC(path)
        tags = {"TITLE": t["title"], "ARTIST": artist, "ALBUMARTIST": m.get("artist"),
                "ALBUM": m.get("album"), "DATE": m.get("year"), "GENRE": _split(m.get("genre")),
                "STYLE": _split(m.get("style")), "COMMENT": m.get("comment"),
                "TRACKNUMBER": str(t["no"]), "TRACKTOTAL": str(t["total"]),
                "DISCNUMBER": str(t["disc"]), "DISCTOTAL": str(t["discs"]), **extra}
        if m.get("compilation"):
            tags["COMPILATION"] = "1"
        for k, v in tags.items():
            if v:
                f[k] = v
        if mime:
            p = Picture()
            p.type, p.mime, p.data = 3, mime, cover
            f.add_picture(p)
        f.save()
    elif ext in (".mp3", ".wav"):
        f = MP3(path) if ext == ".mp3" else WAVE(path)
        if f.tags is None:
            f.add_tags()
        g = f.tags
        g.clear()

        def put(cls, v, **kw):
            if v:
                g.add(cls(encoding=1, text=v, **kw))
        put(id3.TIT2, t["title"]); put(id3.TPE1, artist); put(id3.TPE2, m.get("artist"))
        put(id3.TALB, m.get("album")); put(id3.TYER, m.get("year"))
        put(id3.TCON, "; ".join(_split(m.get("genre")))); put(id3.TPUB, m.get("label"))
        put(id3.TRCK, f"{t['no']}/{t['total']}"); put(id3.TPOS, f"{t['disc']}/{t['discs']}")
        put(id3.COMM, m.get("comment"), lang="deu", desc="")
        put(id3.TXXX, m.get("style"), desc="STYLE")
        if m.get("compilation"):
            put(id3.TCMP, "1")
        for k, v in extra.items():
            if k != "LABEL":
                put(id3.TXXX, v, desc=k)
        if mime:
            g.add(id3.APIC(encoding=0, mime=mime, type=3, desc="", data=cover))
        f.save(v2_version=3)
    elif ext == ".m4a":
        f = MP4(path)
        for k, v in {"\xa9nam": t["title"], "\xa9ART": artist, "aART": m.get("artist"),
                     "\xa9alb": m.get("album"), "\xa9day": m.get("year"),
                     "\xa9gen": "; ".join(_split(m.get("genre"))),
                     "\xa9cmt": m.get("comment")}.items():
            if v:
                f[k] = v
        f["trkn"] = [(t["no"], t["total"])]
        f["disk"] = [(t["disc"], t["discs"])]
        if m.get("compilation"):
            f["cpil"] = True
        if m.get("style"):
            extra["STYLE"] = m["style"]
        for k, v in extra.items():
            f[f"----:com.apple.iTunes:{k}"] = v.encode()
        if mime:
            f["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_PNG if mime == "image/png"
                                  else MP4Cover.FORMAT_JPEG)]
        f.save()

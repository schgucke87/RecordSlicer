# RecordSlicer

Vinyl-Aufnahmen im Browser schneiden, säubern und mit Discogs-Daten taggen.
So läuft es ab:

1. **Aufnahme**: Datei importieren (WAV, FLAC, AIFF, MP3 …) oder direkt über den Audio-Eingang aufnehmen
2. **Titelliste**: Suche bei Discogs nach Name, Barcode, Katalognummer oder Link; Cover inklusive
3. **Schneiden**: Titelgrenzen automatisch finden und auf der Wellenform nachziehen
4. **Säubern**: Knackser, Rumpeln, Rauschen, Netzbrummen; mit Vorschau und „Nur das Entfernte“
5. **Export**: FLAC, Apple Lossless, WAV, MP3 oder AAC mit Tags und Cover, als ZIP oder in die Musikbibliothek

Das Original wird nie verändert.

## Starten

    git clone https://github.com/schgucke87/RecordSlicer.git
    cd RecordSlicer
    docker compose up -d --build

Danach http://localhost:8000 öffnen. Unter „Einstellungen“ ein Discogs-Token eintragen
(https://www.discogs.com/settings/developers, „Generate new token“).

Ohne Docker (Python ab 3.11 und ffmpeg nötig):

    pip install -r requirements.txt
    uvicorn app.main:app --port 8000

## Unraid

Im Unraid-Terminal das Template laden:

    wget -O /boot/config/plugins/dockerMan/templates-user/my-RecordSlicer.xml \
      https://raw.githubusercontent.com/schgucke87/RecordSlicer/main/unraid/recordslicer.xml

Danach unter **Docker → Add Container** bei „Template“ **RecordSlicer** auswählen, Pfade prüfen
und **Apply** klicken. Die Dateien gehören `nobody:users` (99:100).

## Konfiguration (Umgebungsvariablen)

| Variable | Bedeutung |
|---|---|
| `DATA_DIR` | Ablage für Aufnahmen und Projekte, im Container `/data` |
| `MUSIC_DIR` | Musikbibliothek für den Export. In Docker reicht es, einen Ordner als `/music` einzubinden |
| `PUID`, `PGID`, `UMASK` | Benutzer, Gruppe und Rechte der Dateien (nur Docker; Standard 1000, 1000, 022) |
| `APP_PASSWORD` | Passwortschutz (Benutzername beliebig). Ohne ihn hat jeder im Netz Zugriff |
| `DISCOGS_TOKEN` | Alternative zum Eintrag in den Einstellungen |

## Gut zu wissen

- Aufnehmen im Browser geht nur über HTTPS oder `localhost`. Der Plattenspieler hängt an dem
  Rechner, auf dem der Browser läuft.
- Hinter einem Reverse Proxy muss das Upload-Limit hoch genug sein
  (nginx: `client_max_body_size 4g;`).
- Platzbedarf: eine Seite mit 22 Minuten braucht bei 96 kHz/24 Bit rund 760 MB, gesäubert noch
  einmal so viel.

## Tests

    pip install pytest && python -m pytest tests

## Lizenz

RecordSlicer steht unter der [GNU Affero General Public License, Version 3](LICENSE) (AGPL-3.0-only).
Wer eine geänderte Fassung weitergibt oder als Onlinedienst anbietet, muss deren Quellcode zugänglich
machen. Dazu bitte auch den Link „Quellcode“ in den Einstellungen anpassen (`static/app.js`).

Verwendete Software mit eigener Lizenz, unter anderem:

- [Mutagen](https://github.com/quodlibet/mutagen): GPL-2.0-or-later, schreibt die Tags
- [FFmpeg](https://ffmpeg.org): läuft als eigenes Programm. Das Docker-Image enthält das
  Debian-Paket (GPL), Quellcode unter https://packages.debian.org/source/trixie/ffmpeg
- libsndfile (über [python-soundfile](https://github.com/bastibe/python-soundfile)): LGPL-2.1-or-later

Titeldaten und Cover stammen von Discogs. Dieses Projekt steht in keiner Verbindung zu Discogs.

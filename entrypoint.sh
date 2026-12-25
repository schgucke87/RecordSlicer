#!/bin/sh
# Startet die App mit der gewünschten Benutzer-ID, damit Dateien auf den
# eingebundenen Ordnern dem richtigen Benutzer gehören (Unraid: 99:100).
set -e
PUID=${PUID:-1000}
PGID=${PGID:-1000}
umask "${UMASK:-022}"

# /music gibt es nur, wenn ein Ordner eingebunden ist
if [ -z "$MUSIC_DIR" ] && [ -d /music ]; then
  export MUSIC_DIR=/music
fi

if [ "$(id -u)" = 0 ]; then
  mkdir -p "$DATA_DIR"
  if [ "$(stat -c %u:%g "$DATA_DIR")" != "$PUID:$PGID" ]; then
    chown -R "$PUID:$PGID" "$DATA_DIR"
  fi
  export HOME=/tmp
  exec setpriv --reuid "$PUID" --regid "$PGID" --clear-groups "$@"
fi
exec "$@"

#!/usr/bin/env bash
# Serveur BRouter local pour tools/route.py.
#
#   tools/brouter.sh setup   # télécharge le moteur (GitHub) et les tuiles nécessaires (~1,5 Go)
#   tools/brouter.sh start   # lance le serveur sur 127.0.0.1:17777 (Java 11+)
#   tools/brouter.sh stop
#
# Les tuiles (segments4/*.rd5, 5°×5°) sont déduites des coordonnées présentes dans data/.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$ROOT/.cache/brouter"
VERSION="${BROUTER_VERSION:-1.7.10}"
PORT="${BROUTER_PORT:-17777}"
UA="tdf-history-map/0.1 (self-hosted routing)"
JAR="$DIR/dist/brouter-$VERSION/brouter-$VERSION-all.jar"

tiles() {
  python3 - "$ROOT" <<'EOF'
import math, sys
sys.path.insert(0, sys.argv[1] + "/tools")
from common import iter_editions
t = set()
for _, ed in iter_editions():
    for s in ed["stages"]:
        for p in [s.get("start"), s.get("finish")] + (s.get("via") or []):
            if p and p.get("lat") is not None:
                t.add((math.floor(p["lon"] / 5) * 5, math.floor(p["lat"] / 5) * 5))
for x, y in sorted(t):
    print(f"{'E' if x >= 0 else 'W'}{abs(x)}_{'N' if y >= 0 else 'S'}{abs(y)}.rd5")
EOF
}

case "${1:-}" in
  setup)
    mkdir -p "$DIR/dist" "$DIR/segments4" "$DIR/customprofiles"
    if [ ! -f "$JAR" ]; then
      curl -fL -A "$UA" -o "$DIR/dist/brouter-$VERSION.zip" \
        "https://github.com/abrensch/brouter/releases/download/v$VERSION/brouter-$VERSION.zip"
      (cd "$DIR/dist" && unzip -q -o "brouter-$VERSION.zip")
    fi
    for t in $(tiles); do
      [ -s "$DIR/segments4/$t" ] && continue
      echo "tuile $t"
      curl -fL -A "$UA" -o "$DIR/segments4/$t.part" "https://brouter.de/brouter/segments4/$t"
      mv "$DIR/segments4/$t.part" "$DIR/segments4/$t"
      sleep 3
    done
    ;;
  start)
    mkdir -p "$DIR/customprofiles"
    nohup java -Xmx2g -cp "$JAR" btools.server.RouteServer \
      "$DIR/segments4" "$DIR/dist/brouter-$VERSION/profiles2" "$DIR/customprofiles" "$PORT" 4 127.0.0.1 \
      > "$DIR/server.log" 2>&1 &
    echo $! > "$DIR/server.pid"
    echo "BRouter lancé (pid $(cat "$DIR/server.pid")) sur http://127.0.0.1:$PORT/brouter"
    ;;
  stop)
    [ -f "$DIR/server.pid" ] && kill "$(cat "$DIR/server.pid")" && rm -f "$DIR/server.pid" && echo "arrêté"
    ;;
  *)
    echo "usage : $0 setup|start|stop" >&2; exit 1 ;;
esac

#!/usr/bin/env bash
# Records the app part of the demo: starts the scripted demo model and the desktop app (with FreeCAD as
# its engine) in a fresh home folder, drives it with record.js, then stops both.
#
#   demo/record.sh FREECADCMD VOICE_DIR OUT_DIR
#
# VOICE_DIR is voice.py's output (durations.json paces the scenes). Needs Node with Playwright.
set -euo pipefail
FREECAD=$1 VOICE=$2 OUT=$3
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
DEMO_HOME=${DEMO_HOME:-/home/demo}   # shown in Settings ("Saved in ..."), so keep it tidy
APP_PORT=${APP_PORT:-8771}
MODEL_PORT=${MODEL_PORT:-8799}

rm -rf "$DEMO_HOME" "$OUT"
mkdir -p "$DEMO_HOME/.config/cad-copilot" "$OUT"
export HOME=$DEMO_HOME

python3 "$HERE/demo_model.py" --port "$MODEL_PORT" --config "$HOME/.config/cad-copilot/config.json" \
  > "$OUT/model.log" 2>&1 &
MODEL_PID=$!
sleep 1
(cd "$ROOT" && exec python3 -m cad_copilot --window none --freecad "$FREECAD" --port "$APP_PORT") \
  > "$OUT/app.log" 2>&1 &
APP_PID=$!
trap 'kill -INT $APP_PID 2>/dev/null; kill $MODEL_PID 2>/dev/null; wait 2>/dev/null' EXIT

for _ in $(seq 1 120); do grep -q "login?token" "$OUT/app.log" 2>/dev/null && break; sleep 1; done
URL=$(grep -o "http://127.0.0.1:$APP_PORT/login?token=[^ ]*" "$OUT/app.log")
NODE_PATH=${NODE_PATH:-$(npm root -g)} node "$HERE/record.js" "$URL" "$OUT" "$VOICE/durations.json"

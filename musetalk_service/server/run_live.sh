#!/bin/bash
# Start / stop the MuseTalk live avatar service on the VM (listens on 127.0.0.1:8765 only).
#   ~/audit/live/run_live.sh start [extra args]   -> background, log: ~/audit/live/server.log
#   ~/audit/live/run_live.sh stop | status | fg [extra args]
set -e
LIVE="$HOME/audit/live"; PIDF="$LIVE/server.pid"; LOG="$LIVE/server.log"
run() {
  cd "$HOME/avatar-service/MuseTalk"
  exec env -u LD_LIBRARY_PATH PYTHONPATH="$HOME/avatar-service/.venv-trt/lib/python3.10/site-packages:." \
    "$HOME/avatar-service/.venv/bin/python" -u "$LIVE/live_server.py" "$@"
}
case "${1:-status}" in
  start)  shift; if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then echo "already running (pid $(cat "$PIDF"))"; exit 0; fi
          ( run "$@" ) > "$LOG" 2>&1 < /dev/null & echo $! > "$PIDF"; echo "started pid $(cat "$PIDF"), log $LOG" ;;
  stop)   if [ -f "$PIDF" ]; then P="$(cat "$PIDF")"; kill "$P" 2>/dev/null || true
            for i in 1 2 3 4 5; do kill -0 "$P" 2>/dev/null || break; sleep 1; done
            kill -9 "$P" 2>/dev/null || true; rm -f "$PIDF"; echo stopped; else echo "not running"; fi
          pkill -9 -u "$USER" -f "$LIVE/sess_" 2>/dev/null || true; rm -rf "$LIVE"/sess_* ;;
  status) if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then echo "running (pid $(cat "$PIDF"))"; curl -s 127.0.0.1:8765/health; echo; else echo "not running"; fi ;;
  fg)     shift; run "$@" ;;
esac

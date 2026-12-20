#!/bin/sh
# POS service control. Usage: ./run.sh start|stop|status|restart
cd "$(dirname "$0")" || exit 1
PORT="${POS_PORT:-8766}"; PID=pos.pid; LOG=pos.log
case "$1" in
  start)
    if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then echo "already running pid $(cat "$PID")"; exit 0; fi
    POS_DB="$PWD/pos.db" nohup python3 app.py --port "$PORT" >>"$LOG" 2>&1 &
    echo $! > "$PID"; sleep 1
    curl -s -o /dev/null -w "started pid $(cat "$PID") http://127.0.0.1:$PORT/login -> %{http_code}\n" "http://127.0.0.1:$PORT/login" ;;
  stop)
    [ -f "$PID" ] && kill "$(cat "$PID")" 2>/dev/null && rm -f "$PID" && echo stopped || echo "not running" ;;
  status)
    if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then
      curl -s -o /dev/null -w "running pid $(cat "$PID") port $PORT -> %{http_code}\n" "http://127.0.0.1:$PORT/login"
    else echo "not running"; fi ;;
  restart) "$0" stop; "$0" start ;;
  *) echo "usage: $0 start|stop|status|restart"; exit 1 ;;
esac

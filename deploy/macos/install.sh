#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if [[ $(uname -s) != Darwin || $EUID == 0 ]]; then
  echo "Run from Terminal on macOS without sudo." >&2
  exit 1
fi

domain="gui/$EUID"
service="$domain/local.ab-lab"
plist="$HOME/Library/LaunchAgents/local.ab-lab.plist"
app="$(pwd -P)"
logs="$app/logs"

unload_agent() {
  if launchctl print "$service" >/dev/null 2>&1; then
    launchctl bootout "$service"
  fi
}

case "${1:-install}" in
  uninstall)
    unload_agent
    rm -f "$plist"
    echo "LaunchAgent removed. Files and database retained in $app."
    exit 0 ;;
  install) ;;
  *) echo "Usage: bash deploy/macos/install.sh [install|uninstall]" >&2; exit 2 ;;
esac

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ required")'
launchctl print "$domain" >/dev/null
if ! launchctl print "$service" >/dev/null 2>&1; then
  python3 - <<'PY'
import socket
with socket.socket() as sock:
    if sock.connect_ex(("127.0.0.1", 8000)) == 0:
        raise SystemExit("Port 8000 is in use. Stop the existing server first (Ctrl+C for run.sh).")
PY
fi

umask 077
mkdir -p "$logs" "$HOME/Library/LaunchAgents"
python3 -m venv "$app/.venv"
python="$app/.venv/bin/python"
"$python" -m pip install -r requirements.txt
tmp=$(mktemp "$HOME/Library/LaunchAgents/.ab-lab.XXXXXX")
trap 'rm -f "$tmp"' EXIT
"$python" - "$app" "$logs" "$tmp" <<'PY'
import plistlib
import sys
from pathlib import Path

app, logs, output = map(Path, sys.argv[1:])
config = plistlib.loads(Path("deploy/macos/local.ab-lab.plist").read_bytes())
config["ProgramArguments"][0] = str(app / config["ProgramArguments"][0])
config["WorkingDirectory"] = str(app)
config["EnvironmentVariables"] = {"AB_LAB_DB": str(app / "ab_lab.db")}
config["StandardOutPath"] = str(logs / "stdout.log")
config["StandardErrorPath"] = str(logs / "stderr.log")
output.write_bytes(plistlib.dumps(config))
PY
plutil -lint "$tmp"
unload_agent
mv -f "$tmp" "$plist"
launchctl enable "$service"
launchctl bootstrap "$domain" "$plist"
for attempt in {1..20}; do
  if curl --noproxy '*' -fs --max-time 1 http://127.0.0.1:8000/health | grep -q '"ok"'; then
    echo "AB Lab is ready at http://127.0.0.1:8000"
    exit 0
  fi
  sleep 1
done
echo "Startup failed. See $logs/stderr.log" >&2
tail -n 15 "$logs/stderr.log" >&2 || true
exit 1

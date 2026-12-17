#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if [[ $EUID == 0 ]]; then
  echo "Run as your regular user without sudo." >&2
  exit 1
fi
if ! systemctl --user show-environment >/dev/null; then
  echo "A Linux user session with systemd is required." >&2
  exit 1
fi
unit=ab-lab-edu.service
config="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
case "${1:-install}" in
  uninstall)
    if [[ -f "$config/$unit" ]]; then
      systemctl --user disable --now "$unit"
      rm -f "$config/$unit"
      systemctl --user daemon-reload
    fi
    exit 0 ;;
  install) ;;
  *) echo "Usage: bash deploy/linux/install.sh [install|uninstall]" >&2; exit 2 ;;
esac
if ! systemctl --user is-active --quiet "$unit"; then
  python3 - <<'PY'
import socket
with socket.socket() as sock:
    if sock.connect_ex(("127.0.0.1", 8000)) == 0:
        raise SystemExit("Port 8000 is in use. Stop the previous server first.")
PY
fi
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p "$config"
.venv/bin/python - "$config/$unit" <<'PY'
import sys
from pathlib import Path

project = str(Path.cwd())
if any(ch in project for ch in "\r\n\\") or project != project.strip():
    raise SystemExit("Unsupported project path")
template = Path("deploy/linux/ab-lab-edu.service").read_text()
Path(sys.argv[1]).write_text(template.replace("@PROJECT_DIR@", project.replace("%", "%%")))
PY
systemctl --user daemon-reload
systemctl --user enable "$unit"
systemctl --user restart "$unit"
systemctl --user status "$unit" --no-pager

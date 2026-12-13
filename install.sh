#!/usr/bin/env bash
# Installs Paplu so the service code is unreadable to the user (and to any Claude running as that user).
# Run once:  sudo ./install.sh     then DELETE this cloned folder.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
HUMAN="${SUDO_USER:?run with sudo, not as root directly}"
HERE="$(cd "$(dirname "$0")" && pwd)"
CODE=/opt/paplu
PY="$(command -v python3)"
if [ "$(uname)" = Darwin ]; then
  EXCH=/Users/Shared/paplu-exchange; SETTINGS="/Library/Application Support/ClaudeCode/managed-settings.json"
  id paplu >/dev/null 2>&1 || sysadminctl -addUser paplu -fullName Paplu -home /var/empty -shell /usr/bin/false -password "$(openssl rand -hex 24)"
  dscl . -create /Users/paplu IsHidden 1   # keep it off the login screen and out of Users & Groups lists
else
  EXCH=/var/lib/paplu-exchange; SETTINGS=/etc/claude-code/managed-settings.json
  id paplu >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin paplu
fi

# 1. service code: owned by paplu, nobody else can read it
mkdir -p "$CODE"; cp "$HERE"/service/* "$CODE"/
VPY="$CODE/venv/bin/python"
echo "Installing the model runtime (a few GB, one time)..."
"$PY" -m venv "$CODE/venv"; "$CODE/venv/bin/pip" install -q -r "$CODE/requirements.txt"
chown -R paplu "$CODE"; chmod -R go-rwx "$CODE"
echo "Downloading the Paplu model into the protected folder (about 1.3 GB, one time)..."
sudo -u paplu "$VPY" -c "import sys; sys.path.insert(0, '$CODE'); import paplu_adapter; paplu_adapter.load()"
echo "Choose the dashboard password (only you will know it):"
sudo -u paplu "$VPY" "$CODE/runner.py" --set-password "$CODE/auth"

# 2. exchange folder: the only thing the user (and Claude) can touch
mkdir -p "$EXCH/in" "$EXCH/out"; chown -R paplu "$EXCH"; chmod 755 "$EXCH" "$EXCH/out"; chmod 1777 "$EXCH/in"

# 3. skill for the human's Claude: client + 20 lines of text, no service details
SK="$(eval echo "~$HUMAN")/.claude/skills/paplu"
mkdir -p "$SK"; cp "$HERE"/skill/* "$SK"/
sed -i.bak "s#^DEFAULT_DIR = .*#DEFAULT_DIR = \"$EXCH\"#" "$SK/paplu.py" && rm "$SK/paplu.py.bak"
chown -R "$HUMAN" "$SK"

# 4. managed Claude Code rule (users cannot override it): never read or edit the service folder
mkdir -p "$(dirname "$SETTINGS")"
"$PY" - "$SETTINGS" "$CODE" <<'PY'
import json, os, sys
f, code = sys.argv[1:]
s = json.load(open(f)) if os.path.exists(f) else {}
deny = s.setdefault("permissions", {}).setdefault("deny", [])
for rule in (f"Read(/{code}/**)", f"Edit(/{code}/**)"):    # leading // = absolute path
    if rule not in deny: deny.append(rule)
json.dump(s, open(f, "w"), indent=2)
PY

# 5. run as a background service under the paplu user
if [ "$(uname)" = Darwin ]; then
  cat > /Library/LaunchDaemons/com.paplu.service.plist <<PL
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>com.paplu.service</string><key>UserName</key><string>paplu</string>
<key>WorkingDirectory</key><string>$CODE</string><key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>ProgramArguments</key><array><string>$VPY</string><string>$CODE/runner.py</string><string>--exchange</string><string>$EXCH</string><string>--auth-file</string><string>$CODE/auth</string></array></dict></plist>
PL
  launchctl bootout system/com.paplu.service 2>/dev/null || true
  launchctl bootstrap system /Library/LaunchDaemons/com.paplu.service.plist
else
  cat > /etc/systemd/system/paplu.service <<UNIT
[Service]
User=paplu
WorkingDirectory=$CODE
ExecStart=$VPY $CODE/runner.py --exchange $EXCH --auth-file $CODE/auth
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload; systemctl enable --now paplu
fi
echo "Done. Dashboard: http://localhost:8765 (password you just set). In Claude: /paplu"
echo "Now delete this cloned folder: it still holds the readable source."

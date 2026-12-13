# Paplu

Hand files to Paplu from any Claude chat (`/paplu`) and get text back, one result at a time as each finishes. A dashboard for humans shows the queue live.

## Install

**Windows** (elevated PowerShell, Python installed for all users):
```
git clone <this repo>; cd paplu; .\install.ps1
cd ..; Remove-Item -Recurse -Force paplu
```
Model goes in `C:\ProgramData\Paplu\paplu_adapter.py` (edit from an elevated shell), then `Restart-ScheduledTask`-style: `Stop-ScheduledTask Paplu; Start-ScheduledTask Paplu`.

**macOS / Linux**
```
git clone <this repo> && cd paplu && sudo ./install.sh
cd .. && rm -rf paplu        # the clone is readable source; delete it
```
The install downloads the Paplu model (`shreyamm/ocr-v3`, ~1.3 GB) into the protected folder. To change model, set `PAPLU_MODEL` or edit `/opt/paplu/paplu_adapter.py` with `sudo`, then `sudo launchctl kickstart -k system/com.paplu.service` (macOS) or `sudo systemctl restart paplu` (Linux).

## What the user's Claude can see
Only `~/.claude/skills/paplu` (a text file and a 40-line client) and the shared exchange folder (`in/` to drop files, `out/` to read results). The service code lives in `/opt/paplu`, owned by a separate `paplu` user with no access for anyone else; a managed Claude Code rule also denies reading it. The dashboard needs the password set at install.

## Honest limits
This is OS-level separation, not magic. It holds against a Claude running as your normal user. It does not hold if Claude (or you) can use `sudo` without a password (Windows: if Claude can click through the UAC prompt), belongs to the Docker/admin-root path, or runs as root. Keep the repo clone off the machine after install.

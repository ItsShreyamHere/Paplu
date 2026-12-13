# Installs Paplu on Windows so the service code is unreadable to your user (and to any Claude running as you).
# Run once in an ELEVATED PowerShell:  .\install.ps1     then DELETE this cloned folder.
$ErrorActionPreference = 'Stop'
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run this in an elevated (Administrator) PowerShell.' }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$code = Join-Path $env:ProgramData 'Paplu'
$exch = Join-Path $env:ProgramData 'Paplu-exchange'
$py   = (Get-Command python -ErrorAction Stop).Source
if ($py -like "$env:USERPROFILE*" -or $py -like '*WindowsApps*') { throw "Python at $py lives inside a user profile; the service account cannot run it. Install Python for all users (python.org installer, 'Install for all users') and retry." }

# 1. hidden service account with a random password nobody keeps
$b = New-Object byte[] 24; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
$pw = [Convert]::ToBase64String($b) + 'aA1!'; $sec = ConvertTo-SecureString $pw -AsPlainText -Force
if (Get-LocalUser paplu -ErrorAction SilentlyContinue) { Set-LocalUser paplu -Password $sec }
else { New-LocalUser paplu -Password $sec -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires -Description 'Paplu service' | Out-Null }
Add-LocalGroupMember -SID S-1-5-32-545 -Member paplu -ErrorAction SilentlyContinue
$k = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'   # off the sign-in screen
New-Item $k -Force | Out-Null; New-ItemProperty $k -Name paplu -Value 0 -PropertyType DWord -Force | Out-Null

# 2. service code + dashboard password
New-Item -ItemType Directory -Force $code, "$exch\in", "$exch\out" | Out-Null
Copy-Item "$here\service\*" $code -Force
Write-Host 'Installing the model runtime (a few GB, one time)...'
& $py -m venv "$code\venv"; $vpy = "$code\venv\Scripts\python.exe"
& "$code\venv\Scripts\pip.exe" install -q -r "$code\requirements.txt"
Write-Host 'Downloading the Paplu model into the protected folder (about 1.3 GB, one time)...'
& $vpy -c "import sys; sys.path.insert(0, r'$code'); import paplu_adapter; paplu_adapter.load()"
if ($LASTEXITCODE) { throw 'model download failed' }
Write-Host 'Choose the dashboard password (only you will know it):'
& $vpy "$code\runner.py" --set-password "$code\auth"
if ($LASTEXITCODE) { throw 'password setup failed' }

# 3. lock the code folder: only paplu and SYSTEM. Owner = SYSTEM, otherwise your own account could rewrite the permissions.
icacls $code /setowner SYSTEM /T /C | Out-Null
icacls $code /inheritance:r /T /C | Out-Null
icacls $code /grant:r 'paplu:(OI)(CI)F' 'SYSTEM:(OI)(CI)F' /T /C | Out-Null

# 4. exchange folder: users may drop files in \in and read \out, nothing else
icacls $exch /setowner SYSTEM /T /C | Out-Null
icacls $exch /inheritance:r /T /C | Out-Null
icacls $exch /grant:r 'paplu:(OI)(CI)F' 'SYSTEM:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /T /C | Out-Null
icacls "$exch\in" /grant '*S-1-5-32-545:(OI)(CI)M' | Out-Null

# 5. skill for your Claude: client + short text, nothing about the service
$sk = Join-Path $env:USERPROFILE '.claude\skills\paplu'
New-Item -ItemType Directory -Force $sk | Out-Null
Copy-Item "$here\skill\*" $sk -Force
$line = 'DEFAULT_DIR = "' + ($exch -replace '\\', '/') + '"  # set by install'
(Get-Content "$sk\paplu.py") -replace '^DEFAULT_DIR = .*', $line | Set-Content "$sk\paplu.py"

# 6. managed Claude Code rule: never read or edit the service folder
$f = 'C:\Program Files\ClaudeCode\managed-settings.json'
New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null
$drive = $code.Substring(0, 1).ToLower(); $posix = '//' + $drive + ($code.Substring(2) -replace '\\', '/')
@'
import json, os, sys
f, p = sys.argv[1:]
s = json.load(open(f)) if os.path.exists(f) else {}
deny = s.setdefault("permissions", {}).setdefault("deny", [])
for r in (f"Read({p}/**)", f"Edit({p}/**)"):
    if r not in deny: deny.append(r)
json.dump(s, open(f, "w"), indent=2)
'@ | & $py - $f $posix

# 7. start at boot under the paplu account
$a = New-ScheduledTaskAction -Execute $vpy -Argument "`"$code\runner.py`" --exchange `"$exch`" --auth-file `"$code\auth`"" -WorkingDirectory $code
$set = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Unregister-ScheduledTask Paplu -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask Paplu -Action $a -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $set -User paplu -Password $pw | Out-Null
Start-ScheduledTask Paplu
Write-Host 'Done. Dashboard: http://localhost:1212 (the password you just set). In Claude: /paplu'
Write-Host 'Now delete this cloned folder: it still holds the readable source.'

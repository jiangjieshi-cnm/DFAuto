$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$log = Join-Path $root 'logs\elevate_workbuddy.log'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Add-Content -Path $log -Value ("{0} elevated={1} user={2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $admin, [Security.Principal.WindowsIdentity]::GetCurrent().Name) -Encoding UTF8

$wb = 'E:\Tools\WorkBuddy\WorkBuddy.exe'
$py = Join-Path $root '.venv\Scripts\python.exe'
$agent = Join-Path $root 'tools\live_agent.py'

try {
    $p1 = Start-Process -FilePath $wb -PassThru -ErrorAction Stop
    Add-Content -Path $log -Value ("workbuddy_pid={0}" -f $p1.Id) -Encoding UTF8
} catch {
    Add-Content -Path $log -Value ("workbuddy_error={0}" -f $_.Exception.Message) -Encoding UTF8
}

try {
    $p2 = Start-Process -FilePath $py -ArgumentList ('"' + $agent + '"') -WorkingDirectory $root -WindowStyle Hidden -PassThru -ErrorAction Stop
    Add-Content -Path $log -Value ("live_agent_pid={0}" -f $p2.Id) -Encoding UTF8
} catch {
    Add-Content -Path $log -Value ("live_agent_error={0}" -f $_.Exception.Message) -Encoding UTF8
}

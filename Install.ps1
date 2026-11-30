$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = (py -3 -c "import sys; print(sys.executable)").Trim()
if (-not $python) { throw 'Install Python 3 with the Windows py launcher.' }
& $python radar.py --setup
if ($LASTEXITCODE -ne 0) { throw 'Setup failed.' }
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + (Join-Path $PSScriptRoot 'radar.py') + '"') -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 20 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
if (Get-ScheduledTask -TaskName ListingRadar -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName ListingRadar }
Register-ScheduledTask -TaskName ListingRadar -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName ListingRadar
Write-Host 'ResellerRadar started.'

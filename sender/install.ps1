# Installs the sending program, removes it, or puts it aside and back. "Set up.cmd" and "Set up sending.cmd" start this and Windows asks for an administrator first.
# The program and its data go where the assistant can't change them. It runs as LOCAL SERVICE, an account that every Windows has.
param([string]$From, [switch]$Remove, [switch]$Aside, [switch]$Back, [switch]$Forget)
$ErrorActionPreference = 'Stop'
$name = 'Local Personal Agent Sender'
$program = Join-Path $env:ProgramFiles $name
$data = Join-Path $env:ProgramData $name
$code = 1
$restart = $false  # start the old one again if putting it aside or bringing it back goes wrong

function Start-Sender {
    $exe = Join-Path $program 'python\python.exe'
    $action = New-ScheduledTaskAction -Execute $exe -Argument "-I -B `"$program\app\sender.py`" `"$data`"" -WorkingDirectory $program
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\LOCAL SERVICE' -LogonType ServiceAccount
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
    # Every five minutes as well, in case it stopped. While it runs, that does nothing.
    $when = (New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5))
    Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings -Trigger $when -Force | Out-Null
    Enable-ScheduledTask -TaskName $name | Out-Null
    Start-ScheduledTask -TaskName $name
    for ($i = 0; $i -lt 20 -and -not (Get-NetTCPConnection -LocalPort 8097 -State Listen -ErrorAction SilentlyContinue); $i++) { Start-Sleep 1 }
    if (-not (Get-NetTCPConnection -LocalPort 8097 -State Listen -ErrorAction SilentlyContinue)) {
        if (Test-Path "$data\sender.log") { Get-Content "$data\sender.log" -Tail 15 }
        throw 'It was installed, but it does not start.'
    }
    Write-Host 'The sending program is running.' -ForegroundColor Green
}

function Remove-Folders([string[]]$Folders) { foreach ($folder in $Folders) { if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force } } }

try {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'This needs an administrator.' }

    # Look before anything is stopped. Each of these can be run again if it was interrupted.
    $pairs = @(@($data, "$data before"), @($program, "$program before"))
    if ($Aside) { foreach ($p in $pairs) { if ((Test-Path -LiteralPath $p[0]) -and (Test-Path -LiteralPath $p[1])) { throw 'There is a setup put aside already.' } } }
    if ($Back -and -not (Test-Path -LiteralPath "$program before") -and -not (Test-Path -LiteralPath "$data before")) { throw 'There is nothing put aside.' }
    $restart = $Aside -or $Back

    if (-not $Forget -and (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)) {
        Disable-ScheduledTask -TaskName $name | Out-Null  # so that it doesn't start again in the middle of this
        Stop-ScheduledTask -TaskName $name
        Get-Process python -ErrorAction SilentlyContinue | Where-Object Path -eq (Join-Path $program 'python\python.exe') | Stop-Process -Force
        Start-Sleep 1
    }
    if ($Remove) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
        Remove-Folders $program, $data, "$program before", "$data before"
        Write-Host 'The sending program and its permission are gone from this PC.' -ForegroundColor Green
    }
    elseif ($Aside) {  # to set everything up from the start, with a way back
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
        foreach ($p in $pairs) { if (Test-Path -LiteralPath $p[0]) { Rename-Item -LiteralPath $p[0] "$name before" } }
        Write-Host 'The sending program is put aside.' -ForegroundColor Green
    }
    elseif ($Back) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
        foreach ($p in $pairs) {
            if (Test-Path -LiteralPath $p[1]) {
                Remove-Folders $p[0]
                Rename-Item -LiteralPath $p[1] $name
            }
        }
        $restart = $false
        Start-Sender
    }
    elseif ($Forget) {
        Remove-Folders "$program before", "$data before"
        Write-Host 'The setup that was put aside is deleted.' -ForegroundColor Green
    }
    else {
        Write-Host 'Copying the program...'
        robocopy (Join-Path $From 'program') $program /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw 'The program could not be copied.' }

        # Only Windows itself, administrators and the sending program can open the data.
        New-Item -ItemType Directory -Force -Path $data | Out-Null
        icacls $data /setowner '*S-1-5-32-544' /T /Q | Out-Null
        icacls $data /reset /T /Q | Out-Null
        icacls $data /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-19:(OI)(CI)M' /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'The folder could not be closed off.' }
        Copy-Item -Path (Join-Path $From 'data\*') -Destination $data -Force

        if (-not (Test-Path "$data\client.json")) { throw 'The file from Google is missing. Delete the folder "' + $program + '" and run Set up sending again: it then shows the steps.' }

        Start-Sender
    }
    $code = 0
}
catch {
    Write-Host "It didn't work: $($_.Exception.Message)" -ForegroundColor Red
    if ($restart -and (Test-Path -LiteralPath "$program\app\sender.py") -and (Test-Path -LiteralPath "$data\client.json")) { try { Start-Sender } catch { Write-Host $_.Exception.Message } }
}
Start-Sleep $(if ($code) { 30 } else { 2 })
exit $code

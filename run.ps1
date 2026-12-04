# Install the Windows launcher from the latest published release.
# Usage: irm https://raw.githubusercontent.com/MickeyPickey/agy-patcher/main/run.ps1 | iex
& {
    $ErrorActionPreference = 'Stop'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $repo = if ($env:AGY_REPO) { $env:AGY_REPO } else { 'MickeyPickey/agy-patcher' }
    $dir = Join-Path $env:LOCALAPPDATA 'agy-patcher'
    $launcher = Join-Path $dir 'launcher.ps1'
    $cmd = Join-Path $dir 'agy-patcher.cmd'
    $legacy = Join-Path $dir 'agy-patcher.exe'
    $fallback = Join-Path $dir 'agy-patcher-fallback.exe'

    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    try {
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/latest" -Headers @{ 'User-Agent' = 'agy-patcher' } -TimeoutSec 10
        if ($release.tag_name -notmatch '^v\d+\.\d+\.\d+$') { throw 'Invalid release tag.' }
        $temp = Join-Path $dir ("launcher.{0}.tmp" -f [guid]::NewGuid().ToString('N'))
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/$repo/$($release.tag_name)/launcher.ps1" -OutFile $temp -TimeoutSec 15
            $tokens = $null; $errors = $null
            [void][System.Management.Automation.Language.Parser]::ParseFile($temp, [ref]$tokens, [ref]$errors)
            if ($errors.Count -gt 0) { throw 'Downloaded launcher contains PowerShell syntax errors.' }
            Move-Item -LiteralPath $temp -Destination $launcher -Force
        } finally {
            Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
        }
    } catch {
        if (-not (Test-Path -LiteralPath $launcher)) { throw "Could not install launcher: $_" }
        Write-Warning "Could not refresh the launcher; using the installed copy. $_"
    }

    # Windows resolves .exe before .cmd, so migrate the old installation first.
    if (Test-Path -LiteralPath $legacy) {
        if (-not (Test-Path -LiteralPath $fallback)) {
            Move-Item -LiteralPath $legacy -Destination $fallback
        } else {
            Remove-Item -LiteralPath $legacy -Force
        }
    }
    # Existing watchdog registrations may still reference the old executable.
    $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\AgyPatcherAutoWatch.vbs'
    foreach ($vbs in @((Join-Path $dir 'launch-watch.vbs'), $startup)) {
        if (Test-Path -LiteralPath $vbs) {
            $content = [IO.File]::ReadAllText($vbs)
            $updated = $content.Replace($legacy, $fallback)
            if ($updated -ne $content) {
                [IO.File]::WriteAllText($vbs, $updated, [Text.UTF8Encoding]::new($false))
            }
        }
    }
    @'
@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1" %*
exit /b %errorlevel%
'@ | Set-Content -LiteralPath $cmd -Encoding ASCII

    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (($userPath -split ';') -notcontains $dir) {
        $newPath = if ($userPath) { "$userPath;$dir" } else { $dir }
        [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
    }
    if (($env:PATH -split ';') -notcontains $dir) { $env:PATH = "$dir;$env:PATH" }
    & $launcher @args
} @args

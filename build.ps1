# Build a standalone Windows copy of the Ceramic Glaze Analyzer.
#
#   .\build.ps1
#
# Nothing in the source tree is modified: the app keeps running from source
# with `python main.py`, and this only writes build\ and dist\ (both ignored
# by git). Re-run it after changing code to refresh the copy.
#
# The packaged app is self-contained (Python, PySide6, numpy and scipy are
# bundled), so it runs on a machine without Python installed. It keeps its own
# data folder next to the exe (dist\GlazeAnalyzer\data\), which this script
# seeds with a copy of your current data\ so the first launch shows the real
# recipes. From then on the two databases are independent -- the packaged copy
# is a snapshot, not a second live app you edit.
#
# Every build also refreshes a "Glaze Analyzer" shortcut on the desktop, aimed
# at the exe it just wrote, so the shortcut cannot go stale.

param([switch]$Smoke)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "PyInstaller is not installed. Install it once with:" -ForegroundColor Yellow
    Write-Host "    python -m pip install --user pyinstaller"
    exit 1
}

# PyInstaller rebuilds dist\GlazeAnalyzer from scratch, and the packaged app
# keeps its database in dist\GlazeAnalyzer\data. Move that folder out of the
# way first so a rebuild never destroys data the packaged copy has collected.
$dataTarget = "dist\GlazeAnalyzer\data"
# Kept in the system temp folder, not inside dist\ or build\: PyInstaller owns
# both of those and may clear them, which is the whole thing this avoids.
$stash = Join-Path $env:TEMP "glaze-analyzer-package-data"
if (Test-Path $stash) {
    Remove-Item -Path $stash -Recurse -Force
}
if (Test-Path $dataTarget) {
    Move-Item -Path $dataTarget -Destination $stash -Force
}

Write-Host "Building dist\GlazeAnalyzer ..."
python -m PyInstaller --noconfirm --clean GlazeAnalyzer.spec
if ($LASTEXITCODE -ne 0) {
    Write-Host "Build failed -- see the PyInstaller output above." -ForegroundColor Red
    if (Test-Path $stash) { Move-Item -Path $stash -Destination $dataTarget -Force }
    exit $LASTEXITCODE
}

if (Test-Path $stash) {
    # A previous build's own data folder: put it back untouched.
    Move-Item -Path $stash -Destination $dataTarget -Force
    Write-Host "Kept the packaged app's existing data folder (dist\GlazeAnalyzer\data)."
}
elseif (Test-Path "data") {
    # First build: carry the current database, its backups and recipe photos
    # along, so the packaged app starts from the studio's real data.
    New-Item -ItemType Directory -Force -Path $dataTarget | Out-Null
    Copy-Item -Path "data\*" -Destination $dataTarget -Recurse -Force
    $builtCount = (Get-ChildItem $dataTarget | Measure-Object).Count
    Write-Host "Copied the current data\ folder beside the exe ($builtCount item(s))."
}

# .Path, not the whole PathInfo: the shortcut's TargetPath only takes a string.
$exe = (Resolve-Path "dist\GlazeAnalyzer\GlazeAnalyzer.exe").Path
Write-Host ""
Write-Host "Built: $exe" -ForegroundColor Green
Write-Host "Launch it, or copy the whole dist\GlazeAnalyzer folder anywhere you like."

# Refresh the desktop shortcut on every build, so it always points at this exe
# and carries its icon. The icon is stamped on the exe by the spec, so the
# shortcut only has to name the exe with "0" for its first icon; there is no
# separate .ico to keep in step. Editing an existing .lnk this way updates it.
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "Glaze Analyzer.lnk"
$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $exe
$shortcut.WorkingDirectory = Split-Path $exe -Parent
$shortcut.IconLocation = "$exe,0"
$shortcut.Description = "Ceramic Glaze Analyzer"
$shortcut.Save()
Write-Host "Desktop shortcut refreshed: $shortcutPath" -ForegroundColor Green

# Put the printable guide beside the exe, so a copy of this folder that you
# hand to someone else carries it, and give the guide its own desktop shortcut.
# The PDF is built from USER_GUIDE.md straight into the package, so the copy is
# never behind the Markdown and the source tree is left unchanged.
Write-Host ""
Write-Host "Making USER_GUIDE.pdf ..."
$guidePath = Join-Path (Split-Path $exe -Parent) "USER_GUIDE.pdf"
python "tools\make_user_guide_pdf.py" "$guidePath"
if ($LASTEXITCODE -eq 0 -and (Test-Path $guidePath)) {
    $guideShortcutPath = Join-Path $desktop "Glaze Analyzer User Guide.lnk"
    $guideShortcut = $wsh.CreateShortcut($guideShortcutPath)
    $guideShortcut.TargetPath = $guidePath
    $guideShortcut.WorkingDirectory = Split-Path $guidePath -Parent
    $guideShortcut.Description = "Ceramic Glaze Analyzer - User Guide"
    $guideShortcut.Save()
    Write-Host "User guide: $guidePath" -ForegroundColor Green
    Write-Host "Desktop shortcut for the guide: $guideShortcutPath" -ForegroundColor Green
}
else {
    Write-Host "Could not make the guide PDF; the build carries on without it." -ForegroundColor Yellow
}

# -Smoke proves the PACKAGED app starts and carries the current schema. The
# suites only cover the source tree, so a build that is missing a module (or
# predates a migration) looks perfectly healthy until someone double-clicks it.
# The exe is built without a console, so its stdout is unavailable -- the run
# writes a JSON report to the temp folder and the exit code is checked too.
if ($Smoke) {
    $report = Join-Path $env:TEMP ("glaze-smoke-" + [guid]::NewGuid().ToString("N") + ".json")
    Write-Host ""
    Write-Host "Running the packaged app's smoke test ..."
    $process = Start-Process -FilePath $exe -ArgumentList @(
        "--smoke-test", "--smoke-report", $report
    ) -Wait -PassThru
    $code = $process.ExitCode
    if (-not (Test-Path $report)) {
        Write-Host "SMOKE FAIL: the packaged app wrote no report (exit code $code)." -ForegroundColor Red
        exit 1
    }
    $result = Get-Content -Raw -Path $report | ConvertFrom-Json
    Remove-Item -Path $report -Force
    if ($code -eq 0 -and $result.ok) {
        Write-Host "SMOKE PASS: $($result.marker)" -ForegroundColor Green
        Write-Host "Smoke database: $($result.database)"
    }
    else {
        Write-Host "SMOKE FAIL (exit code $code): $($result.error)" -ForegroundColor Red
        if ($result.traceback) { Write-Host $result.traceback }
        exit 1
    }
}

# Full release check: every automated suite, then a real PyInstaller build
# whose packaged exe is smoke-tested against a throwaway database.
#
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/release_check.ps1
#
# Exits non-zero if any suite fails or the packaged app fails to start. Both
# halves are reported separately so it is obvious which one broke.

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root

Write-Host ""
Write-Host "== 1/2 automated suites ==" -ForegroundColor Cyan
# Four suites at a time, and -u so each result prints as soon as it finishes
# instead of sitting in Python's stdout buffer until the run ends. With
# stderr redirected, "Continue" keeps a Python traceback as output instead of
# a terminating error; the exit code still decides the result.
$ErrorActionPreference = "Continue"
& python -u run_all_tests.py --jobs 4 2>&1 |
    Tee-Object -Variable suiteOutput |
    ForEach-Object { Write-Host $_ }
$suiteExit = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($suiteExit -ne 0) {
    Write-Host ""
    Write-Host "RELEASE CHECK FAILED: the automated suites failed." -ForegroundColor Red
    exit 1
}
$banner = ($suiteOutput | Select-String -Pattern "\d+/\d+ suites passed").Line
if (-not $banner) { $banner = "suites passed (banner not found)" }

Write-Host ""
Write-Host "== 2/2 packaged build + smoke test ==" -ForegroundColor Cyan
& (Join-Path $root "build.ps1") -Smoke
$buildExit = $LASTEXITCODE
if ($buildExit -ne 0) {
    Write-Host ""
    Write-Host "RELEASE CHECK FAILED: the packaged build or its smoke test failed." -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "RELEASE CHECK PASSED" -ForegroundColor Green
Write-Host "  suites: $banner"
Write-Host "  packaged app: built and smoke-tested"

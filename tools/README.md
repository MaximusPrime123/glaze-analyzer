# Release tools

`release_check.ps1` is the "is this shippable?" command. It runs every suite in
`tests/`, then rebuilds the standalone app and starts the *packaged* exe against
a throwaway database, checking its schema version, the newest tables and the
expected window tabs.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/release_check.ps1
```

From Git Bash the same line works; it resolves paths relative to itself, so the
current directory doesn't matter.

## What each half covers

- **Suites** (`python run_all_tests.py`): the source tree, offscreen. This is
  the deep coverage -- chemistry, migrations, every dialog's behavior.
- **Packaged smoke test** (`build.ps1 -Smoke`): the artifact a user actually
  opens. It catches what source tests cannot -- a module PyInstaller didn't
  bundle (QtPrintSupport, for PDF export), a frozen build whose migration is
  stale, a window that fails to construct without a display.

The packaged exe is built with `console=False`, so it has no stdout. The smoke
run therefore writes a JSON report (`--smoke-report <path>`) and returns an
exit code; `build.ps1` checks both and prints the report's error/traceback on
failure.

`python main.py --smoke-test` does the same check from source, which is what
`tests/verify_smoke_entry.py` runs.

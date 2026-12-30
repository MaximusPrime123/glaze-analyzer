# Developer tools

`release_check.ps1` is the "is this shippable?" command. It runs every suite in
`tests/` four at a time and prints each result as it finishes, then rebuilds
the standalone app and starts the *packaged* exe against a throwaway database,
checking its schema version, the newest tables and the expected window tabs.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/release_check.ps1
```

From Git Bash the same line works; it resolves paths relative to itself, so the
current directory doesn't matter.

## What each half covers

- **Suites** (`python run_all_tests.py --jobs 4`): the source tree, offscreen.
  This is the deep coverage -- chemistry, migrations, every dialog's behavior.
- **Packaged smoke test** (`build.ps1 -Smoke`): the artifact a user actually
  opens. It catches what source tests cannot -- a module PyInstaller didn't
  bundle (QtPrintSupport, for PDF export), a frozen build whose migration is
  stale, a window that cannot save a recipe, or a tab or dialog (Add Material,
  Preferences, stock history) that fails to construct without a display.

The packaged exe is built with `console=False`, so it has no stdout. The smoke
run therefore writes a JSON report (`--smoke-report <path>`) and returns an
exit code; `build.ps1` checks both and prints the report's error/traceback on
failure.

`python main.py --smoke-test` does the same check from source, which is what
`tests/verify_smoke_entry.py` runs.

## Faster runs

```bash
python run_all_tests.py --quick     # the seven suites that catch most mistakes
python run_all_tests.py --jobs 4    # four suites at a time
```

Either way the runner checks that README.md's "All N automated checks across M
suites" sentence matches the run it just finished; `--skip-readme` turns that
off, and `--quick` skips it because a subset cannot match the full totals.

## Measuring, not gating

`coverage.py` runs each suite in its own process under `trace.Trace` and reports
the share of each `ui/` and `core/` module's runnable lines that ran. No new
dependency; `trace`'s text report is meant for one run, so a small runner writes
one JSON line set per suite and the sets are pooled. Every module is listed,
including ones no selected suite imported (0.0%). One module's unexecuted lines
can be read directly:

```bash
python tools/coverage.py                         # the --quick subset
python tools/coverage.py --all                   # every suite (slow)
python tools/coverage.py --lines ui.main_window  # the lines that never ran
```

`make_user_guide_pdf.py` renders `USER_GUIDE.md` to an A4 PDF. With no
argument it writes `USER_GUIDE.pdf` beside the Markdown; pass a path to write
elsewhere. `build.ps1` uses that to build the guide straight into
`dist\GlazeAnalyzer\`, leaving the tracked source PDF unchanged.

`add_seed_materials.py` previews and adds missing starter materials or starter
aliases after a backup copy. See the top-level README for its commands.

`wiring_audit.py` reads every `connect(...)` in `ui/` and says whether any test
names the slot, plus which menu labels the tests mention. It is report-only by
design -- a handler can be reached through a signal another object emits, or
through an action built in a loop -- so an unnamed slot is a question, not a
failure. `--strict` turns it into a gate for when the list is empty:

```bash
python tools/wiring_audit.py
```

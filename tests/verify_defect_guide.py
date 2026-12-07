"""
The defect playbook: every recorded defect has a cautious, useful entry, the
free-text matcher doesn't guess, and the dialog asks for a control without
opening anything itself.

Why this suite exists: the firing log has recorded Crazing/Crawling/Pinholing/
Running for two phases without ever saying what to do about them. A playbook
that silently missed a checkbox would look complete while being useless for
exactly the defect someone hit.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.defect_guide import (
    ALL_DEFECTS,
    CAVEAT,
    CONTROL_LABELS,
    GUIDES,
    guide_coverage,
    guide_for,
)

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


print("== coverage matches the checkboxes the firing log records ==")
from ui.firing_test_dialog import COMMON_DEFECTS

check(
    "every common defect has a playbook entry",
    set(COMMON_DEFECTS) <= set(ALL_DEFECTS),
    f"missing: {sorted(set(COMMON_DEFECTS) - set(ALL_DEFECTS))}",
)
check(
    "the playbook does not invent defects the log can't record",
    set(ALL_DEFECTS) == set(COMMON_DEFECTS),
    str(sorted(set(ALL_DEFECTS) ^ set(COMMON_DEFECTS))),
)
check("there are four entries", len(GUIDES) == 4, str(len(GUIDES)))

print("== each entry is complete and cautious ==")
for defect, guide in GUIDES.items():
    check(
        f"{defect}: names at least three likely causes",
        len(guide.causes) >= 3,
        str(len(guide.causes)),
    )
    check(
        f"{defect}: every cause is a full sentence, not a fragment",
        all(len(cause.split()) >= 6 for cause in guide.causes),
        str(min((len(c.split()) for c in guide.causes), default=0)),
    )
    check(
        f"{defect}: gives one concrete check",
        bool(guide.check.strip()) and len(guide.check.split()) >= 10,
        guide.check,
    )
    check(
        f"{defect}: points at controls the UI knows",
        bool(guide.controls) and set(guide.controls) <= set(CONTROL_LABELS),
        str(guide.controls),
    )
    check(
        f"{defect}: cites at least one named source",
        bool(guide.sources) and all(source.strip() for source in guide.sources),
        str(guide.sources),
    )
    check(
        f"{defect}: summary explains the symptom without promising a fix",
        "guarantee" not in guide.summary.lower()
        and "will fix" not in guide.summary.lower(),
        guide.summary,
    )

check(
    "the caveat says this is not a diagnosis",
    "not a diagnosis" in CAVEAT.lower(),
    CAVEAT,
)
check(
    "the caveat warns that causes interact",
    "more than one" in CAVEAT.lower(),
    CAVEAT,
)
check(
    "control keys map to labels",
    set(CONTROL_LABELS) == {"schedule", "coe", "body", "application", "chemistry"},
    str(sorted(CONTROL_LABELS)),
)

print("== free-text matching is explicit, not a guess ==")
check("an exact label matches", guide_for("Pinholing").defect == "Pinholing", "")
check("case and whitespace are ignored", guide_for("  crazing  ").defect == "Crazing", "")
check("a past-tense variant matches", guide_for("crazed").defect == "Crazing", "")
check("a plural variant matches", guide_for("pinholes").defect == "Pinholing", "")
check("a short alias matches", guide_for("run").defect == "Running", "")
check("dry foot is not guessed into an entry", guide_for("dry foot") is None, "")
check("an empty string matches nothing", guide_for("   ") is None, "")
check("an unknown defect matches nothing", guide_for("shivering") is None, "")

covered, missing = guide_coverage(["Crazing", "dry foot", "CRAZING", "", "running"])
check(
    "coverage reports what it has, de-duplicated",
    covered == ["Crazing", "running"],
    str(covered),
)
check(
    "coverage reports what it lacks instead of dropping it",
    missing == ["dry foot"],
    str(missing),
)

print("== the dialog asks, and does not act ==")
app = QApplication.instance() or QApplication(sys.argv)
from ui.defect_guide_dialog import DefectGuideDialog

dialog = DefectGuideDialog()
check("the dialog lists every defect", dialog.defect_list.count() == 4, str(dialog.defect_list.count()))
dialog.select_defect("Running")
check("selecting shows that entry", dialog.title_label.text() == "Running", dialog.title_label.text())
check(
    "the causes are listed in order",
    dialog.causes_list.count() == len(GUIDES["Running"].causes),
    str(dialog.causes_list.count()),
)
check(
    "the relevant controls get a button each",
    set(dialog.control_buttons) == set(GUIDES["Running"].controls),
    str(sorted(dialog.control_buttons)),
)

captured: list[str] = []
dialog.scheduleRequested.connect(lambda: captured.append("schedule"))
dialog.chemistryRequested.connect(lambda: captured.append("chemistry"))
dialog.firingDialogRequested.connect(lambda: captured.append("firing"))
dialog.control_buttons["schedule"].click()
dialog.control_buttons["chemistry"].click()
dialog.control_buttons["application"].click()
check(
    "each button emits a request for its control",
    captured == ["schedule", "chemistry", "firing"],
    str(captured),
)

unknown = DefectGuideDialog(defects=["Crazing", "Dry foot"], selected="Dry foot")
check(
    "a recorded custom defect stays in the list",
    unknown.defect_list.count() == 2,
    str(unknown.defect_list.count()),
)
check(
    "an unmatched defect says so rather than showing a wrong entry",
    "no playbook entry" in unknown.summary_label.text().lower(),
    unknown.summary_label.text(),
)
check(
    "the caveat is always visible",
    "not a diagnosis" in unknown.caveat_label.text().lower(),
    unknown.caveat_label.text(),
)
# Keep a reference: an unparented dialog collected mid-expression takes its
# widgets with it.
preselected = DefectGuideDialog(selected="Crazing")
check(
    "pre-selecting a defect works from the constructor",
    preselected.title_label.text() == "Crazing",
    preselected.title_label.text(),
)
dialog.close()
unknown.close()
preselected.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

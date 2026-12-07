"""
Undo/redo history and crash-safe drafts for the recipe editor.

Deliberately Qt-free: the stack and the draft file format are plain Python so
they can be tested without a widget, and so the editor's *what a snapshot is*
decision stays separate from *how the widget applies it*. The editor owns the
snapshot shape (a dict of its fields and rows); this module only stores and
compares snapshots, which is what makes coalescing and the bounded stack easy
to reason about.

Why a snapshot stack rather than per-field undo: the editor's state spans two
tables, a unit selector, a batch weight and four text fields, and a single
press of Ctrl+Z is expected to reverse a single user action -- adding a row,
picking a material, changing the unit -- not one keystroke inside whichever
widget happened to have focus. Snapshots also mean there is no per-widget
command object to keep in sync as the editor grows.

Draft files are written to a `.part` sibling and renamed into place, the same
pattern the database backups use: a crash mid-write can leave a stray `.part`,
but it can never leave a truncated file that the app would later mistake for a
recoverable draft.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

# Enough to walk back through a long editing session without letting one
# recipe's history grow without bound. Snapshots are small dicts, so this is
# cheap insurance rather than a real memory concern.
MAX_STATES = 100

# Bumped only when the payload shape changes incompatibly; read_draft() refuses
# anything else rather than handing the editor a dict it cannot apply.
DRAFT_VERSION = 1


class EditorHistory:
    """A bounded linear undo/redo stack of opaque, comparable snapshots.

    The stack holds at least one state (the baseline) once reset() has been
    called. `push` appends a new state and discards any redo branch, matching
    every editor's behaviour: a new edit after undoing makes the undone states
    unreachable. Pushing the state that is already current is a no-op, which is
    what folds a burst of keystrokes into one undo step.
    """

    def __init__(self, limit: int = MAX_STATES):
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = int(limit)
        self._states: list[dict] = []
        self._index = -1

    # -- queries -----------------------------------------------------------

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def depth(self) -> int:
        """How many states are stored (including the redo branch)."""
        return len(self._states)

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return 0 <= self._index < len(self._states) - 1

    @property
    def current(self) -> Optional[dict]:
        if 0 <= self._index < len(self._states):
            return self._states[self._index]
        return None

    # -- mutations ---------------------------------------------------------

    def reset(self, state: dict) -> None:
        """Restart the history from `state` (a recipe load, a clear, startup)."""
        self._states = [state]
        self._index = 0

    def push(self, state: dict) -> bool:
        """Record `state` as the newest state.

        Returns True when the stack actually changed, False when `state` equals
        the current one. Any redo branch is discarded, and the oldest states are
        dropped once the bound is reached so the stack can never grow without
        limit.
        """
        if not self._states:
            self._states = [state]
            self._index = 0
            return True
        if state == self._states[self._index]:
            return False

        del self._states[self._index + 1 :]
        self._states.append(state)
        if len(self._states) > self._limit:
            overflow = len(self._states) - self._limit
            del self._states[:overflow]
        self._index = len(self._states) - 1
        return True

    def undo(self) -> Optional[dict]:
        """Step back one state and return it, or None at the oldest state."""
        if not self.can_undo:
            return None
        self._index -= 1
        return self._states[self._index]

    def redo(self) -> Optional[dict]:
        """Step forward one state and return it, or None at the newest."""
        if not self.can_redo:
            return None
        self._index += 1
        return self._states[self._index]

    def clear(self) -> None:
        self._states = []
        self._index = -1


# =======================================================================
# Draft files
# =======================================================================

def draft_payload(state: dict, recipe_id: Optional[int], saved_at: str) -> dict:
    """The JSON object a draft file holds.

    `recipe_id` is the recipe the draft was taken from (None for a recipe that
    had never been saved), so the startup recovery path can tell the user which
    recipe an orphaned draft belongs to before replacing the editor.
    """
    return {
        "version": DRAFT_VERSION,
        "recipe_id": recipe_id,
        "saved_at": saved_at,
        "state": state,
    }


def write_draft(path: Path | str, payload: dict) -> Path:
    """Write `payload` to `path` atomically (`.part` then replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = Path(str(path) + ".part")
    try:
        # sort_keys keeps two drafts of the same state byte-identical, which
        # makes "did anything change?" checks trivial and diffs readable.
        partial.write_text(json.dumps(payload, sort_keys=True, indent=1), encoding="utf-8")
        os.replace(partial, path)
    except BaseException:
        # Never leave a stray `.part` behind on a failed write: the next
        # startup would only have to ignore it anyway.
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def read_draft(path: Path | str) -> Optional[dict]:
    """The draft at `path`, or None when it is missing/unreadable/outdated.

    A malformed draft is treated exactly like a missing one rather than
    raising: recovery is offered at startup, where a crash must never be
    turned into a second failure the user cannot dismiss.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        payload: Any = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("version") != DRAFT_VERSION:
        return None
    if not isinstance(payload.get("state"), dict):
        return None
    return payload


def clear_draft(path: Path | str) -> None:
    """Remove a draft; a missing file is already the desired state."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        # Windows can refuse to delete a file another process has open; a
        # stale draft is harmless (it is only offered when the state differs
        # from what is on disk), so this must not break a save.
        pass

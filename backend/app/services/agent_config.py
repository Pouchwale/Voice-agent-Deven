"""Load / save the editable agent settings (single row, merged over defaults)."""
from __future__ import annotations

import copy
import re
import threading
from typing import Any

from sqlalchemy import bindparam, func, select, text

from ..db import SessionLocal
from ..defaults import DEFAULT_AGENT_SETTINGS, DROPPED_FILLERS, LEGACY_DEFAULTS, SETTING_LABELS, SETTINGS_VERSION
from ..defaults_legacy import V4_TEXTS, V6_TEXTS, V8_TEXTS
from ..models import AgentSettings, SettingsChange
from ..schemas import iso
from . import audit
from .knowledge import KB_KEYS, NEW_KB_KEYS, OLD_KEY, split_old_knowledge

_lock = threading.Lock()
_cache: dict[str, Any] | None = None
VERSION_KEY = "_version"


def upgrade_saved(data: dict[str, Any]) -> bool:
    """One-time upgrade of a saved settings row to the current defaults. Returns True if it changed.

    Only values still equal to an earlier shipped default are replaced (the team never customised
    them); anything the team typed is kept. Fillers the team asked to drop are removed from any list.
    """
    if int(data.get(VERSION_KEY) or 1) >= SETTINGS_VERSION:
        return False
    for key, old_values in LEGACY_DEFAULTS.items():
        if key not in DEFAULT_AGENT_SETTINGS:
            continue  # no longer a setting (the old single knowledge box is split below)
        if key in data and data[key] in old_values:
            data[key] = copy.deepcopy(DEFAULT_AGENT_SETTINGS[key])
    _split_old_knowledge_box(data)
    words = data.get("filler_words")
    if isinstance(words, list):
        kept = [w for w in words if str(w).strip().lower() not in DROPPED_FILLERS]
        data["filler_words"] = kept if kept else copy.deepcopy(DEFAULT_AGENT_SETTINGS["filler_words"])
    rules = data.get("pronunciations")
    if isinstance(rules, list):
        # new shipped pronunciations are added; the team's own (and their spellings of a word) are kept
        have = {_rule_key(r) for r in rules}
        data["pronunciations"] = rules + [r for r in DEFAULT_AGENT_SETTINGS["pronunciations"]
                                          if _rule_key(r) not in have]
    data[VERSION_KEY] = SETTINGS_VERSION
    return True


# Every text the single knowledge box ever shipped with: a row still holding one of them was never edited by the
# team, so it simply gets the new section defaults.
_SHIPPED_OLD_BOXES = tuple(t[OLD_KEY] for t in (V4_TEXTS, V6_TEXTS, V8_TEXTS) if OLD_KEY in t)


def _split_old_knowledge_box(data: dict[str, Any]) -> None:
    """One-time move of the single "knowledge_base" box into the Knowledge base page's sections (2026-11-29).

    Only a row that still holds the old box and none of the new sections is split: sections already in the row
    (edited on the page, or saved again by an older backend after a rollback) are never overwritten. A text the
    team had edited is split by its labelled lines and ALL ten sections are written, empty ones too, so a fact
    they had deleted can't come back from the new defaults. The old box is then removed from the row."""
    if OLD_KEY not in data:
        return
    old = data.pop(OLD_KEY)
    if any(k in data for k in NEW_KB_KEYS):
        return
    if old in _SHIPPED_OLD_BOXES:
        data.update({k: copy.deepcopy(DEFAULT_AGENT_SETTINGS[k]) for k in NEW_KB_KEYS})
    else:
        data.update(split_old_knowledge(str(old or "")))


def _rule_key(rule: Any) -> tuple[str, bool]:
    """A pronunciation rule's word, and whether it is spelled in Devanagari (Hindi calls) or Latin (English)."""
    parts = re.split(r"\s*(?:=|->|→)\s*", str(rule).strip(), maxsplit=1)  # same separators as sarvam.speakable
    left, right = (parts + [""])[:2]
    return left.strip().lower(), bool(re.search(r"[ऀ-ॣ]", right))


def load_agent_settings() -> dict[str, Any]:
    with _lock:
        return _load_locked()


def settings_and_revision() -> tuple[dict[str, Any], int]:
    """The settings and the revision they are at, read together (roadmap H-C): a call's stamp names the version it
    really used. A save changes both under the same lock, so none can fall between the two reads."""
    with _lock:
        cfg = _load_locked()
        return cfg, current_revision()


def _load_locked() -> dict[str, Any]:
    """load_agent_settings() with _lock held."""
    global _cache
    if _cache is not None:
        return copy.deepcopy(_cache)
    with SessionLocal() as db:
        row = db.get(AgentSettings, 1)
        data = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
        change_id = None
        if row and isinstance(row.data, dict):
            saved = copy.deepcopy(row.data)
            was = copy.deepcopy(row.data)
            if upgrade_saved(saved):
                row.data = saved
                # A version update that replaced texts the team never changed is recorded like any change (with Undo),
                # so the settings history shows it and settings_at() can tell what a call made before it was told.
                # Only settings the row already held count: sections the upgrade first creates were never "changed".
                changes = {k: {"old": copy.deepcopy(was[k]), "new": copy.deepcopy(saved[k])}
                           for k in DEFAULT_AGENT_SETTINGS if k in was and k in saved and was[k] != saved[k]}
                if changes:
                    change_id = _record(db, changes, "upgrade",
                                        f"Version update {SETTINGS_VERSION}: shipped texts the team had not changed",
                                        None)
                db.commit()
            data.update({k: v for k, v in saved.items() if k in DEFAULT_AGENT_SETTINGS})
    _cache = data
    if change_id is not None:
        _set_revision(change_id)
    return copy.deepcopy(data)


def save_agent_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Save a (validated) patch from the Settings page. The change is recorded in the settings history."""
    return apply_settings_change(patch)[0]


def apply_settings_change(patch: dict[str, Any], *, source: str = "settings", label: str = "",
                          ref_id: int | None = None) -> tuple[dict[str, Any], int | None]:
    """Save a patch and record what changed (old -> new per setting) in the settings history, in one
    transaction. Returns (the effective settings, the history entry id or None when nothing changed)."""
    global _cache
    with _lock:
        with SessionLocal() as db:
            row = db.get(AgentSettings, 1)
            current = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
            if row and isinstance(row.data, dict):
                saved = copy.deepcopy(row.data)
                upgrade_saved(saved)
                current.update(saved)
            before = {k: copy.deepcopy(current.get(k)) for k in DEFAULT_AGENT_SETTINGS}
            current[VERSION_KEY] = SETTINGS_VERSION
            for k, v in patch.items():
                if k in DEFAULT_AGENT_SETTINGS and v is not None:
                    current[k] = v
            changes = _diff(before, current)
            change_id = _record(db, changes, source, label, ref_id) if changes else None
            if row is None:
                row = AgentSettings(id=1, data=current)
                db.add(row)
            else:
                row.data = current
            db.commit()
        _cache = {k: v for k, v in current.items() if k in DEFAULT_AGENT_SETTINGS}
        if change_id is not None:
            _set_revision(change_id)
        return copy.deepcopy(_cache), change_id


def reset_agent_settings() -> dict[str, Any]:
    global _cache
    with _lock:
        with SessionLocal() as db:
            row = db.get(AgentSettings, 1)
            if row:
                before = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
                saved = copy.deepcopy(row.data or {})
                upgrade_saved(saved)
                before.update({k: v for k, v in saved.items() if k in DEFAULT_AGENT_SETTINGS})
                # internal facts (the inbound connection, the review agent's start date) are not settings: a
                # reset must keep them, or Disconnect could no longer restore the number's previous routing
                kept = {k: v for k, v in (row.data or {}).items() if str(k).startswith("_") and k != VERSION_KEY}
                # the company facts live on the Knowledge base page, not on Settings: Settings' reset keeps them
                kept.update({k: copy.deepcopy(before[k]) for k in KB_KEYS if k in before})
                after = {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), VERSION_KEY: SETTINGS_VERSION, **kept}
                changes = _diff(before, after)
                change_id = (_record(db, changes, "reset", "Reset all settings to defaults", None)
                             if changes else None)
                row.data = after
                db.commit()
                if change_id is not None:
                    _set_revision(change_id)
        _cache = None
    return load_agent_settings()


# ---------------------------------------------------------------------- settings history
_revision: int | None = None  # id of the newest history entry (calls record which settings they used)


def _diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: {"old": copy.deepcopy(before.get(k)), "new": copy.deepcopy(after.get(k))}
            for k in DEFAULT_AGENT_SETTINGS if before.get(k) != after.get(k)}


def _default_label(source: str, changes: dict[str, Any]) -> str:
    names = [SETTING_LABELS.get(k, k) for k in changes]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    if source == "reset":
        return "Reset all settings to defaults"
    return f"Changed {shown}"


_ACTIVITY_ACTION = {"settings": "settings.save", "review": "settings.review", "undo": "settings.undo",
                    "reset": "settings.reset", "upgrade": "settings.upgrade"}


def _record(db, changes: dict[str, Any], source: str, label: str, ref_id: int | None) -> int:
    """Insert a history entry and its activity-log entry in the same transaction as the save, with the name
    of the person who made the change. Entries are kept forever: nothing here (or anywhere) deletes one."""
    entry = SettingsChange(source=source, label=(label or _default_label(source, changes))[:300],
                           changes=changes, ref_id=ref_id, actor=audit.current_actor() or None)
    db.add(entry)
    db.flush()
    audit.record(db, area="settings", action=_ACTIVITY_ACTION.get(source, "settings.save"), summary=entry.label,
                 target_type="settings_change", target_id=entry.id, details={"change_id": entry.id})
    return entry.id


def _set_revision(change_id: int) -> None:
    global _revision
    _revision = max(_revision or 0, change_id)


def current_revision() -> int:
    """The newest settings-history id (0 before any change). Stored on every call, so a review can tell which
    calls ran on which version of the settings (for example before / after an approved suggestion)."""
    global _revision
    if _revision is None:
        with SessionLocal() as db:
            _revision = int(db.scalar(select(func.max(SettingsChange.id))) or 0)
    return _revision


def settings_at(revision: int | None) -> dict[str, Any]:
    """The settings as they were at a settings revision: what a call made then was told (the call-review agent judges
    each call by these, not by facts added later). Today's settings, with the "old" value of every history entry newer
    than `revision` put back, newest first (undo entries are ordinary entries, so they unwind too). None: today's.

    One gap the history can't cover by itself: before 2026-11-29 the facts were one "knowledge_base" box. When the walk
    brings such a box back, it is split into the sections the same way the upgrade split it."""
    current = load_agent_settings()
    if revision is None:
        return current
    with SessionLocal() as db:
        rows = db.scalars(select(SettingsChange).where(SettingsChange.id > int(revision))
                          .order_by(SettingsChange.id.desc())).all()
        for r in rows:
            for key, value in (r.changes or {}).items():
                if isinstance(value, dict) and "old" in value:
                    current[key] = copy.deepcopy(value["old"])
    if OLD_KEY in current:
        old_box = current.pop(OLD_KEY)
        if old_box is not None:
            current.update(split_old_knowledge(str(old_box)))
    return current


def list_history(limit: int = 50, before_id: int | None = None, keys: list[str] | None = None) -> dict[str, Any]:
    """Every saved change, newest first, each as {key, label, old, new} per setting. Nothing is ever removed:
    `before_id` continues after the last entry of the previous page. With `keys`, only the changes that touched
    one of those settings (the Knowledge base page shows its own history); `total` then counts only those."""
    with SessionLocal() as db:
        query = select(SettingsChange)
        count = select(func.count(SettingsChange.id))
        if keys:
            # filtered in the database, so paging (has_more) and the total stay right
            touched = text("EXISTS (SELECT 1 FROM json_each(settings_changes.changes) AS j WHERE j.key IN :keys)"
                           ).bindparams(bindparam("keys", value=list(keys), expanding=True))
            query, count = query.where(touched), count.where(touched)
        if before_id is not None:
            query = query.where(SettingsChange.id < before_id)
        rows = list(db.scalars(query.order_by(SettingsChange.id.desc()).limit(limit + 1)).all())
        total = int(db.scalar(count) or 0)
        return {"items": [_entry_out(r) for r in rows[:limit]], "has_more": len(rows) > limit, "total": total}


def _entry_out(r: SettingsChange) -> dict[str, Any]:
    changes = r.changes or {}
    return {
        "id": r.id, "created_at": iso(r.created_at), "source": r.source, "label": r.label, "ref_id": r.ref_id,
        "undone_by": r.undone_by, "actor": r.actor or "",
        # false when every setting it changed no longer exists (the old single knowledge box): nothing to put back
        "undoable": any(k in DEFAULT_AGENT_SETTINGS for k in changes),
        "changes": [{"key": k, "label": SETTING_LABELS.get(k, k), "old": v.get("old"), "new": v.get("new")}
                    for k, v in changes.items()],
    }


class UndoError(Exception):
    def __init__(self, message: str, status: int = 409, conflicts: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.status = status
        self.conflicts = conflicts or []


def undo_change(change_id: int, *, force: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Put back the values a history entry replaced (only the settings that entry changed). If one of them
    was changed again later, nothing happens unless force=True (UndoError lists the conflicts).
    Returns (the effective settings, the new history entry)."""
    with SessionLocal() as db:
        entry = db.get(SettingsChange, change_id)
        if entry is None:
            raise UndoError("This change is no longer in the history.", 404)
        if entry.undone_by:
            raise UndoError("This change was already undone.", 409)
        changes = {k: v for k, v in (entry.changes or {}).items() if k in DEFAULT_AGENT_SETTINGS}
        # settings that no longer exist (the single knowledge box, split into the Knowledge base page's sections)
        skipped = [SETTING_LABELS.get(k, k) for k in (entry.changes or {}) if k not in DEFAULT_AGENT_SETTINGS]
        if not changes:
            raise UndoError("This change was made to the single Knowledge base box before it was split into the "
                            "sections of the Knowledge base page, so it can't be undone. Edit the sections instead.",
                            409)
        label = entry.label
    current = load_agent_settings()
    conflicts = [{"key": k, "label": SETTING_LABELS.get(k, k), "now": current.get(k),
                  "after_change": v.get("new"), "restore": v.get("old")}
                 for k, v in changes.items() if current.get(k) != v.get("new")]
    if conflicts and not force:
        names = ", ".join(c["label"] for c in conflicts)
        raise UndoError(f"{names} changed again after this. Undo anyway?", 409, conflicts)
    patch = {k: copy.deepcopy(v.get("old") if v.get("old") is not None else DEFAULT_AGENT_SETTINGS[k])
             for k, v in changes.items()}
    saved, new_id = apply_settings_change(patch, source="undo", label=f"Undo: {label}"[:300], ref_id=change_id)
    with SessionLocal() as db:
        entry = db.get(SettingsChange, change_id)
        if entry is not None:
            entry.undone_by = new_id or -1  # -1: nothing to put back (the old values were already in place)
            db.commit()
        new_entry = db.get(SettingsChange, new_id) if new_id else None
        out = _entry_out(new_entry) if new_entry is not None else {}
        if skipped and out:
            out["skipped"] = skipped  # the page says which part of it couldn't come back
        return saved, out

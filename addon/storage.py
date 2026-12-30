"""Persistent storage for imported .ankiseal challenges and gallery layout."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .seal_format import ChallengeHeader, SealFormatError, read_header, unseal_challenge

DEFAULT_GALLERY_PREFS: Dict[str, Any] = {
    "wall": "charcoal",
    "spotlight": True,
    "snap": False,
    "home_mode": "below",
    "home_w": 920,
    "home_h": 460,
    "home_x": 24,
    "home_y": 24,
    "home_scroll_x": None,
    "home_scroll_y": None,
    "home_zoom": None,
    "home_locked": False,
    "home_minimized": False,
    "home_header_hidden": False,
    "text_font": "sans",
    "text_color": "",
}

VALID_TEXT_FONTS = (
    "sans",
    "rounded",
    "serif",
    "editorial",
    "mono",
    "display",
    "marker",
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

VALID_HOME_MODES = ("below", "center", "full", "float")

VALID_WALLS = (
    "charcoal",
    "modern_gallery",
    "linen",
    "wood",
    "glass",
    "marble",
    "botanical",
    "sage",
    "terracotta",
    "cork",
    "custom",
)
VALID_FRAMES = (
    "minimal",
    "shadowbox",
    "black",
    "chrome",
    "cream",
    "oak",
    "walnut",
    "brass",
    "gold",
    "mahogany",
)


def addon_dir() -> Path:
    return Path(__file__).resolve().parent


def user_files_dir() -> Path:
    path = addon_dir() / "user_files"
    path.mkdir(parents=True, exist_ok=True)
    return path


def challenges_dir() -> Path:
    path = user_files_dir() / "challenges"
    path.mkdir(parents=True, exist_ok=True)
    return path


def state_path() -> Path:
    return user_files_dir() / "state.json"


@dataclass
class ChallengeRecord:
    challenge_id: str
    filename: str
    started_at_ms: int
    baseline_mature: int = 0
    due_zero_dates: List[str] = field(default_factory=list)
    deck_filter_override: Optional[str] = None
    selected_decks: Optional[List[str]] = None
    completed_at: Optional[int] = None
    hidden_from_home: bool = False
    # Active-only progress banking (only one challenge progresses at a time)
    tracking_started_ms: Optional[int] = None
    accumulated_reviews: int = 0
    accumulated_correct: int = 0
    accumulated_incorrect: int = 0
    accumulated_relearned: int = 0
    accumulated_minutes: float = 0.0
    accumulated_mature: int = 0
    # Visual gallery placement & styling
    pos_x: Optional[float] = None
    pos_y: Optional[float] = None
    scale: float = 1.0
    rotation: float = 0.0
    frame_style: str = "cream"
    z_index: int = 0

    def effective_decks(self, header_deck_filter: str = "") -> List[str]:
        """Return receiver-selected decks (empty list = all decks)."""
        if self.selected_decks is not None:
            return [d for d in self.selected_decks if d]
        if self.deck_filter_override is not None:
            return [self.deck_filter_override] if self.deck_filter_override.strip() else []
        if header_deck_filter and header_deck_filter.strip():
            return [header_deck_filter.strip()]
        return []

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChallengeRecord":
        frame = str(data.get("frame_style", "cream"))
        if frame not in VALID_FRAMES:
            frame = "cream"
        sel_decks = data.get("selected_decks")
        if isinstance(sel_decks, list):
            sel_decks = [str(x) for x in sel_decks if str(x).strip()]
        else:
            sel_decks = None
        started = int(data["started_at_ms"])
        ts_raw = data.get("tracking_started_ms")
        # Back-compat: existing records without tracking_started_ms keep counting from started_at_ms
        if ts_raw is None and "tracking_started_ms" not in data:
            tracking_started = started
        elif ts_raw is None:
            tracking_started = None
        else:
            tracking_started = int(ts_raw)
        return cls(
            challenge_id=str(data["challenge_id"]),
            filename=str(data["filename"]),
            started_at_ms=started,
            baseline_mature=int(data.get("baseline_mature", 0)),
            due_zero_dates=list(data.get("due_zero_dates", [])),
            deck_filter_override=data.get("deck_filter_override"),
            selected_decks=sel_decks,
            completed_at=data.get("completed_at"),
            hidden_from_home=bool(data.get("hidden_from_home", False)),
            tracking_started_ms=tracking_started,
            accumulated_reviews=int(data.get("accumulated_reviews", 0)),
            accumulated_correct=int(data.get("accumulated_correct", 0)),
            accumulated_incorrect=int(data.get("accumulated_incorrect", 0)),
            accumulated_relearned=int(data.get("accumulated_relearned", 0)),
            accumulated_minutes=float(data.get("accumulated_minutes", 0.0)),
            accumulated_mature=int(data.get("accumulated_mature", 0)),
            pos_x=float(data["pos_x"]) if data.get("pos_x") is not None else None,
            pos_y=float(data["pos_y"]) if data.get("pos_y") is not None else None,
            scale=max(0.5, min(2.0, float(data.get("scale", 1.0)))),
            rotation=max(-20.0, min(20.0, float(data.get("rotation", 0.0)))),
            frame_style=frame,
            z_index=int(data.get("z_index", 0)),
        )


def load_state() -> Dict[str, Any]:
    path = state_path()
    if not path.exists():
        return {"active_id": None, "challenges": [], "gallery": dict(DEFAULT_GALLERY_PREFS)}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"active_id": None, "challenges": [], "gallery": dict(DEFAULT_GALLERY_PREFS)}
        data.setdefault("active_id", None)
        data.setdefault("challenges", [])
        gallery = dict(DEFAULT_GALLERY_PREFS)
        if isinstance(data.get("gallery"), dict):
            gallery.update(data["gallery"])
        if gallery.get("wall") not in VALID_WALLS:
            gallery["wall"] = "charcoal"
        if gallery.get("text_font") not in VALID_TEXT_FONTS:
            gallery["text_font"] = "sans"
        tc = str(gallery.get("text_color") or "").strip()
        gallery["text_color"] = tc.lower() if _HEX_COLOR_RE.match(tc) else ""
        data["gallery"] = gallery
        return data
    except (OSError, json.JSONDecodeError):
        return {"active_id": None, "challenges": [], "gallery": dict(DEFAULT_GALLERY_PREFS)}


def save_state(state: Dict[str, Any]) -> None:
    path = state_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def get_gallery_prefs() -> Dict[str, Any]:
    return dict(load_state()["gallery"])


def update_gallery_prefs(updates: Dict[str, Any]) -> Dict[str, Any]:
    state = load_state()
    prefs = dict(state["gallery"])
    if "wall" in updates and updates["wall"] in VALID_WALLS:
        prefs["wall"] = updates["wall"]
    if "spotlight" in updates:
        prefs["spotlight"] = bool(updates["spotlight"])
    if "snap" in updates:
        prefs["snap"] = bool(updates["snap"])
    if "home_mode" in updates and updates["home_mode"] in VALID_HOME_MODES:
        prefs["home_mode"] = updates["home_mode"]
    if "home_w" in updates and updates["home_w"] is not None:
        prefs["home_w"] = max(280, min(2200, int(updates["home_w"])))
    if "home_h" in updates and updates["home_h"] is not None:
        prefs["home_h"] = max(180, min(1400, int(updates["home_h"])))
    if "home_x" in updates and updates["home_x"] is not None:
        prefs["home_x"] = max(0, int(updates["home_x"]))
    if "home_y" in updates and updates["home_y"] is not None:
        prefs["home_y"] = max(0, int(updates["home_y"]))
    if "home_scroll_x" in updates:
        prefs["home_scroll_x"] = max(0, int(updates["home_scroll_x"])) if updates["home_scroll_x"] is not None else None
    if "home_scroll_y" in updates:
        prefs["home_scroll_y"] = max(0, int(updates["home_scroll_y"])) if updates["home_scroll_y"] is not None else None
    if "home_zoom" in updates:
        prefs["home_zoom"] = max(0.35, min(2.4, float(updates["home_zoom"]))) if updates["home_zoom"] is not None else None
    if "home_locked" in updates:
        prefs["home_locked"] = bool(updates["home_locked"])
    if "home_minimized" in updates:
        prefs["home_minimized"] = bool(updates["home_minimized"])
    if "home_header_hidden" in updates:
        prefs["home_header_hidden"] = bool(updates["home_header_hidden"])
    if "text_font" in updates and updates["text_font"] in VALID_TEXT_FONTS:
        prefs["text_font"] = updates["text_font"]
    if "text_color" in updates:
        raw_tc = str(updates["text_color"] or "").strip()
        if raw_tc == "" or raw_tc.lower() == "auto":
            prefs["text_color"] = ""
        elif _HEX_COLOR_RE.match(raw_tc):
            prefs["text_color"] = raw_tc.lower()
    state["gallery"] = prefs
    save_state(state)
    return prefs


def save_custom_bg(image_bytes: bytes, mime: str = "image/jpeg") -> str:
    """Persist a custom gallery wall background under user_files/."""
    ext = "png" if mime == "image/png" else "jpg"
    for old_ext in ("jpg", "png"):
        old_path = user_files_dir() / f"gallery_bg.{old_ext}"
        if old_ext != ext and old_path.exists():
            try:
                old_path.unlink()
            except OSError:
                pass
    dest = user_files_dir() / f"gallery_bg.{ext}"
    dest.write_bytes(image_bytes)
    update_gallery_prefs({"wall": "custom"})
    return str(dest)


def load_custom_bg_data_url() -> str:
    """Return a data URL for the saved custom background, or empty string if none."""
    import base64

    for ext, mime in (("jpg", "image/jpeg"), ("png", "image/png")):
        path = user_files_dir() / f"gallery_bg.{ext}"
        if path.exists():
            try:
                b64 = base64.b64encode(path.read_bytes()).decode("ascii")
                return f"data:{mime};base64,{b64}"
            except OSError:
                continue
    return ""


def clear_custom_bg() -> None:
    for ext in ("jpg", "png"):
        path = user_files_dir() / f"gallery_bg.{ext}"
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    prefs = get_gallery_prefs()
    if prefs.get("wall") == "custom":
        update_gallery_prefs({"wall": "charcoal"})


# ---------------------------------------------------------------------------
# Personal Artwork Drafts (Seal Canvas "Save & Finish Later" gallery)
# ---------------------------------------------------------------------------

def drafts_dir() -> Path:
    path = user_files_dir() / "drafts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _drafts_index_path() -> Path:
    return drafts_dir() / "index.json"


def _load_drafts_index() -> List[Dict[str, Any]]:
    path = _drafts_index_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_drafts_index(items: List[Dict[str, Any]]) -> None:
    path = _drafts_index_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def save_draft(
    *,
    layer_png_bytes: bytes,
    thumb_png_bytes: bytes,
    bg_color: str,
    width: int,
    height: int,
    text_boxes: List[Dict[str, Any]],
    title: str = "Untitled Seal",
    draft_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Save or update an editable Seal Canvas draft."""
    import secrets

    did = draft_id or secrets.token_hex(6)
    ddir = drafts_dir()
    (ddir / f"{did}_layer.png").write_bytes(layer_png_bytes)
    (ddir / f"{did}_thumb.png").write_bytes(thumb_png_bytes)
    (ddir / f"{did}_meta.json").write_text(
        json.dumps(
            {
                "id": did,
                "bgColor": bg_color,
                "width": int(width),
                "height": int(height),
                "textBoxes": list(text_boxes or []),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    items = _load_drafts_index()
    now = int(time.time())
    entry = {
        "id": did,
        "title": (title or "Untitled Seal").strip() or "Untitled Seal",
        "width": int(width),
        "height": int(height),
        "bgColor": bg_color,
        "updated_at": now,
    }
    replaced = False
    for idx, old in enumerate(items):
        if old.get("id") == did:
            items[idx] = entry
            replaced = True
            break
    if not replaced:
        items.insert(0, entry)
    else:
        items.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
    _save_drafts_index(items)
    return entry


def list_drafts() -> List[Dict[str, Any]]:
    import base64

    ddir = drafts_dir()
    out: List[Dict[str, Any]] = []
    for entry in _load_drafts_index():
        did = entry.get("id")
        if not did:
            continue
        thumb_path = ddir / f"{did}_thumb.png"
        layer_path = ddir / f"{did}_layer.png"
        if not layer_path.exists():
            continue
        rec = dict(entry)
        if thumb_path.exists():
            rec["thumbUrl"] = "data:image/png;base64," + base64.b64encode(thumb_path.read_bytes()).decode("ascii")
        else:
            rec["thumbUrl"] = ""
        out.append(rec)
    return out


def load_draft(draft_id: str) -> Optional[Dict[str, Any]]:
    import base64

    ddir = drafts_dir()
    layer_path = ddir / f"{draft_id}_layer.png"
    meta_path = ddir / f"{draft_id}_meta.json"
    if not layer_path.exists() or not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    index_entry = next((x for x in _load_drafts_index() if x.get("id") == draft_id), {})
    meta["title"] = index_entry.get("title", "Untitled Seal")
    meta["layerUrl"] = "data:image/png;base64," + base64.b64encode(layer_path.read_bytes()).decode("ascii")
    return meta


def delete_draft(draft_id: str) -> None:
    ddir = drafts_dir()
    for suf in ("_layer.png", "_thumb.png", "_meta.json"):
        try:
            (ddir / f"{draft_id}{suf}").unlink(missing_ok=True)
        except OSError:
            pass
    items = [x for x in _load_drafts_index() if x.get("id") != draft_id]
    _save_drafts_index(items)


def list_records() -> List[ChallengeRecord]:
    state = load_state()
    records: List[ChallengeRecord] = []
    for item in state.get("challenges", []):
        try:
            rec = ChallengeRecord.from_dict(item)
            if (challenges_dir() / rec.filename).exists():
                records.append(rec)
        except Exception:
            continue
    return records


def get_record(challenge_id: str) -> Optional[ChallengeRecord]:
    for rec in list_records():
        if rec.challenge_id == challenge_id:
            return rec
    return None


def get_active_record() -> Optional[ChallengeRecord]:
    records = list_records()
    if not records:
        return None
    active_id = load_state().get("active_id")
    for rec in records:
        if rec.challenge_id == active_id:
            return rec
    return records[0]


def set_active_id(challenge_id: str) -> None:
    state = load_state()
    state["active_id"] = challenge_id
    save_state(state)


def cycle_active(delta: int) -> Optional[ChallengeRecord]:
    records = list_records()
    if not records:
        return None
    if len(records) == 1:
        return records[0]
    current = get_active_record()
    idx = next((i for i, r in enumerate(records) if current and r.challenge_id == current.challenge_id), 0)
    nxt = records[(idx + delta) % len(records)]
    set_active_id(nxt.challenge_id)
    return nxt


def update_record(record: ChallengeRecord) -> None:
    state = load_state()
    updated = False
    items = []
    for item in state.get("challenges", []):
        if item.get("challenge_id") == record.challenge_id:
            items.append(record.to_dict())
            updated = True
        else:
            items.append(item)
    if not updated:
        items.append(record.to_dict())
    state["challenges"] = items
    save_state(state)


def update_record_layout(challenge_id: str, layout: Dict[str, Any]) -> Optional[ChallengeRecord]:
    rec = get_record(challenge_id)
    if not rec:
        return None
    if "pos_x" in layout and layout["pos_x"] is not None:
        rec.pos_x = float(layout["pos_x"])
    if "pos_y" in layout and layout["pos_y"] is not None:
        rec.pos_y = float(layout["pos_y"])
    if "scale" in layout and layout["scale"] is not None:
        rec.scale = max(0.5, min(2.0, float(layout["scale"])))
    if "rotation" in layout and layout["rotation"] is not None:
        rec.rotation = max(-20.0, min(20.0, float(layout["rotation"])))
    if "frame_style" in layout and layout["frame_style"] in VALID_FRAMES:
        rec.frame_style = str(layout["frame_style"])
    if "z_index" in layout and layout["z_index"] is not None:
        rec.z_index = int(layout["z_index"])
    update_record(rec)
    return rec


def update_bulk_layouts(layouts: List[Dict[str, Any]]) -> None:
    state = load_state()
    by_id = {str(entry["id"]): entry for entry in layouts if "id" in entry}
    items = []
    for item in state.get("challenges", []):
        cid = str(item.get("challenge_id"))
        if cid in by_id:
            rec = ChallengeRecord.from_dict(item)
            upd = by_id[cid]
            if "pos_x" in upd and upd["pos_x"] is not None:
                rec.pos_x = float(upd["pos_x"])
            if "pos_y" in upd and upd["pos_y"] is not None:
                rec.pos_y = float(upd["pos_y"])
            if "scale" in upd and upd["scale"] is not None:
                rec.scale = max(0.5, min(2.0, float(upd["scale"])))
            if "rotation" in upd and upd["rotation"] is not None:
                rec.rotation = max(-20.0, min(20.0, float(upd["rotation"])))
            if "z_index" in upd and upd["z_index"] is not None:
                rec.z_index = int(upd["z_index"])
            if "frame_style" in upd and upd["frame_style"] in VALID_FRAMES:
                rec.frame_style = str(upd["frame_style"])
            items.append(rec.to_dict())
        else:
            items.append(item)
    state["challenges"] = items
    save_state(state)


def set_challenge_hidden(challenge_id: str, hidden: bool) -> Optional[ChallengeRecord]:
    rec = get_record(challenge_id)
    if not rec:
        return None
    rec.hidden_from_home = bool(hidden)
    update_record(rec)
    return rec


def unhide_all_home() -> None:
    state = load_state()
    changed = False
    for item in state.get("challenges", []):
        if item.get("hidden_from_home"):
            item["hidden_from_home"] = False
            changed = True
    if changed:
        save_state(state)


def reset_challenge_progress(
    challenge_id: str,
    *,
    new_baseline_mature: int = 0,
    now_ms: Optional[int] = None,
) -> Optional[ChallengeRecord]:
    """Reset a challenge's progress back to 0% without removing or altering its layout."""
    rec = get_record(challenge_id)
    if not rec:
        return None
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    active = get_active_record()
    rec.started_at_ms = ts
    rec.tracking_started_ms = ts if (active and active.challenge_id == rec.challenge_id) else None
    rec.accumulated_reviews = 0
    rec.accumulated_correct = 0
    rec.accumulated_incorrect = 0
    rec.accumulated_relearned = 0
    rec.accumulated_minutes = 0.0
    rec.accumulated_mature = 0
    rec.baseline_mature = int(new_baseline_mature)
    rec.due_zero_dates = []
    rec.completed_at = None
    update_record(rec)
    return rec


def bank_record_progress(record: ChallengeRecord, col: Any, min_review_ms: int = 0) -> None:
    """Bank live revlog progress into accumulated counters and pause tracking."""
    if record.tracking_started_ms is None:
        return
    try:
        header = load_challenge_header(record)
        deck_filter = record.effective_decks(header.deck_filter)
    except Exception:
        deck_filter = record.effective_decks("")

    from .stats import count_mature_cards, query_revlog_stats

    total, correct, incorrect, relearned, minutes = query_revlog_stats(
        col,
        started_at_ms=record.tracking_started_ms,
        deck_filter=deck_filter,
        min_review_ms=min_review_ms,
    )
    record.accumulated_reviews += total
    record.accumulated_correct += correct
    record.accumulated_incorrect += incorrect
    record.accumulated_relearned += relearned
    record.accumulated_minutes += minutes
    record.accumulated_mature += max(
        0,
        count_mature_cards(col, deck_filter=deck_filter) - int(record.baseline_mature),
    )
    record.tracking_started_ms = None
    update_record(record)


def switch_active_challenge(new_id: str, col: Any, min_review_ms: int = 0, now_ms: Optional[int] = None) -> Optional[ChallengeRecord]:
    """Pause the previously active challenge (banking progress) and activate new_id."""
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    prev = get_active_record()
    if prev and prev.challenge_id != new_id and prev.tracking_started_ms is not None:
        bank_record_progress(prev, col, min_review_ms=min_review_ms)

    nxt = get_record(new_id)
    if not nxt:
        return None

    try:
        header = load_challenge_header(nxt)
        deck_filter = nxt.effective_decks(header.deck_filter)
    except Exception:
        deck_filter = nxt.effective_decks("")

    from .stats import count_mature_cards

    # Only start tracking clock if switching from paused (or never started)
    if prev is None or prev.challenge_id != new_id or nxt.tracking_started_ms is None:
        nxt.tracking_started_ms = ts
        nxt.baseline_mature = count_mature_cards(col, deck_filter=deck_filter)
        update_record(nxt)

    set_active_id(new_id)
    return nxt


def set_challenge_decks(
    challenge_id: str,
    decks: List[str],
    col: Any,
    min_review_ms: int = 0,
    now_ms: Optional[int] = None,
) -> Optional[ChallengeRecord]:
    """Update the receiver's chosen decks for a challenge, banking any prior active progress cleanly."""
    rec = get_record(challenge_id)
    if not rec:
        return None
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    was_tracking = rec.tracking_started_ms is not None
    if was_tracking:
        bank_record_progress(rec, col, min_review_ms=min_review_ms)
    cleaned = [d.strip() for d in decks if d and d.strip()]
    rec.selected_decks = cleaned  # [] explicitly means All Decks
    rec.deck_filter_override = None
    from .stats import count_mature_cards

    rec.baseline_mature = count_mature_cards(col, deck_filter=cleaned)
    if was_tracking:
        rec.tracking_started_ms = ts
    update_record(rec)
    return rec


def import_seal_file(
    src_path: str,
    *,
    baseline_mature: int = 0,
    deck_filter_override: Optional[str] = None,
    selected_decks: Optional[List[str]] = None,
    col: Any = None,
    min_review_ms: int = 0,
) -> Tuple[ChallengeHeader, ChallengeRecord]:
    blob = Path(src_path).read_bytes()
    header = read_header(blob)

    # Bank currently active challenge so only one challenge progresses at a time
    if col is not None:
        prev = get_active_record()
        if prev and prev.challenge_id != header.challenge_id and prev.tracking_started_ms is not None:
            bank_record_progress(prev, col, min_review_ms=min_review_ms)

    dest_name = f"{header.challenge_id}.ankiseal"
    dest_path = challenges_dir() / dest_name
    dest_path.write_bytes(blob)

    state = load_state()
    existing = next(
        (c for c in state["challenges"] if c.get("challenge_id") == header.challenge_id),
        None,
    )
    now_ms = int(time.time() * 1000)
    if existing:
        record = ChallengeRecord.from_dict(existing)
        record.tracking_started_ms = now_ms
        if selected_decks is not None:
            record.selected_decks = [d.strip() for d in selected_decks if d and d.strip()]
    else:
        count = len(state["challenges"])
        record = ChallengeRecord(
            challenge_id=header.challenge_id,
            filename=dest_name,
            started_at_ms=now_ms,
            tracking_started_ms=now_ms,
            baseline_mature=int(baseline_mature),
            due_zero_dates=[],
            deck_filter_override=deck_filter_override,
            selected_decks=([d.strip() for d in selected_decks if d and d.strip()] if selected_decks is not None else None),
            completed_at=None,
            pos_x=90.0 + (count % 3) * 290.0,
            pos_y=70.0 + (count // 3) * 290.0,
            scale=1.0,
            rotation=0.0,
            frame_style="cream",
            z_index=count + 1,
        )
        state["challenges"].append(record.to_dict())

    state["active_id"] = record.challenge_id
    save_state(state)
    return header, record


def remove_challenge(challenge_id: str) -> None:
    state = load_state()
    kept = []
    for item in state.get("challenges", []):
        if item.get("challenge_id") == challenge_id:
            fname = item.get("filename")
            if fname:
                path = challenges_dir() / fname
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            kept.append(item)
    state["challenges"] = kept
    if state.get("active_id") == challenge_id:
        state["active_id"] = kept[0]["challenge_id"] if kept else None
    save_state(state)


def load_challenge_header(record: ChallengeRecord) -> ChallengeHeader:
    path = challenges_dir() / record.filename
    return read_header(path.read_bytes())


def load_challenge_unsealed(record: ChallengeRecord) -> Tuple[ChallengeHeader, bytes, str]:
    path = challenges_dir() / record.filename
    blob = path.read_bytes()
    if not blob:
        raise SealFormatError("Challenge file is empty.")
    return unseal_challenge(blob)

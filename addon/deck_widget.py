"""Deck Browser widget: featured sealed artwork + embedded customizable Gallery Wall."""

from __future__ import annotations

import base64
import datetime as dt
import html
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from aqt import gui_hooks, mw
from aqt.deckbrowser import DeckBrowser, DeckBrowserContent
from aqt.qt import QFileDialog, QMessageBox
from aqt.utils import showInfo, tooltip
from aqt.webview import WebContent

from .link_share import DEFAULT_WORKER_URL
from .seal_format import SealFormatError
from .stats import (
    count_due_reviews_now,
    evaluate_challenge,
    format_goal_label,
)
from .storage import (
    ChallengeRecord,
    get_active_record,
    get_gallery_prefs,
    list_records,
    load_challenge_header,
    load_challenge_unsealed,
    load_custom_bg_data_url,
    remove_challenge,
    set_challenge_hidden,
    switch_active_challenge,
    unhide_all_home,
    update_bulk_layouts,
    update_gallery_prefs,
    update_record,
    update_record_layout,
)

_ADDON_PACKAGE: str = ""
_ON_OPEN_GALLERY = None
_ON_CREATE = None
_ON_IMPORT = None
_ON_RESET = None
_ON_PICK_BG = None
_ON_PICK_DECKS = None
_YES_BTN = getattr(QMessageBox, "StandardButton", QMessageBox).Yes


def configure(
    addon_package: str,
    on_open_gallery=None,
    on_create=None,
    on_import=None,
    on_reset=None,
    on_pick_bg=None,
    on_pick_decks=None,
) -> None:
    global _ADDON_PACKAGE, _ON_OPEN_GALLERY, _ON_CREATE, _ON_IMPORT, _ON_RESET, _ON_PICK_BG, _ON_PICK_DECKS
    _ADDON_PACKAGE = addon_package
    _ON_OPEN_GALLERY = on_open_gallery
    _ON_CREATE = on_create
    _ON_IMPORT = on_import
    _ON_RESET = on_reset
    _ON_PICK_BG = on_pick_bg
    _ON_PICK_DECKS = on_pick_decks


def get_config() -> dict:
    cfg = mw.addonManager.getConfig(_ADDON_PACKAGE or __name__) or {}
    return {
        "default_deck_filter": str(cfg.get("default_deck_filter", "AnKing")),
        "show_on_deck_browser": bool(cfg.get("show_on_deck_browser", True)),
        "show_gallery_on_deck_browser": bool(cfg.get("show_gallery_on_deck_browser", True)),
        "show_stats_tooltip": bool(cfg.get("show_stats_tooltip", True)),
        "min_review_ms": int(cfg.get("min_review_ms", 0)),
        "max_image_dim": int(cfg.get("max_image_dim", 1200)),
        "jpeg_quality": int(cfg.get("jpeg_quality", 86)),
        "canvas_max_width": int(cfg.get("canvas_max_width", 460)),
        "share_worker_url": str(cfg.get("share_worker_url") or "").strip() or DEFAULT_WORKER_URL,
        "share_upload_key": str(cfg.get("share_upload_key", "")),
    }


def _study_day_key() -> str:
    """Return a stable YYYY-MM-DD key respecting Anki's day cutoff."""
    if not mw or not mw.col:
        return dt.date.today().isoformat()
    cutoff = mw.col.sched.day_cutoff
    return dt.datetime.fromtimestamp(cutoff - 43200).date().isoformat()


def effective_deck_filter(record: ChallengeRecord, header_deck_filter: str) -> List[str]:
    return record.effective_decks(header_deck_filter)


def format_deck_label(decks: List[str]) -> str:
    if not decks:
        return "All decks"
    if len(decks) == 1:
        return decks[0]
    return f"{decks[0]} + {len(decks) - 1} more"


def record_due_zero_progress() -> None:
    """Silently record today as due-zero ONLY for the currently active due_zero_days challenge."""
    if not mw or not mw.col:
        return
    rec = get_active_record()
    if not rec:
        return
    day_key = _study_day_key()
    cfg = get_config()
    try:
        header = load_challenge_header(rec)
    except Exception:
        return
    if header.goal_type != "due_zero_days":
        return
    if day_key in rec.due_zero_dates:
        return
    deck_filter = effective_deck_filter(rec, header.deck_filter)
    due_now = count_due_reviews_now(mw.col, deck_filter=deck_filter)
    if due_now == 0:
        prog = evaluate_challenge(
            mw.col,
            goal_type="reviews",
            goal_target=1,
            started_at_ms=(mw.col.sched.day_cutoff - 86400) * 1000,
            deck_filter=deck_filter,
            min_review_ms=cfg["min_review_ms"],
        )
        if prog.total_reviews > 0:
            rec.due_zero_dates.append(day_key)
            update_record(rec)


def build_gallery_payload() -> Dict[str, Any]:
    """Shared gallery payload used by both the Deck Browser wall and Gallery window."""
    cfg = get_config()
    items: List[Dict[str, Any]] = []
    active_rec = get_active_record()
    active_id = active_rec.challenge_id if active_rec else None

    for rec in list_records():
        try:
            header, image_bytes, secret_message = load_challenge_unsealed(rec)
        except SealFormatError:
            continue

        is_active = rec.challenge_id == active_id
        # Ensure legacy records without tracking_started_ms start tracking if active
        if is_active and rec.tracking_started_ms is None and rec.completed_at is None:
            rec.tracking_started_ms = rec.started_at_ms
            update_record(rec)

        decks = effective_deck_filter(rec, header.deck_filter)
        prog = evaluate_challenge(
            mw.col,
            goal_type=header.goal_type,
            goal_target=header.goal_target,
            started_at_ms=rec.tracking_started_ms,
            deck_filter=decks,
            baseline_mature=rec.baseline_mature,
            due_zero_dates=rec.due_zero_dates,
            min_review_ms=cfg["min_review_ms"],
            accumulated_reviews=rec.accumulated_reviews,
            accumulated_correct=rec.accumulated_correct,
            accumulated_incorrect=rec.accumulated_incorrect,
            accumulated_relearned=rec.accumulated_relearned,
            accumulated_minutes=rec.accumulated_minutes,
            accumulated_mature=rec.accumulated_mature,
            is_tracking=is_active and (rec.tracking_started_ms is not None),
        )

        if prog.is_complete and rec.completed_at is None:
            rec.completed_at = int(time.time())
            update_record(rec)

        data_url = f"data:{header.image_mime};base64," + base64.b64encode(image_bytes).decode("ascii")
        items.append(
            {
                "id": rec.challenge_id,
                "sender": header.sender,
                "hint": header.hint,
                "secretMessage": secret_message if prog.is_complete else "",
                "isComplete": prog.is_complete,
                "isActive": is_active,
                "hiddenFromHome": bool(rec.hidden_from_home),
                "goalLabel": format_goal_label(header.goal_type, prog.current_value, header.goal_target),
                "currentVal": prog.current_value,
                "targetVal": prog.goal_target,
                "deckLabel": format_deck_label(decks),
                "accText": f"{prog.accuracy_pct}% acc" if prog.accuracy_pct is not None else "",
                "reviewCorrect": int(prog.review_correct),
                "reviewIncorrect": int(prog.review_incorrect),
                "pct": int(round(prog.progress_ratio * 100)),
                "progress": prog.progress_ratio,
                "mode": header.reveal_mode,
                "seed": header.seed,
                "kintsugi": header.kintsugi,
                "relearnedLapses": prog.relearned_lapses,
                "dataUrl": data_url,
                "posX": rec.pos_x,
                "posY": rec.pos_y,
                "scale": rec.scale,
                "rotation": rec.rotation,
                "frameStyle": rec.frame_style,
                "zIndex": rec.z_index,
            }
        )

    completed_items = [it for it in items if it.get("isComplete")]
    return {
        "activeId": active_id,
        "prefs": get_gallery_prefs(),
        "customBgUrl": load_custom_bg_data_url(),
        "items": items,
        "galleryItems": completed_items,
    }


def _asset_version(rel_path: str) -> int:
    try:
        return int((Path(__file__).parent / rel_path).stat().st_mtime)
    except OSError:
        return 1


def on_webview_will_set_content(web_content: WebContent, context: Optional[Any]) -> None:
    if isinstance(context, DeckBrowser) and _ADDON_PACKAGE:
        re_v = _asset_version("web/reveal_engine.js")
        dg_v = _asset_version("web/deck_gallery.js")
        web_content.js.append(f"/_addons/{_ADDON_PACKAGE}/web/reveal_engine.js?v={re_v}")
        web_content.js.append(f"/_addons/{_ADDON_PACKAGE}/web/deck_gallery.js?v={dg_v}")


def _build_wip_row_html(items: List[Dict[str, Any]]) -> str:
    """Render visible incomplete Works in Progress side-by-side in clean wrapping rows."""
    cfg = get_config()
    in_progress = [it for it in items if not it.get("isComplete")]
    visible = [it for it in in_progress if not it.get("hiddenFromHome")]
    hidden_count = len(in_progress) - len(visible)

    cards_html = []
    js_entries = []
    for idx, item in enumerate(visible):
        cid_attr = html.escape(item["id"], quote=True)
        canvas_id = f"sa-wip-canvas-{idx}"
        sender_html = html.escape(item["sender"])
        deck_html = html.escape(item["deckLabel"])
        pct_val = max(0, min(100, int(item["pct"])))
        incorrect_cnt = int(item.get("reviewIncorrect") or 0)
        target_cnt = max(1, int(item.get("targetVal") or 1))
        miss_pct = 0 if item["isComplete"] or incorrect_cnt <= 0 else min(
            100 - pct_val,
            max(2, round((incorrect_cnt / target_cnt) * 100)),
        )
        if item["isComplete"]:
            status_cls = "sa-pill-done"
            status_txt = "Complete"
            card_extra = "sa-card-done"
            bar_cls = "sa-bar-done"
        elif item["isActive"]:
            status_cls = "sa-pill-active"
            status_txt = "Active"
            card_extra = "sa-card-active"
            bar_cls = "sa-bar-active"
        else:
            status_cls = "sa-pill-paused"
            status_txt = "Paused"
            card_extra = ""
            bar_cls = "sa-bar-paused"

        fill_bar_html = (
            f'<div class="sa-bar-fill {bar_cls}" style="width:{pct_val}%;"></div>'
            if pct_val > 0
            else ""
        )
        miss_bar_html = (
            f'<div class="sa-bar-miss" style="width:{miss_pct}%;"></div>'
            if miss_pct > 0
            else ""
        )
        bar_title = (
            f"{item['currentVal']:,} / {target_cnt:,} passing · {incorrect_cnt:,} Again"
            if incorrect_cnt > 0
            else f"{item['currentVal']:,} / {target_cnt:,} passing"
        )
        bar_title_attr = html.escape(bar_title, quote=True)
        count_text = f"{item['currentVal']:,} / {item['targetVal']:,}"

        if item["isComplete"] and item["secretMessage"]:
            caption_html = f'<div class="sa-secret">{html.escape(item["secretMessage"])}</div>'
        elif item["hint"]:
            caption_html = f'<div class="sa-hint">{html.escape(item["hint"])}</div>'
        else:
            caption_html = ""

        stats_extra = []
        if cfg["show_stats_tooltip"]:
            if item["accText"]:
                stats_extra.append(html.escape(item["accText"]))
        extra_html = f'<span class="sa-extra">{" &middot; ".join(stats_extra)}</span>' if stats_extra else ""

        activate_btn = (
            ""
            if item["isActive"] or item["isComplete"]
            else f'<button class="sa-btn sa-btn-primary" type="button" onclick="pycmd(\'sealed_art:activate:{cid_attr}\')">Work on This</button>'
        )
        save_btn = (
            f'<button class="sa-btn sa-btn-primary" type="button" onclick="window.__sealedArtSaveId(\'{canvas_id}\')">Save PNG</button>'
            if item["isComplete"]
            else ""
        )

        cards_html.append(
            f"""
  <div class="sa-card {card_extra}">
    <div class="sa-head">
      <div class="sa-head-left">
        <span class="sa-pill {status_cls}">{status_txt}</span>
        <span class="sa-sender">From {sender_html}</span>
      </div>
      <div class="sa-head-right">
        <span class="sa-count">{count_text}</span>
      </div>
    </div>

    <div class="sa-art-stage">
      <div class="sa-frame akg-frame-box akg-frame-{html.escape(item.get('frameStyle', 'cream'))}">
        <canvas id="{canvas_id}" class="sa-canvas"></canvas>
      </div>
    </div>

    <div class="sa-progress-wrap">
      <div class="sa-bar" title="{bar_title_attr}">{fill_bar_html}{miss_bar_html}</div>
      <div class="sa-deck-line">{deck_html}{extra_html}</div>
    </div>

    {caption_html}

    <div class="sa-foot">
      <div class="sa-foot-group">
        <button class="sa-btn" type="button" onclick="pycmd('sealed_art:pick_decks_id:{cid_attr}')">Decks</button>
        {activate_btn}
      </div>
      <div class="sa-foot-group">
        <button class="sa-btn" type="button" onclick="pycmd('sealed_art:hide:{cid_attr}')">Hide</button>
        <button class="sa-btn" type="button" onclick="pycmd('sealed_art:reset_id:{cid_attr}')">Reset</button>
        {save_btn}
      </div>
    </div>
  </div>"""
        )

        js_entries.append(
            {
                "canvasId": canvas_id,
                "dataUrl": item["dataUrl"],
                "progress": item["progress"],
                "mode": item["mode"],
                "seed": item["seed"],
                "kintsugi": item["kintsugi"],
                "relearnedLapses": item["relearnedLapses"],
            }
        )

    js_payload = json.dumps(js_entries).replace("</", "<\\/")
    if not visible:
        return ""

    return f"""
<style>
  .sa-grid {{
    margin: 20px auto 10px;
    max-width: 1120px;
    width: calc(100% - 28px);
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    align-items: stretch;
    gap: 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  }}
  .sa-card {{
    flex: 1 1 300px;
    max-width: 350px;
    min-width: 270px;
    display: flex;
    flex-direction: column;
    padding: 13px 14px 12px;
    border-radius: 16px;
    background: #ffffff;
    border: 1px solid rgba(15, 23, 42, 0.10);
    box-shadow: 0 10px 28px rgba(15, 23, 42, 0.09);
    text-align: center;
    color: #0f172a;
    box-sizing: border-box;
  }}
  .nightMode .sa-card, .night_mode .sa-card {{
    background: #1e293b;
    border-color: rgba(148, 163, 184, 0.18);
    box-shadow: 0 14px 36px rgba(2, 6, 23, 0.42);
    color: #f1f5f9;
  }}
  .sa-card-active {{
    border-color: rgba(56, 189, 248, 0.55) !important;
  }}
  .sa-card-done {{
    border-color: rgba(52, 211, 153, 0.45) !important;
  }}
  .sa-head {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 11px;
  }}
  .sa-head-left, .sa-head-right {{
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }}
  .sa-pill {{
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 0.07em;
    text-transform: uppercase;
    padding: 2px 6px;
    border-radius: 999px;
    flex-shrink: 0;
  }}
  .sa-pill-active {{ background: rgba(56, 189, 248, 0.18); color: #0284c7; }}
  .nightMode .sa-pill-active, .night_mode .sa-pill-active {{ color: #7dd3fc; }}
  .sa-pill-done {{ background: rgba(52, 211, 153, 0.18); color: #059669; }}
  .nightMode .sa-pill-done, .night_mode .sa-pill-done {{ color: #6ee7b7; }}
  .sa-pill-paused {{ background: rgba(148, 163, 184, 0.18); color: #64748b; }}
  .nightMode .sa-pill-paused, .night_mode .sa-pill-paused {{ color: #94a3b8; }}
  .sa-sender {{
    font-size: 11.5px;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .sa-count {{
    font-size: 11px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    opacity: 0.72;
    white-space: nowrap;
  }}
  .sa-art-stage {{
    display: flex;
    justify-content: center;
    align-items: center;
    min-height: 170px;
  }}
  .sa-frame {{
    display: inline-block;
    width: fit-content;
    line-height: 0;
    border-radius: 4px;
  }}
  .sa-canvas {{
    display: block;
    max-width: 240px;
    max-height: 220px;
    width: auto;
    height: auto;
    border-radius: 2px;
  }}
  .sa-progress-wrap {{
    margin: 12px auto 0;
    width: 100%;
    max-width: 260px;
  }}
  .sa-bar {{
    display: flex;
    align-items: stretch;
    gap: 1.5px;
    height: 5px;
    border-radius: 999px;
    background: rgba(148, 163, 184, 0.24);
    overflow: hidden;
  }}
  .sa-bar-fill {{ height: 100%; border-radius: 999px; flex-shrink: 0; }}
  .sa-bar-miss {{ height: 100%; background: #ef4444; border-radius: 999px; flex-shrink: 0; opacity: 0.92; }}
  .sa-bar-active {{ background: #38bdf8; }}
  .sa-bar-done {{ background: #34d399; }}
  .sa-bar-paused {{ background: #94a3b8; }}
  .sa-deck-line {{
    margin-top: 6px;
    font-size: 10px;
    opacity: 0.65;
  }}
  .sa-extra {{ margin-left: 5px; opacity: 0.85; }}
  .sa-hint {{
    margin: 7px auto 15px;
    max-width: 270px;
    font-size: 11.5px;
    opacity: 0.78;
    line-height: 1.38;
    text-wrap: balance;
  }}
  .sa-secret {{
    margin: 7px auto 15px;
    max-width: 270px;
    font-size: 14.5px;
    font-weight: 600;
    line-height: 1.32;
    letter-spacing: -0.01em;
    text-wrap: balance;
  }}
  .sa-foot {{
    margin-top: auto;
    padding-top: 12px;
    border-top: 1px solid rgba(148, 163, 184, 0.16);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }}
  .sa-foot-group {{
    display: flex;
    align-items: center;
    gap: 5px;
  }}
  .sa-btn, .sa-icon-btn {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    font-size: 10.5px;
    font-weight: 600;
    padding: 4px 8px;
    border-radius: 7px;
    border: 1px solid rgba(148, 163, 184, 0.28);
    background: rgba(148, 163, 184, 0.10);
    color: inherit;
    cursor: pointer;
    transition: background 0.14s, border-color 0.14s;
  }}
  .sa-icon-btn {{
    padding: 1px 6px;
    font-size: 13px;
    line-height: 1.2;
    opacity: 0.65;
  }}
  .sa-btn:hover, .sa-icon-btn:hover {{
    background: rgba(148, 163, 184, 0.20);
    border-color: rgba(148, 163, 184, 0.45);
    opacity: 1;
  }}
  .sa-btn-primary {{
    background: #38bdf8;
    border-color: #38bdf8;
    color: #0c4a6e;
  }}
  .sa-btn-primary:hover {{ background: #7dd3fc; border-color: #7dd3fc; }}
  .sa-unhide-row {{
    margin: 4px auto 8px;
    text-align: center;
  }}
</style>
<div class="sa-grid">{"".join(cards_html)}</div>
<script>
(function () {{
  const entries = {js_payload};
  if (!window.SealedArtEngine) return;
  entries.forEach(function (entry) {{
    const canvas = document.getElementById(entry.canvasId);
    if (!canvas) return;
    const img = new Image();
    img.onload = function () {{
      const maxDim = 560;
      const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
      const w = Math.max(120, Math.round(img.naturalWidth * scale));
      const h = Math.max(120, Math.round(img.naturalHeight * scale));
      const analysis = window.SealedArtEngine.analyzeImage(img, w, h);
      window.SealedArtEngine.renderReveal(canvas, analysis, {{
        progress: entry.progress,
        mode: entry.mode,
        seed: entry.seed,
        kintsugi: entry.kintsugi,
        relearnedLapses: entry.relearnedLapses,
        spoilerStrength: 0.78,
      }});
    }};
    img.src = entry.dataUrl;
  }});
  window.__sealedArtSaveId = function (id) {{
    const c = document.getElementById(id);
    if (!c) return;
    try {{ pycmd("sealed_art:save_png:" + c.toDataURL("image/png")); }} catch (e) {{}}
  }};
}})();
</script>
"""


def _build_embedded_gallery_html(gallery_data: Dict[str, Any]) -> str:
    all_items = gallery_data.get("items") or []
    completed_only = [it for it in all_items if it.get("isComplete")]
    in_progress = [it for it in all_items if not it.get("isComplete")]
    hidden_wip_count = sum(1 for it in in_progress if it.get("hiddenFromHome"))
    # Gallery wall strictly displays completed artworks only!
    wall_payload = dict(gallery_data)
    wall_payload["items"] = completed_only
    data_json = json.dumps(wall_payload).replace("</", "<\\/")

    prefs = gallery_data.get("prefs") or {}
    is_locked = bool(prefs.get("home_locked", False))
    is_min = bool(prefs.get("home_minimized", False))
    is_header_hidden = bool(prefs.get("home_header_hidden", False))
    hidden_btn_html = (
        f'<button type="button" id="akg-btn-progress" '
        f'title="Show hidden in-progress artwork above the gallery" '
        f'onclick="pycmd(\'sealed_art:unhide_all\')">'
        f'<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
        f'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f'<path d="M1.5 8s2.5-4.5 6.5-4.5S14.5 8 14.5 8s-2.5 4.5-6.5 4.5S1.5 8 1.5 8Z"/>'
        f'<circle cx="8" cy="8" r="2"/></svg>'
        f'<span class="akg-progress-lbl">Progress</span>'
        f'<span>({hidden_wip_count})</span></button>'
        if hidden_wip_count > 0
        else ""
    )
    mini_badge_html = (
        f'<span class="akg-mini-count" title="{hidden_wip_count} hidden in-progress seal(s)">'
        f'{hidden_wip_count}</span>'
        if hidden_wip_count > 0
        else ""
    )
    root_classes = []
    if is_locked:
        root_classes.append("akg-locked")
    if is_min:
        root_classes.append("akg-minimized")
    if is_header_hidden:
        root_classes.append("akg-header-hidden")
    root_cls = f' class="{" ".join(root_classes)}"' if root_classes else ""
    lock_cls = ' class="akg-active"' if is_locked else ""
    if is_locked:
        lock_inner = (
            '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<rect x="3" y="7" width="10" height="7" rx="1.5"/>'
            '<path d="M5 7V5a3 3 0 0 1 6 0v2"/></svg>'
        )
        lock_title = "Locked — click to unlock dragging and resizing"
    else:
        lock_inner = (
            '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<rect x="3" y="7" width="10" height="7" rx="1.5"/>'
            '<path d="M5 7V5a3 3 0 0 1 5.6-1.5"/></svg>'
        )
        lock_title = "Unlocked — click to lock the gallery in place"
    return f"""
<style>
  #akg-root {{
    margin: 20px auto 28px;
    max-width: 960px;
    width: calc(100% - 28px);
    text-align: left;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    position: relative;
  }}
  #akg-root[data-home-mode="below"] {{
    margin: 20px auto 28px;
  }}
  #akg-root[data-home-mode="center"] {{
    margin: 28px auto 36px;
    max-width: 1180px;
    width: calc(100% - 36px);
  }}
  #akg-root[data-home-mode="full"] {{
    margin: 14px 0 20px;
    max-width: none;
    width: 100%;
  }}
  #akg-root[data-home-mode="full"] .akg-shell {{
    border-radius: 0;
    border-left: none;
    border-right: none;
  }}
  #akg-root[data-home-mode="float"] {{
    position: absolute;
    z-index: 400;
    margin: 0;
    max-width: calc(100vw - 16px);
    width: 420px;
  }}
  #akg-root .akg-bar {{
    cursor: grab;
  }}
  #akg-root.akg-locked .akg-bar {{
    cursor: default;
  }}
  #akg-root.akg-locked .akg-box-resize {{
    display: none;
  }}
  #akg-root.akg-locked .akg-wall,
  #akg-root.akg-locked .akg-readonly,
  #akg-root.akg-locked .akg-pannable {{
    cursor: default !important;
  }}
  #akg-btn-lock {{
    display: inline-flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
  }}
  #akg-root.akg-box-dragging .akg-bar {{
    cursor: grabbing;
  }}
  #akg-root.akg-box-dragging .akg-shell {{
    box-shadow: 0 28px 65px rgba(0, 0, 0, 0.52);
    outline: 2px solid rgba(56, 189, 248, 0.55);
  }}
  .akg-box-resize {{
    position: absolute;
    right: 4px;
    bottom: 4px;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    z-index: 40;
    border-radius: 4px;
    background:
      linear-gradient(135deg, transparent 42%, rgba(228, 191, 106, 0.8) 44%, rgba(228, 191, 106, 0.8) 54%, transparent 56%),
      linear-gradient(135deg, transparent 68%, rgba(228, 191, 106, 0.9) 70%, rgba(228, 191, 106, 0.9) 80%, transparent 82%);
  }}
  #akg-root * {{ box-sizing: border-box; }}
  .akg-shell {{
    position: relative;
    border-radius: 14px;
    overflow: hidden;
    border: 1px solid rgba(15, 23, 42, 0.14);
    box-shadow: 0 12px 32px rgba(15, 23, 42, 0.11);
    background: #ffffff;
  }}
  .nightMode .akg-shell, .night_mode .akg-shell {{
    border: 1px solid rgba(255, 255, 255, 0.11);
    box-shadow: 0 18px 46px rgba(0, 0, 0, 0.30);
    background: #1a1815;
  }}
  .akg-bar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 5px 8px;
    padding: 6px 9px;
    background: #f8fafc;
    border-bottom: 1px solid rgba(15, 23, 42, 0.10);
    color: #0f172a;
  }}
  .nightMode .akg-bar, .night_mode .akg-bar {{
    background: rgba(20, 18, 16, 0.96);
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    color: #f0ebe2;
  }}
  .akg-bar.akg-wrapped {{
    justify-content: center;
  }}
  .akg-bar.akg-wrapped .akg-group {{
    justify-content: center;
  }}
  .akg-bar.akg-xs .akg-progress-lbl {{
    display: none;
  }}
  .akg-bar.akg-xxs .akg-brand {{
    display: none;
  }}
  .akg-group {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
    min-width: 0;
    max-width: 100%;
  }}
  .akg-brand {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    font-size: 12.5px;
    font-weight: 600;
    letter-spacing: 0.01em;
    margin-right: 2px;
    color: #0f172a;
    white-space: nowrap;
    flex-shrink: 0;
  }}
  .nightMode .akg-brand, .night_mode .akg-brand {{
    color: #f5ecdc;
  }}
  .akg-zoom-pill {{
    display: inline-flex;
    align-items: center;
    flex-shrink: 0;
    border-radius: 6px;
    overflow: hidden;
    border: 1px solid rgba(15, 23, 42, 0.15);
    background: rgba(15, 23, 42, 0.04);
  }}
  .nightMode .akg-zoom-pill, .night_mode .akg-zoom-pill {{
    border: 1px solid rgba(255, 255, 255, 0.13);
    background: rgba(255, 255, 255, 0.06);
  }}
  .akg-zoom-pill button {{
    border: none !important;
    border-radius: 0 !important;
    background: transparent !important;
    padding: 3px 6px !important;
    min-height: 25px !important;
  }}
  .akg-zoom-pill button:hover {{
    background: rgba(15, 23, 42, 0.10) !important;
  }}
  .nightMode .akg-zoom-pill button:hover, .night_mode .akg-zoom-pill button:hover {{
    background: rgba(255, 255, 255, 0.14) !important;
  }}
  #akg-btn-zoom-reset {{
    min-width: 39px;
    text-align: center;
    font-variant-numeric: tabular-nums;
    border-left: 1px solid rgba(15, 23, 42, 0.10) !important;
    border-right: 1px solid rgba(15, 23, 42, 0.10) !important;
  }}
  .nightMode #akg-btn-zoom-reset, .night_mode #akg-btn-zoom-reset {{
    border-left: 1px solid rgba(255, 255, 255, 0.10) !important;
    border-right: 1px solid rgba(255, 255, 255, 0.10) !important;
  }}
  #akg-btn-center, #akg-btn-lock {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 4px 6px !important;
    min-width: 26px;
    white-space: nowrap;
  }}
  #akg-btn-min, #akg-btn-hide-bar {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 4px 7px !important;
    min-width: 24px;
  }}
  #akg-root.akg-header-hidden .akg-bar {{
    display: none;
  }}
  #akg-bar-reveal {{
    display: none;
    position: absolute;
    top: 8px;
    right: 8px;
    z-index: 50;
    align-items: center;
    gap: 4px;
    padding: 4px 8px !important;
    min-height: 24px !important;
    border-radius: 999px !important;
    background: rgba(255, 255, 255, 0.80) !important;
    color: #0f172a !important;
    border: 1px solid rgba(15, 23, 42, 0.18) !important;
    backdrop-filter: blur(8px);
    opacity: 0.34;
    transition: opacity 0.18s ease, transform 0.12s ease !important;
  }}
  .nightMode #akg-bar-reveal, .night_mode #akg-bar-reveal {{
    background: rgba(15, 23, 42, 0.72) !important;
    color: #f1f5f9 !important;
    border-color: rgba(255, 255, 255, 0.22) !important;
  }}
  #akg-root.akg-header-hidden #akg-bar-reveal {{
    display: inline-flex;
  }}
  #akg-shell:hover #akg-bar-reveal,
  #akg-bar-reveal:hover {{
    opacity: 0.96;
  }}
  #akg-bar-reveal:hover {{
    transform: translateY(1px);
  }}
  #akg-bar-reveal .akg-mini-count {{
    margin-left: 1px;
    padding: 0 5px;
    font-size: 9.5px;
  }}
  .akg-sep {{
    width: 1px;
    height: 15px;
    background: rgba(15, 23, 42, 0.14);
    margin: 0 1px;
    flex-shrink: 0;
  }}
  .nightMode .akg-sep, .night_mode .akg-sep {{
    background: rgba(255, 255, 255, 0.14);
  }}
  @media (max-width: 720px) {{
    .akg-sep {{ display: none; }}
    .akg-bar {{ padding: 6px 8px; gap: 5px 6px; }}
  }}
  #akg-root button, #akg-root select {{
    font: inherit;
    font-size: 11px;
    line-height: 1.2;
    color: #0f172a;
    background: rgba(15, 23, 42, 0.05);
    border: 1px solid rgba(15, 23, 42, 0.14);
    border-radius: 6px;
    padding: 4px 7px;
    min-height: 26px;
    white-space: nowrap;
    flex-shrink: 0;
    cursor: pointer;
    color-scheme: light;
    transition: background 0.15s, border-color 0.15s;
  }}
  .nightMode #akg-root button, .night_mode #akg-root button,
  .nightMode #akg-root select, .night_mode #akg-root select {{
    color: #f0ebe2;
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.13);
    color-scheme: dark;
  }}
  #akg-root select {{
    padding-right: 22px;
  }}
  #akg-root select option, #akg-root select optgroup {{
    background: #1e1d1b;
    color: #f3ede2;
    padding: 4px 10px;
  }}
  #akg-root button:hover, #akg-root select:hover {{
    background: rgba(15, 23, 42, 0.11);
    border-color: rgba(15, 23, 42, 0.25);
  }}
  .nightMode #akg-root button:hover, .night_mode #akg-root button:hover,
  .nightMode #akg-root select:hover, .night_mode #akg-root select:hover {{
    background: rgba(255, 255, 255, 0.16);
    border-color: rgba(255, 255, 255, 0.28);
  }}
  #akg-root button.akg-active {{
    background: rgba(217, 119, 6, 0.16);
    border-color: rgba(217, 119, 6, 0.55);
    color: #92400e;
  }}
  .nightMode #akg-root button.akg-active, .night_mode #akg-root button.akg-active {{
    background: rgba(228, 191, 106, 0.24);
    border-color: rgba(228, 191, 106, 0.65);
    color: #fae3a8;
  }}
  #akg-root button.akg-danger:hover {{
    background: rgba(226, 120, 106, 0.22);
    border-color: rgba(226, 120, 106, 0.6);
    color: #ffd1cb;
  }}
  .akg-swatch {{
    width: 18px !important;
    height: 18px !important;
    padding: 0 !important;
    border-radius: 999px !important;
    border: 2px solid rgba(255, 255, 255, 0.35) !important;
  }}
  .akg-swatch.akg-selected {{
    border-color: #e4bf6a !important;
    box-shadow: 0 0 0 2px rgba(228, 191, 106, 0.35);
  }}
  .akg-swatch[data-w="charcoal"] {{ background: #26221e !important; }}
  .akg-swatch[data-w="linen"] {{ background: #efe7d8 !important; }}
  .akg-swatch[data-w="sage"] {{ background: #4a574a !important; }}
  .akg-swatch[data-w="midnight"] {{ background: #222c40 !important; }}
  .akg-swatch[data-w="terracotta"] {{ background: #7b4735 !important; }}
  .akg-swatch[data-w="cork"] {{ background: #b58858 !important; }}

  .akg-wall {{
    position: relative;
    width: 100%;
    height: 460px;
    overflow: auto;
    user-select: none;
    transition: height 0.25s ease;
    --akg-text: #f0ebe2;
    --akg-muted: #b0a799;
    background-color: #171513;
  }}

  .akg-wall[data-wall="modern_gallery"] {{ --akg-text: #252320; --akg-muted: #656058; }}
  .akg-wall[data-wall="linen"] {{ --akg-text: #2e2922; --akg-muted: #6c6254; }}
  .akg-wall[data-wall="wood"] {{ --akg-text: #f7eedf; --akg-muted: #decbb0; }}
  .akg-wall[data-wall="glass"] {{ --akg-text: #1b2833; --akg-muted: #465d6f; }}
  .akg-wall[data-wall="marble"] {{ --akg-text: #27292b; --akg-muted: #62666b; }}
  .akg-wall[data-wall="botanical"] {{ --akg-text: #f6f8f5; --akg-muted: #d7e2d9; }}
  .akg-wall[data-wall="cork"] {{ --akg-text: #2a1d11; --akg-muted: #4b3420; }}
  .akg-wall[data-wall="custom"] {{ --akg-text: #f5f0e6; --akg-muted: #ddd4c6; }}
  .akg-wall[data-wall="botanical"] .akg-plaque {{
    text-shadow: var(--akg-plaque-shadow, 0 1px 8px rgba(0, 0, 0, 0.72), 0 0 2px rgba(0, 0, 0, 0.55));
  }}

  /* Infinite seamless photographic gallery walls (synced with zoom & scroll in JS) */
  .akg-wall[data-wall="charcoal"] {{
    background-color: #262626;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/charcoal_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 640px;
  }}
  .akg-wall[data-wall="modern_gallery"] {{
    background-color: #f0eee9;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/modern_white_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 640px;
  }}
  .akg-wall[data-wall="linen"] {{
    background-color: #e6dccb;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/linen_wall.jpg");
    background-repeat: repeat;
    background-size: 512px 512px;
  }}
  .akg-wall[data-wall="wood"] {{
    background-color: #3d2515;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/walnut_wall.jpg");
    background-repeat: repeat;
    background-size: 960px 546px;
  }}
  .akg-wall[data-wall="glass"] {{
    background-color: #c8d6df;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/glass_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 480px;
  }}
  .akg-wall[data-wall="marble"] {{
    background-color: #ecebe8;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/marble_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 640px;
  }}
  .akg-wall[data-wall="botanical"] {{
    background-color: #4f6257;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/nature_wall.jpg");
    background-size: cover;
    background-position: center;
    background-repeat: no-repeat;
  }}
  .akg-wall[data-wall="sage"] {{
    background-color: #4a594c;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/sage_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 640px;
  }}
  .akg-wall[data-wall="terracotta"] {{
    background-color: #884f3c;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/terracotta_wall.jpg");
    background-repeat: repeat;
    background-size: 640px 640px;
  }}
  .akg-wall[data-wall="cork"] {{
    background-color: #b48657;
    background-image: url("/_addons/{_ADDON_PACKAGE}/web/textures/cork_wall.jpg");
    background-repeat: repeat;
    background-size: 512px 512px;
  }}
  .akg-wall[data-wall="custom"] {{
    background-color: #1c1916;
    background-size: cover;
    background-position: center;
    background-repeat: no-repeat;
  }}
  .akg-wall-wrap {{
    position: relative;
    width: 100%;
    --akg-text: #f0ebe2;
    --akg-muted: #c8bfb0;
  }}
  .akg-wall-wrap[data-wall="modern_gallery"] {{ --akg-text: #252320; --akg-muted: #656058; }}
  .akg-wall-wrap[data-wall="linen"] {{ --akg-text: #2e2922; --akg-muted: #6c6254; }}
  .akg-wall-wrap[data-wall="glass"] {{ --akg-text: #1b2833; --akg-muted: #465d6f; }}
  .akg-wall-wrap[data-wall="marble"] {{ --akg-text: #27292b; --akg-muted: #62666b; }}
  .akg-wall-wrap[data-wall="cork"] {{ --akg-text: #2a1d11; --akg-muted: #4b3420; }}
  .akg-spotlight {{
    pointer-events: none;
    position: absolute;
    inset: 0;
    z-index: 2;
    opacity: 0;
    transition: opacity 0.3s ease;
    background:
      radial-gradient(ellipse 46% 52% at 28% -8%, rgba(255, 242, 210, 0.22) 0%, transparent 72%),
      radial-gradient(ellipse 46% 52% at 72% -8%, rgba(255, 242, 210, 0.18) 0%, transparent 72%);
  }}
  .akg-wall-wrap[data-spotlight="true"] .akg-spotlight,
  .akg-wall[data-spotlight="true"] + .akg-spotlight {{ opacity: 1; }}
  .akg-surface {{
    position: relative;
    min-width: 100%;
    min-height: 100%;
    width: 2400px;
    height: 1600px;
    background: transparent;
  }}
  .akg-grid {{
    pointer-events: none;
    position: absolute;
    inset: 0;
    z-index: 1;
    opacity: 0;
    transition: opacity 0.2s ease;
    background-image:
      linear-gradient(to right, rgba(255,255,255,0.08) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(255,255,255,0.08) 1px, transparent 1px);
    background-size: 24px 24px;
  }}
  .akg-wall[data-wall="linen"] .akg-grid,
  .akg-wall[data-wall="cork"] .akg-grid {{
    background-image:
      linear-gradient(to right, rgba(50,40,25,0.10) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(50,40,25,0.10) 1px, transparent 1px);
  }}
  .akg-wall[data-snap="true"] .akg-grid {{ opacity: 1; }}

  .akg-piece {{
    position: absolute;
    display: flex;
    flex-direction: column;
    align-items: center;
    transform-origin: center center;
    cursor: grab;
    will-change: transform, left, top;
  }}
  .akg-readonly {{ cursor: grab; }}
  .akg-pannable {{ cursor: grab; }}
  .akg-panning, .akg-panning .akg-readonly {{ cursor: grabbing !important; }}
  .akg-dragging {{ cursor: grabbing; z-index: 500 !important; }}
  .akg-pin {{
    display: none;
    position: absolute;
    top: -6px;
    left: 50%;
    transform: translateX(-50%);
    width: 13px;
    height: 13px;
    border-radius: 50%;
    background: radial-gradient(circle at 35% 30%, #f59c8f, #b53d2e 70%, #691b12);
    box-shadow: 0 3px 5px rgba(0,0,0,0.45);
    z-index: 4;
  }}
  .akg-wall[data-wall="cork"] .akg-pin {{ display: block; }}
  .akg-frame-box {{
    position: relative;
    display: inline-block;
    width: fit-content;
    line-height: 0;
    border-radius: 4px;
    box-shadow: 0 14px 32px rgba(0,0,0,0.42);
  }}
  .akg-piece-selected .akg-frame-box {{
    outline: 2px solid #e4bf6a;
    outline-offset: 4px;
  }}
  .akg-frame-minimal {{
    padding: 0;
    background: transparent;
    border: none;
    border-radius: 3px;
    box-shadow: 0 14px 32px rgba(0,0,0,0.42);
  }}
  .akg-frame-minimal canvas {{
    border-radius: 3px;
  }}
  .akg-frame-chrome {{
    padding: 8px;
    background: linear-gradient(135deg, #f3f4f6 0%, #9ca3af 28%, #e5e7eb 52%, #6b7280 80%, #d1d5db 100%);
    border: 1px solid #4b5563;
    box-shadow: inset 0 0 0 2px #f8fafc, 0 16px 34px rgba(0,0,0,0.40);
  }}
  .akg-frame-black {{
    padding: 10px;
    background: #171717;
    border: 2px solid #303030;
    box-shadow: inset 0 0 0 3px #f3f1ec, 0 16px 36px rgba(0,0,0,0.48);
  }}
  .akg-frame-oak {{
    padding: 12px;
    background: url("/_addons/{_ADDON_PACKAGE}/web/textures/oak_grain.jpg") center / cover no-repeat;
    border: 2px solid #9c7952;
    box-shadow: inset 0 0 0 3px #f7f3eb, 0 16px 34px rgba(0,0,0,0.40);
  }}
  .akg-frame-walnut {{
    padding: 14px;
    background: url("/_addons/{_ADDON_PACKAGE}/web/textures/walnut_grain.jpg") center / cover no-repeat;
    border: 2px solid #2b180c;
    box-shadow: inset 0 0 0 3px #f0e8da, 0 18px 38px rgba(0,0,0,0.50);
  }}
  .akg-frame-cream {{
    padding: 15px;
    background: #f3ede2;
    border: 1px solid rgba(110,96,76,0.28);
    box-shadow: 0 14px 32px rgba(0,0,0,0.38);
  }}
  .akg-frame-brass {{
    padding: 14px;
    background: linear-gradient(135deg, #8b6f3d 0%, #c9ad6a 32%, #7d6232 62%, #b79651 100%);
    border: 2px solid #4e3b1b;
    box-shadow: inset 0 0 0 2px #3b2d14, inset 0 0 0 5px #ede5d5, 0 18px 38px rgba(0,0,0,0.48);
  }}
  .akg-frame-shadowbox {{
    padding: 18px;
    background: #ffffff;
    border: 2px solid #e5e7eb;
    box-shadow: inset 0 2px 10px rgba(15, 23, 42, 0.14), 0 16px 36px rgba(0,0,0,0.34);
  }}
  .akg-frame-gold {{
    padding: 16px;
    background:
      radial-gradient(circle at 20% 20%, rgba(255, 245, 200, 0.45), transparent 45%),
      linear-gradient(135deg, #9a6e1c 0%, #f3d680 24%, #b9892a 48%, #f8e2a0 72%, #7e5714 100%);
    border: 3px solid #6b4910;
    box-shadow: inset 0 0 0 2px #52360a, inset 0 0 0 4px #e6c366, inset 0 0 0 7px #f6f0e3, 0 20px 44px rgba(0,0,0,0.52);
  }}
  .akg-frame-mahogany {{
    padding: 17px;
    background: url("/_addons/{_ADDON_PACKAGE}/web/textures/mahogany_grain.jpg") center / cover no-repeat;
    border: 3px solid #2b0f0c;
    box-shadow: inset 0 0 0 2px #d8b25a, inset 0 0 0 4px #3c1513, inset 0 0 0 7px #f1e9dc, 0 20px 44px rgba(0,0,0,0.55);
  }}
  .akg-frame-box canvas {{
    display: block;
    width: 210px;
    height: auto;
    border-radius: 2px;
    pointer-events: none;
  }}
  .akg-active-star {{
    position: absolute;
    top: -9px;
    right: -9px;
    width: 22px;
    height: 22px;
    border-radius: 50%;
    background: #231f19;
    border: 1.5px solid #e4bf6a;
    color: #e4bf6a;
    font-size: 11px;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 3px 10px rgba(0,0,0,0.45);
    z-index: 5;
  }}
  .akg-resize-handle {{
    display: none;
    position: absolute;
    right: -6px;
    bottom: -6px;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: #e4bf6a;
    border: 2px solid #1c1915;
    cursor: nwse-resize;
    z-index: 6;
  }}
  .akg-piece-selected .akg-resize-handle {{ display: block; }}
  .akg-plaque {{
    margin-top: 8px;
    text-align: center;
    font-family: var(--akg-plaque-font, -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif);
    font-size: 13px;
    color: var(--akg-plaque-color, var(--akg-text));
    width: 242px;
    max-width: 242px;
    pointer-events: none;
    text-shadow: var(--akg-plaque-shadow, none);
  }}
  .akg-deck {{
    display: block;
    font-size: 10px;
    color: var(--akg-plaque-muted, var(--akg-muted));
    letter-spacing: 0.01em;
    opacity: 0.9;
  }}
  .akg-pct {{
    display: block;
    margin-top: 3px;
    font-size: 13px;
    font-weight: 600;
    color: var(--akg-plaque-color, var(--akg-text));
  }}
  .akg-secret {{
    display: block;
    margin-top: 4px;
    font-size: 15px;
    font-weight: 600;
    line-height: 1.3;
    color: var(--akg-plaque-color, var(--akg-text));
    letter-spacing: -0.01em;
    text-wrap: balance;
  }}
  .akg-empty {{
    position: absolute;
    inset: 0;
    z-index: 3;
    pointer-events: none;
    display: none;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 20px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    color: var(--akg-text);
    text-align: center;
    gap: 6px;
    text-shadow: 0 1px 10px rgba(0, 0, 0, 0.35);
  }}
  .akg-wall-wrap[data-wall="modern_gallery"] .akg-empty,
  .akg-wall-wrap[data-wall="linen"] .akg-empty,
  .akg-wall-wrap[data-wall="glass"] .akg-empty,
  .akg-wall-wrap[data-wall="marble"] .akg-empty,
  .akg-wall-wrap[data-wall="cork"] .akg-empty {{
    text-shadow: none;
  }}
  .akg-logo-dark {{ display: none; }}
  .akg-logo-light {{ display: block; }}
  .nightMode .akg-logo-dark, .night_mode .akg-logo-dark {{ display: block; }}
  .nightMode .akg-logo-light, .night_mode .akg-logo-light {{ display: none; }}
  #akg-btn-popout {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
  }}
  /* Compact minimized pill matching UHub style: "AnkiSeal [logo]" */
  #akg-mini-pill {{
    display: none;
    align-items: center;
    justify-content: center;
    gap: 7px;
    margin: 12px auto 18px;
    padding: 6px 12px 6px 13px;
    border-radius: 10px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    background: #ffffff;
    color: #0f172a;
    border: 1px solid rgba(15, 23, 42, 0.16);
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.10);
    transition: background 0.15s, border-color 0.15s, transform 0.12s;
  }}
  .nightMode #akg-mini-pill, .night_mode #akg-mini-pill {{
    background: #1e293b;
    color: #f1f5f9;
    border-color: rgba(148, 163, 184, 0.25);
    box-shadow: 0 6px 16px rgba(2, 6, 23, 0.35);
  }}
  #akg-mini-pill:hover {{
    border-color: rgba(56, 189, 248, 0.65);
    transform: translateY(-1px);
  }}
  #akg-root.akg-minimized {{
    position: relative !important;
    left: auto !important;
    top: auto !important;
    width: auto !important;
    max-width: none !important;
    margin: 8px auto 14px !important;
    text-align: center;
  }}
  #akg-root.akg-minimized .akg-shell {{ display: none; }}
  #akg-root.akg-minimized #akg-mini-pill {{ display: inline-flex; }}
  #akg-btn-progress {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: #f59e0b !important;
    border-color: #fbbf24 !important;
    color: #1f1300 !important;
    font-weight: 700 !important;
    padding: 5px 11px !important;
    box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.25);
    white-space: nowrap;
  }}
  #akg-btn-progress:hover {{
    background: #fbbf24 !important;
    border-color: #fde68a !important;
  }}
  .akg-mini-count {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 10.5px;
    font-weight: 700;
    background: #f59e0b;
    color: #1f1300;
    margin-left: 2px;
  }}
  #akg-btn-min {{
    padding: 4px 8px !important;
    font-size: 13px !important;
    line-height: 1 !important;
  }}
  .akg-dock {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 8px 12px;
    background: rgba(20, 18, 16, 0.96);
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    color: #f0ebe2;
  }}
  .akg-dock.akg-hidden {{ display: none; }}
  .akg-dock-title {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    font-size: 11.5px;
    color: #f3dfaa;
    margin-right: 4px;
  }}
</style>
<div id="akg-root"{root_cls} data-home-mode="below">
  <button type="button" id="akg-mini-pill" title="Expand AnkiSeal Gallery">
    <span>AnkiSeal</span>
    <img class="akg-logo-dark" src="/_addons/{_ADDON_PACKAGE}/web/assets/ankiseal_logo_dark.png" alt="" style="width:20px;height:20px;flex-shrink:0;" />
    <img class="akg-logo-light" src="/_addons/{_ADDON_PACKAGE}/web/assets/ankiseal_logo_light.png" alt="" style="width:20px;height:20px;flex-shrink:0;" />
    {mini_badge_html}
  </button>
  <div class="akg-shell" id="akg-shell">
    <button type="button" id="akg-bar-reveal" title="Show Gallery header bar" aria-label="Show Gallery header bar">
      <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M3.5 6l4.5 4.5L12.5 6"/>
      </svg>
      {mini_badge_html}
    </button>
    <div class="akg-bar" id="akg-bar">
      <div class="akg-group">
        <img class="akg-logo-dark" src="/_addons/{_ADDON_PACKAGE}/web/assets/ankiseal_logo_dark.png" alt="AnkiSeal" style="width:20px;height:20px;flex-shrink:0;" />
        <img class="akg-logo-light" src="/_addons/{_ADDON_PACKAGE}/web/assets/ankiseal_logo_light.png" alt="AnkiSeal" style="width:20px;height:20px;flex-shrink:0;" />
        <span class="akg-brand">Gallery</span>
        <button type="button" id="akg-btn-lock"{lock_cls} title="{lock_title}">{lock_inner}</button>
        {hidden_btn_html}
        <button type="button" id="akg-btn-dock" title="Snap gallery back below Works in Progress" style="display:none;">Dock</button>
      </div>
      <div class="akg-group">
        <button type="button" id="akg-btn-center" title="Center view on artworks" aria-label="Center view on artworks">
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
            <circle cx="8" cy="8" r="4.5"/><path d="M8 1.5v2.2M8 12.3v2.2M1.5 8h2.2M12.3 8h2.2"/>
          </svg>
        </button>
        <div class="akg-zoom-pill">
          <button type="button" id="akg-btn-zoom-out" title="Zoom Out">&minus;</button>
          <button type="button" id="akg-btn-zoom-reset" title="Fit all artworks">100%</button>
          <button type="button" id="akg-btn-zoom-in" title="Zoom In">+</button>
        </div>
        <div class="akg-sep"></div>
        <button type="button" id="akg-btn-full" title="Toggle Full Page">Full</button>
        <button type="button" id="akg-btn-popout" title="Customize Gallery">Customize</button>
        <button type="button" id="akg-btn-hide-bar" title="Hide header bar" aria-label="Hide header bar">
          <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3.5 10L8 5.5l4.5 4.5"/>
          </svg>
        </button>
        <button type="button" id="akg-btn-min" title="Minimize to compact AnkiSeal button">&minus;</button>
      </div>
    </div>

    <div class="akg-wall-wrap" id="akg-wall-wrap" data-wall="charcoal">
      <div class="akg-wall" id="akg-wall" data-wall="charcoal" data-spotlight="true" data-snap="false">
        <div class="akg-surface" id="akg-surface">
          <div class="akg-grid"></div>
        </div>
      </div>
      <div class="akg-spotlight"></div>
      <div class="akg-empty" id="akg-empty">
        <div style="font-size:15px;font-weight:600;">Your gallery wall is waiting.</div>
        <div style="font-size:12px;opacity:0.78;">Only completed artworks hang here &mdash; finish an active challenge to reveal it!</div>
      </div>
    </div>
    <div class="akg-box-resize" id="akg-box-resize" title="Drag to resize gallery"></div>
  </div>
</div>
<script>
(function () {{
  const data = {data_json};
  let tries = 0;
  function boot() {{
    if (window.AnkiSealGallery && window.SealedArtEngine) {{
      window.AnkiSealGallery.mountGallery(data, {{ editable: false }});
    }} else if (tries++ < 40) {{
      setTimeout(boot, 50);
    }}
  }}
  boot();
}})();
</script>
"""


def on_deck_browser_will_render_content(deck_browser: DeckBrowser, content: DeckBrowserContent) -> None:
    if not mw or not mw.col:
        return
    record_due_zero_progress()

    cfg = get_config()
    if not cfg["show_on_deck_browser"] and not cfg["show_gallery_on_deck_browser"]:
        return

    gallery_data = build_gallery_payload()
    items = gallery_data["items"]

    # Works in Progress cards stay visible even when the Gallery is minimized into the AnkiSeal pill!
    if cfg["show_on_deck_browser"] and items:
        content.stats += _build_wip_row_html(items)

    if cfg["show_gallery_on_deck_browser"]:
        content.stats += _build_embedded_gallery_html(gallery_data)


def on_reviewer_will_end() -> None:
    record_due_zero_progress()


def _save_data_url_png(data_url: str) -> None:
    prefix = "data:image/png;base64,"
    if not data_url.startswith(prefix):
        return
    raw = base64.b64decode(data_url[len(prefix) :])
    path, _ = QFileDialog.getSaveFileName(
        mw,
        "Save AnkiSeal Print",
        "ankiseal-revealed.png",
        "PNG Images (*.png)",
    )
    if not path:
        return
    try:
        Path(path).write_bytes(raw)
        tooltip("Saved artwork PNG.")
    except OSError as exc:
        showInfo(f"Could not save PNG: {exc}")


def _handle_wall_cmd(message: str) -> Tuple[bool, Any]:
    rest = message[len("sealed_art_wall:") :]
    if ":" in rest:
        action, raw_payload = rest.split(":", 1)
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            payload = {}
    else:
        action, payload = rest, {}

    if action == "prefs":
        update_gallery_prefs(payload)
        return (True, None)

    if action == "layout":
        cid = str(payload.get("id", ""))
        if cid:
            update_record_layout(cid, payload)
        return (True, None)

    if action == "bulk_layout":
        layouts = payload.get("layouts", [])
        if isinstance(layouts, list):
            update_bulk_layouts(layouts)
        return (True, None)

    if action == "set_active":
        cid = str(payload.get("id", ""))
        if cid and mw and mw.col:
            switch_active_challenge(cid, mw.col, min_review_ms=get_config()["min_review_ms"])
            if mw.state == "deckBrowser":
                mw.deckBrowser.refresh()
            tooltip("Active challenge updated.")
        return (True, None)

    if action == "pick_decks":
        cid = str(payload.get("id", ""))
        if cid and _ON_PICK_DECKS:
            _ON_PICK_DECKS(cid)
        return (True, None)

    if action == "save_png":
        _save_data_url_png(str(payload.get("dataUrl", "")))
        return (True, None)

    if action == "reset":
        cid = str(payload.get("id", ""))
        if cid and _ON_RESET:
            _ON_RESET(cid)
        return (True, None)

    if action == "delete":
        cid = str(payload.get("id", ""))
        if cid:
            ans = QMessageBox.question(
                mw,
                "Delete Challenge",
                "Remove this artwork from your gallery wall?",
            )
            if ans == _YES_BTN:
                remove_challenge(cid)
                if mw and mw.state == "deckBrowser":
                    mw.deckBrowser.refresh()
        return (True, None)

    if action == "import":
        if _ON_IMPORT:
            _ON_IMPORT()
        return (True, None)

    if action == "create":
        if _ON_CREATE:
            _ON_CREATE()
        return (True, None)

    if action == "popout":
        if _ON_OPEN_GALLERY:
            _ON_OPEN_GALLERY()
        return (True, None)

    if action == "pick_bg":
        if _ON_PICK_BG:
            _ON_PICK_BG()
        return (True, None)

    return (True, None)


def on_webview_did_receive_js_message(handled: Tuple[bool, Any], message: str, context: Any) -> Tuple[bool, Any]:
    if message.startswith("sealed_art_wall:"):
        return _handle_wall_cmd(message)

    if not message.startswith("sealed_art:"):
        return handled

    def _cycle_and_refresh(delta: int) -> None:
        records = list_records()
        if len(records) <= 1 or not mw or not mw.col:
            return
        cur = get_active_record()
        idx = next((i for i, r in enumerate(records) if cur and r.challenge_id == cur.challenge_id), 0)
        nxt = records[(idx + delta) % len(records)]
        switch_active_challenge(nxt.challenge_id, mw.col, min_review_ms=get_config()["min_review_ms"])
        if mw.state == "deckBrowser":
            mw.deckBrowser.refresh()

    if message == "sealed_art:prev":
        _cycle_and_refresh(-1)
        return (True, None)

    if message == "sealed_art:next":
        _cycle_and_refresh(1)
        return (True, None)

    if message.startswith("sealed_art:activate:"):
        cid = message[len("sealed_art:activate:") :]
        if cid and mw and mw.col:
            switch_active_challenge(cid, mw.col, min_review_ms=get_config()["min_review_ms"])
            if mw.state == "deckBrowser":
                mw.deckBrowser.refresh()
            tooltip("Active challenge switched.")
        return (True, None)

    if message.startswith("sealed_art:hide:"):
        cid = message[len("sealed_art:hide:") :]
        if cid:
            set_challenge_hidden(cid, True)
            if mw and mw.state == "deckBrowser":
                mw.deckBrowser.refresh()
            tooltip("Hidden from home page (still in your Gallery).")
        return (True, None)

    if message == "sealed_art:refresh":
        if mw and mw.state == "deckBrowser":
            mw.deckBrowser.refresh()
        return (True, None)

    if message == "sealed_art:unhide_all":
        unhide_all_home()
        if mw and mw.state == "deckBrowser":
            mw.deckBrowser.refresh()
        return (True, None)

    if message.startswith("sealed_art:pick_decks_id:"):
        cid = message[len("sealed_art:pick_decks_id:") :]
        if cid and _ON_PICK_DECKS:
            _ON_PICK_DECKS(cid)
        return (True, None)

    if message.startswith("sealed_art:reset_id:"):
        cid = message[len("sealed_art:reset_id:") :]
        if cid and _ON_RESET:
            _ON_RESET(cid)
        return (True, None)

    if message == "sealed_art:pick_decks":
        rec = get_active_record()
        if rec and _ON_PICK_DECKS:
            _ON_PICK_DECKS(rec.challenge_id)
        return (True, None)

    if message == "sealed_art:gallery":
        if _ON_OPEN_GALLERY:
            _ON_OPEN_GALLERY()
        return (True, None)

    if message == "sealed_art:reset_active":
        rec = get_active_record()
        if rec and _ON_RESET:
            _ON_RESET(rec.challenge_id)
        return (True, None)

    if message.startswith("sealed_art:save_png:"):
        _save_data_url_png(message[len("sealed_art:save_png:") :])
        return (True, None)

    return handled


def _on_theme_did_change() -> None:
    """Refresh Deck Browser and push live Light/Dark theme to open AnkiSeal windows."""
    try:
        if mw.state == "deckBrowser":
            mw.deckBrowser.refresh()
    except Exception:
        pass
    try:
        from .theme import is_dark_mode

        dark = is_dark_mode(mw)
        flag = "true" if dark else "false"
        for attr in ("_ankiseal_gallery", "_ankiseal_studio", "_ankiseal_drafts"):
            dlg = getattr(mw, attr, None)
            if dlg is not None and not getattr(dlg, "_cleaned", True):
                try:
                    if hasattr(dlg, "web"):
                        dlg.web.eval(f"if (window.__ankisealSetTheme) window.__ankisealSetTheme({flag});")
                except Exception:
                    pass
    except Exception:
        pass


def register_hooks() -> None:
    gui_hooks.webview_will_set_content.append(on_webview_will_set_content)
    gui_hooks.deck_browser_will_render_content.append(on_deck_browser_will_render_content)
    gui_hooks.reviewer_will_end.append(on_reviewer_will_end)
    gui_hooks.webview_did_receive_js_message.append(on_webview_did_receive_js_message)
    if hasattr(gui_hooks, "theme_did_change"):
        gui_hooks.theme_did_change.append(_on_theme_did_change)

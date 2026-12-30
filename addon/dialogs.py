"""Qt dialogs for creating, importing, resetting, configuring, and viewing AnkiSeal challenges."""

from __future__ import annotations

import base64
import json
import queue
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from aqt import mw, qconnect
from aqt.qt import (
    QApplication,
    QBuffer,
    QByteArray,
    QCheckBox,
    QColor,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QImage,
    QIODevice,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPixmap,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    Qt,
    QTabWidget,
    QTimer,
    QVBoxLayout,
    QWidget,
)
from aqt.utils import openLink, showInfo, showWarning, tooltip
from aqt.webview import AnkiWebView

from .deck_widget import build_gallery_payload, effective_deck_filter, get_config
from .link_share import (
    DEFAULT_WORKER_URL,
    LinkShareError,
    create_draw_session,
    delete_draw_session,
    download_draw_image,
    download_seal_blob,
    extract_share_url,
    format_share_message,
    poll_draw_session,
    upload_seal_blob,
)
from .qr_svg import encode_qr_matrix
from .seal_format import SealFormatError, read_header, seal_challenge
from .stats import count_mature_cards, format_goal_label
from .storage import (
    delete_draft,
    get_active_record,
    get_gallery_prefs,
    get_record,
    import_seal_file,
    list_drafts,
    load_challenge_header,
    load_draft,
    remove_challenge,
    reset_challenge_progress,
    save_custom_bg,
    save_draft,
    set_challenge_decks,
    set_challenge_hidden,
    switch_active_challenge,
    update_bulk_layouts,
    update_gallery_prefs,
    update_record_layout,
)
from .theme import build_dialog_qss, get_tokens, is_dark_mode

# Qt5 / Qt6 enum compatibility helpers
_WRITE_ONLY = getattr(QIODevice, "OpenModeFlag", QIODevice).WriteOnly
_KEEP_ASPECT = getattr(Qt, "AspectRatioMode", Qt).KeepAspectRatio
_SMOOTH_TRANSFORM = getattr(Qt, "TransformationMode", Qt).SmoothTransformation
_YES_BTN = getattr(QMessageBox, "StandardButton", QMessageBox).Yes
_HAND_CURSOR = getattr(Qt, "CursorShape", Qt).PointingHandCursor
_ALIGN_CENTER = getattr(Qt, "AlignmentFlag", Qt).AlignCenter
_WA_DELETE = getattr(Qt, "WidgetAttribute", Qt).WA_DeleteOnClose
_EXPANDING = getattr(QSizePolicy, "Policy", QSizePolicy).Expanding

_WALL_OPTIONS = (
    ("Charcoal Gallery", "charcoal"),
    ("Modern White Cube", "modern_gallery"),
    ("Warm Linen", "linen"),
    ("Walnut Wood Grain", "wood"),
    ("Frosted Glass", "glass"),
    ("Venetian Marble", "marble"),
    ("Misty Nature", "botanical"),
    ("Museum Sage", "sage"),
    ("Terracotta Plaster", "terracotta"),
    ("Cork Pinboard", "cork"),
    ("Custom Photo", "custom"),
)


def _encode_qimage(path: str, max_dim: int = 1200, jpeg_quality: int = 86):
    img = QImage(path)
    if img.isNull():
        raise ValueError("Could not read that image file.")

    if img.width() > max_dim or img.height() > max_dim:
        img = img.scaled(max_dim, max_dim, _KEEP_ASPECT, _SMOOTH_TRANSFORM)

    has_alpha = img.hasAlphaChannel()
    fmt = "PNG" if has_alpha else "JPEG"
    mime = "image/png" if has_alpha else "image/jpeg"
    quality = -1 if has_alpha else max(40, min(98, jpeg_quality))

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(_WRITE_ONLY)
    ok = img.save(buf, fmt, quality)
    buf.close()
    if not ok:
        raise ValueError("Failed to encode image.")
    return bytes(ba.data()), mime, img.width(), img.height()


def _decode_png_data_url(data_url: str) -> Optional[bytes]:
    prefix = "data:image/png;base64,"
    if not data_url.startswith(prefix):
        return None
    return base64.b64decode(data_url[len(prefix) :])


def _refresh_deck_browser() -> None:
    if mw and mw.state == "deckBrowser":
        mw.deckBrowser.refresh()


def _make_card(parent) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame(parent)
    card.setProperty("class", "ankiseal_card")
    vbox = QVBoxLayout(card)
    vbox.setContentsMargins(14, 12, 14, 12)
    vbox.setSpacing(9)
    return card, vbox


def _field_label(text: str, parent) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setProperty("class", "ankiseal_field_label")
    return lbl


def _section_title(text: str, parent) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setProperty("class", "ankiseal_section_title")
    return lbl


def _open_nonmodal(attr_name: str, factory) -> None:
    """Open or focus a non-modal dialog safely on mw (prevents Qt 6 modal WebEngine blanking)."""
    existing = getattr(mw, attr_name, None)
    if existing is not None:
        try:
            existing.raise_()
            existing.activateWindow()
            return existing
        except RuntimeError:
            pass
    dlg = factory()
    setattr(mw, attr_name, dlg)
    dlg.destroyed.connect(lambda _obj=None: setattr(mw, attr_name, None))
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


def reset_challenge_with_confirm(challenge_id: str, parent=None) -> bool:
    """Ask for confirmation and reset a challenge back to 0%."""
    if not mw or not mw.col:
        return False
    rec = get_record(challenge_id)
    if not rec:
        return False

    try:
        header = load_challenge_header(rec)
        sender = header.sender
        deck_filter = effective_deck_filter(rec, header.deck_filter)
    except Exception:
        sender = "this challenge"
        deck_filter = rec.deck_filter_override or ""

    ans = QMessageBox.question(
        parent or mw,
        "Reset Challenge Progress",
        f"Reset progress for the challenge from {sender} back to 0%?\n\n"
        f"Your Anki review history is untouched — only this challenge's start point resets to now.",
    )
    if ans != _YES_BTN:
        return False

    baseline = count_mature_cards(mw.col, deck_filter=deck_filter)
    reset_challenge_progress(challenge_id, new_baseline_mature=baseline)
    _refresh_deck_browser()
    tooltip("Challenge progress reset to 0%.")
    return True


def reset_active_challenge_dialog() -> None:
    rec = get_active_record()
    if not rec:
        showInfo("No active AnkiSeal challenge to reset.", title="AnkiSeal")
        return
    reset_challenge_with_confirm(rec.challenge_id, mw)


def pick_custom_bg_dialog(parent=None) -> bool:
    """Pick any image to use as the customizable gallery wall background."""
    path, _ = QFileDialog.getOpenFileName(
        parent or mw,
        "Choose Gallery Wall Background",
        "",
        "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
    )
    if not path:
        return False
    try:
        image_bytes, mime, _, _ = _encode_qimage(path, max_dim=1600, jpeg_quality=84)
        save_custom_bg(image_bytes, mime=mime)
        _refresh_deck_browser()
        tooltip("Updated gallery wall background.")
        return True
    except Exception as exc:
        showWarning(f"Could not load background image:\n{exc}")
        return False


def _addon_logo_path(widget=None) -> Path:
    assets = Path(__file__).parent / "web" / "assets"
    dark = is_dark_mode(widget) if widget is not None else True
    cand = assets / ("ankiseal_logo_dark.png" if dark else "ankiseal_logo_light.png")
    return cand if cand.exists() else (assets / "ankiseal_logo.png")


def _set_addon_window_icon(widget) -> None:
    p = _addon_logo_path(widget)
    if p.exists():
        try:
            from aqt.qt import QIcon

            widget.setWindowIcon(QIcon(str(p)))
        except Exception:
            pass


class CreateChallengeDialog(QDialog):
    """Tabbed UHub-styled dialog to seal an image + goal + messages into .ankiseal."""

    def __init__(self, parent=None, initial_image_path: Optional[str] = None) -> None:
        super().__init__(parent or mw)
        self.setObjectName("ankiseal_dialog")
        self.setWindowTitle("Create Sealed Challenge — AnkiSeal")
        _set_addon_window_icon(self)
        self.resize(540, 620)
        self.setMinimumWidth(460)
        self.setAttribute(_WA_DELETE, True)
        self._image_path: Optional[str] = initial_image_path
        self.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))

        cfg = get_config()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 14)
        outer.setSpacing(12)

        # Header
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        logo_p = _addon_logo_path(self)
        if logo_p.exists():
            logo_lbl = QLabel(self)
            logo_pix = QPixmap(str(logo_p))
            if not logo_pix.isNull():
                logo_lbl.setPixmap(logo_pix.scaled(32, 32, _KEEP_ASPECT, _SMOOTH_TRANSFORM))
                logo_lbl.setFixedSize(32, 32)
                title_row.addWidget(logo_lbl)
        title = QLabel("Create Sealed Challenge", self)
        title.setProperty("class", "ankiseal_title")
        title_row.addWidget(title)
        title_row.addStretch(1)
        outer.addLayout(title_row)

        sub = QLabel(
            "Seal any artwork or drawing into an unreadable .ankiseal file your friend unlocks by studying.",
            self,
        )
        sub.setProperty("class", "ankiseal_helper")
        sub.setWordWrap(True)
        outer.addWidget(sub)

        # UHub Pill Tabs
        tabs = QTabWidget(self)
        tabs.setObjectName("ankiseal_tabs")

        # --- Tab 1: Artwork ---
        art_tab = QWidget(tabs)
        art_tab_layout = QVBoxLayout(art_tab)
        art_tab_layout.setContentsMargins(0, 0, 0, 0)
        art_tab_layout.setSpacing(10)

        preview_card, preview_layout = _make_card(art_tab)
        preview_layout.setSpacing(10)
        preview_layout.addWidget(_section_title("Sealed Artwork", preview_card))

        self.preview_lbl = QLabel("No image selected yet.\nCreate a Seal or choose an image below.", preview_card)
        self.preview_lbl.setProperty("class", "ankiseal_badge")
        self.preview_lbl.setAlignment(_ALIGN_CENTER)
        self.preview_lbl.setFixedHeight(168)
        self.preview_lbl.setContentsMargins(10, 10, 10, 10)
        preview_layout.addWidget(self.preview_lbl)

        self.studio_btn = QPushButton("Create a Seal", preview_card)
        self.studio_btn.setObjectName("ankiseal_seal_btn")
        self.studio_btn.setCursor(_HAND_CURSOR)
        self.studio_btn.setMinimumHeight(34)
        qconnect(self.studio_btn.clicked, self._open_studio)
        preview_layout.addWidget(self.studio_btn)

        btn_strip = QHBoxLayout()
        btn_strip.setSpacing(8)
        pick_btn = QPushButton("Choose Image…", preview_card)
        pick_btn.setCursor(_HAND_CURSOR)
        qconnect(pick_btn.clicked, self._pick_image)
        drafts_btn = QPushButton("My Drafts", preview_card)
        drafts_btn.setCursor(_HAND_CURSOR)
        qconnect(drafts_btn.clicked, self._open_drafts)
        btn_strip.addWidget(pick_btn, 1)
        btn_strip.addWidget(drafts_btn, 1)
        preview_layout.addLayout(btn_strip)
        art_tab_layout.addWidget(preview_card)

        reveal_card, reveal_layout = _make_card(art_tab)
        reveal_layout.addWidget(_section_title("Reveal Style", reveal_card))
        rev_form = QFormLayout()
        rev_form.setSpacing(8)
        self.reveal_mode = QComboBox(reveal_card)
        self.reveal_mode.addItem("Mosaic → Edge-First (Recommended)", "anti_spoiler")
        self.reveal_mode.addItem("Abstract Quadtree Mosaic", "quadtree")
        self.reveal_mode.addItem("Fresco Plaster Restoration", "plaster")
        rev_form.addRow(_field_label("Style", reveal_card), self.reveal_mode)
        reveal_layout.addLayout(rev_form)

        counting_note = QLabel(
            "Only passing reviews (Hard, Good, or Easy) count toward progress — "
            "rating 'Again' simply doesn't advance the reveal, keeping the artwork clean and crack-free.",
            reveal_card,
        )
        counting_note.setProperty("class", "ankiseal_helper")
        counting_note.setWordWrap(True)
        reveal_layout.addWidget(counting_note)
        art_tab_layout.addWidget(reveal_card)
        art_tab_layout.addStretch(1)
        tabs.addTab(art_tab, "Artwork")

        # --- Tab 2: Goal ---
        goal_tab = QWidget(tabs)
        goal_tab_layout = QVBoxLayout(goal_tab)
        goal_tab_layout.setContentsMargins(0, 0, 0, 0)
        goal_tab_layout.setSpacing(10)

        goal_card, goal_layout = _make_card(goal_tab)
        goal_layout.addWidget(_section_title("Challenge Target", goal_card))
        goal_form = QFormLayout()
        goal_form.setSpacing(10)
        goal_form.setFieldGrowthPolicy(getattr(QFormLayout, "FieldGrowthPolicy", QFormLayout).ExpandingFieldsGrow)

        self.sender_edit = QLineEdit(goal_card)
        self.sender_edit.setPlaceholderText("Required — your name (e.g. Maya)")
        self.sender_edit.setMinimumWidth(220)
        goal_form.addRow(_field_label("From *", goal_card), self.sender_edit)

        self.goal_type = QComboBox(goal_card)
        self.goal_type.addItem("Review Sprint (total reviews)", "reviews")
        self.goal_type.addItem("Mature Cards (21d+ gained)", "mature_cards")
        self.goal_type.addItem("Due-Zero Days (clear reviews)", "due_zero_days")
        qconnect(self.goal_type.currentIndexChanged, self._update_default_target)
        goal_form.addRow(_field_label("Goal type", goal_card), self.goal_type)

        self.goal_target = QSpinBox(goal_card)
        self.goal_target.setRange(1, 100000)
        self.goal_target.setValue(500)
        goal_form.addRow(_field_label("Target", goal_card), self.goal_target)
        goal_layout.addLayout(goal_form)
        goal_tab_layout.addWidget(goal_card)

        note_card, note_layout = _make_card(goal_tab)
        note_layout.addWidget(_section_title("How It Counts", note_card))
        helper = QLabel(
            "When your friend imports this challenge, they choose which of their decks count toward the goal. "
            "Progress is read silently from Anki's review log (including synced mobile reviews). "
            "Only passing reviews (Hard, Good, Easy) count toward the goal.",
            note_card,
        )
        helper.setProperty("class", "ankiseal_helper")
        helper.setWordWrap(True)
        note_layout.addWidget(helper)
        goal_tab_layout.addWidget(note_card)
        goal_tab_layout.addStretch(1)
        tabs.addTab(goal_tab, "Goal")

        # --- Tab 3: Messages ---
        msg_tab = QWidget(tabs)
        msg_tab_layout = QVBoxLayout(msg_tab)
        msg_tab_layout.setContentsMargins(0, 0, 0, 0)
        msg_tab_layout.setSpacing(10)

        hint_card, hint_layout = _make_card(msg_tab)
        hint_layout.addWidget(_section_title("Public hint (shown while sealed) *", hint_card))
        self.hint_edit = QPlainTextEdit(hint_card)
        self.hint_edit.setPlaceholderText("Required — e.g. For your Cardio block — hang in there…")
        self.hint_edit.setMaximumHeight(92)
        hint_layout.addWidget(self.hint_edit)
        msg_tab_layout.addWidget(hint_card)

        sec_card, sec_layout = _make_card(msg_tab)
        sec_layout.addWidget(_section_title("Reveal sentence (shown only at 100%) *", sec_card))
        self.secret_edit = QPlainTextEdit(sec_card)
        self.secret_edit.setPlaceholderText("Required — e.g. You'll understand after you finish…")
        self.secret_edit.setMaximumHeight(110)
        sec_layout.addWidget(self.secret_edit)
        msg_tab_layout.addWidget(sec_card)
        msg_tab_layout.addStretch(1)
        tabs.addTab(msg_tab, "Messages")
        self.tabs = tabs

        outer.addWidget(tabs, 1)

        # Footer (centered)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setCursor(_HAND_CURSOR)
        qconnect(cancel_btn.clicked, self.close)
        link_btn = QPushButton("Seal && Copy Link", self)
        link_btn.setObjectName("ankiseal_seal_btn")
        link_btn.setCursor(_HAND_CURSOR)
        qconnect(link_btn.clicked, self._export_link)
        seal_btn = QPushButton("Seal && Export File…", self)
        seal_btn.setObjectName("ankiseal_primary_btn")
        seal_btn.setCursor(_HAND_CURSOR)
        seal_btn.setDefault(True)
        qconnect(seal_btn.clicked, self._export)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(link_btn)
        btn_row.addWidget(seal_btn)
        btn_row.addStretch(1)
        outer.addLayout(btn_row)

        if self._image_path:
            self._update_preview(self._image_path)

    def _update_preview(self, path: str) -> None:
        pix = QPixmap(path)
        if not pix.isNull():
            scaled = pix.scaled(380, 144, _KEEP_ASPECT, _SMOOTH_TRANSFORM)
            self.preview_lbl.setPixmap(scaled)
            self.studio_btn.setText("Edit Seal")
        else:
            self.preview_lbl.setText(Path(path).name)
            self.studio_btn.setText("Edit Seal")

    def _update_default_target(self) -> None:
        gtype = self.goal_type.currentData()
        if gtype == "reviews":
            self.goal_target.setValue(500)
        elif gtype == "mature_cards":
            self.goal_target.setValue(150)
        elif gtype == "due_zero_days":
            self.goal_target.setValue(5)

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Mystery Artwork",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self._image_path = path
            self._update_preview(path)

    def _on_art_ready(self, png_path: str) -> None:
        self._image_path = png_path
        self._update_preview(png_path)
        self.raise_()
        self.activateWindow()

    def _open_studio(self) -> None:
        init_img = self._image_path if (self._image_path and Path(self._image_path).exists()) else None
        _open_nonmodal(
            "_ankiseal_studio",
            lambda: ArtStudioDialog(mw, on_use_image=self._on_art_ready, initial_image_path=init_img),
        )

    def _open_drafts(self) -> None:
        _open_nonmodal(
            "_ankiseal_drafts",
            lambda: DraftsGalleryDialog(mw, on_use_image=self._on_art_ready),
        )

    def _build_sealed_blob(self):
        if not self._image_path:
            self.tabs.setCurrentIndex(0)
            showWarning("Please choose an image or create one in Create a Seal first.")
            return None, None
        sender = self.sender_edit.text().strip()
        if not sender:
            self.tabs.setCurrentIndex(1)
            self.sender_edit.setFocus()
            showWarning("Please enter your name in the Goal tab (From *) before sealing.")
            return None, None
        hint = self.hint_edit.toPlainText().strip()
        if not hint:
            self.tabs.setCurrentIndex(2)
            self.hint_edit.setFocus()
            showWarning("Please enter a public hint in the Messages tab before sealing.")
            return None, None
        secret_msg = self.secret_edit.toPlainText().strip()
        if not secret_msg:
            self.tabs.setCurrentIndex(2)
            self.secret_edit.setFocus()
            showWarning("Please enter a reveal sentence in the Messages tab before sealing.")
            return None, None
        cfg = get_config()
        try:
            image_bytes, mime, w, h = _encode_qimage(
                self._image_path,
                max_dim=cfg["max_image_dim"],
                jpeg_quality=cfg["jpeg_quality"],
            )
            return seal_challenge(
                image_bytes=image_bytes,
                image_mime=mime,
                image_w=w,
                image_h=h,
                sender=sender,
                hint=hint,
                secret_message=secret_msg,
                goal_type=self.goal_type.currentData(),
                goal_target=int(self.goal_target.value()),
                deck_filter="",
                reveal_mode=self.reveal_mode.currentData(),
                kintsugi=False,
            )
        except Exception as exc:
            showWarning(f"Could not seal image: {exc}")
            return None, None

    def _auto_save_sent_to_drafts(self, header) -> None:
        """Preserve artwork you created/sent to friends in My Drafts automatically."""
        if not self._image_path or not Path(self._image_path).exists():
            return
        try:
            img = QImage(self._image_path)
            if img.isNull():
                return
            if max(img.width(), img.height()) > 1200:
                img = img.scaled(1200, 1200, _KEEP_ASPECT, _SMOOTH_TRANSFORM)
            ba_full = QByteArray()
            buf_full = QBuffer(ba_full)
            buf_full.open(_WRITE_ONLY)
            img.save(buf_full, "PNG")
            buf_full.close()

            thumb = img.scaled(320, 320, _KEEP_ASPECT, _SMOOTH_TRANSFORM)
            ba_thumb = QByteArray()
            buf_thumb = QBuffer(ba_thumb)
            buf_thumb.open(_WRITE_ONLY)
            thumb.save(buf_thumb, "PNG")
            buf_thumb.close()

            title = (header.hint[:32].strip() if header and header.hint else "") or f"Sent Seal ({header.sender})"
            save_draft(
                layer_png_bytes=bytes(ba_full.data()),
                thumb_png_bytes=bytes(ba_thumb.data()),
                bg_color="transparent",
                width=img.width(),
                height=img.height(),
                text_boxes=[],
                title=title,
            )
        except Exception:
            pass

    def _export_link(self) -> None:
        cfg = get_config()
        worker_url = (cfg.get("share_worker_url") or "").strip() or DEFAULT_WORKER_URL

        blob, header = self._build_sealed_blob()
        if blob is None or header is None:
            return

        goal_label = format_goal_label(header.goal_type, 0, header.goal_target).replace("0 / ", "")
        try:
            share_url, _ = upload_seal_blob(
                blob,
                worker_url=worker_url,
                upload_key=cfg.get("share_upload_key", ""),
                sender=header.sender,
                hint=header.hint,
                goal_label=goal_label,
            )
        except LinkShareError as exc:
            showWarning(str(exc))
            return

        self._auto_save_sent_to_drafts(header)
        invite_text = format_share_message(
            share_url,
            sender=header.sender,
            hint=header.hint,
            goal_label=goal_label,
        )
        QApplication.clipboard().setText(invite_text)
        _show_share_copied_dialog(invite_text, share_url, parent=self)
        self.close()

    def _export(self) -> None:
        blob, header = self._build_sealed_blob()
        if blob is None or header is None:
            return

        suggested = f"sealed-challenge-{header.challenge_id[:6]}.ankiseal"
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Sealed Challenge",
            suggested,
            "AnkiSeal Challenge (*.ankiseal)",
        )
        if not out_path:
            return
        if not out_path.endswith(".ankiseal"):
            out_path += ".ankiseal"

        try:
            Path(out_path).write_bytes(blob)
        except OSError as exc:
            showWarning(f"Could not write file: {exc}")
            return

        self._auto_save_sent_to_drafts(header)
        size_kb = len(blob) / 1024.0
        showInfo(
            f"Sealed challenge exported ({size_kb:.0f} KB) and saved to My Drafts!\n\n"
            f"Send {Path(out_path).name} to your friend.",
            title="Challenge Sealed",
        )
        self.close()


BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/sleepblacksheep"
_MORE_PROJECTS = (
    (
        "UHub",
        "Medical study hub add-on",
        "https://ankiweb.net/shared/info/1774917853",
        "addon_logo.png",
    ),
    (
        "Black Sheep",
        "Neuropsych trivia",
        "https://sleepblacksheep.org/?utm_source=anki_addon&utm_medium=settings&utm_campaign=ankiseal",
        "black_sheep.png",
    ),
    (
        "Constellation",
        "Syndrome trivia",
        "https://medconstellation.org/?utm_source=anki_addon&utm_medium=settings&utm_campaign=ankiseal",
        "constellation.png",
    ),
    (
        "Gram Slam",
        "Antibiotic game",
        "https://gramslam.org/?utm_source=anki_addon&utm_medium=settings&utm_campaign=ankiseal",
        "gramslam.png",
    ),
)


class SettingsDialog(QDialog):
    """Tabbed, airy settings pop-up matching UHub's visual formatting."""

    def __init__(self, addon_package: str, parent=None) -> None:
        super().__init__(parent or mw)
        self._addon_package = addon_package
        self.setObjectName("ankiseal_dialog")
        self.setWindowTitle("Settings — AnkiSeal")
        _set_addon_window_icon(self)
        self.resize(560, 560)
        self.setMinimumWidth(500)
        self.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))

        cfg = get_config()
        prefs = get_gallery_prefs()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(14)

        # Header + Buy Me a Coffee button right at top
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        lp = _addon_logo_path(self)
        if lp.exists():
            ll = QLabel(self)
            px = QPixmap(str(lp))
            if not px.isNull():
                ll.setPixmap(px.scaled(30, 30, _KEEP_ASPECT, _SMOOTH_TRANSFORM))
                hdr.addWidget(ll)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("AnkiSeal Settings", self)
        title.setProperty("class", "ankiseal_title")
        sub = QLabel("Keep studying quiet and customize your Gallery.", self)
        sub.setProperty("class", "ankiseal_helper")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        hdr.addLayout(title_col, 1)

        coffee_btn = QPushButton("☕ Buy Me a Coffee", self)
        coffee_btn.setObjectName("ankiseal_seal_btn")
        coffee_btn.setCursor(_HAND_CURSOR)
        coffee_btn.setToolTip("Support the developer (buymeacoffee.com/sleepblacksheep)")
        qconnect(coffee_btn.clicked, lambda: openLink(BUY_ME_A_COFFEE_URL))
        hdr.addWidget(coffee_btn)
        outer.addLayout(hdr)
        outer.addSpacing(4)

        # Clean 4-tab pill bar matching UHub
        tabs = QTabWidget(self)
        tabs.setObjectName("ankiseal_tabs")

        # --- Tab 1: Display & Gallery ---
        tab_disp = QWidget(tabs)
        lay_disp = QVBoxLayout(tab_disp)
        lay_disp.setContentsMargins(0, 10, 0, 0)
        lay_disp.setSpacing(10)

        disp_card, disp_layout = _make_card(tab_disp)
        disp_layout.addWidget(_section_title("Home Page Display", disp_card))

        self.show_featured = QCheckBox("Show Works in Progress below deck list", disp_card)
        self.show_featured.setChecked(cfg["show_on_deck_browser"])
        disp_layout.addWidget(self.show_featured)

        self.show_gallery = QCheckBox("Show Gallery Wall on home page", disp_card)
        self.show_gallery.setChecked(cfg["show_gallery_on_deck_browser"])
        disp_layout.addWidget(self.show_gallery)

        self.hide_header_check = QCheckBox("Hide Gallery header bar on home page", disp_card)
        self.hide_header_check.setChecked(bool(prefs.get("home_header_hidden", False)))
        disp_layout.addWidget(self.hide_header_check)

        self.show_stats = QCheckBox("Show accuracy on cards", disp_card)
        self.show_stats.setChecked(cfg["show_stats_tooltip"])
        disp_layout.addWidget(self.show_stats)

        disp_form = QFormLayout()
        disp_form.setSpacing(8)
        self.canvas_max_w = QSpinBox(disp_card)
        self.canvas_max_w.setRange(240, 720)
        self.canvas_max_w.setSuffix(" px")
        self.canvas_max_w.setValue(cfg["canvas_max_width"])
        disp_form.addRow(_field_label("Card width", disp_card), self.canvas_max_w)
        disp_layout.addLayout(disp_form)
        lay_disp.addWidget(disp_card)

        wall_card, wall_layout = _make_card(tab_disp)
        wall_layout.addWidget(_section_title("Gallery Wall", wall_card))
        wall_row = QHBoxLayout()
        wall_row.setSpacing(8)
        self.wall_select = QComboBox(wall_card)
        for label, key in _WALL_OPTIONS:
            self.wall_select.addItem(label, key)
        idx = self.wall_select.findData(prefs.get("wall", "charcoal"))
        if idx >= 0:
            self.wall_select.setCurrentIndex(idx)
        bg_btn = QPushButton("Import Background…", wall_card)
        bg_btn.setCursor(_HAND_CURSOR)
        qconnect(bg_btn.clicked, self._pick_bg)
        wall_row.addWidget(self.wall_select, 1)
        wall_row.addWidget(bg_btn)
        wall_layout.addLayout(wall_row)

        toggles_row = QHBoxLayout()
        toggles_row.setSpacing(14)
        self.spotlight_check = QCheckBox("Overhead spotlight", wall_card)
        self.spotlight_check.setChecked(bool(prefs.get("spotlight", True)))
        self.snap_check = QCheckBox("Snap to grid", wall_card)
        self.snap_check.setChecked(bool(prefs.get("snap", False)))
        toggles_row.addWidget(self.spotlight_check)
        toggles_row.addWidget(self.snap_check)
        toggles_row.addStretch(1)
        wall_layout.addLayout(toggles_row)

        text_form = QFormLayout()
        text_form.setSpacing(8)
        self.text_font_select = QComboBox(wall_card)
        for label, key in (
            ("Sans (System)", "sans"),
            ("Rounded", "rounded"),
            ("Serif (Georgia)", "serif"),
            ("Editorial (Baskerville)", "editorial"),
            ("Mono (Typewriter)", "mono"),
            ("Display (Impact)", "display"),
            ("Marker (Handwritten)", "marker"),
        ):
            self.text_font_select.addItem(label, key)
        fidx = self.text_font_select.findData(prefs.get("text_font", "sans"))
        if fidx >= 0:
            self.text_font_select.setCurrentIndex(fidx)
        text_form.addRow(_field_label("Caption font", wall_card), self.text_font_select)

        self._text_color = str(prefs.get("text_color") or "").strip().lower()
        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        self.text_color_btn = QPushButton(wall_card)
        self.text_color_btn.setCursor(_HAND_CURSOR)
        qconnect(self.text_color_btn.clicked, self._pick_text_color)
        reset_color_btn = QPushButton("Auto", wall_card)
        reset_color_btn.setCursor(_HAND_CURSOR)
        reset_color_btn.setToolTip("Match text color automatically to the wall background")
        qconnect(reset_color_btn.clicked, self._reset_text_color)
        color_row.addWidget(self.text_color_btn, 1)
        color_row.addWidget(reset_color_btn)
        text_form.addRow(_field_label("Caption color", wall_card), color_row)
        wall_layout.addLayout(text_form)
        self._sync_text_color_btn()

        lay_disp.addWidget(wall_card)
        lay_disp.addStretch(1)
        tabs.addTab(tab_disp, "Display")

        # --- Tab 2: Defaults & Sealing ---
        tab_def = QWidget(tabs)
        lay_def = QVBoxLayout(tab_def)
        lay_def.setContentsMargins(0, 10, 0, 0)
        lay_def.setSpacing(10)

        def_card, def_layout = _make_card(tab_def)
        def_layout.addWidget(_section_title("Challenge & Image Quality", def_card))
        def_form = QFormLayout()
        def_form.setSpacing(10)
        def_form.setFieldGrowthPolicy(getattr(QFormLayout, "FieldGrowthPolicy", QFormLayout).ExpandingFieldsGrow)

        self.default_deck = QLineEdit(cfg["default_deck_filter"], def_card)
        self.default_deck.setPlaceholderText("AnKing (blank = all decks)")
        def_form.addRow(_field_label("Default deck filter", def_card), self.default_deck)

        self.min_review_ms = QSpinBox(def_card)
        self.min_review_ms.setRange(0, 60000)
        self.min_review_ms.setSingleStep(250)
        self.min_review_ms.setSuffix(" ms")
        self.min_review_ms.setValue(cfg["min_review_ms"])
        def_form.addRow(_field_label("Min review time", def_card), self.min_review_ms)

        self.max_img_dim = QSpinBox(def_card)
        self.max_img_dim.setRange(400, 2400)
        self.max_img_dim.setSingleStep(100)
        self.max_img_dim.setSuffix(" px")
        self.max_img_dim.setValue(cfg["max_image_dim"])
        def_form.addRow(_field_label("Max sealed image", def_card), self.max_img_dim)

        self.jpeg_quality = QSpinBox(def_card)
        self.jpeg_quality.setRange(40, 98)
        self.jpeg_quality.setSuffix(" %")
        self.jpeg_quality.setValue(cfg["jpeg_quality"])
        def_form.addRow(_field_label("JPEG quality", def_card), self.jpeg_quality)

        def_layout.addLayout(def_form)
        lay_def.addWidget(def_card)
        lay_def.addStretch(1)
        tabs.addTab(tab_def, "Defaults")

        # --- Tab 3: Share Links ---
        tab_share = QWidget(tabs)
        lay_share = QVBoxLayout(tab_share)
        lay_share.setContentsMargins(0, 10, 0, 0)
        lay_share.setSpacing(10)

        share_card, share_layout = _make_card(tab_share)
        share_layout.addWidget(_section_title("Share Links (Cloudflare Worker)", share_card))
        share_form = QFormLayout()
        share_form.setSpacing(10)
        share_form.setFieldGrowthPolicy(getattr(QFormLayout, "FieldGrowthPolicy", QFormLayout).ExpandingFieldsGrow)

        self.worker_url = QLineEdit(cfg.get("share_worker_url") or DEFAULT_WORKER_URL, share_card)
        self.worker_url.setPlaceholderText(DEFAULT_WORKER_URL)
        self.worker_url.setMinimumWidth(240)
        share_form.addRow(_field_label("Worker URL", share_card), self.worker_url)

        self.upload_key = QLineEdit(cfg.get("share_upload_key", ""), share_card)
        self.upload_key.setPlaceholderText("Optional UPLOAD_KEY secret")
        self.upload_key.setEchoMode(getattr(QLineEdit, "EchoMode", QLineEdit).Password)
        self.upload_key.setMinimumWidth(240)
        share_form.addRow(_field_label("Upload key", share_card), self.upload_key)
        share_layout.addLayout(share_form)

        share_helper = QLabel(
            "Defaults to the built-in AnkiSeal share Worker so one-click links work out of the box. "
            "Only encrypted .ankiseal bytes are uploaded — never your image or secret note.",
            share_card,
        )
        share_helper.setProperty("class", "ankiseal_helper")
        share_helper.setWordWrap(True)
        share_layout.addWidget(share_helper)
        lay_share.addWidget(share_card)
        lay_share.addStretch(1)
        tabs.addTab(tab_share, "Share Links")

        outer.addWidget(tabs, 1)

        # --- Tab 4: More by sleepblacksheep ---
        tab_more = QWidget(tabs)
        lay_more = QVBoxLayout(tab_more)
        lay_more.setContentsMargins(0, 10, 0, 0)
        lay_more.setSpacing(10)

        from aqt.qt import QGridLayout, QIcon, QSize

        more_card, more_lay = _make_card(tab_more)
        more_lay.setSpacing(10)
        more_lay.addWidget(_section_title("More by sleepblacksheep", more_card))
        more_sub = QLabel(
            "Other study tools and quick review games built by the same creator.",
            more_card,
        )
        more_sub.setProperty("class", "ankiseal_helper")
        more_sub.setWordWrap(True)
        more_lay.addWidget(more_sub)

        grid = QGridLayout()
        grid.setSpacing(10)
        assets_dir = Path(__file__).parent / "web" / "assets"
        for i, (proj_name, proj_sub, proj_url, proj_icon) in enumerate(_MORE_PROJECTS):
            tile = QPushButton(more_card)
            tile.setCursor(_HAND_CURSOR)
            tile.setToolTip(f"{proj_name} — {proj_sub}")
            tile.setText(f"{proj_name}  ·  {proj_sub}")
            icon_p = assets_dir / proj_icon
            if icon_p.exists():
                tile.setIcon(QIcon(str(icon_p)))
                tile.setIconSize(QSize(24, 24))
            tile.setMinimumHeight(46)
            tile.setStyleSheet("text-align: left; padding: 8px 12px; font-size: 12px;")
            qconnect(tile.clicked, lambda _checked=False, u=proj_url: openLink(u))
            grid.addWidget(tile, i // 2, i % 2)
        more_lay.addLayout(grid)
        lay_more.addWidget(more_card)
        lay_more.addStretch(1)
        tabs.addTab(tab_more, "More")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setCursor(_HAND_CURSOR)
        qconnect(cancel_btn.clicked, self.reject)
        save_btn = QPushButton("Save Settings", self)
        save_btn.setObjectName("ankiseal_primary_btn")
        save_btn.setCursor(_HAND_CURSOR)
        save_btn.setDefault(True)
        qconnect(save_btn.clicked, self._save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        btn_row.addStretch(1)
        outer.addLayout(btn_row)

    def _pick_bg(self) -> None:
        if pick_custom_bg_dialog(self):
            idx = self.wall_select.findData("custom")
            if idx >= 0:
                self.wall_select.setCurrentIndex(idx)

    def _sync_text_color_btn(self) -> None:
        if self._text_color:
            qc = QColor(self._text_color)
            lum = (0.299 * qc.red() + 0.587 * qc.green() + 0.114 * qc.blue()) / 255.0
            fg = "#0f172a" if lum >= 0.55 else "#f8fafc"
            self.text_color_btn.setText(self._text_color.upper())
            self.text_color_btn.setStyleSheet(
                f"background: {self._text_color}; color: {fg}; border: 1px solid rgba(148,163,184,0.45);"
            )
        else:
            self.text_color_btn.setText("Auto (match wall)")
            self.text_color_btn.setStyleSheet("")

    def _pick_text_color(self) -> None:
        initial = QColor(self._text_color) if self._text_color else QColor("#f8fafc")
        chosen = QColorDialog.getColor(initial, self, "Choose Gallery Plaque Text Color")
        if chosen.isValid():
            self._text_color = chosen.name().lower()
            self._sync_text_color_btn()

    def _reset_text_color(self) -> None:
        self._text_color = ""
        self._sync_text_color_btn()

    def _save(self) -> None:
        cfg = {
            "default_deck_filter": self.default_deck.text().strip(),
            "show_on_deck_browser": self.show_featured.isChecked(),
            "show_gallery_on_deck_browser": self.show_gallery.isChecked(),
            "show_stats_tooltip": self.show_stats.isChecked(),
            "min_review_ms": int(self.min_review_ms.value()),
            "max_image_dim": int(self.max_img_dim.value()),
            "jpeg_quality": int(self.jpeg_quality.value()),
            "canvas_max_width": int(self.canvas_max_w.value()),
            "share_worker_url": self.worker_url.text().strip().rstrip("/"),
            "share_upload_key": self.upload_key.text().strip(),
        }
        mw.addonManager.writeConfig(self._addon_package, cfg)
        update_gallery_prefs(
            {
                "wall": self.wall_select.currentData(),
                "spotlight": self.spotlight_check.isChecked(),
                "snap": self.snap_check.isChecked(),
                "home_header_hidden": self.hide_header_check.isChecked(),
                "text_font": self.text_font_select.currentData(),
                "text_color": self._text_color,
            }
        )
        _refresh_deck_browser()
        tooltip("AnkiSeal settings saved.")
        self.accept()


def _top_level_deck_names() -> list[str]:
    if not mw or not mw.col:
        return []
    names = set()
    for item in mw.col.decks.all_names_and_ids():
        top = item.name.split("::", 1)[0].strip()
        if top:
            names.add(top)
    return sorted(names, key=lambda s: s.lower())


class DeckPickerDialog(QDialog):
    """UHub-styled dialog letting the challenged user choose which decks count."""

    def __init__(self, selected: Optional[list[str]] = None, parent=None) -> None:
        super().__init__(parent or mw)
        self.setObjectName("ankiseal_dialog")
        self.setWindowTitle("Choose Counting Decks — AnkiSeal")
        self.resize(420, 420)
        self.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))
        self.chosen_decks: list[str] = list(selected or [])

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 14)
        outer.setSpacing(12)

        title = QLabel("Which Decks Should Count?", self)
        title.setProperty("class", "ankiseal_title")
        outer.addWidget(title)

        sub = QLabel(
            "You decide which decks progress this challenge. Subdecks are automatically included.",
            self,
        )
        sub.setProperty("class", "ankiseal_helper")
        sub.setWordWrap(True)
        outer.addWidget(sub)

        card, card_layout = _make_card(self)
        self.all_check = QCheckBox("Count all decks", card)
        self.all_check.setChecked(not selected)
        qconnect(self.all_check.toggled, self._sync_checks)
        card_layout.addWidget(self.all_check)

        from aqt.qt import QScrollArea

        scroll = QScrollArea(card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(getattr(QFrame, "Shape", QFrame).NoFrame)
        inner = QWidget(scroll)
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(4, 4, 4, 4)
        inner_lay.setSpacing(6)

        selected_set = set(selected or [])
        self._deck_checks: list[tuple[str, QCheckBox]] = []
        for dname in _top_level_deck_names():
            cb = QCheckBox(dname, inner)
            cb.setChecked(dname in selected_set)
            inner_lay.addWidget(cb)
            self._deck_checks.append((dname, cb))
        inner_lay.addStretch(1)
        scroll.setWidget(inner)
        card_layout.addWidget(scroll, 1)
        outer.addWidget(card, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setCursor(_HAND_CURSOR)
        qconnect(cancel_btn.clicked, self.reject)
        ok_btn = QPushButton("Apply Decks", self)
        ok_btn.setObjectName("ankiseal_primary_btn")
        ok_btn.setCursor(_HAND_CURSOR)
        ok_btn.setDefault(True)
        qconnect(ok_btn.clicked, self._apply)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        btn_row.addStretch(1)
        outer.addLayout(btn_row)

        self._sync_checks()

    def _sync_checks(self) -> None:
        use_all = self.all_check.isChecked()
        for _, cb in self._deck_checks:
            cb.setEnabled(not use_all)

    def _apply(self) -> None:
        if self.all_check.isChecked():
            self.chosen_decks = []
        else:
            picked = [name for name, cb in self._deck_checks if cb.isChecked()]
            if not picked:
                showWarning("Pick at least one deck, or select 'Count all decks'.")
                return
            self.chosen_decks = picked
        self.accept()


def pick_decks_for_challenge(challenge_id: str, parent=None) -> bool:
    if not mw or not mw.col:
        return False
    rec = get_record(challenge_id)
    if not rec:
        return False
    try:
        header = load_challenge_header(rec)
        current = rec.effective_decks(header.deck_filter)
    except Exception:
        current = rec.effective_decks("")

    dlg = DeckPickerDialog(selected=current, parent=parent or mw)
    if dlg.exec():
        set_challenge_decks(
            challenge_id,
            dlg.chosen_decks,
            mw.col,
            min_review_ms=get_config()["min_review_ms"],
        )
        _refresh_deck_browser()
        tooltip("Updated counting decks.")
        return True
    return False


def _finish_import_from_path(src_path: str, parent=None) -> bool:
    try:
        preview_header = read_header(Path(src_path).read_bytes())
    except (OSError, SealFormatError) as exc:
        showWarning(f"Could not import challenge:\n{exc}")
        return False

    # Challenged user always chooses which decks count toward progress
    picker = DeckPickerDialog(selected=[], parent=parent or mw)
    if not picker.exec():
        return False
    chosen_decks = picker.chosen_decks
    baseline_mature = count_mature_cards(mw.col, deck_filter=chosen_decks)

    try:
        header, _ = import_seal_file(
            src_path,
            baseline_mature=baseline_mature,
            selected_decks=chosen_decks,
            col=mw.col,
            min_review_ms=get_config()["min_review_ms"],
        )
    except Exception as exc:
        showWarning(f"Import failed: {exc}")
        return False

    _refresh_deck_browser()

    goal_line = format_goal_label(header.goal_type, 0, header.goal_target).replace("0 / ", "")
    deck_txt = ", ".join(chosen_decks) if chosen_decks else "All decks"
    _show_import_success_dialog(
        sender=header.sender,
        goal_text=goal_line,
        deck_text=deck_txt,
        hint=header.hint,
        parent=parent,
    )
    return True


def _show_share_copied_dialog(invite_text: str, share_url: str, parent=None) -> None:
    dlg = QDialog(parent or mw)
    dlg.setObjectName("ankiseal_dialog")
    dlg.setWindowTitle("Share Link Copied — AnkiSeal")
    _set_addon_window_icon(dlg)
    dlg.resize(480, 310)
    dlg.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))

    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(18, 18, 18, 16)
    outer.setSpacing(12)

    hdr = QHBoxLayout()
    hdr.setSpacing(10)
    lp = _addon_logo_path(dlg)
    if lp.exists():
        ll = QLabel(dlg)
        px = QPixmap(str(lp))
        if not px.isNull():
            ll.setPixmap(px.scaled(32, 32, _KEEP_ASPECT, _SMOOTH_TRANSFORM))
            hdr.addWidget(ll)
    title = QLabel("Sealed Link Ready", dlg)
    title.setProperty("class", "ankiseal_title")
    hdr.addWidget(title)
    hdr.addStretch(1)
    outer.addLayout(hdr)

    sub = QLabel(
        "Your invite message and link are copied to the clipboard. Also saved a copy in My Drafts.",
        dlg,
    )
    sub.setProperty("class", "ankiseal_helper")
    sub.setWordWrap(True)
    outer.addWidget(sub)

    card, card_lay = _make_card(dlg)
    preview = QPlainTextEdit(card)
    preview.setPlainText(invite_text)
    preview.setReadOnly(True)
    preview.setMaximumHeight(110)
    card_lay.addWidget(preview)
    outer.addWidget(card)

    btns = QHBoxLayout()
    btns.addStretch(1)
    copy_again = QPushButton("Copy Again", dlg)
    copy_again.setCursor(_HAND_CURSOR)
    qconnect(copy_again.clicked, lambda: (QApplication.clipboard().setText(invite_text), tooltip("Invite copied.")))
    done_btn = QPushButton("Done", dlg)
    done_btn.setObjectName("ankiseal_primary_btn")
    done_btn.setCursor(_HAND_CURSOR)
    done_btn.setDefault(True)
    qconnect(done_btn.clicked, dlg.accept)
    btns.addWidget(copy_again)
    btns.addWidget(done_btn)
    btns.addStretch(1)
    outer.addLayout(btns)
    dlg.exec()


def _show_import_success_dialog(
    *,
    sender: str,
    goal_text: str,
    deck_text: str,
    hint: str = "",
    parent=None,
) -> None:
    dlg = QDialog(parent or mw)
    dlg.setObjectName("ankiseal_dialog")
    dlg.setWindowTitle("Challenge Imported — AnkiSeal")
    _set_addon_window_icon(dlg)
    dlg.resize(450, 320)
    dlg.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))

    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(18, 18, 18, 16)
    outer.setSpacing(12)

    hdr = QHBoxLayout()
    hdr.setSpacing(12)
    lp = _addon_logo_path(dlg)
    if lp.exists():
        ll = QLabel(dlg)
        px = QPixmap(str(lp))
        if not px.isNull():
            ll.setPixmap(px.scaled(38, 38, _KEEP_ASPECT, _SMOOTH_TRANSFORM))
            hdr.addWidget(ll)
    title_col = QVBoxLayout()
    title_col.setSpacing(2)
    title = QLabel(f"Challenge from {sender}", dlg)
    title.setProperty("class", "ankiseal_title")
    subtitle = QLabel("Now active — any previous challenge is paused.", dlg)
    subtitle.setProperty("class", "ankiseal_helper")
    title_col.addWidget(title)
    title_col.addWidget(subtitle)
    hdr.addLayout(title_col, 1)
    outer.addLayout(hdr)

    card, card_lay = _make_card(dlg)
    card_lay.setSpacing(10)
    form = QFormLayout()
    form.setSpacing(8)
    goal_lbl = QLabel(goal_text, card)
    goal_lbl.setStyleSheet("font-weight: 600; font-size: 13px;")
    deck_lbl = QLabel(deck_text, card)
    deck_lbl.setWordWrap(True)
    deck_lbl.setStyleSheet("font-size: 12.5px;")
    form.addRow(_field_label("Goal", card), goal_lbl)
    form.addRow(_field_label("Counting", card), deck_lbl)
    card_lay.addLayout(form)

    if hint:
        sep = QFrame(card)
        sep.setFrameShape(getattr(QFrame, "Shape", QFrame).HLine)
        sep.setStyleSheet("background: rgba(148, 163, 184, 0.2); max-height: 1px; border: none;")
        card_lay.addWidget(sep)
        hint_cap = QLabel("Note from sender", card)
        hint_cap.setStyleSheet("font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; opacity: 0.65;")
        hint_val = QLabel(f'“{hint}”', card)
        hint_val.setWordWrap(True)
        hint_val.setStyleSheet("font-size: 13.5px; font-weight: 500; padding-top: 2px;")
        card_lay.addWidget(hint_cap)
        card_lay.addWidget(hint_val)
    outer.addWidget(card)

    note = QLabel(
        "The artwork stays sealed in Works in Progress and hangs in your Gallery once you reach 100%.",
        dlg,
    )
    note.setProperty("class", "ankiseal_helper")
    note.setWordWrap(True)
    outer.addWidget(note)

    btns = QHBoxLayout()
    btns.addStretch(1)
    ok_btn = QPushButton("Start Studying", dlg)
    ok_btn.setObjectName("ankiseal_primary_btn")
    ok_btn.setCursor(_HAND_CURSOR)
    ok_btn.setDefault(True)
    ok_btn.setMinimumWidth(140)
    qconnect(ok_btn.clicked, dlg.accept)
    btns.addWidget(ok_btn)
    btns.addStretch(1)
    outer.addLayout(btns)
    dlg.exec()


def import_challenge_dialog(parent=None) -> bool:
    if not mw or not mw.col:
        return False
    path, _ = QFileDialog.getOpenFileName(
        parent or mw,
        "Import AnkiSeal Challenge",
        "",
        "AnkiSeal Challenge (*.ankiseal);;All Files (*)",
    )
    if not path:
        return False
    return _finish_import_from_path(path, parent=parent)


def import_challenge_from_link_dialog(parent=None) -> bool:
    if not mw or not mw.col:
        return False

    dlg = QDialog(parent or mw)
    dlg.setObjectName("ankiseal_dialog")
    dlg.setWindowTitle("Import from Link — AnkiSeal")
    dlg.resize(480, 220)
    dlg.setStyleSheet(build_dialog_qss(get_tokens(parent or mw)))

    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(16, 16, 16, 14)
    outer.setSpacing(12)

    title = QLabel("Import Challenge from Link", dlg)
    title.setProperty("class", "ankiseal_title")
    outer.addWidget(title)

    card, card_layout = _make_card(dlg)
    helper = QLabel(
        "Paste an AnkiSeal share link (from your Cloudflare Worker or any direct .ankiseal URL).",
        card,
    )
    helper.setProperty("class", "ankiseal_helper")
    helper.setWordWrap(True)
    card_layout.addWidget(helper)

    url_edit = QLineEdit(card)
    url_edit.setPlaceholderText("https://ankiseal-share.yourname.workers.dev/c/...")
    # Auto-prefill if a URL is already on the clipboard
    clip = (QApplication.clipboard().text() or "").strip()
    if clip.startswith(("https://", "http://")):
        url_edit.setText(clip)
    card_layout.addWidget(url_edit)
    outer.addWidget(card)

    btn_row = QHBoxLayout()
    btn_row.setSpacing(10)
    btn_row.addStretch(1)
    cancel_btn = QPushButton("Cancel", dlg)
    cancel_btn.setCursor(_HAND_CURSOR)
    qconnect(cancel_btn.clicked, dlg.reject)
    ok_btn = QPushButton("Download && Import", dlg)
    ok_btn.setObjectName("ankiseal_primary_btn")
    ok_btn.setCursor(_HAND_CURSOR)
    ok_btn.setDefault(True)
    qconnect(ok_btn.clicked, dlg.accept)
    btn_row.addWidget(cancel_btn)
    btn_row.addWidget(ok_btn)
    btn_row.addStretch(1)
    outer.addLayout(btn_row)

    if not dlg.exec():
        return False

    return _import_from_url(url_edit.text().strip(), parent=parent)


def _import_from_url(url: str, parent=None) -> bool:
    try:
        blob = download_seal_blob(url)
    except LinkShareError as exc:
        showWarning(str(exc))
        return False

    fd = tempfile.NamedTemporaryFile(prefix="ankiseal-dl-", suffix=".ankiseal", delete=False)
    try:
        fd.write(blob)
        fd.close()
        return _finish_import_from_path(fd.name, parent=parent)
    finally:
        try:
            Path(fd.name).unlink(missing_ok=True)
        except OSError:
            pass


_SEEN_CLIPBOARD_LINKS: set[str] = set()
_CHECKING_CLIPBOARD = False


def _is_ankiseal_share_link(text: str) -> str:
    """Return extracted AnkiSeal share URL if present (bare link or multi-line invite), else ''."""
    url = extract_share_url(text)
    if not url.startswith(("https://", "http://")):
        return ""
    cfg_worker = (get_config().get("share_worker_url") or "").strip().rstrip("/")
    allowed = {DEFAULT_WORKER_URL.rstrip("/")}
    if cfg_worker:
        allowed.add(cfg_worker)
    for base in allowed:
        if url.startswith(base + "/c/") and len(url) > len(base) + 3:
            return url
    return ""


def check_clipboard_for_share_link() -> None:
    """Zero-paste convenience: when Anki gains focus, offer to import a newly copied AnkiSeal link."""
    global _CHECKING_CLIPBOARD
    if _CHECKING_CLIPBOARD or not mw or not mw.col:
        return
    try:
        clip = (QApplication.clipboard().text() or "").strip()
    except Exception:
        return
    share_url = _is_ankiseal_share_link(clip)
    if not share_url or share_url in _SEEN_CLIPBOARD_LINKS:
        return
    _SEEN_CLIPBOARD_LINKS.add(share_url)
    _CHECKING_CLIPBOARD = True
    try:
        ans = QMessageBox.question(
            mw,
            "AnkiSeal Link Detected",
            "A sealed challenge link is on your clipboard.\n\nDownload and import it into Anki now?",
        )
        if ans == _YES_BTN:
            _import_from_url(share_url, parent=mw)
    finally:
        _CHECKING_CLIPBOARD = False


class GalleryDialog(QDialog):
    """Interactive customizable gallery wall pop-up window powered by AnkiWebView."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent or mw)
        self.setWindowTitle("AnkiSeal — Customize Gallery")
        _set_addon_window_icon(self)
        self.resize(1020, 680)
        self.setMinimumSize(640, 440)
        self.setAttribute(_WA_DELETE, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.web = AnkiWebView(self)
        self.web.setSizePolicy(_EXPANDING, _EXPANDING)
        self.web.setMinimumSize(640, 440)
        try:
            self.web.page().setBackgroundColor(QColor("#171513"))
        except Exception:
            pass
        self.web.set_bridge_command(self._on_bridge_cmd, self)
        self.web.loadFinished.connect(self._on_load_finished)
        layout.addWidget(self.web)

        web_dir = Path(__file__).resolve().parent / "web"
        self._engine_js = (web_dir / "reveal_engine.js").read_text(encoding="utf-8")
        self._template_html = (web_dir / "gallery.html").read_text(encoding="utf-8")
        self._cleaned = False

        QTimer.singleShot(0, self._load_shell)

    def closeEvent(self, event) -> None:
        if not self._cleaned:
            self._cleaned = True
            try:
                self.web.cleanup()
            except Exception:
                pass
        super().closeEvent(event)

    def _on_load_finished(self, ok: bool) -> None:
        if ok and not self._cleaned:
            QTimer.singleShot(25, self._push_data)

    def _load_shell(self) -> None:
        if self._cleaned:
            return
        try:
            addon_pkg = mw.addonManager.addonFromModule(__name__)
            tex_base = f"/_addons/{addon_pkg}/web/textures"
            html_out = (
                self._template_html.replace("__REVEAL_ENGINE_JS__", self._engine_js)
                .replace("__TEX_BASE__", tex_base)
            )
            style_only = ""
            body_inner = html_out
            if "<style>" in html_out and "</style>" in html_out:
                style_only = "<style>" + html_out.split("<style>", 1)[1].split("</style>", 1)[0] + "</style>"
            if "<body>" in html_out and "</body>" in html_out:
                body_inner = html_out.split("<body>", 1)[1].split("</body>", 1)[0]

            self.web.stdHtml(body_inner, head=style_only, default_css=False, context=self)
        except Exception as exc:
            showWarning(f"Could not render AnkiSeal Gallery:\n{exc}")

    def _push_data(self) -> None:
        if self._cleaned:
            return
        try:
            payload = build_gallery_payload()
            payload["isDark"] = is_dark_mode(self)
            # Gallery strictly displays completed artworks only!
            payload["items"] = payload.get("galleryItems") or [
                it for it in (payload.get("items") or []) if it.get("isComplete")
            ]
            payload_json = json.dumps(payload).replace("</", "<\\/")
            self.web.eval(f"if (window.__ankisealLoad) {{ window.__ankisealLoad({payload_json}); }}")
        except Exception as exc:
            showWarning(f"Could not load gallery artworks:\n{exc}")

    def _save_png(self, data_url: str) -> None:
        raw = _decode_png_data_url(data_url)
        if not raw:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save AnkiSeal Print",
            "ankiseal-print.png",
            "PNG Images (*.png)",
        )
        if not path:
            return
        try:
            Path(path).write_bytes(raw)
            tooltip("Saved artwork PNG.")
        except OSError as exc:
            showWarning(f"Could not save PNG: {exc}")

    def _on_bridge_cmd(self, cmd: str) -> Any:
        if not cmd.startswith("gallery:"):
            return False

        rest = cmd[len("gallery:") :]
        if ":" in rest:
            action, raw_payload = rest.split(":", 1)
            try:
                payload = json.loads(raw_payload)
            except json.JSONDecodeError:
                payload = {}
        else:
            action, payload = rest, {}

        if action == "ready":
            self._push_data()
            return True

        if action == "prefs":
            update_gallery_prefs(payload)
            _refresh_deck_browser()
            return True

        if action == "layout":
            cid = str(payload.get("id", ""))
            if cid:
                update_record_layout(cid, payload)
                _refresh_deck_browser()
            return True

        if action == "bulk_layout":
            layouts = payload.get("layouts", [])
            if isinstance(layouts, list):
                update_bulk_layouts(layouts)
                _refresh_deck_browser()
            return True

        if action == "set_active":
            cid = str(payload.get("id", ""))
            if cid and mw and mw.col:
                switch_active_challenge(cid, mw.col, min_review_ms=get_config()["min_review_ms"])
                _refresh_deck_browser()
                tooltip("Now progressing this challenge.")
                self._push_data()
            return True

        if action == "pick_decks":
            cid = str(payload.get("id", ""))
            if cid and pick_decks_for_challenge(cid, self):
                self._push_data()
            return True

        if action == "toggle_hide":
            cid = str(payload.get("id", ""))
            rec = get_record(cid)
            if rec:
                set_challenge_hidden(cid, not rec.hidden_from_home)
                _refresh_deck_browser()
                self._push_data()
            return True

        if action == "reset":
            cid = str(payload.get("id", ""))
            if cid and reset_challenge_with_confirm(cid, self):
                self._push_data()
            return True

        if action == "delete":
            cid = str(payload.get("id", ""))
            if cid:
                ans = QMessageBox.question(
                    self,
                    "Delete Challenge",
                    "Remove this artwork from your gallery wall?",
                )
                if ans == _YES_BTN:
                    remove_challenge(cid)
                    _refresh_deck_browser()
                    self._push_data()
            return True

        if action == "save_png":
            self._save_png(str(payload.get("dataUrl", "")))
            return True

        if action == "import":
            if import_challenge_dialog(self):
                self._push_data()
            return True

        if action == "import_link":
            if import_challenge_from_link_dialog(self):
                self._push_data()
            return True

        if action == "create":
            _open_nonmodal("_ankiseal_create", lambda: CreateChallengeDialog(mw))
            return True

        if action == "pick_bg":
            if pick_custom_bg_dialog(self):
                self._push_data()
            return True

        return False


def _render_qr_pixmap(text: str, module_px: int = 7, quiet: int = 4) -> QPixmap:
    """Render a crisp pure-Qt QPixmap QR code (zero QtSvg dependency)."""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    side = (n + quiet * 2) * module_px
    img = QImage(side, side, _IMG_FORMAT_RGB32)
    img.fill(QColor("#ffffff"))
    dark_px = QColor("#0f172a").rgb()
    for r in range(n):
        row = matrix[r]
        py0 = (r + quiet) * module_px
        for c in range(n):
            if row[c]:
                px0 = (c + quiet) * module_px
                for dy in range(module_px):
                    for dx in range(module_px):
                        img.setPixel(px0 + dx, py0 + dy, dark_px)
    return QPixmap.fromImage(img)


_IMG_FORMAT_RGB32 = getattr(QImage, "Format", QImage).Format_RGB32


class PhoneDrawDialog(QDialog):
    """QR-code companion dialog that streams finished sketches from a phone straight into Create a Seal."""

    def __init__(
        self,
        parent=None,
        bg_color: str = "#f8f4ec",
        width: int = 800,
        height: int = 800,
        on_drawing=None,
    ) -> None:
        super().__init__(parent or mw)
        self._bg_color = bg_color
        self._canvas_w = width
        self._canvas_h = height
        self._on_drawing = on_drawing
        self._closed = False
        self._polling_busy = False
        self._last_seq = 0
        self._code = ""
        self._url = ""
        cfg = get_config()
        self._worker_url = (cfg.get("share_worker_url") or DEFAULT_WORKER_URL).strip() or DEFAULT_WORKER_URL

        self.setWindowTitle("Draw on Phone — AnkiSeal")
        _set_addon_window_icon(self)
        self.setMinimumWidth(420)
        self.resize(440, 520)

        t = get_tokens(self)
        self.setObjectName("ankiseal_dialog")
        self.setStyleSheet(build_dialog_qss(t))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)

        hdr = QLabel("Draw on Your Phone")
        hdr.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {t.text};")
        hdr.setAlignment(_ALIGN_CENTER)
        outer.addWidget(hdr)

        sub = QLabel("Scan this QR code with your phone camera to sketch with touch or stylus, then tap <b>Send to Anki</b>.")
        sub.setWordWrap(True)
        sub.setAlignment(_ALIGN_CENTER)
        sub.setStyleSheet(f"font-size: 12px; color: {t.text_muted};")
        outer.addWidget(sub)

        qr_card = QFrame()
        qr_card.setStyleSheet(
            "QFrame { background: #ffffff; border-radius: 16px; border: 1px solid rgba(15,23,42,0.12); }"
        )
        qr_lay = QVBoxLayout(qr_card)
        qr_lay.setContentsMargins(18, 18, 18, 18)
        qr_lay.setAlignment(_ALIGN_CENTER)

        self.qr_lbl = QLabel("Starting session…")
        self.qr_lbl.setAlignment(_ALIGN_CENTER)
        self.qr_lbl.setMinimumSize(230, 230)
        self.qr_lbl.setStyleSheet("color: #334155; font-size: 12.5px; border: none; background: transparent;")
        qr_lay.addWidget(self.qr_lbl)
        outer.addWidget(qr_card, 0, _ALIGN_CENTER)

        self.status_lbl = QLabel("Connecting to AnkiSeal relay…")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setAlignment(_ALIGN_CENTER)
        self.status_lbl.setStyleSheet(
            f"font-size: 12px; font-weight: 600; color: {t.accent}; padding: 4px 10px;"
        )
        outer.addWidget(self.status_lbl)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setReadOnly(True)
        self.url_edit.setPlaceholderText("Generating phone link…")
        url_row.addWidget(self.url_edit, 1)

        self.copy_btn = QPushButton("Copy Link")
        self.copy_btn.setEnabled(False)
        qconnect(self.copy_btn.clicked, self._copy_url)
        url_row.addWidget(self.copy_btn)
        outer.addLayout(url_row)

        note = QLabel("Works over Wi-Fi or cellular · Session expires in 15 min & deletes on close.")
        note.setWordWrap(True)
        note.setAlignment(_ALIGN_CENTER)
        note.setStyleSheet(f"font-size: 10.5px; color: {t.text_muted};")
        outer.addWidget(note)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        done_btn = QPushButton("Done")
        done_btn.setObjectName("ankiseal_primary_btn")
        done_btn.setMinimumWidth(110)
        qconnect(done_btn.clicked, self.accept)
        btn_row.addWidget(done_btn)
        btn_row.addStretch(1)
        outer.addLayout(btn_row)

        self._inbox: "queue.Queue[tuple]" = queue.Queue()

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(120)
        self._drain_timer.timeout.connect(self._drain_inbox)
        self._drain_timer.start()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2000)
        self._poll_timer.timeout.connect(self._poll_tick)

        threading.Thread(target=self._start_session_bg, daemon=True).start()

    def _drain_inbox(self) -> None:
        if self._closed:
            return
        while True:
            try:
                event = self._inbox.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "ready":
                self._on_session_ready(event[1], event[2])
            elif kind == "error":
                self._show_error(event[1])
            elif kind == "image":
                self._deliver_drawing(event[1], event[2])

    def _start_session_bg(self) -> None:
        try:
            data = create_draw_session(
                self._worker_url,
                bg_color=self._bg_color,
                width=self._canvas_w,
                height=self._canvas_h,
            )
        except Exception as exc:
            self._inbox.put(("error", str(exc)))
            return

        code = str(data.get("code", "")).strip()
        url = str(data.get("url", "")).strip()
        self._inbox.put(("ready", code, url))

    def _show_error(self, msg: str) -> None:
        self.qr_lbl.setText("Unavailable")
        self.status_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #f87171;")
        self.status_lbl.setText(f"Could not start session: {msg}")

    def _on_session_ready(self, code: str, url: str) -> None:
        self._code = code
        self._url = url
        self.url_edit.setText(url)
        self.copy_btn.setEnabled(True)
        try:
            pix = _render_qr_pixmap(url, module_px=6, quiet=3)
            self.qr_lbl.setPixmap(pix)
        except Exception as exc:
            self.qr_lbl.setText(f"Open link below\n({exc})")
        self.status_lbl.setText("Waiting for phone… draw and tap Send to Anki.")
        self._poll_timer.start()

    def _copy_url(self) -> None:
        if self._url:
            QApplication.clipboard().setText(self._url)
            tooltip("Phone drawing link copied.")

    def _poll_tick(self) -> None:
        if self._closed or self._polling_busy or not self._code:
            return
        self._polling_busy = True
        code = self._code
        last_seq = self._last_seq

        def _worker() -> None:
            try:
                res = poll_draw_session(self._worker_url, code)
                seq = int(res.get("seq") or 0)
                if res.get("ready") and seq > last_seq:
                    png_bytes = download_draw_image(self._worker_url, code)
                    self._inbox.put(("image", seq, png_bytes))
            except Exception:
                pass
            finally:
                self._polling_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _deliver_drawing(self, seq: int, png_bytes: bytes) -> None:
        if seq <= self._last_seq:
            return
        self._last_seq = seq
        self.status_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #22c55e;")
        label = "Drawing received! Send again to update, or click Done." if seq == 1 else f"Updated from phone (#{seq})! Send again or click Done."
        self.status_lbl.setText(label)
        if self._on_drawing:
            data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
            self._on_drawing(data_url)

    def _cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._drain_timer.stop()
        except Exception:
            pass
        try:
            self._poll_timer.stop()
        except Exception:
            pass
        code = self._code
        if code:
            threading.Thread(
                target=delete_draw_session,
                args=(self._worker_url, code),
                daemon=True,
            ).start()

    def done(self, result: int) -> None:
        self._cleanup()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._cleanup()
        super().closeEvent(event)


class ArtStudioDialog(QDialog):
    """Create a Seal — built-in UHub-styled drawing, text, and clipboard canvas."""

    def __init__(
        self,
        parent=None,
        on_use_image=None,
        initial_draft: Optional[Dict[str, Any]] = None,
        initial_image_path: Optional[str] = None,
    ) -> None:
        super().__init__(parent or mw)
        self._on_use_image = on_use_image
        self._initial_draft = initial_draft
        self._initial_image_path = initial_image_path
        self.setWindowTitle("Edit Seal — AnkiSeal" if (initial_draft or initial_image_path) else "Create a Seal — AnkiSeal")
        _set_addon_window_icon(self)
        self.resize(1040, 740)
        self.setMinimumSize(760, 540)
        self.setAttribute(_WA_DELETE, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.web = AnkiWebView(self)
        self.web.setSizePolicy(_EXPANDING, _EXPANDING)
        self.web.setMinimumSize(760, 540)
        try:
            self.web.page().setBackgroundColor(
                QColor("#0f172a" if is_dark_mode(parent or mw) else "#f1f5f9")
            )
        except Exception:
            pass
        self.web.set_bridge_command(self._on_bridge_cmd, self)
        self.web.loadFinished.connect(self._on_load_finished)
        layout.addWidget(self.web)

        html_path = Path(__file__).resolve().parent / "web" / "art_studio.html"
        self._html = html_path.read_text(encoding="utf-8")
        self._cleaned = False

        QTimer.singleShot(0, self._load)

    def closeEvent(self, event) -> None:
        if not self._cleaned:
            self._cleaned = True
            try:
                self.web.cleanup()
            except Exception:
                pass
        super().closeEvent(event)

    def _load(self) -> None:
        if self._cleaned:
            return
        style_only = ""
        body_inner = self._html
        if "<style>" in self._html and "</style>" in self._html:
            style_only = "<style>" + self._html.split("<style>", 1)[1].split("</style>", 1)[0] + "</style>"
        if "<body>" in self._html and "</body>" in self._html:
            body_inner = self._html.split("<body>", 1)[1].split("</body>", 1)[0]
        self.web.stdHtml(body_inner, head=style_only, default_css=False, context=self)

    def _on_load_finished(self, ok: bool) -> None:
        if ok and not self._cleaned:
            opts = {"isDark": is_dark_mode(self)}
            if self._initial_draft:
                opts["draft"] = self._initial_draft
            opts_json = json.dumps(opts).replace("</", "<\\/")

            def _push_init() -> None:
                self.web.eval(f"if (window.__ankisealStudioInit) window.__ankisealStudioInit({opts_json});")
                if not self._initial_draft and self._initial_image_path and Path(self._initial_image_path).exists():
                    try:
                        img_bytes = Path(self._initial_image_path).read_bytes()
                        ext = Path(self._initial_image_path).suffix.lower()
                        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
                        durl = f"data:{mime};base64," + base64.b64encode(img_bytes).decode("ascii")
                        durl_json = json.dumps(durl).replace("</", "<\\/")
                        self.web.eval(f"if (window.__ankisealImportImage) window.__ankisealImportImage({durl_json}, 'Loaded current seal');")
                    except OSError:
                        pass

            QTimer.singleShot(30, _push_init)

    def _on_bridge_cmd(self, cmd: str) -> Any:
        if not cmd.startswith("studio:"):
            return False
        rest = cmd[len("studio:") :]
        if ":" in rest:
            action, raw_payload = rest.split(":", 1)
            try:
                payload = json.loads(raw_payload)
            except json.JSONDecodeError:
                payload = {}
        else:
            action, payload = rest, {}

        if action == "draw_on_phone":
            bg_c = str(payload.get("bgColor", "#f8f4ec"))
            cw = int(payload.get("width", 800) or 800)
            ch = int(payload.get("height", 800) or 800)
            self.web.eval("if (window.__ankisealPhoneSessionStart) window.__ankisealPhoneSessionStart();")

            def _apply_phone(data_url: str) -> None:
                if self._cleaned:
                    return
                arg = json.dumps(data_url).replace("</", "<\\/")
                self.web.eval(
                    f"if (window.__ankisealPhoneSessionApply) window.__ankisealPhoneSessionApply({arg});"
                )

            dlg = PhoneDrawDialog(self, bg_color=bg_c, width=cw, height=ch, on_drawing=_apply_phone)
            dlg.exec()
            if not self._cleaned:
                self.web.eval("if (window.__ankisealPhoneSessionEnd) window.__ankisealPhoneSessionEnd();")
            return True

        if action == "import_image":
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Import Image onto Canvas",
                "",
                "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
            )
            if path:
                try:
                    raw, mime, _, _ = _encode_qimage(path, max_dim=1200, jpeg_quality=88)
                    data_url = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
                    arg = json.dumps(data_url).replace("</", "<\\/")
                    self.web.eval(
                        f'if (window.__ankisealImportImage) window.__ankisealImportImage({arg}, "Imported image");'
                    )
                except Exception as exc:
                    showWarning(f"Could not import image:\n{exc}")
            return True

        if action == "paste_clipboard":
            cb = QApplication.clipboard()
            img = cb.image()
            if img.isNull():
                tooltip("No image on clipboard.")
                return True
            if img.width() > 1200 or img.height() > 1200:
                img = img.scaled(1200, 1200, _KEEP_ASPECT, _SMOOTH_TRANSFORM)
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(_WRITE_ONLY)
            ok = img.save(buf, "PNG")
            buf.close()
            if ok:
                data_url = "data:image/png;base64," + base64.b64encode(bytes(ba.data())).decode("ascii")
                arg = json.dumps(data_url).replace("</", "<\\/")
                self.web.eval(
                    f'if (window.__ankisealImportImage) window.__ankisealImportImage({arg}, "Pasted from clipboard");'
                )
            return True

        if action == "copy_clipboard":
            raw = _decode_png_data_url(str(payload.get("dataUrl", "")))
            if raw:
                img = QImage.fromData(raw, "PNG")
                if not img.isNull():
                    QApplication.clipboard().setImage(img)
                    tooltip("Copied to clipboard.")
            return True

        if action == "save_draft":
            layer_bytes = _decode_png_data_url(str(payload.get("layerUrl", "")))
            thumb_bytes = _decode_png_data_url(str(payload.get("thumbUrl", "")))
            if not layer_bytes or not thumb_bytes:
                showWarning("Could not save draft.")
                return True
            entry = save_draft(
                layer_png_bytes=layer_bytes,
                thumb_png_bytes=thumb_bytes,
                bg_color=str(payload.get("bgColor", "#f8f4ec")),
                width=int(payload.get("width", 800)),
                height=int(payload.get("height", 800)),
                text_boxes=list(payload.get("textBoxes", [])),
                title=str(payload.get("title", "Untitled Seal")),
                draft_id=payload.get("id") or None,
            )
            arg = json.dumps(entry).replace("</", "<\\/")
            self.web.eval(f"if (window.__ankisealDraftSaved) window.__ankisealDraftSaved({arg});")
            return True

        if action == "open_drafts":
            _open_nonmodal(
                "_ankiseal_drafts",
                lambda: DraftsGalleryDialog(mw, on_use_image=self._on_use_image),
            )
            return True

        if action == "save_png":
            raw = _decode_png_data_url(str(payload.get("dataUrl", "")))
            if raw:
                path, _ = QFileDialog.getSaveFileName(
                    self,
                    "Save Artwork PNG",
                    "ankiseal-artwork.png",
                    "PNG Images (*.png)",
                )
                if path:
                    Path(path).write_bytes(raw)
                    tooltip("Saved artwork PNG.")
            return True

        if action == "use_in_challenge":
            raw = _decode_png_data_url(str(payload.get("dataUrl", "")))
            if not raw:
                return True
            fd = tempfile.NamedTemporaryFile(prefix="ankiseal-art-", suffix=".png", delete=False)
            try:
                fd.write(raw)
                fd.close()
                png_path = fd.name
            except Exception as exc:
                showWarning(f"Could not prepare artwork:\n{exc}")
                return True

            if self._on_use_image:
                self._on_use_image(png_path)
                self.close()
            else:
                self.close()
                _open_nonmodal(
                    "_ankiseal_create",
                    lambda: CreateChallengeDialog(mw, initial_image_path=png_path),
                )
            return True

        return False


class DraftsGalleryDialog(QDialog):
    """Separate personal gallery of saved artworks created in Create a Seal."""

    def __init__(self, parent=None, on_use_image=None) -> None:
        super().__init__(parent or mw)
        self._on_use_image = on_use_image
        self.setWindowTitle("My Seal Drafts — AnkiSeal")
        self.resize(860, 580)
        self.setMinimumSize(600, 420)
        self.setAttribute(_WA_DELETE, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.web = AnkiWebView(self)
        self.web.setSizePolicy(_EXPANDING, _EXPANDING)
        self.web.setMinimumSize(600, 420)
        try:
            self.web.page().setBackgroundColor(
                QColor("#0f172a" if is_dark_mode(parent or mw) else "#f1f5f9")
            )
        except Exception:
            pass
        self.web.set_bridge_command(self._on_bridge_cmd, self)
        self.web.loadFinished.connect(self._on_load_finished)
        layout.addWidget(self.web)

        html_path = Path(__file__).resolve().parent / "web" / "drafts_gallery.html"
        self._html = html_path.read_text(encoding="utf-8")
        self._cleaned = False

        QTimer.singleShot(0, self._load)

    def closeEvent(self, event) -> None:
        if not self._cleaned:
            self._cleaned = True
            try:
                self.web.cleanup()
            except Exception:
                pass
        super().closeEvent(event)

    def _load(self) -> None:
        if self._cleaned:
            return
        style_only = ""
        body_inner = self._html
        if "<style>" in self._html and "</style>" in self._html:
            style_only = "<style>" + self._html.split("<style>", 1)[1].split("</style>", 1)[0] + "</style>"
        if "<body>" in self._html and "</body>" in self._html:
            body_inner = self._html.split("<body>", 1)[1].split("</body>", 1)[0]
        self.web.stdHtml(body_inner, head=style_only, default_css=False, context=self)

    def _on_load_finished(self, ok: bool) -> None:
        if ok and not self._cleaned:
            QTimer.singleShot(25, self._push_drafts)

    def _push_drafts(self) -> None:
        if self._cleaned:
            return
        payload = json.dumps({"isDark": is_dark_mode(self), "drafts": list_drafts()}).replace("</", "<\\/")
        self.web.eval(f"if (window.__ankisealDraftsLoad) window.__ankisealDraftsLoad({payload});")

    def _on_bridge_cmd(self, cmd: str) -> Any:
        if not cmd.startswith("drafts:"):
            return False
        rest = cmd[len("drafts:") :]
        if ":" in rest:
            action, raw_payload = rest.split(":", 1)
            try:
                payload = json.loads(raw_payload)
            except json.JSONDecodeError:
                payload = {}
        else:
            action, payload = rest, {}

        if action == "new":
            _open_nonmodal("_ankiseal_studio", lambda: ArtStudioDialog(mw, on_use_image=self._on_use_image))
            return True

        if action == "open":
            did = str(payload.get("id", ""))
            draft = load_draft(did)
            if not draft:
                showWarning("Could not load that draft.")
                return True
            existing = getattr(mw, "_ankiseal_studio", None)
            if existing is not None:
                try:
                    existing.close()
                except Exception:
                    pass
                setattr(mw, "_ankiseal_studio", None)
            _open_nonmodal(
                "_ankiseal_studio",
                lambda: ArtStudioDialog(mw, on_use_image=self._on_use_image, initial_draft=draft),
            )
            return True

        if action == "use":
            did = str(payload.get("id", ""))
            thumb_path = Path(__file__).resolve().parent / "user_files" / "drafts" / f"{did}_thumb.png"
            if not thumb_path.exists():
                showWarning("Draft preview missing — open it in Create a Seal and click Use in Challenge.")
                return True
            if self._on_use_image:
                self._on_use_image(str(thumb_path))
                self.close()
            else:
                self.close()
                _open_nonmodal(
                    "_ankiseal_create",
                    lambda: CreateChallengeDialog(mw, initial_image_path=str(thumb_path)),
                )
            return True

        if action == "delete":
            did = str(payload.get("id", ""))
            if did:
                ans = QMessageBox.question(self, "Delete Draft", "Delete this saved draft?")
                if ans == _YES_BTN:
                    delete_draft(did)
                    self._push_drafts()
            return True

        return False

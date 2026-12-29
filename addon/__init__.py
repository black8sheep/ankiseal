"""AnkiSeal — Mystery Deck Challenges for Anki.

Non-distracting visual art challenges shared via unreadable .ankiseal files.
Zero modifications to the review screen: progress is read cleanly from revlog.
"""

from __future__ import annotations

from aqt import mw, qconnect
from aqt.qt import QAction, QApplication, QMenu, Qt
from aqt.utils import openLink, tooltip

BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/sleepblacksheep"

from . import deck_widget
from .dialogs import (
    ArtStudioDialog,
    CreateChallengeDialog,
    DraftsGalleryDialog,
    GalleryDialog,
    SettingsDialog,
    check_clipboard_for_share_link,
    import_challenge_dialog,
    import_challenge_from_link_dialog,
    pick_custom_bg_dialog,
    pick_decks_for_challenge,
    reset_active_challenge_dialog,
    reset_challenge_with_confirm,
)

_ADDON_PACKAGE = mw.addonManager.addonFromModule(__name__)
mw.addonManager.setWebExports(__name__, r"web/.*")


def _open_studio() -> None:
    existing = getattr(mw, "_ankiseal_studio", None)
    if existing is not None:
        try:
            existing.raise_()
            existing.activateWindow()
            return
        except RuntimeError:
            pass
    dlg = ArtStudioDialog(mw)
    mw._ankiseal_studio = dlg
    dlg.destroyed.connect(lambda _obj=None: setattr(mw, "_ankiseal_studio", None))
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


def _open_drafts() -> None:
    existing = getattr(mw, "_ankiseal_drafts", None)
    if existing is not None:
        try:
            existing.raise_()
            existing.activateWindow()
            existing._push_drafts()
            return
        except RuntimeError:
            pass
    dlg = DraftsGalleryDialog(mw)
    mw._ankiseal_drafts = dlg
    dlg.destroyed.connect(lambda _obj=None: setattr(mw, "_ankiseal_drafts", None))
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


def _open_create() -> None:
    existing = getattr(mw, "_ankiseal_create", None)
    if existing is not None:
        try:
            existing.raise_()
            existing.activateWindow()
            return
        except RuntimeError:
            pass
    dlg = CreateChallengeDialog(mw)
    mw._ankiseal_create = dlg
    dlg.destroyed.connect(lambda _obj=None: setattr(mw, "_ankiseal_create", None))
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


def _open_gallery() -> None:
    existing = getattr(mw, "_ankiseal_gallery", None)
    if existing is not None:
        try:
            existing.raise_()
            existing.activateWindow()
            existing._push_data()
            return
        except RuntimeError:
            pass

    dlg = GalleryDialog(mw)
    mw._ankiseal_gallery = dlg
    dlg.destroyed.connect(lambda _obj=None: setattr(mw, "_ankiseal_gallery", None))
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


def _open_settings() -> None:
    dlg = SettingsDialog(_ADDON_PACKAGE, mw)
    dlg.exec()


def _toggle_deck_browser() -> None:
    cfg = mw.addonManager.getConfig(__name__) or {}
    current = bool(cfg.get("show_on_deck_browser", True))
    cfg["show_on_deck_browser"] = not current
    mw.addonManager.writeConfig(__name__, cfg)
    if mw.state == "deckBrowser":
        mw.deckBrowser.refresh()
    tooltip("AnkiSeal shown on Deck Browser." if not current else "AnkiSeal hidden on Deck Browser.")


def _setup_menu() -> None:
    menu = QMenu("AnkiSeal", mw)

    act_gallery = QAction("Open Gallery…", mw)
    qconnect(act_gallery.triggered, _open_gallery)
    menu.addAction(act_gallery)

    act_create = QAction("Create Challenge…", mw)
    qconnect(act_create.triggered, _open_create)
    menu.addAction(act_create)

    act_import_link = QAction("Import from Link…", mw)
    qconnect(act_import_link.triggered, import_challenge_from_link_dialog)
    menu.addAction(act_import_link)

    menu.addSeparator()

    act_settings = QAction("Settings…", mw)
    qconnect(act_settings.triggered, _open_settings)
    menu.addAction(act_settings)

    menu.addSeparator()

    act_coffee = QAction("Buy Me a Coffee…", mw)
    act_coffee.setToolTip("Support the developer (opens buymeacoffee.com/sleepblacksheep)")
    qconnect(act_coffee.triggered, lambda: openLink(BUY_ME_A_COFFEE_URL))
    menu.addAction(act_coffee)

    mw.form.menuTools.addMenu(menu)


def _toggle_gallery_wall() -> None:
    cfg = mw.addonManager.getConfig(__name__) or {}
    current = bool(cfg.get("show_gallery_on_deck_browser", True))
    cfg["show_gallery_on_deck_browser"] = not current
    mw.addonManager.writeConfig(__name__, cfg)
    if mw.state == "deckBrowser":
        mw.deckBrowser.refresh()
    tooltip("Gallery Wall shown." if not current else "Gallery Wall hidden.")


deck_widget.configure(
    _ADDON_PACKAGE,
    on_open_gallery=_open_gallery,
    on_create=_open_create,
    on_import=import_challenge_dialog,
    on_reset=lambda cid: reset_challenge_with_confirm(cid, mw),
    on_pick_bg=lambda: pick_custom_bg_dialog(mw),
    on_pick_decks=lambda cid: pick_decks_for_challenge(cid, mw),
)
deck_widget.register_hooks()
_setup_menu()

# One-click clipboard link prompt when switching back to Anki
_app = QApplication.instance()
if _app is not None and hasattr(_app, "applicationStateChanged"):
    _active_state = getattr(Qt, "ApplicationState", Qt).ApplicationActive

    def _on_app_state(state) -> None:
        if state == _active_state:
            check_clipboard_for_share_link()

    _app.applicationStateChanged.connect(_on_app_state)

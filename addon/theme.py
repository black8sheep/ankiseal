"""Modern light/dark theme tokens and QSS matching UHub and Anki's active theme."""

from __future__ import annotations

from dataclasses import dataclass

from aqt.qt import QPalette, QWidget


@dataclass(frozen=True)
class PaletteTokens:
    is_dark: bool
    surface: str
    surface_elevated: str
    surface_subtle: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    hover_bg: str


def is_dark_mode(widget: QWidget | None = None) -> bool:
    """Detect whether Anki is currently running in Night Mode."""
    try:
        from aqt.theme import theme_manager

        return bool(theme_manager.night_mode)
    except Exception:
        pass
    if widget is not None:
        color = widget.palette().color(QPalette.ColorRole.Window)
        return color.lightness() < 128
    return False


def get_tokens(widget: QWidget | None = None) -> PaletteTokens:
    if is_dark_mode(widget):
        return PaletteTokens(
            is_dark=True,
            surface="#0f172a",
            surface_elevated="#1e293b",
            surface_subtle="rgba(148, 163, 184, 0.10)",
            border="rgba(148, 163, 184, 0.18)",
            border_strong="rgba(148, 163, 184, 0.30)",
            text="#f1f5f9",
            text_muted="#94a3b8",
            accent="#38bdf8",
            accent_hover="#7dd3fc",
            accent_soft="rgba(56, 189, 248, 0.16)",
            accent_text="#0c4a6e",
            hover_bg="rgba(148, 163, 184, 0.16)",
        )
    return PaletteTokens(
        is_dark=False,
        surface="#f8fafc",
        surface_elevated="#ffffff",
        surface_subtle="rgba(15, 23, 42, 0.04)",
        border="rgba(15, 23, 42, 0.10)",
        border_strong="rgba(15, 23, 42, 0.18)",
        text="#0f172a",
        text_muted="#64748b",
        accent="#0284c7",
        accent_hover="#0369a1",
        accent_soft="rgba(2, 132, 199, 0.10)",
        accent_text="#ffffff",
        hover_bg="rgba(15, 23, 42, 0.07)",
    )


def build_dialog_qss(t: PaletteTokens) -> str:
    """Cohesive modern card-based dialog stylesheet mirroring UHub."""
    return f"""
    QDialog#ankiseal_dialog {{
      background: {t.surface};
      color: {t.text};
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    }}

    QFrame.ankiseal_card {{
      background: {t.surface_elevated};
      border: 1px solid {t.border};
      border-radius: 12px;
    }}

    QLabel.ankiseal_title {{
      color: {t.text};
      font-size: 16px;
      font-weight: 700;
    }}
    QLabel.ankiseal_section_title {{
      color: {t.text};
      font-size: 12.5px;
      font-weight: 700;
    }}
    QLabel.ankiseal_helper {{
      color: {t.text_muted};
      font-size: 11px;
    }}
    QLabel.ankiseal_field_label {{
      color: {t.text};
      font-size: 12px;
      font-weight: 500;
    }}
    QLabel.ankiseal_badge {{
      color: {t.text_muted};
      font-size: 11.5px;
      background: {t.surface_subtle};
      border: 1px solid {t.border};
      border-radius: 7px;
      padding: 5px 9px;
    }}

    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
      background: {t.surface_subtle};
      color: {t.text};
      border: 1px solid {t.border};
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 12px;
      min-height: 22px;
    }}
    QComboBox {{
      padding: 5px 28px 5px 10px;
      min-height: 28px;
    }}
    QComboBox::drop-down {{
      width: 24px;
      border: none;
      background: transparent;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
      background: {t.surface_elevated};
      border: 1.5px solid {t.accent};
    }}
    QComboBox QAbstractItemView {{
      background: {t.surface_elevated};
      color: {t.text};
      border: 1px solid {t.border_strong};
      selection-background-color: {t.accent_soft};
      selection-color: {t.accent};
      outline: none;
      padding: 4px;
    }}
    QComboBox QAbstractItemView::item {{
      min-height: 26px;
      padding: 4px 10px;
    }}

    QTabWidget#ankiseal_tabs::pane {{
      border: none;
      background: transparent;
      padding-top: 10px;
    }}
    QTabWidget#ankiseal_tabs::tab-bar {{
      alignment: center;
    }}
    QTabWidget#ankiseal_tabs > QTabBar {{
      background: {t.surface_subtle};
      border: 1px solid {t.border};
      border-radius: 10px;
      padding: 3px;
    }}
    QTabWidget#ankiseal_tabs > QTabBar::tab {{
      background: transparent;
      color: {t.text_muted};
      border: 1px solid transparent;
      border-radius: 7px;
      padding: 7px 16px;
      font-size: 12px;
      font-weight: 600;
      margin: 0px 2px;
      min-width: 84px;
    }}
    QTabWidget#ankiseal_tabs > QTabBar::tab:hover {{
      color: {t.text};
      background: {t.hover_bg};
    }}
    QTabWidget#ankiseal_tabs > QTabBar::tab:selected {{
      background: {t.surface_elevated};
      color: {t.accent};
      border: 1px solid {t.border_strong};
    }}

    QCheckBox {{
      color: {t.text};
      font-size: 12px;
      spacing: 7px;
    }}

    QPushButton {{
      background: {t.surface_subtle};
      color: {t.text};
      border: 1px solid {t.border};
      border-radius: 8px;
      padding: 6px 13px;
      font-size: 12px;
      font-weight: 600;
    }}
    QPushButton:hover {{
      background: {t.hover_bg};
      border-color: {t.border_strong};
    }}

    QPushButton#ankiseal_primary_btn {{
      background: {t.accent};
      color: {t.accent_text};
      border: 1px solid {t.accent};
    }}
    QPushButton#ankiseal_primary_btn:hover {{
      background: {t.accent_hover};
      border-color: {t.accent_hover};
    }}

    QPushButton#ankiseal_seal_btn {{
      background: {"#f59e0b" if t.is_dark else "#d97706"};
      color: {"#1c1917" if t.is_dark else "#ffffff"};
      border: 1px solid {"#fbbf24" if t.is_dark else "#b45309"};
      font-size: 12.5px;
      font-weight: 700;
      padding: 7px 14px;
      border-radius: 9px;
    }}
    QPushButton#ankiseal_seal_btn:hover {{
      background: {"#fbbf24" if t.is_dark else "#b45309"};
      border-color: {"#fde68a" if t.is_dark else "#92400e"};
    }}
    """

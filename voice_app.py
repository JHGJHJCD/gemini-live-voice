#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
voice_app.py
------------
אפליקציית מצב קול - שיחה קולית רציפה עם Gemini בעברית.

תכונות:
  - שיחה קולית טבעית (דיבור + תשובה קולית, אפשר להפריע).
  - הנחיית מערכת מותאמת עם תבניות מוכנות לעריכה.
  - שיתוף מסך / חלון או מצלמה - Gemini רואה ומגיב.
  - תצוגה מקדימה של מה ש-Gemini רואה.
  - השתקת מיקרופון, בחירת קול והתקנים, ערכות צבעים.
  - קיצור מקלדת: רווח להתחלה/עצירה.

עיצוב מודרני מבוסס Material Design (qt-material) במצב כהה.

הרצה:
    $env:GEMINI_API_KEY = "..."
    python voice_app.py
"""

import os
import sys
import threading
import webbrowser


def app_dir() -> str:
    """
    תיקיית הבסיס של האפליקציה. ב-exe קפוא (PyInstaller) זו התיקייה של ה-exe,
    לא תיקיית החילוץ הזמנית — כדי ש-api_key.txt/settings.json יימצאו ליד ה-exe.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

from PyQt6.QtCore import Qt, pyqtSignal, QObject, QTimer
from PyQt6.QtGui import QFont, QPixmap, QShortcut, QKeySequence
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTextEdit, QPlainTextEdit, QMessageBox, QDialog,
    QComboBox, QFormLayout, QDialogButtonBox, QFrame,
)

from qt_material import apply_stylesheet

from voice_engine import VoiceEngine
from media import ScreenCapturer, CameraCapturer
import config
import updater


# ---------------------------------------------------------------------- #
# פלטת צבעים - הרקעים קבועים (כהים), צבע ההדגשה משתנה לפי הערכה הנבחרת
# ---------------------------------------------------------------------- #
def _darken(hex_color: str, factor: float = 0.72) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"#{int(r*factor):02x}{int(g*factor):02x}{int(b*factor):02x}"


class Palette:
    BG = "#0f1416"
    CARD = "#1a2327"
    CARD_BORDER = "#2a3940"
    TEXT = "#e8eef0"
    TEXT_MUTED = "#7a8a90"
    SUCCESS = "#66bb6a"
    DANGER = "#ef5350"
    WARNING = "#ffa726"
    # נקבעים לפי הערכה ב-apply_accent():
    ACCENT = "#26c6da"
    ACCENT_DARK = "#0095a8"
    USER = "#4dd0e1"
    BOT = "#80cbc4"

    @classmethod
    def apply_accent(cls, accent: str):
        cls.ACCENT = accent
        cls.ACCENT_DARK = _darken(accent)
        cls.USER = accent
        # צבע קבוע ונבדל ל-Gemini כדי שלא יתנגש בצבע ההדגשה
        cls.BOT = "#9fb4bd"


# ---------------------------------------------------------------------- #
# גשר signals - מעביר callbacks מ-thread המנוע ל-thread של ה-GUI
# ---------------------------------------------------------------------- #
class EngineSignals(QObject):
    status = pyqtSignal(str)
    user_text = pyqtSignal(str)
    bot_text = pyqtSignal(str)
    error = pyqtSignal(str)


# גשר signals לעדכון תוכנה - מ-thread הרשת ל-GUI
class UpdateSignals(QObject):
    found = pyqtSignal(dict)     # נמצאה גרסה חדשה
    uptodate = pyqtSignal()      # האפליקציה מעודכנת
    failed = pyqtSignal(str)     # שגיאה
    progress = pyqtSignal(str)   # סטטוס התקנה
    installed = pyqtSignal(str)  # הותקן (arg = נתיב גיבוי)


STATUS_DISPLAY = {
    "connecting": ("מתחבר…",            Palette.WARNING),
    "listening":  ("מאזין — דבר עכשיו", Palette.SUCCESS),
    "speaking":   ("Gemini מדבר…",      Palette.ACCENT),
    "stopped":    ("השיחה הסתיימה",     Palette.TEXT_MUTED),
    "idle":       ("מוכן להתחיל",       Palette.TEXT_MUTED),
}


# ====================================================================== #
# דיאלוג הנחיית מערכת - תבניות מוכנות + עריכה
# ====================================================================== #
class InstructionDialog(QDialog):
    def __init__(self, settings: config.Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("הנחיית מערכת")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumSize(520, 460)
        self.setStyleSheet(f"QDialog {{ background: {Palette.BG}; }}")
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        heading = QLabel("הנחיית מערכת")
        heading.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
        heading.setStyleSheet(f"color: {Palette.TEXT};")
        layout.addWidget(heading)

        desc = QLabel("בחר תבנית מוכנה, וערוך אותה כרצונך. כך Gemini ידע "
                      "איזה תפקיד למלא ובאיזה סגנון לדבר.")
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color: {Palette.TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(desc)

        # בורר תבניות
        self.persona_combo = QComboBox()
        self.persona_combo.setStyleSheet(self._combo_style())
        self.persona_combo.addItem("— בחר תבנית —", None)
        for p in config.PERSONAS:
            self.persona_combo.addItem(p.name, p.instruction)
        self.persona_combo.currentIndexChanged.connect(self._on_persona)
        layout.addWidget(self.persona_combo)

        # עורך הטקסט
        self.editor = QPlainTextEdit()
        self.editor.setPlainText(self.settings.system_instruction)
        self.editor.setStyleSheet(f"""
            QPlainTextEdit {{
                background: {Palette.CARD}; color: {Palette.TEXT};
                border: 1px solid {Palette.CARD_BORDER}; border-radius: 10px;
                padding: 12px; font-size: 13px;
            }}
        """)
        layout.addWidget(self.editor, stretch=1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setText("שמור")
        save.setStyleSheet(
            f"background: {Palette.ACCENT}; color: #00282e; font-weight: bold; "
            f"padding: 8px 22px; border-radius: 8px;"
        )
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setText("ביטול")
        cancel.setStyleSheet(f"color: {Palette.TEXT}; padding: 8px 18px;")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _combo_style(self):
        return f"""
            QComboBox {{
                background: {Palette.CARD}; color: {Palette.TEXT};
                border: 1px solid {Palette.CARD_BORDER}; border-radius: 8px;
                padding: 8px 12px; min-height: 22px;
            }}
            QComboBox:hover {{ border-color: {Palette.ACCENT}; }}
            QComboBox QAbstractItemView {{
                background: {Palette.CARD}; color: {Palette.TEXT};
                selection-background-color: {Palette.ACCENT_DARK};
            }}
        """

    def _on_persona(self, idx: int):
        instruction = self.persona_combo.currentData()
        if instruction:
            self.editor.setPlainText(instruction)

    def _save(self):
        text = self.editor.toPlainText().strip()
        if text:
            self.settings.system_instruction = text
            self.settings.save()
        self.accept()


# ====================================================================== #
# דיאלוג הגדרות - קול, התקנים, ערכת צבעים
# ====================================================================== #
class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("הגדרות")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(460)
        self.setStyleSheet(f"QDialog {{ background: {Palette.BG}; }}")
        self._build_ui()

    def _combo_style(self):
        return f"""
            QComboBox {{
                background: {Palette.CARD}; color: {Palette.TEXT};
                border: 1px solid {Palette.CARD_BORDER}; border-radius: 8px;
                padding: 8px 12px; min-height: 22px;
            }}
            QComboBox:hover {{ border-color: {Palette.ACCENT}; }}
            QComboBox QAbstractItemView {{
                background: {Palette.CARD}; color: {Palette.TEXT};
                selection-background-color: {Palette.ACCENT_DARK};
            }}
        """

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(18)

        heading = QLabel("הגדרות")
        heading.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
        heading.setStyleSheet(f"color: {Palette.TEXT};")
        layout.addWidget(heading)

        form = QFormLayout()
        form.setSpacing(14)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        label_style = f"color: {Palette.TEXT}; font-size: 13px;"

        def add_row(text, combo):
            combo.setStyleSheet(self._combo_style())
            lbl = QLabel(text)
            lbl.setStyleSheet(label_style)
            form.addRow(lbl, combo)

        # קול
        self.voice_combo = QComboBox()
        for v in config.VOICES:
            icon = "♀" if v.gender == "f" else "♂"
            self.voice_combo.addItem(f"{icon}  {v.hebrew_name} — {v.description}",
                                     v.api_name)
        i = self.voice_combo.findData(self.settings.voice_api)
        if i >= 0:
            self.voice_combo.setCurrentIndex(i)
        add_row("הקול של Gemini:", self.voice_combo)

        # מיקרופון
        self.input_combo = QComboBox()
        for dev in config.list_input_devices():
            self.input_combo.addItem(f"🎤  {dev.name}", dev.index)
        i = self.input_combo.findData(self.settings.input_device)
        if i >= 0:
            self.input_combo.setCurrentIndex(i)
        add_row("מיקרופון:", self.input_combo)

        # רמקול/אוזניות
        self.output_combo = QComboBox()
        for dev in config.list_output_devices():
            self.output_combo.addItem(f"🔊  {dev.name}", dev.index)
        i = self.output_combo.findData(self.settings.output_device)
        if i >= 0:
            self.output_combo.setCurrentIndex(i)
        add_row("רמקול / אוזניות:", self.output_combo)

        # ערכת צבעים
        self.theme_combo = QComboBox()
        for t in config.THEMES:
            self.theme_combo.addItem(f"🎨  {t.hebrew_name}", t.xml)
        i = self.theme_combo.findData(self.settings.theme)
        if i >= 0:
            self.theme_combo.setCurrentIndex(i)
        add_row("ערכת צבעים:", self.theme_combo)

        layout.addLayout(form)

        note = QLabel("הקול וההתקנים יחולו בשיחה הבאה. "
                      "שינוי ערכת צבעים יחול בהפעלה הבאה.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {Palette.TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setText("שמור")
        save.setStyleSheet(
            f"background: {Palette.ACCENT}; color: #00282e; font-weight: bold; "
            f"padding: 8px 22px; border-radius: 8px;"
        )
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setText("ביטול")
        cancel.setStyleSheet(f"color: {Palette.TEXT}; padding: 8px 18px;")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self):
        self.settings.voice_api = self.voice_combo.currentData()
        self.settings.input_device = self.input_combo.currentData()
        self.settings.output_device = self.output_combo.currentData()
        self.settings.theme = self.theme_combo.currentData()
        self.settings.save()
        self.accept()


# ====================================================================== #
# החלון הראשי
# ====================================================================== #
class VoiceApp(QMainWindow):
    def __init__(self, api_key: str):
        super().__init__()
        self.api_key = api_key
        self.engine: VoiceEngine | None = None
        self.settings = config.Settings.load()

        # מצב וידאו
        self.capturer = None              # ScreenCapturer / CameraCapturer / None
        self.video_mode: str | None = None  # "screen" / "camera" / None
        self.video_timer = QTimer(self)
        self.video_timer.setInterval(1000)  # פריים לשנייה
        self.video_timer.timeout.connect(self._tick_video)

        # גשר signals
        self.signals = EngineSignals()
        self.signals.status.connect(self._on_status)
        self.signals.user_text.connect(self._on_user_text)
        self.signals.bot_text.connect(self._on_bot_text)
        self.signals.error.connect(self._on_error)

        # גשר signals לעדכון תוכנה
        self.update_signals = UpdateSignals()
        self.update_signals.found.connect(self._on_update_found)
        self.update_signals.uptodate.connect(self._on_update_uptodate)
        self.update_signals.failed.connect(self._on_update_failed)
        self.update_signals.progress.connect(self._on_update_progress)
        self.update_signals.installed.connect(self._on_update_installed)
        self._update_busy = False
        self._update_silent = False

        self._turns: list[list[str]] = []

        self.setWindowTitle("שיחה קולית עם Gemini")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(620, 860)
        self.setStyleSheet(f"QMainWindow {{ background: {Palette.BG}; }}")
        self._build_ui()

        # קיצור מקלדת: רווח להתחלה/עצירה
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        shortcut.activated.connect(self.toggle_conversation)

        # בדיקת עדכון אוטומטית בהפעלה (שקטה — מציעה רק אם יש גרסה חדשה)
        QTimer.singleShot(1500, lambda: self.check_updates(silent=True))

    # ------------------------------------------------------------------ #
    # בניית הממשק
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        central = QWidget()
        central.setStyleSheet(f"background: {Palette.BG};")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(26, 22, 26, 24)
        root.setSpacing(16)

        # ====== שורת כותרת ======
        title_row = QHBoxLayout()
        self.settings_btn = self._icon_button("⚙", "הגדרות — קול, התקנים, צבעים")
        self.settings_btn.clicked.connect(self.open_settings)
        self.persona_btn = self._icon_button("👤", "הנחיית מערכת — אישיות ותפקיד")
        self.persona_btn.clicked.connect(self.open_instruction)
        self.update_btn = self._icon_button("🔄", "בדיקת עדכון תוכנה")
        self.update_btn.clicked.connect(self.check_updates)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("שיחה קולית")
        title.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {Palette.TEXT};")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel(f"מבוסס Gemini · עברית · גרסה {config.APP_VERSION}")
        subtitle.setFont(QFont("Segoe UI", 10))
        subtitle.setStyleSheet(f"color: {Palette.ACCENT};")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)

        left_btns = QHBoxLayout()
        left_btns.setSpacing(8)
        left_btns.addWidget(self.settings_btn)
        left_btns.addWidget(self.persona_btn)
        left_btns.addWidget(self.update_btn)
        left_wrap = QWidget()
        left_wrap.setLayout(left_btns)

        title_row.addWidget(left_wrap)
        title_row.addLayout(title_box, stretch=1)
        spacer = QWidget()
        spacer.setFixedSize(154, 46)
        title_row.addWidget(spacer)
        root.addLayout(title_row)

        # ====== כרטיס סטטוס ======
        status_card = QFrame()
        status_card.setStyleSheet(f"""
            QFrame {{ background: {Palette.CARD};
                      border: 1px solid {Palette.CARD_BORDER};
                      border-radius: 14px; }}
        """)
        sl = QHBoxLayout(status_card)
        sl.setContentsMargins(18, 12, 18, 12)
        self.status_dot = QLabel("●")
        self.status_dot.setFont(QFont("Segoe UI", 14))
        self.status_dot.setStyleSheet(f"color: {Palette.TEXT_MUTED};")
        self.status_label = QLabel(STATUS_DISPLAY["idle"][0])
        self.status_label.setFont(QFont("Segoe UI", 14, QFont.Weight.Medium))
        self.status_label.setStyleSheet(f"color: {Palette.TEXT};")
        sl.addWidget(self.status_dot)
        sl.addWidget(self.status_label)
        sl.addStretch()
        root.addWidget(status_card)

        # ====== תצוגה מקדימה של הווידאו (מוסתרת עד הפעלה) ======
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedHeight(180)
        self.preview.setStyleSheet(f"""
            QLabel {{ background: #000; border: 1px solid {Palette.CARD_BORDER};
                      border-radius: 12px; color: {Palette.TEXT_MUTED}; }}
        """)
        self.preview.hide()
        root.addWidget(self.preview)

        # ====== תצוגת תמלול ======
        self.transcript = QTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setFont(QFont("Segoe UI", 13))
        self.transcript.setStyleSheet(f"""
            QTextEdit {{ background: {Palette.CARD}; color: {Palette.TEXT};
                         border: 1px solid {Palette.CARD_BORDER};
                         border-radius: 14px; padding: 16px; }}
            QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px; }}
            QScrollBar::handle:vertical {{ background: {Palette.CARD_BORDER};
                         border-radius: 5px; min-height: 30px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        """)
        self._show_placeholder()
        root.addWidget(self.transcript, stretch=1)

        # ====== בר מדיה (השתקה / מסך / מצלמה + בחירת מקור) ======
        media_bar = QHBoxLayout()
        media_bar.setSpacing(8)
        self.mute_btn = self._toggle_button("🎤  מיקרופון", "השתקת מיקרופון")
        self.mute_btn.clicked.connect(self._toggle_mute)
        self.screen_btn = self._toggle_button("🖥️  מסך", "שיתוף מסך עם Gemini")
        self.screen_btn.clicked.connect(lambda: self._toggle_video("screen"))
        self.cam_btn = self._toggle_button("📷  מצלמה", "שיתוף מצלמה עם Gemini")
        self.cam_btn.clicked.connect(lambda: self._toggle_video("camera"))
        media_bar.addWidget(self.mute_btn)
        media_bar.addWidget(self.screen_btn)
        media_bar.addWidget(self.cam_btn)
        root.addLayout(media_bar)

        # בורר מקור וידאו (מוסתר עד שמפעילים מסך/מצלמה)
        self.source_combo = QComboBox()
        self.source_combo.setStyleSheet(f"""
            QComboBox {{ background: {Palette.CARD}; color: {Palette.TEXT};
                         border: 1px solid {Palette.CARD_BORDER};
                         border-radius: 8px; padding: 7px 12px; }}
            QComboBox QAbstractItemView {{ background: {Palette.CARD};
                         color: {Palette.TEXT};
                         selection-background-color: {Palette.ACCENT_DARK}; }}
        """)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.source_combo.hide()
        root.addWidget(self.source_combo)

        # ====== הכפתור הראשי ======
        self.main_btn = QPushButton()
        self.main_btn.setFont(QFont("Segoe UI", 17, QFont.Weight.Bold))
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setMinimumHeight(62)
        # לא ממוקד - כדי שמקש רווח לא יפעיל אותו פעמיים (יש קיצור נפרד)
        self.main_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._style_start_button()
        self.main_btn.clicked.connect(self.toggle_conversation)
        root.addWidget(self.main_btn)

        hint = QLabel("מקש רווח להתחלה/עצירה · אפשר להפריע ל-Gemini באמצע")
        hint.setFont(QFont("Segoe UI", 10))
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet(f"color: {Palette.TEXT_MUTED};")
        root.addWidget(hint)

        self._update_media_enabled(False)

    # ------------------------------------------------------------------ #
    # עזרי בנייה
    # ------------------------------------------------------------------ #
    def _icon_button(self, text: str, tip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setFont(QFont("Segoe UI", 16))
        btn.setFixedSize(46, 46)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setStyleSheet(f"""
            QPushButton {{ background: {Palette.CARD}; color: {Palette.TEXT};
                           border: 1px solid {Palette.CARD_BORDER};
                           border-radius: 23px; }}
            QPushButton:hover {{ background: {Palette.CARD_BORDER};
                                 border-color: {Palette.ACCENT}; }}
        """)
        return btn

    def _toggle_button(self, text: str, tip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setFont(QFont("Segoe UI", 11, QFont.Weight.Medium))
        btn.setMinimumHeight(42)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setStyleSheet(f"""
            QPushButton {{ background: {Palette.CARD}; color: {Palette.TEXT};
                           border: 1px solid {Palette.CARD_BORDER};
                           border-radius: 10px; padding: 6px 10px; }}
            QPushButton:hover {{ border-color: {Palette.ACCENT}; }}
            QPushButton:checked {{ background: {Palette.ACCENT_DARK};
                                   border-color: {Palette.ACCENT}; color: #fff; }}
            QPushButton:disabled {{ color: {Palette.TEXT_MUTED}; }}
        """)
        return btn

    def _style_start_button(self):
        self.main_btn.setText("🎙  התחל שיחה")
        self.main_btn.setStyleSheet(f"""
            QPushButton {{ background: {Palette.ACCENT}; color: #00282e;
                           border: none; border-radius: 18px; }}
            QPushButton:hover {{ background: {_lighten(Palette.ACCENT)}; }}
            QPushButton:pressed {{ background: {Palette.ACCENT_DARK}; }}
        """)

    def _style_stop_button(self):
        self.main_btn.setText("⏹  סיים שיחה")
        self.main_btn.setStyleSheet(f"""
            QPushButton {{ background: {Palette.DANGER}; color: #fff;
                           border: none; border-radius: 18px; }}
            QPushButton:hover {{ background: #f4665f; }}
            QPushButton:pressed {{ background: #d33b38; }}
        """)

    # ------------------------------------------------------------------ #
    # דיאלוגים
    # ------------------------------------------------------------------ #
    def open_settings(self):
        if SettingsDialog(self.settings, self).exec():
            if self.engine and self.engine.is_running():
                v = config.get_voice_by_api(self.settings.voice_api)
                self.status_label.setText(f"הקול ישתנה ל{v.hebrew_name} בשיחה הבאה")

    def open_instruction(self):
        if InstructionDialog(self.settings, self).exec():
            if self.engine and self.engine.is_running():
                self.status_label.setText("ההנחיה החדשה תחול בשיחה הבאה")

    # ------------------------------------------------------------------ #
    # עדכון תוכנה מ-GitHub
    # ------------------------------------------------------------------ #
    def check_updates(self, silent: bool = False):
        """
        בודק ברקע אם יש גרסה חדשה ב-GitHub.
        silent=True (בדיקה אוטומטית בהפעלה): לא מציג הודעות אם מעודכן/נכשל,
        רק אם נמצאה גרסה חדשה. silent=False (לחיצה על הכפתור): מציג הכול.
        """
        if self._update_busy:
            return
        if silent and not (config.GITHUB_REPO or "").strip():
            return  # אין מאגר מוגדר — בבדיקה שקטה פשוט לא עושים כלום
        self._update_busy = True
        self._update_silent = silent
        self.update_btn.setEnabled(False)
        if not silent:
            self.status_label.setText("בודק עדכונים…")

        def work():
            try:
                info = updater.check_for_update()
                if info:
                    self.update_signals.found.emit(info)
                else:
                    self.update_signals.uptodate.emit()
            except updater.UpdateError as e:
                self.update_signals.failed.emit(str(e))
            except Exception as e:
                self.update_signals.failed.emit(f"שגיאה לא צפויה: {e}")

        threading.Thread(target=work, daemon=True).start()

    def _on_update_uptodate(self):
        self._update_busy = False
        self.update_btn.setEnabled(True)
        self.status_label.setText(f"התוכנה מעודכנת (גרסה {config.APP_VERSION})")
        if self._update_silent:
            return  # בדיקה אוטומטית — לא מטרידים כשהכול תקין
        QMessageBox.information(
            self, "עדכון תוכנה",
            f"אתה משתמש בגרסה האחרונה ({config.APP_VERSION}).",
        )

    def _on_update_failed(self, message: str):
        self._update_busy = False
        self.update_btn.setEnabled(True)
        if self._update_silent:
            return  # בדיקה אוטומטית שנכשלה (אין רשת וכד') — בשקט
        self.status_label.setText("בדיקת העדכון נכשלה")
        QMessageBox.warning(self, "עדכון תוכנה", message)

    def _on_update_found(self, info: dict):
        self._update_busy = False
        self.update_btn.setEnabled(True)
        notes = info.get("notes", "").strip()
        if len(notes) > 600:
            notes = notes[:600] + "…"
        body = (
            f"קיימת גרסה חדשה: {info['version']}\n"
            f"הגרסה שלך: {config.APP_VERSION}\n\n"
        )
        if notes:
            body += f"מה חדש:\n{notes}\n\n"
        body += "להוריד ולהתקין עכשיו? (הקבצים הקיימים יגובו)"

        # ב-exe קפוא אי אפשר להחליף קבצי .py — פותחים את דף ההורדה במקום
        frozen = getattr(sys, "frozen", False)
        if frozen:
            body += "\n\n(לחיצה על 'כן' תפתח את דף ההורדה בדפדפן)"

        answer = QMessageBox.question(
            self, "נמצא עדכון", body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            if frozen:
                url = info.get("url") or f"https://github.com/{config.GITHUB_REPO}/releases/latest"
                webbrowser.open(url)
            else:
                self._install_update(info)

    def _install_update(self, info: dict):
        self._update_busy = True
        self.update_btn.setEnabled(False)
        zipball = info.get("zipball_url", "")

        def work():
            try:
                backup = updater.download_and_install(
                    zipball, progress=self.update_signals.progress.emit
                )
                self.update_signals.installed.emit(backup)
            except updater.UpdateError as e:
                self.update_signals.failed.emit(str(e))
            except Exception as e:
                self.update_signals.failed.emit(f"שגיאה בהתקנה: {e}")

        threading.Thread(target=work, daemon=True).start()

    def _on_update_progress(self, message: str):
        self.status_label.setText(message)

    def _on_update_installed(self, backup_dir: str):
        self._update_busy = False
        self.update_btn.setEnabled(True)
        self.status_label.setText("העדכון הותקן — הפעל מחדש")
        QMessageBox.information(
            self, "העדכון הותקן",
            "העדכון הותקן בהצלחה.\n\n"
            "סגור את האפליקציה והפעל אותה מחדש כדי להשתמש בגרסה החדשה.\n\n"
            f"גיבוי של הקבצים הקודמים נשמר ב:\n{os.path.basename(backup_dir)}",
        )

    # ------------------------------------------------------------------ #
    # שליטה בשיחה
    # ------------------------------------------------------------------ #
    def toggle_conversation(self):
        if self.engine and self.engine.is_running():
            self._stop_conversation()
        else:
            self._start_conversation()

    def _start_conversation(self):
        self._turns = []
        self.transcript.clear()
        self.engine = VoiceEngine(
            api_key=self.api_key,
            voice_name=self.settings.voice_api,
            input_device=self.settings.input_device,
            output_device=self.settings.output_device,
            system_instruction=self.settings.system_instruction,
            on_status=self.signals.status.emit,
            on_user_text=self.signals.user_text.emit,
            on_bot_text=self.signals.bot_text.emit,
            on_error=self.signals.error.emit,
        )
        self.engine.start()
        self._style_stop_button()
        self._update_media_enabled(True)

    def _stop_conversation(self):
        self._stop_video()
        if self.mute_btn.isChecked():
            self.mute_btn.setChecked(False)
            self.mute_btn.setText("🎤  מיקרופון")
        if self.engine:
            self.engine.stop()
            self.engine = None
        self._style_start_button()
        self._update_media_enabled(False)
        self._set_status("stopped")

    def _update_media_enabled(self, enabled: bool):
        """מאפשר/חוסם את כפתורי המדיה לפי האם שיחה פעילה."""
        for btn in (self.mute_btn, self.screen_btn, self.cam_btn):
            btn.setEnabled(enabled)

    # ------------------------------------------------------------------ #
    # השתקה
    # ------------------------------------------------------------------ #
    def _toggle_mute(self):
        muted = self.mute_btn.isChecked()
        if self.engine:
            self.engine.set_muted(muted)
        self.mute_btn.setText("🔇  מושתק" if muted else "🎤  מיקרופון")

    # ------------------------------------------------------------------ #
    # וידאו (מסך / מצלמה)
    # ------------------------------------------------------------------ #
    def _toggle_video(self, mode: str):
        btn = self.screen_btn if mode == "screen" else self.cam_btn
        other = self.cam_btn if mode == "screen" else self.screen_btn

        if not btn.isChecked():
            # כובה
            self._stop_video()
            return

        # מצבים הדדיים - מכבים את השני
        if other.isChecked():
            other.setChecked(False)
        self._stop_video(keep_button=mode)

        # אכלוס בורר המקורות
        try:
            if mode == "screen":
                sources = ScreenCapturer.list_sources()
            else:
                sources = CameraCapturer.list_sources()
        except Exception as e:
            self._video_error(f"שגיאה בזיהוי מקורות: {e}", btn)
            return

        if not sources:
            self._video_error("לא נמצא מקור זמין", btn)
            return

        self.video_mode = mode
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        for s in sources:
            self.source_combo.addItem(s.name, s)
        self.source_combo.blockSignals(False)
        self.source_combo.show()

        self._start_capturer(sources[0])

    def _on_source_changed(self, idx: int):
        if idx < 0 or not self.video_mode:
            return
        source = self.source_combo.currentData()
        if source:
            self._start_capturer(source)

    def _start_capturer(self, source):
        """פותח לוכד למקור הנבחר ומתחיל את לולאת הפריימים."""
        # סוגרים לוכד קודם
        if self.capturer:
            self.capturer.close()
            self.capturer = None
        try:
            if source.kind == "camera":
                self.capturer = CameraCapturer(source)
            else:
                self.capturer = ScreenCapturer(source)
        except Exception as e:
            self._video_error(f"לא ניתן לפתוח מקור: {e}",
                              self.cam_btn if source.kind == "camera" else self.screen_btn)
            return
        self.preview.show()
        self.preview.setText("טוען תצוגה…")
        self.video_timer.start()

    def _tick_video(self):
        """נקרא כל שנייה: לוכד פריים, מציג תצוגה, ושולח ל-Gemini."""
        if not self.capturer:
            return
        try:
            qimg = self.capturer.grab_qimage()
            jpeg = self.capturer.grab_jpeg()
        except Exception:
            return
        if qimg:
            pix = QPixmap.fromImage(qimg).scaled(
                self.preview.width(), self.preview.height(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.preview.setPixmap(pix)
        if jpeg and self.engine:
            self.engine.set_video_frame(jpeg)

    def _stop_video(self, keep_button: str | None = None):
        """עוצר וידאו ומשחרר את הלוכד."""
        self.video_timer.stop()
        if self.capturer:
            self.capturer.close()
            self.capturer = None
        if self.engine:
            self.engine.set_video_frame(None)
        self.video_mode = None
        self.preview.clear()
        self.preview.hide()
        self.source_combo.hide()
        # מכבים את הכפתורים (אלא אם ביקשו להשאיר אחד דלוק תוך כדי מעבר)
        if keep_button != "screen" and self.screen_btn.isChecked():
            self.screen_btn.setChecked(False)
        if keep_button != "camera" and self.cam_btn.isChecked():
            self.cam_btn.setChecked(False)

    def _video_error(self, message: str, btn: QPushButton):
        btn.setChecked(False)
        self.status_label.setText(f"⚠ {message}")

    # ------------------------------------------------------------------ #
    # מטפלי signals
    # ------------------------------------------------------------------ #
    def _on_status(self, status: str):
        self._set_status(status)

    def _set_status(self, status: str):
        text, color = STATUS_DISPLAY.get(status, (status, Palette.TEXT_MUTED))
        if status == "speaking":
            color = Palette.ACCENT
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {Palette.TEXT};")
        self.status_dot.setStyleSheet(f"color: {color};")

    def _on_user_text(self, text: str):
        self._append_chunk("user", text)

    def _on_bot_text(self, text: str):
        self._append_chunk("bot", text)

    def _on_error(self, message: str):
        self._turns.append(["error", message])
        self._render_transcript()
        self._stop_conversation()

    # ------------------------------------------------------------------ #
    # תצוגת תמלול
    # ------------------------------------------------------------------ #
    def _show_placeholder(self):
        self.transcript.setHtml(
            f'<div style="color:{Palette.TEXT_MUTED}; text-align:center; '
            f'padding-top:40px; font-size:14px;">'
            f'התמלול של השיחה יופיע כאן…</div>'
        )

    def _append_chunk(self, speaker: str, text: str):
        if self._turns and self._turns[-1][0] == speaker:
            self._turns[-1][1] += text
        else:
            self._turns.append([speaker, text])
        self._render_transcript()

    def _render_transcript(self):
        meta = {
            "user":  ("אתה",     Palette.USER),
            "bot":   ("Gemini",   Palette.BOT),
            "error": ("⚠ שגיאה", Palette.DANGER),
        }
        html = [f'<div style="color:{Palette.TEXT};">']
        for speaker, text in self._turns:
            label, color = meta.get(speaker, (speaker, Palette.TEXT))
            html.append(
                f'<div style="margin:0 0 14px 0;">'
                f'<span style="color:{color}; font-weight:bold;">{label}:</span> '
                f'<span style="color:{Palette.TEXT};">{text}</span></div>'
            )
        html.append("</div>")
        self.transcript.setHtml("".join(html))
        bar = self.transcript.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ------------------------------------------------------------------ #
    def closeEvent(self, event):
        self._stop_video()
        if self.engine:
            self.engine.stop()
        event.accept()


def _lighten(hex_color: str, factor: float = 1.18) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"#{min(int(r*factor),255):02x}{min(int(g*factor),255):02x}{min(int(b*factor),255):02x}"


# ---------------------------------------------------------------------- #
def get_api_key() -> str:
    key = os.getenv("GEMINI_API_KEY")
    if key:
        return key
    key_file = os.path.join(app_dir(), "api_key.txt")
    if os.path.exists(key_file):
        with open(key_file, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def main():
    app = QApplication(sys.argv)

    # טעינת ההגדרות כדי לדעת איזו ערכה להחיל
    settings = config.Settings.load()
    theme = config.get_theme_by_xml(settings.theme)
    Palette.apply_accent(theme.accent)
    apply_stylesheet(app, theme=theme.xml, invert_secondary=False)

    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    api_key = get_api_key()
    if not api_key:
        QMessageBox.critical(
            None, "חסר מפתח API",
            "לא נמצא GEMINI_API_KEY.\n\n"
            "הגדר משתנה סביבה GEMINI_API_KEY,\n"
            "או צור קובץ api_key.txt עם המפתח.",
        )
        sys.exit(1)

    window = VoiceApp(api_key=api_key)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

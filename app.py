#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py
------
ממשק גרפי (GUI) לשיחה עם Gemini בעברית.

מבוסס על PyQt6. תומך RTL מלא, היסטוריית שיחה, וטיפול בשגיאות.
התקשורת בפועל מול Gemini נעשית ב-thread נפרד (GeminiWorker) כדי
שהממשק לא ייתקע בזמן ההמתנה לתשובה.

הרצה:
    $env:GEMINI_API_KEY = "..."
    python app.py
"""

import os
import sys
import datetime

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QScrollArea, QLabel, QLineEdit, QPushButton, QFrame, QMessageBox,
    QSizePolicy,
)

from gemini_client import GeminiClient, GeminiError


# ====================================================================== #
# Worker Thread - מבצע את קריאת ה-Gemini ברקע
# ====================================================================== #
class GeminiWorker(QThread):
    """
    Thread שמריץ בקשה בודדת ל-Gemini ברקע.
    משדר success(תשובה) או error(הודעת שגיאה) בסיום.
    """
    success = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, client: GeminiClient, message: str):
        super().__init__()
        self.client = client
        self.message = message

    def run(self):
        try:
            reply = self.client.send_message(self.message)
            self.success.emit(reply)
        except GeminiError as e:
            self.error.emit(str(e))
        except Exception as e:  # רשת בלתי צפויה / באג
            self.error.emit(f"שגיאה לא צפויה: {e}")


# ====================================================================== #
# בועת הודעה בודדת בתצוגת השיחה
# ====================================================================== #
class MessageBubble(QFrame):
    """
    בועה אחת בתצוגת השיחה. צבע ויישור משתנים לפי השולח:
    - משתמש: כחול, מיושר לימין.
    - Gemini: אפור, מיושר לשמאל (מבחינת הבועה) אך הטקסט RTL.
    """
    COLORS = {
        "user": ("#0b5ed7", "#ffffff"),     # רקע, טקסט
        "bot":  ("#e9ecef", "#1a1a1a"),
        "error": ("#f8d7da", "#842029"),
    }

    def __init__(self, sender: str, text: str):
        super().__init__()
        bg, fg = self.COLORS.get(sender, self.COLORS["bot"])

        self.setStyleSheet(f"""
            QFrame {{
                background-color: {bg};
                border-radius: 12px;
                padding: 4px;
            }}
            QLabel {{
                color: {fg};
                background: transparent;
                padding: 8px 12px;
            }}
        """)

        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        label.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        label.setFont(QFont("Segoe UI", 12))
        label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)

        # רוחב מקסימלי לבועה כדי שלא תתמתח על כל החלון
        self.setMaximumWidth(560)


# ====================================================================== #
# החלון הראשי
# ====================================================================== #
class ChatWindow(QMainWindow):
    def __init__(self, api_key: str):
        super().__init__()
        self.client = GeminiClient(api_key=api_key)
        self.worker: GeminiWorker | None = None

        self.setWindowTitle("שיחה עם Gemini")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(640, 760)
        self._build_ui()
        self._show_welcome()

    # ------------------------------------------------------------------ #
    # בניית הממשק
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # --- כותרת + סטטוס ---
        header = QHBoxLayout()
        title = QLabel("💬 שיחה עם Gemini")
        title.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        self.status_label = QLabel("מוכן")
        self.status_label.setStyleSheet("color: #28a745;")
        self.status_label.setFont(QFont("Segoe UI", 10))
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.status_label)
        root.addLayout(header)

        # --- אזור גלילה של השיחה ---
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("""
            QScrollArea { border: 1px solid #dee2e6; border-radius: 8px;
                          background: #ffffff; }
        """)
        self.messages_container = QWidget()
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(8)
        self.scroll.setWidget(self.messages_container)
        root.addWidget(self.scroll, stretch=1)

        # --- שורת קלט ---
        input_row = QHBoxLayout()
        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("כתוב הודעה ולחץ Enter...")
        self.input_field.setFont(QFont("Segoe UI", 12))
        self.input_field.setStyleSheet("""
            QLineEdit { padding: 10px; border: 1px solid #ced4da;
                        border-radius: 8px; }
            QLineEdit:focus { border-color: #0b5ed7; }
        """)
        self.input_field.returnPressed.connect(self.on_send)

        self.send_btn = QPushButton("שלח")
        self.send_btn.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setStyleSheet("""
            QPushButton { background: #0b5ed7; color: white; padding: 10px 24px;
                          border: none; border-radius: 8px; }
            QPushButton:hover { background: #0a58ca; }
            QPushButton:disabled { background: #adb5bd; }
        """)
        self.send_btn.clicked.connect(self.on_send)

        self.clear_btn = QPushButton("שיחה חדשה")
        self.clear_btn.setFont(QFont("Segoe UI", 11))
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setStyleSheet("""
            QPushButton { background: #6c757d; color: white; padding: 10px 16px;
                          border: none; border-radius: 8px; }
            QPushButton:hover { background: #5c636a; }
        """)
        self.clear_btn.clicked.connect(self.on_clear)

        input_row.addWidget(self.input_field, stretch=1)
        input_row.addWidget(self.send_btn)
        input_row.addWidget(self.clear_btn)
        root.addLayout(input_row)

    # ------------------------------------------------------------------ #
    # פעולות
    # ------------------------------------------------------------------ #
    def _show_welcome(self):
        self._add_bubble("bot", "שלום! אני Gemini. במה אוכל לעזור לך היום?")

    def on_send(self):
        text = self.input_field.text().strip()
        if not text:
            return
        if self.worker and self.worker.isRunning():
            return  # כבר ממתינים לתשובה

        self._add_bubble("user", text)
        self.input_field.clear()
        self._set_busy(True)

        # הרצת הבקשה ברקע
        self.worker = GeminiWorker(self.client, text)
        self.worker.success.connect(self._on_reply)
        self.worker.error.connect(self._on_error)
        self.worker.start()

    def _on_reply(self, reply: str):
        self._add_bubble("bot", reply)
        self._set_busy(False)

    def _on_error(self, message: str):
        self._add_bubble("error", f"⚠️ {message}")
        self._set_busy(False)

    def on_clear(self):
        confirm = QMessageBox.question(
            self, "שיחה חדשה",
            "להתחיל שיחה חדשה? ההיסטוריה הנוכחית תימחק.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.client.reset()
        # ניקוי הבועות
        while self.messages_layout.count():
            item = self.messages_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._show_welcome()

    # ------------------------------------------------------------------ #
    # עזרים
    # ------------------------------------------------------------------ #
    def _add_bubble(self, sender: str, text: str):
        """מוסיף בועת הודעה ומגלל למטה."""
        row = QHBoxLayout()
        bubble = MessageBubble(sender, text)
        if sender == "user":
            row.addStretch()
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch()
        wrapper = QWidget()
        wrapper.setLayout(row)
        self.messages_layout.addWidget(wrapper)

        # גלילה אוטומטית לתחתית אחרי שה-UI מתעדכן
        QApplication.processEvents()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _set_busy(self, busy: bool):
        """משנה מצב המתנה - חוסם קלט ומעדכן סטטוס."""
        self.send_btn.setEnabled(not busy)
        self.input_field.setEnabled(not busy)
        if busy:
            self.status_label.setText("⏳ Gemini חושב...")
            self.status_label.setStyleSheet("color: #fd7e14;")
        else:
            self.status_label.setText("מוכן")
            self.status_label.setStyleSheet("color: #28a745;")
            self.input_field.setFocus()


# ====================================================================== #
# נקודת כניסה
# ====================================================================== #
def get_api_key() -> str:
    """משיג API key ממשתנה סביבה, או מבקש מהמשתמש."""
    key = os.getenv("GEMINI_API_KEY")
    if key:
        return key
    # ניסיון לקרוא מקובץ מקומי
    key_file = os.path.join(os.path.dirname(__file__), "api_key.txt")
    if os.path.exists(key_file):
        with open(key_file, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def main():
    app = QApplication(sys.argv)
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

    window = ChatWindow(api_key=api_key)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

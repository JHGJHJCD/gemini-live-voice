#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gemini_client.py
----------------
שכבת תקשורת מול Gemini API.

אחראי על:
- שליחת הודעות ל-Gemini וקבלת תשובות.
- שמירת היסטוריית השיחה (context) כדי שהמודל "יזכור" את ההקשר.
- טיפול בשגיאות רשת ובמעקף סינון נטפרי (truststore).

הערה על נטפרי:
    נטפרי מבצע SSL interception. כדי ש-Python יסמוך על התעודה של נטפרי,
    אנו משתמשים ב-truststore שמשתמש ב-Windows Certificate Store הילידי.
    זה נעשה פעם אחת ב-import, לפני כל בקשת רשת.
"""

import truststore
# הזרקה של ה-trust store של מערכת ההפעלה ל-ssl של Python.
# חייב לקרות לפני ייבוא requests / כל חיבור HTTPS.
truststore.inject_into_ssl()

import requests


# מודל ברירת המחדל. gemini-2.5-flash = מהיר, זול, תומך עברית מצוין.
DEFAULT_MODEL = "gemini-2.5-flash"

# הוראת מערכת - מגדירה את אישיות העוזר ושפת התשובה.
SYSTEM_INSTRUCTION = (
    "אתה עוזר קולי ידידותי שמדבר עברית. "
    "ענה בעברית בצורה טבעית, קצרה וברורה. "
    "אם נשאלת שאלה, תן תשובה מועילה ולעניין."
)


class GeminiError(Exception):
    """שגיאה כללית בתקשורת מול Gemini."""
    pass


class GeminiClient:
    """
    לקוח לשיחה רציפה עם Gemini דרך REST API.

    שימוש:
        client = GeminiClient(api_key="...")
        reply = client.send_message("שלום")
    """

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        if not api_key:
            raise ValueError("חובה לספק API key")
        self.api_key = api_key
        self.model = model
        self.base_url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        # היסטוריית השיחה - רשימת תורות (user/model) שנשלחת בכל בקשה.
        self.history: list[dict] = []

    # ------------------------------------------------------------------ #
    # API ציבורי
    # ------------------------------------------------------------------ #
    def send_message(self, text: str, timeout: int = 30) -> str:
        """
        שולח הודעת משתמש ל-Gemini ומחזיר את תשובת המודל כטקסט.
        מעדכן את ההיסטוריה אוטומטית (גם את ההודעה וגם את התשובה).

        זורק GeminiError במקרה של כשל.
        """
        # הוספת הודעת המשתמש להיסטוריה
        self.history.append({
            "role": "user",
            "parts": [{"text": text}],
        })

        payload = {
            "contents": self.history,
            "systemInstruction": {
                "parts": [{"text": SYSTEM_INSTRUCTION}]
            },
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 2048,
            },
        }

        try:
            response = requests.post(
                self.base_url,
                params={"key": self.api_key},
                json=payload,
                timeout=timeout,
            )
        except requests.exceptions.SSLError as e:
            self._rollback_last_user()
            raise GeminiError(f"שגיאת אבטחה (SSL) - בדוק את הגדרות נטפרי: {e}")
        except requests.exceptions.ConnectionError:
            self._rollback_last_user()
            raise GeminiError("אין חיבור לאינטרנט. בדוק את החיבור ונסה שוב.")
        except requests.exceptions.Timeout:
            self._rollback_last_user()
            raise GeminiError("הבקשה ארכה יותר מדי זמן. נסה שוב.")
        except requests.exceptions.RequestException as e:
            self._rollback_last_user()
            raise GeminiError(f"שגיאת רשת: {e}")

        if response.status_code != 200:
            self._rollback_last_user()
            raise GeminiError(self._format_http_error(response))

        reply = self._extract_reply(response.json())
        if reply is None:
            self._rollback_last_user()
            raise GeminiError("Gemini לא החזיר תשובה תקינה.")

        # שמירת תשובת המודל בהיסטוריה
        self.history.append({
            "role": "model",
            "parts": [{"text": reply}],
        })
        return reply

    def reset(self) -> None:
        """מנקה את היסטוריית השיחה ומתחיל שיחה חדשה."""
        self.history.clear()

    # ------------------------------------------------------------------ #
    # עזרים פנימיים
    # ------------------------------------------------------------------ #
    def _rollback_last_user(self) -> None:
        """
        מסיר את הודעת המשתמש האחרונה מההיסטוריה אם הבקשה נכשלה,
        כדי שלא תישאר הודעה "תלויה" בלי תשובה.
        """
        if self.history and self.history[-1]["role"] == "user":
            self.history.pop()

    @staticmethod
    def _extract_reply(data: dict) -> str | None:
        """מחלץ את טקסט התשובה ממבנה ה-JSON של Gemini."""
        candidates = data.get("candidates")
        if not candidates:
            return None
        content = candidates[0].get("content", {})
        parts = content.get("parts", [])
        if not parts:
            return None
        # איחוד כל חלקי הטקסט (בד"כ יש רק אחד)
        texts = [p.get("text", "") for p in parts if "text" in p]
        joined = "".join(texts).strip()
        return joined or None

    @staticmethod
    def _format_http_error(response: requests.Response) -> str:
        """ממיר שגיאת HTTP להודעה ידידותית בעברית."""
        try:
            err = response.json().get("error", {})
            message = err.get("message", response.text)
        except Exception:
            message = response.text

        code = response.status_code
        if code == 400:
            return f"בקשה שגויה (ייתכן API key לא תקין): {message}"
        if code == 403:
            return "אין הרשאה. בדוק שה-API key תקין ופעיל."
        if code == 404:
            return f"המודל לא נמצא: {message}"
        if code == 429:
            return "חרגת ממכסת השימוש. המתן רגע ונסה שוב."
        if code >= 500:
            return "שגיאה בשרת של Google. נסה שוב בעוד רגע."
        return f"שגיאה ({code}): {message}"


# בדיקה עצמאית מהטרמינל
if __name__ == "__main__":
    import os
    import sys
    sys.stdout.reconfigure(encoding="utf-8")

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        print("הגדר GEMINI_API_KEY")
        sys.exit(1)

    client = GeminiClient(api_key=key)
    print("בדיקת מנוע Gemini (כתוב 'יציאה' לסיום)\n")
    while True:
        user = input("אתה: ").strip()
        if user in ("יציאה", "quit", "exit"):
            break
        if not user:
            continue
        try:
            print(f"\nGemini: {client.send_message(user)}\n")
        except GeminiError as e:
            print(f"\n[שגיאה] {e}\n")

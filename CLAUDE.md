# CLAUDE.md — שיחה קולית עם Gemini

אפליקציית Windows PyQt6 לשיחה קולית בעברית עם Gemini Live API.
המשתמש **לא מתכנת** — תעבוד ותשחרר, הערת-שחרור קצרה בעברית פשוטה בסוף.

## ⚠️ חיסכון בטוקנים
- כל **הקוד** ב-6 קבצי `.py` בשורש בלבד. Grep/Glob ממוקד על `*.py`.
- אל תסרוק `backup_*/` (גיבויים) או `__pycache__/`.
- לבקשה כללית — שאל שאלה ממוקדת אחת (איזה קובץ/התנהגות) לפני שחוקרים.

## הרצה ופייתון
- **פייתון עם התלויות: `C:\Users\יהודה\AppData\Local\Programs\Python\Python313\python.exe`** (3.13).
  ⚠️ Python312 ו-`python` שב-PATH **חסרים** את התלויות (truststore/PyQt6/sounddevice) — אל תשתמש בהם להרצה.
- הרצה: `python voice_app.py` (או קובץ `הפעל_שיחה_קולית.bat`).
- דרוש מפתח API: קובץ `api_key.txt` בשורש, או משתנה סביבה `GEMINI_API_KEY`.
- בדיקת בוט ללא GUI: `QT_QPA_PLATFORM=offscreen` + בנייה של `VoiceApp(api_key="dummy")`.

## מפת קבצים (כל הקוד — 6 קבצים)
| קובץ | תפקיד |
|------|--------|
| `voice_app.py` | GUI ראשי (PyQt6 + qt-material), RTL, כל הדיאלוגים והכפתורים |
| `voice_engine.py` | מנוע Gemini Live (WebSocket, אודיו דו-כיווני 16k/24k, VAD) |
| `media.py` | לכידת מסך/חלון (`mss`) ומצלמה (`opencv`) |
| `config.py` | קולות, personas, themes, התקנים, `Settings`, `APP_VERSION`, `GITHUB_REPO` |
| `updater.py` | עדכון תוכנה מ-GitHub Releases (בדיקה/הורדה/התקנה + גיבוי) |
| `app.py` | גרסת טקסט/צ'אט ישנה (לא ה-GUI הקולי) |

## בנייה להפצה (exe)
- כלי: PyInstaller (מותקן ב-Python313). פקודה:
  ```
  python -m PyInstaller --noconfirm --clean --onefile --windowed --name GeminiVoice \
    --collect-all qt_material --collect-all sounddevice --collect-submodules google.genai voice_app.py
  ```
- תוצר: `dist/GeminiVoice.exe` (~104MB, onefile windowed). `build/ dist/ *.spec` ב-gitignore.
- **frozen-aware:** `app_dir()` ב-`voice_app.py` וב-`config.py` — ב-exe מחזיר את תיקיית ה-exe
  (לא `_MEIPASS`), כדי ש-`api_key.txt`/`settings.json` יימצאו/יישמרו ליד ה-exe.
- **עדכון ב-exe:** אי אפשר להחליף `.py` בקובץ קפוא — `_on_update_found` פותח את דף ההורדה
  בדפדפן במקום להתקין (המסלול של `updater.download_and_install` הוא רק להרצה מקוד מקור).
- הפצה: `gh release upload vX.Y.Z dist/GeminiVoice.exe --clobber`.

## מוסכמות
- **עברית** בכל התגובות, הכותרות, ה-tooltips וההודעות למשתמש. RTL.
- עיצוב: `Palette` ב-`voice_app.py`; צבע הדגשה מגיע מה-theme הנבחר (`config.THEMES`).
- Threads: המנוע רץ ב-thread נפרד; callbacks חוזרים ל-GUI דרך גשרי `pyqtSignal`
  (`EngineSignals`, `UpdateSignals`) — **אסור** לגעת ב-widgets מ-thread רשת/מנוע.
- הגדרות/סודות ב-gitignore: `api_key.txt`, `settings.json` — אל תדרוס אותם.
- רשת מאחורי נטפרי: משתמשים ב-`truststore` (SSL של Windows) — כבר מטופל ב-`updater.py` וב-`voice_engine.py`.

## עדכון תוכנה (אוטומטי)
- **מאגר:** `JHGJHJCD/gemini-live-voice` (ציבורי) — https://github.com/JHGJHJCD/gemini-live-voice
- בדיקה **אוטומטית בהפעלה** (שקטה): `QTimer.singleShot` → `check_updates(silent=True)`.
  מציע התקנה רק אם יש גרסה חדשה; מעודכן/כשל רשת = שקט. כפתור 🔄 = בדיקה ידנית.
- גרסה נוכחית ב-`config.APP_VERSION`. `config.GITHUB_REPO` כבר מלא.
- `updater.py` מעדכן רק סיומות `.py/.txt/.md/.bat` בשורש, מדלג על הקבצים המוגנים,
  ומגבה ל-`backup_update_N/`. משתמש ב-urllib + truststore (בלי טוקן → מאגר חייב ציבורי).
- **בכל שחרור גרסה:** העלה `APP_VERSION` ב-`config.py`, `git push`,
  ו-`gh release create vX.Y.Z` עם tag תואם. האפליקציה משווה מול ה-tag של ה-Release האחרון.

## שחרור GitHub
- gh מחובר (חשבון `JHGJHJCD`). remote `origin` = המאגר לעיל, branch `main`.
- `.claude/` ב-gitignore (לא מתפרסם).
- הודעת commit מסתיימת ב-`Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`.
- commit/push/release רק כשמבקשים.

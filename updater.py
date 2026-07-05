#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
updater.py
----------
עדכון תוכנה מ-GitHub. בודק את ה-Release האחרון במאגר, משווה לגרסה הנוכחית,
ואם יש חדשה - מוריד את קוד המקור ומחליף את קבצי האפליקציה (עם גיבוי).

עובד על אפליקציה שרצה מקוד מקור (קבצי .py). לא נוגע בקבצים אישיים
(api_key.txt, settings.json) ולא בתיקיות הספרים.

הרשת משתמשת ב-truststore (אם מותקן) כדי לסמוך על תעודות Windows - מעקף סינון
כמו נטפרי, בדיוק כמו שאר האפליקציה.
"""

import io
import json
import os
import shutil
import ssl
import tempfile
import urllib.error
import urllib.request
import zipfile

import config

# ---------------------------------------------------------------------- #
# קבצים שמותר לעדכן (קוד + נכסים לא-אישיים). כל השאר לא נגעים.
# ---------------------------------------------------------------------- #
UPDATABLE_EXT = (".py", ".txt", ".md", ".bat")

# קבצים אישיים / סודיים שלעולם לא נדרוס גם אם הם הגיעו בהורדה.
PROTECTED_NAMES = {"api_key.txt", "settings.json"}

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


class UpdateError(Exception):
    """שגיאת עדכון עם הודעה ידידותית בעברית."""


# ---------------------------------------------------------------------- #
# עזרי רשת
# ---------------------------------------------------------------------- #
def _ssl_context() -> ssl.SSLContext:
    """הקשר SSL שסומך על תעודות מערכת ההפעלה (מעקף נטפרי), עם נפילה חיננית."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        return ssl.create_default_context()


def _http_get(url: str, accept: str | None = None) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": "GeminiVoice-Updater",
        "Accept": accept or "application/vnd.github+json",
    })
    ctx = _ssl_context()
    with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
        return resp.read()


# ---------------------------------------------------------------------- #
# השוואת גרסאות (semantic: "1.2.10" > "1.2.9")
# ---------------------------------------------------------------------- #
def _parse(v: str) -> tuple[int, ...]:
    v = v.strip().lstrip("vV")
    parts: list[int] = []
    for chunk in v.split("."):
        num = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def is_newer(latest: str, current: str) -> bool:
    a, b = _parse(latest), _parse(current)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


# ---------------------------------------------------------------------- #
# בדיקת עדכון
# ---------------------------------------------------------------------- #
def check_for_update() -> dict | None:
    """
    מחזיר dict עם פרטי הגרסה החדשה אם קיימת:
        {"version", "notes", "url", "zipball_url"}
    מחזיר None אם האפליקציה מעודכנת.
    זורק UpdateError אם אין הגדרת מאגר או שהרשת נכשלה.
    """
    repo = (config.GITHUB_REPO or "").strip().strip("/")
    if not repo or "/" not in repo:
        raise UpdateError(
            "לא הוגדר מאגר GitHub.\n"
            "ערוך את GITHUB_REPO בקובץ config.py (פורמט: owner/repo)."
        )

    api = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        raw = _http_get(api)
        data = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("לא נמצאו Releases במאגר (עדיין לא פורסמה גרסה).")
        raise UpdateError(f"שגיאת שרת GitHub: {e.code}")
    except Exception as e:
        raise UpdateError(f"אין חיבור ל-GitHub: {e}")

    tag = data.get("tag_name") or data.get("name") or ""
    if not tag:
        raise UpdateError("ה-Release האחרון בלי מספר גרסה תקין.")

    if not is_newer(tag, config.APP_VERSION):
        return None

    return {
        "version": tag.lstrip("vV"),
        "notes": (data.get("body") or "").strip(),
        "url": data.get("html_url", ""),
        "zipball_url": data.get("zipball_url", ""),
    }


# ---------------------------------------------------------------------- #
# הורדה והתקנה
# ---------------------------------------------------------------------- #
def download_and_install(zipball_url: str, progress=None) -> str:
    """
    מוריד את ה-zipball של ה-Release, מגבה את הקבצים הקיימים, ומחליף אותם.
    progress: callback אופציונלי (str) לעדכון סטטוס.
    מחזיר את נתיב תיקיית הגיבוי.
    זורק UpdateError בכשל.
    """
    def say(msg: str):
        if progress:
            progress(msg)

    if not zipball_url:
        raise UpdateError("אין קישור הורדה ל-Release.")

    say("מוריד את הגרסה החדשה…")
    try:
        blob = _http_get(zipball_url, accept="application/zip")
    except Exception as e:
        raise UpdateError(f"ההורדה נכשלה: {e}")

    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except Exception:
        raise UpdateError("הקובץ שהתקבל אינו zip תקין.")

    # zipball עוטף הכול בתיקיית שורש אחת (owner-repo-sha/). נמצא אותה.
    names = zf.namelist()
    if not names:
        raise UpdateError("ההורדה ריקה.")
    root_prefix = names[0].split("/")[0] + "/"

    # אוספים את הקבצים לעדכון: רק סיומות מותרות, לא קבצים מוגנים.
    to_apply: list[tuple[str, str]] = []  # (zip_member, relative_dest)
    for member in names:
        if member.endswith("/"):
            continue
        if not member.startswith(root_prefix):
            continue
        rel = member[len(root_prefix):]
        if not rel:
            continue
        base = os.path.basename(rel)
        if base in PROTECTED_NAMES:
            continue
        if not rel.lower().endswith(UPDATABLE_EXT):
            continue
        to_apply.append((member, rel))

    if not to_apply:
        raise UpdateError("לא נמצאו קבצי קוד לעדכון בהורדה.")

    # גיבוי הקבצים הקיימים שעומדים להידרס.
    say("מגבה קבצים קיימים…")
    backup_dir = _make_backup_dir()
    for _member, rel in to_apply:
        src = os.path.join(PROJECT_DIR, rel)
        if os.path.exists(src):
            dst = os.path.join(backup_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)

    # כתיבה אטומית-ככל-האפשר: קודם לתיקייה זמנית, אז מעתיקים.
    say("מתקין את הקבצים החדשים…")
    try:
        for member, rel in to_apply:
            data = zf.read(member)
            dst = os.path.join(PROJECT_DIR, rel)
            os.makedirs(os.path.dirname(dst) or PROJECT_DIR, exist_ok=True)
            tmp_fd, tmp_path = tempfile.mkstemp(dir=PROJECT_DIR, suffix=".new")
            with os.fdopen(tmp_fd, "wb") as f:
                f.write(data)
            os.replace(tmp_path, dst)
    except Exception as e:
        # ניסיון שחזור מהגיבוי
        say("שגיאה - משחזר מהגיבוי…")
        _restore_backup(backup_dir)
        raise UpdateError(f"ההתקנה נכשלה ({e}). הקבצים שוחזרו.")

    say("העדכון הותקן.")
    return backup_dir


def _make_backup_dir() -> str:
    """יוצר תיקיית גיבוי ייחודית (backup_update_N) בלי תלות בשעון."""
    n = 1
    while True:
        path = os.path.join(PROJECT_DIR, f"backup_update_{n}")
        if not os.path.exists(path):
            os.makedirs(path)
            return path
        n += 1


def _restore_backup(backup_dir: str):
    for dirpath, _dirs, files in os.walk(backup_dir):
        for name in files:
            src = os.path.join(dirpath, name)
            rel = os.path.relpath(src, backup_dir)
            dst = os.path.join(PROJECT_DIR, rel)
            try:
                os.makedirs(os.path.dirname(dst) or PROJECT_DIR, exist_ok=True)
                shutil.copy2(src, dst)
            except Exception:
                pass

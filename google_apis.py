#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
google_apis.py
--------------
חיבור אמיתי לחשבון Google של המשתמש דרך OAuth, וחשיפת יכולות כ-"כלים"
(function calling) ש-Gemini יכול לקרוא להם בזמן שיחה:

  - אנשי קשר (People API)      : search_contacts
  - Gmail                       : send_email, list_recent_emails
  - יומן (Calendar)            : list_calendar_events, create_calendar_event
  - משימות (Tasks)             : list_tasks, add_task

הרשאה:
  המשתמש יוצר OAuth client ("Desktop app") ב-Google Cloud, מוריד את
  credentials.json ושם ליד התוכנה. connect() פותח דף אישור בדפדפן פעם אחת,
  ושומר token ל-google_token.json. אחר כך הכול עובד בשקט (עם רענון אוטומטי).

הערה: זהו חיבור לחשבון פרטי במחשב המשתמש. אין שיתוף נתונים החוצה מעבר
ל-Google עצמה. הפעולות (שליחת מייל, יצירת אירוע) מבוצעות רק לפי בקשת המשתמש.
"""

import base64
import os
from datetime import datetime, timedelta
from email.message import EmailMessage

# מעקף נטפרי לחיבורי SSL של Google
import truststore
truststore.inject_into_ssl()

from google.genai import types

# ---------------------------------------------------------------------- #
# קבצים והרשאות
# ---------------------------------------------------------------------- #
def _app_dir() -> str:
    import sys
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


TOKEN_FILE = os.path.join(_app_dir(), "google_token.json")
# שמות אפשריים לקובץ ההרשאה שהמשתמש מוריד מ-Google Cloud
_CLIENT_NAMES = ["credentials.json", "google_client.json", "client_secret.json"]

SCOPES = [
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "openid", "https://www.googleapis.com/auth/userinfo.email",
]

TIMEZONE = "Asia/Jerusalem"

# שמות הכלים שמנוהלים כאן (לניתוב מהמנוע)
TOOL_NAMES = {
    "search_contacts", "send_email", "list_recent_emails",
    "list_calendar_events", "create_calendar_event",
    "list_tasks", "add_task",
}

_contacts_cache: list[dict] | None = None   # [{name,email}]


def client_file() -> str | None:
    """מחזיר את נתיב קובץ ההרשאה אם קיים ליד התוכנה."""
    for name in _CLIENT_NAMES:
        p = os.path.join(_app_dir(), name)
        if os.path.exists(p):
            return p
    return None


# ---------------------------------------------------------------------- #
# הרשאה (OAuth)
# ---------------------------------------------------------------------- #
def _load_creds():
    """טוען token קיים ומרענן אם צריך. מחזיר Credentials או None."""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    if not os.path.exists(TOKEN_FILE):
        return None
    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    except Exception:
        return None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_creds(creds)
        except Exception:
            return None
    return creds if creds and creds.valid else None


def _save_creds(creds) -> None:
    try:
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    except Exception:
        pass


def is_connected() -> bool:
    """האם קיים חיבור פעיל (token תקין/מתרענן)."""
    return _load_creds() is not None


def connect() -> str:
    """
    מריץ את זרימת האישור (פותח דפדפן). חוסם עד שהמשתמש מאשר.
    מחזיר את כתובת החשבון שחובר. זורק Exception עם הודעה ברורה בכשל.
    להרצה מ-thread נפרד (חוסם).
    """
    from google_auth_oauthlib.flow import InstalledAppFlow
    cf = client_file()
    if not cf:
        raise RuntimeError(
            "לא נמצא קובץ הרשאה. צור OAuth client מסוג 'Desktop app' "
            "ב-Google Cloud Console, הורד את credentials.json ושים אותו "
            "ליד התוכנה."
        )
    flow = InstalledAppFlow.from_client_secrets_file(cf, SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    _save_creds(creds)
    global _contacts_cache
    _contacts_cache = None
    return account_email() or "החשבון חובר"


def disconnect() -> None:
    """מנתק — מוחק את ה-token."""
    global _contacts_cache
    _contacts_cache = None
    try:
        if os.path.exists(TOKEN_FILE):
            os.remove(TOKEN_FILE)
    except Exception:
        pass


def account_email() -> str | None:
    creds = _load_creds()
    if not creds:
        return None
    try:
        svc = _service("oauth2", "v2", creds)
        return svc.userinfo().get().execute().get("email")
    except Exception:
        return None


def _service(name: str, version: str, creds=None):
    from googleapiclient.discovery import build
    creds = creds or _load_creds()
    if not creds:
        raise RuntimeError("לא מחובר ל-Google")
    return build(name, version, credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------- #
# אנשי קשר
# ---------------------------------------------------------------------- #
def _all_contacts(force: bool = False) -> list[dict]:
    """מושך את כל אנשי הקשר מ-Google (עם מטמון). [{name,email}]."""
    global _contacts_cache
    if _contacts_cache is not None and not force:
        return _contacts_cache
    out: list[dict] = []
    try:
        svc = _service("people", "v1")
        token = None
        while True:
            resp = svc.people().connections().list(
                resourceName="people/me",
                pageSize=1000,
                personFields="names,emailAddresses",
                pageToken=token,
            ).execute()
            for p in resp.get("connections", []):
                names = p.get("names", [])
                emails = p.get("emailAddresses", [])
                if not names or not emails:
                    continue
                name = names[0].get("displayName", "").strip()
                email = emails[0].get("value", "").strip()
                if name and email:
                    out.append({"name": name, "email": email})
            token = resp.get("nextPageToken")
            if not token:
                break
    except Exception:
        pass
    _contacts_cache = out
    return out


def search_contacts_local(query: str) -> list[dict]:
    """חיפוש מקומי במטמון אנשי הקשר (התאמה חלקית ללא רישיות)."""
    q = (query or "").strip().lower()
    if not q:
        return []
    return [c for c in _all_contacts()
            if q in c["name"].lower() or c["name"].lower() in q]


def _resolve_recipient(to: str):
    """כתובת מפורשת → כמו שהיא; אחרת חיפוש באנשי קשר. מחזיר str או dict-שגיאה."""
    to = (to or "").strip()
    if "@" in to:
        return to
    found = search_contacts_local(to)
    if len(found) == 1:
        return found[0]["email"]
    if not found:
        return {"status": "need_info",
                "message": f"לא נמצא איש קשר בשם '{to}'. בקש מהמשתמש כתובת."}
    return {"status": "ambiguous",
            "message": "יש כמה אנשי קשר תואמים. בקש מהמשתמש לבחור.",
            "matches": found}


# ---------------------------------------------------------------------- #
# ביצוע כלים (נקרא מ-executor, חוסם)
# ---------------------------------------------------------------------- #
def execute_tool(name: str, args: dict) -> dict:
    args = args or {}
    try:
        if name == "search_contacts":
            return {"matches": search_contacts_local(args.get("query", ""))}
        if name == "send_email":
            return _send_email(args)
        if name == "list_recent_emails":
            return _list_recent_emails(int(args.get("count", 5) or 5))
        if name == "list_calendar_events":
            return _list_calendar_events(int(args.get("days", 7) or 7))
        if name == "create_calendar_event":
            return _create_calendar_event(args)
        if name == "list_tasks":
            return _list_tasks()
        if name == "add_task":
            return _add_task(args)
        return {"status": "error", "message": f"כלי לא מוכר: {name}"}
    except Exception as e:
        return {"status": "error", "message": str(e)[:200]}


def _send_email(args: dict) -> dict:
    to = _resolve_recipient(args.get("to", ""))
    if isinstance(to, dict):
        return to
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = args.get("subject", "")
    msg.set_content(args.get("body", ""))
    svc = _service("gmail", "v1")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    svc.users().messages().send(userId="me", body={"raw": raw}).execute()
    return {"status": "success", "message": f"נשלח אל {to}"}


def _list_recent_emails(count: int) -> dict:
    count = max(1, min(count, 10))
    svc = _service("gmail", "v1")
    lst = svc.users().messages().list(
        userId="me", maxResults=count, labelIds=["INBOX"]).execute()
    out = []
    for m in lst.get("messages", []):
        full = svc.users().messages().get(
            userId="me", id=m["id"], format="metadata",
            metadataHeaders=["From", "Subject"]).execute()
        headers = {h["name"]: h["value"]
                   for h in full.get("payload", {}).get("headers", [])}
        out.append({
            "from": headers.get("From", ""),
            "subject": headers.get("Subject", "(ללא נושא)"),
            "snippet": full.get("snippet", "")[:160],
        })
    return {"emails": out}


def _list_calendar_events(days: int) -> dict:
    days = max(1, min(days, 60))
    svc = _service("calendar", "v3")
    now = datetime.utcnow().isoformat() + "Z"
    end = (datetime.utcnow() + timedelta(days=days)).isoformat() + "Z"
    res = svc.events().list(
        calendarId="primary", timeMin=now, timeMax=end,
        singleEvents=True, orderBy="startTime", maxResults=20).execute()
    out = []
    for e in res.get("items", []):
        start = e.get("start", {})
        out.append({
            "title": e.get("summary", "(ללא כותרת)"),
            "start": start.get("dateTime", start.get("date", "")),
            "location": e.get("location", ""),
        })
    return {"events": out}


def _create_calendar_event(args: dict) -> dict:
    svc = _service("calendar", "v3")
    start = args.get("start", "")
    end = args.get("end") or ""
    if not end and start:
        # אין שעת סיום — ברירת מחדל שעה אחת
        try:
            dt = datetime.fromisoformat(start.replace("Z", ""))
            end = (dt + timedelta(hours=1)).isoformat()
        except Exception:
            end = start
    body = {
        "summary": args.get("title", "אירוע"),
        "start": {"dateTime": start, "timeZone": TIMEZONE},
        "end": {"dateTime": end, "timeZone": TIMEZONE},
    }
    if args.get("location"):
        body["location"] = args["location"]
    if args.get("description"):
        body["description"] = args["description"]
    ev = svc.events().insert(calendarId="primary", body=body).execute()
    return {"status": "success", "message": "האירוע נוצר",
            "link": ev.get("htmlLink", "")}


def _list_tasks() -> dict:
    svc = _service("tasks", "v1")
    res = svc.tasks().list(tasklist="@default", showCompleted=False,
                           maxResults=20).execute()
    out = [{"title": t.get("title", ""), "due": t.get("due", "")}
           for t in res.get("items", []) if t.get("title")]
    return {"tasks": out}


def _add_task(args: dict) -> dict:
    svc = _service("tasks", "v1")
    body = {"title": args.get("title", "משימה")}
    if args.get("notes"):
        body["notes"] = args["notes"]
    if args.get("due"):
        # Tasks דורש RFC3339; אם ניתן תאריך בלבד, נוסיף שעה
        due = args["due"]
        if "T" not in due:
            due = due + "T00:00:00.000Z"
        body["due"] = due
    svc.tasks().insert(tasklist="@default", body=body).execute()
    return {"status": "success", "message": "המשימה נוספה"}


# ---------------------------------------------------------------------- #
# הצהרות הכלים ל-Gemini
# ---------------------------------------------------------------------- #
_S = types.Schema
_T = types.Type


def tool_declarations() -> list:
    """מחזיר את רשימת ה-FunctionDeclaration לחיבור למנוע."""
    return [
        types.FunctionDeclaration(
            name="search_contacts",
            description="מחפש אנשי קשר של המשתמש ב-Google לפי שם. להשתמש כדי לאמת נמען.",
            parameters=_S(type=_T.OBJECT, properties={
                "query": _S(type=_T.STRING, description="שם לחיפוש"),
            }, required=["query"]),
        ),
        types.FunctionDeclaration(
            name="send_email",
            description=("שולח אימייל דרך ה-Gmail של המשתמש. ב-'to' אפשר לתת שם "
                         "איש קשר או כתובת. שלח רק אחרי אישור מפורש של המשתמש."),
            parameters=_S(type=_T.OBJECT, properties={
                "to": _S(type=_T.STRING, description="שם איש קשר או כתובת מייל"),
                "subject": _S(type=_T.STRING, description="נושא"),
                "body": _S(type=_T.STRING, description="גוף המייל"),
            }, required=["to", "subject", "body"]),
        ),
        types.FunctionDeclaration(
            name="list_recent_emails",
            description="מחזיר את המיילים האחרונים בתיבת הדואר הנכנס (שולח, נושא, תקציר).",
            parameters=_S(type=_T.OBJECT, properties={
                "count": _S(type=_T.INTEGER, description="כמה מיילים (עד 10)"),
            }),
        ),
        types.FunctionDeclaration(
            name="list_calendar_events",
            description="מחזיר אירועים קרובים ביומן Google של המשתמש.",
            parameters=_S(type=_T.OBJECT, properties={
                "days": _S(type=_T.INTEGER, description="לכמה ימים קדימה (ברירת מחדל 7)"),
            }),
        ),
        types.FunctionDeclaration(
            name="create_calendar_event",
            description=("יוצר אירוע ביומן. start/end בפורמט ISO 8601 "
                         "(למשל 2026-07-08T15:00:00). חשב לפי התאריך הנוכחי שנמסר לך."),
            parameters=_S(type=_T.OBJECT, properties={
                "title": _S(type=_T.STRING),
                "start": _S(type=_T.STRING, description="זמן התחלה ISO 8601"),
                "end": _S(type=_T.STRING, description="זמן סיום ISO 8601 (לא חובה)"),
                "location": _S(type=_T.STRING, description="מיקום (לא חובה)"),
                "description": _S(type=_T.STRING, description="תיאור (לא חובה)"),
            }, required=["title", "start"]),
        ),
        types.FunctionDeclaration(
            name="list_tasks",
            description="מחזיר את רשימת המשימות הפתוחות של המשתמש ב-Google Tasks.",
            parameters=_S(type=_T.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="add_task",
            description="מוסיף משימה חדשה ל-Google Tasks.",
            parameters=_S(type=_T.OBJECT, properties={
                "title": _S(type=_T.STRING),
                "due": _S(type=_T.STRING, description="תאריך יעד ISO (לא חובה)"),
                "notes": _S(type=_T.STRING, description="הערות (לא חובה)"),
            }, required=["title"]),
        ),
    ]

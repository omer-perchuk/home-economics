"""צ'אט מקומי עם הבוט, בלי WhatsApp אמיתי.

שולח כל שורה שתקליד ל-webhook האמיתי (app/routes/whatsapp.py) ומדפיס את תשובות הבוט.
כפתורים מוצגים כ-[1] / [2]: מקלידים את המספר כדי "ללחוץ".

הרצה מתיקיית הפרויקט:
    python scripts/try_bot.py

רץ רק מול SQLite מקומי (ברירת מחדל: data.db), כדי לא לגעת ב-DB של הפרודקשן.
"""

import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite:///./data.db")
if not os.environ["DATABASE_URL"].startswith("sqlite"):
    sys.exit("try_bot רץ רק מול SQLite מקומי. הסר את DATABASE_URL או הגדר sqlite:///./data.db")

# בלי פרטי Meta אמיתיים; השליחה עצמה מוחלפת למטה
os.environ["META_ACCESS_TOKEN"] = "local"
os.environ["META_PHONE_NUMBER_ID"] = "local"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db.database import Base, SessionLocal, engine, ensure_schema  # noqa: E402
import app.db.models as models  # noqa: E402
from app.db.login_token import LoginToken  # noqa: E402,F401
from app.db.user_session import UserSession  # noqa: E402,F401
import app.routes.whatsapp as whatsapp  # noqa: E402

PHONE_RAW = os.getenv("TRY_BOT_PHONE", "972500000000")
LOCAL_SITE = os.getenv("TRY_BOT_SITE", "http://localhost:3000")

pending_buttons = []


async def fake_send_message(to, message):
    print(f"\n🤖 {message}\n")


async def fake_send_cta(to, body, url):
    print(f"\n🤖 {body}\n   🔗 {url}\n")


async def fake_send_buttons(to, body, buttons):
    pending_buttons.clear()
    pending_buttons.extend(button_id for button_id, _ in buttons)
    labels = "  ".join(f"[{i}] {title}" for i, (_, title) in enumerate(buttons, start=1))
    print(f"\n🤖 {body}\n   {labels}\n")


def fake_magic_link(user_id, family_id, redirect_to="/"):
    # קישור כניסה אמיתי (נשמר ב-DB המקומי), אבל לאתר המקומי
    url = original_magic_link(user_id=user_id, family_id=family_id, redirect_to=redirect_to)
    return url.replace(whatsapp_frontend_url(), LOCAL_SITE)


def whatsapp_frontend_url():
    from app.services import magic_link_service
    return magic_link_service.FRONTEND_URL


original_magic_link = whatsapp.create_magic_link
whatsapp.send_whatsapp_message = fake_send_message
whatsapp.send_whatsapp_cta_button = fake_send_cta
whatsapp.send_whatsapp_buttons = fake_send_buttons
whatsapp.create_magic_link = fake_magic_link


def ensure_test_user():
    db = SessionLocal()
    try:
        phone = whatsapp.normalize_phone_for_db(PHONE_RAW)
        user = db.query(models.User).filter(models.User.phone == phone).first()
        if user and user.family_id:
            return
        family = models.Family(name=f"משפחת בדיקה {PHONE_RAW}")
        db.add(family)
        db.commit()
        if not user:
            user = models.User(name="בדיקה", phone=phone)
            db.add(user)
        user.family_id = family.id
        user.is_admin = True
        user.is_approved = True
        db.commit()
    finally:
        db.close()


def send(client, text=None, button_id=None):
    if button_id:
        message = {
            "from": PHONE_RAW,
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": button_id, "title": ""}},
        }
    else:
        message = {"from": PHONE_RAW, "type": "text", "text": {"body": text}}
    client.post("/webhook/whatsapp", json={"entry": [{"changes": [{"value": {"messages": [message]}}]}]})


def main():
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    ensure_test_user()

    app = FastAPI()
    app.include_router(whatsapp.router)
    client = TestClient(app)

    # הלוגים של הבוט (print) מוסתרים כדי שיהיה נוח לקרוא את הצ'אט
    import builtins
    real_print = builtins.print

    def quiet_print(*args, **kwargs):
        if args and isinstance(args[0], str) and (args[0].startswith("===") or args[0].startswith("Sent ")):
            return
        real_print(*args, **kwargs)

    builtins.print = quiet_print

    real_print("צ'אט מקומי עם הבוט. נסה: 'טיול', 'קפה 20', 'סיכום', 'ראשי'. יציאה: Ctrl+C\n")
    while True:
        try:
            text = input("אתה> ").strip()
        except (EOFError, KeyboardInterrupt):
            real_print()
            break
        if not text:
            continue
        if text.isdigit() and pending_buttons and 1 <= int(text) <= len(pending_buttons):
            button_id = pending_buttons[int(text) - 1]
            pending_buttons.clear()
            send(client, button_id=button_id)
        else:
            pending_buttons.clear()
            send(client, text=text)


if __name__ == "__main__":
    main()

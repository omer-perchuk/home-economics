import os
import httpx

from fastapi import APIRouter, Request, Depends, BackgroundTasks, HTTPException
from fastapi.responses import Response, PlainTextResponse
from sqlalchemy.orm import Session

import asyncio

from app.db.database import get_db, SessionLocal
from app.db.models import Transaction, User

from app.services.merchant_memory_service import (
    extract_merchant_key,
    upsert_memory,
    find_memory_candidates,
    remember_transaction_choice,
)
from app.services.rule_based_categorizer import categorize_by_keywords, ALLOWED_CATEGORIES, INCOME_CATEGORIES
from app.services.message_intent_service import classify_message_intent
from app.services import agent_service
from app.services import agent_limits_service as agent_limits
from app.services.magic_link_service import create_magic_link
from app.services.ai_categorizer import categorize_transaction_text
from app.services.report_service import (
    get_current_month_transactions,
    get_month_summary,
    parse_month_input,
    delete_transaction_by_id,
)
from app.services.onboarding_service import (
    get_or_create_user_by_phone,
    create_family_for_user,
    find_admin_by_phone,
    create_join_request,
    get_pending_join_request_for_admin,
    approve_join_request,
    reject_join_request,
)
from app.services.state_service import (
    set_user_state,
    get_user_state,
    clear_user_state,
)
from app.services.command_service import detect_command
from app.services.text_entry_service import (
    add_transaction_from_text,
    parse_text_entry,
    split_text_entries,
)
from app.services.family_service import get_user_and_family_by_phone
from app.services.recurring_service import (
    create_recurring,
    get_active_recurring,
    deactivate_recurring,
    materialize_recurring_if_due,
)
from app.services.whatsapp_format_service import (
    format_summary_for_whatsapp_short,
    format_transactions_for_whatsapp_short,
    format_updated_transaction_message,
    format_added_transaction_message,
    format_deleted_transactions_message,
    format_help_message,
    format_short_amount,
    format_recurring_for_whatsapp,
    format_added_recurring_message,
    format_deleted_recurring_message,
    format_trip_prefix,
    format_trip_summary,
    format_trip_created_message,
)
from app.services.trip_service import (
    get_env_info,
    set_user_env,
    get_trip_transactions,
    get_trip_summary,
    list_trips,
    create_trip,
    parse_trip_dates,
    parse_budget,
    format_date_short,
    today_local,
)

print("=== WHATSAPP ROUTE LOADED ===")

router = APIRouter()

DASHBOARD_URL = "https://main.d11fqx2zyfwk68.amplifyapp.com"

META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN", "")
META_VERIFY_TOKEN = os.getenv("META_VERIFY_TOKEN", "")
META_PHONE_NUMBER_ID = os.getenv("META_PHONE_NUMBER_ID", "")


def normalize_phone_for_db(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if not digits:
        return phone

    if digits.startswith("0"):
        digits = "972" + digits[1:]

    if not digits.startswith("972"):
        digits = f"972{digits}"

    return f"whatsapp:+{digits}"


def normalize_admin_phone_input(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if not digits:
        return phone

    if digits.startswith("0"):
        digits = "972" + digits[1:]

    if not digits.startswith("972"):
        digits = f"972{digits}"

    return f"whatsapp:+{digits}"


async def send_whatsapp_message(to_number: str, message: str) -> None:
    if not META_ACCESS_TOKEN or not META_PHONE_NUMBER_ID:
        print("Meta credentials are missing. Message was not sent.")
        return

    digits = "".join(ch for ch in to_number if ch.isdigit())
    if not digits:
        print(f"Invalid destination number: {to_number}")
        return

    url = f"https://graph.facebook.com/v22.0/{META_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "text",
        "text": {"body": message},
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(url, headers=headers, json=payload)
            print("=== META SEND STATUS ===", response.status_code)
            print("=== META SEND BODY ===", response.text)
            response.raise_for_status()
        print(f"Sent WhatsApp reply to {digits}: {message}")
    except Exception as e:
        print(f"Failed to send WhatsApp reply to {digits}: {e}")


async def send_whatsapp_cta_button(to_number: str, body_text: str, url: str) -> None:
    if not META_ACCESS_TOKEN or not META_PHONE_NUMBER_ID:
        print("Meta credentials are missing. CTA button was not sent.")
        return

    digits = "".join(ch for ch in to_number if ch.isdigit())
    if not digits:
        print(f"Invalid destination number: {to_number}")
        return

    api_url = f"https://graph.facebook.com/v22.0/{META_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "interactive",
        "interactive": {
            "type": "cta_url",
            "body": {"text": body_text},
            "action": {
                "name": "cta_url",
                "parameters": {
                    "display_text": "Home Economics",
                    "url": url,
                },
            },
        },
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(api_url, headers=headers, json=payload)
            print("=== META CTA BUTTON STATUS ===", response.status_code)
            response.raise_for_status()
        print(f"Sent CTA button to {digits}")
    except Exception as e:
        print(f"Failed to send CTA button to {digits}: {e}")


async def send_whatsapp_buttons(to_number: str, body_text: str, buttons: list) -> bool:
    """הודעה עם כפתורי תשובה (עד 3). buttons = [(id, title)], title עד 20 תווים."""
    if not META_ACCESS_TOKEN or not META_PHONE_NUMBER_ID:
        print("Meta credentials are missing. Buttons message was not sent.")
        return

    digits = "".join(ch for ch in to_number if ch.isdigit())
    if not digits:
        print(f"Invalid destination number: {to_number}")
        return

    api_url = f"https://graph.facebook.com/v22.0/{META_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text[:1024]},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": button_id, "title": title[:20]}}
                    for button_id, title in buttons[:3]
                ]
            },
        },
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(api_url, headers=headers, json=payload)
            print("=== META BUTTONS STATUS ===", response.status_code)
            response.raise_for_status()
        print(f"Sent buttons message to {digits}")
        return True
    except Exception as e:
        print(f"Failed to send buttons message to {digits}: {e}")
        # אם ההודעה האינטראקטיבית נכשלה, לפחות נשלח את הטקסט
        await send_whatsapp_message(to_number, body_text)
        return False


# כפתורי מעבר בין סביבות (id -> הפקודה הטקסטואלית שהם מייצגים)
ENV_MAIN_BUTTON = ("ENV_MAIN", "🏠 לסביבה הראשית")
ENV_TRIP_BUTTON = ("ENV_TRIP", "✈️ חזרה לטיול")
# עם הסוכן פעיל, זיהוי פקודה לפי מילת מפתח חל רק על הודעות קצרות כמו "כמה הוצאנו"
AGENT_KEYWORD_MAX_WORDS = 3
AGENT_QUOTA_ADD_TEXT = "הוסף 100 שאלות"
AGENT_QUOTA_NO_TEXT = "לא להוסיף שאלות"
AGENT_STATUS_TEXT = "מצב סוכן"
AGENT_QUOTA_ADD_BUTTON = ("AGENT_QUOTA_ADD", "➕ הוסף 100 שאלות")
AGENT_QUOTA_NO_BUTTON = ("AGENT_QUOTA_NO", "לא היום")
BUTTON_ID_TO_TEXT = {
    "ENV_MAIN": "ראשי",
    "ENV_TRIP": "חזרה לטיול",
    "AGENT_QUOTA_ADD": AGENT_QUOTA_ADD_TEXT,
    "AGENT_QUOTA_NO": AGENT_QUOTA_NO_TEXT,
}

TRIP_SHOW_COMMANDS = {"טיול", "טיולים", "סיכום טיול", "מצב טיול", "trip"}
TRIP_NEW_COMMANDS = {"טיול חדש", "פתח טיול", "פתיחת טיול", "הוסף טיול", "new trip"}
ENV_MAIN_COMMANDS = {"ראשי", "סביבה ראשית", "לסביבה הראשית", "מעבר לראשי", "מעבר לסביבה הראשית", "main"}
ENV_TRIP_COMMANDS = {"חזרה לטיול", "לטיול", "סביבת טיול", "סביבת הטיול", "מעבר לטיול"}


def build_empty_ok_response() -> Response:
    return Response(status_code=200, content="")


@router.get("/debug/webhook-test")
async def debug_webhook_test():
    return {"ok": True, "route": "whatsapp webhook file loaded"}


@router.get("/webhook/whatsapp")
async def verify_whatsapp_webhook(request: Request):
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    print("=== VERIFY WEBHOOK HIT ===")
    print("=== MODE ===", mode)
    print("=== TOKEN ===", token)
    print("=== EXPECTED TOKEN ===", META_VERIFY_TOKEN)

    if mode == "subscribe" and token == META_VERIFY_TOKEN:
        return PlainTextResponse(content=challenge or "", status_code=200)

    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/webhook/whatsapp")
async def whatsapp_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    print("=== POST /webhook/whatsapp HIT ===")

    body = await request.json()
    print("=== INCOMING META WEBHOOK ===", body)

    try:
        entry = body["entry"][0]
        changes = entry["changes"][0]
        value = changes["value"]

        messages = value.get("messages", [])
        if not messages:
            print("=== NO MESSAGES IN WEBHOOK ===")
            return build_empty_ok_response()

        message_data = messages[0]

        message_type = message_data.get("type")

        if message_type == "interactive":
            button_id = (
                message_data.get("interactive", {})
                .get("button_reply", {})
                .get("id", "")
            )
            raw_message = BUTTON_ID_TO_TEXT.get(button_id, "")
            if not raw_message:
                print("=== UNKNOWN INTERACTIVE REPLY IGNORED ===", message_data)
                return build_empty_ok_response()
        elif message_type == "text":
            raw_message = message_data["text"]["body"].strip()
        elif message_type == "button":
            # לחיצה על כפתור בהודעת תבנית (למשל בקשת האישור למנהל מחוץ לחלון 24 השעות)
            raw_message = message_data.get("button", {}).get("text", "").strip()
            if not raw_message:
                return build_empty_ok_response()
        else:
            print("=== NON-TEXT MESSAGE IGNORED ===", message_type)
            return build_empty_ok_response()

        message = raw_message.lower().strip()

        sender_raw = message_data.get("from", "")
        sender = normalize_phone_for_db(sender_raw)

        print("=== RAW MESSAGE ===", raw_message)
        print("=== SENDER RAW ===", sender_raw)
        print("=== SENDER NORMALIZED ===", sender)

    except Exception as e:
        print(f"Failed to parse Meta webhook: {e}")
        return build_empty_ok_response()

    # ===============================
    # פקודות מנהל הסוכן (רק מהמספר שב-AGENT_ADMIN_PHONE)
    # ===============================
    admin_phone = agent_limits.get_admin_phone()
    if admin_phone and sender == admin_phone and raw_message.strip() in (
        AGENT_QUOTA_ADD_TEXT, AGENT_QUOTA_NO_TEXT, AGENT_STATUS_TEXT
    ):
        text = raw_message.strip()
        if text == AGENT_QUOTA_ADD_TEXT:
            row = agent_limits.grant_extra_quota(db)
            reply = (
                f"✅ נוספו {agent_limits.EXTRA_STEP} שאלות לסוכן להיום.\n"
                f"נוצלו {row.questions_count} מתוך {agent_limits.daily_allowance(row)}."
            )
        elif text == AGENT_QUOTA_NO_TEXT:
            agent_limits.decline_extra_quota(db)
            reply = f"👍 לא נוספו שאלות. המכסה תתחדש מחר. אפשר תמיד לשלוח '{AGENT_QUOTA_ADD_TEXT}'."
        else:
            st = agent_limits.usage_status(db)
            reply = (
                "🤖 מצב הסוכן\n"
                f"שאלות היום: {st['questions']} מתוך {st['allowance']}\n"
                f"עלות החודש: ${st['month_cost']:.3f} מתוך ${st['budget']:.2f}"
            )
        background_tasks.add_task(send_whatsapp_message, sender, reply)
        return build_empty_ok_response()

    user = get_or_create_user_by_phone(db, sender)
    family = None

    if user.family_id:
        user, family = get_user_and_family_by_phone(db, sender)

    print("=== USER FOUND ===", user)
    print("=== FAMILY FOUND ===", family)

    user_state = get_user_state(sender)

    # ===============================
    # סביבה: ראשית / טיול
    # ===============================
    active_trip = None
    env_trip = None
    if family:
        env_info = get_env_info(db, user.id, family.id)
        active_trip = env_info["active_trip"]
        env_trip = env_info["env_trip"]

    # הסימון בתחילת ההודעה נקרא בזמן השליחה, כך שמעבר סביבה משפיע גם על התשובה עצמה
    env_ctx = {"prefix": format_trip_prefix(env_trip) if env_trip else ""}

    async def reply_message(to_number: str, text: str) -> None:
        if to_number == sender and env_ctx["prefix"]:
            text = env_ctx["prefix"] + text
        await send_whatsapp_message(to_number, text)

    async def reply_cta(to_number: str, body_text: str, url: str) -> None:
        if to_number == sender and env_ctx["prefix"]:
            body_text = env_ctx["prefix"] + body_text
        await send_whatsapp_cta_button(to_number, body_text, url)

    async def reply_buttons(to_number: str, body_text: str, buttons: list) -> None:
        if to_number == sender and env_ctx["prefix"]:
            body_text = env_ctx["prefix"] + body_text
        await send_whatsapp_buttons(to_number, body_text, buttons)

    def env_transactions():
        if env_trip:
            return get_trip_transactions(db, env_trip.id)
        return get_current_month_transactions(db, family.id)

    list_title = "📋 רשומות הטיול" if env_trip else None

    # ===============================
    # זיהוי פקודות מהירות
    # ===============================
    in_trip_flow = bool(user_state and str(user_state.get("action", "")).startswith("trip_add"))

    if not in_trip_flow and message in TRIP_NEW_COMMANDS:
        command = "trip_new"
    elif not in_trip_flow and message in TRIP_SHOW_COMMANDS:
        command = "trip"
    elif not in_trip_flow and message in ENV_MAIN_COMMANDS:
        command = "env_main"
    elif not in_trip_flow and message in ENV_TRIP_COMMANDS:
        command = "env_trip"
    elif message in ["סיכום", "summary"]:
        command = "summary"
    elif message in ["הצג", "רשימה", "list"]:
        command = "list"
    elif message in ["אתר", "site"]:
        command = "site"
    elif message in [
        "עדכן",
        "תעדכן",
        "עדכון",
        "ערוך",
        "תערוך",
        "עריכה",
        "שנה",
        "שנה רשומה",
        "עדכן רשומה",
        "ערוך רשומה",
        "update",
        "edit",
        "modify",
    ]:
        command = "update"
    elif message in ["מחק", "מחיקה", "delete"]:
        command = "delete"
    elif message in ["עזרה", "help"]:
        command = "help"
    elif message in ["ביטול", "בטל", "cancel", "יציאה", "חזרה", "עצור", "דיי"]:
        command = "cancel"
    elif agent_service.is_enabled() and len(message.split()) > AGENT_KEYWORD_MAX_WORDS:
        # שאלה ארוכה (למשל "על מה הוצאנו הכי הרבה החודש?") הולכת לסוכן
        # ולא לזיהוי לפי מילת מפתח, שהיה שולח אותה לרשימה או לסיכום
        command = None
    else:
        command = detect_command(message)

    print("=== DETECTED COMMAND ===", command)

    # ===============================
    # ביטול — יציאה מכל תהליך
    # ===============================
    if command == "cancel":
        if user_state:
            clear_user_state(sender)
            background_tasks.add_task(reply_message, sender, "✅ הפעולה בוטלה.")
        else:
            background_tasks.add_task(reply_message, sender, "אין פעולה פעילה לביטול.")
        return build_empty_ok_response()

    # ===============================
    # אישור / דחיית בקשת הצטרפות לפי 1 / 2
    # ===============================
    if user_state and user_state.get("action") == "approve_join_request":
        if not user.is_admin or not user.family_id:
            clear_user_state(sender)
            background_tasks.add_task(
                reply_message,
                sender,
                "רק מנהל משפחה יכול לאשר או לדחות בקשות."
            )
            return build_empty_ok_response()

        join_request_id = user_state.get("join_request_id")
        join_request = get_pending_join_request_for_admin(db, join_request_id, user.id)

        if not join_request:
            clear_user_state(sender)
            background_tasks.add_task(
                reply_message,
                sender,
                "לא נמצאה בקשה ממתינה."
            )
            return build_empty_ok_response()

        if message == "1":
            requester = approve_join_request(db, join_request)
            clear_user_state(sender)

            background_tasks.add_task(
                reply_message,
                sender,
                "✅ הבקשה אושרה."
            )

            if requester:
                background_tasks.add_task(
                    reply_message,
                    requester.phone,
                    "✅ הבקשה שלך אושרה! צורפת למשפחה."
                )

            return build_empty_ok_response()

        if message == "2":
            reject_join_request(db, join_request)
            clear_user_state(sender)

            background_tasks.add_task(
                reply_message,
                sender,
                "❌ הבקשה נדחתה."
            )

            requester_user = (
                db.query(User)
                .filter(User.id == join_request.requester_user_id)
                .first()
            )
            if requester_user:
                background_tasks.add_task(
                    reply_message,
                    requester_user.phone,
                    "❌ הבקשה שלך להצטרף למשפחה נדחתה."
                )

            return build_empty_ok_response()

        background_tasks.add_task(
            reply_message,
            sender,
            "השב 1 כדי לאשר או 2 כדי לדחות."
        )
        return build_empty_ok_response()

    # ===============================
    # onboarding
    # ===============================
    if not user.family_id:
        if user_state and user_state.get("action") == "create_family_name":
            family_name = raw_message.strip()
            family = create_family_for_user(db, user, family_name)
            clear_user_state(sender)

            background_tasks.add_task(
                reply_message,
                sender,
                f"✅ המשפחה '{family.name}' נפתחה בהצלחה.\nאתה מנהל המשפחה."
            )
            return build_empty_ok_response()

        if user_state and user_state.get("action") == "join_family_admin_phone":
            admin_phone = normalize_admin_phone_input(raw_message)
            admin_user = find_admin_by_phone(db, admin_phone)

            if not admin_user:
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "לא נמצא מנהל עם המספר הזה."
                )
                return build_empty_ok_response()

            if admin_user.phone == user.phone:
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "אי אפשר לשלוח בקשה לעצמך."
                )
                return build_empty_ok_response()

            join_request = create_join_request(db, user, admin_user)
            clear_user_state(sender)

            background_tasks.add_task(
                reply_message,
                sender,
                "📨 בקשה נשלחה למנהל. מחכה לאישור."
            )

            set_user_state(
                admin_user.phone,
                {
                    "action": "approve_join_request",
                    "join_request_id": join_request.id,
                }
            )

            background_tasks.add_task(
                reply_message,
                admin_user.phone,
                f"""👤 בקשת הצטרפות חדשה
מהמספר: {user.phone}

השב:
1 - אשר
2 - דחה"""
            )

            return build_empty_ok_response()

        if user_state and user_state.get("action") == "onboarding_choice":
            if message == "1":
                set_user_state(sender, {"action": "create_family_name"})
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "מה שם המשפחה?"
                )
                return build_empty_ok_response()

            if message == "2":
                set_user_state(sender, {"action": "join_family_admin_phone"})
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "📱 שלח מספר טלפון של מנהל (למשל: 0501234567)"
                )
                return build_empty_ok_response()

        set_user_state(sender, {"action": "onboarding_choice"})
        background_tasks.add_task(
            reply_message,
            sender,
            "ברוך הבא 👋\n1 לפתוח משפחה\n2 להצטרף"
        )
        return build_empty_ok_response()

    # ===============================
    # מעבר בין סביבות (ראשית / טיול)
    # ===============================
    if command == "env_main":
        clear_user_state(sender)
        if not active_trip:
            background_tasks.add_task(reply_message, sender, "🏠 אין טיול פעיל כרגע, אתה כבר בסביבה הראשית.")
            return build_empty_ok_response()

        set_user_env(db, user.id, active_trip, to_main=True)
        env_ctx["prefix"] = ""
        background_tasks.add_task(
            reply_buttons,
            sender,
            f"🏠 עברת לסביבה הראשית.\nרשומות חדשות יירשמו בתקציב הרגיל ולא בטיול '{active_trip.name}'.",
            [ENV_TRIP_BUTTON],
        )
        return build_empty_ok_response()

    if command == "env_trip":
        clear_user_state(sender)
        if not active_trip:
            background_tasks.add_task(
                reply_message,
                sender,
                "אין טיול פעיל כרגע.\nלפתיחת טיול שלח 'טיול חדש'."
            )
            return build_empty_ok_response()

        set_user_env(db, user.id, active_trip, to_main=False)
        env_ctx["prefix"] = format_trip_prefix(active_trip)
        background_tasks.add_task(
            reply_buttons,
            sender,
            "חזרת לסביבת הטיול. רשומות חדשות יירשמו בטיול.",
            [ENV_MAIN_BUTTON],
        )
        return build_empty_ok_response()

    # ===============================
    # טיול - סיכום / פתיחה
    # ===============================
    if command == "trip":
        clear_user_state(sender)
        if active_trip:
            # בסביבה הראשית אין סימון בראש ההודעה, אז שם הטיול מופיע בכותרת
            summary_text = format_trip_summary(get_trip_summary(db, active_trip), include_name=not env_trip)
            button = ENV_MAIN_BUTTON if env_trip else ENV_TRIP_BUTTON
            background_tasks.add_task(reply_buttons, sender, summary_text, [button])
            return build_empty_ok_response()

        upcoming = [t for t in list_trips(db, family.id) if t.start_date > today_local()]
        if upcoming:
            lines = ["✈️ טיולים קרובים", ""]
            for t in sorted(upcoming, key=lambda t: t.start_date):
                lines.append(f"• {t.name} · {format_date_short(t.start_date)}–{format_date_short(t.end_date)}")
            lines.append("")
            lines.append("לפתיחת טיול נוסף שלח 'טיול חדש'.")
            background_tasks.add_task(reply_message, sender, "\n".join(lines))
            return build_empty_ok_response()

        command = "trip_new"

    if command == "trip_new":
        set_user_state(sender, {"action": "trip_add_name"})
        background_tasks.add_task(
            reply_message,
            sender,
            "✈️ טיול חדש!\nאיך לקרוא לטיול? (למשל: בודפשט)"
        )
        return build_empty_ok_response()

    if user_state and user_state.get("action") == "trip_add_name":
        name = raw_message.strip()
        if not name:
            background_tasks.add_task(reply_message, sender, "✈️ שלח שם לטיול.")
            return build_empty_ok_response()

        set_user_state(sender, {"action": "trip_add_dates", "name": name[:60]})
        background_tasks.add_task(
            reply_message,
            sender,
            "📅 מתי הטיול? שלח תאריך התחלה וסיום.\nלמשל: 16/12-21/12"
        )
        return build_empty_ok_response()

    if user_state and user_state.get("action") == "trip_add_dates":
        parsed_dates = parse_trip_dates(raw_message)
        if not parsed_dates:
            background_tasks.add_task(
                reply_message,
                sender,
                "📅 לא הבנתי את התאריכים. שלח למשל: 16/12-21/12 (התחלה ואז סיום)"
            )
            return build_empty_ok_response()

        start_date, end_date = parsed_dates
        state_data = dict(user_state)
        state_data["action"] = "trip_add_budget"
        state_data["start_date"] = start_date.isoformat()
        state_data["end_date"] = end_date.isoformat()
        set_user_state(sender, state_data)

        background_tasks.add_task(
            reply_message,
            sender,
            "💰 מה התקציב לטיול בשקלים? (מספר בלבד, או 'דלג' בלי תקציב)"
        )
        return build_empty_ok_response()

    if user_state and user_state.get("action") == "trip_add_budget":
        from datetime import date as _date

        if message in ["דלג", "בלי", "אין", "ללא", "skip", "0"]:
            budget = None
        else:
            budget = parse_budget(raw_message)
            if budget is None:
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "לא הבנתי את התקציב. שלח מספר בלבד, למשל: 3000, או 'דלג'."
                )
                return build_empty_ok_response()

        trip = create_trip(
            db,
            family_id=family.id,
            name=user_state["name"],
            start_date=_date.fromisoformat(user_state["start_date"]),
            end_date=_date.fromisoformat(user_state["end_date"]),
            budget=budget,
            created_by_user_id=user.id,
        )
        clear_user_state(sender)

        new_env = get_env_info(db, user.id, family.id)
        is_active_now = new_env["env_trip"] is not None and new_env["env_trip"].id == trip.id
        env_ctx["prefix"] = format_trip_prefix(new_env["env_trip"]) if new_env["env_trip"] else ""

        background_tasks.add_task(
            reply_message,
            sender,
            format_trip_created_message(trip, is_active_now=is_active_now)
        )
        return build_empty_ok_response()

    # ===============================
    # מחיקה - בחירת מספרים
    # ===============================
    if user_state and user_state.get("action") == "delete_select":
        transaction_ids = user_state.get("transaction_ids", [])

        parts = message.replace(",", " ").split()
        selected_indexes = []

        for p in parts:
            if p.isdigit():
                selected_indexes.append(int(p) - 1)

        if not selected_indexes:
            background_tasks.add_task(
                reply_message,
                sender,
                "🗑️ שלח מספר רשומה או כמה מספרים למחיקה."
            )
            return build_empty_ok_response()

        deleted = []

        for index in selected_indexes:
            if 0 <= index < len(transaction_ids):
                transaction_id = transaction_ids[index]
                t = delete_transaction_by_id(db, transaction_id)

                if t:
                    amount = format_short_amount(t.amount)
                    description = t.description if t.description else "ללא תיאור"
                    deleted.append(f"{description} — {amount} ₪")

        clear_user_state(sender)

        background_tasks.add_task(
            reply_message,
            sender,
            format_deleted_transactions_message(deleted)
        )
        return build_empty_ok_response()

    # ===============================
    # סיכום - מחכים לחודש
    # ===============================
    if user_state and user_state.get("action") == "awaiting_summary_month":
        parsed_month = parse_month_input(message)

        if not parsed_month:
            background_tasks.add_task(
                reply_message,
                sender,
                "📅 לא הבנתי את החודש. שלח למשל: 3/2026 או מרץ 2026"
            )
            return build_empty_ok_response()

        month, year = parsed_month
        summary = get_month_summary(db, month, year, family.id)

        clear_user_state(sender)

        formatted_summary = format_summary_for_whatsapp_short(summary)
        magic_link = create_magic_link(
            user_id=user.id,
            family_id=family.id,
        )

        background_tasks.add_task(reply_message, sender, formatted_summary)
        background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
        return build_empty_ok_response()

    # ===============================
    # עדכון - בחירת רשומה
    # ===============================
    if user_state and user_state.get("action") == "update_select":
        if not message.isdigit():
            background_tasks.add_task(reply_message, sender, "✏️ שלח מספר רשומה לעדכון, או 'ביטול' לביטול.")
            return build_empty_ok_response()

        selected_index = int(message) - 1
        transaction_ids = user_state.get("transaction_ids", [])

        if selected_index < 0 or selected_index >= len(transaction_ids):
            background_tasks.add_task(reply_message, sender, "המספר לא תקין. נסה שוב או שלח 'ביטול'.")
            return build_empty_ok_response()

        transaction_id = transaction_ids[selected_index]
        transaction = db.query(Transaction).filter(Transaction.id == transaction_id).first()

        if not transaction:
            clear_user_state(sender)
            background_tasks.add_task(reply_message, sender, "לא נמצאה הרשומה.")
            return build_empty_ok_response()

        set_user_state(sender, {"action": "update_field_select", "transaction_id": transaction_id})
        background_tasks.add_task(
            reply_message,
            sender,
            f"✏️ {transaction.description} — {format_short_amount(transaction.amount)} ₪\n\nמה לשנות?\n1. שם\n2. מחיר\n3. קטגוריה"
        )
        return build_empty_ok_response()

    # ===============================
    # עדכון - בחירת שדה
    # ===============================
    if user_state and user_state.get("action") == "update_field_select":
        transaction_id = user_state.get("transaction_id")
        transaction = db.query(Transaction).filter(Transaction.id == transaction_id).first()

        if not transaction:
            clear_user_state(sender)
            background_tasks.add_task(reply_message, sender, "לא נמצאה הרשומה.")
            return build_empty_ok_response()

        if message in ["1", "שם", "שנה שם", "תיאור"]:
            field = "description"
            prompt = "✏️ שלח את השם החדש:"
        elif message in ["2", "מחיר", "סכום", "כמה"]:
            field = "amount"
            prompt = "💰 שלח את המחיר החדש (מספר בלבד):"
        elif message in ["3", "קטגוריה", "סוג"]:
            field = "category"
            categories_list = "\n".join([f"{i+1}. {cat}" for i, cat in enumerate(ALLOWED_CATEGORIES)])
            prompt = f"📂 בחר קטגוריה (שלח מספר):\n{categories_list}"
        else:
            background_tasks.add_task(reply_message, sender, "שלח 1 לשם, 2 למחיר, 3 לקטגוריה — או 'ביטול'.")
            return build_empty_ok_response()

        set_user_state(sender, {"action": "update_field_value", "transaction_id": transaction_id, "field": field})
        background_tasks.add_task(reply_message, sender, prompt)
        return build_empty_ok_response()

    # ===============================
    # עדכון - קבלת הערך החדש
    # ===============================
    if user_state and user_state.get("action") == "update_field_value":
        transaction_id = user_state.get("transaction_id")
        field = user_state.get("field")
        transaction = db.query(Transaction).filter(Transaction.id == transaction_id).first()

        if not transaction:
            clear_user_state(sender)
            background_tasks.add_task(reply_message, sender, "לא נמצאה הרשומה.")
            return build_empty_ok_response()

        if field == "description":
            transaction.description = raw_message.strip()

        elif field == "amount":
            import re as _re
            cleaned = _re.sub(r"[^\d.]", "", raw_message)
            try:
                transaction.amount = float(cleaned)
            except Exception:
                background_tasks.add_task(reply_message, sender, "לא הבנתי את המחיר. שלח מספר בלבד, למשל: 85")
                return build_empty_ok_response()

        elif field == "category":
            if message.isdigit():
                idx = int(message) - 1
                if 0 <= idx < len(ALLOWED_CATEGORIES):
                    transaction.category = ALLOWED_CATEGORIES[idx]
                else:
                    background_tasks.add_task(reply_message, sender, f"מספר לא תקין. שלח מספר בין 1 ל-{len(ALLOWED_CATEGORIES)}.")
                    return build_empty_ok_response()
            else:
                matched = next((cat for cat in ALLOWED_CATEGORIES if raw_message.strip() in cat or cat in raw_message.strip()), None)
                if matched:
                    transaction.category = matched
                else:
                    categories_list = "\n".join([f"{i+1}. {cat}" for i, cat in enumerate(ALLOWED_CATEGORIES)])
                    background_tasks.add_task(reply_message, sender, f"לא זיהיתי קטגוריה. שלח מספר:\n{categories_list}")
                    return build_empty_ok_response()

            transaction.type = "income" if transaction.category in INCOME_CATEGORIES else "expense"

        db.commit()
        remember_transaction_choice(
            db=db,
            user_id=user.id,
            family_id=family.id,
            original_text=transaction.original_text,
            description=transaction.description,
            category=transaction.category,
            tx_type=transaction.type,
        )
        clear_user_state(sender)
        background_tasks.add_task(reply_message, sender, format_updated_transaction_message(transaction))
        return build_empty_ok_response()

    # ===============================
    # הוראת קבע - תפריט (הוספה / מחיקה)
    # ===============================
    if user_state and user_state.get("action") == "recurring_menu":
        if message in ["הוסף", "הוספה", "חדש", "add", "+"]:
            set_user_state(sender, {"action": "recurring_add_description"})
            background_tasks.add_task(
                reply_message,
                sender,
                "🔁 מה השם של התשלום הקבוע? (למשל: שכירות, ביטוח, ארנונה)"
            )
            return build_empty_ok_response()

        recurring_ids = user_state.get("recurring_ids", [])
        parts = message.replace(",", " ").split()
        selected_indexes = [int(p) - 1 for p in parts if p.isdigit()]

        if not selected_indexes:
            background_tasks.add_task(
                reply_message,
                sender,
                "🔁 שלח מספר הוראת קבע למחיקה, או 'הוסף' להוספת הוראה חדשה."
            )
            return build_empty_ok_response()

        deleted = []
        for index in selected_indexes:
            if 0 <= index < len(recurring_ids):
                r = deactivate_recurring(db, recurring_ids[index])
                if r:
                    amount = format_short_amount(r.amount)
                    deleted.append(f"{r.description} — {amount} ₪")

        clear_user_state(sender)
        background_tasks.add_task(reply_message, sender, format_deleted_recurring_message(deleted))
        return build_empty_ok_response()

    # ===============================
    # הוראת קבע - הוספה: שם
    # ===============================
    if user_state and user_state.get("action") == "recurring_add_description":
        description = raw_message.strip()

        if not description:
            background_tasks.add_task(reply_message, sender, "🔁 שלח שם לתשלום הקבוע.")
            return build_empty_ok_response()

        set_user_state(sender, {"action": "recurring_add_amount", "description": description})
        background_tasks.add_task(reply_message, sender, "💰 כמה זה עולה כל חודש? (מספר בלבד)")
        return build_empty_ok_response()

    # ===============================
    # הוראת קבע - הוספה: סכום
    # ===============================
    if user_state and user_state.get("action") == "recurring_add_amount":
        import re as _re
        cleaned = _re.sub(r"[^\d.]", "", raw_message)

        try:
            amount = float(cleaned)
            if amount <= 0:
                raise ValueError
        except Exception:
            background_tasks.add_task(reply_message, sender, "לא הבנתי את הסכום. שלח מספר בלבד, למשל: 3500")
            return build_empty_ok_response()

        state_data = dict(user_state)
        state_data["action"] = "recurring_add_category"
        state_data["amount"] = amount
        set_user_state(sender, state_data)

        categories_list = "\n".join([f"{i+1}. {cat}" for i, cat in enumerate(ALLOWED_CATEGORIES)])
        background_tasks.add_task(reply_message, sender, f"📂 בחר קטגוריה (שלח מספר):\n{categories_list}")
        return build_empty_ok_response()

    # ===============================
    # הוראת קבע - הוספה: קטגוריה
    # ===============================
    if user_state and user_state.get("action") == "recurring_add_category":
        category = None

        if message.isdigit():
            idx = int(message) - 1
            if 0 <= idx < len(ALLOWED_CATEGORIES):
                category = ALLOWED_CATEGORIES[idx]
        else:
            category = next((cat for cat in ALLOWED_CATEGORIES if raw_message.strip() in cat or cat in raw_message.strip()), None)

        if not category:
            categories_list = "\n".join([f"{i+1}. {cat}" for i, cat in enumerate(ALLOWED_CATEGORIES)])
            background_tasks.add_task(reply_message, sender, f"לא זיהיתי קטגוריה. שלח מספר:\n{categories_list}")
            return build_empty_ok_response()

        state_data = dict(user_state)
        state_data["action"] = "recurring_add_day"
        state_data["category"] = category
        set_user_state(sender, state_data)

        background_tasks.add_task(reply_message, sender, "📅 באיזה יום בחודש לחייב? (מספר בין 1 ל-28)")
        return build_empty_ok_response()

    # ===============================
    # הוראת קבע - הוספה: יום בחודש + יצירה
    # ===============================
    if user_state and user_state.get("action") == "recurring_add_day":
        if not message.isdigit() or not (1 <= int(message) <= 28):
            background_tasks.add_task(reply_message, sender, "שלח מספר יום בין 1 ל-28.")
            return build_empty_ok_response()

        day_of_month = int(message)
        description = user_state.get("description")
        amount = user_state.get("amount")
        category = user_state.get("category")
        tx_type = "income" if category in INCOME_CATEGORIES else "expense"

        recurring = create_recurring(
            db,
            family_id=family.id,
            user_id=user.id,
            description=description,
            amount=amount,
            tx_type=tx_type,
            category=category,
            day_of_month=day_of_month,
        )

        materialized = materialize_recurring_if_due(db, recurring)

        clear_user_state(sender)
        background_tasks.add_task(
            reply_message,
            sender,
            format_added_recurring_message(recurring, materialized_now=materialized is not None)
        )
        return build_empty_ok_response()

    # ===============================
    # פקודת מחיקה
    # ===============================
    if command == "delete":
        transactions = env_transactions()

        if not transactions:
            background_tasks.add_task(
                reply_message,
                sender,
                "📭 אין רשומות בחודש הנוכחי."
            )
            return build_empty_ok_response()

        transaction_ids = [t.id for t in transactions]

        set_user_state(
            sender,
            {
                "action": "delete_select",
                "transaction_ids": transaction_ids,
            }
        )

        formatted = format_transactions_for_whatsapp_short(transactions, title=list_title,
            include_delete_hint=True
        )

        background_tasks.add_task(
            reply_message,
            sender,
            formatted
        )
        return build_empty_ok_response()

    # ===============================
    # פקודת עדכון
    # ===============================
    if command == "update":
        transactions = env_transactions()
        if not transactions:
            background_tasks.add_task(
                reply_message,
                sender,
                "📭 אין רשומות לעדכון."
            )
            return build_empty_ok_response()

        transaction_ids = [t.id for t in transactions]

        set_user_state(
            sender,
            {
                "action": "update_select",
                "transaction_ids": transaction_ids,
            }
        )

        formatted = format_transactions_for_whatsapp_short(transactions, title=list_title)

        background_tasks.add_task(
            reply_message,
            sender,
            f"{formatted}\n\n✏️ שלח את מספר הרשומה לעדכון"
        )
        return build_empty_ok_response()

    # ===============================
    # רשימת רשומות חודש נוכחי
    # ===============================
    if command == "list":
        transactions = env_transactions()
        formatted = format_transactions_for_whatsapp_short(transactions, title=list_title)

        magic_link = create_magic_link(
            user_id=user.id,
            family_id=family.id,
        )

        background_tasks.add_task(reply_message, sender, formatted)
        background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
        return build_empty_ok_response()

    # ===============================
    # פקודת סיכום
    # ===============================
    if command == "summary" and env_trip and not parse_month_input(raw_message):
        background_tasks.add_task(
            reply_buttons,
            sender,
            format_trip_summary(get_trip_summary(db, env_trip)),
            [ENV_MAIN_BUTTON],
        )
        return build_empty_ok_response()

    if command == "summary":
        from datetime import datetime as _dt
        parsed_month = parse_month_input(raw_message)
        if parsed_month:
            month, year = parsed_month
        else:
            now = _dt.utcnow()
            month, year = now.month, now.year

        summary = get_month_summary(db, month, year, family.id)
        formatted_summary = format_summary_for_whatsapp_short(summary)
        magic_link = create_magic_link(user_id=user.id, family_id=family.id)

        background_tasks.add_task(reply_message, sender, f"{formatted_summary}\n\n💡 לחודש אחר שלח: סיכום 3/2025")
        background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
        return build_empty_ok_response()

    # ===============================
    # פקודת אתר
    # ===============================
    if command == "site":
        magic_link = create_magic_link(
            user_id=user.id,
            family_id=family.id,
        )

        background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
        return build_empty_ok_response()

    # ===============================
    # פקודת עזרה
    # ===============================
    if command == "help":
        guide_link = create_magic_link(
            user_id=user.id,
            family_id=family.id,
            redirect_to="/guide",
        )
        background_tasks.add_task(
            reply_message,
            sender,
            format_help_message()
        )
        background_tasks.add_task(
            reply_cta,
            sender,
            "פתח את מדריך ההתחלה 👇",
            guide_link,
        )
        return build_empty_ok_response()

    # ===============================
    # פקודת הוראת קבע
    # ===============================
    if command == "recurring":
        recurring_list = get_active_recurring(db, family.id)

        if recurring_list:
            recurring_ids = [r.id for r in recurring_list]
            set_user_state(sender, {"action": "recurring_menu", "recurring_ids": recurring_ids})
            formatted = format_recurring_for_whatsapp(recurring_list)
            background_tasks.add_task(
                reply_message,
                sender,
                f"{formatted}\n\n➕ שלח 'הוסף' להוספת הוראת קבע חדשה\n🗑️ שלח מספר למחיקה"
            )
        else:
            set_user_state(sender, {"action": "recurring_add_description"})
            background_tasks.add_task(
                reply_message,
                sender,
                "📭 אין לך עדיין הוראות קבע.\n\n🔁 מה השם של התשלום הקבוע? (למשל: שכירות, ביטוח, ארנונה)"
            )

        return build_empty_ok_response()

    def trip_budget_line() -> str:
        trip_summary = get_trip_summary(db, env_trip)
        if trip_summary["remaining"] is not None:
            remaining = round(trip_summary["remaining"], 2)
            if remaining >= 0:
                return f"🟢 נשאר בתקציב הטיול: {format_short_amount(remaining)} ₪"
            return f"🔴 חריגה מתקציב הטיול: {format_short_amount(-remaining)} ₪"
        return f"✈️ סה״כ בטיול: {format_short_amount(round(trip_summary['expenses_total'], 2))} ₪"

    def send_added_reply(added_text: str) -> None:
        if env_trip:
            added_text += f"\n{trip_budget_line()}"
            background_tasks.add_task(reply_buttons, sender, added_text, [ENV_MAIN_BUTTON])
        elif active_trip:
            background_tasks.add_task(reply_buttons, sender, added_text, [ENV_TRIP_BUTTON])
        else:
            background_tasks.add_task(reply_message, sender, added_text)

    # ===============================
    # כמה רשומות בהודעה אחת: "ארומה 20 סופר 30" או שורה לכל רשומה
    # ===============================
    entries = split_text_entries(raw_message)
    if len(entries) > 1:
        added_lines = []
        skipped = []
        for entry in entries:
            entry_result = parse_text_entry(entry)
            if entry_result["amount"] <= 0:
                skipped.append(entry)
                continue
            parsed_entry = add_transaction_from_text(
                db,
                entry,
                user_id=user.id,
                family_id=family.id,
                user_phone=user.phone,
                base_result=entry_result,
                trip_id=env_trip.id if env_trip else None,
            )
            added_lines.append(format_added_transaction_message(parsed_entry))

        if not added_lines:
            background_tasks.add_task(
                reply_message,
                sender,
                "🤔 לא מצאתי סכומים בהודעה. כתוב כל רשומה עם סכום, למשל: ארומה 20 סופר 30"
            )
            return build_empty_ok_response()

        reply_lines = list(added_lines)
        if len(added_lines) > 1:
            reply_lines.insert(0, f"נוספו {len(added_lines)} רשומות:")
        if skipped:
            reply_lines.append("")
            reply_lines.append("⚠️ לא נוסף, חסר סכום: " + ", ".join(skipped))
        send_added_reply("\n".join(reply_lines))
        return build_empty_ok_response()

    # ===============================
    # הוספת רשומה - memory -> rule-based -> AI
    # ===============================
    base_result = parse_text_entry(raw_message)

    # אם אין סכום בכלל - נבדוק אם זו פקודה או רשומה חסרה
    if base_result["amount"] <= 0 and agent_service.is_enabled():
        background_tasks.add_task(
            handle_agent_question,
            reply_message,
            sender,
            user.id,
            family.id,
            env_trip.id if env_trip else None,
            raw_message,
        )
        return build_empty_ok_response()

    if base_result["amount"] <= 0:
        intent = classify_message_intent(raw_message)
        print("=== MESSAGE INTENT ===", intent)

        if intent == "summary" and env_trip:
            background_tasks.add_task(
                reply_buttons,
                sender,
                format_trip_summary(get_trip_summary(db, env_trip)),
                [ENV_MAIN_BUTTON],
            )
            return build_empty_ok_response()

        if intent == "summary":
            from datetime import datetime as _dt
            now = _dt.utcnow()
            summary = get_month_summary(db, now.month, now.year, family.id)
            formatted_summary = format_summary_for_whatsapp_short(summary)
            magic_link = create_magic_link(user_id=user.id, family_id=family.id)

            background_tasks.add_task(reply_message, sender, f"{formatted_summary}\n\n💡 לחודש אחר שלח: סיכום 3/2025")
            background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
            return build_empty_ok_response()

        if intent == "list":
            transactions = env_transactions()
            formatted = format_transactions_for_whatsapp_short(transactions, title=list_title)

            magic_link = create_magic_link(
                user_id=user.id,
                family_id=family.id,
            )

            background_tasks.add_task(reply_message, sender, formatted)
            background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
            return build_empty_ok_response()

        if intent == "site":
            magic_link = create_magic_link(
                user_id=user.id,
                family_id=family.id,
            )

            background_tasks.add_task(reply_cta, sender, "לחץ להיכנס לאתר 👇", magic_link)
            return build_empty_ok_response()

        if intent == "help":
            guide_link = create_magic_link(
                user_id=user.id,
                family_id=family.id,
                redirect_to="/guide",
            )
            background_tasks.add_task(
                reply_message,
                sender,
                format_help_message()
            )
            background_tasks.add_task(
                reply_cta,
                sender,
                "פתח את מדריך ההתחלה 👇",
                guide_link,
            )
            return build_empty_ok_response()

        if intent == "delete":
            transactions = env_transactions()

            if not transactions:
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "📭 אין רשומות בחודש הנוכחי."
                )
                return build_empty_ok_response()

            transaction_ids = [t.id for t in transactions]

            set_user_state(
                sender,
                {
                    "action": "delete_select",
                    "transaction_ids": transaction_ids,
                }
            )

            formatted = format_transactions_for_whatsapp_short(transactions, title=list_title,
                include_delete_hint=True
            )

            background_tasks.add_task(
                reply_message,
                sender,
                formatted
            )
            return build_empty_ok_response()

        if intent == "update":
            transactions = env_transactions()
            if not transactions:
                background_tasks.add_task(
                    reply_message,
                    sender,
                    "📭 אין רשומות לעדכון."
                )
                return build_empty_ok_response()

            transaction_ids = [t.id for t in transactions]

            set_user_state(
                sender,
                {
                    "action": "update_select",
                    "transaction_ids": transaction_ids,
                }
            )

            formatted = format_transactions_for_whatsapp_short(transactions, title=list_title)

            background_tasks.add_task(
                reply_message,
                sender,
                f"{formatted}\n\n✏️ שלח את מספר הרשומה לעדכון"
            )
            return build_empty_ok_response()

        if intent == "add_transaction_incomplete":
            background_tasks.add_task(
                reply_message,
                sender,
                "הכנס רשומה מחדש כולל מחיר."
            )
            return build_empty_ok_response()

        background_tasks.add_task(
            reply_message,
            sender,
            "🤔 לא הבנתי. שלח 'עזרה' לפקודות."
        )
        return build_empty_ok_response()

    parsed_result = add_transaction_from_text(
        db,
        raw_message,
        user_id=user.id,
        family_id=family.id,
        user_phone=user.phone,
        base_result=base_result,
        trip_id=env_trip.id if env_trip else None,
    )

    send_added_reply(format_added_transaction_message(parsed_result))

    return build_empty_ok_response()


# ===============================
# סוכן השיחה
# ===============================
AGENT_QUOTA_USER_TEXT = (
    "⏳ הגענו למכסת השאלות היומית לעוזר. ביקשתי מהמנהל להוסיף עוד.\n"
    "בינתיים אפשר להמשיך לרשום הוצאות כרגיל, ולהשתמש ב'סיכום', 'הצג' ו'אתר'."
)
AGENT_BUDGET_USER_TEXT = (
    "⏳ העוזר הגיע לתקרת התקציב החודשית ויחזור בתחילת החודש הבא.\n"
    "בינתיים אפשר להמשיך לרשום הוצאות כרגיל, ולהשתמש ב'סיכום', 'הצג' ו'אתר'."
)
AGENT_ERROR_USER_TEXT = "😕 לא הצלחתי לענות כרגע. נסה שוב עוד רגע, או שלח 'עזרה' לפקודות."


def _agent_worker(user_id: int, family_id: int, env_trip_id, question: str) -> dict:
    """רץ ב-thread נפרד: בודק מכסה ותקציב, ושואל את הסוכן."""
    from app.db.models import Family, Trip

    db = SessionLocal()
    try:
        reservation = agent_limits.reserve_question(db)
        usage = reservation["usage"]
        result = {
            "status": reservation["status"],
            "notify_admin": reservation["notify_admin"],
            "questions": usage.questions_count,
            "allowance": agent_limits.daily_allowance(usage),
            "month_cost": agent_limits.month_cost(db),
            "answer": None,
        }
        if reservation["status"] != "ok":
            return result

        user = db.query(User).filter(User.id == user_id).first()
        family = db.query(Family).filter(Family.id == family_id).first()
        env_trip = db.query(Trip).filter(Trip.id == env_trip_id).first() if env_trip_id else None

        answer = agent_service.answer_question(db, user, family, env_trip, question)
        if answer is None:
            agent_limits.release_question(db)
        result["answer"] = answer
        return result
    finally:
        db.close()


async def notify_admin_quota(admin_phone: str, questions: int, allowance: int) -> None:
    body = (
        f"🤖 העוזר בוואטסאפ ענה היום על {questions} שאלות והגיע למכסה ({allowance}).\n"
        f"להוסיף עוד {agent_limits.EXTRA_STEP} שאלות להיום?"
    )
    sent = await send_whatsapp_buttons(
        admin_phone, body, [AGENT_QUOTA_ADD_BUTTON, AGENT_QUOTA_NO_BUTTON]
    )
    if sent is False:
        # WhatsApp מאפשר הודעה חופשית רק תוך 24 שעות מההודעה האחרונה של הנמען.
        # מחוץ לחלון הזה אפשר לשלוח רק תבנית מאושרת.
        await send_whatsapp_template(admin_phone)


async def send_whatsapp_template(to_number: str) -> None:
    template_name = os.getenv("AGENT_ADMIN_TEMPLATE", "").strip()
    if not template_name:
        print("=== AGENT ADMIN REQUEST NOT DELIVERED: no AGENT_ADMIN_TEMPLATE set ===")
        return
    if not META_ACCESS_TOKEN or not META_PHONE_NUMBER_ID:
        return

    digits = "".join(ch for ch in to_number if ch.isdigit())
    url = f"https://graph.facebook.com/v22.0/{META_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": os.getenv("AGENT_ADMIN_TEMPLATE_LANG", "he")},
        },
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(url, headers=headers, json=payload)
            print("=== META TEMPLATE STATUS ===", response.status_code)
            response.raise_for_status()
    except Exception as e:
        print(f"Failed to send template to {digits}: {e}")


async def notify_admin_budget(admin_phone: str, month_cost: float) -> None:
    await send_whatsapp_message(
        admin_phone,
        f"🤖 העוזר בוואטסאפ הגיע לתקרת התקציב החודשית "
        f"(${month_cost:.2f} מתוך ${agent_limits.MONTHLY_BUDGET_USD:.2f}) והפסיק לענות עד סוף החודש.",
    )


async def handle_agent_question(reply, sender: str, user_id: int, family_id: int, env_trip_id, question: str) -> None:
    try:
        result = await asyncio.to_thread(_agent_worker, user_id, family_id, env_trip_id, question)
    except Exception as e:
        print(f"=== AGENT FAILED === {type(e).__name__}: {e}")
        await reply(sender, AGENT_ERROR_USER_TEXT)
        return

    admin_phone = agent_limits.get_admin_phone()

    if result["status"] == "quota":
        await reply(sender, AGENT_QUOTA_USER_TEXT)
        if result["notify_admin"] and admin_phone:
            await notify_admin_quota(admin_phone, result["questions"], result["allowance"])
        return

    if result["status"] == "budget":
        await reply(sender, AGENT_BUDGET_USER_TEXT)
        if result["notify_admin"] and admin_phone:
            await notify_admin_budget(admin_phone, result["month_cost"])
        return

    await reply(sender, result["answer"] or AGENT_ERROR_USER_TEXT)

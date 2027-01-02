"""מגבלות לסוכן השיחה: מכסת שאלות יומית לכל המשתמשים יחד ותקרת תקציב חודשית.

- כל יום (לפי שעון ישראל) יש AGENT_DAILY_LIMIT שאלות לסוכן, ברירת מחדל 100, לכל המשתמשים יחד.
- אחרי שהמכסה נגמרת, נשלחת בקשה למנהל (AGENT_ADMIN_PHONE). כל אישור שלו מוסיף
  AGENT_EXTRA_STEP שאלות (ברירת מחדל 100) לאותו יום.
- אם העלות החודשית הגיעה ל-AGENT_MONTHLY_BUDGET_USD (ברירת מחדל 5$), הסוכן מפסיק לענות
  עד תחילת החודש הבא. העלות מחושבת מספירת הטוקנים שמחזיר ה-API.
"""

import os
from datetime import date
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import AgentDailyUsage
from app.services.trip_service import today_local

DAILY_LIMIT = int(os.getenv("AGENT_DAILY_LIMIT", "100"))
EXTRA_STEP = int(os.getenv("AGENT_EXTRA_STEP", "100"))
MONTHLY_BUDGET_USD = float(os.getenv("AGENT_MONTHLY_BUDGET_USD", "5"))

# מחירי Claude Haiku 5.5 לכל מיליון טוקנים (עד 100K טוקנים לבקשה)
PRICE_INPUT_PER_MTOK = float(os.getenv("AGENT_PRICE_INPUT_PER_MTOK", "0.10"))
PRICE_OUTPUT_PER_MTOK = float(os.getenv("AGENT_PRICE_OUTPUT_PER_MTOK", "0.50"))
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.1


def get_admin_phone() -> Optional[str]:
    """מספר המנהל מהגדרות הסביבה, בפורמט של ה-DB (whatsapp:+972...)."""
    raw = os.getenv("AGENT_ADMIN_PHONE", "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None
    if digits.startswith("0"):
        digits = "972" + digits[1:]
    if not digits.startswith("972"):
        digits = "972" + digits
    return f"whatsapp:+{digits}"


def _get_or_create_day(db: Session, day: Optional[date] = None) -> AgentDailyUsage:
    day = day or today_local()
    row = db.query(AgentDailyUsage).filter(AgentDailyUsage.day == day).first()
    if row is None:
        row = AgentDailyUsage(day=day, questions_count=0, extra_quota=0, cost_usd=0.0)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def daily_allowance(row: AgentDailyUsage) -> int:
    return DAILY_LIMIT + (row.extra_quota or 0)


def month_cost(db: Session, today: Optional[date] = None) -> float:
    today = today or today_local()
    first = today.replace(day=1)
    total = (
        db.query(func.coalesce(func.sum(AgentDailyUsage.cost_usd), 0.0))
        .filter(AgentDailyUsage.day >= first, AgentDailyUsage.day <= today)
        .scalar()
    )
    return float(total or 0.0)


def budget_notice_sent_this_month(db: Session, today: Optional[date] = None) -> bool:
    today = today or today_local()
    first = today.replace(day=1)
    return (
        db.query(AgentDailyUsage)
        .filter(
            AgentDailyUsage.day >= first,
            AgentDailyUsage.day <= today,
            AgentDailyUsage.budget_notice_sent.is_(True),
        )
        .first()
        is not None
    )


def reserve_question(db: Session) -> dict:
    """בודק אם מותר לשאול את הסוכן עכשיו, ואם כן סופר את השאלה.

    מחזיר {"status": "ok" | "quota" | "budget", "notify_admin": bool, "usage": row}.
    notify_admin=True רק בפעם הראשונה שהמכסה נגמרת, עד שהמנהל עונה.
    """
    row = _get_or_create_day(db)

    if month_cost(db) >= MONTHLY_BUDGET_USD:
        notify = not budget_notice_sent_this_month(db)
        if notify:
            row.budget_notice_sent = True
            db.commit()
        return {"status": "budget", "notify_admin": notify, "usage": row}

    if row.questions_count >= daily_allowance(row):
        notify = not row.admin_request_pending
        if notify:
            row.admin_request_pending = True
            db.commit()
        return {"status": "quota", "notify_admin": notify, "usage": row}

    row.questions_count += 1
    db.commit()
    return {"status": "ok", "notify_admin": False, "usage": row}


def release_question(db: Session) -> None:
    """מחזיר שאלה למכסה כשהסוכן לא ענה בכלל (למשל שגיאת רשת)."""
    row = _get_or_create_day(db)
    if row.questions_count > 0:
        row.questions_count -= 1
        db.commit()


def usage_cost_usd(usage) -> float:
    """עלות קריאה אחת לפי שדה usage בתשובה של ה-API."""
    input_tokens = getattr(usage, "input_tokens", 0) or 0
    output_tokens = getattr(usage, "output_tokens", 0) or 0
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0

    input_cost = (
        input_tokens
        + cache_write * CACHE_WRITE_MULTIPLIER
        + cache_read * CACHE_READ_MULTIPLIER
    ) * PRICE_INPUT_PER_MTOK / 1_000_000
    output_cost = output_tokens * PRICE_OUTPUT_PER_MTOK / 1_000_000
    return input_cost + output_cost


def record_cost(db: Session, cost_usd: float) -> None:
    row = _get_or_create_day(db)
    row.cost_usd = (row.cost_usd or 0.0) + cost_usd
    db.commit()


def grant_extra_quota(db: Session) -> AgentDailyUsage:
    row = _get_or_create_day(db)
    row.extra_quota = (row.extra_quota or 0) + EXTRA_STEP
    row.admin_request_pending = False
    db.commit()
    db.refresh(row)
    return row


def decline_extra_quota(db: Session) -> AgentDailyUsage:
    row = _get_or_create_day(db)
    # נשאר True כדי שלא תישלח בקשה נוספת היום; המנהל עדיין יכול לאשר ידנית
    row.admin_request_pending = True
    db.commit()
    return row


def usage_status(db: Session) -> dict:
    row = _get_or_create_day(db)
    return {
        "questions": row.questions_count,
        "allowance": daily_allowance(row),
        "month_cost": month_cost(db),
        "budget": MONTHLY_BUDGET_USD,
    }

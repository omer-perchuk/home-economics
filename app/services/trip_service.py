"""מצב טיול: טיול עם תאריכים ותקציב נפרד.

בתאריכי הטיול כל רשומה חדשה נרשמת לטיול כברירת מחדל ("סביבת הטיול").
כל משתמש יכול לעבור לסביבה הראשית ובחזרה; הבחירה נשמרת ב-UserTripMode.
"""

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.db.models import Transaction, Trip, UserTripMode

try:
    from zoneinfo import ZoneInfo

    LOCAL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:  # אין tzdata במערכת
    LOCAL_TZ = None


def today_local() -> date:
    if LOCAL_TZ is None:
        return datetime.utcnow().date()
    return datetime.now(LOCAL_TZ).date()


# ===============================
# שליפה
# ===============================
def get_active_trip(db: Session, family_id: int, on_date: Optional[date] = None) -> Optional[Trip]:
    """הטיול שהתאריך (ברירת מחדל: היום) נופל בתוכו. אם יש כמה, זה שהתחיל אחרון."""
    on_date = on_date or today_local()
    return (
        db.query(Trip)
        .filter(
            Trip.family_id == family_id,
            Trip.start_date <= on_date,
            Trip.end_date >= on_date,
        )
        .order_by(Trip.start_date.desc(), Trip.id.desc())
        .first()
    )


def get_trip(db: Session, trip_id: int, family_id: int) -> Optional[Trip]:
    return db.query(Trip).filter(Trip.id == trip_id, Trip.family_id == family_id).first()


def list_trips(db: Session, family_id: int):
    return (
        db.query(Trip)
        .filter(Trip.family_id == family_id)
        .order_by(Trip.start_date.desc(), Trip.id.desc())
        .all()
    )


def get_trip_transactions(db: Session, trip_id: int):
    return (
        db.query(Transaction)
        .filter(Transaction.trip_id == trip_id)
        .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        .all()
    )


# ===============================
# סביבה פעילה למשתמש
# ===============================
def get_env_info(db: Session, user_id: int, family_id: int) -> dict:
    """מחזיר {"active_trip": Trip|None, "env_trip": Trip|None}.

    env_trip הוא הטיול שאליו נרשמות רשומות חדשות של המשתמש (None = סביבה ראשית).
    """
    active = get_active_trip(db, family_id)
    if not active:
        return {"active_trip": None, "env_trip": None}

    mode = db.query(UserTripMode).filter(UserTripMode.user_id == user_id).first()
    if mode and mode.trip_id == active.id and mode.mode == "main":
        return {"active_trip": active, "env_trip": None}

    return {"active_trip": active, "env_trip": active}


def set_user_env(db: Session, user_id: int, active_trip: Trip, to_main: bool) -> None:
    mode = db.query(UserTripMode).filter(UserTripMode.user_id == user_id).first()

    if to_main:
        if mode is None:
            mode = UserTripMode(user_id=user_id, trip_id=active_trip.id, mode="main")
            db.add(mode)
        else:
            mode.trip_id = active_trip.id
            mode.mode = "main"
            mode.updated_at = datetime.utcnow()
    elif mode is not None:
        db.delete(mode)

    db.commit()


# ===============================
# יצירה / עדכון / מחיקה
# ===============================
def create_trip(
    db: Session,
    family_id: int,
    name: str,
    start_date: date,
    end_date: date,
    budget: Optional[float] = None,
    created_by_user_id: Optional[int] = None,
) -> Trip:
    trip = Trip(
        family_id=family_id,
        name=name.strip(),
        start_date=start_date,
        end_date=end_date,
        budget=budget if budget and budget > 0 else None,
        created_by_user_id=created_by_user_id,
    )
    db.add(trip)
    db.commit()
    db.refresh(trip)
    return trip


def update_trip(
    db: Session,
    trip: Trip,
    name: str,
    start_date: date,
    end_date: date,
    budget: Optional[float],
) -> Trip:
    trip.name = name.strip()
    trip.start_date = start_date
    trip.end_date = end_date
    trip.budget = budget if budget and budget > 0 else None
    db.commit()
    db.refresh(trip)
    return trip


def delete_trip(db: Session, trip: Trip) -> int:
    """מוחק את הטיול. הרשומות שלו לא נמחקות: הן עוברות לסביבה הראשית."""
    moved = (
        db.query(Transaction)
        .filter(Transaction.trip_id == trip.id)
        .update({Transaction.trip_id: None}, synchronize_session=False)
    )
    db.query(UserTripMode).filter(UserTripMode.trip_id == trip.id).delete(synchronize_session=False)
    db.delete(trip)
    db.commit()
    return moved


# ===============================
# סיכום
# ===============================
def get_trip_summary(db: Session, trip: Trip) -> dict:
    transactions = get_trip_transactions(db, trip.id)

    expenses_total = sum(t.amount for t in transactions if t.type == "expense")
    income_total = sum(t.amount for t in transactions if t.type == "income")

    categories_map = defaultdict(float)
    for t in transactions:
        if t.type == "expense":
            categories_map[t.category] += t.amount

    categories = [
        {"category": category, "amount": amount}
        for category, amount in categories_map.items()
    ]
    categories.sort(key=lambda x: x["amount"], reverse=True)

    total_days = (trip.end_date - trip.start_date).days + 1
    today = today_local()
    if today < trip.start_date:
        current_day = 0
    elif today > trip.end_date:
        current_day = total_days
    else:
        current_day = (today - trip.start_date).days + 1

    remaining = None
    used_percent = None
    if trip.budget:
        remaining = trip.budget - expenses_total
        used_percent = (expenses_total / trip.budget) * 100

    return {
        **trip_to_dict(trip),
        "expenses_total": expenses_total,
        "income_total": income_total,
        "remaining": remaining,
        "used_percent": used_percent,
        "total_days": total_days,
        "current_day": current_day,
        "categories": categories,
        "transactions_count": len(transactions),
    }


def trip_to_dict(trip: Trip) -> dict:
    today = today_local()
    return {
        "id": trip.id,
        "name": trip.name,
        "start_date": trip.start_date.isoformat(),
        "end_date": trip.end_date.isoformat(),
        "budget": trip.budget,
        "is_active": trip.start_date <= today <= trip.end_date,
        "is_past": trip.end_date < today,
    }


# ===============================
# פענוח טקסט מהבוט
# ===============================
_DATE_RE = r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2}|\d{4}))?"


def _make_date(day: str, month: str, year: Optional[str], default_year: int) -> date:
    y = int(year) if year else default_year
    if y < 100:
        y += 2000
    return date(y, int(month), int(day))


def parse_trip_dates(text: str) -> Optional[tuple]:
    """'16/12-21/12', '16.12.26 - 21.12.26', '30/12 עד 3/1' -> (start, end). None אם לא תקין."""
    matches = re.findall(_DATE_RE, text)
    if len(matches) != 2:
        return None

    today = today_local()
    try:
        start = _make_date(*matches[0], default_year=today.year)
        end_year_default = start.year
        end = _make_date(*matches[1], default_year=end_year_default)
    except ValueError:
        return None

    # "30/12-3/1" בלי שנה: הסוף בשנה הבאה
    if end < start and not matches[1][2]:
        try:
            end = end.replace(year=end.year + 1)
        except ValueError:
            return None

    if end < start:
        return None

    return start, end


def parse_budget(text: str) -> Optional[float]:
    cleaned = re.sub(r"[^\d.]", "", text.replace(",", ""))
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if value > 0 else None


def format_date_short(d: date) -> str:
    return f"{d.day}/{d.month}"

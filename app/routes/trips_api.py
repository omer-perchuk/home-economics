from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Transaction
from app.services.merchant_memory_service import remember_transaction_choice
from app.services.text_entry_service import add_transaction_from_text
from app.services.trip_service import (
    create_trip,
    delete_trip,
    get_env_info,
    get_trip,
    get_trip_summary,
    get_trip_transactions,
    list_trips,
    set_user_env,
    trip_to_dict,
    update_trip,
)
from app.services.whatsapp_format_service import format_added_transaction_message
from app.utils.session_auth import get_current_session

router = APIRouter(prefix="/api", tags=["trips"])


class TripPayload(BaseModel):
    name: str
    start_date: date
    end_date: date
    budget: Optional[float] = None


class EnvPayload(BaseModel):
    env: str  # "main" / "trip"


class TripTextEntry(BaseModel):
    text: str


class TripTransactionCreate(BaseModel):
    description: str
    amount: float
    category: str
    type: str
    date: Optional[date] = None


def _validate(payload: TripPayload):
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="name is required")
    if payload.end_date < payload.start_date:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")


def _get_trip_or_404(db: Session, trip_id: int, family_id: int):
    trip = get_trip(db, trip_id, family_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    return trip


@router.get("/trips")
def api_list_trips(session=Depends(get_current_session), db: Session = Depends(get_db)):
    """כל הטיולים/האירועים של המשפחה, כולל סכום ההוצאות (לרשימה באתר)."""
    return [get_trip_summary(db, t) for t in list_trips(db, session.family_id)]


@router.get("/trips/env")
def api_get_env(session=Depends(get_current_session), db: Session = Depends(get_db)):
    """הסביבה שאליה נרשמות רשומות חדשות של המשתמש (בבוט ובאתר)."""
    info = get_env_info(db, session.user_id, session.family_id)
    active = info["active_trip"]
    return {
        "env": "trip" if info["env_trip"] else "main",
        "active_trip": get_trip_summary(db, active) if active else None,
    }


@router.put("/trips/env")
def api_set_env(
    payload: EnvPayload,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    info = get_env_info(db, session.user_id, session.family_id)
    if not info["active_trip"]:
        return {"env": "main", "active_trip": None}

    set_user_env(db, session.user_id, info["active_trip"], to_main=payload.env != "trip")
    return api_get_env(session=session, db=db)


@router.post("/trips")
def api_create_trip(
    payload: TripPayload,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    _validate(payload)
    trip = create_trip(
        db,
        family_id=session.family_id,
        name=payload.name,
        start_date=payload.start_date,
        end_date=payload.end_date,
        budget=payload.budget,
        created_by_user_id=session.user_id,
    )
    return trip_to_dict(trip)


@router.get("/trips/{trip_id}")
def api_trip_detail(
    trip_id: int,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    trip = _get_trip_or_404(db, trip_id, session.family_id)
    transactions = get_trip_transactions(db, trip.id)
    return {
        "summary": get_trip_summary(db, trip),
        "transactions": [
            {
                "id": t.id,
                "date": t.created_at.strftime("%d/%m") if t.created_at else "",
                "description": t.description,
                "amount": t.amount,
                "category": t.category,
                "type": t.type,
            }
            for t in reversed(transactions)
        ],
    }


@router.put("/trips/{trip_id}")
def api_update_trip(
    trip_id: int,
    payload: TripPayload,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    _validate(payload)
    trip = _get_trip_or_404(db, trip_id, session.family_id)
    trip = update_trip(db, trip, payload.name, payload.start_date, payload.end_date, payload.budget)
    return trip_to_dict(trip)


@router.delete("/trips/{trip_id}")
def api_delete_trip(
    trip_id: int,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    trip = _get_trip_or_404(db, trip_id, session.family_id)
    moved = delete_trip(db, trip)
    return {"message": "Trip deleted", "moved_to_main": moved}


@router.post("/trips/{trip_id}/transactions/from-text")
def api_trip_text_entry(
    trip_id: int,
    data: TripTextEntry,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    trip = _get_trip_or_404(db, trip_id, session.family_id)
    text = data.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="empty text")

    parsed = add_transaction_from_text(
        db,
        text,
        user_id=session.user_id,
        family_id=session.family_id,
        trip_id=trip.id,
    )
    if parsed is None:
        return {"success": False, "message": "לא זיהיתי סכום. נסה למשל: קפה 15"}

    return {
        "success": True,
        "message": format_added_transaction_message(parsed),
        "id": parsed["transaction_id"],
    }


@router.post("/trips/{trip_id}/transactions")
def api_trip_create_transaction(
    trip_id: int,
    data: TripTransactionCreate,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    trip = _get_trip_or_404(db, trip_id, session.family_id)
    tx_date = data.date or datetime.utcnow().date()

    transaction = Transaction(
        original_text=data.description,
        description=data.description,
        amount=data.amount,
        category=data.category,
        type=data.type,
        family_id=session.family_id,
        user_id=session.user_id,
        trip_id=trip.id,
        created_at=datetime(tx_date.year, tx_date.month, tx_date.day),
    )
    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    remember_transaction_choice(
        db=db,
        user_id=session.user_id,
        family_id=session.family_id,
        original_text=transaction.original_text,
        description=transaction.description,
        category=transaction.category,
        tx_type=transaction.type,
    )
    return {"message": "Transaction created", "id": transaction.id}


@router.put("/trips/transactions/{transaction_id}/move")
def api_move_transaction(
    transaction_id: int,
    trip_id: Optional[int] = None,
    session=Depends(get_current_session),
    db: Session = Depends(get_db),
):
    """העברת רשומה לטיול (trip_id) או לסביבה הראשית (בלי trip_id)."""
    transaction = db.query(Transaction).filter(
        Transaction.id == transaction_id,
        Transaction.family_id == session.family_id,
    ).first()
    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if trip_id is not None:
        _get_trip_or_404(db, trip_id, session.family_id)

    transaction.trip_id = trip_id
    db.commit()
    return {"message": "Transaction moved", "trip_id": trip_id}

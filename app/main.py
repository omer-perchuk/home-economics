from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.services.report_service import get_category_summary

from app.db.database import Base, engine, get_db, ensure_schema
from app.db.models import Transaction
from app.db.models import MerchantMemory
from app.db.models import RecurringTransaction
from app.db.login_token import LoginToken
from app.db.user_session import UserSession

from app.routes.whatsapp import router as whatsapp_router
from app.routes.dashboard_api import router as dashboard_api_router
from app.routes.settings_api import router as settings_api_router
from app.routes.auth_api import router as auth_api_router
from app.routes.trips_api import router as trips_api_router

from app.utils.session_auth import get_current_session
from app.services.scheduler_service import start_scheduler

app = FastAPI()


@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    start_scheduler()


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://main.d11fqx2zyfwk68.amplifyapp.com",
        "http://localhost:3000",  # הרצה מקומית (npm run dev)
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(whatsapp_router)
app.include_router(dashboard_api_router)
app.include_router(settings_api_router)
app.include_router(auth_api_router)
app.include_router(trips_api_router)


@app.get("/")
def root():
    return {"message": "Home Economics Bot is running"}


@app.get("/transactions")
def get_transactions(
    session=Depends(get_current_session),
    db: Session = Depends(get_db)
):
    transactions = (
        db.query(Transaction)
        .filter(Transaction.family_id == session.family_id)
        .order_by(Transaction.id.desc())
        .all()
    )

    return [
        {
            "id": t.id,
            "original_text": t.original_text,
            "description": t.description,
            "amount": t.amount,
            "type": t.type,
            "category": t.category,
            "created_at": t.created_at,
        }
        for t in transactions
    ]


@app.get("/report/categories")
def category_report(
    session=Depends(get_current_session),
    db: Session = Depends(get_db)
):
    transactions = (
        db.query(Transaction)
        .filter(Transaction.family_id == session.family_id)
        .all()
    )

    summary = {}

    for t in transactions:
        summary[t.category] = summary.get(t.category, 0) + t.amount

    return summary


@app.get("/api/me")
def get_me(session=Depends(get_current_session)):
    return {
        "user_id": session.user_id,
        "family_id": session.family_id
    }
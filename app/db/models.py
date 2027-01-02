from sqlalchemy import Column, Integer, String, ForeignKey, Boolean, DateTime, Float, Date
from datetime import datetime
from sqlalchemy.orm import relationship

from app.db.database import Base


class Family(Base):
    __tablename__ = "families"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    dashboard_title = Column(String, nullable=False, default="כלכלת הבית")

    users = relationship("User", back_populates="family", cascade="all, delete-orphan")
    transactions = relationship("Transaction", back_populates="family", cascade="all, delete-orphan")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False, unique=True, index=True)

    family_id = Column(Integer, ForeignKey("families.id"), nullable=True)

    is_admin = Column(Boolean, default=False, nullable=False)
    is_approved = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)

    family = relationship("Family", back_populates="users")
    transactions = relationship("Transaction", back_populates="user")


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    original_text = Column(String, nullable=True)
    description = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    type = Column(String, nullable=False)
    category = Column(String, nullable=False)

    family_id = Column(Integer, ForeignKey("families.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    user_phone = Column(String, nullable=True, index=True)
    recurring_id = Column(Integer, ForeignKey("recurring_transactions.id"), nullable=True, index=True)
    # רשומה ששייכת לטיול. None = הסביבה הראשית
    trip_id = Column(Integer, ForeignKey("trips.id"), nullable=True, index=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    family = relationship("Family", back_populates="transactions")
    user = relationship("User", back_populates="transactions")
    recurring = relationship("RecurringTransaction", back_populates="transactions")
    trip = relationship("Trip", back_populates="transactions")


class Trip(Base):
    """טיול עם תקציב נפרד. בין start_date ל-end_date (כולל) הוצאות נרשמות לטיול כברירת מחדל."""
    __tablename__ = "trips"

    id = Column(Integer, primary_key=True, index=True)
    family_id = Column(Integer, ForeignKey("families.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    budget = Column(Float, nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    transactions = relationship("Transaction", back_populates="trip")


class UserTripMode(Base):
    """משתמש שעבר לסביבה הראשית בזמן טיול פעיל. אין שורה = ברירת המחדל (סביבת הטיול)."""
    __tablename__ = "user_trip_modes"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    trip_id = Column(Integer, ForeignKey("trips.id"), nullable=False)
    mode = Column(String, nullable=False, default="main")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class RecurringTransaction(Base):
    __tablename__ = "recurring_transactions"

    id = Column(Integer, primary_key=True, index=True)
    description = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    type = Column(String, nullable=False)
    category = Column(String, nullable=False)
    day_of_month = Column(Integer, nullable=False)

    family_id = Column(Integer, ForeignKey("families.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    family = relationship("Family")
    user = relationship("User")
    transactions = relationship("Transaction", back_populates="recurring")


class JoinRequest(Base):
    __tablename__ = "join_requests"

    id = Column(Integer, primary_key=True, index=True)
    requester_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    requester_phone = Column(String, nullable=False)
    admin_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    family_id = Column(Integer, ForeignKey("families.id"), nullable=True)
    status = Column(String, default="pending", nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class MerchantMemory(Base):
    __tablename__ = "merchant_memories"

    id = Column(Integer, primary_key=True, index=True)

    scope_type = Column(String, nullable=False)  # user / family / global
    scope_id = Column(Integer, nullable=True)    # user_id / family_id / None

    merchant_key = Column(String, nullable=False, index=True)
    category = Column(String, nullable=False)
    tx_type = Column(String, nullable=False)  # expense / income

    count = Column(Integer, default=1, nullable=False)
    last_used_at = Column(DateTime, default=datetime.utcnow, nullable=False)

class AgentDailyUsage(Base):
    """שימוש יומי בסוכן השיחה (לפי תאריך בישראל): מכסה, תוספות שאישר המנהל ועלות."""
    __tablename__ = "agent_daily_usage"

    day = Column(Date, primary_key=True)
    questions_count = Column(Integer, default=0, nullable=False)
    extra_quota = Column(Integer, default=0, nullable=False)
    cost_usd = Column(Float, default=0.0, nullable=False)
    # נשלחה למנהל בקשה להוסיף שאלות, ועדיין לא ענה
    admin_request_pending = Column(Boolean, default=False, nullable=False)
    # נשלחה למנהל הודעה שהתקציב החודשי נגמר
    budget_notice_sent = Column(Boolean, default=False, nullable=False)


class AgentMessage(Base):
    """היסטוריית שיחה קצרה עם הסוכן, כדי שיבין שאלות המשך כמו "ובחודש שעבר?"."""
    __tablename__ = "agent_messages"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    role = Column(String, nullable=False)  # user / assistant
    content = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

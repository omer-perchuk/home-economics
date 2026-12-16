import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data.db")

connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def ensure_schema():
    """create_all לא מוסיף עמודות לטבלאות קיימות, אז מוסיפים כאן עמודות חדשות ידנית."""
    inspector = inspect(engine)
    if "transactions" not in inspector.get_table_names():
        return

    columns = {c["name"] for c in inspector.get_columns("transactions")}
    if "trip_id" not in columns:
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE transactions ADD COLUMN trip_id INTEGER REFERENCES trips(id)"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_transactions_trip_id ON transactions (trip_id)"
            ))

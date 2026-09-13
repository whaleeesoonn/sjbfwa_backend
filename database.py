from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from starlette.config import Config

# Load DATABASE_URL from the .env file in the venv folder
ENV_FILE = Path(__file__).resolve().parent / "venv" / ".env"
config = Config(ENV_FILE)

DATABASE_URL = config("DATABASE_URL")
engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()

def get_db():
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from database import engine, Base, SessionLocal
from migrations import run_startup_migrations
from routes.admin import router as admin_router
from routes.members import router as member_router
from routes.finance import router as finance_router
from routes.grants import router as grants_router
from routes.reports import router as reports_router
from services.archive import purge_expired_archived_members
from services.idempotency import purge_expired_idempotency_keys
from services.penalties import apply_loan_penalties


# Create new tables and apply additive migrations for existing databases.
Base.metadata.create_all(bind=engine)
run_startup_migrations(engine)

MAINTENANCE_INTERVAL_SECONDS = 15 * 60


def _run_maintenance() -> None:
    db = SessionLocal()
    try:
        purge_expired_archived_members(db)
        purge_expired_idempotency_keys(db)
        apply_loan_penalties(db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def _maintenance_loop() -> None:
    while True:
        await asyncio.sleep(MAINTENANCE_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(_run_maintenance)
        except Exception:
            # A transient database error must not stop future cleanup runs.
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Run once on startup so expired archives and missed penalty periods are
    # processed immediately, even when no administrator opens the Archive.
    await asyncio.to_thread(_run_maintenance)

    task = asyncio.create_task(_maintenance_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="Your API",
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://sjbfwa.vercel.app"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


app.include_router(admin_router)
app.include_router(member_router)
app.include_router(finance_router)
app.include_router(grants_router)
app.include_router(reports_router)


@app.get("/")
def root():
    return {
        "message": "API is running"
    }

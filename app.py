from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database import engine, Base
from routes.admin import router as admin_router
from routes.members import router as member_router
from routes.finance import router as finance_router


Base.metadata.create_all(bind=engine)


app = FastAPI(
    title="Your API"
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(admin_router)
app.include_router(member_router)
app.include_router(finance_router)


@app.get("/")
def root():
    return {
        "message": "API is running"
    }
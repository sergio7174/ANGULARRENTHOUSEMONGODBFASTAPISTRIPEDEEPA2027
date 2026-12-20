# app/main.py
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.db.mongoDb import close_mongo_connection, get_database

from app.routers.agent import router as agent_router
from app.routers.auth import router as auth_router
from app.routers.users import router as users_router
from app.routers.houses import router as houses_router
from app.routers.bookings import router as bookings_router
from app.routers.metrics import router as metrics_router
from app.routers.payments import router as payments_router

uploads_dir = Path("uploads")
uploads_dir.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        db = get_database()
        await db.command("ping")
        print(f"[MongoDB] Connected successfully to database: '{db.name}'")
    except Exception as exc:
        print(f"[MongoDB] Startup connection failed: {exc}")
    yield
    await close_mongo_connection()
    print("[MongoDB] Connection closed")


app = FastAPI(title="House Renting Backend (FastAPI + MongoDB)", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4200",
        "http://127.0.0.1:4200",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=str(uploads_dir)), name="uploads")
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(bookings_router)
app.include_router(houses_router)
app.include_router(metrics_router)
app.include_router(payments_router)
app.include_router(agent_router)


@app.get("/health")
async def health():
    try:
        db = get_database()
        await db.command("ping")
        print(f"[MongoDB] Health check OK -> connected to '{db.name}'")
        return {
            "status": "ok",
            "database": "mongodb",
            "connected": True,
            "dbName": db.name,
        }
    except Exception as exc:
        print(f"[MongoDB] Health check FAILED -> {exc}")
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "database": "mongodb",
                "connected": False,
                "error": str(exc),
            },
        )

    # Start your FastAPI server:
    # PowerShell
    # venv/scripts/activate 
    # pip install -r requirements.txt
    # uvicorn app.main:app --reload --host 0.0.0.0 --port 5000
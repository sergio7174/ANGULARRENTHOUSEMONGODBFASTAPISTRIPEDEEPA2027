# app/db/mongoDb.py
import os
from urllib.parse import urlparse
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "")
print("mongoDb - line 11 - MONGODB_URI: " + MONGODB_URI)
print("mongoDb - line 12 - MONGODB_DB_NAME: " + MONGODB_DB_NAME)

_client: AsyncIOMotorClient | None = None


def _resolve_db_name(uri: str, explicit_name: str) -> str:
    if explicit_name.strip():
        return explicit_name.strip()
    parsed = urlparse(uri)
    db_path = parsed.path.lstrip("/").split("/")[0]
    return db_path or "test"


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        _client = AsyncIOMotorClient(MONGODB_URI)
    return _client


def get_database() -> AsyncIOMotorDatabase:
    client = get_client()
    db_name = _resolve_db_name(MONGODB_URI, MONGODB_DB_NAME)
    return client[db_name]


def get_bookings_collection():
    return get_database()["bookingDetails"]


async def close_mongo_connection() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None

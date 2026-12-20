# app/routers/auth.py
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import random
import time
from typing import Any

import bcrypt
from bson import ObjectId
from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import JSONResponse
import jwt

from app.db.mongoDb import get_database

router = APIRouter(prefix="/api/auth", tags=["auth"])

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

TOKEN_KEY = os.getenv("JWT_SECRETKEY") or os.getenv("TOKEN_KEY") or "Sergio"
JWT_ALGORITHM = "HS256"


def _get_users_collection():
    return get_database()["users"]


def _serialize_user(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if doc is None:
        return None
    serialized: dict[str, Any] = {}
    for key, val in doc.items():
        if isinstance(val, ObjectId):
            serialized[key] = str(val)
        elif isinstance(val, datetime):
            serialized[key] = val.isoformat()
        elif isinstance(val, list):
            serialized[key] = [
                str(item) if isinstance(item, ObjectId) else item for item in val
            ]
        else:
            serialized[key] = val
    return serialized


async def _save_user_upload(upload: UploadFile) -> str:
    ext = Path(upload.filename or "").suffix or ".jpg"
    unique_suffix = f"{int(time.time() * 1000)}-{random.randint(0, 999_999_999)}"
    filename = f"user-{unique_suffix}{ext}"
    disk_path = UPLOAD_DIR / filename
    content = await upload.read()
    disk_path.write_bytes(content)
    return os.path.join("uploads", filename)


async def _extract_body_and_file(
    request: Request,
) -> tuple[dict[str, Any], UploadFile | None]:
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        data: dict[str, Any] = {}
        uploaded_file: UploadFile | None = None
        for key, value in form.items():
            if key == "image" and hasattr(value, "filename"):
                uploaded_file = value  # type: ignore[assignment]
            elif not hasattr(value, "filename"):
                data[key] = value
        return data, uploaded_file

    try:
        raw = await request.json()
        return (raw if isinstance(raw, dict) else {}), None
    except Exception:
        return {}, None


def _hash_password(raw_password: str) -> str:
    hashed = bcrypt.hashpw(raw_password.encode("utf-8"), bcrypt.gensalt(rounds=10))
    return hashed.decode("utf-8")


def _verify_password(plain_password: str, stored_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"), stored_hash.encode("utf-8")
        )
    except Exception:
        return False


def _create_jwt_token(user_id: str) -> str:
    payload = {
        "id": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(days=1),
    }
    token = jwt.encode(payload, TOKEN_KEY, algorithm=JWT_ALGORITHM)
    return token if isinstance(token, str) else token.decode("utf-8")


# 1. POST /api/auth/signUp -> signUp
@router.post("/signUp")
async def sign_up(request: Request):
    users_col = _get_users_collection()
    body, file = await _extract_body_and_file(request)

    try:
        email = body.get("email")
        password = body.get("password")

        if not (email and password):
            return JSONResponse(
                status_code=200,
                content={"message": "Email and password not present"},
            )

        email_exists = await users_col.find_one({"email": email})
        if email_exists:
            return JSONResponse(
                status_code=200,
                content={"message": "Email already exits"},
            )

        image_path: str | None = None
        if file is not None and file.filename:
            image_path = await _save_user_upload(file)

        hashed_password = _hash_password(str(password))
        now = datetime.now(timezone.utc)

        user_doc: dict[str, Any] = {
            "fullName": body.get("fullName"),
            "email": email,
            "password": hashed_password,
            "ide": body.get("ide"),
            "phoneNumber": body.get("phoneNumber"),
            "role": body.get("role"),
            "image": image_path,
            "createdAt": now,
            "updatedAt": now,
        }

        result = await users_col.insert_one(user_doc)
        created_user = await users_col.find_one({"_id": result.inserted_id})

        return JSONResponse(
            status_code=200,
            content={
                "newUser": _serialize_user(created_user),
                "message": "User Register Successfully ..",
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={
                "success": False,
                "message": f"Register api issue : {exc}",
                "error": str(exc),
            },
        )


# 2. POST /api/auth/login -> login
@router.post("/login")
async def login(request: Request):
    users_col = _get_users_collection()
    body, _file = await _extract_body_and_file(request)

    email = body.get("email")
    password = body.get("password")

    print("Im at auth - routers - auth - line 175 - login")
    user = await users_col.find_one({"email": email})
    if not user:
        return JSONResponse(
            status_code=200,
            content={"message": "User does not exists"},
        )

    stored_password = user.get("password")
    if not isinstance(stored_password, str) or not password:
        return JSONResponse(
            status_code=200,
            content={"message": "Invalid Credentials!, Incorrect Password .."},
        )

    is_matched = _verify_password(str(password), stored_password)
    if not is_matched:
        return JSONResponse(
            status_code=200,
            content={"message": "Invalid Credentials!, Incorrect Password .."},
        )

    token = _create_jwt_token(str(user["_id"]))
    return JSONResponse(
        status_code=200,
        content={
            "user": _serialize_user(user),
            "token": token,
            "message": "Login Successful",
        },
    )


# 3. GET /api/auth/getoneadmin -> getOneAdmin
@router.get("/getoneadmin")
async def get_one_admin():
    users_col = _get_users_collection()
    try:
        cursor = users_col.find({"role": "Admin"})
        admins = await cursor.to_list(length=100)

        if len(admins) > 0:
            return JSONResponse(
                status_code=200,
                content={"data": len(admins)},
            )

        return JSONResponse(
            status_code=200,
            content={
                "message": "Register api issue, Admin not found .. !, maybe Not Data in Database.",
                "haveAdmin": "false",
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={
                "message": f"Register api issue : {exc}",
                "error": str(exc),
            },
        )

# app/routers/users.py
from datetime import datetime, timezone
import os
from pathlib import Path
import random
import time
from typing import Any

import bcrypt
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.db.mongoDb import get_database

router = APIRouter(prefix="/api/user", tags=["users"])

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


class DeleteImagePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    image: str | None = None
    imagePath: str | None = None


class UpdateUserPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    fullName: str | None = None
    email: str | None = None
    uemail: str | None = None
    password: str | None = None
    ide: str | None = None
    phoneNumber: str | None = None
    role: str | None = None
    image: str | None = None


class UpdatePasswordPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    password: str | None = None
    newPassword: str | None = None


def _get_users_collection():
    return get_database()["users"]


def _is_valid_object_id(value: str) -> bool:
    try:
        ObjectId(value)
        return True
    except InvalidId:
        return False


def _parse_object_id(value: str) -> ObjectId:
    return ObjectId(value)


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


def _hash_password_bcrypt(raw_password: str) -> str:
    hashed = bcrypt.hashpw(raw_password.encode("utf-8"), bcrypt.gensalt(rounds=10))
    return hashed.decode("utf-8")


@router.post("/delete-image")
async def delete_image(payload: DeleteImagePayload):
    target_path = payload.image or payload.imagePath
    if not target_path:
        return JSONResponse(status_code=200, content={"message": "File not found"})

    candidate = Path(target_path)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate

    try:
        if not candidate.exists():
            return JSONResponse(
                status_code=200, content={"message": "File not found"}
            )
        candidate.unlink()
        return JSONResponse(
            status_code=200, content={"message": "File deleted successfully"}
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={"message": "Error deleting file", "error": str(exc)},
        )


@router.get("/getallusers")
async def get_all_users():
    col = _get_users_collection()
    try:
        cursor = col.find({}).sort([("updatedAt", -1)]).limit(12)
        all_users = [_serialize_user(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": all_users},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching users data",
                "error": str(exc),
            },
        )


@router.get("/uemailcheck/{uemail}")
async def check_user_email(uemail: str):
    if not isinstance(uemail, str) or not uemail.strip():
        return JSONResponse(status_code=400, content={"message": "Invalid email"})

    col = _get_users_collection()
    try:
        cursor = col.find({"uemail": uemail})
        docs = [_serialize_user(doc) for doc in await cursor.to_list(length=50)]
        return JSONResponse(status_code=200, content=docs)
    except Exception:
        return JSONResponse(
            status_code=403, content="Error in Finding the Doc"
        )


@router.get("/getuserbyid/{userid}")
async def get_user_by_id(userid: str):
    if not isinstance(userid, str) or not _is_valid_object_id(userid):
        return JSONResponse(status_code=400, content={"message": "Invalid user id"})

    col = _get_users_collection()
    try:
        doc = await col.find_one({"_id": _parse_object_id(userid)})
        return JSONResponse(status_code=200, content=_serialize_user(doc))
    except Exception:
        return JSONResponse(
            status_code=403, content="Error in Finding the Doc"
        )


@router.put("/updateuser/{userid}")
async def update_user_keep_image(userid: str, payload: UpdateUserPayload):
    if not isinstance(userid, str) or not _is_valid_object_id(userid):
        return JSONResponse(
            status_code=400, content="No record with given Id "
        )

    col = _get_users_collection()
    user_data = {
        "fullName": payload.fullName,
        "email": payload.email,
        "password": payload.password,
        "ide": payload.ide,
        "phoneNumber": payload.phoneNumber,
        "role": payload.role,
        "image": payload.image,
        "updatedAt": datetime.now(timezone.utc),
    }

    try:
        updated = await col.find_one_and_update(
            {"_id": _parse_object_id(userid)},
            {"$set": user_data},
            return_document=True,
        )
        if updated:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Booking updated successfully",
                    "data": _serialize_user(updated),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "Booking Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": "Error in Update User", "error": str(exc)},
        )


@router.put("/updateuserNewImage/{userid}")
async def update_user_new_image(
    userid: str,
    request: Request,
    image: UploadFile | None = File(default=None),
    fullName: str | None = Form(default=None),
    email: str | None = Form(default=None),
    password: str | None = Form(default=None),
    ide: str | None = Form(default=None),
    role: str | None = Form(default=None),
    phoneNumber: str | None = Form(default=None),
):
    if not isinstance(userid, str) or not _is_valid_object_id(userid):
        return JSONResponse(
            status_code=400, content="No record with given Id "
        )

    col = _get_users_collection()
    form_values: dict[str, Any] = {}
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        form = await request.form()
        for k, v in form.items():
            if k != "image" and not hasattr(v, "filename"):
                form_values[k] = v

    saved_image_path: str | None = None
    if image is not None and image.filename:
        saved_image_path = await _save_user_upload(image)

    user_data = {
        "fullName": fullName if fullName is not None else form_values.get("fullName"),
        "email": email if email is not None else form_values.get("email"),
        "password": password if password is not None else form_values.get("password"),
        "ide": ide if ide is not None else form_values.get("ide"),
        "role": role if role is not None else form_values.get("role"),
        "phoneNumber": (
            phoneNumber if phoneNumber is not None else form_values.get("phoneNumber")
        ),
        "image": saved_image_path,
        "updatedAt": datetime.now(timezone.utc),
    }

    try:
        updated = await col.find_one_and_update(
            {"_id": _parse_object_id(userid)},
            {"$set": user_data},
            return_document=True,
        )
        if updated:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "User updated successfully",
                    "data": _serialize_user(updated),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "User Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": "Error in Update User", "error": str(exc)},
        )


@router.get("/profile/{userid}")
async def get_profile_data(userid: str):
    if not isinstance(userid, str) or not _is_valid_object_id(userid):
        return JSONResponse(status_code=400, content={"message": "Invalid user id"})

    col = _get_users_collection()
    try:
        doc = await col.find_one({"_id": _parse_object_id(userid)})
        return JSONResponse(status_code=200, content=_serialize_user(doc))
    except Exception:
        return JSONResponse(
            status_code=403, content="Error in Finding the Doc"
        )


@router.put("/updatepassword/{user_id}")
async def update_password(user_id: str, payload: UpdatePasswordPayload):
    if not isinstance(user_id, str) or not _is_valid_object_id(user_id):
        return JSONResponse(status_code=400, content={"message": "Invalid user id"})

    raw_password = payload.password or payload.newPassword
    if not raw_password:
        return JSONResponse(
            status_code=400, content={"message": "Password is required"}
        )

    hashed_password = _hash_password_bcrypt(raw_password)
    col = _get_users_collection()

    try:
        updated = await col.find_one_and_update(
            {"_id": _parse_object_id(user_id)},
            {
                "$set": {
                    "password": hashed_password,
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
            return_document=True,
        )
        if updated:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Password updated successfully",
                    "updatedUserPassword": _serialize_user(updated),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "Password Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": "Error updating password", "error": str(exc)},
        )


@router.delete("/delete-user/{user_id}")
async def delete_user(user_id: str):
    if not isinstance(user_id, str) or not _is_valid_object_id(user_id):
        return JSONResponse(status_code=400, content={"message": "Invalid user id"})

    col = _get_users_collection()
    try:
        await col.find_one_and_delete({"_id": _parse_object_id(user_id)})
        return JSONResponse(
            status_code=200, content={"message": "House Deleted Successfully"}
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={"message": f"delete House api issue : {exc}", "error": str(exc)},
        )
# app/routers/houses.py
from __future__ import annotations
from datetime import datetime, timezone
import os
from pathlib import Path
import random
import time
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from datetime import datetime
from typing import Any
from bson import ObjectId
import re
from typing import Any
from fastapi import APIRouter, HTTPException, status
from app.db.mongoDb import get_database



router = APIRouter(prefix="/api/house", tags=["houses"])

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


class DeleteHouseImagePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    image: str | None = None
    imagePath: str | None = None


def _get_houses_collection():
    return get_database()["houses"]


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _serialize_value(v) for k, v in value.items()}
    return value


def _serialize_house(doc: dict[str, Any]) -> dict[str, Any]:
    serialized = _serialize_value(doc)
    if "_id" in serialized and "id" not in serialized:
        serialized["id"] = serialized["_id"]
    return serialized

def _parse_object_id(value: str | None) -> ObjectId | str | None:
    if value is None or value == "":
        return None
    try:
        return ObjectId(value)
    except InvalidId:
        return value


def _owner_query_filter(owner_id: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    values: list[Any] = [owner_id]
    parsed = _parse_object_id(owner_id)
    if isinstance(parsed, ObjectId):
        values.append(parsed)
    query: dict[str, Any] = {"ownerId": {"$in": values}}
    if extra:
        query.update(extra)
    return query


def _serialize_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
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


async def _save_house_upload(upload: UploadFile) -> str:
    ext = Path(upload.filename or "").suffix or ".jpg"
    unique_suffix = f"{int(time.time() * 1000)}-{random.randint(0, 999_999_999)}"
    filename = f"house-{unique_suffix}{ext}"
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


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return bool(value)


# 1. POST /api/house/createhouse -> PostcreateHouse
@router.post("/createhouse")
async def post_create_house(request: Request):
    col = _get_houses_collection()
    body, file = await _extract_body_and_file(request)

    if file is not None and file.filename:
        image_path = await _save_house_upload(file)
    else:
        image_path = "/uploads/default-house.jpg"

    house_code = body.get("houseCode")
    if house_code:
        house_code_exists = await col.find_one({"houseCode": house_code})
        if house_code_exists:
            return JSONResponse(
                status_code=401,
                content={"message": "houseCode already exits"},
            )

    now = datetime.now(timezone.utc)
    new_house_doc: dict[str, Any] = {
        "houseCode": house_code,
        "ownerId": _parse_object_id(body.get("ownerId")),
        "ownerfullname": body.get("ownerfullname"),
        "owneremail": body.get("owneremail"),
        "description": body.get("description"),
        "booked": _to_bool(body.get("booked"), default=False),
        "pincode": body.get("pincode"),
        "state": body.get("state"),
        "city": body.get("city"),
        "street": body.get("street"),
        "landmark": body.get("landmark"),
        "totalRooms": body.get("totalRooms"),
        "legalDocuments": body.get("legalDocuments"),
        "RentPrice": body.get("RentPrice"),
        "createdAt": now,
        "updatedAt": now,
        "image": image_path,
    }

    result = await col.insert_one(new_house_doc)
    saved_house = await col.find_one({"_id": result.inserted_id})

    return JSONResponse(
        status_code=200,
        content={
            "NewHouse": _serialize_doc(saved_house),
            "message": "House Created Successfully ..",
        },
    )


# 2. POST /api/house/delete-image -> PostdeleteImageCtrl
@router.post("/delete-image")
async def post_delete_image(payload: DeleteHouseImagePayload):
    target_path = payload.image or payload.imagePath
    if not target_path:
        return JSONResponse(status_code=200, content={"message": "File not found"})

    candidate = Path(target_path)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate

    try:
        if not candidate.exists():
            return JSONResponse(status_code=200, content={"message": "File not found"})
        candidate.unlink()
        return JSONResponse(
            status_code=200, content={"message": "File deleted successfully"}
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={"message": "Error deleting file", "error": str(exc)},
        )


# 3. GET /api/house/listAllHouses -> GetListAllHouses
@router.get("/listAllHouses")
async def get_list_all_houses():
    col = _get_houses_collection()
    try:
        cursor = col.find({}).sort([("createdAt", -1)]).limit(12)
        houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]

        if len(houses) > 0:
            return JSONResponse(
                status_code=200,
                content={"success": True, "data": houses},
            )

        return JSONResponse(
            status_code=401,
            content={"success": False},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={
                "message": f"get all Houses api issue : {exc}",
                "error": str(exc),
            },
        )


# 4. GET /api/house/GetListAllHousesByOwnerId/:ownerId -> GetListAllHousesByOwnerId
@router.get("/GetListAllHousesByOwnerId/{owner_id}")
async def get_list_all_houses_by_owner_id(owner_id: str):
    col = _get_houses_collection()
    try:
        cursor = (
            col.find(_owner_query_filter(owner_id))
            .sort([("createdAt", -1)])
            .limit(12)
        )
        houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={
                "message": "All Houses fetched successfully for owner Id",
                "total": len(houses),
                "houses": houses,
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={
                "message": f"get all Houses api issue : {exc}",
                "error": str(exc),
            },
        )


# 5. GET /api/house/listAllHousesBookedFalse -> GetListAllHousesBookedFalse
@router.get("/listAllHousesBookedFalse")
async def get_list_all_houses_booked_false():
    col = _get_houses_collection()
    try:
        cursor = col.find({"booked": False}).sort([("createdAt", -1)]).limit(12)
        houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={
                "message": "All Bookings fetched successfully",
                "total": len(houses),
                "houses": houses,
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={
                "message": f"get all Bookings api issue : {exc}",
                "error": str(exc),
            },
        )


# 6. GET /api/house/listAllbyOwnerBfalse/:ownerId -> GetListAllHousesByOwnerBfalse
@router.get("/listAllbyOwnerBfalse/{owner_id}")
async def get_list_all_houses_by_owner_b_false(owner_id: str):
    if not owner_id:
        return JSONResponse(
            status_code=400,
            content={"message": "ownerId is required to fetch houses by owner"},
        )

    col = _get_houses_collection()
    try:
        cursor = (
            col.find(_owner_query_filter(owner_id, {"booked": False}))
            .sort([("createdAt", -1)])
            .limit(12)
        )
        houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={
                "message": "All Houses fetched successfully for owner and booked: false",
                "total": len(houses),
                "availableHousesRaw": houses,
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={
                "message": f"get all Houses api issue : {exc}",
                "error": str(exc),
            },
        )


# 7. GET /api/house/listAllbyOwnerBtrue/:ownerId -> GetListAllHousesByOwnerBtrue
@router.get("/listAllbyOwnerBtrue/{owner_id}")
async def get_list_all_houses_by_owner_b_true(owner_id: str):

    print("Im at routes.houses - line 313 - /listAllbyOwnerBtrue ")
    if not owner_id:
        return JSONResponse(
            status_code=400,
            content={"message": "ownerId is required to fetch houses by owner"},
        )

    col = _get_houses_collection()
    try:
        cursor = (
            col.find(_owner_query_filter(owner_id, {"booked": True}))
            .sort([("createdAt", -1)])
            .limit(12)
        )
        houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={
                "message": "Houses fetched successfully for owner and booked: true",
                "total": len(houses),
                "houses": houses,
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "message": f"get houses by owner api issue : {exc}",
                "error": str(exc),
            },
        )


# 8. GET /api/house/get-single-House/:id -> GetSingleHouseCtrl
@router.get("/get-single-House/{house_id}")
async def get_single_house(house_id: str):
    col = _get_houses_collection()
    try:
        house = await col.find_one({"_id": _parse_object_id(house_id)})
        if not house:
            return JSONResponse(
                status_code=404,
                content={"message": "House not found"},
            )
        return JSONResponse(
            status_code=200,
            content={
                "message": "Single House Fetched Successfully",
                "house": _serialize_doc(house),
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "message": f"get single House api issue : {exc}",
                "error": str(exc),
            },
        )


# 9. DELETE /api/house/delete-house/:id -> deleteHouseCtrl
@router.delete("/delete-house/{house_id}")
async def delete_house(house_id: str):
    col = _get_houses_collection()
    try:
        await col.find_one_and_delete({"_id": _parse_object_id(house_id)})
        return JSONResponse(
            status_code=200,
            content={"message": "House Deleted Successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={
                "message": f"delete House api issue : {exc}",
                "error": str(exc),
            },
        )


# 10. PUT /api/house/update-house/:id -> PutupdateHouseCtrl
@router.put("/update-house/{house_id}")
async def put_update_house(house_id: str, request: Request):
    col = _get_houses_collection()
    body, file = await _extract_body_and_file(request)

    saved_path: str | None = None
    if file is not None and file.filename:
        saved_path = await _save_house_upload(file)

    update_data: dict[str, Any] = {
        "houseCode": body.get("houseCode"),
        "ownerId": _parse_object_id(body.get("ownerId")),
        "description": body.get("description"),
        "booked": _to_bool(body.get("booked"), default=False),
        "pincode": body.get("pincode"),
        "state": body.get("state"),
        "city": body.get("city"),
        "street": body.get("street"),
        "landmark": body.get("landmark"),
        "totalRooms": body.get("totalRooms"),
        "legalDocuments": body.get("legalDocuments"),
        "RentPrice": body.get("RentPrice"),
        "image": saved_path,
        "updatedAt": datetime.now(timezone.utc),
    }

    try:
        updated_house = await col.find_one_and_update(
            {"_id": _parse_object_id(house_id)},
            {"$set": update_data},
            return_document=True,
        )
        if updated_house:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "House updated successfully",
                    "updatedHouse": _serialize_doc(updated_house),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "House Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating House: {exc}"},
        )


# 11. PUT /api/house/update-housebooked/:id -> PutupdateHouseBookedCtrl
@router.put("/update-housebooked/{house_id}")
async def put_update_house_booked(house_id: str, request: Request):
    col = _get_houses_collection()
    body, _file = await _extract_body_and_file(request)

    try:
        updated_house_booked = await col.find_one_and_update(
            {"_id": _parse_object_id(house_id)},
            {
                "$set": {
                    "booked": _to_bool(body.get("booked"), default=False),
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
            return_document=True,
        )
        if updated_house_booked:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "House updated successfully",
                    "updatedHousebooked": _serialize_doc(updated_house_booked),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "House Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating House: {exc}"},
        )


# 12. PUT /api/house/update-houseOLdImage/:id -> PutupdateHouseOldImageCtrl
@router.put("/update-houseOLdImage/{house_id}")
async def put_update_house_old_image(house_id: str, request: Request):
    if not house_id:
        return JSONResponse(
            status_code=400,
            content={"message": "House id is required"},
        )

    col = _get_houses_collection()
    body, _file = await _extract_body_and_file(request)

    update_data: dict[str, Any] = {
        "houseCode": body.get("houseCode"),
        "ownerId": _parse_object_id(body.get("ownerId")),
        "description": body.get("description"),
        "booked": _to_bool(body.get("booked"), default=False),
        "pincode": body.get("pincode"),
        "state": body.get("state"),
        "city": body.get("city"),
        "street": body.get("street"),
        "landmark": body.get("landmark"),
        "totalRooms": body.get("totalRooms"),
        "legalDocuments": body.get("legalDocuments"),
        "RentPrice": body.get("RentPrice"),
        "image": body.get("image"),
        "updatedAt": datetime.now(timezone.utc),
    }

    try:
        updated_house = await col.find_one_and_update(
            {"_id": _parse_object_id(house_id)},
            {"$set": update_data},
            return_document=True,
        )
        if not updated_house:
            return JSONResponse(
                status_code=404,
                content={"message": "House not found"},
            )
        return JSONResponse(
            status_code=200,
            content={
                "message": "House updated successfully",
                "updatedHouse": _serialize_doc(updated_house),
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"update House api issue: {exc}", "error": str(exc)},
        )

@router.get("/available-by-code/{house_code}")
async def find_available_house_by_code(house_code: str) -> dict[str, Any]:
    """Return an unbooked rental house matching houseCode (case-insensitive)."""
    cleaned_code = house_code.strip()
    if not cleaned_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="house_code is required.",
        )

    houses_col = get_database()["houses"]
    house = await houses_col.find_one(
        {
            "houseCode": {
                "$regex": f"^{re.escape(cleaned_code)}$",
                "$options": "i",
            },
            "booked": False,
        }
    )

    if not house:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No available house was found with house code '{cleaned_code}'.",
        )

    return {"house": _serialize_house(house)}
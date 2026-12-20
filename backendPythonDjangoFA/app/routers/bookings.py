# app/routers/bookings.py
import calendar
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

import hmac
from fastapi import Header, HTTPException, status

from app.db.mongoDb import get_bookings_collection
from app.db.mongoDb import get_database
import httpx

router = APIRouter(prefix="/api/booking", tags=["bookings"])

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


class CreateBookingPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    ownerId: str | None = None
    ownerfullname: str | None = None
    owneremail: str | None = None
    tenantId: str | None = None
    tenantfullname: str | None = None
    tenantemail: str | None = None
    houseId: str | None = None
    houseCode: str | None = None
    state: str | None = None
    city: str | None = None
    street: str | None = None
    image: str | None = None
    RentPrice: float | None = 0

# ********************* for agent create post route ********************

class AgentCreateBookingPayload(CreateBookingPayload):
    checkIn: str | None = None
    checkOut: str | None = None
    approvalNote: str | None = None


def _get_expected_internal_key() -> str:
    return (
        os.getenv("AGENT_INTERNAL_API_KEY")
        or os.getenv("AGENT_INTERNAL_KEY")
        or ""
    ).strip()


def _verify_agent_internal_key(provided: str | None) -> None:
    expected = _get_expected_internal_key()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AGENT_INTERNAL_KEY is not configured",
        )
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Agent-Internal-Key",
        )


def _parse_iso_dt(value: str | None, fallback: datetime) -> datetime:
    if not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (
            parsed.astimezone(timezone.utc)
            if parsed.tzinfo
            else parsed.replace(tzinfo=timezone.utc)
        )
    except ValueError:
        return fallback


# *********************** end of def for agent create route ************

def _get_houses_collection():
    return get_database()["houses"]

def _owner_query_filter(owner_id: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    values: list[Any] = [owner_id]
    parsed = _parse_object_id(owner_id)
    if isinstance(parsed, ObjectId):
        values.append(parsed)
    query: dict[str, Any] = {"ownerId": {"$in": values}}
    if extra:
        query.update(extra)
    return query

def _parse_object_id(value: str | None) -> ObjectId | str | None:
    if value is None or value == "":
        return None
    try:
        return ObjectId(value)
    except InvalidId:
        return value


async def _resolve_tenant_identity(
    tenant_id: str | None,
    tenant_fullname: str | None,
    tenant_email: str | None,
) -> tuple[ObjectId | str | None, str | None, str | None]:
    parsed_tenant_id = _parse_object_id(tenant_id)
    normalized_fullname = (tenant_fullname or "").strip() or None
    normalized_email = (tenant_email or "").strip() or None

    if parsed_tenant_id is None or (
        normalized_fullname is not None and normalized_email is not None
    ):
        return parsed_tenant_id, normalized_fullname, normalized_email

    tenant = await get_database()["users"].find_one({"_id": parsed_tenant_id})
    if tenant:
        normalized_fullname = normalized_fullname or (
            tenant.get("fullname")
            or tenant.get("fullName")
            or tenant.get("name")
        )
        normalized_email = normalized_email or tenant.get("email")

    return parsed_tenant_id, normalized_fullname, normalized_email


def _select_tenant_id(
    x_user_id: str | None,
    payload_tenant_id: str | None,
) -> str | None:
    candidates = (payload_tenant_id, x_user_id)
    for candidate in candidates:
        normalized = (candidate or "").strip()
        if normalized and ObjectId.is_valid(normalized):
            return normalized
    return next(
        (
            normalized
            for candidate in candidates
            if (normalized := (candidate or "").strip())
        ),
        None,
    )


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


async def _save_upload_file(upload: UploadFile) -> str:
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


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return bool(value)


# 1. POST /api/booking/createbooking -> PostCreateBooking
@router.post("/createbooking")
async def post_create_booking(payload: CreateBookingPayload):
    col = get_bookings_collection()
    now = datetime.now(timezone.utc)

    booking_data: dict[str, Any] = {
        "ownerId": _parse_object_id(payload.ownerId),
        "ownerfullname": payload.ownerfullname,
        "owneremail": payload.owneremail,
        "tenantId": _parse_object_id(payload.tenantId),
        "tenantfullname": payload.tenantfullname,
        "tenantemail": payload.tenantemail,
        "houseId": _parse_object_id(payload.houseId),
        "houseCode": payload.houseCode,
        "state": payload.state,
        "city": payload.city,
        "street": payload.street,
        "image": payload.image,
        "bookedAt": now,
        "ownerChecked": False,
        "approvalStatus": "notApplied",
        "leftdays": 0,
        "ContractInitDay": now,
        "notification": "",
        "RentPrice": payload.RentPrice,
        "contract": False,
        "maintenaceRequest": "",
        "maintenaceRequestStatus": "None",
        "lastPaymentDate": now,
        "createdAt": now,
        "updatedAt": now,
    }

    result = await col.insert_one(booking_data)
    new_booking = await col.find_one({"_id": result.inserted_id})

    return JSONResponse(
        status_code=200,
        content={
            "newBooking": _serialize_doc(new_booking),
            "message": "Booking Created Successfully ..",
        },
    )


# 2. GET /api/booking/listAllBookingsByTenantId/:tenantId -> GetListAllBookingsByTenantId
@router.get("/listAllBookingsByTenantId/{tenant_id}")
async def get_list_all_bookings_by_tenant_id(tenant_id: str):
    col = get_bookings_collection()
    try:
        query_values: list[Any] = [tenant_id]
        parsed = _parse_object_id(tenant_id)
        if isinstance(parsed, ObjectId):
            query_values.append(parsed)

        cursor = (
            col.find({"tenantId": {"$in": query_values}})
            .sort([("createdAt", -1)])
            .limit(12)
        )
        bookings = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]

        if len(bookings) == 0:
            return JSONResponse(
                status_code=404,
                content={
                    "message": "No bookings found for this tenant",
                    "total": 0,
                    "Bookings": [],
                },
            )

        return JSONResponse(
            status_code=200,
            content={
                "message": "All Bookings fetched successfully",
                "total": len(bookings),
                "Bookings": bookings,
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=401,
            content={
                "message": f"get all Bookings api issue : {exc}",
                "error": str(exc),
            },
        )


# 3. GET /api/booking/listAllBookingsByOwnerId/:ownerId -> GetListAllBookingsByOwnerId
@router.get("/listAllBookingsByOwnerId/{owner_id}")
async def get_list_all_bookings_by_owner_id(owner_id: str):
    print("Im at routers-bookings - line 216 - listAllBookingsByOwnerId/:ownerId ",{owner_id})
    col = get_bookings_collection()
    try:
        if not owner_id:
            return JSONResponse(
                status_code=401,
                content={"message": "ownerId is required to fetch houses by owner"},
            )

        query_values: list[Any] = [owner_id]
        parsed = _parse_object_id(owner_id)
        if isinstance(parsed, ObjectId):
            query_values.append(parsed)

        cursor = (
            col.find({"ownerId": {"$in": query_values}})
            .sort([("createdAt", -1)])
            .limit(12)
        )
        
        owner_booking = [
            _serialize_doc(doc) for doc in await cursor.to_list(length=12)
        ]

        print("Im at routers-bookings - line 240 - listAllBookingsByOwnerId/:ownerId - cursor")

        if len(owner_booking) > 0:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Houses fetched successfully for owner and booked: true",
                    "total": len(owner_booking),
                    "ownerbooking": owner_booking,
                },
            )
        print("Im at bookinds - line 247 - len(owner_booking): ",{len(owner_booking)})
        return JSONResponse(
            status_code=404,
            content={
                "message": "get houses by owner api issue. Database Empty for this ownerId and booked: true",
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


# 4. GET /api/booking/listAllBookingsDocuments -> GetListAllBookings
@router.get("/listAllBookingsDocuments")
async def get_list_all_bookings():
    col = get_bookings_collection()
    try:
        cursor = col.find({}).sort([("createdAt", -1)]).limit(12)
        bookings = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": bookings},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={
                "message": f"get all Bookings api issue : {exc}",
                "error": str(exc),
            },
        )


# 5. DELETE /api/booking/delete-Booking/:id -> GetDeleteBookingCtrl
@router.delete("/delete-Booking/{booking_id}")
async def delete_booking(booking_id: str):
    col = get_bookings_collection()
    try:
        await col.find_one_and_delete({"_id": _parse_object_id(booking_id)})
        return JSONResponse(
            status_code=200,
            content={"message": "Booking Deleted Successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=200,
            content={
                "message": f"delete Booking api issue : {exc}",
                "error": str(exc),
            },
        )


# 6. PUT /api/booking/update-Booking/:id -> PutUpdateBookingCtrl
@router.put("/update-Booking/{booking_id}")
async def put_update_booking(booking_id: str, request: Request):
    col = get_bookings_collection()
    body, file = await _extract_body_and_file(request)
    now = datetime.now(timezone.utc)

    saved_path: str | None = None
    if file is not None and file.filename:
        saved_path = await _save_upload_file(file)

    update_data: dict[str, Any] = {
        "nameplan": body.get("nameplan"),
        "description": body.get("description"),
        "trialdays": body.get("trialdays"),
        "features": body.get("features"),
        "timedays": body.get("timedays"),
        "cost": body.get("cost"),
        "code": body.get("code"),
        "status": body.get("status"),
        "createdAt": now,
        "updatedAt": now,
        "image": saved_path,
    }

    try:
        updated_booking = await col.find_one_and_update(
            {"_id": _parse_object_id(booking_id)},
            {"$set": update_data},
            return_document=True,
        )
        if updated_booking:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Booking updated successfully",
                    "updatedBooking": _serialize_doc(updated_booking),
                },
            )
        return JSONResponse(
            status_code=200,
            content={"message": "Booking Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating Booking: {exc}"},
        )


# 7. GET /api/booking/get-single-Booking/:id -> GetSingleBookingCtrl
@router.get("/get-single-Booking/{booking_id}")
async def get_single_booking(booking_id: str):
    col = get_bookings_collection()
    try:
        booking_doc = await col.find_one({"_id": _parse_object_id(booking_id)})
        return JSONResponse(
            status_code=200,
            content={
                "message": "Single Booking Fetched Successfully",
                "Booking": _serialize_doc(booking_doc),
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "message": f"get single Booking api issue : {exc}",
                "error": str(exc),
            },
        )


# 8. PUT /api/booking/updateBookinghousechecked/:id -> PutUpdateBookingHouseCheckedCtrl
@router.put("/updateBookinghousechecked/{booking_id}")
async def put_update_booking_house_checked(booking_id: str, request: Request):
    col = get_bookings_collection()
    body, _file = await _extract_body_and_file(request)

    monthly_price = float(body.get("RentPrice") or 0)

    today = datetime.now()
    current_day = today.day
    current_year = today.year
    current_month = today.month

    total_days_in_month = calendar.monthrange(current_year, current_month)[1]
    daily_rate = monthly_price / total_days_in_month
    days_left_in_month = (total_days_in_month - current_day) + 1
    initial_amount_to_pay = round(daily_rate * days_left_in_month, 2)

    try:
        updated_house_booked = await col.find_one_and_update(
            {"_id": _parse_object_id(booking_id)},
            {
                "$set": {
                    "ownerChecked": _to_bool(body.get("ownerChecked")),
                    "approvalStatus": body.get("approvalStatus"),
                    "leftdays": days_left_in_month,
                    "initialAmountToPay": initial_amount_to_pay,
                    "initialAmountToPayStatus": "Not Paid",
                    "contract": True,
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
            return_document=True,
        )
        if updated_house_booked:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Booking updated successfully",
                    "updatedHousebookedownerChecked": _serialize_doc(
                        updated_house_booked
                    ),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "Booking Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating House: {exc}"},
        )


# 9. PUT /api/booking/bookinghousecreatemaintreq/:id -> PutbookinghousecreatemaintreqCtrl
@router.put("/bookinghousecreatemaintreq/{booking_id}")
async def put_booking_house_create_maint_req(booking_id: str, request: Request):
    col = get_bookings_collection()
    body, _file = await _extract_body_and_file(request)

    try:
        maint_updated = await col.find_one_and_update(
            {"_id": _parse_object_id(booking_id)},
            {
                "$set": {
                    "maintenaceRequest": body.get("maintenaceRequest"),
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
            return_document=True,
        )
        if maint_updated:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Booking updated successfully",
                    "maintenaceRequestUpdated": _serialize_doc(maint_updated),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "Booking Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating House: {exc}"},
        )


# 10. PUT /api/booking/bookingupdatemaintreq/:id -> PutbookingupdatemaintreqCtrl
@router.put("/bookingupdatemaintreq/{booking_id}")
async def put_booking_update_maint_req(booking_id: str, request: Request):
    col = get_bookings_collection()
    body, _file = await _extract_body_and_file(request)

    try:
        maint_updated = await col.find_one_and_update(
            {"_id": _parse_object_id(booking_id)},
            {
                "$set": {
                    "maintenaceRequest": body.get("maintenaceRequest"),
                    "maintenaceRequestStatus": body.get("maintenaceRequestStatus"),
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
            return_document=True,
        )
        if maint_updated:
            return JSONResponse(
                status_code=200,
                content={
                    "message": "Booking updated successfully",
                    "maintenaceRequestUpdated": _serialize_doc(maint_updated),
                },
            )
        return JSONResponse(
            status_code=401,
            content={"message": "Booking Not updated successfully"},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"message": f"Error updating Booking: {exc}"},
        )

# 11. POST /api/booking/agent-create -> postagent-create
@router.post("/agent-create", status_code=201)
async def agent_create_booking(
    payload: AgentCreateBookingPayload,
    x_agent_internal_key: str | None = Header(
        default=None, alias="X-Agent-Internal-Key"
    ),
    x_run_id: str | None = Header(default=None, alias="X-Run-Id"),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
):
    _verify_agent_internal_key(x_agent_internal_key)

    col = get_bookings_collection()
    if x_run_id:
        existing = await col.find_one({"agentRunId": x_run_id})
        if existing:
            return JSONResponse(
                status_code=200,
                content={
                    "booking": _serialize_doc(existing),
                    "bookingId": str(existing["_id"]),
                    "message": "Agent booking already exists for this run.",
                },
            )

    now = datetime.now(timezone.utc)
    effective_tenant_id = _select_tenant_id(x_user_id, payload.tenantId)
    tenant_id, tenant_fullname, tenant_email = await _resolve_tenant_identity(
        effective_tenant_id,
        payload.tenantfullname,
        payload.tenantemail,
    )
    check_in = _parse_iso_dt(payload.checkIn, now)
    check_out = _parse_iso_dt(payload.checkOut, check_in)
    left_days = max(0, round((check_out - check_in).total_seconds() / 86400))
    nightly_rate = float(payload.RentPrice or 0)

    booking_data: dict[str, Any] = {
        "ownerId": _parse_object_id(payload.ownerId),
        "ownerfullname": payload.ownerfullname,
        "owneremail": payload.owneremail,
        "tenantId": tenant_id,
        "tenantfullname": tenant_fullname,
        "tenantemail": tenant_email,
        "houseId": _parse_object_id(payload.houseId),
        "houseCode": payload.houseCode,
        "state": payload.state,
        "city": payload.city,
        "street": payload.street,
        "image": payload.image,
        "bookedAt": now,
        "ownerChecked": False,
        "approvalStatus": "approved_by_agent",
        "approvalNote": payload.approvalNote,
        "agentRunId": x_run_id,
        "leftdays": left_days,
        "ContractInitDay": check_in,
        "initialAmountToPay": round(nightly_rate * max(1, left_days), 2),
        "paymentStatus": "unpaid",
        "notification": f"Agent stay {payload.checkIn or ''} to {payload.checkOut or ''}"[:100],
        "contract": False,
        "maintenaceRequest": "",
        "maintenaceRequestStatus": "None",
        "lastPaymentDate": now,
        "createdAt": now,
        "updatedAt": now,
    }

    result = await col.insert_one(booking_data)
    new_booking = await col.find_one({"_id": result.inserted_id})
    # ********* block to update the house booking to true *******
    
    house_updated = False
    house_update_error: str | None = None
    house_id_str = (payload.houseId or "").strip()

    if house_id_str:
        base_url = (
            os.getenv("BACKEND_API_URL")
            or os.getenv("BACKEND_URL")
            or "http://127.0.0.1:5000"
        ).rstrip("/")
        update_url = f"{base_url}/api/house/update-housebooked/{house_id_str}"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if x_agent_internal_key:
            headers["X-Agent-Internal-Key"] = x_agent_internal_key

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.put(
                    update_url,
                    json={"booked": True},
                    headers=headers,
                )
                resp.raise_for_status()
                house_updated = True
        except httpx.HTTPError as exc:
            house_update_error = str(exc)



    # ***********************************************************
    return JSONResponse(
        status_code=201,
        content={
            "booking": _serialize_doc(new_booking),
            "bookingId": str(result.inserted_id),
            "message": "Agent booking created successfully.",
        },
    )
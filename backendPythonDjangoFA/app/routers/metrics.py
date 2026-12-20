# app/routers/metrics.py
from datetime import datetime
from typing import Any

from bson import ObjectId
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.db.mongoDb import get_bookings_collection, get_database

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


def _get_users_collection():
    return get_database()["users"]


def _get_houses_collection():
    return get_database()["houses"]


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


# 1. GET /api/metrics/ -> getDashboardStats
@router.get("/")
async def get_dashboard_stats():
    users_col = _get_users_collection()
    bookings_col = get_bookings_collection()

    try:
        user_counts_cursor = users_col.aggregate(
            [
                {
                    "$group": {
                        "_id": "$role",
                        "count": {"$sum": 1},
                    }
                }
            ]
        )
        user_counts = await user_counts_cursor.to_list(length=50)

        stats: dict[str, Any] = {
            "tenants": 0,
            "admins": 0,
            "owners": 0,
            "activeContracts": 0,
            "incomingFunds": 0,
            "maintenanceRequests": 0,
            "activeUsersCount": 0,
        }

        stats["activeUsersCount"] = await users_col.count_documents(
            {"role": {"$in": ["Admin", "Owner", "Tenant"]}}
        )

        for item in user_counts:
            role_name = item.get("_id")
            count_val = item.get("count", 0)
            if role_name == "Tenant":
                stats["tenants"] = count_val
            elif role_name == "Admin":
                stats["admins"] = count_val
            elif role_name == "Owner":
                stats["owners"] = count_val

        stats["activeContracts"] = await bookings_col.count_documents(
            {"contract": True}
        )

        funds_cursor = bookings_col.aggregate(
            [
                {
                    "$match": {
                        "$or": [
                            {"initialAmountToPayStatus": "Paid"},
                            {"lastPaymentStatus": "Completed"},
                        ]
                    }
                },
                {
                    "$group": {
                        "_id": None,
                        "totalFunds": {"$sum": "$RentPrice"},
                    }
                },
            ]
        )
        funds_result = await funds_cursor.to_list(length=1)
        stats["incomingFunds"] = (
            funds_result[0].get("totalFunds", 0) if len(funds_result) > 0 else 0
        )

        stats["maintenanceRequests"] = await bookings_col.count_documents(
            {"maintenaceRequestStatus": {"$in": ["Pending", "In Progress"]}}
        )

        return JSONResponse(
            status_code=200,
            content={"success": True, "data": stats},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching dashboard data",
                "error": str(exc),
            },
        )


# 2. GET /api/metrics/latest-created -> getLatestCreatedHouses
@router.get("/latest-created")
async def get_latest_created_houses():
    houses_col = _get_houses_collection()
    try:
        cursor = houses_col.find({}).sort([("createdAt", -1)]).limit(12)
        latest_houses = [_serialize_doc(doc) for doc in await cursor.to_list(length=12)]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": latest_houses},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching latest created houses",
                "error": str(exc),
            },
        )


# 3. GET /api/metrics/latest-booked -> getLatestBookedHouses
@router.get("/latest-booked")
async def get_latest_booked_houses():
    bookings_col = get_bookings_collection()
    try:
        cursor = bookings_col.find({}).sort([("bookedAt", -1)]).limit(12)
        latest_bookings = [
            _serialize_doc(doc) for doc in await cursor.to_list(length=12)
        ]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": latest_bookings},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching latest booked houses",
                "error": str(exc),
            },
        )


# 4. GET /api/metrics/latest-maintenance -> getLatestMaintenanceRequests
@router.get("/latest-maintenance")
async def get_latest_maintenance_requests():
    bookings_col = get_bookings_collection()
    try:
        cursor = (
            bookings_col.find({"maintenaceRequestStatus": {"$ne": "None"}})
            .sort([("updatedAt", -1)])
            .limit(12)
        )
        latest_requests = [
            _serialize_doc(doc) for doc in await cursor.to_list(length=12)
        ]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": latest_requests},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching maintenance requests",
                "error": str(exc),
            },
        )


# 5. GET /api/metrics/all-maintenance-request -> getallMaintenanceRequests
@router.get("/all-maintenance-request")
async def get_all_maintenance_requests():
    bookings_col = get_bookings_collection()
    try:
        cursor = bookings_col.find(
            {"maintenaceRequestStatus": {"$ne": "None"}}
        ).sort([("updatedAt", -1)])
        all_requests = [_serialize_doc(doc) for doc in await cursor.to_list(length=1000)]
        return JSONResponse(
            status_code=200,
            content={"success": True, "data": all_requests},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": "Error fetching maintenance requests",
                "error": str(exc),
            },
        )
# app/routers/payments.py
import os
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
import stripe
from datetime import datetime, timezone

from app.db.mongoDb import get_bookings_collection, get_database

load_dotenv()

router = APIRouter(prefix="/api/payments", tags=["payments"])

STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
CLIENT_URL = os.getenv("CLIENT_URL", "http://localhost:3000").rstrip("/")

if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY


class CreateCheckoutSessionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    bookingId: str | None = None


def _get_houses_collection():
    return get_database()["houses"]


def _parse_object_id(value: Any) -> ObjectId | str | None:
    if value is None or value == "":
        return None
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except InvalidId:
        return str(value)


def _id_candidates(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    raw_str = str(value)
    candidates: list[Any] = [raw_str]
    parsed = _parse_object_id(raw_str)
    if isinstance(parsed, ObjectId):
        candidates.append(parsed)
    return candidates


@router.post("/create-checkout-session")
async def create_checkout_session(payload: CreateCheckoutSessionPayload):
    bookings_col = get_bookings_collection()
    houses_col = _get_houses_collection()

    try:
        if not STRIPE_SECRET_KEY:
            return JSONResponse(
                status_code=500,
                content={"message": "STRIPE_SECRET_KEY is not configured"},
            )

        booking_id = payload.bookingId
        if not booking_id:
            return JSONResponse(
                status_code=400,
                content={"message": "bookingId is required"},
            )

        tenant_candidates = _id_candidates(booking_id)
        cursor = bookings_col.find({"tenantId": {"$in": tenant_candidates}}).sort(
            [("bookedAt", -1)]
        )
        bookings = await cursor.to_list(length=50)

        # Fallback: if no booking matches tenantId, check if bookingId is a booking _id
        if not bookings:
            parsed_booking_id = _parse_object_id(booking_id)
            by_id = await bookings_col.find_one({"_id": parsed_booking_id})
            if by_id:
                bookings = [by_id]

        if not bookings:
            return JSONResponse(
                status_code=404,
                content={"message": "Booking not found"},
            )

        target_booking = bookings[0]
        house_id_raw = target_booking.get("houseId")
        house_id_str = str(house_id_raw) if house_id_raw is not None else None

        house: dict[str, Any] | None = None
        if house_id_str:
            parsed_house_id = _parse_object_id(house_id_str)
            house = await houses_col.find_one({"_id": parsed_house_id})
            if not house:
                house = await houses_col.find_one(
                    {"houseId": {"$in": _id_candidates(house_id_str)}}
                )

        nightly_rate = (
            (house.get("RentPrice") if house else None)
            or target_booking.get("RentPrice")
            or target_booking.get("initialAmountToPay")
            or 100
        )
        unit_amount_cents = int(round(float(nightly_rate) * 100))

        house_label = (
            (house.get("houseCode") if house else None)
            or target_booking.get("houseCode")
            or house_id_str
            or str(target_booking["_id"])
        )
        booking_oid_str = str(target_booking["_id"])

        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[
                {
                    "price_data": {
                        "currency": "usd",
                        "product_data": {
                            "name": f"House Booking ({house_label})",
                        },
                        "unit_amount": unit_amount_cents,
                    },
                    "quantity": 1,
                }
            ],
            metadata={
                "bookingId": booking_oid_str,
            },
            success_url=f"{CLIENT_URL}/booking/success?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{CLIENT_URL}/booking/cancel?booking_id={booking_oid_str}",
        )
        
        paid_timestamp = datetime.now(timezone.utc)

        await bookings_col.update_one(
            {"_id": target_booking["_id"]},
            {"$set": {
                "stripeSessionId": session.id,
                "lastPaymentStatus": "Completed",
                "paymentStatus": "paid",
                "lastPaymentDate": paid_timestamp,
                "paidAt": paid_timestamp,
                      }
            },
        )

        return JSONResponse(
            status_code=200,
            content={"url": session.url, "sessionId": session.id},
        )
    except Exception as exc:
        print(f"Stripe checkout error: {exc}")
        return JSONResponse(
            status_code=500,
            content={"message": "Failed to create checkout session"},
        )
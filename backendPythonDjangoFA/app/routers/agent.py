# app/routers/agent.py
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hmac
import json
import os
from pathlib import Path
import re
import time
from typing import Annotated, Any, Literal, TypedDict
from urllib.parse import quote
from uuid import uuid4

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.db.mongoDb import get_bookings_collection, get_database

load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")

router = APIRouter(prefix="/api/agent", tags=["agent"])

MAX_MESSAGE_LENGTH = 2000
MAX_THREAD_ID_LENGTH = 120
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_MAX_REQUESTS = 20

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct")
DEFAULT_TENANT_ID = os.getenv("DEFAULT_TENANT_ID", "").strip()

_rate_limit_buckets: dict[str, list[float]] = {}


# ---------------------------------------------------------------------------
# Internal API Key Auth & Backend Config (for /invoke and /resume)
# ---------------------------------------------------------------------------

def get_expected_internal_key() -> str:
    return (
        os.getenv("AGENT_INTERNAL_API_KEY")
        or os.getenv("AGENT_INTERNAL_KEY")
        or ""
    ).strip()


async def verify_internal_key(
    x_agent_internal_key: str | None = Header(
        default=None, alias="X-Agent-Internal-Key"
    ),
) -> None:
    expected = get_expected_internal_key()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AGENT_INTERNAL_KEY is not configured on backend-fastapi",
        )
    if not x_agent_internal_key or not hmac.compare_digest(
        x_agent_internal_key, expected
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Agent-Internal-Key",
        )


def get_core_backend_url() -> str:
    return (
        os.getenv("BACKEND_API_URL")
        or os.getenv("NEST_API_URL")
        or os.getenv("BACKEND_URL")
        or "http://127.0.0.1:5000"
    ).rstrip("/")


class BackendBookingError(RuntimeError):
    """Raised when the target backend rejects or fails an agent booking."""


class HouseLookupError(RuntimeError):
    """Raised when house lookup fails."""


def _first_non_empty_str(*values: Any) -> str | None:
    for value in values:
        if value is not None:
            text = str(value).strip()
            if text:
                return text
    return None


def build_booking_payload(
    *,
    user_id: str,
    payload: dict[str, Any],
    approval_note: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ownerId": _first_non_empty_str(payload.get("ownerId")),
        "ownerfullname": _first_non_empty_str(payload.get("ownerfullname")),
        "owneremail": _first_non_empty_str(payload.get("owneremail")),
        "tenantId": user_id,
        "tenantfullname": _first_non_empty_str(payload.get("tenantfullname")),
        "tenantemail": _first_non_empty_str(payload.get("tenantemail")),
        "houseId": _first_non_empty_str(
            payload.get("houseId"), payload.get("propertyId")
        ),
        "houseCode": _first_non_empty_str(
            payload.get("houseCode"), payload.get("house_code")
        ),
        "checkIn": _first_non_empty_str(
            payload.get("checkIn"), payload.get("check_in")
        ),
        "checkOut": _first_non_empty_str(
            payload.get("checkOut"), payload.get("check_out")
        ),
        "state": _first_non_empty_str(payload.get("state")),
        "city": _first_non_empty_str(payload.get("city")),
        "street": _first_non_empty_str(payload.get("street")),
        "image": _first_non_empty_str(payload.get("image")),
        "RentPrice": payload.get("RentPrice"),
    }

    missing = [k for k in ("ownerId", "houseId", "houseCode") if not body[k]]
    if missing:
        raise BackendBookingError(
            f"Approved booking is missing required house data: {', '.join(missing)}."
        )

    note = _first_non_empty_str(approval_note, payload.get("approvalNote"))
    if note:
        body["approvalNote"] = note[:500]

    return {k: v for k, v in body.items() if v is not None}


def confirm_booking_in_backend(
    *,
    run_id: str,
    user_id: str,
    payload: dict[str, Any],
    approval_note: str | None = None,
) -> dict[str, Any]:
    internal_key = get_expected_internal_key()
    if not internal_key:
        raise BackendBookingError(
            "AGENT_INTERNAL_API_KEY is not configured for booking confirmation."
        )

    bookings_path = (
        os.getenv("BACKEND_BOOKINGS_PATH") or "/api/booking/agent-create"
    ).strip()
    if not bookings_path.startswith("/"):
        bookings_path = f"/{bookings_path}"

    url = f"{get_core_backend_url()}{bookings_path}"
    headers = {
        "Content-Type": "application/json",
        "X-Run-Id": run_id,
        "X-User-Id": user_id,
        "X-Agent-Internal-Key": internal_key,
    }
    request_body = build_booking_payload(
        user_id=user_id,
        payload=payload,
        approval_note=approval_note,
    )

    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.post(url, json=request_body, headers=headers)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        raise BackendBookingError(
            f"Booking route returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.HTTPError as exc:
        raise BackendBookingError(
            f"Failed to reach booking route at {url}: {exc}"
        ) from exc

    return data if isinstance(data, dict) else {"booked": True, "data": data}


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class AgentTurnPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    thread_id: str | None = None
    message: str | None = None
    decision: str | dict[str, Any] | None = None
    tenant_id: str | None = None


class StartRunBody(BaseModel):
    prompt: str = Field(..., min_length=1)
    threadId: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class DecideApprovalBody(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = None


class ListHousesInput(BaseModel):
    limit: int = Field(default=5, ge=1, le=25)


class CreateBookingInput(BaseModel):
    house_id: str = Field(description="House ObjectId or houseCode such as ARTPTO05")
    tenant_id: str = Field(
        default="unknown",
        description="Tenant User ObjectId if provided, otherwise 'unknown'",
    )
    check_in_date: str = Field(description="Check-in date in YYYY-MM-DD format")
    check_out_date: str = Field(description="Check-out date in YYYY-MM-DD format")


class InvokeRequest(BaseModel):
    runId: str = Field(..., min_length=1)
    threadId: str = Field(..., min_length=1)
    userId: str = Field(..., min_length=1)
    prompt: str = Field(..., min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)


class ResumeRequest(BaseModel):
    runId: str = Field(..., min_length=1)
    threadId: str = Field(..., min_length=1)
    userId: str = Field(..., min_length=1)
    approvalId: str = Field(..., min_length=1)
    approved: bool
    payload: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class AgentStep(BaseModel):
    stepIndex: int
    nodeOrAgent: str
    toolName: str | None = None
    summary: str


class ProposedAction(BaseModel):
    toolName: str
    actionSummary: str
    payload: dict[str, Any]


class AgentExecutionResponse(BaseModel):
    runId: str
    threadId: str
    status: Literal["awaiting_approval", "completed", "failed"]
    steps: list[AgentStep] = Field(default_factory=list)
    proposedAction: ProposedAction | None = None
    output: dict[str, Any] | str | None = None
    error: str | None = None


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


# ---------------------------------------------------------------------------
# MongoDB & Validation Helpers
# ---------------------------------------------------------------------------

def _get_houses_collection():
    return get_database()["houses"]


def _get_users_collection():
    return get_database()["users"]


def _is_valid_object_id(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        ObjectId(value.strip())
        return True
    except InvalidId:
        return False


def _to_object_id(value: Any) -> ObjectId | None:
    if isinstance(value, ObjectId):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return ObjectId(value.strip())
    except InvalidId:
        return None


def _serialize_doc(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    oid = out.pop("_id", None)
    if oid is not None and "id" not in out:
        out["id"] = str(oid)
    return out


def _check_rate_limit(client_key: str) -> bool:
    now = time.time()
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    timestamps = [
        ts for ts in _rate_limit_buckets.get(client_key, []) if ts > window_start
    ]
    if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
        _rate_limit_buckets[client_key] = timestamps
        return False
    timestamps.append(now)
    _rate_limit_buckets[client_key] = timestamps
    return True


def _validate_turn_body(raw_body: dict[str, Any]) -> tuple[bool, int, str]:
    thread_id = raw_body.get("thread_id")
    message = raw_body.get("message")
    decision = raw_body.get("decision")
    tenant_id = raw_body.get("tenant_id")

    if not isinstance(thread_id, str) or len(thread_id.strip()) == 0:
        return False, 400, "thread_id is required"
    if len(thread_id.strip()) > MAX_THREAD_ID_LENGTH:
        return False, 400, f"thread_id exceeds {MAX_THREAD_ID_LENGTH} character limit"
    if message is not None and not isinstance(message, str):
        return False, 400, "message must be a string"
    if isinstance(message, str) and len(message) > MAX_MESSAGE_LENGTH:
        return False, 400, f"message exceeds {MAX_MESSAGE_LENGTH} character limit"
    if decision is None and (not isinstance(message, str) or len(message.strip()) == 0):
        return False, 400, "message is required when decision is not provided"
    if tenant_id is not None and not isinstance(tenant_id, str):
        return False, 400, "tenant_id must be a string"

    if decision is not None:
        is_valid_str = isinstance(decision, str) and decision in {"approve", "reject"}
        is_valid_obj = (
            isinstance(decision, dict) and isinstance(decision.get("approved"), bool)
        )
        if not (is_valid_str or is_valid_obj):
            return (
                False,
                400,
                'Invalid decision payload. Expected "approve", "reject", or { approved: boolean }.',
            )

    return True, 200, ""


async def _find_house_by_id_or_code(house_identifier: str) -> dict[str, Any] | None:
    houses_col = _get_houses_collection()
    oid = _to_object_id(house_identifier)
    if oid is not None:
        by_id = await houses_col.find_one({"_id": oid})
        if by_id:
            return by_id
    return await houses_col.find_one(
        {
            "houseCode": {
                "$regex": f"^{re.escape(house_identifier.strip())}$",
                "$options": "i",
            }
        }
    )


async def _resolve_tenant_info(raw_tenant_id: str | None = None) -> dict[str, Any]:
    users_col = _get_users_collection()

    if raw_tenant_id and _is_valid_object_id(raw_tenant_id):
        oid = ObjectId(raw_tenant_id.strip())
        user_by_id = await users_col.find_one({"_id": oid})
        if user_by_id:
            return {
                "tenantId": user_by_id["_id"],
                "tenantfullname": user_by_id.get("fullname")
                or user_by_id.get("fullName")
                or user_by_id.get("name"),
                "tenantemail": user_by_id.get("email"),
            }
        return {"tenantId": oid, "tenantfullname": None, "tenantemail": None}

    if DEFAULT_TENANT_ID and _is_valid_object_id(DEFAULT_TENANT_ID):
        default_oid = ObjectId(DEFAULT_TENANT_ID)
        default_user = await users_col.find_one({"_id": default_oid})
        return {
            "tenantId": default_user["_id"] if default_user else default_oid,
            "tenantfullname": (default_user or {}).get("fullname")
            or (default_user or {}).get("fullName")
            or (default_user or {}).get("name"),
            "tenantemail": (default_user or {}).get("email"),
        }

    fallback_user = await users_col.find_one({})
    if fallback_user:
        return {
            "tenantId": fallback_user["_id"],
            "tenantfullname": fallback_user.get("fullname")
            or fallback_user.get("fullName")
            or fallback_user.get("name"),
            "tenantemail": fallback_user.get("email"),
        }

    return {"tenantId": None, "tenantfullname": None, "tenantemail": None}


def _parse_iso_date(date_str: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# LangGraph Tools & StateGraph (for /api/agent/turn)
# ---------------------------------------------------------------------------

@tool("list_houses", args_schema=ListHousesInput)
async def list_houses_tool(limit: int = 5) -> str:
    """List available rental houses from MongoDB."""
    houses_col = _get_houses_collection()
    projection = {"houseCode": 1, "city": 1, "state": 1, "RentPrice": 1}
    cursor = houses_col.find({}, projection).limit(limit)
    docs = await cursor.to_list(length=limit)
    serialized = [
        {
            **{k: v for k, v in doc.items() if k != "_id"},
            "_id": str(doc["_id"]),
        }
        for doc in docs
    ]
    return json.dumps(serialized)


@tool("create_booking", args_schema=CreateBookingInput)
async def create_booking_tool(
    house_id: str,
    check_in_date: str,
    check_out_date: str,
    tenant_id: str = "unknown",
    config: RunnableConfig | None = None,
) -> str:
    """Create a house booking in MongoDB after human approval using a house ID or houseCode."""
    configurable = (config or {}).get("configurable", {})
    effective_tenant_id = configurable.get("tenant_id") or tenant_id

    decision = interrupt(
        {
            "action": "create_booking",
            "args": {
                "house_id": house_id,
                "tenant_id": effective_tenant_id,
                "check_in_date": check_in_date,
                "check_out_date": check_out_date,
            },
        }
    )

    approved = decision == "approve" or (
        isinstance(decision, dict) and decision.get("approved") is True
    )
    if not approved:
        return json.dumps(
            {
                "status": "rejected",
                "message": "Booking creation was rejected by the user; no database record was created.",
            }
        )

    house_doc = await _find_house_by_id_or_code(house_id)
    if not house_doc:
        return json.dumps(
            {
                "status": "error",
                "message": f'House not found for identifier "{house_id}".',
            }
        )

    check_in = _parse_iso_date(check_in_date)
    check_out = _parse_iso_date(check_out_date)
    rental_days = (
        max(0, round((check_out - check_in).total_seconds() / 86400))
        if (check_in is not None and check_out is not None)
        else 0
    )

    nightly_rate = float(house_doc.get("RentPrice") or 0)
    total_amount = nightly_rate * max(1, rental_days)
    tenant_info = await _resolve_tenant_info(effective_tenant_id)
    now = datetime.now(timezone.utc)

    booking_payload: dict[str, Any] = {
        "ownerId": house_doc.get("ownerId"),
        "ownerfullname": house_doc.get("ownerfullname"),
        "owneremail": house_doc.get("owneremail"),
        "houseId": house_doc.get("_id"),
        "houseCode": house_doc.get("houseCode"),
        "state": house_doc.get("state"),
        "city": house_doc.get("city"),
        "street": house_doc.get("street"),
        "image": house_doc.get("image"),
        "bookedAt": now,
        "ContractInitDay": check_in if check_in is not None else now,
        "leftdays": rental_days,
        "RentPrice": nightly_rate,
        "initialAmountToPay": total_amount,
        "paymentStatus": "unpaid",
        "notification": f"Stay {check_in_date} to {check_out_date}"[:100],
    }

    if tenant_info.get("tenantId") is not None:
        booking_payload["tenantId"] = tenant_info["tenantId"]
    if tenant_info.get("tenantfullname"):
        booking_payload["tenantfullname"] = tenant_info["tenantfullname"]
    if tenant_info.get("tenantemail"):
        booking_payload["tenantemail"] = tenant_info["tenantemail"]

    bookings_col = get_bookings_collection()
    insert_result = await bookings_col.insert_one(booking_payload)

    return json.dumps(
        {
            "status": "created",
            "bookingId": str(insert_result.inserted_id),
            "tenantId": (
                str(booking_payload["tenantId"])
                if booking_payload.get("tenantId")
                else None
            ),
            "houseCode": booking_payload.get("houseCode"),
            "paymentStatus": booking_payload.get("paymentStatus"),
        }
    )


tools = [list_houses_tool, create_booking_tool]
tool_node = ToolNode(tools)


def _build_llm():
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY is required to initialize the rental agent."
        )
    return ChatOpenAI(
        model=OPENROUTER_MODEL,
        temperature=0,
        max_completion_tokens=512,
        api_key=SecretStr(OPENROUTER_API_KEY),
        base_url="https://openrouter.ai/api/v1",
    ).bind_tools(tools)


async def call_model(state: AgentState) -> dict[str, Any]:
    llm = _build_llm()
    system_prompt = SystemMessage(
        content="You are a concise rental assistant. Use list_houses for lookups and create_booking when asked to book a house."
    )
    response = await llm.ainvoke([system_prompt, *state["messages"]])
    return {"messages": [response]}


checkpointer = MemorySaver()
graph_builder = StateGraph(AgentState)
graph_builder.add_node("agent", call_model)
graph_builder.add_node("tools", tool_node)
graph_builder.add_edge(START, "agent")
graph_builder.add_conditional_edges(
    "agent",
    tools_condition,
    {"tools": "tools", END: END},
)
graph_builder.add_edge("tools", "agent")
graph = graph_builder.compile(checkpointer=checkpointer)


def _extract_auth_tenant_id(request: Request) -> str | None:
    auth_obj = getattr(request.state, "auth", None)
    if isinstance(auth_obj, dict):
        tenant = auth_obj.get("tenantId")
        if isinstance(tenant, str) and tenant.strip():
            return tenant.strip()
    header_tenant = request.headers.get("x-tenant-id")
    if header_tenant and header_tenant.strip():
        return header_tenant.strip()
    return None


# ---------------------------------------------------------------------------
# Sidecar / Orchestration Helpers (for /invoke, /resume, /runs, /approvals)
# ---------------------------------------------------------------------------

def extract_role(context: dict[str, Any]) -> Literal["tenant", "owner"]:
    raw_role = str(context.get("role") or "tenant").strip().lower()
    return "owner" if raw_role == "owner" else "tenant"


def extract_house_code(context: dict[str, Any], prompt: str) -> str:
    for key in ("houseCode", "house_code"):
        val = str(context.get(key) or "").strip()
        if val:
            return val
    match = re.search(
        r"\b(?:house\s*(?:with\s*)?code|code)\s*[:#-]?\s*([A-Za-z0-9_-]+)",
        prompt,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""


async def find_available_house_by_code(house_code: str) -> dict[str, Any]:
    base_url = get_core_backend_url()
    url = f"{base_url}/api/house/available-by-code/{quote(house_code, safe='')}"
    print("Im at agent - routes - find_available_house_by_code - line 642 - house_code:  ",{house_code})
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        raise HouseLookupError(
            f"Could not reach house lookup at {base_url}."
        ) from exc

    if response.status_code == status.HTTP_404_NOT_FOUND:
        raise HouseLookupError(
            f"No available house was found with house code '{house_code}'."
        )
    if response.is_error:
        raise HouseLookupError(
            f"House lookup failed with HTTP {response.status_code}."
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise HouseLookupError("Backend returned invalid JSON for the house.") from exc

    house = data.get("house") if isinstance(data, dict) else None
    if not isinstance(house, dict):
        raise HouseLookupError("Backend returned no house record.")
    return house


async def find_house_by_code_for_owner(
    house_code: str, owner_id: str
) -> dict[str, Any]:
    base_url = get_core_backend_url()
    encoded_code = quote(house_code, safe="")
    headers = {"X-Agent-Internal-Key": get_expected_internal_key()}
    candidate_urls = [
        f"{base_url}/api/house/by-code/{encoded_code}",
        f"{base_url}/api/house/available-by-code/{encoded_code}",
    ]
    last_error = f"No house was found with house code '{house_code}'."

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for url in candidate_urls:
                response = await client.get(url, headers=headers)
                if response.status_code == status.HTTP_404_NOT_FOUND:
                    continue
                if response.is_error:
                    last_error = f"House lookup failed with HTTP {response.status_code}."
                    continue
                try:
                    data = response.json()
                except ValueError as exc:
                    raise HouseLookupError(
                        "Backend returned invalid JSON for the house."
                    ) from exc

                house = data.get("house") if isinstance(data, dict) else None
                if isinstance(house, dict):
                    house_owner_id = str(
                        house.get("ownerId") or house.get("userId") or ""
                    ).strip()
                    if house_owner_id and house_owner_id != owner_id.strip():
                        raise HouseLookupError(
                            f"House '{house_code}' does not belong to owner '{owner_id}'."
                        )
                    return house
    except httpx.HTTPError as exc:
        raise HouseLookupError(
            f"Could not reach house lookup at {base_url}."
        ) from exc

    raise HouseLookupError(last_error)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/health")
async def agent_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "backend-fastapi-agent",
        "openrouter_configured": bool(OPENROUTER_API_KEY),
    }


@router.post("/turn")
async def agent_turn(request: Request, payload: AgentTurnPayload):
    client_ip = request.client.host if request.client else "unknown"
    if not _check_rate_limit(client_ip):
        return JSONResponse(
            status_code=429,
            content={
                "message": "Too many agent requests. Please wait a minute and try again."
            },
        )

    raw_body = payload.model_dump()
    is_valid, status_code, error_msg = _validate_turn_body(raw_body)
    if not is_valid:
        return JSONResponse(status_code=status_code, content={"message": error_msg})

    scoped_thread_id_for_error: str | None = None

    try:
        assert payload.thread_id is not None
        decision = payload.decision

        verified_tenant_id = _extract_auth_tenant_id(request)
        if not verified_tenant_id:
            resolved = await _resolve_tenant_info(payload.tenant_id)
            if resolved.get("tenantId") is not None:
                verified_tenant_id = str(resolved["tenantId"])

        if not verified_tenant_id:
            return JSONResponse(
                status_code=401,
                content={"message": "Authenticated tenant context required"},
            )

        raw_thread_id = payload.thread_id.strip()
        scoped_thread_id = (
            raw_thread_id
            if raw_thread_id.startswith(f"{verified_tenant_id}::")
            else f"{verified_tenant_id}::{raw_thread_id}"
        )
        scoped_thread_id_for_error = scoped_thread_id

        config: RunnableConfig = {
            "configurable": {
                "thread_id": scoped_thread_id,
                "tenant_id": verified_tenant_id,
            },
            "metadata": {
                "tenant_id": verified_tenant_id,
                "raw_thread_id": raw_thread_id,
                "scoped_thread_id": scoped_thread_id,
                "is_resume": decision is not None,
            },
        }

        if decision is not None:
            snapshot = await graph.aget_state(config)
            checkpoint_tenant_id = (
                (snapshot.config or {}).get("configurable", {}) or {}
            ).get("tenant_id")

            tasks = getattr(snapshot, "tasks", None) or []
            if len(tasks) == 0:
                return JSONResponse(
                    status_code=409,
                    content={
                        "message": "No interrupted workflow found for this thread to resume"
                    },
                )

            if checkpoint_tenant_id and checkpoint_tenant_id != verified_tenant_id:
                return JSONResponse(
                    status_code=403,
                    content={"message": "Forbidden: thread belongs to another tenant"},
                )

            graph_input: Any = Command(resume=decision)
        else:
            trimmed_message = (payload.message or "").strip()
            graph_input = {"messages": [HumanMessage(content=trimmed_message)]}

        result = await graph.ainvoke(graph_input, config)

        created_booking_id: str | None = None
        created_tenant_id: str | None = None

        messages = result.get("messages", []) if isinstance(result, dict) else []
        for msg in reversed(messages):
            if isinstance(msg, ToolMessage) and isinstance(msg.content, str):
                try:
                    parsed = json.loads(msg.content)
                    if isinstance(parsed, dict) and parsed.get("status") == "created":
                        if parsed.get("bookingId"):
                            created_booking_id = str(parsed["bookingId"])
                        if parsed.get("tenantId"):
                            created_tenant_id = str(parsed["tenantId"])
                        break
                except Exception:
                    pass

        interrupt_values: list[Any] = []
        raw_interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
        if isinstance(raw_interrupts, list) and len(raw_interrupts) > 0:
            for item in raw_interrupts:
                interrupt_values.append(getattr(item, "value", item))

        if not interrupt_values:
            latest_snapshot = await graph.aget_state(config)
            for task in getattr(latest_snapshot, "tasks", None) or []:
                for intr in getattr(task, "interrupts", None) or []:
                    interrupt_values.append(getattr(intr, "value", intr))

        if len(interrupt_values) > 0:
            return JSONResponse(
                status_code=200,
                content={
                    "thread_id": scoped_thread_id,
                    "status": "interrupted",
                    "interrupts": interrupt_values,
                    "reply": "",
                },
            )

        last_msg = messages[-1] if messages else None
        reply = (
            last_msg.content
            if isinstance(last_msg, AIMessage) and isinstance(last_msg.content, str)
            else ""
        )

        response_body: dict[str, Any] = {
            "thread_id": scoped_thread_id,
            "status": "completed",
            "interrupts": [],
            "reply": reply,
        }
        if created_booking_id:
            response_body["booking_id"] = created_booking_id
        if created_tenant_id:
            response_body["tenant_id"] = created_tenant_id

        return JSONResponse(status_code=200, content=response_body)
    except Exception as exc:
        print(
            f"[AgentRouter] Failed to process agent turn (thread={scoped_thread_id_for_error}): {exc}"
        )
        return JSONResponse(
            status_code=500,
            content={"message": "Failed to process agent turn"},
        )


@router.post(
    "/invoke",
    response_model=AgentExecutionResponse,
    dependencies=[Depends(verify_internal_key)],
)
async def invoke_agent(req: InvokeRequest) -> AgentExecutionResponse:
    role = extract_role(req.context)
    house_code = extract_house_code(req.context, req.prompt)
    if not house_code:
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="failed",
            steps=[],
            error="Provide a houseCode to look up a house.",
        )

    if role == "owner":
        try:
            house = await find_house_by_code_for_owner(house_code, req.userId)
        except HouseLookupError as exc:
            return AgentExecutionResponse(
                runId=req.runId,
                threadId=req.threadId,
                status="failed",
                steps=[
                    AgentStep(
                        stepIndex=0,
                        nodeOrAgent="owner_house_lookup",
                        toolName="find_house_by_code_for_owner",
                        summary=f"Owner house lookup failed for code {house_code}.",
                    )
                ],
                error=str(exc),
            )

        resolved_code = str(house.get("houseCode") or house_code)
        resolved_id = str(house.get("_id") or "").strip()
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="completed",
            steps=[
                AgentStep(
                    stepIndex=0,
                    nodeOrAgent="owner_house_lookup",
                    toolName="find_house_by_code_for_owner",
                    summary=f"Resolved house {resolved_code} for owner {req.userId}.",
                ),
                AgentStep(
                    stepIndex=1,
                    nodeOrAgent="owner_status_summary",
                    summary=f"Prepared house summary for {resolved_code}.",
                ),
            ],
            proposedAction=None,
            output={
                "role": "owner",
                "houseCode": resolved_code,
                "houseId": resolved_id,
                "city": house.get("city"),
                "state": house.get("state"),
                "street": house.get("street"),
                "RentPrice": house.get("RentPrice"),
                "checkIn": req.context.get("checkIn"),
                "checkOut": req.context.get("checkOut"),
            },
            error=None,
        )

    try:
        house = await find_available_house_by_code(house_code)
    except HouseLookupError as exc:
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="failed",
            steps=[
                AgentStep(
                    stepIndex=0,
                    nodeOrAgent="house_lookup",
                    toolName="find_available_house_by_code",
                    summary=f"House lookup failed for code {house_code}.",
                )
            ],
            error=str(exc),
        )

    house_id = str(house.get("_id") or "").strip()
    owner_id = str(house.get("ownerId") or "").strip()
    if not house_id or not owner_id:
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="failed",
            steps=[
                AgentStep(
                    stepIndex=0,
                    nodeOrAgent="house_lookup",
                    toolName="find_available_house_by_code",
                    summary=f"Found house {house_code}, but its owner or ID is missing.",
                )
            ],
            error="The available house record is missing its ownerId or database ID.",
        )

    tenant_fullname = _first_non_empty_str(
        req.context.get("tenantfullname")
    )
    tenant_email = _first_non_empty_str(req.context.get("tenantemail"))
    if tenant_fullname is None or tenant_email is None:
        tenant_info = await _resolve_tenant_info(req.userId)
        tenant_fullname = tenant_fullname or _first_non_empty_str(
            tenant_info.get("tenantfullname")
        )
        tenant_email = tenant_email or _first_non_empty_str(
            tenant_info.get("tenantemail")
        )

    booking_payload = {
        "ownerId": owner_id,
        "ownerfullname": house.get("ownerfullname"),
        "owneremail": house.get("owneremail"),
        "tenantId": req.userId,
        "tenantfullname": tenant_fullname,
        "tenantemail": tenant_email,
        "houseId": house_id,
        "houseCode": str(house.get("houseCode") or house_code),
        "state": house.get("state"),
        "city": house.get("city"),
        "street": house.get("street"),
        "image": house.get("image"),
        "RentPrice": house.get("RentPrice"),
        "checkIn": req.context.get("checkIn"),
        "checkOut": req.context.get("checkOut"),
    }
    city = str(house.get("city") or "").strip()
    state_name = str(house.get("state") or "").strip()
    location = ", ".join(part for part in (city, state_name) if part)
    action_summary = f"Create a booking for {house_code}"
    if location:
        action_summary += f" in {location}"

    return AgentExecutionResponse(
        runId=req.runId,
        threadId=req.threadId,
        status="awaiting_approval",
        steps=[
            AgentStep(
                stepIndex=0,
                nodeOrAgent="house_lookup",
                toolName="find_available_house_by_code",
                summary=f"Found available house {house_code}.",
            )
        ],
        proposedAction=ProposedAction(
            toolName="confirm_booking_in_backend",
            actionSummary=action_summary,
            payload=booking_payload,
        ),
        output=None,
        error=None,
    )


@router.post(
    "/resume",
    response_model=AgentExecutionResponse,
    dependencies=[Depends(verify_internal_key)],
)
async def resume_agent(req: ResumeRequest) -> AgentExecutionResponse:
    if not req.approved:
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="completed",
            steps=[
                AgentStep(
                    stepIndex=1,
                    nodeOrAgent="hitl_gate",
                    toolName="confirm_booking_in_backend",
                    summary=req.note or "Booking creation rejected by human reviewer.",
                )
            ],
            output={"approved": False},
            error=None,
        )

    try:
        booking = await asyncio.to_thread(
            confirm_booking_in_backend,
            run_id=req.runId,
            user_id=req.userId,
            payload=req.payload,
            approval_note=req.note,
        )
    except BackendBookingError as exc:
        return AgentExecutionResponse(
            runId=req.runId,
            threadId=req.threadId,
            status="failed",
            steps=[
                AgentStep(
                    stepIndex=1,
                    nodeOrAgent="hitl_gate",
                    toolName="confirm_booking_in_backend",
                    summary="Booking callback failed after approval.",
                )
            ],
            error=str(exc),
        )

    return AgentExecutionResponse(
        runId=req.runId,
        threadId=req.threadId,
        status="completed",
        steps=[
            AgentStep(
                stepIndex=1,
                nodeOrAgent="hitl_gate",
                toolName="confirm_booking_in_backend",
                summary="Approved and created booking.",
            )
        ],
        output={"approved": True, "booking": booking},
        error=None,
    )


@router.post("/runs")
async def create_agent_run(request: Request, body: StartRunBody):
    tenant_id = _extract_auth_tenant_id(request)
    context_tenant_id = _first_non_empty_str(body.context.get("tenantId"))
    if context_tenant_id and (
        not tenant_id or tenant_id.lower() in {"unknown", "anonymous"}
    ):
        tenant_id = context_tenant_id
    if not tenant_id:
        resolved = await _resolve_tenant_info(None)
        tenant_id = (
            str(resolved["tenantId"]) if resolved.get("tenantId") else "anonymous"
        )

    db = get_database()
    runs_col = db["agentruns"]
    approvals_col = db["agentapprovals"]

    run_id = str(uuid4())
    thread_id = (body.threadId or "").strip() or f"thread-{uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()

    invoked = await invoke_agent(
        InvokeRequest(
            runId=run_id,
            threadId=thread_id,
            userId=tenant_id,
            prompt=body.prompt.strip(),
            context=body.context,
        )
    )

    pending_approval: dict[str, Any] | None = None
    run_status = invoked.status
    if invoked.status == "awaiting_approval" and invoked.proposedAction is not None:
        approval_doc = {
            "id": str(uuid4()),
            "runId": run_id,
            "userId": tenant_id,
            "toolName": invoked.proposedAction.toolName,
            "actionSummary": invoked.proposedAction.actionSummary,
            "proposedPayload": invoked.proposedAction.payload,
            "status": "pending",
            "createdAt": now,
        }
        await approvals_col.insert_one(approval_doc)
        pending_approval = _serialize_doc(approval_doc)

    run_doc = {
        "id": run_id,
        "threadId": thread_id,
        "userId": tenant_id,
        "status": run_status,
        "prompt": body.prompt.strip(),
        "steps": [s.model_dump() for s in invoked.steps],
        "pendingApproval": pending_approval,
        "output": invoked.output,
        "error": invoked.error,
        "createdAt": now,
        "updatedAt": now,
    }
    await runs_col.insert_one(run_doc)
    return JSONResponse(status_code=200, content=_serialize_doc(run_doc))


@router.get("/runs")
async def list_agent_runs(limit: int = 20):
    safe_limit = min(max(limit, 1), 100)
    runs_col = get_database()["agentruns"]
    docs = (
        await runs_col.find({})
        .sort("createdAt", -1)
        .limit(safe_limit)
        .to_list(safe_limit)
    )
    return [_serialize_doc(d) for d in docs]


@router.get("/runs/{run_id}")
async def get_agent_run(run_id: str):
    runs_col = get_database()["agentruns"]
    doc = await runs_col.find_one({"id": run_id})
    if not doc:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return _serialize_doc(doc)


@router.get("/approvals/pending")
async def list_pending_approvals():
    approvals_col = get_database()["agentapprovals"]
    docs = await approvals_col.find({"status": "pending"}).to_list(100)
    return [_serialize_doc(d) for d in docs]


@router.post("/approvals/{approval_id}/decision")
async def decide_agent_approval(
    request: Request, approval_id: str, body: DecideApprovalBody
):
    tenant_id = _extract_auth_tenant_id(request) or "unknown"
    db = get_database()
    approvals_col = db["agentapprovals"]
    runs_col = db["agentruns"]

    next_status = "approved" if body.decision == "approve" else "rejected"
    approval = await approvals_col.find_one_and_update(
        {"id": approval_id, "status": "pending"},
        {
            "$set": {
                "status": next_status,
                "note": body.note,
                "decidedAt": datetime.now(timezone.utc).isoformat(),
            }
        },
        return_document=True,
    )
    if not approval:
        raise HTTPException(status_code=404, detail="Pending approval not found")

    run_doc = await runs_col.find_one({"id": approval["runId"]})
    if not run_doc:
        raise HTTPException(status_code=404, detail="Associated agent run not found")

    resumed = await resume_agent(
        ResumeRequest(
            runId=approval["runId"],
            threadId=run_doc["threadId"],
            userId=tenant_id,
            approvalId=approval_id,
            approved=body.decision == "approve",
            payload=approval.get("proposedPayload") or {},
            note=body.note,
        )
    )

    final_status = "rejected" if body.decision == "reject" else resumed.status
    merged_steps = list(run_doc.get("steps") or []) + [
        s.model_dump() for s in resumed.steps
    ]
    now = datetime.now(timezone.utc).isoformat()

    updated = await runs_col.find_one_and_update(
        {"id": approval["runId"]},
        {
            "$set": {
                "status": final_status,
                "steps": merged_steps,
                "pendingApproval": None,
                "output": resumed.output,
                "error": resumed.error,
                "updatedAt": now,
            }
        },
        return_document=True,
    )
    return JSONResponse(status_code=200, content=_serialize_doc(updated or run_doc))
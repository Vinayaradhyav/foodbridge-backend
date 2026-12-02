from datetime import datetime, timezone
import uuid
from typing import Optional
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from app.core.security import get_current_user, get_optional_current_user, sanitize_no_sql
from app.database.mongodb import mongodb
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate

router = APIRouter(prefix="/requests", tags=["Normal Food Requests"])


class NormalRequestCreate(BaseModel):
    request_id: Optional[str] = None
    id: Optional[str] = None
    ngo_id: Optional[str] = None
    receiver_uid: Optional[str] = None
    ngo: Optional[str] = None
    organization_name: Optional[str] = None
    food: Optional[str] = None
    title: Optional[str] = None
    category: Optional[str] = "Cooked Meals"
    qty: Optional[str] = "50 meals"
    quantity: Optional[int] = 50
    purpose: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None
    phone: Optional[str] = None


class NormalRequestActionPayload(BaseModel):
    donor_id: Optional[str] = None
    donor_name: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[str] = None


def _serialize_request(doc: dict) -> dict:
    out = dict(doc)
    oid = str(out.pop("_id", "") or "")
    out["id"] = str(out.get("request_id") or out.get("id") or oid)
    out["request_id"] = out["id"]
    for k in ("created_at", "updated_at", "fulfilled_at"):
        if isinstance(out.get(k), datetime):
            out[k] = out[k].isoformat()
    return out


def _build_req_filter(request_id: str) -> dict:
    clean = request_id.strip()
    ors: list[dict] = [{"request_id": clean}, {"id": clean}]
    try:
        if len(clean) == 24:
            ors.append({"_id": ObjectId(clean)})
    except Exception:
        pass
    return {"$or": ors}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_normal_request(
    payload: NormalRequestCreate,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")

    clean = sanitize_no_sql(payload.model_dump())
    now = datetime.now(timezone.utc)
    req_id = (clean.get("request_id") or clean.get("id") or "").strip() or f"NRM-{uuid.uuid4().hex[:8].upper()}"

    uid = str(
        clean.get("ngo_id")
        or clean.get("receiver_uid")
        or (current_user or {}).get("firebase_uid")
        or (current_user or {}).get("id")
        or ""
    ).strip()
    org_name = str(
        clean.get("ngo")
        or clean.get("organization_name")
        or (current_user or {}).get("name")
        or "Community Receiver"
    ).strip()
    food_title = str(clean.get("food") or clean.get("title") or "Regular Food Request").strip()
    qty_num = int(clean.get("quantity") or 50)
    qty_label = str(clean.get("qty") or f"{qty_num} meals").strip()

    doc = {
        "id": req_id,
        "request_id": req_id,
        "ngo_id": uid,
        "receiver_uid": uid,
        "ngo": org_name,
        "food": food_title,
        "category": str(clean.get("category") or "Cooked Meals"),
        "qty": qty_label,
        "quantity": qty_num,
        "purpose": str(clean.get("purpose") or clean.get("description") or "").strip(),
        "location": str(clean.get("location") or (current_user or {}).get("location") or "Community Center").strip(),
        "phone": str(clean.get("phone") or (current_user or {}).get("phone") or "").strip(),
        "status": "Pending",
        "type": "NORMAL",
        "created_at": now,
        "updated_at": now,
    }

    await mongodb.db.normal_requests.update_one(
        {"request_id": req_id},
        {"$set": doc},
        upsert=True,
    )

    try:
        await create_notification(
            NotificationCreate(
                user_id="admin_broadcast",
                title=f"New Normal Food Request ({req_id})",
                message=f"{org_name} requested {food_title} ({qty_label}).",
                type="NORMAL_REQUEST",
                related_entity_id=req_id,
            )
        )
    except Exception:
        pass

    saved = await mongodb.db.normal_requests.find_one({"request_id": req_id}) or doc
    return _serialize_request(saved)


@router.get("")
async def list_normal_requests(
    ngo_id: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
):
    if mongodb.db is None:
        return []
    query: dict = {"status": {"$nin": ["DELETED", "Deleted"]}}
    if ngo_id and ngo_id.strip():
        uid = ngo_id.strip()
        query["$or"] = [{"ngo_id": uid}, {"receiver_uid": uid}]
    cursor = mongodb.db.normal_requests.find(query).sort("created_at", -1).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [_serialize_request(d) for d in docs]


@router.put("/{request_id}/approve")
async def approve_normal_request(
    request_id: str,
    payload: Optional[NormalRequestActionPayload] = None,
    current_user: dict = Depends(get_current_user),
):
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")
    now = datetime.now(timezone.utc)
    donor_label = (payload.donor_name if payload else None) or (payload.donor_id if payload else None) or "Verified Food Donor"
    target_status = (payload.status if payload and payload.status else "Approved")
    res = await mongodb.db.normal_requests.find_one_and_update(
        _build_req_filter(request_id),
        {"$set": {
            "status": target_status,
            "donor_id": donor_label,
            "donor_name": donor_label,
            "fulfilled_at": now,
            "updated_at": now,
        }},
        return_document=True,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Normal request not found")

    target_uid = str(res.get("ngo_id") or res.get("receiver_uid") or "").strip()
    if target_uid:
        try:
            await create_notification(
                NotificationCreate(
                    user_id=target_uid,
                    title=f"Food Request {target_status} ({res.get('request_id')})",
                    message=f"Your normal request for {res.get('food')} has been {target_status.lower()} and matched with {donor_label}.",
                    type="NORMAL_REQUEST_UPDATE",
                    related_entity_id=str(res.get("request_id") or request_id),
                )
            )
        except Exception:
            pass

    return _serialize_request(res)


@router.put("/{request_id}/reject")
async def reject_normal_request(
    request_id: str,
    payload: Optional[NormalRequestActionPayload] = None,
    current_user: dict = Depends(get_current_user),
):
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")
    now = datetime.now(timezone.utc)
    reason = ((payload.reason if payload else None) or "Rejected by Administrator").strip()
    res = await mongodb.db.normal_requests.find_one_and_update(
        _build_req_filter(request_id),
        {"$set": {
            "status": "Rejected",
            "rejection_reason": reason,
            "updated_at": now,
        }},
        return_document=True,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Normal request not found")

    target_uid = str(res.get("ngo_id") or res.get("receiver_uid") or "").strip()
    if target_uid:
        try:
            await create_notification(
                NotificationCreate(
                    user_id=target_uid,
                    title=f"Food Request Rejected ({res.get('request_id')})",
                    message=f"Your request for {res.get('food')} was rejected: {reason}",
                    type="NORMAL_REQUEST_REJECTED",
                    related_entity_id=str(res.get("request_id") or request_id),
                )
            )
        except Exception:
            pass

    return _serialize_request(res)


@router.delete("/{request_id}")
async def delete_normal_request(
    request_id: str,
    current_user: dict = Depends(get_current_user),
):
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")
    res = await mongodb.db.normal_requests.delete_many(_build_req_filter(request_id))
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Normal request not found")
    return {"status": "success", "request_id": request_id}

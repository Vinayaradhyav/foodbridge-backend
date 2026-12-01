from datetime import datetime, timezone
import uuid
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from app.core.security import get_current_user, sanitize_no_sql
from app.database.mongodb import mongodb
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate

router = APIRouter(prefix="/complaints", tags=["Issue Reports & Complaints"])


class ComplaintCreatePayload(BaseModel):
    complaint_id: Optional[str] = None
    order_id: Optional[str] = None
    donation_id: Optional[str] = None
    stage: Optional[str] = "post_delivery"
    category: str
    description: str
    reporter_name: Optional[str] = None
    reporter_role: Optional[str] = None
    reporter_phone: Optional[str] = None
    reporter_uid: Optional[str] = None
    target_name: Optional[str] = None
    target_role: Optional[str] = None
    target_phone: Optional[str] = None
    target_email: Optional[str] = None
    target_uid: Optional[str] = None
    ai_fraud_score: Optional[int] = 0
    ai_severity: Optional[str] = "LOW"
    ai_summary: Optional[str] = None
    ai_auto_suspended: Optional[bool] = False
    is_feedback: Optional[bool] = False


class ComplaintUpdatePayload(BaseModel):
    category: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    resolution_notes: Optional[str] = None


def _serialize_complaint(doc: dict) -> dict:
    out = dict(doc)
    if "_id" in out:
        out["_id"] = str(out["_id"])
    for k in ("created_at", "updated_at", "suspended_at", "restored_at"):
        if isinstance(out.get(k), datetime):
            out[k] = out[k].isoformat()
    return out


def _matches_order_variants(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    clean = str(raw).strip()
    no_hash = clean.lstrip("#")
    return list({clean, no_hash, f"#{no_hash}"})


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_complaint(
    payload: ComplaintCreatePayload,
    current_user: dict = Depends(get_current_user),
):
    """Persist an issue report/complaint in MongoDB Atlas so Donor, Receiver, Volunteer, and Admin see it live."""
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")

    clean_data = sanitize_no_sql(payload.model_dump())
    now = datetime.now(timezone.utc)
    cid = (clean_data.get("complaint_id") or "").strip() or f"CMP-{uuid.uuid4().hex[:8].upper()}"

    uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")
    role = str(clean_data.get("reporter_role") or current_user.get("role") or "User")
    name = str(clean_data.get("reporter_name") or current_user.get("name") or "FoodBridge User").strip()
    phone = str(clean_data.get("reporter_phone") or current_user.get("phone") or "")

    order_val = str(clean_data.get("order_id") or clean_data.get("donation_id") or "").strip().lstrip("#")
    don_val = str(clean_data.get("donation_id") or order_val).strip().lstrip("#")

    doc = {
        "id": cid,
        "complaint_id": cid,
        "order_id": order_val,
        "donation_id": don_val,
        "stage": clean_data.get("stage") or "post_delivery",
        "category": clean_data["category"].strip(),
        "issue_type": clean_data["category"].strip(),
        "description": clean_data["description"].strip(),
        "reporter_name": name,
        "reporter_role": role,
        "reporter_phone": phone,
        "reporter_uid": uid or str(clean_data.get("reporter_uid") or ""),
        "reported_by": f"{name} ({role})",
        "target_name": (clean_data.get("target_name") or "").strip(),
        "target_role": (clean_data.get("target_role") or "").strip(),
        "target_phone": (clean_data.get("target_phone") or "").strip(),
        "target_email": (clean_data.get("target_email") or "").strip(),
        "target_uid": (clean_data.get("target_uid") or "").strip(),
        "ai_fraud_score": int(clean_data.get("ai_fraud_score") or 0),
        "ai_severity": clean_data.get("ai_severity") or "LOW",
        "ai_summary": clean_data.get("ai_summary") or "",
        "ai_auto_suspended": bool(clean_data.get("ai_auto_suspended")),
        "is_feedback": bool(clean_data.get("is_feedback")),
        "status": "AI_AUTO_SUSPENDED" if clean_data.get("ai_auto_suspended") else ("FEEDBACK" if clean_data.get("is_feedback") else "OPEN"),
        "edited": False,
        "edit_history": [],
        "created_at": now,
        "updated_at": now,
        "timestamp": now.isoformat(),
    }

    await mongodb.db.complaints.update_one(
        {"complaint_id": cid},
        {"$set": doc},
        upsert=True,
    )

    try:
        await create_notification(NotificationCreate(
            user_id="admin",
            title=f"Issue Report ({cid})",
            message=f"{name} ({role}) reported '{doc['category']}' on order {order_val or don_val}: {doc['description'][:120]}",
            type="COMPLAINT_ALERT",
            related_entity_id=order_val or cid,
        ))
    except Exception:
        pass

    saved = await mongodb.db.complaints.find_one({"complaint_id": cid}) or doc
    return _serialize_complaint(saved)


@router.get("")
async def list_complaints(
    order_id: Optional[str] = Query(default=None),
    donation_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    current_user: dict = Depends(get_current_user),
):
    """List synced issue reports (Admin sees all; Donors/Receivers/Volunteers see reports for their orders or authored/targeted by them)."""
    if mongodb.db is None:
        return []

    role_upper = str(current_user.get("role") or "").upper()
    uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")
    phone = str(current_user.get("phone") or "").strip()

    filters: dict = {}
    order_variants = _matches_order_variants(order_id or donation_id)
    if order_variants:
        filters["$or"] = [
            {"order_id": {"$in": order_variants}},
            {"donation_id": {"$in": order_variants}},
        ]
    elif role_upper != "ADMIN":
        # Non-admin users without explicit order filter see reports they submitted, were targeted in, or on their active orders
        user_orders: list[str] = []
        async for d in mongodb.db.donations.find({
            "$or": [
                {"donor_id": uid},
                {"donor_uid": uid},
                {"accepted_by": uid},
                {"accepted_by_ngo_id": uid},
                {"assigned_volunteer_uid": uid},
            ]
        }, {"_id": 1, "donation_id": 1, "food_order_id": 1}).limit(100):
            for k in ("_id", "donation_id", "food_order_id"):
                if d.get(k):
                    user_orders.extend(_matches_order_variants(str(d[k])))

        or_conds: list[dict] = [
            {"reporter_uid": uid},
            {"target_uid": uid},
        ]
        if phone:
            or_conds.extend([{"reporter_phone": phone}, {"target_phone": phone}])
        if user_orders:
            or_conds.extend([
                {"order_id": {"$in": user_orders}},
                {"donation_id": {"$in": user_orders}},
            ])
        filters["$or"] = or_conds

    cursor = mongodb.db.complaints.find(filters).sort("created_at", -1).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [_serialize_complaint(d) for d in docs]


@router.put("/{complaint_id}")
async def update_complaint(
    complaint_id: str,
    payload: ComplaintUpdatePayload,
    current_user: dict = Depends(get_current_user),
):
    """Allow the original reporter or Admin to edit an existing issue report and sync everywhere."""
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")

    clean_cid = complaint_id.strip()
    existing = await mongodb.db.complaints.find_one({
        "$or": [{"complaint_id": clean_cid}, {"id": clean_cid}]
    })
    if not existing:
        raise HTTPException(status_code=404, detail="Complaint / issue report not found")

    role_upper = str(current_user.get("role") or "").upper()
    uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")
    name = str(current_user.get("name") or "").strip().lower()
    phone = str(current_user.get("phone") or "").strip()

    is_owner = (
        (uid and uid == str(existing.get("reporter_uid") or ""))
        or (phone and phone == str(existing.get("reporter_phone") or ""))
        or (name and name == str(existing.get("reporter_name") or "").strip().lower())
    )
    if role_upper != "ADMIN" and not is_owner:
        raise HTTPException(status_code=403, detail="Only the original reporter or Admin can edit this issue report.")

    clean_upd = sanitize_no_sql(payload.model_dump(exclude_unset=True))
    now = datetime.now(timezone.utc)
    update_fields: dict = {"updated_at": now}

    if clean_upd.get("category"):
        update_fields["category"] = str(clean_upd["category"]).strip()
        update_fields["issue_type"] = update_fields["category"]
    if clean_upd.get("description"):
        update_fields["description"] = str(clean_upd["description"]).strip()
    if role_upper == "ADMIN":
        if clean_upd.get("status"):
            update_fields["status"] = str(clean_upd["status"]).strip()
        if clean_upd.get("resolution_notes") is not None:
            update_fields["resolution_notes"] = str(clean_upd["resolution_notes"]).strip()

    if "category" in update_fields or "description" in update_fields:
        update_fields["edited"] = True
        update_fields["last_edited_by"] = f"{current_user.get('name', 'User')} ({current_user.get('role', 'USER')})"
        history_entry = {
            "edited_at": now.isoformat(),
            "edited_by": update_fields["last_edited_by"],
            "previous_category": existing.get("category"),
            "previous_description": existing.get("description"),
        }
        await mongodb.db.complaints.update_one(
            {"_id": existing["_id"]},
            {"$set": update_fields, "$push": {"edit_history": history_entry}},
        )
    else:
        await mongodb.db.complaints.update_one({"_id": existing["_id"]}, {"$set": update_fields})

    updated = await mongodb.db.complaints.find_one({"_id": existing["_id"]}) or existing
    return _serialize_complaint(updated)

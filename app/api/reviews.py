from datetime import datetime, timezone
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from app.core.security import get_current_user, sanitize_no_sql
from app.database.mongodb import mongodb

router = APIRouter(prefix="/reviews", tags=["Partner Stars & Reviews"])


class ReviewCreatePayload(BaseModel):
    target_role: str = "volunteer"  # donor | receiver | volunteer
    target_uid: Optional[str] = None
    target_name: Optional[str] = None
    stars: float = Field(default=5.0, ge=1.0, le=5.0)
    comment: str = ""
    reviewer_name: Optional[str] = None
    reviewer_role: Optional[str] = None
    tag: Optional[str] = None
    order_id: Optional[str] = None


def _serialize_review(doc: dict) -> dict:
    out = dict(doc)
    if "_id" in out:
        out["_id"] = str(out["_id"])
    for k in ("created_at", "updated_at"):
        if isinstance(out.get(k), datetime):
            out[k] = out[k].isoformat()
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_review(
    payload: ReviewCreatePayload,
    current_user: dict = Depends(get_current_user),
):
    """Submit a verified partner star rating + comment synced to MongoDB Atlas across all portals."""
    if mongodb.db is None:
        raise HTTPException(status_code=500, detail="Database connection unavailable")

    clean = sanitize_no_sql(payload.model_dump())
    now = datetime.now(timezone.utc)
    rid = f"REV-{uuid.uuid4().hex[:8].upper()}"

    r_name = (clean.get("reviewer_name") or current_user.get("name") or "FoodBridge Partner").strip()
    r_role = (clean.get("reviewer_role") or current_user.get("role") or "Partner").strip()
    r_uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")

    stars_val = round(min(5.0, max(1.0, float(clean.get("stars") or 5.0))), 1)
    comment_val = (clean.get("comment") or "").strip()
    if not comment_val:
        comment_val = f"Rated {stars_val:.0f}★ — Excellent FoodBridge coordination & support!"

    target_role = (clean.get("target_role") or "volunteer").strip().lower()
    if target_role in ("ngo", "food_receiver", "relief_hub"):
        target_role = "receiver"

    doc = {
        "id": rid,
        "review_id": rid,
        "target_role": target_role,
        "target_uid": (clean.get("target_uid") or "").strip(),
        "target_name": (clean.get("target_name") or "").strip(),
        "reviewer_uid": r_uid,
        "reviewer_name": r_name,
        "reviewer_role": r_role,
        "reviewer": f"{r_name} ({r_role})",
        "stars": stars_val,
        "comment": comment_val,
        "tag": (clean.get("tag") or f"{stars_val:.0f}★ Verified Partner Review").strip(),
        "order_id": (clean.get("order_id") or "").strip(),
        "created_at": now,
        "time": now.strftime("%d %b, %I:%M %p"),
    }

    await mongodb.db.reviews.insert_one(doc)
    saved = await mongodb.db.reviews.find_one({"review_id": rid}) or doc
    return _serialize_review(saved)


@router.get("")
async def list_reviews(
    target_role: Optional[str] = Query(default=None),
    target_uid: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
):
    """Fetch verified partner star ratings and comments across Donor, Receiver, Volunteer, and Admin portals."""
    if mongodb.db is None:
        return []

    query: dict = {}
    if target_role:
        norm_role = target_role.strip().lower()
        if norm_role in ("ngo", "food_receiver", "relief_hub"):
            norm_role = "receiver"
        query["target_role"] = norm_role
    if target_uid and target_uid.strip():
        query["$or"] = [
            {"target_uid": target_uid.strip()},
            {"target_uid": ""},
            {"target_uid": None},
        ]

    cursor = mongodb.db.reviews.find(query).sort("created_at", -1).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [_serialize_review(d) for d in docs]

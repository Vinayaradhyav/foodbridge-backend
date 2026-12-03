from fastapi import APIRouter, Body, HTTPException, Response, status, Depends
from typing import List, Optional
from pydantic import BaseModel
from app.schemas.donation import DonationCreate, DonationUpdate, DonationResponse
from app.services import donation_service
from app.services.workflow_service import WorkflowService
from app.core.security import get_current_user, get_optional_current_user, require_role

router = APIRouter(prefix="/donations", tags=["Donations"])

@router.get("/media/{file_id}")
async def get_donation_media(file_id: str):
    """Serve permanently persisted donation photos from MongoDB Atlas / disk fallback."""
    media_bytes = await donation_service.get_donation_media_bytes(file_id)
    if not media_bytes:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Donation photo not found")
    return Response(
        content=media_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )

@router.post("", response_model=DonationResponse)
async def create_donation(
    donation: DonationCreate,
    current_user: dict = Depends(require_role(["donor", "admin"]))
):
    """Create a new donation. Only donors can create donations."""
    return await donation_service.create_donation(current_user["firebase_uid"], donation)

@router.get("", response_model=List[DonationResponse])
async def get_all_donations(
    status: Optional[str] = None,
    donor_id: Optional[str] = None,
    skip: int = 0,
    limit: int = 500,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Get all public donations (OTPs redacted for unauthorized callers & volunteers)."""
    return await donation_service.get_donations(
        status=status, donor_id=donor_id, skip=skip, limit=limit, current_user=current_user
    )

@router.get("/me", response_model=List[DonationResponse])
async def get_my_donations(current_user: dict = Depends(require_role(["donor", "admin"]))):
    """Get all donations created by the currently authenticated donor."""
    return await donation_service.get_donations_by_donor(current_user["firebase_uid"], current_user=current_user)

RECEIVER_ROLES = ["ngo", "food_receiver", "receiver", "relief_hub", "admin"]

@router.get("/ngo/available", response_model=List[DonationResponse])
async def get_ngo_available_donations(
    skip: int = 0, limit: int = 100,
    current_user: dict = Depends(require_role(RECEIVER_ROLES))
):
    """Get available donations for an NGO/Receiver (excluding those they rejected)."""
    return await donation_service.get_available_for_ngo(current_user["firebase_uid"], skip=skip, limit=limit)

@router.get("/ngo/history", response_model=List[DonationResponse])
async def get_ngo_donation_history(
    skip: int = 0, limit: int = 100,
    current_user: dict = Depends(require_role(RECEIVER_ROLES))
):
    """Get history of donations accepted by this NGO/Receiver."""
    return await donation_service.get_ngo_history(current_user["firebase_uid"], skip=skip, limit=limit, current_user=current_user)

@router.get("/{donation_id}", response_model=DonationResponse)
async def get_donation(
    donation_id: str,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Get a specific donation by ID (OTP strictly redacted for volunteers & public callers)."""
    donation = await donation_service.get_donation_by_id(donation_id, current_user=current_user)
    if not donation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Donation not found")
    return donation

class AcceptDonationPayload(BaseModel):
    volunteer_name: Optional[str] = None
    status: Optional[str] = None
    ngo_name: Optional[str] = None
    delivery_mode: Optional[str] = None

@router.post("/{donation_id}/accept", response_model=DonationResponse)
async def accept_donation(
    donation_id: str,
    payload: Optional[AcceptDonationPayload] = Body(default=None),
    current_user: dict = Depends(require_role(RECEIVER_ROLES))
):
    """Accept a donation atomically (idempotent if retried by the same receiver)."""
    return await donation_service.accept_donation(
        donation_id,
        current_user["firebase_uid"],
        volunteer_name=payload.volunteer_name if payload else None,
        target_status=payload.status if payload else None,
        ngo_name=(payload.ngo_name if payload and payload.ngo_name else current_user.get("name")),
        delivery_mode=payload.delivery_mode if payload else None,
    )

@router.put("/{donation_id}/reject", response_model=DonationResponse)
async def reject_donation(
    donation_id: str,
    current_user: dict = Depends(require_role(RECEIVER_ROLES))
):
    """Reject an available donation."""
    return await donation_service.reject_donation(donation_id, current_user["firebase_uid"])

@router.put("/{donation_id}/confirm-receipt", response_model=DonationResponse)
async def confirm_receipt(
    donation_id: str,
    current_user: dict = Depends(require_role(RECEIVER_ROLES))
):
    """NGO/Receiver confirms receipt of a donation delivery."""
    return await WorkflowService.ngo_confirm_receipt(donation_id, current_user["firebase_uid"])

from pydantic import BaseModel

class HandoverCompletionPayload(BaseModel):
    otp: str
    proof_image: Optional[str] = None
    signature_base64: Optional[str] = None
    signer_name: Optional[str] = None
    quantity_confirmed: Optional[bool] = True
    condition_good: Optional[bool] = True

class OtpVerificationPayload(BaseModel):
    otp: str

@router.post("/{donation_id}/verify-pickup-otp")
async def verify_donor_pickup_otp(
    donation_id: str,
    payload: OtpVerificationPayload,
    current_user: dict = Depends(require_role(["volunteer", "admin", "ngo", "food_receiver", "receiver", "relief_hub"]))
):
    """
    Validates the Donor's 4-digit Pickup OTP strictly on backend when the volunteer or own-vehicle receiver arrives at donor pickup.
    Transitions donation to IN_TRANSIT.
    """
    doc = await donation_service.get_donation_by_id(donation_id, include_internal_otp=True)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    caller_role = str(current_user.get("role") or "").lower()
    if caller_role in {"ngo", "food_receiver", "receiver", "relief_hub"}:
        caller_uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")
        accepted_match = caller_uid and caller_uid in {
            str(doc.get("accepted_by") or ""),
            str(doc.get("accepted_by_ngo_id") or ""),
            str(doc.get("matched_receiver") or ""),
        }
        is_own = (
            bool(doc.get("is_own_vehicle"))
            or str(doc.get("delivery_mode") or "").upper() in {"RECEIVER_OWN_VEHICLE", "DONOR_DELIVERY"}
            or "own vehicle" in str(doc.get("volunteer_name") or "").lower()
        )
        if not accepted_match or not is_own:
            raise HTTPException(
                status_code=403,
                detail="Only the assigned volunteer, own-vehicle receiver, or admin can verify Donor Pickup OTP.",
            )

    cur_status = str(doc.get("status") or "").upper()
    if cur_status in {"COMPLETED", "DELIVERED", "CANCELLED", "EXPIRED"}:
        raise HTTPException(status_code=409, detail=f"Pickup OTP verification blocked: donation is already {cur_status}.")

    from app.database.mongodb import mongodb
    from datetime import datetime, timezone
    from bson import ObjectId

    now = datetime.now(timezone.utc)
    try:
        f = {"_id": ObjectId(doc["id"])}
    except Exception:
        f = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}

    raw_doc = await mongodb.db.donations.find_one(f)
    if raw_doc and raw_doc.get("otp_expires_at"):
        exp = raw_doc["otp_expires_at"]
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if now > exp:
            raise HTTPException(status_code=400, detail="Verification OTP has expired.")

    attempts = int((raw_doc or {}).get("failed_otp_attempts") or 0)
    if attempts >= 3:
        raise HTTPException(status_code=403, detail="Account suspended due to 3 consecutive invalid OTP attempts. Contact Admin for review.")

    stored_otp = str(doc.get("pickup_otp") or doc.get("handover_otp") or "").strip()
    provided_otp = str(payload.otp).strip()
    if not stored_otp or len(provided_otp) != 4 or not provided_otp.isdigit() or provided_otp != stored_otp:
        new_attempts = attempts + 1
        await mongodb.db.donations.update_one(
            f,
            {"$inc": {"failed_otp_attempts": 1}, "$set": {"updated_at": now}},
        )
        if new_attempts >= 3:
            uid = current_user.get("firebase_uid") or current_user.get("user_id")
            if uid:
                await mongodb.db.users.update_one(
                    {"$or": [{"firebase_uid": uid}, {"user_id": uid}]},
                    {"$set": {"status": "suspended", "verification_status": "SUSPENDED", "suspension_reason": "3 consecutive invalid handover OTP attempts.", "updated_at": now}},
                )
            raise HTTPException(status_code=403, detail="Account suspended due to 3 consecutive invalid OTP attempts. Contact Admin for review.")
        remaining = 3 - new_attempts
        raise HTTPException(status_code=400, detail=f"Invalid Donor Pickup OTP. {remaining} attempt(s) remaining before account suspension.")

    await mongodb.db.donations.update_one(
        f,
        {
            "$set": {
                "status": "IN_TRANSIT",
                "picked_up_at": now,
                "pickup_otp_verified_at": now,
                "pickup_verified_by": current_user.get("firebase_uid"),
                "failed_otp_attempts": 0,
                "updated_at": now,
            }
        },
    )
    return {
        "message": "Pickup OTP verified successfully. Food donation is now IN_TRANSIT.",
        "status": "IN_TRANSIT",
        "food_order_id": doc.get("food_order_id") or doc.get("donation_id"),
    }

@router.post("/{donation_id}/verify-delivery-otp")
async def verify_receiver_delivery_otp(
    donation_id: str,
    payload: OtpVerificationPayload,
    current_user: dict = Depends(require_role(["volunteer", "admin", "ngo", "food_receiver", "receiver"]))
):
    """
    Validates the Receiver's 4-digit Delivery OTP strictly on backend when the volunteer hands over food.
    Transitions donation to COMPLETED, blocks reuse, enforces attempt limits and expiry.
    """
    doc = await donation_service.get_donation_by_id(donation_id, include_internal_otp=True)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    from app.database.mongodb import mongodb
    from datetime import datetime, timezone
    from bson import ObjectId

    now = datetime.now(timezone.utc)
    try:
        f = {"_id": ObjectId(doc["id"])}
    except Exception:
        f = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}

    raw_doc = await mongodb.db.donations.find_one(f) or {}
    cur_status = str(raw_doc.get("status") or doc.get("status") or "").upper()
    if cur_status in {"COMPLETED", "DELIVERED"} or raw_doc.get("otp_verified") or raw_doc.get("handover_verified"):
        raise HTTPException(status_code=409, detail="OTP already verified and cannot be reused after delivery completion.")
    if cur_status in {"CANCELLED", "EXPIRED"}:
        raise HTTPException(status_code=400, detail=f"Cannot verify delivery OTP for {cur_status} donation.")

    if raw_doc.get("otp_expires_at"):
        exp = raw_doc["otp_expires_at"]
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if now > exp:
            raise HTTPException(status_code=400, detail="Delivery OTP has expired.")

    attempts = int(raw_doc.get("failed_otp_attempts") or 0)
    if attempts >= 5:
        raise HTTPException(status_code=429, detail="Too many invalid OTP attempts. Delivery verification locked.")

    stored_otp = str(doc.get("delivery_otp") or doc.get("handover_otp") or doc.get("pickup_otp") or "").strip()
    provided_otp = str(payload.otp).strip()
    if not stored_otp or len(provided_otp) != 4 or not provided_otp.isdigit() or provided_otp != stored_otp:
        await mongodb.db.donations.update_one(
            f,
            {"$inc": {"failed_otp_attempts": 1}, "$set": {"updated_at": now}},
        )
        raise HTTPException(status_code=400, detail="Invalid Receiver Delivery OTP. Ask the receiver for their confidential 4-digit OTP.")

    await mongodb.db.donations.update_one(
        f,
        {
            "$set": {
                "status": "COMPLETED",
                "completed_at": now,
                "otp_verified": True,
                "otp_verified_at": now,
                "otp_verified_by": current_user.get("firebase_uid"),
                "handover_verified": True,
                "handover_verified_at": now,
                "failed_otp_attempts": 0,
                "updated_at": now,
            }
        },
    )
    order_id = doc.get("food_order_id") or doc.get("donation_id")
    await mongodb.db.assignments.update_many(
        {"$or": [{"donation_id": doc["id"]}, *([{"donation_id": order_id}] if order_id else [])]},
        {"$set": {"status": "DELIVERED", "completed_at": now, "updated_at": now}},
    )
    return {
        "message": "Delivery OTP verified successfully! Food donation completed.",
        "status": "COMPLETED",
        "food_order_id": order_id,
    }


@router.post("/{donation_id}/complete-own-delivery")
async def complete_own_vehicle_delivery(
    donation_id: str,
    current_user: dict = Depends(require_role(RECEIVER_ROLES)),
):
    """
    Completes delivery directly (no second delivery OTP needed) when the Receiver collected
    using Own Vehicle or Donor Self-Delivery and has already passed donor pickup (IN_TRANSIT).
    """
    doc = await donation_service.get_donation_by_id(donation_id, include_internal_otp=True)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    from app.database.mongodb import mongodb
    from datetime import datetime, timezone
    from bson import ObjectId

    caller_uid = str(current_user.get("firebase_uid") or current_user.get("id") or "")
    caller_role = str(current_user.get("role") or "").lower()
    accepted_match = caller_uid and caller_uid in {
        str(doc.get("accepted_by") or ""),
        str(doc.get("accepted_by_ngo_id") or ""),
        str(doc.get("matched_receiver") or ""),
    }
    if caller_role != "admin" and not accepted_match:
        raise HTTPException(status_code=403, detail="Only the accepting receiver or admin can complete this own-vehicle delivery.")

    is_own_or_donor = (
        bool(doc.get("is_own_vehicle"))
        or str(doc.get("delivery_mode") or "").upper() in {"RECEIVER_OWN_VEHICLE", "DONOR_DELIVERY"}
        or "own vehicle" in str(doc.get("volunteer_name") or "").lower()
        or "donor self-delivery" in str(doc.get("volunteer_name") or "").lower()
    )
    if not is_own_or_donor:
        raise HTTPException(
            status_code=400,
            detail="Volunteer delivery requires Receiver 4-digit Handover OTP verification.",
        )

    cur_status = str(doc.get("status") or "").upper()
    if cur_status in {"COMPLETED", "DELIVERED"}:
        return {
            "message": "Delivery already completed.",
            "status": "COMPLETED",
            "food_order_id": doc.get("food_order_id") or doc.get("donation_id"),
        }
    if cur_status in {"AVAILABLE", "PENDING", "MATCHING", "MATCHED", "ACCEPTED"}:
        raise HTTPException(
            status_code=400,
            detail="Please collect the food from the donor using the Donor's 4-digit Pickup OTP before marking delivery complete.",
        )
    if cur_status in {"CANCELLED", "EXPIRED"}:
        raise HTTPException(status_code=400, detail=f"Cannot complete {cur_status} donation.")

    now = datetime.now(timezone.utc)
    try:
        f = {"_id": ObjectId(doc["id"])}
    except Exception:
        f = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}

    await mongodb.db.donations.update_one(
        f,
        {
            "$set": {
                "status": "COMPLETED",
                "completed_at": now,
                "otp_verified": True,
                "otp_verified_at": now,
                "handover_verified": True,
                "handover_verified_at": now,
                "completed_by_own_vehicle": True,
                "updated_at": now,
            }
        },
    )
    order_id = doc.get("food_order_id") or doc.get("donation_id")
    await mongodb.db.assignments.update_many(
        {"$or": [{"donation_id": doc["id"]}, *([{"donation_id": order_id}] if order_id else [])]},
        {"$set": {"status": "DELIVERED", "completed_at": now, "updated_at": now}},
    )
    return {
        "message": "Own-vehicle delivery marked COMPLETED!",
        "status": "COMPLETED",
        "food_order_id": order_id,
    }

@router.post("/{donation_id}/complete-handover")
async def complete_handover(
    donation_id: str,
    payload: HandoverCompletionPayload,
    current_user: dict = Depends(require_role(["volunteer", "ngo", "food_receiver", "receiver", "relief_hub", "admin"]))
):
    """
    Direct authoritative completion of a donation handover.
    Validates the 4-digit OTP, updates MongoDB with photo proof and signature,
    sets status to COMPLETED, and stores evidence in MongoDB.
    """
    return await WorkflowService.complete_donation_handover(
        donation_id=donation_id,
        user_id=current_user["firebase_uid"],
        otp=payload.otp,
        proof_image=payload.proof_image,
        signature_base64=payload.signature_base64,
        signer_name=payload.signer_name,
        quantity_confirmed=payload.quantity_confirmed if payload.quantity_confirmed is not None else True,
        condition_good=payload.condition_good if payload.condition_good is not None else True
    )

class AssignVolunteerPayload(BaseModel):
    volunteer_name: Optional[str] = None
    volunteer_phone: Optional[str] = None
    status: Optional[str] = "PICKUP_ASSIGNED"

@router.post("/{donation_id}/assign-volunteer", response_model=DonationResponse)
async def assign_volunteer(
    donation_id: str,
    payload: Optional[AssignVolunteerPayload] = Body(default=None),
    current_user: dict = Depends(require_role(["volunteer", "ngo", "food_receiver", "receiver", "relief_hub", "admin"]))
):
    """Assign a volunteer to a donation atomically and notify both Donor and Receiver."""
    return await donation_service.assign_volunteer_to_donation(
        donation_id=donation_id,
        volunteer_uid=current_user["firebase_uid"],
        volunteer_name=(payload.volunteer_name if payload and payload.volunteer_name else current_user.get("name")),
        volunteer_phone=(payload.volunteer_phone if payload and payload.volunteer_phone else current_user.get("phone")),
        target_status=(payload.status if payload and payload.status else "PICKUP_ASSIGNED"),
        current_user=current_user,
    )

class CancelVolunteerPayload(BaseModel):
    reason: Optional[str] = None

@router.post("/{donation_id}/cancel-volunteer", response_model=DonationResponse)
@router.put("/{donation_id}/cancel-volunteer", response_model=DonationResponse)
async def cancel_volunteer_assignment_endpoint(
    donation_id: str,
    payload: Optional[CancelVolunteerPayload] = Body(default=None),
    current_user: dict = Depends(require_role(["volunteer", "admin"]))
):
    """Release an active volunteer assignment back to all eligible volunteers."""
    return await donation_service.cancel_volunteer_assignment(
        donation_id=donation_id,
        volunteer_uid=current_user["firebase_uid"],
        reason=payload.reason if payload else None,
        current_user=current_user,
    )

class TrackingStatusPayload(BaseModel):
    status: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    notes: Optional[str] = None

@router.put("/{donation_id}/status", response_model=DonationResponse)
@router.post("/{donation_id}/status", response_model=DonationResponse)
async def update_donation_tracking_status(
    donation_id: str,
    payload: TrackingStatusPayload,
    current_user: dict = Depends(require_role(["donor", "volunteer", "ngo", "food_receiver", "receiver", "relief_hub", "admin"]))
):
    """Authoritative status transition endpoint for Donor, Assigned Receiver, Assigned Volunteer, and Admin."""
    return await donation_service.update_tracking_status(
        donation_id=donation_id,
        new_status=payload.status,
        current_user=current_user,
        latitude=payload.latitude,
        longitude=payload.longitude,
        notes=payload.notes,
    )

@router.put("/{donation_id}", response_model=DonationResponse)
async def update_donation(
    donation_id: str,
    donation_update: DonationUpdate,
    current_user: dict = Depends(require_role(["donor", "admin"]))
):
    """Update a donation. Enforces that only the owner can modify it."""
    return await donation_service.update_donation(
        donation_id=donation_id,
        donor_id=current_user["firebase_uid"],
        update_data=donation_update
    )

@router.post("/{donation_id}/cancel")
@router.put("/{donation_id}/cancel")
async def cancel_donation(
    donation_id: str,
    current_user: dict = Depends(require_role(["donor", "admin", "receiver", "volunteer"]))
):
    """Cancel a donation order across the platform."""
    return await donation_service.cancel_donation(
        donation_id=donation_id,
        donor_id=current_user.get("firebase_uid", "admin_super")
    )

@router.delete("/{donation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_donation(
    donation_id: str,
    current_user: dict = Depends(require_role(["donor", "admin", "receiver", "volunteer"]))
):
    """Delete a donation record permanently."""
    await donation_service.delete_donation(
        donation_id=donation_id,
        donor_id=current_user.get("firebase_uid", "admin_super")
    )
    return None

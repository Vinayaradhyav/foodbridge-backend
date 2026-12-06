from datetime import datetime, timezone
from bson import ObjectId
from app.database.mongodb import get_database
from app.models.assignment import AssignmentModel
from app.schemas.assignment import AssignmentCreate
from app.services.workflow_service import WorkflowService, log_audit, get_donation_collection
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate
from fastapi import HTTPException

async def get_assignment_collection():
    db = get_database()
    return db.assignments

async def create_assignment(data: AssignmentCreate):
    collection = await get_assignment_collection()
    new_assignment = AssignmentModel.create_new_assignment(data.model_dump())

    # Synchronize assignment OTP and Food Order ID from parent donation so all roles see one unified OTP
    donation_col = await get_donation_collection()
    donation = None
    try:
        donation = await donation_col.find_one({"_id": ObjectId(data.donation_id)})
    except Exception:
        donation = await donation_col.find_one({"$or": [{"donation_id": data.donation_id}, {"food_order_id": data.donation_id}]})
    if donation:
        from app.services.donation_service import _derive_canonical_order_and_otp
        canonical_order, canonical_otp = _derive_canonical_order_and_otp(donation)
        new_assignment["food_order_id"] = canonical_order
        new_assignment["pickup_otp"] = canonical_otp
        new_assignment["delivery_otp"] = canonical_otp
        new_assignment["handover_otp"] = canonical_otp

    result = await collection.insert_one(new_assignment)
    
    # Sync Donation Status
    if donation:
        old_status = donation.get("status")
        await donation_col.update_one(
            {"_id": donation["_id"]},
            {"$set": {"status": "ASSIGNED", "assigned_volunteer_id": data.volunteer_id, "updated_at": datetime.now(timezone.utc)}}
        )
        await log_audit("Donation", str(donation["_id"]), "Assigned to Volunteer", "system", old_status, "ASSIGNED")
        
    created = await collection.find_one({"_id": result.inserted_id})
    
    await log_audit("Assignment", str(result.inserted_id), "Created Assignment", "system", None, "PENDING")
    
    # Notify Volunteer
    await create_notification(NotificationCreate(
        user_id=data.volunteer_id,
        title="New Assignment",
        message="You have been assigned a new pickup and delivery task.",
        type="VOLUNTEER_ASSIGNED",
        related_entity_id=str(result.inserted_id)
    ))
    
    return AssignmentModel.format_for_response(created)

async def get_assignment_by_id(assignment_id: str):
    collection = await get_assignment_collection()
    try:
        doc = await collection.find_one({"_id": ObjectId(assignment_id)})
        return AssignmentModel.format_for_response(doc)
    except Exception:
        return None

async def get_available_assignments(volunteer_id: str):
    collection = await get_assignment_collection()
    cursor = collection.find({
        "volunteer_id": volunteer_id,
        "status": {"$in": ["PENDING", "ACCEPTED", "PICKING_UP", "PICKED_UP", "IN_TRANSIT"]},
    }).sort("assigned_at", -1)
    assignments = await cursor.to_list(length=100)
    results = [AssignmentModel.format_for_response(a) for a in assignments]
    seen_donation_ids = {str(r.get("donation_id") or "") for r in results}

    # Also include nearby/open donations awaiting volunteer pickup (from SmartAssignment / NGO acceptance)
    donation_col = await get_donation_collection()
    open_cursor = donation_col.find({
        "status": {"$in": ["ACCEPTED", "AVAILABLE", "MATCHED", "ASSIGNED"]},
        "$or": [
            {"assigned_volunteer_id": {"$in": [None, ""]}},
            {"assigned_volunteer_id": volunteer_id},
            {"notified_volunteer_ids": volunteer_id},
        ],
    }).sort("updated_at", -1).limit(50)
    open_donations = await open_cursor.to_list(length=50)
    for d in open_donations:
        did = str(d.get("_id") or d.get("donation_id") or "")
        if did in seen_donation_ids:
            continue
        if volunteer_id in (d.get("rejected_volunteer_ids") or []):
            continue
        assigned_vid = str(d.get("assigned_volunteer_id") or "")
        if assigned_vid and assigned_vid != volunteer_id:
            continue
        status_val = "ACCEPTED" if assigned_vid == volunteer_id else "PENDING"
        results.append({
            "assignment_id": did,
            "donation_id": did,
            "volunteer_id": volunteer_id,
            "ngo_id": str(d.get("accepted_by_ngo_id") or d.get("accepted_by") or ""),
            "status": status_val,
            "assigned_at": d.get("updated_at") or d.get("created_at") or datetime.now(timezone.utc),
            "pickup_location": d.get("pickup_location") or d.get("location") or "Pickup Location",
            "dropoff_location": d.get("dropoff_location") or d.get("ngo_address") or "Verified Receiver",
            "food_type": d.get("food_type") or "Prepared Meals",
            "quantity": d.get("quantity") or 0,
            "donor_name": d.get("donor_name") or "Donor",
            "food_order_id": d.get("food_order_id") or d.get("order_id") or "",
        })
    return results

async def get_active_assignments():
    collection = await get_assignment_collection()
    cursor = collection.find({
        "status": {"$in": ["PENDING", "ACCEPTED", "PICKING_UP", "PICKED_UP", "IN_TRANSIT"]}
    }).sort("assigned_at", -1)
    assignments = await cursor.to_list(length=1000)
    results = [AssignmentModel.format_for_response(a, redact_otp=False) for a in assignments]
    seen_donation_ids = {str(r.get("donation_id") or "") for r in results}

    # Merge live in-progress donations so Admin tracking shows every active delivery
    donation_col = await get_donation_collection()
    active_dons = await donation_col.find({
        "status": {"$in": ["ACCEPTED", "ASSIGNED", "PICKING_UP", "PICKED_UP", "IN_TRANSIT"]}
    }).sort("updated_at", -1).limit(200).to_list(length=200)
    for d in active_dons:
        did = str(d.get("_id") or d.get("donation_id") or "")
        if did in seen_donation_ids:
            continue
        results.append({
            "assignment_id": did,
            "donation_id": did,
            "volunteer_id": str(d.get("assigned_volunteer_id") or "Searching"),
            "ngo_id": str(d.get("accepted_by_ngo_id") or d.get("accepted_by") or ""),
            "status": str(d.get("status") or "ACCEPTED"),
            "assigned_at": d.get("updated_at") or d.get("created_at") or datetime.now(timezone.utc),
            "pickup_location": d.get("pickup_location") or d.get("location") or "",
            "dropoff_location": d.get("dropoff_location") or d.get("ngo_address") or "",
            "food_type": d.get("food_type") or "Prepared Meals",
            "quantity": d.get("quantity") or 0,
            "food_order_id": d.get("food_order_id") or d.get("order_id") or "",
        })
    return results

async def get_volunteer_history(volunteer_id: str):
    collection = await get_assignment_collection()
    cursor = collection.find({
        "volunteer_id": volunteer_id,
        "status": {"$in": ["DELIVERED", "CANCELLED"]}
    }).sort("completed_at", -1)
    assignments = await cursor.to_list(length=100)
    return [AssignmentModel.format_for_response(a) for a in assignments]

async def update_assignment_status(assignment_id: str, volunteer_id: str, new_status: str):
    return await WorkflowService.transition_assignment(assignment_id, volunteer_id, new_status)

from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import re
from fastapi import HTTPException
from bson import ObjectId

from app.models.emergency import (
    EmergencyRequestCreate,
    EmergencyRequestResponse,
    EmergencyRequestUpdate,
    EmergencyStatus,
    Urgency,
)
from app.database.mongodb import mongodb
from app.services.workflow_service import log_audit
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate

class EmergencyService:
    @staticmethod
    def _calculate_priority(urgency: Urgency, num_people: int, deadline: datetime) -> Dict[str, Any]:
        """Calculates priority score and returns an explainable breakdown of factors."""
        score = 0.0
        reasons = []

        # 1. Base score from urgency
        if urgency == Urgency.CRITICAL:
            score += 40.0
            reasons.append("Critical Urgency (+40)")
        elif urgency == Urgency.HIGH:
            score += 30.0
            reasons.append("High Urgency (+30)")
        elif urgency == Urgency.MEDIUM:
            score += 20.0
            reasons.append("Medium Urgency (+20)")
        elif urgency == Urgency.LOW:
            score += 10.0

        # 2. Scale based on people affected
        if num_people >= 1000:
            score += 30.0
            reasons.append("Massive scale: >1000 people (+30)")
        elif num_people >= 500:
            score += 20.0
            reasons.append("Large scale: >500 people (+20)")
        elif num_people >= 100:
            score += 10.0
            reasons.append("Medium scale: >100 people (+10)")
        elif num_people >= 50:
            score += 5.0

        # 3. Time factor
        now = datetime.now(timezone.utc)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)

        time_left = (deadline - now).total_seconds()
        if time_left < 0:
            score += 50.0
            reasons.append("Deadline Exceeded (+50)")
        elif time_left < 3600:
            score += 30.0
            reasons.append("Imminent deadline: <1 hour (+30)")
        elif time_left < 86400:
            score += 15.0
            reasons.append("Short deadline: <24 hours (+15)")
        elif time_left < 86400 * 3:
            score += 5.0

        return {
            "score": score,
            "explanation": " | ".join(reasons) if reasons else "Base Priority",
        }

    @staticmethod
    async def create_emergency(data: EmergencyRequestCreate) -> EmergencyRequestResponse:
        now = datetime.now(timezone.utc)
        cutoff_spam = now - timedelta(minutes=15)
        raw_loc = (getattr(data, "delivery_location", "") or "").strip()
        raw_food = (getattr(data, "food_category", "") or getattr(data, "food_type", "") or "").strip()
        ngo_id = getattr(data, "ngo_id", None) or getattr(data, "requester_id", None)

        # Anti-Spam Duplicate Flood Gate (3+ consecutive identical requests from same user & location)
        if ngo_id and raw_loc:
            recent_count = await mongodb.db.emergencies.count_documents({
                "$or": [{"ngo_id": ngo_id}, {"requester_id": ngo_id}],
                "delivery_location": {"$regex": f"^{re.escape(raw_loc)}$", "$options": "i"},
                "created_at": {"$gte": cutoff_spam},
                "status": {"$nin": ["CANCELLED", "FULFILLED"]}
            })
            if recent_count >= 3:
                auto_rej = {
                    "request_id": f"rej_{uuid.uuid4().hex[:8]}",
                    "ngo_id": ngo_id,
                    "food_category": raw_food,
                    "delivery_location": raw_loc,
                    "status": "AUTO_REJECTED",
                    "rejection_reason": "DUPLICATE_FLOOD_PROTECTION_3_PLUS",
                    "warning_message": "Excessive back-to-back emergency requests from this location.",
                    "created_at": now
                }
                await mongodb.db.emergencies.insert_one(auto_rej)
                try:
                    await mongodb.db.audit_logs.insert_one({
                        "action": "EMERGENCY_AUTO_REJECTED",
                        "entity": "emergency",
                        "actor_id": ngo_id,
                        "reason": "3+ consecutive emergency requests submitted back-to-back from same location",
                        "timestamp": now.isoformat()
                    })
                except Exception:
                    pass
                raise HTTPException(
                    status_code=429,
                    detail="Duplicate request limit reached: You have already submitted 3 back-to-back emergency requests from this location. Please wait for incoming relief dispatch."
                )

        priority_data = EmergencyService._calculate_priority(data.urgency, (data.number_of_people or data.people_affected or 0), data.deadline)

        emergency_dict = data.model_dump()
        num_people = (
            int(data.number_of_people)
            if (data.number_of_people is not None and int(data.number_of_people) > 0)
            else int(data.people_affected or 0)
        )
        req_name = (
            (data.organization_name or "").strip()
            or (data.requester_name or "").strip()
            or (data.created_by or "").strip()
            or "Verified Relief Hub"
        )
        emergency_dict["number_of_people"] = num_people
        emergency_dict["people_affected"] = num_people
        emergency_dict["requester_name"] = req_name
        emergency_dict["organization_name"] = req_name
        client_req_id = data.request_id or emergency_dict.get("request_id")
        req_id = client_req_id if client_req_id else f"em_{uuid.uuid4().hex[:8]}"
        emergency_dict["request_id"] = req_id
        emergency_dict["priority_score"] = priority_data["score"]
        emergency_dict["priority_explanation"] = priority_data["explanation"]
        emergency_dict["status"] = getattr(data, "status", None) or EmergencyStatus.OPEN.value
        emergency_dict["delivery_status"] = "OPEN"
        emergency_dict["confirmation_status"] = getattr(data, "confirmation_status", None) or "confirmed"
        emergency_dict["fulfilled_quantity"] = data.quantity if emergency_dict["status"] in ["FULFILLED", "ASSIGNED"] else 0
        emergency_dict["created_at"] = now
        emergency_dict["updated_at"] = now
        emergency_dict["assignment_history"] = []
        emergency_dict["delivery_timeline"] = [
            {
                "step": "SOS_CREATED",
                "label": "Emergency SOS Broadcasted",
                "actor": req_name,
                "details": f"{data.quantity} {data.food_type} for {num_people} people at {data.location}",
                "timestamp": now.isoformat(),
                "status": "DONE",
            }
        ]

        await mongodb.db.emergencies.insert_one(emergency_dict.copy())
        try:
            await mongodb.db.emergency_requests.insert_one(emergency_dict.copy())
        except Exception:
            pass

        # Broadcast notifications ONLY after explicit confirmation (never on drafts)
        if emergency_dict["confirmation_status"] != "draft":
            try:
                from app.services.matching_engine import MatchingEngine
                notified_uids = set()
                donors = await mongodb.db.users.find(
                    {"role": {"$in": ["DONOR", "donor"]}, "status": {"$nin": ["suspended", "deleted", "rejected"]}}
                ).to_list(length=200)
                for d in donors:
                    d_lat = d.get("latitude")
                    d_lon = d.get("longitude")
                    if d_lat is not None and d_lon is not None and data.latitude and data.longitude:
                        dist = MatchingEngine._calculate_distance(data.latitude, data.longitude, float(d_lat), float(d_lon))
                        if dist > 50.0:
                            continue
                    uid = str(d.get("firebase_uid") or d.get("_id") or d.get("id") or "")
                    if uid and uid not in notified_uids:
                        notified_uids.add(uid)
                        await create_notification(NotificationCreate(
                            user_id=uid,
                            title=f"URGENT RELIEF SOS: {data.urgency.value}",
                            message=f"Need {data.quantity} {data.food_type} for {data.number_of_people} people at {data.location}.",
                            type="EMERGENCY_BROADCAST",
                            related_entity_id=req_id,
                        ))

                volunteers = await mongodb.db.users.find(
                    {"role": {"$in": ["VOLUNTEER", "volunteer"]}, "status": {"$nin": ["suspended", "deleted", "rejected"]}}
                ).to_list(length=200)
                for v in volunteers:
                    v_lat = v.get("latitude")
                    v_lon = v.get("longitude")
                    if v_lat is not None and v_lon is not None and data.latitude and data.longitude:
                        dist = MatchingEngine._calculate_distance(data.latitude, data.longitude, float(v_lat), float(v_lon))
                        if dist > 50.0:
                            continue
                    vuid = str(v.get("firebase_uid") or v.get("_id") or v.get("id") or "")
                    if vuid and vuid not in notified_uids:
                        notified_uids.add(vuid)
                        await create_notification(NotificationCreate(
                            user_id=vuid,
                            title=f"EMERGENCY DISPATCH SOS: {data.urgency.value}",
                            message=f"Urgent standby for {data.quantity} {data.food_type} ({data.number_of_people} people) at {data.location}.",
                            type="EMERGENCY_BROADCAST",
                            related_entity_id=req_id,
                        ))

                await create_notification(NotificationCreate(
                    user_id="admin_broadcast",
                    title=f"NEW EMERGENCY SOS ({data.urgency.value})",
                    message=f"{data.quantity} {data.food_type} needed for {data.number_of_people} people at {data.location}.",
                    type="EMERGENCY_BROADCAST",
                    related_entity_id=req_id,
                ))
            except Exception:
                pass

        return EmergencyRequestResponse(**emergency_dict)

    @staticmethod
    async def _enrich_emergency_records(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not docs:
            return docs
        req_ids = [str(d.get("request_id") or d.get("id") or "") for d in docs if (d.get("request_id") or d.get("id"))]
        don_by_emg: Dict[str, Dict[str, Any]] = {}
        if req_ids and mongodb.db is not None:
            cursor = mongodb.db.donations.find(
                {"$or": [{"emergency_id": {"$in": req_ids}}, {"food_order_id": {"$in": [d.get("linked_donation_id") for d in docs if d.get("linked_donation_id")]}}]}
            ).sort("updated_at", -1)
            async for dn in cursor:
                eid = str(dn.get("emergency_id") or "").strip()
                if eid and eid not in don_by_emg:
                    don_by_emg[eid] = dn
                oid = str(dn.get("food_order_id") or dn.get("donation_id") or "").strip()
                if oid and oid not in don_by_emg:
                    don_by_emg[oid] = dn

        for e in docs:
            num_people = e.get("number_of_people")
            if num_people is None or (isinstance(num_people, (int, float)) and num_people <= 0 and e.get("people_affected")):
                num_people = e.get("people_affected")
            try:
                num_people_int = max(0, int(num_people or 0))
            except Exception:
                num_people_int = 0
            e["number_of_people"] = num_people_int
            e["people_affected"] = num_people_int
            org = str(e.get("organization_name") or e.get("requester_name") or e.get("created_by") or "Verified Relief Hub").strip()
            e["organization_name"] = org
            e["requester_name"] = org
            e.setdefault("priority_explanation", "Calculated Priority")
            e.setdefault("assignment_history", [])

            rid = str(e.get("request_id") or e.get("id") or "").strip()
            lid = str(e.get("linked_donation_id") or "").strip()
            linked = don_by_emg.get(rid) or (don_by_emg.get(lid) if lid else None)
            if linked:
                e["linked_donation_id"] = str(linked.get("food_order_id") or linked.get("donation_id") or linked.get("_id") or lid)
                e["delivery_status"] = str(linked.get("status") or e.get("delivery_status") or "VOLUNTEER_REQUESTED").upper()
                if not e.get("assigned_donor_name") and linked.get("donor_name"):
                    e["assigned_donor_name"] = linked.get("donor_name")
                if not e.get("assigned_donor_id") and linked.get("donor_id"):
                    e["assigned_donor_id"] = linked.get("donor_id")
                if not e.get("assigned_donor_phone") and linked.get("donor_phone"):
                    e["assigned_donor_phone"] = linked.get("donor_phone")
                if linked.get("volunteer_name") or linked.get("assigned_volunteer_id"):
                    e["assigned_volunteer_name"] = linked.get("volunteer_name") or linked.get("assigned_volunteer_id")
                if linked.get("assigned_volunteer_uid") or linked.get("assigned_volunteer_id"):
                    e["assigned_volunteer_id"] = linked.get("assigned_volunteer_uid") or linked.get("assigned_volunteer_id")
                if linked.get("volunteer_phone"):
                    e["assigned_volunteer_phone"] = linked.get("volunteer_phone")
                if not e.get("handover_otp") and (linked.get("handover_otp") or linked.get("pickup_otp")):
                    e["handover_otp"] = linked.get("handover_otp") or linked.get("pickup_otp")

            if not e.get("delivery_timeline"):
                tl = [{
                    "step": "SOS_CREATED",
                    "label": "Emergency SOS Broadcasted",
                    "actor": org,
                    "timestamp": e["created_at"].isoformat() if hasattr(e.get("created_at"), "isoformat") else str(e.get("created_at") or ""),
                    "status": "DONE",
                }]
                if e.get("assigned_donor_name") or e.get("assigned_donor_id"):
                    tl.append({
                        "step": "DONOR_ACCEPTED",
                        "label": "Donor Accepted & Food Ready",
                        "actor": str(e.get("assigned_donor_name") or e.get("assigned_donor_id")),
                        "timestamp": str(linked.get("created_at") if linked else (e.get("updated_at") or "")),
                        "status": "DONE",
                    })
                if e.get("assigned_volunteer_name") or e.get("assigned_volunteer_id"):
                    tl.append({
                        "step": "VOLUNTEER_ASSIGNED",
                        "label": f"Volunteer Dispatched ({e.get('delivery_status') or 'ASSIGNED'})",
                        "actor": str(e.get("assigned_volunteer_name") or e.get("assigned_volunteer_id")),
                        "timestamp": str(linked.get("updated_at") if linked else ""),
                        "status": "DONE",
                    })
                e["delivery_timeline"] = tl
        return docs

    @staticmethod
    async def get_active_emergencies(include_closed: bool = True) -> List[Dict[str, Any]]:
        if include_closed:
            query: Dict[str, Any] = {"status": {"$nin": ["CANCELLED", "DELETED", "REJECTED"]}}
        else:
            query = {
                "status": {"$in": ["OPEN", "AVAILABLE", "BROADCAST", "ACTIVE", "MATCHING", "CREATED"]},
                "$or": [
                    {"assigned_donor_id": None},
                    {"assigned_donor_id": ""},
                    {"assigned_donor_id": {"$exists": False}},
                ],
            }
        seen_ids = set()
        merged = []

        def _is_still_open(e: dict) -> bool:
            if include_closed:
                return True
            if str(e.get("assigned_donor_id") or "").strip():
                return False
            try:
                qty = float(e.get("quantity") or 0)
                ful = float(e.get("fulfilled_quantity") or 0)
                if qty > 0 and ful >= qty:
                    return False
            except Exception:
                pass
            return True

        cursor1 = mongodb.db.emergencies.find(query).sort("created_at", -1)
        async for e in cursor1:
            req_id = e.get("request_id") or str(e["_id"])
            if req_id not in seen_ids and _is_still_open(e):
                seen_ids.add(req_id)
                e["_id"] = str(e["_id"])
                e["request_id"] = req_id
                merged.append(e)

        cursor2 = mongodb.db.emergency_requests.find(query).sort("created_at", -1)
        async for e in cursor2:
            req_id = e.get("request_id") or str(e["_id"])
            if req_id not in seen_ids and _is_still_open(e):
                seen_ids.add(req_id)
                e["_id"] = str(e["_id"])
                e["request_id"] = req_id
                merged.append(e)

        merged = await EmergencyService._enrich_emergency_records(merged)
        merged.sort(key=lambda x: (x.get("created_at") or datetime.min), reverse=True)
        return merged

    @staticmethod
    async def get_emergency_by_id(request_id: str) -> Optional[EmergencyRequestResponse]:
        or_list: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            or_list.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        query = {"$or": or_list}

        e = await mongodb.db.emergencies.find_one(query) or await mongodb.db.emergency_requests.find_one(query)
        if e:
            e["_id"] = str(e["_id"])
            e.setdefault("request_id", request_id)
            enriched = await EmergencyService._enrich_emergency_records([e])
            return EmergencyRequestResponse(**enriched[0])
        return None

    @staticmethod
    async def pledge_emergency(
        request_id: str,
        donor_id: str,
        donor_name: str,
        donor_phone: Optional[str] = None,
        contributed_meals: Optional[int] = None,
        assigned_volunteer_id: Optional[str] = None,
        handover_otp: Optional[str] = None
    ) -> EmergencyRequestResponse:
        """
        Phase 7: Backend-side Atomic Assignment with MongoDB Conditional Locking.
        Guarantees that once a donor accepts an emergency request, other donors are blocked with HTTP 409 Conflict.
        """
        or_conditions: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            or_conditions.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        query_filter = {
            "$and": [
                {"$or": or_conditions},
                {"status": {"$in": ["OPEN", "AVAILABLE", "BROADCAST", "ACTIVE", "MATCHING", "CREATED"]}}
            ]
        }

        doc = await mongodb.db.emergencies.find_one(query_filter["$and"][0])
        if not doc:
            doc = await mongodb.db.emergency_requests.find_one(query_filter["$and"][0])
        if not doc:
            raise HTTPException(status_code=404, detail="Emergency request not found")

        current_status = doc.get("status")
        if current_status not in ["OPEN", "AVAILABLE", "BROADCAST", "ACTIVE", "MATCHING", "CREATED"]:
            raise HTTPException(
                status_code=409,
                detail=f"Emergency request is already reserved/assigned (Status: {current_status}). Another donor cannot claim it."
            )

        now = datetime.now(timezone.utc)
        canonical_req_id = str(doc.get("request_id") or request_id).strip()
        meals = int(contributed_meals or doc.get("quantity") or 0)

        # Look up real Donor and Requester NGO profiles from MongoDB Atlas
        donor_user = await mongodb.db.users.find_one({
            "$or": [{"firebase_uid": donor_id}, {"id": donor_id}, {"email": donor_id}, {"name": donor_name}]
        })
        resolved_donor_id = str((donor_user or {}).get("firebase_uid") or (donor_user or {}).get("id") or donor_id)
        resolved_donor_name = str((donor_user or {}).get("name") or donor_name or "Verified Donor").strip()
        resolved_donor_phone = donor_phone or str((donor_user or {}).get("phone") or "").strip() or None
        resolved_donor_loc = str((donor_user or {}).get("location") or doc.get("location") or "Donor Dispatch Point").strip()

        raw_ngo_ref = str(doc.get("ngo_id") or doc.get("requester_id") or doc.get("created_by") or "").strip()
        ngo_name_hint = str(doc.get("organization_name") or doc.get("requester_name") or doc.get("created_by") or "Emergency Relief Hub").strip()
        ngo_user = await mongodb.db.users.find_one({
            "$or": [
                {"firebase_uid": raw_ngo_ref},
                {"id": raw_ngo_ref},
                {"name": ngo_name_hint},
            ]
        }) if (raw_ngo_ref or ngo_name_hint) else None
        resolved_ngo_id = str((ngo_user or {}).get("firebase_uid") or (ngo_user or {}).get("id") or raw_ngo_ref or ngo_name_hint)
        resolved_ngo_name = str((ngo_user or {}).get("name") or ngo_name_hint).strip()
        resolved_ngo_phone = str((ngo_user or {}).get("phone") or doc.get("requester_phone") or "").strip()

        from app.services.donation_service import _generate_unique_order_and_otp, _resolve_address_coordinates
        existing_don = await mongodb.db.donations.find_one({
            "emergency_id": canonical_req_id,
            "donor_id": resolved_donor_id,
            "status": {"$nin": ["CANCELLED", "REJECTED", "EXPIRED"]},
        })
        if existing_don:
            food_order_id = str(existing_don.get("food_order_id") or existing_don.get("donation_id") or existing_don["_id"])
            otp = str(existing_don.get("handover_otp") or handover_otp or "7392")
        else:
            food_order_id, gen_otp = await _generate_unique_order_and_otp({"is_emergency": True, "food_type": doc.get("food_type")})
            otp = handover_otp or doc.get("handover_otp") or gen_otp

        history_entry = {
            "action": "ASSIGNED",
            "donor_id": resolved_donor_id,
            "donor_name": resolved_donor_name,
            "donor_phone": resolved_donor_phone or "",
            "timestamp": now.isoformat(),
            "meals": meals,
            "linked_donation_id": food_order_id,
        }
        timeline_entry = {
            "step": "DONOR_ACCEPTED",
            "label": "Donor Accepted & Food Ready for Pickup",
            "actor": resolved_donor_name,
            "details": f"{meals} meals committed (Order #{food_order_id})",
            "timestamp": now.isoformat(),
            "status": "DONE",
        }

        update_payload = {
            "status": "ASSIGNED",
            "delivery_status": "VOLUNTEER_REQUESTED",
            "assigned_donor_id": resolved_donor_id,
            "assigned_donor_name": resolved_donor_name,
            "assigned_donor_phone": resolved_donor_phone,
            "fulfilled_quantity": meals,
            "handover_otp": otp,
            "linked_donation_id": food_order_id,
            "updated_at": now
        }
        if assigned_volunteer_id:
            update_payload["assigned_volunteer_id"] = assigned_volunteer_id

        # Atomic find_one_and_update
        updated = await mongodb.db.emergencies.find_one_and_update(
            query_filter,
            {
                "$set": update_payload,
                "$push": {
                    "assignment_history": history_entry,
                    "delivery_timeline": timeline_entry,
                }
            },
            return_document=True
        )
        if not updated:
            raise HTTPException(
                status_code=409,
                detail="Race condition detected: Request was just claimed by another donor."
            )

        await mongodb.db.emergency_requests.update_many(
            query_filter["$and"][0],
            {
                "$set": update_payload,
                "$push": {
                    "assignment_history": history_entry,
                    "delivery_timeline": timeline_entry,
                }
            }
        )

        # Create trackable Donation record in MongoDB so Donor Active, Receiver Pipeline/Requests, Volunteer Available, and Admin stay 100% synced
        if not existing_don:
            lat, lng = _resolve_address_coordinates(resolved_donor_loc, doc.get("latitude"), doc.get("longitude"))
            food_title = str(doc.get("food_type") or "Cooked Meals").strip()
            don_doc = {
                "food_name": f"Emergency SOS: {food_title}",
                "food_type": food_title,
                "category": "Emergency Relief",
                "veg_nonveg": "Vegetarian",
                "quantity": float(meals if meals > 0 else 1),
                "unit": str(doc.get("quantity_unit") or "Meals"),
                "number_of_meals": int(meals if meals > 0 else 1),
                "pickup_location": resolved_donor_loc,
                "delivery_location": str(doc.get("location") or resolved_ngo_name),
                "latitude": lat,
                "longitude": lng,
                "storage_condition": "Hot / Sealed",
                "packaging_type": "Emergency Relief Crates",
                "description": f"Emergency SOS Relief dispatch for {resolved_ngo_name} ({canonical_req_id}).",
                "is_emergency": True,
                "emergency_id": canonical_req_id,
                "idempotency_key": f"sos_{canonical_req_id}_{resolved_donor_id}",
                "donor_id": resolved_donor_id,
                "donor_uid": resolved_donor_id,
                "donor_name": resolved_donor_name,
                "donor_phone": resolved_donor_phone or "",
                "accepted_by": resolved_ngo_id,
                "accepted_by_ngo_id": resolved_ngo_id,
                "ngo_id": resolved_ngo_id,
                "matched_receiver": resolved_ngo_id,
                "accepted_by_name": resolved_ngo_name,
                "receiver_phone": resolved_ngo_phone,
                "food_order_id": food_order_id,
                "donation_id": food_order_id,
                "pickup_otp": otp,
                "delivery_otp": otp,
                "handover_otp": otp,
                "otp_verified": False,
                "failed_otp_attempts": 0,
                "status": "VOLUNTEER_REQUESTED",
                "created_at": now,
                "updated_at": now,
            }
            await mongodb.db.donations.insert_one(don_doc)

        await log_audit("Emergency", canonical_req_id, f"Pledged by Donor {resolved_donor_name}", resolved_donor_id, current_status, "ASSIGNED")

        # Notify Receiver, Volunteers, Donor, and Admin
        try:
            for n_uid, n_role, n_title, n_msg, n_type in [
                (resolved_ngo_id, "receiver", f"🚨 SOS Accepted by {resolved_donor_name}!", f"{resolved_donor_name} committed {meals} {doc.get('food_type', 'meals')} for {canonical_req_id} (Order #{food_order_id}, OTP: {otp}). Looking for volunteer pickup.", "EMERGENCY_ACCEPTED"),
                ("volunteer", "volunteer", f"🚨 Urgent Emergency Pickup (#{food_order_id})", f"Emergency SOS {meals} {doc.get('food_type', 'meals')} accepted by {resolved_donor_name} for {resolved_ngo_name} at {doc.get('location')}. Tap to deliver!", "MISSION_ASSIGNED"),
                (resolved_donor_id, "donor", f"SOS Dispatch Confirmed (#{food_order_id})", f"Thank you! Your {meals} meals commitment for {resolved_ngo_name} is now in Active Pickups (OTP: {otp}).", "DONATION_CREATED"),
                ("admin_broadcast", "admin", f"SOS Pledge Confirmed ({canonical_req_id})", f"{resolved_donor_name} accepted {meals} meals for {resolved_ngo_name} (#{food_order_id}).", "EMERGENCY_ACCEPTED"),
            ]:
                if n_uid:
                    await create_notification(NotificationCreate(
                        user_id=n_uid,
                        target_role=n_role,
                        title=n_title,
                        message=n_msg,
                        type=n_type,
                        related_entity_id=canonical_req_id,
                    ))
        except Exception:
            pass

        updated["_id"] = str(updated["_id"])
        enriched = await EmergencyService._enrich_emergency_records([updated])
        return EmergencyRequestResponse(**enriched[0])

    @staticmethod
    async def cancel_pledge(
        request_id: str,
        donor_id: str,
        reason: str
    ) -> EmergencyRequestResponse:
        """
        Phase 8: Donor Cancellation and Automatic Reassignment.
        Releases the assignment, reverts status back to AVAILABLE/OPEN, records reason in history,
        and broadcasts notification to eligible donors.
        """
        target_list: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            target_list.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        target_q = {"$or": target_list}

        doc = await mongodb.db.emergencies.find_one(target_q) or await mongodb.db.emergency_requests.find_one(target_q)
        if not doc:
            raise HTTPException(status_code=404, detail="Emergency request not found")

        current_donor = doc.get("assigned_donor_id")
        if current_donor and current_donor != donor_id and donor_id != "admin":
            raise HTTPException(status_code=403, detail="You do not own this emergency assignment")

        now = datetime.now(timezone.utc)
        history_entry = {
            "action": "CANCELLED_BY_DONOR",
            "donor_id": donor_id,
            "reason": reason,
            "timestamp": now.isoformat()
        }

        update_payload = {
            "status": "OPEN",
            "delivery_status": "OPEN",
            "linked_donation_id": None,
            "assigned_donor_id": None,
            "assigned_donor_name": None,
            "assigned_donor_phone": None,
            "assigned_volunteer_id": None,
            "assigned_volunteer_name": None,
            "assigned_volunteer_phone": None,
            "cancellation_reason": reason,
            "fulfilled_quantity": 0,
            "updated_at": now
        }

        updated = await mongodb.db.emergencies.find_one_and_update(
            target_q,
            {
                "$set": update_payload,
                "$push": {
                    "assignment_history": history_entry,
                    "delivery_timeline": {
                        "step": "DONOR_CANCELLED",
                        "label": "Donor Cancelled Pledge (Re-opened)",
                        "actor": donor_id,
                        "details": reason,
                        "timestamp": now.isoformat(),
                        "status": "CANCELLED",
                    },
                },
            },
            return_document=True
        )
        await mongodb.db.emergency_requests.update_many(
            target_q,
            {
                "$set": update_payload,
                "$push": {
                    "assignment_history": history_entry,
                    "delivery_timeline": {
                        "step": "DONOR_CANCELLED",
                        "label": "Donor Cancelled Pledge (Re-opened)",
                        "actor": donor_id,
                        "details": reason,
                        "timestamp": now.isoformat(),
                        "status": "CANCELLED",
                    },
                },
            }
        )
        try:
            canonical_req_id = str(doc.get("request_id") or request_id)
            await mongodb.db.donations.update_many(
                {"emergency_id": canonical_req_id, "status": {"$in": ["VOLUNTEER_REQUESTED", "AWAITING_VOLUNTEER", "MATCHED", "ACCEPTED", "AVAILABLE"]}},
                {"$set": {"status": "CANCELLED", "updated_at": now}},
            )
        except Exception:
            pass

        await log_audit("Emergency", request_id, f"Cancelled by Donor: {reason}", donor_id, "ASSIGNED", "OPEN")

        # Broadcast reassignment alert to other donors
        try:
            other_donors = await mongodb.db.users.find({"role": "DONOR", "$or": [{"_id": {"$ne": ObjectId(donor_id)}}, {"id": {"$ne": donor_id}}]}).to_list(length=100)
            for d in other_donors:
                await create_notification(NotificationCreate(
                    user_id=str(d.get("_id") or d.get("id")),
                    title="SOS REASSIGNMENT: Urgent Food Needed",
                    message=f"Request {request_id} for {doc.get('quantity')} meals at {doc.get('location')} is open again. Can you help?",
                    type="EMERGENCY_REASSIGNMENT",
                    related_entity_id=request_id
                ))
        except Exception:
            pass

        updated["_id"] = str(updated["_id"])
        enriched = await EmergencyService._enrich_emergency_records([updated])
        return EmergencyRequestResponse(**enriched[0])

    @staticmethod
    async def update_emergency(request_id: str, update_data: EmergencyRequestUpdate) -> Optional[EmergencyRequestResponse]:
        or_list: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            or_list.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        query = {"$or": or_list}

        e = await mongodb.db.emergencies.find_one(query) or await mongodb.db.emergency_requests.find_one(query)
        if not e:
            return None

        update_dict = update_data.model_dump(exclude_unset=True)
        if "fulfilled_quantity" in update_dict:
            new_fulfilled = update_dict["fulfilled_quantity"]
            if new_fulfilled >= e.get("quantity", 0):
                update_dict["status"] = EmergencyStatus.FULFILLED.value
            elif new_fulfilled > 0:
                update_dict["status"] = EmergencyStatus.PARTIALLY_FULFILLED.value

        update_dict["updated_at"] = datetime.now(timezone.utc)

        await mongodb.db.emergencies.update_many(query, {"$set": update_dict})
        await mongodb.db.emergency_requests.update_many(query, {"$set": update_dict})

        updated_e = await mongodb.db.emergencies.find_one(query) or await mongodb.db.emergency_requests.find_one(query)
        if updated_e:
            updated_e["_id"] = str(updated_e["_id"])
            enriched = await EmergencyService._enrich_emergency_records([updated_e])
            return EmergencyRequestResponse(**enriched[0])
        return None

    @staticmethod
    async def reject_emergency(request_id: str, reason: str = "Rejected by administrator") -> bool:
        del_list: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            del_list.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        query = {"$or": del_list}
        doc = await mongodb.db.emergencies.find_one(query) or await mongodb.db.emergency_requests.find_one(query)
        if not doc:
            return False
        now = datetime.now(timezone.utc)
        patch = {
            "status": "REJECTED",
            "rejection_reason": reason,
            "updated_at": now,
        }
        await mongodb.db.emergencies.update_many(query, {"$set": patch})
        await mongodb.db.emergency_requests.update_many(query, {"$set": patch})
        await log_audit("Emergency", request_id, f"Rejected by Admin: {reason}", "admin", doc.get("status"), "REJECTED")
        target_uid = str(doc.get("ngo_id") or doc.get("requester_id") or doc.get("receiver_id") or "").strip()
        if target_uid:
            try:
                await create_notification(NotificationCreate(
                    user_id=target_uid,
                    title=f"Emergency Request Rejected ({doc.get('request_id') or request_id})",
                    message=f"Your SOS request was rejected by administration: {reason}",
                    type="EMERGENCY_REJECTED",
                    related_entity_id=str(doc.get("request_id") or request_id),
                ))
            except Exception:
                pass
        return True

    @staticmethod
    async def delete_emergency(request_id: str) -> bool:
        del_list: list[dict[str, Any]] = [{"request_id": request_id}]
        try:
            del_list.append({"_id": ObjectId(request_id)})
        except Exception:
            pass
        query = {"$or": del_list}
        r1 = await mongodb.db.emergencies.delete_many(query)
        r2 = await mongodb.db.emergency_requests.delete_many(query)
        return (r1.deleted_count > 0 or r2.deleted_count > 0)

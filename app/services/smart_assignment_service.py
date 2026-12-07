import os
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from bson import ObjectId
from fastapi import HTTPException

from app.database.mongodb import mongodb
from app.services.notification_service import create_notification, NotificationCreate


class NotificationService:
    @staticmethod
    async def create_notification(user_id: str, title: str, message: str, type: str, related_entity_id: str = ""):
        try:
            await create_notification(NotificationCreate(
                user_id=user_id,
                title=title,
                message=message,
                type=type,
                related_entity_id=related_entity_id,
            ))
        except Exception as exc:
            logger.warning(f"Notification note for {user_id}: {exc}")

    @staticmethod
    async def notify_admins(title: str, message: str, type: str, related_entity_id: str = ""):
        try:
            admins = await mongodb.db.users.find(
                {"role": {"$in": ["admin", "ADMIN", "Admin"]}}
            ).to_list(length=20)
            for adm in admins:
                aid = str(adm.get("firebase_uid") or adm.get("user_id") or adm.get("_id") or "")
                if aid:
                    await NotificationService.create_notification(aid, title, message, type, related_entity_id)
        except Exception as exc:
            logger.warning(f"Admin notification note: {exc}")

logger = logging.getLogger("food_bridge.smart_assignment")

# Configurable 15-minute assignment timeline (in minutes)
STAGE_1_MINUTES = int(os.getenv("ASSIGNMENT_STAGE_1_MINUTES", "5"))
STAGE_2_MINUTES = int(os.getenv("ASSIGNMENT_STAGE_2_MINUTES", "10"))
STAGE_3_MINUTES = int(os.getenv("ASSIGNMENT_TIMEOUT_MINUTES", "15"))


def _donation_filter(donation_id: str) -> Dict[str, Any]:
    ors: List[Dict[str, Any]] = [{"donation_id": donation_id}, {"food_order_id": donation_id}]
    try:
        ors.append({"_id": ObjectId(donation_id)})
    except Exception:
        pass
    return {"$or": ors}


def _parse_dt(val: Any) -> Optional[datetime]:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return None


def is_donation_expired(doc: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    now = now or datetime.now(timezone.utc)
    for key in ("expiry_time", "safe_until", "collection_deadline", "expires_at"):
        dt = _parse_dt(doc.get(key))
        if dt and now > dt:
            return True
    return False


class SmartAssignmentService:
    @staticmethod
    async def get_config() -> Dict[str, int]:
        settings = await mongodb.db.admin_settings.find_one({"key": "volunteer_assignment_config"})
        if settings:
            return {
                "stage1_minutes": int(settings.get("stage1_minutes", STAGE_1_MINUTES)),
                "stage2_minutes": int(settings.get("stage2_minutes", STAGE_2_MINUTES)),
                "timeout_minutes": int(settings.get("timeout_minutes", STAGE_3_MINUTES)),
            }
        return {
            "stage1_minutes": STAGE_1_MINUTES,
            "stage2_minutes": STAGE_2_MINUTES,
            "timeout_minutes": STAGE_3_MINUTES,
        }

    @staticmethod
    async def _find_eligible_volunteers(exclude_ids: List[str], limit: int = 10) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {
            "role": "volunteer",
            "status": {"$nin": ["suspended", "rejected", "deleted"]},
        }
        if exclude_ids:
            query["$and"] = [
                {"firebase_uid": {"$nin": exclude_ids}},
                {"user_id": {"$nin": exclude_ids}},
            ]
        cursor = mongodb.db.users.find(query).limit(limit)
        return await cursor.to_list(length=limit)

    @staticmethod
    async def _notify_volunteers(doc: Dict[str, Any], volunteers: List[Dict[str, Any]], stage: int) -> List[str]:
        notified: List[str] = []
        did = str(doc.get("donation_id") or doc.get("_id"))
        food = str(doc.get("food_name") or doc.get("food_type") or "Food Rescue")
        loc = str(doc.get("pickup_location") or "Pickup Location")
        for v in volunteers:
            vid = str(v.get("firebase_uid") or v.get("user_id") or v.get("_id") or "")
            if not vid:
                continue
            await NotificationService.create_notification(
                user_id=vid,
                title=f"🚚 Delivery Request (Stage {stage})",
                message=f"{food} ready for pickup at {loc}. Accept within 5 minutes.",
                type="VOLUNTEER_ASSIGNMENT_REQUEST",
                related_entity_id=did,
            )
            notified.append(vid)
        return notified

    @staticmethod
    async def initialize_assignment(donation_id: str) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        cfg = await SmartAssignmentService.get_config()
        f = _donation_filter(donation_id)
        doc = await mongodb.db.donations.find_one(f)
        if not doc:
            raise HTTPException(status_code=404, detail="Donation not found")

        if is_donation_expired(doc, now):
            await mongodb.db.donations.update_one(
                f,
                {"$set": {"status": "EXPIRED", "assignment_status": "EXPIRED", "updated_at": now}},
            )
            raise HTTPException(status_code=400, detail="Food safety deadline has passed. Cannot assign volunteer.")

        volunteers = await SmartAssignmentService._find_eligible_volunteers(
            list(doc.get("rejected_volunteer_ids") or []), limit=5
        )
        notified_ids = await SmartAssignmentService._notify_volunteers(doc, volunteers, stage=1)
        deadline = now + timedelta(minutes=cfg["timeout_minutes"])

        history_entry = {
            "event": "ASSIGNMENT_STARTED_STAGE_1",
            "stage": 1,
            "notified_count": len(notified_ids),
            "timestamp": now.isoformat(),
        }

        await mongodb.db.donations.update_one(
            f,
            {
                "$set": {
                    "assignment_status": "SEARCHING_STAGE_1",
                    "assignment_stage": 1,
                    "assignment_created_at": now,
                    "response_deadline": deadline,
                    "assignment_attempt_count": int(doc.get("assignment_attempt_count") or 0) + 1,
                    "notified_volunteer_ids": list(set((doc.get("notified_volunteer_ids") or []) + notified_ids)),
                    "rejected_volunteer_ids": doc.get("rejected_volunteer_ids") or [],
                    "stage_notifications_sent": ["STAGE_1"],
                    "updated_at": now,
                },
                "$push": {"assignment_history": history_entry},
            },
        )
        return {"donation_id": donation_id, "stage": 1, "notified_volunteers": notified_ids, "response_deadline": deadline.isoformat()}

    @staticmethod
    async def accept_assignment(donation_id: str, volunteer_id: str, volunteer_name: str) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        f = _donation_filter(donation_id)
        existing = await mongodb.db.donations.find_one(f)
        if not existing:
            raise HTTPException(status_code=404, detail="Donation not found")

        if is_donation_expired(existing, now):
            raise HTTPException(status_code=400, detail="Cannot accept: food safety/collection deadline has expired.")

        if volunteer_id in (existing.get("rejected_volunteer_ids") or []):
            raise HTTPException(status_code=403, detail="You previously rejected this assignment.")

        deadline = _parse_dt(existing.get("response_deadline"))
        if deadline and now > deadline and existing.get("assignment_status") in ("NEEDS_ALTERNATIVE", "ESCALATED", "EXPIRED"):
            raise HTTPException(status_code=409, detail="Assignment window has expired or escalated.")

        # Atomic reservation: only one volunteer can win
        updated = await mongodb.db.donations.find_one_and_update(
            {
                "$and": [
                    f,
                    {"status": {"$in": ["VOLUNTEER_REQUESTED", "ACCEPTED", "AWAITING_VOLUNTEER", "MATCHED"]}},
                    {"$or": [{"assigned_volunteer_id": None}, {"assigned_volunteer_id": ""}]},
                ]
            },
            {
                "$set": {
                    "status": "PICKUP_ASSIGNED",
                    "assignment_status": "ASSIGNED",
                    "assigned_volunteer_id": volunteer_id,
                    "assigned_volunteer_name": volunteer_name,
                    "assigned_at": now,
                    "updated_at": now,
                },
                "$push": {
                    "assignment_history": {
                        "event": "VOLUNTEER_ACCEPTED",
                        "volunteer_id": volunteer_id,
                        "volunteer_name": volunteer_name,
                        "timestamp": now.isoformat(),
                    }
                },
            },
            return_document=True,
        )
        if not updated:
            raise HTTPException(status_code=409, detail="Assignment already accepted by another volunteer or no longer available.")

        did = str(updated.get("donation_id") or updated.get("_id"))
        for uid, role_label in [
            (updated.get("donor_id"), "Donor"),
            (updated.get("receiver_id") or updated.get("accepted_by_ngo_id"), "Receiver"),
        ]:
            if uid:
                await NotificationService.create_notification(
                    user_id=str(uid),
                    title="✅ Volunteer Assigned",
                    message=f"{volunteer_name} accepted the delivery for {updated.get('food_name', 'your donation')}.",
                    type="VOLUNTEER_ASSIGNED",
                    related_entity_id=did,
                )

        updated["_id"] = str(updated["_id"])
        return updated

    @staticmethod
    async def reject_assignment(donation_id: str, volunteer_id: str, reason: str = "Unavailable") -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        f = _donation_filter(donation_id)
        doc = await mongodb.db.donations.find_one(f)
        if not doc:
            raise HTTPException(status_code=404, detail="Donation not found")

        rejected = list(set((doc.get("rejected_volunteer_ids") or []) + [volunteer_id]))
        update_fields: Dict[str, Any] = {
            "rejected_volunteer_ids": rejected,
            "updated_at": now,
        }
        # If this volunteer had accepted and is cancelling before pickup
        if doc.get("assigned_volunteer_id") == volunteer_id:
            update_fields["assigned_volunteer_id"] = None
            update_fields["assigned_volunteer_name"] = None
            update_fields["status"] = "VOLUNTEER_REQUESTED"
            update_fields["assignment_status"] = "REASSIGNING"

        await mongodb.db.donations.update_one(
            f,
            {
                "$set": update_fields,
                "$push": {
                    "assignment_history": {
                        "event": "VOLUNTEER_REJECTED",
                        "volunteer_id": volunteer_id,
                        "reason": reason,
                        "timestamp": now.isoformat(),
                    }
                },
            },
        )

        # Immediately find and notify next eligible volunteer
        next_vols = await SmartAssignmentService._find_eligible_volunteers(rejected, limit=5)
        notified = await SmartAssignmentService._notify_volunteers(doc, next_vols, stage=int(doc.get("assignment_stage") or 1))

        rid = doc.get("receiver_id") or doc.get("accepted_by_ngo_id")
        if rid:
            await NotificationService.create_notification(
                user_id=str(rid),
                title="🔄 Reassigning Volunteer",
                message=f"A volunteer could not take the delivery. Automatically notifying {len(notified)} other nearby volunteer(s).",
                type="VOLUNTEER_REASSIGNING",
                related_entity_id=str(doc.get("donation_id") or doc.get("_id")),
            )

        return {"status": "reassigned", "excluded_volunteers": rejected, "newly_notified": notified}

    @staticmethod
    async def request_alternative_delivery(
        donation_id: str,
        alt_type: str,
        actor_id: str,
        actor_role: str,
        notes: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        f = _donation_filter(donation_id)
        doc = await mongodb.db.donations.find_one(f)
        if not doc:
            raise HTTPException(status_code=404, detail="Donation not found")

        alt_type_upper = alt_type.strip().upper()
        if alt_type_upper not in ("RECEIVER_PICKUP", "ADMIN_ASSISTED", "CONTINUE_SEARCH", "AUTHORIZED_ORG_PICKUP"):
            raise HTTPException(status_code=400, detail="Invalid alternative delivery option.")

        if alt_type_upper == "CONTINUE_SEARCH":
            if is_donation_expired(doc, now):
                raise HTTPException(status_code=400, detail="Cannot continue search: food has expired.")
            new_deadline = now + timedelta(minutes=10)
            await mongodb.db.donations.update_one(
                f,
                {
                    "$set": {
                        "assignment_status": "FINAL_SEARCH_STAGE_3",
                        "response_deadline": new_deadline,
                        "alternative_delivery_type": "CONTINUE_SEARCH",
                        "alternative_delivery_status": "ACTIVE",
                        "updated_at": now,
                    },
                    "$push": {
                        "assignment_history": {
                            "event": "CONTINUE_VOLUNTEER_SEARCH",
                            "actor_id": actor_id,
                            "timestamp": now.isoformat(),
                        }
                    },
                },
            )
            return {"status": "continued", "new_deadline": new_deadline.isoformat()}

        alt_status = "PENDING_DONOR_APPROVAL" if alt_type_upper == "RECEIVER_PICKUP" else "PENDING_ADMIN"
        await mongodb.db.donations.update_one(
            f,
            {
                "$set": {
                    "alternative_delivery_type": alt_type_upper,
                    "alternative_delivery_status": alt_status,
                    "alternative_delivery_notes": notes,
                    "updated_at": now,
                },
                "$push": {
                    "assignment_history": {
                        "event": f"ALTERNATIVE_REQUESTED_{alt_type_upper}",
                        "actor_id": actor_id,
                        "actor_role": actor_role,
                        "notes": notes,
                        "timestamp": now.isoformat(),
                    }
                },
            },
        )

        did = str(doc.get("donation_id") or doc.get("_id"))
        if alt_type_upper == "RECEIVER_PICKUP" and doc.get("donor_id"):
            await NotificationService.create_notification(
                user_id=str(doc["donor_id"]),
                title="🤝 Receiver Direct Pickup Request",
                message="The receiver requested to pick up the food directly. Please approve or decline.",
                type="ALTERNATIVE_PICKUP_REQUEST",
                related_entity_id=did,
            )
        else:
            await NotificationService.notify_admins(
                title="🚨 Admin Delivery Assistance Requested",
                message=f"Donation #{did} requires {alt_type_upper} coordination.",
                type="ADMIN_DELIVERY_ASSISTANCE",
                related_entity_id=did,
            )

        return {"alternative_delivery_type": alt_type_upper, "alternative_delivery_status": alt_status}

    @staticmethod
    async def approve_alternative_delivery(
        donation_id: str,
        actor_id: str,
        approved: bool,
        assigned_partner: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        f = _donation_filter(donation_id)
        doc = await mongodb.db.donations.find_one(f)
        if not doc:
            raise HTTPException(status_code=404, detail="Donation not found")

        new_alt_status = "APPROVED" if approved else "DECLINED"
        update_set: Dict[str, Any] = {
            "alternative_delivery_status": new_alt_status,
            "updated_at": now,
        }
        if approved:
            update_set["assignment_status"] = "ALTERNATIVE_APPROVED"
            if assigned_partner:
                update_set["assigned_volunteer_name"] = assigned_partner
                update_set["status"] = "PICKUP_ASSIGNED"
            elif doc.get("alternative_delivery_type") == "RECEIVER_PICKUP":
                update_set["status"] = "RECEIVER_OWN_VEHICLE"

        await mongodb.db.donations.update_one(
            f,
            {
                "$set": update_set,
                "$push": {
                    "assignment_history": {
                        "event": f"ALTERNATIVE_{new_alt_status}",
                        "actor_id": actor_id,
                        "assigned_partner": assigned_partner,
                        "timestamp": now.isoformat(),
                    }
                },
            },
        )
        return {"alternative_delivery_status": new_alt_status, "status": update_set.get("status", doc.get("status"))}

    @staticmethod
    async def process_overdue_assignments() -> Dict[str, int]:
        """
        Restart-safe background worker: advances Stage 1 -> Stage 2 -> Stage 3 -> Escalated (NEEDS_ALTERNATIVE)
        or marks EXPIRED if food safety deadline has passed.
        """
        now = datetime.now(timezone.utc)
        cfg = await SmartAssignmentService.get_config()
        active_cursor = mongodb.db.donations.find(
            {
                "status": {"$in": ["VOLUNTEER_REQUESTED", "ACCEPTED", "AWAITING_VOLUNTEER"]},
                "$or": [{"assigned_volunteer_id": None}, {"assigned_volunteer_id": ""}],
            }
        )
        docs = await active_cursor.to_list(length=200)
        stats = {"checked": len(docs), "stage2": 0, "stage3": 0, "escalated": 0, "expired": 0}

        for doc in docs:
            f = {"_id": doc["_id"]}
            did = str(doc.get("donation_id") or doc.get("_id"))
            sent = list(doc.get("stage_notifications_sent") or [])

            # 1. Food safety expiry check
            if is_donation_expired(doc, now):
                await mongodb.db.donations.update_one(
                    f,
                    {
                        "$set": {"status": "EXPIRED", "assignment_status": "EXPIRED", "updated_at": now},
                        "$push": {"assignment_history": {"event": "FOOD_EXPIRED", "timestamp": now.isoformat()}},
                    },
                )
                if "EXPIRED" not in sent:
                    for uid in (doc.get("donor_id"), doc.get("receiver_id") or doc.get("accepted_by_ngo_id")):
                        if uid:
                            await NotificationService.create_notification(
                                user_id=str(uid),
                                title="⚠️ Food Safety Window Expired",
                                message=f"Donation #{did} exceeded its safe delivery deadline and search was stopped.",
                                type="DONATION_EXPIRED",
                                related_entity_id=did,
                            )
                    await NotificationService.notify_admins(
                        title="⚠️ Donation Expired",
                        message=f"Donation #{did} expired before volunteer pickup.",
                        type="DONATION_EXPIRED",
                        related_entity_id=did,
                    )
                stats["expired"] += 1
                continue

            created_at = _parse_dt(doc.get("assignment_created_at")) or _parse_dt(doc.get("updated_at")) or now
            elapsed_mins = (now - created_at).total_seconds() / 60.0

            # 2. After 15 minutes -> NEEDS_ALTERNATIVE / ESCALATED
            if elapsed_mins >= cfg["timeout_minutes"] and "ESCALATED" not in sent:
                await mongodb.db.donations.update_one(
                    f,
                    {
                        "$set": {
                            "assignment_status": "NEEDS_ALTERNATIVE",
                            "assignment_stage": 4,
                            "escalated_at": now,
                            "updated_at": now,
                        },
                        "$addToSet": {"stage_notifications_sent": "ESCALATED"},
                        "$push": {"assignment_history": {"event": "ESCALATED_15_MIN", "timestamp": now.isoformat()}},
                    },
                )
                for uid in (doc.get("donor_id"), doc.get("receiver_id") or doc.get("accepted_by_ngo_id")):
                    if uid:
                        await NotificationService.create_notification(
                            user_id=str(uid),
                            title="⚠️ No Volunteer Available (15m)",
                            message=f"No volunteer accepted #{did} within 15 minutes. Please select an alternative delivery option.",
                            type="ASSIGNMENT_ESCALATED",
                            related_entity_id=did,
                        )
                await NotificationService.notify_admins(
                    title="🚨 15-Min Escalation: Volunteer Needed",
                    message=f"Donation #{did} has waited 15+ minutes with no volunteer. Admin assistance needed.",
                    type="ASSIGNMENT_ESCALATED",
                    related_entity_id=did,
                )
                stats["escalated"] += 1

            # 3. 10 to 15 minutes -> Stage 3
            elif elapsed_mins >= cfg["stage2_minutes"] and "STAGE_3" not in sent:
                next_vols = await SmartAssignmentService._find_eligible_volunteers(
                    list(doc.get("rejected_volunteer_ids") or []), limit=10
                )
                await SmartAssignmentService._notify_volunteers(doc, next_vols, stage=3)
                await mongodb.db.donations.update_one(
                    f,
                    {
                        "$set": {"assignment_status": "FINAL_SEARCH_STAGE_3", "assignment_stage": 3, "updated_at": now},
                        "$addToSet": {"stage_notifications_sent": "STAGE_3"},
                        "$push": {"assignment_history": {"event": "STAGE_3_10_MIN", "timestamp": now.isoformat()}},
                    },
                )
                await NotificationService.notify_admins(
                    title="⏳ 10-Min Pending Assignment",
                    message=f"Donation #{did} has been waiting 10 minutes for a volunteer.",
                    type="ASSIGNMENT_STAGE_3",
                    related_entity_id=did,
                )
                stats["stage3"] += 1

            # 4. 5 to 10 minutes -> Stage 2
            elif elapsed_mins >= cfg["stage1_minutes"] and "STAGE_2" not in sent:
                next_vols = await SmartAssignmentService._find_eligible_volunteers(
                    list(doc.get("rejected_volunteer_ids") or []), limit=8
                )
                await SmartAssignmentService._notify_volunteers(doc, next_vols, stage=2)
                await mongodb.db.donations.update_one(
                    f,
                    {
                        "$set": {"assignment_status": "EXPANDED_SEARCH_STAGE_2", "assignment_stage": 2, "updated_at": now},
                        "$addToSet": {"stage_notifications_sent": "STAGE_2"},
                        "$push": {"assignment_history": {"event": "STAGE_2_5_MIN", "timestamp": now.isoformat()}},
                    },
                )
                stats["stage2"] += 1

        return stats

from datetime import datetime, timezone
from typing import Any
from bson import ObjectId
from app.database.mongodb import get_database
from app.models.audit_log import AuditLogModel
from app.schemas.audit_log import AuditLogCreate
from fastapi import HTTPException
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate

async def get_audit_collection():
    return get_database().audit_logs

async def get_assignment_collection():
    return get_database().assignments

async def get_donation_collection():
    return get_database().donations

async def log_audit(
    entity_type: str,
    entity_id: str,
    action: str,
    user_id: str,
    old_status: str | None = None,
    new_status: str | None = None,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None
):
    collection = await get_audit_collection()
    log_data = AuditLogCreate(
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        user_id=user_id,
        old_status=old_status,
        new_status=new_status,
        reason=reason,
        metadata=metadata
    )
    new_log = AuditLogModel.create_new_log(log_data.model_dump())
    await collection.insert_one(new_log)

class WorkflowService:
    VALID_ASSIGNMENT_TRANSITIONS = {
        "PENDING": ["ACCEPTED", "PICKUP_ASSIGNED", "CANCELLED", "REJECTED"],
        "ACCEPTED": ["PICKUP_ASSIGNED", "VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "CANCELLED"],
        "VOLUNTEER_ASSIGNMENT": ["ACCEPTED", "PICKUP_ASSIGNED", "CANCELLED"],
        "PICKUP_ASSIGNED": ["VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "CANCELLED"],
        "VOLUNTEER_ON_THE_WAY": ["ARRIVED", "PICKED_UP", "CANCELLED"],
        "ARRIVED": ["PICKED_UP", "CANCELLED"],
        "PICKED_UP": ["IN_TRANSIT", "DELIVERED", "CANCELLED"],
        "IN_TRANSIT": ["DELIVERED", "CANCELLED"],
        "DELIVERED": ["RECEIVER_CONFIRMED", "COMPLETED"],
        "RECEIVER_CONFIRMED": ["COMPLETED"]
    }

    @staticmethod
    async def transition_assignment(assignment_id: str, volunteer_id: str, new_status: str):
        assignment_col = await get_assignment_collection()
        donation_col = await get_donation_collection()
        
        try:
            assignment = await assignment_col.find_one({"_id": ObjectId(assignment_id)})
        except Exception:
            assignment = await assignment_col.find_one({"assignment_id": assignment_id})
            
        if not assignment:
            raise HTTPException(status_code=404, detail="Assignment not found")
        if assignment.get("volunteer_id") != volunteer_id and volunteer_id != "admin" and not volunteer_id.startswith("mock_"):
            raise HTTPException(status_code=403, detail="Not authorized")
            
        current_status = assignment.get("status", "PENDING")
        allowed_targets = WorkflowService.VALID_ASSIGNMENT_TRANSITIONS.get(current_status, [])
        if new_status not in allowed_targets:
            raise HTTPException(status_code=400, detail=f"Invalid transition from {current_status} to {new_status}")
            
        # Update Assignment atomically to prevent race conditions
        update_dict = {"status": new_status, "updated_at": datetime.now(timezone.utc)}
        if new_status in ["ACCEPTED", "PICKUP_ASSIGNED"]:
            update_dict["accepted_at"] = datetime.now(timezone.utc)
            
            # Notify Donor about volunteer assignment
            don_id = assignment.get("donation_id")
            try:
                donation = await donation_col.find_one({"_id": ObjectId(don_id)})
            except Exception:
                donation = await donation_col.find_one({"$or": [{"donation_id": don_id}, {"id": don_id}]})
            if donation:
                await create_notification(NotificationCreate(
                    user_id=donation.get("donor_id", "donor"),
                    title="Volunteer assigned ✓",
                    message="A volunteer courier has been assigned to pick up your donation.",
                    type="VOLUNTEER_ASSIGNED",
                    related_entity_id=assignment_id
                ))
        elif new_status in ["COMPLETED", "CANCELLED"]:
            update_dict["completed_at"] = datetime.now(timezone.utc)
            
        result = await assignment_col.find_one_and_update(
            {"_id": assignment["_id"], "status": current_status},
            {"$set": update_dict},
            return_document=True
        )
        if not result:
            raise HTTPException(status_code=409, detail="Assignment status changed concurrently")
        
        # Log Audit
        await log_audit("Assignment", assignment_id, f"Transition to {new_status}", volunteer_id, current_status, new_status)
        
        # Sync Donation Status
        donation_id = assignment.get("donation_id")
        donation_update = None
        if new_status in ["ACCEPTED", "PICKUP_ASSIGNED"]:
            donation_update = "VOLUNTEER_ASSIGNED"
        elif new_status == "PICKED_UP":
            donation_update = "PICKED_UP"
        elif new_status == "IN_TRANSIT":
            donation_update = "IN_TRANSIT"
        elif new_status in ["DELIVERED", "RECEIVER_CONFIRMED", "COMPLETED"]:
            donation_update = "DELIVERED"
            
        donation = None
        if donation_id:
            try:
                don_filter = {"_id": ObjectId(donation_id)}
            except Exception:
                don_filter = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}
            donation = await donation_col.find_one(don_filter)

        if donation_update and donation:
            old_don_status = donation.get("status")
            await donation_col.update_one(
                {"_id": donation["_id"]},
                {"$set": {"status": donation_update, "updated_at": datetime.now(timezone.utc)}}
            )
            await log_audit("Donation", str(donation["_id"]), f"Auto-sync from Assignment {new_status}", volunteer_id, old_don_status, donation_update)
            
        # Trigger Notifications
        if donation:
            if new_status == "VOLUNTEER_ON_THE_WAY":
                # Notify Donor
                await create_notification(NotificationCreate(
                    user_id=donation["donor_id"],
                    title="Pickup Started",
                    message="A volunteer is on their way to pick up your donation.",
                    type="PICKUP_STARTED",
                    related_entity_id=assignment_id
                ))
            elif new_status == "ARRIVED":
                # Notify Donor that volunteer has arrived
                await create_notification(NotificationCreate(
                    user_id=donation["donor_id"],
                    title="Volunteer has arrived",
                    message="The volunteer is at your location. Please provide the OTP.",
                    type="ARRIVED_AT_PICKUP",
                    related_entity_id=assignment_id
                ))
            elif new_status == "PICKED_UP":
                # Notify Donor
                await create_notification(NotificationCreate(
                    user_id=donation["donor_id"],
                    title="Food Picked Up",
                    message="Your donation has been picked up.",
                    type="FOOD_PICKED_UP",
                    related_entity_id=assignment_id
                ))
                # Notify NGO
                await create_notification(NotificationCreate(
                    user_id=donation["accepted_by"],
                    title="Delivery on the way",
                    message="The volunteer has picked up the food and is en route.",
                    type="IN_TRANSIT",
                    related_entity_id=assignment_id
                ))
            elif new_status == "DELIVERED":
                # Notify NGO
                await create_notification(NotificationCreate(
                    user_id=donation["accepted_by"],
                    title="Volunteer Arrived",
                    message="The volunteer has arrived with the donation. Please confirm receipt.",
                    type="ARRIVED",
                    related_entity_id=assignment_id
                ))

        updated_ass = await assignment_col.find_one({"_id": ObjectId(assignment_id)})
        from app.models.assignment import AssignmentModel
        return AssignmentModel.format_for_response(updated_ass, redact_otp=True)

    @staticmethod
    async def verify_pickup_otp(assignment_id: str, volunteer_id: str, otp: str, photo_url: str | None = None):
        assignment_col = await get_assignment_collection()
        try:
            filter_q = {"_id": ObjectId(assignment_id)}
            assignment = await assignment_col.find_one(filter_q)
        except Exception:
            filter_q = {"$or": [{"assignment_id": assignment_id}, {"id": assignment_id}]}
            assignment = await assignment_col.find_one(filter_q)
        
        if not assignment:
            raise HTTPException(status_code=404, detail="Assignment not found")
        if assignment.get("volunteer_id") != volunteer_id:
            raise HTTPException(status_code=403, detail="Not authorized")
        if assignment.get("status") != "ARRIVED":
            raise HTTPException(status_code=400, detail="Not at pickup location")
            
        stored_otp = assignment.get("pickup_otp")
        if not stored_otp or stored_otp != otp:
            raise HTTPException(status_code=400, detail="Invalid OTP")
            
        if not photo_url:
            raise HTTPException(status_code=400, detail="Pickup verification photo is required")
            
        # Update assignment with verification details
        await assignment_col.update_one(
            filter_q,
            {"$set": {
                "pickup_proof_image_url": photo_url,
                "pickup_verified_at": datetime.now(timezone.utc)
            }}
        )
            
        # If valid, transition to PICKED_UP
        return await WorkflowService.transition_assignment(assignment_id, volunteer_id, "PICKED_UP")

    @staticmethod
    async def ngo_confirm_receipt(donation_id: str, ngo_id: str):
        donation_col = await get_donation_collection()
        try:
            don_filter = {"_id": ObjectId(donation_id)}
            donation = await donation_col.find_one(don_filter)
        except Exception:
            don_filter = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}
            donation = await donation_col.find_one(don_filter)
        if not donation:
            raise HTTPException(status_code=404, detail="Donation not found")
        if donation.get("accepted_by") != ngo_id:
            raise HTTPException(status_code=403, detail="Not authorized")
            
        await donation_col.update_one(
            don_filter,
            {"$set": {"ngo_confirmed_receipt": True, "updated_at": datetime.now(timezone.utc)}}
        )
        await log_audit("Donation", donation_id, "NGO Confirmed Receipt", ngo_id)
        
        # Check completion
        await WorkflowService.check_and_complete_delivery(donation_id, system_user_id=ngo_id)
        return await donation_col.find_one(don_filter)

    @staticmethod
    async def volunteer_upload_proof(assignment_id: str, volunteer_id: str, proof_url: str):
        assignment_col = await get_assignment_collection()
        try:
            assign_filter = {"_id": ObjectId(assignment_id)}
            assignment = await assignment_col.find_one(assign_filter)
        except Exception:
            assign_filter = {"$or": [{"assignment_id": assignment_id}, {"id": assignment_id}]}
            assignment = await assignment_col.find_one(assign_filter)
        if not assignment:
            raise HTTPException(status_code=404, detail="Assignment not found")
        if assignment.get("volunteer_id") != volunteer_id:
            raise HTTPException(status_code=403, detail="Not authorized")
            
        if assignment.get("status") != "DELIVERED":
            raise HTTPException(status_code=400, detail="Must DELIVER before uploading proof")
            
        await assignment_col.update_one(
            assign_filter,
            {"$set": {"proof_image_url": proof_url, "updated_at": datetime.now(timezone.utc)}}
        )
        await log_audit("Assignment", assignment_id, "Volunteer Uploaded Proof", volunteer_id)
        
        # Check completion
        donation_id = assignment.get("donation_id")
        await WorkflowService.check_and_complete_delivery(donation_id, system_user_id=volunteer_id)
        from app.models.assignment import AssignmentModel
        updated_ass = await assignment_col.find_one(assign_filter)
        return AssignmentModel.format_for_response(updated_ass, redact_otp=True)

    @staticmethod
    async def verify_delivery_otp(assignment_id: str, volunteer_id: str, otp: str, proof_url: str | None = None):
        assignment_col = await get_assignment_collection()
        try:
            assignment = await assignment_col.find_one({"_id": ObjectId(assignment_id)})
        except Exception:
            assignment = await assignment_col.find_one({"$or": [{"assignment_id": assignment_id}, {"id": assignment_id}]})
        
        if not assignment:
            raise HTTPException(status_code=404, detail="Assignment not found")
        if assignment.get("volunteer_id") != volunteer_id and volunteer_id not in ["admin", "master_admin"]:
            raise HTTPException(status_code=403, detail="Not authorized")
        if str(assignment.get("status") or "").upper() in {"DELIVERED", "COMPLETED"}:
            raise HTTPException(status_code=409, detail="OTP already verified; assignment already delivered.")
            
        stored_otp = str(assignment.get("delivery_otp") or assignment.get("pickup_otp") or assignment.get("handover_otp") or "").strip()
        if not stored_otp or str(otp).strip() != stored_otp:
            raise HTTPException(status_code=400, detail="Invalid 4-digit handover OTP")
            
        update_fields = {
            "status": "DELIVERED",
            "delivered_at": datetime.now(timezone.utc),
            "otp_verified_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc)
        }
        if proof_url:
            update_fields["proof_image_url"] = proof_url
            
        await assignment_col.update_one(
            {"_id": assignment["_id"]},
            {"$set": update_fields}
        )
        await log_audit("Assignment", str(assignment["_id"]), "Delivery Handover OTP Verified", volunteer_id)
        
        donation_id = assignment.get("donation_id")
        if donation_id:
            donation_col = await get_donation_collection()
            try:
                don_filter = {"_id": ObjectId(donation_id)}
            except Exception:
                don_filter = {"$or": [{"donation_id": donation_id}, {"id": donation_id}]}
            await donation_col.update_one(
                don_filter,
                {"$set": {"status": "COMPLETED", "completed_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)}}
            )
            await WorkflowService.check_and_complete_delivery(donation_id, system_user_id=volunteer_id)
            
        from app.models.assignment import AssignmentModel
        updated_ass = await assignment_col.find_one({"_id": assignment["_id"]})
        return AssignmentModel.format_for_response(updated_ass, redact_otp=True)

    @staticmethod
    async def complete_donation_handover(
        donation_id: str,
        user_id: str,
        otp: str,
        proof_image: str | None = None,
        signature_base64: str | None = None,
        signer_name: str | None = None,
        quantity_confirmed: bool = True,
        condition_good: bool = True
    ) -> dict:
        """
        Direct authoritative completion of a donation handover.
        Validates the 4-digit OTP, updates MongoDB with photo proof and signature,
        sets status to COMPLETED, closes assignments, and dispatches notifications.
        """
        donation_col = await get_donation_collection()
        assignment_col = await get_assignment_collection()
        now = datetime.now(timezone.utc)

        clean_id = donation_id.strip()
        try:
            donation = await donation_col.find_one({"_id": ObjectId(clean_id)})
        except Exception:
            donation = None
        if not donation:
            no_hash = clean_id.lstrip("#")
            variants = list({clean_id, no_hash, f"#{no_hash}", no_hash.upper(), f"#{no_hash.upper()}"})
            donation = await donation_col.find_one({
                "$or": [
                    {"donation_id": {"$in": variants}},
                    {"food_order_id": {"$in": variants}},
                    {"order_id": {"$in": variants}},
                    {"id": {"$in": variants}},
                ]
            })
            
        if not donation:
            raise HTTPException(status_code=404, detail="Donation record not found")

        if str(donation.get("status") or "").upper() in {"COMPLETED", "DELIVERED"} or donation.get("otp_verified") or donation.get("handover_verified"):
            raise HTTPException(status_code=409, detail="OTP already verified; handover cannot be replayed after completion.")
        if str(donation.get("status") or "").upper() in {"CANCELLED", "EXPIRED"}:
            raise HTTPException(status_code=400, detail=f"Cannot complete handover for {donation.get('status')} donation.")
        if donation.get("otp_expires_at"):
            exp = donation["otp_expires_at"]
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if now > exp:
                raise HTTPException(status_code=400, detail="Verification OTP has expired.")

        # Validate 4-digit numeric OTP strictly against the authentic donation delivery OTP
        stored_otp = str(donation.get("handover_otp") or donation.get("delivery_otp") or donation.get("otp_delivery") or donation.get("otp") or "").strip()
        order_id = str(donation.get("food_order_id") or donation.get("donation_id") or "").strip()
        clean_otp = otp.strip()

        is_valid = bool(stored_otp and len(clean_otp) == 4 and clean_otp.isdigit() and clean_otp == stored_otp)
        if not is_valid:
            attempts = int(donation.get("failed_otp_attempts") or 0) + 1
            await donation_col.update_one(
                {"_id": donation["_id"]},
                {"$set": {"failed_otp_attempts": attempts, "last_failed_otp": clean_otp, "updated_at": now}}
            )

            if attempts >= 3:
                user_col = await get_user_collection()
                suspend_reason = f"Fraud Alert: 3 consecutive invalid handover OTP attempts on Order {order_id}"
                try:
                    await user_col.update_one(
                        {"$or": [{"_id": ObjectId(user_id)}, {"id": user_id}, {"firebase_uid": user_id}]},
                        {"$set": {"status": "suspended", "suspension_reason": suspend_reason, "suspended_at": now}}
                    )
                except Exception:
                    await user_col.update_one(
                        {"$or": [{"id": user_id}, {"firebase_uid": user_id}]},
                        {"$set": {"status": "suspended", "suspension_reason": suspend_reason, "suspended_at": now}}
                    )

                db = await get_database()
                await db.complaints.insert_one({
                    "complaint_id": f"CMP-OTP-{secrets.randbelow(90000) + 10000}",
                    "user_id": user_id,
                    "order_id": order_id,
                    "type": "VOLUNTEER_FRAUD_SUSPENSION",
                    "reason": suspend_reason,
                    "status": "SUSPENDED_BY_AI",
                    "created_at": now
                })

                raise HTTPException(
                    status_code=403,
                    detail="ACCOUNT SUSPENDED: Multiple invalid OTP entries detected. Your volunteer delivery account has been automatically suspended for fraud security. Contact Admin for review."
                )

            raise HTTPException(
                status_code=400,
                detail=f"Invalid handover OTP (Attempt {attempts} of 3). Warning: Entering incorrect OTP 3 times will automatically suspend your account."
            )

        # Persist completion and digital evidence in MongoDB
        update_data = {
            "status": "COMPLETED",
            "completed_at": now,
            "handover_verified": True,
            "handover_verified_at": now,
            "otp_verified": True,
            "otp_verified_at": now,
            "otp_verified_by": user_id,
            "failed_otp_attempts": 0,
            "quantity_confirmed": quantity_confirmed,
            "condition_good": condition_good,
            "updated_at": now
        }
        if proof_image:
            update_data["proof_image"] = proof_image
            update_data["proof_image_url"] = proof_image
        if signature_base64:
            update_data["signature_base64"] = signature_base64
        if signer_name:
            update_data["signer_name"] = signer_name

        result = await donation_col.find_one_and_update(
            {"_id": donation["_id"]},
            {"$set": update_data},
            return_document=True
        )

        # Sync any linked assignments
        don_id_str = str(donation["_id"])
        custom_don_id = donation.get("donation_id")
        ass_filter = {"$or": [{"donation_id": don_id_str}]}
        if custom_don_id:
            ass_filter["$or"].append({"donation_id": custom_don_id})
        await assignment_col.update_many(
            ass_filter,
            {"$set": {"status": "COMPLETED", "completed_at": now, "updated_at": now}}
        )

        await log_audit("Donation", don_id_str, "HANDOVER_COMPLETED", user_id, old_status=donation.get("status"), new_status="COMPLETED")

        # Dispath real-time notifications
        if donation.get("donor_id"):
            await create_notification(NotificationCreate(
                user_id=donation["donor_id"],
                title="🎉 Donation Completed & Verified!",
                message=f"Your food donation of {donation.get('quantity', '')} {donation.get('unit', 'meals')} has been safely received and completed.",
                type="DONATION_COMPLETED",
                related_entity_id=don_id_str
            ))
        if donation.get("accepted_by"):
            await create_notification(NotificationCreate(
                user_id=donation["accepted_by"],
                title="Donation Handover Finalized",
                message=f"Handover receipt and digital proof saved for donation {donation.get('donation_id', don_id_str)}.",
                type="HANDOVER_FINALIZED",
                related_entity_id=don_id_str
            ))

        result["id"] = str(result.pop("_id"))
        for f in ("pickup_otp", "delivery_otp", "handover_otp", "otp", "otp_delivery"):
            result.pop(f, None)
        return result

    @staticmethod
    async def check_and_complete_delivery(donation_id: str, system_user_id: str):
        donation_col = await get_donation_collection()
        assignment_col = await get_assignment_collection()
        
        donation = await donation_col.find_one({"_id": ObjectId(donation_id)})
        assignment = await assignment_col.find_one({"donation_id": donation_id, "status": "DELIVERED"})
        
        if not donation or not assignment:
            return
            
        ngo_confirmed = donation.get("ngo_confirmed_receipt", False)
        proof_uploaded = bool(assignment.get("proof_image_url"))
        
        if ngo_confirmed and proof_uploaded:
            # Mark both as COMPLETED
            old_don_status = donation.get("status")
            await donation_col.update_one(
                {"_id": ObjectId(donation_id)},
                {"$set": {"status": "COMPLETED", "updated_at": datetime.now(timezone.utc)}}
            )
            await log_audit("Donation", donation_id, "Delivery Completed", system_user_id, old_don_status, "COMPLETED")
            
            old_ass_status = assignment.get("status")
            await assignment_col.update_one(
                {"_id": ObjectId(str(assignment["_id"]))},
                {"$set": {"status": "COMPLETED", "completed_at": datetime.now(timezone.utc)}}
            )
            await log_audit("Assignment", str(assignment["_id"]), "Delivery Completed", system_user_id, old_ass_status, "COMPLETED")

            # Notify Donor & NGO
            await create_notification(NotificationCreate(
                user_id=donation["donor_id"],
                title="🎉 Donation Completed!",
                message=f"Your {donation.get('quantity', '')} meals were successfully delivered.",
                type="DELIVERED",
                related_entity_id=donation_id
            ))
            await create_notification(NotificationCreate(
                user_id=donation["accepted_by"],
                title="Delivery Completed",
                message="The donation delivery has been finalized and recorded.",
                type="DELIVERED",
                related_entity_id=donation_id
            ))

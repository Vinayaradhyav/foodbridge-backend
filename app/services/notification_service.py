import logging
from typing import Any, Dict, List, Optional
from datetime import datetime, timedelta, timezone
from app.database.mongodb import get_database
from app.models.notification import NotificationModel
from app.schemas.notification import NotificationCreate
from app.core.firebase_config import get_messaging_client
import firebase_admin
from firebase_admin import messaging

logger = logging.getLogger(__name__)

async def get_notification_collection():
    db = get_database()
    return db["notifications"]

async def create_notification(notification_data: NotificationCreate) -> NotificationModel:
    """Creates a notification in DB with deduplication protection and attempts to push to FCM."""
    collection = await get_notification_collection()
    now = datetime.now(timezone.utc)
    recent_cutoff = now - timedelta(minutes=10)

    dedup_filter: Dict[str, Any] = {
        "user_id": notification_data.user_id,
        "type": notification_data.type,
        "created_at": {"$gte": recent_cutoff},
    }
    if notification_data.related_entity_id:
        dedup_filter["related_entity_id"] = notification_data.related_entity_id
    else:
        dedup_filter["title"] = notification_data.title
        dedup_filter["message"] = notification_data.message

    existing = await collection.find_one(dedup_filter)
    if existing:
        return NotificationModel(**existing)

    db_notif = NotificationModel(**notification_data.model_dump())

    await collection.insert_one(db_notif.model_dump(by_alias=True))

    # Try sending push notification
    try:
        await send_push_notification(db_notif)
    except Exception as e:
        logger.error(f"Failed to send push notification: {e}")

    return db_notif

async def send_push_notification(notification: NotificationModel):
    """Retrieves recipient FCM token(s) and sends live Firebase push notification."""
    db = get_database()
    messaging_client = get_messaging_client()
    if not messaging_client:
        logger.info("Firebase Cloud Messaging (FCM) is not active. Push notification skipped.")
        return

    # 1. Admin Broadcast / Support Notifications -> push to all admin devices
    if notification.user_id in ["admin", "admin_broadcast"] or "admin" in notification.user_id.lower():
        cursor = db["users"].find({
            "$or": [
                {"role": {"$regex": "^admin$", "$options": "i"}},
                {"email": "admin@foodbridge.org"},
                {"id": "admin_master_001"},
                {"firebase_uid": "admin_master_001"}
            ]
        })
        admins = await cursor.to_list(20)
        for adm in admins:
            token = adm.get("fcm_token")
            if token:
                try:
                    message = messaging.Message(
                        notification=messaging.Notification(
                            title=notification.title,
                            body=notification.message or notification.body or "",
                        ),
                        data={
                            "type": notification.type,
                            "related_entity_id": notification.related_entity_id or "",
                            "notification_id": notification.notification_id,
                        },
                        token=token,
                    )
                    messaging_client.send(message)
                    logger.info(f"Successfully sent FCM push to admin: {adm.get('email')}")
                except Exception as e:
                    logger.warning(f"FCM push to admin failed: {e}")
        return

    # 2. Targeted User Notification -> find user by UID, ID, Email, or Phone
    target = notification.user_id.strip()
    digits = "".join([c for c in target if c.isdigit()])
    user = await db["users"].find_one({
        "$or": [
            {"firebase_uid": target},
            {"id": target},
            {"user_id": target},
            {"email": target},
            {"phone": target},
            {"phone": {"$regex": digits}} if len(digits) >= 7 else {"firebase_uid": target}
        ]
    })
    
    fcm_token = user.get("fcm_token") if user else None
    if not fcm_token:
        # Check dedicated fcm_tokens collection
        token_doc = await db["fcm_tokens"].find_one({"user_id": target})
        if token_doc:
            fcm_token = token_doc.get("token")

    if not fcm_token:
        logger.info(f"User {notification.user_id} has no FCM token. Skipping push.")
        return
        
    message = messaging.Message(
        notification=messaging.Notification(
            title=notification.title,
            body=notification.message or notification.body or "",
        ),
        data={
            "type": notification.type,
            "related_entity_id": notification.related_entity_id or "",
            "notification_id": notification.notification_id,
        },
        token=fcm_token,
    )
    
    try:
        response = messaging_client.send(message)
        logger.info(f"Successfully sent FCM push notification: {response}")
    except Exception as e:
        logger.error(f"FCM push notification delivery failed: {e}")

async def get_user_notifications(user_id: str, limit: int = 50, role: str = "") -> List[NotificationModel]:
    db = get_database()
    collection = db["notifications"]
    is_adm = "admin" in user_id.lower() or role.strip().lower() == "admin"
    role_lower = role.strip().lower()

    or_terms = [{"user_id": user_id}]
    if is_adm:
        or_terms.extend([
            {"user_id": "admin_broadcast"},
            {"user_id": "admin"},
            {"user_id": "ADMIN"},
            {"user_id": "admin_master_001"},
            {"user_id": "all"},
        ])
    else:
        or_terms.extend([{"user_id": "broadcast"}, {"user_id": "all"}])
        if role_lower in {"ngo", "food_receiver", "receiver", "relief_hub"}:
            or_terms.extend([{"user_id": "receiver"}, {"target_role": "receiver"}, {"user_id": "FOOD_RECEIVER"}])
        elif role_lower == "volunteer":
            or_terms.extend([{"user_id": "volunteer"}, {"target_role": "volunteer"}, {"user_id": "VOLUNTEER"}])
        elif role_lower == "donor":
            or_terms.extend([{"user_id": "donor"}, {"target_role": "donor"}])

    dismissed_ids: set[str] = set()
    try:
        dm_cursor = db["dismissed_notifications"].find({"user_id": user_id}, {"notification_id": 1})
        async for d in dm_cursor:
            if d.get("notification_id"):
                dismissed_ids.add(str(d["notification_id"]))
    except Exception:
        pass

    cursor = collection.find({"$or": or_terms}).sort("created_at", -1).limit(limit * 2)
    results: List[NotificationModel] = []
    async for doc in cursor:
        nid = str(doc.get("notification_id") or doc.get("_id") or "")
        if nid in dismissed_ids or str(doc.get("_id") or "") in dismissed_ids:
            continue
        results.append(NotificationModel(**doc))
        if len(results) >= limit:
            break
    return results

async def mark_as_read(notification_id: str, user_id: str):
    from bson import ObjectId
    collection = await get_notification_collection()
    or_filter: List[Dict[str, Any]] = [{"notification_id": notification_id}]
    try:
        or_filter.append({"_id": ObjectId(notification_id)})
    except Exception:
        pass
    await collection.update_one(
        {"$or": or_filter},
        {"$set": {"read": True}}
    )

async def mark_all_as_read(user_id: str):
    collection = await get_notification_collection()
    if user_id == "admin_broadcast" or "admin" in user_id.lower():
        filt = {"user_id": {"$in": ["admin_broadcast", "admin", "ADMIN", "admin_master_001"]}, "read": False}
    else:
        filt = {"user_id": user_id, "read": False}
    await collection.update_many(
        filt,
        {"$set": {"read": True}}
    )

async def delete_notification(notification_id: str, user_id: str) -> bool:
    from bson import ObjectId
    db = get_database()
    collection = db["notifications"]
    try:
        await db["dismissed_notifications"].update_one(
            {"user_id": user_id, "notification_id": notification_id},
            {"$set": {"user_id": user_id, "notification_id": notification_id, "dismissed_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except Exception:
        pass

    or_filter: List[Dict[str, Any]] = [{"notification_id": notification_id}]
    try:
        or_filter.append({"_id": ObjectId(notification_id)})
    except Exception:
        pass
    doc = await collection.find_one({"$or": or_filter})
    if not doc:
        return True
    # Only hard-delete rows targeted specifically to this user/admin; shared broadcasts remain dismissed per-user
    owner = str(doc.get("user_id") or "")
    if owner in {user_id, "admin_broadcast", "admin"}:
        res = await collection.delete_many({"$or": or_filter})
        return res.deleted_count > 0
    return True

async def clear_all_notifications(user_id: str) -> int:
    db = get_database()
    collection = db["notifications"]
    if user_id == "admin_broadcast" or "admin" in user_id.lower():
        f = {"user_id": {"$in": ["admin_broadcast", "admin"]}}
    else:
        f = {"user_id": user_id}
    res = await collection.delete_many(f)
    try:
        # Also mark any visible broadcast notifications as dismissed for this user
        visible = await collection.find(
            {"user_id": {"$in": ["broadcast", "all", "receiver", "volunteer", "donor"]}},
            {"notification_id": 1, "_id": 1},
        ).to_list(length=500)
        for v in visible:
            nid = str(v.get("notification_id") or v.get("_id") or "")
            if nid:
                await db["dismissed_notifications"].update_one(
                    {"user_id": user_id, "notification_id": nid},
                    {"$set": {"user_id": user_id, "notification_id": nid, "dismissed_at": datetime.now(timezone.utc)}},
                    upsert=True,
                )
    except Exception:
        pass
    return res.deleted_count

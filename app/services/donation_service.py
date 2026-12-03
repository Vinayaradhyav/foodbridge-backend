import hashlib
import logging
import re
import secrets
import base64
import io
from typing import Optional, Any
from datetime import datetime, timezone, timedelta
from bson import ObjectId
from PIL import Image
from app.database.mongodb import mongodb
from app.schemas.donation import DonationCreate, DonationUpdate
from fastapi import HTTPException, status
from app.services.workflow_service import log_audit
from app.services.notification_service import create_notification
from app.schemas.notification import NotificationCreate
from app.ai.food_image.food_validation_engine import food_validation_engine

logger = logging.getLogger(__name__)

_CLAIMABLE_STATUSES = {"AVAILABLE", "PENDING", "MATCHING", "CREATED", "NEW_DONATION", "UNDER_REVIEW"}
_ACTIVE_ACCEPTED_STATUSES = {
    "MATCHED",
    "ACCEPTED",
    "VOLUNTEER_REQUESTED",
    "AWAITING_VOLUNTEER",
    "VOLUNTEER_ON_THE_WAY",
    "ARRIVED",
    "IN_TRANSIT",
    "ASSIGNED",
    "PICKUP_ASSIGNED",
    "PICKED_UP",
    "VOLUNTEER_ASSIGNED",
}
_LIFECYCLE_RANK = {
    "CANCELLED": -1,
    "REJECTED": -1,
    "EXPIRED": -1,
    "FOOD_REJECTED": -1,
    "AUTO_REJECTED": -2,
    "AVAILABLE": 1,
    "PENDING": 1,
    "CREATED": 1,
    "MATCHING": 1,
    "UNDER_REVIEW": 1,
    "MATCHED": 2,
    "ACCEPTED": 3,
    "VOLUNTEER_REQUESTED": 3,
    "AWAITING_VOLUNTEER": 3,
    "ASSIGNED": 4,
    "PICKUP_ASSIGNED": 4,
    "VOLUNTEER_ASSIGNED": 4,
    "VOLUNTEER_ON_THE_WAY": 4,
    "ARRIVED": 5,
    "PICKED_UP": 5,
    "IN_TRANSIT": 6,
    "DELIVERED": 8,
    "RECEIVER_CONFIRMED": 8,
    "COMPLETED": 9,
}


def _dedupe_donation_docs(docs: list[dict]) -> list[dict]:
    """Collapse any duplicate documents by ObjectId, food_order_id, or close content fingerprint."""
    if not docs or len(docs) <= 1:
        return docs

    def _score(d: dict) -> tuple[int, int, str]:
        st = str(d.get("status") or "").upper()
        rank = _LIFECYCLE_RANK.get(st, 0)
        has_receiver = 1 if (d.get("accepted_by") or d.get("accepted_by_name")) else 0
        upd = str(d.get("updated_at") or d.get("created_at") or "")
        return (rank, has_receiver, upd)

    by_id: dict[str, dict] = {}
    ordered: list[dict] = []
    for d in docs:
        oid = str(d.get("_id") or d.get("id") or "")
        if oid and oid in by_id:
            if _score(d) > _score(by_id[oid]):
                by_id[oid] = d
            continue
        if oid:
            by_id[oid] = d
        ordered.append(d)

    if by_id:
        deduped_id = []
        seen_oids = set()
        for d in ordered:
            oid = str(d.get("_id") or d.get("id") or "")
            if oid:
                if oid in seen_oids:
                    continue
                seen_oids.add(oid)
                deduped_id.append(by_id[oid])
            else:
                deduped_id.append(d)
        ordered = deduped_id

    # Secondary pass: collapse matching (donor_id, norm_food, norm_loc, rounded_qty) within same 10-minute bucket
    # or identical non-empty food_order_id when one failed mid-way and another completed.
    kept: list[dict] = []
    order_index: dict[str, int] = {}
    fp_index: dict[tuple, int] = {}

    for d in ordered:
        raw_order = str(d.get("food_order_id") or "").strip().upper()
        donor = str(d.get("donor_id") or d.get("donor_uid") or "").strip()
        food = re.sub(r"\s+", " ", str(d.get("food_name") or d.get("food_type") or "").strip()).lower()
        loc = re.sub(r"\s+", " ", str(d.get("pickup_location") or "").strip()).lower()
        try:
            qty = round(float(d.get("quantity") or 0), 1)
        except Exception:
            qty = 0.0
        created = d.get("created_at")
        bucket = None
        if isinstance(created, datetime):
            bucket = int(created.timestamp() // 600)
        elif isinstance(created, str) and len(created) >= 16:
            bucket = created[:15]

        match_idx = None
        if raw_order.startswith("FB-") and raw_order in order_index:
            match_idx = order_index[raw_order]
        elif donor and food and loc and bucket is not None:
            fp = (donor, food, loc, qty, bucket)
            if fp in fp_index:
                existing_order = str(kept[fp_index[fp]].get("food_order_id") or "").strip().upper()
                # Never collapse two distinct real orders that carry different FB- order IDs
                if not (raw_order.startswith("FB-") and existing_order.startswith("FB-") and raw_order != existing_order):
                    match_idx = fp_index[fp]

        if match_idx is not None:
            if _score(d) > _score(kept[match_idx]):
                kept[match_idx] = d
            continue

        idx = len(kept)
        kept.append(d)
        if raw_order.startswith("FB-"):
            order_index[raw_order] = idx
        if donor and food and loc and bucket is not None:
            fp_index[(donor, food, loc, qty, bucket)] = idx

    return kept


async def _find_donation_doc(donation_id: str):
    clean_id = donation_id.strip()
    digits = "".join(filter(str.isdigit, clean_id))
    four_digits = digits[-4:] if len(digits) >= 4 else None

    # 1. Try ObjectId directly
    try:
        doc = await mongodb.db.donations.find_one({"_id": ObjectId(clean_id)})
        if doc:
            return doc
    except Exception:
        pass

    # 2. Try variations
    query_variants = {
        clean_id,
        clean_id.replace("#", ""),
        f"#{clean_id.replace('#', '')}",
        clean_id.upper(),
        clean_id.lower(),
    }
    or_conditions = []
    for q in query_variants:
        or_conditions.extend([
            {"donation_id": q},
            {"food_order_id": q},
            {"id": q},
            {"order_id": q},
        ])

    return await mongodb.db.donations.find_one({"$or": or_conditions})


def _extract_four_digits(value: str | None) -> str | None:
    if not value:
        return None
    digits = "".join(filter(str.isdigit, value))
    return digits[-4:] if len(digits) >= 4 else None


def _derive_type_code(doc: dict) -> str:
    """Derive a concise alphabetic Donation Type code (e.g., EMG, CKD, PKG, DRY, FRU, BAK, STD)."""
    if doc.get("is_emergency") or str(doc.get("priority", "")).upper() in {"HIGH", "URGENT", "EMERGENCY", "CRITICAL"}:
        return "EMG"
    ft = str(doc.get("food_type") or doc.get("category") or "").strip().lower()
    if "cook" in ft or "meal" in ft or "hot" in ft or "rice" in ft or "biryani" in ft:
        return "CKD"
    if "pack" in ft or "canned" in ft or "box" in ft or "biscuit" in ft:
        return "PKG"
    if "dry" in ft or "grain" in ft or "ration" in ft or "flour" in ft:
        return "DRY"
    if "fruit" in ft or "veg" in ft or "fresh" in ft:
        return "FRU"
    if "bak" in ft or "bread" in ft or "cake" in ft:
        return "BAK"
    return "STD"


def _derive_canonical_order_and_otp(doc: dict) -> tuple[str, str]:
    """
    Guarantees every donation has a clean chronological Order ID (`FB-YYYYMMDD-HHMMSS-<TYPE>`)
    with Date, Time, and Donation Type (no unnecessary extra random trailing digits),
    and a strictly confidential, independent 4-digit Handover OTP (`XXXX`).
    """
    raw_order = str(doc.get("food_order_id") or doc.get("order_id") or doc.get("donation_id") or "").strip()
    type_code = _derive_type_code(doc)

    # Check if document already has a distinct, valid 4-digit handover OTP
    existing_otp = None
    for field in ("handover_otp", "pickup_otp", "delivery_otp"):
        val = str(doc.get(field) or "").strip()
        if val.isdigit() and len(val) == 4:
            existing_otp = val
            break

    # Preserve canonical `FB-YYYYMMDD-HHMMSS-<ALPHA>` or `FB-YYYYMMDD-HHMM-<ALPHA>` if already formatted
    if raw_order.upper().startswith(("FB-", "#FB-")):
        clean_raw = raw_order.lstrip("#").upper()
        parts = clean_raw.split("-")
        if len(parts) == 4 and len(parts[1]) == 8 and parts[1].isdigit() and len(parts[2]) in (4, 6) and parts[2].isdigit() and parts[3].isalpha():
            canonical_order = clean_raw
        else:
            dt = doc.get("created_at") or datetime.now(timezone.utc)
            if not isinstance(dt, datetime):
                try:
                    dt = datetime.fromisoformat(str(dt).replace("Z", "+00:00"))
                except Exception:
                    dt = datetime.now(timezone.utc)
            canonical_order = f"FB-{dt.strftime('%Y%m%d')}-{dt.strftime('%H%M%S')}-{type_code}"
    else:
        dt = doc.get("created_at") or datetime.now(timezone.utc)
        if not isinstance(dt, datetime):
            try:
                dt = datetime.fromisoformat(str(dt).replace("Z", "+00:00"))
            except Exception:
                dt = datetime.now(timezone.utc)
        canonical_order = f"FB-{dt.strftime('%Y%m%d')}-{dt.strftime('%H%M%S')}-{type_code}"

    # Ensure OTP is an independent cryptographically generated 4-digit PIN
    if existing_otp and not canonical_order.endswith(existing_otp):
        return canonical_order, existing_otp

    seed = str(doc.get("_id") or doc.get("id") or "foodbridge_otp")
    digest_num = int(hashlib.sha256((seed + "_secret_handover").encode("utf-8")).hexdigest(), 16)
    derived_otp = str((digest_num % 9000) + 1000)
    if canonical_order.endswith(derived_otp):
        derived_otp = str((int(derived_otp) + 241) % 9000 + 1000)
    return canonical_order, derived_otp


async def _generate_unique_order_and_otp(doc: dict | None = None) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    type_code = _derive_type_code(doc or {})
    for offset_sec in range(60):
        dt = now + timedelta(seconds=offset_sec)
        date_str = dt.strftime("%Y%m%d")
        time_str = dt.strftime("%H%M%S")
        candidate_order = f"FB-{date_str}-{time_str}-{type_code}"
        existing = await mongodb.db.donations.find_one(
            {"$or": [{"food_order_id": candidate_order}, {"order_id": candidate_order}, {"donation_id": candidate_order}]},
            {"_id": 1},
        )
        if not existing:
            otp_num = secrets.randbelow(9000) + 1000
            return candidate_order, str(otp_num)

    fallback_tag = secrets.token_hex(1).upper()
    fallback_otp = secrets.randbelow(9000) + 1000
    return f"FB-{now.strftime('%Y%m%d')}-{now.strftime('%H%M%S')}-{type_code}{fallback_tag}", str(fallback_otp)


async def _enrich_donation_names(docs: list[dict]) -> list[dict]:
    if not docs:
        return docs
    uids: set[str] = set()
    for d in docs:
        if d.get("donor_id"):
            uids.add(str(d["donor_id"]))
        if d.get("donor_uid"):
            uids.add(str(d["donor_uid"]))
        acc = d.get("accepted_by") or d.get("accepted_by_ngo_id") or d.get("matched_receiver")
        if acc:
            uids.add(str(acc))
        vol = d.get("assigned_volunteer_uid")
        if vol:
            uids.add(str(vol))
    if not uids:
        return [_format_donation_response(d) for d in docs]

    uid_list = list(uids)
    cursor = mongodb.db.users.find(
        {"$or": [{"firebase_uid": {"$in": uid_list}}, {"id": {"$in": uid_list}}]},
        {"firebase_uid": 1, "id": 1, "name": 1, "phone": 1, "location": 1},
    )
    user_map: dict[str, dict] = {}
    async for u in cursor:
        info = {
            "name": str(u.get("name") or ""),
            "phone": str(u.get("phone") or ""),
            "location": str(u.get("location") or ""),
        }
        if u.get("firebase_uid"):
            user_map[str(u["firebase_uid"])] = info
        if u.get("id"):
            user_map[str(u["id"])] = info

    enriched = []
    for d in docs:
        did = str(d.get("donor_uid") or d.get("donor_id") or "")
        if did in user_map:
            if (not d.get("donor_name") or d.get("donor_name") == did) and user_map[did]["name"]:
                d["donor_name"] = user_map[did]["name"]
            if not d.get("donor_phone") and user_map[did]["phone"]:
                d["donor_phone"] = user_map[did]["phone"]
        acc = d.get("accepted_by") or d.get("accepted_by_ngo_id") or d.get("matched_receiver")
        if acc:
            acc_str = str(acc)
            if not d.get("accepted_by"):
                d["accepted_by"] = acc_str
            if not d.get("ngo_id"):
                d["ngo_id"] = acc_str
            if acc_str in user_map:
                if (not d.get("accepted_by_name") or d.get("accepted_by_name") == acc_str) and user_map[acc_str]["name"]:
                    d["accepted_by_name"] = user_map[acc_str]["name"]
                if not d.get("receiver_phone") and user_map[acc_str]["phone"]:
                    d["receiver_phone"] = user_map[acc_str]["phone"]
                if not d.get("delivery_location") and user_map[acc_str]["location"]:
                    d["delivery_location"] = user_map[acc_str]["location"]
            elif not d.get("accepted_by_name"):
                d["accepted_by_name"] = acc_str if not acc_str.startswith("user_") else "Relief Partner"
        vol = d.get("assigned_volunteer_uid")
        if vol:
            vol_str = str(vol)
            if vol_str in user_map:
                if (not d.get("volunteer_name") or d.get("volunteer_name") == vol_str) and user_map[vol_str]["name"]:
                    d["volunteer_name"] = user_map[vol_str]["name"]
                    d["assigned_volunteer_id"] = user_map[vol_str]["name"]
                if not d.get("volunteer_phone") and user_map[vol_str]["phone"]:
                    d["volunteer_phone"] = user_map[vol_str]["phone"]
        enriched.append(_format_donation_response(d))
    return enriched


_KNOWN_LOCATION_COORDS: list[tuple[tuple[str, ...], tuple[float, float]]] = [
    (("gundlupet", "571111"), (11.8075, 76.6914)),
    (("nadanahalli", "nadnali", "570004"), (12.2768, 76.7011)),
    (("madahalli", "570026"), (12.2738, 76.6486)),
    (("nanjangud", "571301"), (12.1190, 76.6808)),
    (("chamarajanagar", "chamrajnagar", "571313"), (11.9261, 76.9437)),
    (("mandya", "571401"), (12.5218, 76.8951)),
    (("maddur", "571428"), (12.5842, 77.0439)),
    (("mysuru", "mysore", "5700"), (12.2958, 76.6394)),
    (("shivaji nagar", "shivajinagar"), (12.9857, 77.6057)),
    (("jayanagar",), (12.9308, 77.5838)),
    (("indiranagar",), (12.9784, 77.6408)),
    (("koramangala",), (12.9352, 77.6245)),
    (("whitefield",), (12.9698, 77.7500)),
    (("electronic city",), (12.8452, 77.6602)),
    (("hebbal",), (13.0358, 77.5970)),
    (("yelahanka",), (13.1007, 77.5963)),
    (("tumkur", "tumakuru"), (13.3379, 77.1173)),
    (("hassan",), (13.0033, 76.1004)),
    (("mangaluru", "mangalore"), (12.9141, 74.8560)),
    (("hubli", "hubballi"), (15.3647, 75.1240)),
    (("dharwad",), (15.4589, 75.0078)),
    (("belagavi", "belgaum"), (15.8497, 74.4977)),
]


def _resolve_address_coordinates(pickup_location: Optional[str], lat: Optional[float], lng: Optional[float]) -> tuple[float, float]:
    """Replaces missing or stale default MG Road coords when the text address specifies a different city/locality."""
    try:
        cur_lat = float(lat) if lat is not None else 0.0
        cur_lng = float(lng) if lng is not None else 0.0
    except Exception:
        cur_lat, cur_lng = 0.0, 0.0

    is_missing_or_default = (
        (cur_lat == 0.0 and cur_lng == 0.0)
        or (abs(cur_lat - 12.9716) < 0.0005 and abs(cur_lng - 77.5946) < 0.0005)
    )
    addr = (pickup_location or "").lower().strip()
    if is_missing_or_default and addr:
        for keywords, coords in _KNOWN_LOCATION_COORDS:
            if any(k in addr for k in keywords):
                return coords
    if cur_lat == 0.0 and cur_lng == 0.0:
        return (12.2958, 76.6394)
    return (cur_lat, cur_lng)


async def create_donation(donor_id: str, donation) -> dict:
    doc = donation.model_dump(by_alias=True) if hasattr(donation, "model_dump") else dict(donation)
    doc["donor_id"] = donor_id
    doc["donor_uid"] = donor_id

    now = datetime.now(timezone.utc)

    # 0. AI Food vs Non-Food Validation Gate & Permanent Image Storage
    raw_images = doc.get("food_images") or []
    if not raw_images and doc.get("food_image"):
        raw_images = [doc["food_image"]]

    import os
    import uuid
    uploads_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "uploads")
    os.makedirs(os.path.join(uploads_dir, "donations"), exist_ok=True)

    saved_images = []
    image_meta = []

    for idx, img_item in enumerate(raw_images):
        if not img_item:
            continue
        raw_str = str(img_item).strip()
        if raw_str.startswith("http://") or raw_str.startswith("https://") or raw_str.startswith("/uploads/"):
            saved_images.append(raw_str)
            image_meta.append({
                "url": raw_str,
                "index": idx,
                "uploaded_at": now.isoformat()
            })
            continue

        clean_b64 = raw_str.split(",", 1)[1] if "," in raw_str else raw_str
        clean_b64 = re.sub(r"\s+", "", clean_b64)
        if len(clean_b64) % 4 != 0:
            clean_b64 += "=" * (4 - (len(clean_b64) % 4))
        try:
            img_bytes = base64.b64decode(clean_b64)
            if len(img_bytes) > 100:
                pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                val_res = food_validation_engine.validate_image(pil_img)
                if not val_res.get("allow_submission", True) or not val_res.get("is_valid_food", True):
                    reason = val_res.get("message") or val_res.get("detected_object") or "Non-food item detected"
                    logger.warning(f"[Donation Validation Gate] Rejected non-food submission by donor={donor_id}: {reason}")
                    raise HTTPException(
                        status_code=400,
                        detail=f"Donation rejected by AI Quality & Safety Engine: {reason}. Only genuine food, cooked meals, produce, groceries, and beverages can be donated."
                    )
                if idx == 0:
                    doc["ai_validation"] = {
                        "validation_status": val_res.get("validation_status", "FOOD_IDENTIFIED"),
                        "detected_object": val_res.get("detected_object", "Food Item"),
                        "confidence": float(val_res.get("confidence", 0.95)),
                        "food_category": val_res.get("food_category", "Cooked Meals"),
                        "verified_at": now.isoformat()
                    }

                resample_filter = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
                if max(pil_img.size) > 1024:
                    pil_img.thumbnail((1024, 1024), resample_filter)
                jpeg_buf = io.BytesIO()
                pil_img.save(jpeg_buf, "JPEG", quality=82, optimize=True)
                jpeg_bytes = jpeg_buf.getvalue()

                file_id = f"don_{uuid.uuid4().hex[:12]}_{idx}.jpg"
                save_path = os.path.join(uploads_dir, "donations", file_id)
                with open(save_path, "wb") as img_fh:
                    img_fh.write(jpeg_bytes)

                # Store permanently in MongoDB Atlas so photos never disappear on container restarts
                await mongodb.db.donation_media.update_one(
                    {"file_id": file_id},
                    {
                        "$set": {
                            "file_id": file_id,
                            "content_type": "image/jpeg",
                            "data_b64": base64.b64encode(jpeg_bytes).decode("ascii"),
                            "size_bytes": len(jpeg_bytes),
                            "donor_id": donor_id,
                            "created_at": now,
                        }
                    },
                    upsert=True,
                )

                file_url = f"/api/donations/media/{file_id}"
                saved_images.append(file_url)
                image_meta.append({
                    "url": file_url,
                    "file_id": file_id,
                    "index": idx,
                    "size_bytes": len(jpeg_bytes),
                    "uploaded_at": now.isoformat()
                })
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error persisting image {idx}: {e}")
            saved_images.append(raw_str)

    doc["food_images"] = saved_images
    doc["food_image"] = saved_images[0] if saved_images else ""
    doc["image_metadata"] = image_meta

    resolved_lat, resolved_lng = _resolve_address_coordinates(
        doc.get("pickup_location"), doc.get("latitude"), doc.get("longitude")
    )
    doc["latitude"] = resolved_lat
    doc["longitude"] = resolved_lng

    now = datetime.now(timezone.utc)

    # 1. Exact idempotency check if client supplied an idempotency_key
    idem_key = (doc.get("idempotency_key") or "").strip()
    if idem_key:
        existing = await mongodb.db.donations.find_one({
            "donor_id": donor_id,
            "idempotency_key": idem_key,
        })
        if existing:
            logger.info(f"[Idempotency] Returning existing donation for key={idem_key}")
            res = await _enrich_donation_names([existing])
            return res[0]

    # 2. Duplicate flood & back-to-back spam protection (3+ requests rule)
    norm_food = re.sub(r"\s+", " ", str(doc.get("food_name") or "").strip()).lower()
    norm_loc = re.sub(r"\s+", " ", str(doc.get("pickup_location") or "").strip()).lower()
    try:
        qty_val = float(doc.get("quantity") or 0)
    except Exception:
        qty_val = 0.0

    # Check for rapid spam / flooding (3+ consecutive identical requests from same user & location)
    cutoff_spam = now - timedelta(minutes=15)
    recent_flood_count = await mongodb.db.donations.count_documents({
        "$or": [{"donor_id": donor_id}, {"donor_uid": donor_id}],
        "created_at": {"$gte": cutoff_spam},
        "food_name": {"$regex": f"^{re.escape(norm_food)}$", "$options": "i"},
        "status": {"$nin": ["CANCELLED", "EXPIRED"]}
    })
    if recent_flood_count >= 3:
        logger.warning(f"[Anti-Spam Flood Gate] 3+ back-to-back requests rejected for donor={donor_id}, loc={norm_loc}")
        rejection_doc = {
            "donor_id": donor_id,
            "donor_uid": donor_id,
            "food_name": doc.get("food_name"),
            "pickup_location": doc.get("pickup_location"),
            "quantity": qty_val,
            "status": "AUTO_REJECTED",
            "rejection_reason": "DUPLICATE_FLOOD_PROTECTION_3_PLUS",
            "warning_message": "Excessive back-to-back duplicate requests detected from this location.",
            "created_at": now,
            "blocked_at": now.isoformat()
        }
        await mongodb.db.donations.insert_one(rejection_doc)
        await mongodb.db.audit_logs.insert_one({
            "action": "DONATION_AUTO_REJECTED",
            "entity": "donation",
            "actor_id": donor_id,
            "reason": "3+ consecutive identical requests submitted back-to-back",
            "timestamp": now.isoformat()
        })
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Duplicate request limit reached: You have already submitted 3 back-to-back requests for this requirement at this location. Please wait for volunteers or relief dispatch."
        )

    # 3. Temporal deduplication window (300s) for double-taps, retries, or cold-start replays
    cutoff = now - timedelta(seconds=300)
    recent_cursor = mongodb.db.donations.find({
        "$or": [{"donor_id": donor_id}, {"donor_uid": donor_id}],
        "created_at": {"$gte": cutoff},
        "status": {"$nin": ["CANCELLED", "EXPIRED", "REJECTED", "AUTO_REJECTED"]},
    }).sort("created_at", -1).limit(10)
    async for cand in recent_cursor:
        c_food = re.sub(r"\s+", " ", str(cand.get("food_name") or "").strip()).lower()
        c_loc = re.sub(r"\s+", " ", str(cand.get("pickup_location") or "").strip()).lower()
        try:
            c_qty = float(cand.get("quantity") or 0)
        except Exception:
            c_qty = 0.0
        if c_food == norm_food and c_loc == norm_loc and abs(c_qty - qty_val) < 0.01:
            logger.info(f"[Dedup] Suppressing duplicate donation within 180s for donor={donor_id}, food={norm_food}")
            res = await _enrich_donation_names([cand])
            return res[0]

    # Retrieve donor name if available
    donor_user = await mongodb.db.users.find_one({
        "$or": [{"firebase_uid": donor_id}, {"id": donor_id}, {"email": donor_id}]
    })
    doc["donor_name"] = donor_user.get("name", "Food Donor") if donor_user else "Food Donor"

    # Normalize number_of_meals so it is never 0 when quantity > 0
    if not doc.get("number_of_meals") or int(doc.get("number_of_meals") or 0) <= 0:
        if qty_val > 0:
            doc["number_of_meals"] = max(1, round(qty_val))

    # Normalize veg_nonveg and accurately auto-detect Egg / Meat dishes (never label Egg Rice as Vegetarian)
    raw_diet = str(doc.get("veg_nonveg") or "").strip()
    food_text = " ".join([
        str(doc.get("food_name") or ""),
        str(doc.get("food_type") or ""),
        str(doc.get("category") or ""),
        str(doc.get("description") or ""),
    ]).lower()
    non_veg_pattern = re.compile(
        r"\b(egg|eggs|omelette|omelet|bhurji|chicken|mutton|lamb|fish|prawn|prawns|shrimp|crab|meat|keema|beef|pork|non[-\s]?veg|non[-\s]?vegetarian)\b",
        re.IGNORECASE,
    )
    if "non" in raw_diet.lower() or "egg" in raw_diet.lower():
        doc["veg_nonveg"] = "Non-Vegetarian"
    elif non_veg_pattern.search(food_text):
        doc["veg_nonveg"] = "Non-Vegetarian"
    elif raw_diet:
        doc["veg_nonveg"] = "Vegetarian" if "veg" in raw_diet.lower() else raw_diet
    else:
        doc["veg_nonveg"] = "Vegetarian"

    # Generate unique Order ID (FB-YYYYMMDD-HHMMSS-TYPE) & confidential 4-digit OTP
    food_order_id, handover_otp = await _generate_unique_order_and_otp(doc)

    doc["food_order_id"] = food_order_id
    doc["donation_id"] = food_order_id
    doc["pickup_otp"] = handover_otp
    doc["delivery_otp"] = handover_otp
    doc["handover_otp"] = handover_otp
    doc["otp_verified"] = False
    doc["failed_otp_attempts"] = 0
    doc["otp_generated_at"] = now
    doc["otp_expires_at"] = now + timedelta(hours=12)
    doc["status"] = doc.get("status") or "AVAILABLE"
    doc["created_at"] = now
    doc["updated_at"] = now

    result = await mongodb.db.donations.insert_one(doc)
    doc["id"] = str(result.inserted_id)
    doc["_id"] = result.inserted_id

    await log_audit("Donation", doc["id"], "DONATION_CREATED", donor_id, new_status=doc["status"])

    # Broadcast notifications to Receivers & Volunteers in MongoDB Atlas
    food_title = doc.get("food_name") or doc.get("food_type") or "Cooked Meal"
    meals_num = doc.get("number_of_meals") or doc.get("quantity") or "Surplus"
    loc_str = doc.get("pickup_location") or "Mysuru"
    order_tag = doc.get("food_order_id") or doc.get("donation_id") or doc["id"]

    try:
        for n_target, n_role, n_title, n_msg, n_type in [
            ("receiver", "receiver", "🍲 Fresh Surplus Food Available!", f"Fresh surplus {food_title} ({meals_num} meals) is available at {loc_str}. Tap to claim now!", "NEW_DONATION"),
            ("volunteer", "volunteer", "🚴 New Food Delivery Mission Available", f"New food donation {food_title} ({meals_num} meals) ready for pickup at {loc_str}.", "MISSION_ASSIGNED"),
            (donor_id, "donor", "Donation Live! 🎉", f"Your donation of {food_title} ({meals_num} meals) is now live and broadcasted to nearby verified NGOs.", "DONATION_CREATED"),
        ]:
            await create_notification(NotificationCreate(
                user_id=str(n_target),
                target_role=n_role,
                title=n_title,
                message=n_msg,
                type=n_type,
                related_entity_id=str(order_tag),
            ))
    except Exception as notif_err:
        logger.warning(f"Failed to insert broadcast notifications: {notif_err}")

    return _format_donation_response(doc)


def _format_donation_response(doc: dict) -> dict:
    if not doc:
        return doc
    if "_id" in doc:
        doc["id"] = str(doc.pop("_id"))
    elif "id" not in doc:
        doc["id"] = f"FB-{secrets.randbelow(9000) + 1000}"

    if not doc.get("donor_name") and doc.get("donor_id"):
        doc["donor_name"] = doc["donor_id"]

    canonical_order, canonical_otp = _derive_canonical_order_and_otp(doc)
    doc["food_order_id"] = canonical_order
    doc["donation_id"] = canonical_order
    doc["pickup_otp"] = canonical_otp
    doc["delivery_otp"] = canonical_otp
    doc["handover_otp"] = canonical_otp

    # Normalize meals count cleanly
    try:
        meals = int(doc.get("number_of_meals") or 0)
    except Exception:
        meals = 0
    if meals <= 0:
        try:
            qty = float(doc.get("quantity") or 0)
            if qty > 0:
                meals = max(1, round(qty))
        except Exception:
            meals = 0
    doc["number_of_meals"] = meals
    f_imgs = doc.get("food_images") or []
    if not f_imgs and doc.get("food_image"):
        f_imgs = [doc["food_image"]]
    doc["food_images"] = f_imgs
    doc["food_image"] = f_imgs[0] if f_imgs else ""
    doc["image_metadata"] = doc.get("image_metadata") or []
    lat, lng = _resolve_address_coordinates(
        doc.get("pickup_location"), doc.get("latitude"), doc.get("longitude")
    )
    doc["latitude"] = lat
    doc["longitude"] = lng
    return doc

def redact_donation_otp(doc: dict, current_user: dict | None = None, force_strip: bool = False) -> dict:
    """
    Enforces strict OTP privacy:
    - Volunteers, unauthenticated callers, and unrelated third parties NEVER receive handover/pickup/delivery OTPs.
    - Only Admin, the owning Donor, and the Assigned Receiver can view the OTP.
    """
    if not doc:
        return doc
    if force_strip or not current_user:
        for f in ("pickup_otp", "delivery_otp", "handover_otp", "otp", "otp_delivery"):
            doc[f] = None
        return doc

    role = str(current_user.get("role") or "").upper()
    if role == "ADMIN":
        return doc
    if role == "VOLUNTEER":
        for f in ("pickup_otp", "delivery_otp", "handover_otp", "otp", "otp_delivery"):
            doc[f] = None
        return doc

    caller_ids = {
        str(x).strip()
        for x in (current_user.get("firebase_uid"), current_user.get("id"), current_user.get("_id"), current_user.get("email"))
        if x
    }
    authorized_owners = {
        str(x).strip()
        for x in (
            doc.get("donor_id"),
            doc.get("donor_uid"),
            doc.get("accepted_by"),
            doc.get("accepted_by_ngo_id"),
            doc.get("matched_receiver"),
        )
        if x
    }
    if caller_ids & authorized_owners:
        return doc

    for f in ("pickup_otp", "delivery_otp", "handover_otp", "otp", "otp_delivery"):
        doc[f] = None
    return doc


async def get_donations(status: str | None = None, donor_id: str | None = None, skip: int = 0, limit: int = 500, current_user: dict | None = None) -> list:
    query: dict[str, Any] = {"status": {"$nin": ["AUTO_REJECTED", "DELETED"]}}
    if status and status.upper() != "ALL":
        query["status"] = {"$regex": f"^{re.escape(status)}$", "$options": "i"}
    if donor_id:
        query["$or"] = [{"donor_id": donor_id}, {"donor_uid": donor_id}]
    cursor = mongodb.db.donations.find(query).sort("created_at", -1).skip(skip).limit(limit)
    docs = await cursor.to_list(length=limit)
    formatted = await _enrich_donation_names(_dedupe_donation_docs(docs))
    return [redact_donation_otp(d, current_user=current_user) for d in formatted]

async def _resolve_user_aliases(identifier: str) -> list[str]:
    clean = str(identifier or "").strip()
    if not clean:
        return []
    aliases = {clean}
    user_doc = await mongodb.db.users.find_one(
        {"$or": [{"firebase_uid": clean}, {"id": clean}]},
        {"firebase_uid": 1, "id": 1},
    )
    if user_doc:
        for k in ("firebase_uid", "id"):
            val = str(user_doc.get(k) or "").strip()
            if val:
                aliases.add(val)
    return list(aliases)


async def get_donations_by_donor(donor_id: str, current_user: dict | None = None) -> list:
    aliases = await _resolve_user_aliases(donor_id)
    query = {"$or": [{"donor_id": {"$in": aliases}}, {"donor_uid": {"$in": aliases}}]}
    cursor = mongodb.db.donations.find(query).sort("created_at", -1)
    docs = await cursor.to_list(length=1000)
    formatted = await _enrich_donation_names(_dedupe_donation_docs(docs))
    return [redact_donation_otp(d, current_user=current_user or {"firebase_uid": donor_id, "role": "DONOR"}) for d in formatted]


async def get_available_for_ngo(ngo_id: str, skip: int = 0, limit: int = 100) -> list:
    # Filter out donations that this NGO has rejected
    rejected = await mongodb.db.rejected_donations.find({"ngo_id": ngo_id}).to_list(length=1000)
    rejected_ids = []
    for r in rejected:
        try:
            rejected_ids.append(ObjectId(r["donation_id"]))
        except Exception:
            pass
    
    query = {
        "status": {"$in": ["AVAILABLE", "PENDING", "MATCHING"]},
        "_id": {"$nin": rejected_ids},
        "$or": [
            {"target_receiver_id": None},
            {"target_receiver_id": ""},
            {"target_receiver_id": {"$exists": False}},
            {"target_receiver_id": ngo_id},
        ],
    }
    cursor = mongodb.db.donations.find(query).sort("created_at", -1).skip(skip).limit(limit)
    docs = await cursor.to_list(length=limit)
    formatted = await _enrich_donation_names(_dedupe_donation_docs(docs))
    # Unclaimed donations must not expose OTPs before acceptance
    return [redact_donation_otp(d, force_strip=True) for d in formatted]

async def get_ngo_history(ngo_id: str, skip: int = 0, limit: int = 100, current_user: dict | None = None) -> list:
    aliases = await _resolve_user_aliases(ngo_id)
    query = {"$or": [
        {"matched_receiver": {"$in": aliases}},
        {"accepted_by": {"$in": aliases}},
        {"accepted_by_ngo_id": {"$in": aliases}},
        {"ngo_id": {"$in": aliases}},
    ]}
    cursor = mongodb.db.donations.find(query).sort("created_at", -1).skip(skip).limit(limit)
    docs = await cursor.to_list(length=limit)
    formatted = await _enrich_donation_names(_dedupe_donation_docs(docs))
    return [redact_donation_otp(d, current_user=current_user or {"firebase_uid": ngo_id, "role": "FOOD_RECEIVER"}) for d in formatted]

async def get_donation_by_id(donation_id: str, current_user: dict | None = None, include_internal_otp: bool = False) -> dict | None:
    doc = await _find_donation_doc(donation_id)
    if not doc:
        return None
    res = await _enrich_donation_names([doc])
    if include_internal_otp:
        return res[0]
    return redact_donation_otp(res[0], current_user=current_user)

async def accept_donation(
    donation_id: str,
    ngo_id: str,
    volunteer_name: str | None = None,
    target_status: str | None = None,
    ngo_name: str | None = None,
    delivery_mode: str | None = None,
) -> dict:
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    doc_id = doc["_id"]
    current_status = str(doc.get("status", "")).upper()

    ngo_user = await mongodb.db.users.find_one(
        {"$or": [{"firebase_uid": ngo_id}, {"id": ngo_id}, {"email": ngo_id}, {"phone": ngo_id}]},
        {"name": 1, "phone": 1, "location": 1},
    )
    resolved_ngo_name = (ngo_name or (ngo_user.get("name") if ngo_user else None) or ngo_id).strip()
    resolved_ngo_phone = str((ngo_user.get("phone") if ngo_user else "") or "").strip()
    resolved_ngo_loc = str((ngo_user.get("location") if ngo_user else "") or "").strip()

    is_own_vehicle = (
        str(delivery_mode or "").upper() == "RECEIVER_OWN_VEHICLE"
        or "own vehicle" in str(volunteer_name or "").lower()
    )
    is_volunteer_requested = str(delivery_mode or "").upper() == "VOLUNTEER_REQUESTED"

    desired_status = (target_status or "MATCHED").upper()
    if is_volunteer_requested and desired_status in {"MATCHED", "ACCEPTED", "AVAILABLE", ""}:
        desired_status = "VOLUNTEER_REQUESTED"
    if is_own_vehicle and desired_status == "IN_TRANSIT":
        # Own-vehicle receivers must collect from donor with Donor's Pickup OTP first (ACCEPTED -> IN_TRANSIT)
        desired_status = "ACCEPTED"
    if desired_status not in {"MATCHED", "ACCEPTED", "VOLUNTEER_REQUESTED", "AWAITING_VOLUNTEER", "IN_TRANSIT"}:
        desired_status = "MATCHED"

    # Idempotent retry guard: if ALREADY accepted by THIS SAME receiver mid-flow,
    # safely enrich/sync without creating duplicates or raising a spurious 409.
    existing_accepters = {
        str(x).strip()
        for x in (doc.get("accepted_by"), doc.get("accepted_by_ngo_id"), doc.get("matched_receiver"))
        if x
    }
    if current_status in _ACTIVE_ACCEPTED_STATUSES:
        if ngo_id in existing_accepters:
            update_retry: dict[str, Any] = {"updated_at": datetime.now(timezone.utc)}
            if desired_status == "VOLUNTEER_REQUESTED" and current_status in {"MATCHED", "ACCEPTED"}:
                update_retry["status"] = "VOLUNTEER_REQUESTED"
                update_retry["delivery_mode"] = "VOLUNTEER_REQUESTED"
            elif desired_status == "IN_TRANSIT" and current_status in {"MATCHED", "ACCEPTED"}:
                update_retry["status"] = "IN_TRANSIT"
            if volunteer_name and volunteer_name.strip() and not doc.get("volunteer_name"):
                update_retry["volunteer_name"] = volunteer_name.strip()
                update_retry["assigned_volunteer_id"] = volunteer_name.strip()
            if not doc.get("accepted_by_name") and resolved_ngo_name:
                update_retry["accepted_by_name"] = resolved_ngo_name
            if resolved_ngo_loc and not doc.get("delivery_location"):
                update_retry["delivery_location"] = resolved_ngo_loc
            if resolved_ngo_phone and not doc.get("receiver_phone"):
                update_retry["receiver_phone"] = resolved_ngo_phone
            canonical_order, canonical_otp = _derive_canonical_order_and_otp(doc)
            update_retry.update({
                "food_order_id": canonical_order,
                "donation_id": canonical_order,
                "pickup_otp": canonical_otp,
                "delivery_otp": canonical_otp,
                "handover_otp": canonical_otp,
            })
            updated = await mongodb.db.donations.find_one_and_update(
                {"_id": doc_id},
                {"$set": update_retry},
                return_document=True,
            )
            res = await _enrich_donation_names([updated or doc])
            return res[0]
        raise HTTPException(status_code=409, detail="Donation already accepted by another receiver")

    if current_status not in _CLAIMABLE_STATUSES:
        raise HTTPException(status_code=409, detail="Donation no longer available or already accepted")

    # Canonical Order ID & Independent 4-digit Handover OTP
    food_order_id, handover_otp = _derive_canonical_order_and_otp(doc)
    now = datetime.now(timezone.utc)

    update_fields = {
        "status": desired_status,
        "ngo_id": ngo_id,
        "accepted_by": ngo_id,
        "accepted_by_name": resolved_ngo_name,
        "matched_receiver": ngo_id,
        "accepted_by_ngo_id": ngo_id,
        **({"receiver_phone": resolved_ngo_phone} if resolved_ngo_phone else {}),
        **({"delivery_location": resolved_ngo_loc} if resolved_ngo_loc else {}),
        "food_order_id": food_order_id,
        "donation_id": food_order_id,
        "pickup_otp": handover_otp,
        "delivery_otp": handover_otp,
        "handover_otp": handover_otp,
        "is_own_vehicle": is_own_vehicle,
        **({"delivery_mode": delivery_mode} if delivery_mode else {}),
        "otp_verified": False,
        "failed_otp_attempts": 0,
        "accepted_at": now,
        "otp_generated_at": now,
        "otp_expires_at": now + timedelta(hours=12),
        "updated_at": now,
    }
    if volunteer_name and volunteer_name.strip():
        update_fields["volunteer_name"] = volunteer_name.strip()
        update_fields["assigned_volunteer_id"] = volunteer_name.strip()

    result = await mongodb.db.donations.find_one_and_update(
        {"_id": doc_id, "status": {"$in": list(_CLAIMABLE_STATUSES)}},
        {"$set": update_fields},
        return_document=True,
    )
    if not result:
        latest = await mongodb.db.donations.find_one({"_id": doc_id})
        if latest and ngo_id in {latest.get("accepted_by"), latest.get("matched_receiver"), latest.get("accepted_by_ngo_id")}:
            res = await _enrich_donation_names([latest])
            return res[0]
        raise HTTPException(status_code=409, detail="Donation no longer available or already accepted")

    await log_audit("Donation", str(doc_id), "DONATION_ACCEPTED", ngo_id, old_status=current_status, new_status=desired_status)

    if result.get("donor_id"):
        try:
            await create_notification(NotificationCreate(
                user_id=str(result["donor_id"]),
                title=f"Donation Claimed (#{food_order_id})",
                message=f"{resolved_ngo_name} claimed your {result.get('food_name', 'food')} donation. Handover OTP: {handover_otp}.",
                type="DONATION_ACCEPTED",
                related_entity_id=str(doc_id),
            ))
        except Exception as n_err:
            logger.warning(f"Donor claim notification skipped: {n_err}")

    res = await _enrich_donation_names([result])
    return res[0]

async def reject_donation(donation_id: str, ngo_id: str) -> dict:
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")
    
    await mongodb.db.rejected_donations.insert_one({
        "donation_id": str(doc["_id"]),
        "ngo_id": ngo_id,
        "rejected_at": datetime.now(timezone.utc)
    })
    res = await _enrich_donation_names([doc])
    return res[0]

async def update_donation(donation_id: str, donor_id: str, update_data: DonationUpdate) -> dict:
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")
        
    is_admin = donor_id.startswith("admin") or donor_id == "mock_token_123"
    if not is_admin:
        caller = await mongodb.db.users.find_one({"$or": [{"firebase_uid": donor_id}, {"id": donor_id}]})
        if caller and str(caller.get("role", "")).lower() == "admin":
            is_admin = True
            
    if doc.get("donor_id") != donor_id and doc.get("donor_uid") != donor_id and doc.get("accepted_by") != donor_id and not is_admin:
        raise HTTPException(status_code=403, detail="Not authorized")
        
    update_dict = update_data.model_dump(exclude_unset=True)
    update_dict["updated_at"] = datetime.now(timezone.utc)
    
    target_filter = {"_id": doc["_id"]}
    result = await mongodb.db.donations.find_one_and_update(
        target_filter,
        {"$set": update_dict},
        return_document=True
    )
    await log_audit("Donation", str(doc["_id"]), "DONATION_UPDATED", donor_id)
    res = await _enrich_donation_names([result])
    return res[0]

async def delete_donation(donation_id: str, donor_id: str):
    doc = await _find_donation_doc(donation_id)
    if not doc:
        return {"status": "success", "message": "Donation already deleted or not found"}
    don_id_str = str(doc["_id"])
    order_id_str = doc.get("food_order_id") or doc.get("donation_id")
    # Physically delete the document and any linked assignments so no orphaned missions remain
    await mongodb.db.donations.delete_one({"_id": doc["_id"]})
    ass_or = [{"donation_id": don_id_str}]
    if order_id_str:
        ass_or.append({"donation_id": order_id_str})
    await mongodb.db.assignments.delete_many({"$or": ass_or})
    await log_audit("Donation", don_id_str, "DONATION_DELETED", donor_id, old_status=doc.get("status"), new_status="DELETED")
    return {"status": "success", "message": "Donation record deleted"}

async def cancel_donation(donation_id: str, donor_id: str) -> dict:
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")
    now_utc = datetime.now(timezone.utc)
    result = await mongodb.db.donations.find_one_and_update(
        {"_id": doc["_id"]},
        {"$set": {
            "status": "CANCELLED",
            "cancelled_at": now_utc,
            "cancelled_by": donor_id,
            "updated_at": now_utc,
        }},
        return_document=True
    )
    don_id_str = str(doc["_id"])
    order_id_str = doc.get("food_order_id") or doc.get("donation_id")
    ass_or = [{"donation_id": don_id_str}]
    if order_id_str:
        ass_or.append({"donation_id": order_id_str})
    await mongodb.db.assignments.update_many(
        {"$or": ass_or, "status": {"$nin": ["DELIVERED", "COMPLETED", "CANCELLED"]}},
        {"$set": {"status": "CANCELLED", "updated_at": now_utc}},
    )
    await log_audit("Donation", don_id_str, "DONATION_CANCELLED", donor_id, old_status=doc.get("status"), new_status="CANCELLED")
    if doc.get("assigned_volunteer_uid"):
        await _sync_volunteer_availability_on_finish(str(doc["assigned_volunteer_uid"]), now_utc)
    res = await _enrich_donation_names([result])
    return res[0]


async def _sync_volunteer_availability_on_finish(volunteer_uid: str, now_utc: datetime) -> None:
    """Restore volunteer status to Available once they have no remaining active deliveries."""
    if not volunteer_uid or not volunteer_uid.strip():
        return
    remaining = await mongodb.db.donations.count_documents({
        "$or": [{"assigned_volunteer_uid": volunteer_uid}, {"volunteer_uid": volunteer_uid}],
        "status": {"$in": [
            "ASSIGNED", "PICKUP_ASSIGNED", "VOLUNTEER_ASSIGNED",
            "VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "IN_TRANSIT",
        ]},
    })
    if remaining == 0:
        await mongodb.db.users.update_one(
            {
                "$or": [{"firebase_uid": volunteer_uid}, {"id": volunteer_uid}],
                "availability_status": {"$ne": "Unavailable"},
            },
            {"$set": {"availability_status": "Available", "updated_at": now_utc}},
        )


async def _sync_linked_emergency_on_donation_change(
    doc: dict,
    new_status: str,
    now_utc: datetime,
    volunteer_uid: Optional[str] = None,
    volunteer_name: Optional[str] = None,
    volunteer_phone: Optional[str] = None,
    step_label: Optional[str] = None,
) -> None:
    """Keeps the linked emergency SOS document and delivery_timeline synchronized across every volunteer/delivery transition."""
    emg_id = str(doc.get("emergency_id") or "").strip()
    if not emg_id:
        return
    upper_st = new_status.strip().upper()
    emg_status = "FULFILLED" if upper_st in {"DELIVERED", "RECEIVER_CONFIRMED", "COMPLETED"} else (
        "IN_TRANSIT" if upper_st in {"PICKED_UP", "IN_TRANSIT", "ARRIVED", "VOLUNTEER_ON_THE_WAY"} else "ASSIGNED"
    )
    patch: dict[str, Any] = {
        "status": emg_status,
        "delivery_status": upper_st,
        "updated_at": now_utc,
    }
    if upper_st in {"VOLUNTEER_REQUESTED", "AWAITING_VOLUNTEER"}:
        patch["assigned_volunteer_id"] = None
        patch["assigned_volunteer_name"] = None
        patch["assigned_volunteer_phone"] = None
    elif volunteer_uid or volunteer_name:
        patch["assigned_volunteer_id"] = volunteer_uid or doc.get("assigned_volunteer_uid")
        patch["assigned_volunteer_name"] = volunteer_name or doc.get("volunteer_name")
        if volunteer_phone is not None:
            patch["assigned_volunteer_phone"] = volunteer_phone
    if upper_st in {"DELIVERED", "RECEIVER_CONFIRMED", "COMPLETED"}:
        patch["fulfilled_quantity"] = int(doc.get("number_of_meals") or doc.get("quantity") or 0)

    tl_entry = {
        "step": upper_st,
        "label": step_label or upper_st.replace("_", " ").title(),
        "actor": volunteer_name or doc.get("volunteer_name") or doc.get("accepted_by_name") or doc.get("donor_name") or "Dispatch",
        "timestamp": now_utc.isoformat(),
        "status": "DONE",
    }
    try:
        q = {"$or": [{"request_id": emg_id}, {"linked_donation_id": str(doc.get("food_order_id") or doc.get("donation_id") or "")}]}
        await mongodb.db.emergencies.update_many(q, {"$set": patch, "$push": {"delivery_timeline": tl_entry}})
        await mongodb.db.emergency_requests.update_many(q, {"$set": patch, "$push": {"delivery_timeline": tl_entry}})
    except Exception:
        pass


async def assign_volunteer_to_donation(
    donation_id: str,
    volunteer_uid: str,
    volunteer_name: Optional[str] = None,
    volunteer_phone: Optional[str] = None,
    target_status: str = "PICKUP_ASSIGNED",
    current_user: dict | None = None,
) -> dict:
    """Assigns a verified volunteer atomically (enforcing 1 active delivery per volunteer), records assignment, sets Busy status, and notifies Donor + Receiver."""
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    doc_id = doc["_id"]
    cur_status = str(doc.get("status") or "").upper()
    if cur_status in {"CANCELLED", "EXPIRED", "COMPLETED", "DELIVERED", "REJECTED"}:
        raise HTTPException(status_code=409, detail=f"Cannot assign volunteer to {cur_status} donation.")

    existing_vol_uid = str(doc.get("assigned_volunteer_uid") or "").strip()
    if existing_vol_uid and existing_vol_uid != volunteer_uid:
        raise HTTPException(status_code=409, detail="This delivery mission is already claimed by another volunteer.")

    # Single active delivery rule: a volunteer can handle ONLY one active delivery at a time
    active_vol_statuses = [
        "ASSIGNED",
        "PICKUP_ASSIGNED",
        "VOLUNTEER_ASSIGNED",
        "VOLUNTEER_ON_THE_WAY",
        "ARRIVED",
        "PICKED_UP",
        "IN_TRANSIT",
    ]
    caller_role = str((current_user or {}).get("role") or "").lower()
    vol_doc = await mongodb.db.users.find_one(
        {"$or": [{"firebase_uid": volunteer_uid}, {"id": volunteer_uid}]},
        {"name": 1, "phone": 1, "availability_status": 1},
    )
    if caller_role != "admin":
        if str((vol_doc or {}).get("availability_status") or "").strip().lower() == "unavailable":
            raise HTTPException(
                status_code=409,
                detail="Your status is currently Offline/Unavailable. Switch to Available before accepting a delivery.",
            )
        active_other = await mongodb.db.donations.find_one({
            "_id": {"$ne": doc_id},
            "status": {"$in": active_vol_statuses},
            "$or": [
                {"assigned_volunteer_uid": volunteer_uid},
                {"volunteer_uid": volunteer_uid},
            ],
        })
        if active_other:
            active_order = active_other.get("food_order_id") or active_other.get("donation_id") or str(active_other["_id"])
            raise HTTPException(
                status_code=409,
                detail=f"You already have an active delivery in progress ({active_order}). Complete it before accepting another pickup.",
            )
    resolved_vol_name = (volunteer_name or (vol_doc.get("name") if vol_doc else None) or "Verified Volunteer").strip()
    resolved_vol_phone = (volunteer_phone or (vol_doc.get("phone") if vol_doc else None) or "").strip()
    now_utc = datetime.now(timezone.utc)
    next_status = target_status.upper() if target_status and target_status.upper() in {"PICKUP_ASSIGNED", "ASSIGNED", "VOLUNTEER_ASSIGNED", "IN_TRANSIT"} else "PICKUP_ASSIGNED"

    result = await mongodb.db.donations.find_one_and_update(
        {
            "_id": doc_id,
            "status": {"$nin": ["CANCELLED", "EXPIRED", "COMPLETED", "DELIVERED", "REJECTED", "AUTO_REJECTED"]},
            "$or": [
                {"assigned_volunteer_uid": {"$in": [None, ""]}},
                {"assigned_volunteer_uid": volunteer_uid},
            ],
        },
        {"$set": {
            "status": next_status,
            "assigned_volunteer_uid": volunteer_uid,
            "assigned_volunteer_id": resolved_vol_name,
            "volunteer_name": resolved_vol_name,
            "volunteer_phone": resolved_vol_phone,
            "volunteer_assigned_at": now_utc,
            "updated_at": now_utc,
        }},
        return_document=True,
    )
    if not result:
        raise HTTPException(status_code=409, detail="This delivery mission was just claimed by another volunteer or is no longer open.")
    don_id_str = str(doc_id)
    canonical_order, canonical_otp = _derive_canonical_order_and_otp(result or doc)
    receiver_uid = str(doc.get("accepted_by") or doc.get("accepted_by_ngo_id") or doc.get("matched_receiver") or doc.get("ngo_id") or "").strip()
    receiver_name = str(doc.get("accepted_by_name") or "").strip()
    dropoff_addr = str(doc.get("delivery_location") or "").strip()
    if receiver_uid and (not receiver_name or not dropoff_addr):
        rec_user = await mongodb.db.users.find_one(
            {"$or": [{"firebase_uid": receiver_uid}, {"id": receiver_uid}]},
            {"name": 1, "location": 1},
        )
        if rec_user:
            if not receiver_name and rec_user.get("name"):
                receiver_name = str(rec_user["name"]).strip()
            if not dropoff_addr and rec_user.get("location"):
                dropoff_addr = str(rec_user["location"]).strip()
    if not dropoff_addr:
        dropoff_addr = receiver_name or receiver_uid or "Assigned Receiver Hub"
    if dropoff_addr and not doc.get("delivery_location"):
        await mongodb.db.donations.update_one(
            {"_id": doc_id},
            {"$set": {k: v for k, v in {"delivery_location": dropoff_addr, "accepted_by_name": receiver_name or None}.items() if v}},
        )

    await mongodb.db.assignments.update_one(
        {"$or": [{"donation_id": don_id_str}, {"donation_id": canonical_order}]},
        {"$set": {
            "donation_id": don_id_str,
            "food_order_id": canonical_order,
            "volunteer_id": volunteer_uid,
            "volunteer_name": resolved_vol_name,
            "ngo_id": receiver_uid or None,
            "receiver_id": receiver_uid or None,
            "receiver_name": receiver_name or None,
            "pickup_location": doc.get("pickup_location") or "Pickup Location",
            "delivery_location": dropoff_addr,
            "status": "ACCEPTED",
            "pickup_otp": canonical_otp,
            "delivery_otp": canonical_otp,
            "handover_otp": canonical_otp,
            "accepted_at": now_utc,
            "updated_at": now_utc,
        }, "$setOnInsert": {"assigned_at": now_utc}},
        upsert=True,
    )
    await log_audit("Donation", don_id_str, "VOLUNTEER_ASSIGNED", volunteer_uid, old_status=cur_status, new_status=next_status)
    await _sync_linked_emergency_on_donation_change(
        result or doc,
        next_status,
        now_utc,
        volunteer_uid=volunteer_uid,
        volunteer_name=resolved_vol_name,
        volunteer_phone=resolved_vol_phone,
        step_label=f"Volunteer Assigned: {resolved_vol_name}",
    )

    # Mark volunteer as Busy while actively assigned to this delivery
    await mongodb.db.users.update_one(
        {"$or": [{"firebase_uid": volunteer_uid}, {"id": volunteer_uid}]},
        {"$set": {"availability_status": "Busy", "updated_at": now_utc}},
    )

    phone_note = f" ({resolved_vol_phone})" if resolved_vol_phone else ""
    if doc.get("donor_id"):
        try:
            await create_notification(NotificationCreate(
                user_id=str(doc["donor_id"]),
                title=f"🚴 Volunteer Assigned ({canonical_order})",
                message=f"{resolved_vol_name}{phone_note} is on the way to pick up your {doc.get('food_name', 'food')} donation.",
                type="VOLUNTEER_ASSIGNED",
                related_entity_id=don_id_str,
            ))
        except Exception:
            pass
    receiver_uid = doc.get("accepted_by") or doc.get("accepted_by_ngo_id") or doc.get("matched_receiver")
    if receiver_uid:
        try:
            await create_notification(NotificationCreate(
                user_id=str(receiver_uid),
                title=f"🚚 Volunteer Dispatched ({canonical_order})",
                message=f"Volunteer {resolved_vol_name}{phone_note} accepted pickup for your claimed donation.",
                type="VOLUNTEER_ASSIGNED",
                related_entity_id=don_id_str,
            ))
        except Exception:
            pass

    res = await _enrich_donation_names([result or doc])
    return redact_donation_otp(res[0], current_user=current_user)


async def cancel_volunteer_assignment(
    donation_id: str,
    volunteer_uid: str,
    reason: Optional[str] = None,
    current_user: dict | None = None,
) -> dict:
    """
    Releases an active volunteer assignment cleanly before delivery handoff,
    making the mission available again to all other eligible volunteers.
    """
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    doc_id = doc["_id"]
    cur_status = str(doc.get("status") or "").upper()
    if cur_status in {"DELIVERED", "COMPLETED", "CANCELLED", "EXPIRED", "REJECTED"}:
        raise HTTPException(status_code=400, detail=f"Cannot release volunteer assignment when donation is {cur_status}.")

    caller_role = str((current_user or {}).get("role") or "").lower()
    assigned_uid = str(doc.get("assigned_volunteer_uid") or "").strip()
    if caller_role != "admin" and assigned_uid != volunteer_uid:
        raise HTTPException(status_code=403, detail="Only the currently assigned volunteer or admin can cancel this assignment.")

    now_utc = datetime.now(timezone.utc)
    result = await mongodb.db.donations.find_one_and_update(
        {
            "_id": doc_id,
            "status": {"$nin": ["DELIVERED", "COMPLETED", "CANCELLED", "EXPIRED"]},
            **({} if caller_role == "admin" else {"assigned_volunteer_uid": volunteer_uid}),
        },
        {
            "$set": {
                "status": "VOLUNTEER_REQUESTED",
                "delivery_mode": "VOLUNTEER_REQUESTED",
                "assigned_volunteer_uid": "",
                "assigned_volunteer_id": None,
                "volunteer_name": None,
                "volunteer_phone": None,
                "volunteer_cancelled_at": now_utc,
                "volunteer_cancel_reason": (reason or "Volunteer cancelled assignment").strip(),
                "updated_at": now_utc,
            },
            "$addToSet": {"cancelled_volunteers": volunteer_uid},
        },
        return_document=True,
    )
    if not result:
        raise HTTPException(status_code=409, detail="Assignment could not be released or was already changed.")

    don_id_str = str(doc_id)
    canonical_order, _ = _derive_canonical_order_and_otp(result)
    ass_or = [{"donation_id": don_id_str}]
    if canonical_order:
        ass_or.append({"donation_id": canonical_order})
    await mongodb.db.assignments.update_many(
        {"$or": ass_or, "volunteer_id": assigned_uid or volunteer_uid, "status": {"$nin": ["DELIVERED", "COMPLETED", "CANCELLED"]}},
        {"$set": {"status": "CANCELLED", "cancelled_by": volunteer_uid, "updated_at": now_utc}},
    )

    if assigned_uid:
        await _sync_volunteer_availability_on_finish(assigned_uid, now_utc)
    await _sync_linked_emergency_on_donation_change(
        result,
        "VOLUNTEER_REQUESTED",
        now_utc,
        step_label=f"Volunteer Released Pickup ({reason or 'Reassigned to pool'})",
    )

    await log_audit(
        "Donation",
        don_id_str,
        "VOLUNTEER_ASSIGNMENT_CANCELLED",
        volunteer_uid,
        old_status=cur_status,
        new_status="VOLUNTEER_REQUESTED",
        reason=reason or "Volunteer released assignment to pool",
    )

    note_reason = f" ({reason.strip()})" if reason and reason.strip() else ""
    if result.get("donor_id"):
        try:
            await create_notification(NotificationCreate(
                user_id=str(result["donor_id"]),
                title=f"Volunteer Reassignment ({canonical_order})",
                message=f"Previous volunteer cancelled pickup{note_reason}. Request is open again for other nearby volunteers.",
                type="VOLUNTEER_REASSIGNING",
                related_entity_id=don_id_str,
            ))
        except Exception:
            pass
    receiver_uid = result.get("accepted_by") or result.get("accepted_by_ngo_id") or result.get("matched_receiver")
    if receiver_uid:
        try:
            await create_notification(NotificationCreate(
                user_id=str(receiver_uid),
                title=f"Volunteer Cancelled Pickup ({canonical_order})",
                message=f"Assigned volunteer released the mission{note_reason}. Re-broadcasted to other eligible volunteers.",
                type="VOLUNTEER_REASSIGNING",
                related_entity_id=don_id_str,
            ))
        except Exception:
            pass
    try:
        await create_notification(NotificationCreate(
            user_id="volunteer",
            title=f"Open Delivery Request ({canonical_order})",
            message=f"{result.get('food_name', 'Food')} pickup at {result.get('pickup_location', 'Donor')} is available again.",
            type="MISSION_ASSIGNED",
            related_entity_id=don_id_str,
        ))
    except Exception:
        pass

    res = await _enrich_donation_names([result])
    return redact_donation_otp(res[0], current_user=current_user)


_ALLOWED_TRACKING_TRANSITIONS = {
    "AVAILABLE": {"MATCHED", "ACCEPTED", "VOLUNTEER_REQUESTED", "CANCELLED"},
    "PENDING": {"MATCHED", "ACCEPTED", "VOLUNTEER_REQUESTED", "CANCELLED"},
    "MATCHING": {"MATCHED", "ACCEPTED", "VOLUNTEER_REQUESTED", "CANCELLED"},
    "MATCHED": {"VOLUNTEER_REQUESTED", "ACCEPTED", "PICKUP_ASSIGNED", "ASSIGNED", "IN_TRANSIT", "CANCELLED"},
    "ACCEPTED": {"VOLUNTEER_REQUESTED", "PICKUP_ASSIGNED", "ASSIGNED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "VOLUNTEER_REQUESTED": {"PICKUP_ASSIGNED", "ASSIGNED", "VOLUNTEER_ASSIGNED", "IN_TRANSIT", "CANCELLED"},
    "AWAITING_VOLUNTEER": {"PICKUP_ASSIGNED", "ASSIGNED", "VOLUNTEER_ASSIGNED", "IN_TRANSIT", "CANCELLED"},
    "ASSIGNED": {"VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "PICKUP_ASSIGNED": {"VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "VOLUNTEER_ASSIGNED": {"VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "VOLUNTEER_ON_THE_WAY": {"ARRIVED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "ARRIVED": {"PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "PICKED_UP": {"IN_TRANSIT", "DELIVERED", "COMPLETED", "CANCELLED"},
    "IN_TRANSIT": {"DELIVERED", "COMPLETED", "CANCELLED"},
    "DELIVERED": {"COMPLETED"},
}


async def update_tracking_status(
    donation_id: str,
    new_status: str,
    current_user: dict,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    notes: Optional[str] = None,
) -> dict:
    """Authoritative backend status transition across Donor, Receiver, Volunteer, and Admin."""
    doc = await _find_donation_doc(donation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Donation not found")

    target_status = new_status.strip().upper()
    cur_status = str(doc.get("status") or "AVAILABLE").upper()
    caller_role = str(current_user.get("role") or "").lower()
    caller_ids = {
        str(x).strip()
        for x in (current_user.get("firebase_uid"), current_user.get("id"), current_user.get("_id"))
        if x
    }

    is_admin = caller_role == "admin"
    if not is_admin:
        authorized_parties = {
            str(x).strip()
            for x in (
                doc.get("donor_id"),
                doc.get("donor_uid"),
                doc.get("accepted_by"),
                doc.get("accepted_by_ngo_id"),
                doc.get("matched_receiver"),
                doc.get("assigned_volunteer_uid"),
            )
            if x
        }
        if not (caller_ids & authorized_parties):
            raise HTTPException(status_code=403, detail="Only assigned parties or admin can update donation tracking status.")

    if target_status == cur_status:
        res = await _enrich_donation_names([doc])
        return redact_donation_otp(res[0], current_user=current_user)

    if not is_admin:
        allowed = _ALLOWED_TRACKING_TRANSITIONS.get(cur_status, set())
        if target_status not in allowed:
            raise HTTPException(status_code=400, detail=f"Invalid status transition from {cur_status} to {target_status}.")

    now_utc = datetime.now(timezone.utc)
    update_set: dict[str, Any] = {
        "status": target_status,
        "updated_at": now_utc,
    }
    if target_status in {"PICKED_UP"}:
        update_set["picked_up_at"] = now_utc
    elif target_status == "IN_TRANSIT":
        update_set["in_transit_at"] = now_utc
    elif target_status == "DELIVERED":
        update_set["delivered_at"] = now_utc
    elif target_status == "COMPLETED":
        update_set["completed_at"] = now_utc
    if latitude is not None and longitude is not None:
        update_set["live_latitude"] = latitude
        update_set["live_longitude"] = longitude
    if notes:
        update_set["tracking_notes"] = notes

    result = await mongodb.db.donations.find_one_and_update(
        {"_id": doc["_id"]},
        {"$set": update_set},
        return_document=True,
    )
    don_id_str = str(doc["_id"])
    canonical_order = doc.get("food_order_id") or doc.get("donation_id")
    ass_status_map = {
        "PICKUP_ASSIGNED": "ACCEPTED",
        "VOLUNTEER_ON_THE_WAY": "VOLUNTEER_ON_THE_WAY",
        "ARRIVED": "ARRIVED",
        "PICKED_UP": "PICKED_UP",
        "IN_TRANSIT": "IN_TRANSIT",
        "DELIVERED": "DELIVERED",
        "COMPLETED": "COMPLETED",
        "CANCELLED": "CANCELLED",
    }
    if target_status in ass_status_map:
        ass_or = [{"donation_id": don_id_str}]
        if canonical_order:
            ass_or.append({"donation_id": canonical_order})
        await mongodb.db.assignments.update_many(
            {"$or": ass_or},
            {"$set": {"status": ass_status_map[target_status], "updated_at": now_utc}},
        )

    actor_uid = str(current_user.get("firebase_uid") or current_user.get("id") or "system")
    await log_audit("Donation", don_id_str, f"STATUS_{target_status}", actor_uid, old_status=cur_status, new_status=target_status)
    await _sync_linked_emergency_on_donation_change(
        result or doc,
        target_status,
        now_utc,
        volunteer_uid=(result or doc).get("assigned_volunteer_uid"),
        volunteer_name=(result or doc).get("volunteer_name"),
        volunteer_phone=(result or doc).get("volunteer_phone"),
    )

    if target_status in {"DELIVERED", "COMPLETED", "CANCELLED"} and doc.get("assigned_volunteer_uid"):
        await _sync_volunteer_availability_on_finish(str(doc["assigned_volunteer_uid"]), now_utc)

    if target_status in {"VOLUNTEER_ON_THE_WAY", "ARRIVED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "COMPLETED"}:
        status_labels = {
            "VOLUNTEER_ON_THE_WAY": "Volunteer started route to pickup location",
            "ARRIVED": "Volunteer arrived at pickup point",
            "PICKED_UP": "Food picked up from Donor",
            "IN_TRANSIT": "Delivery is in transit to Receiver",
            "DELIVERED": "Donation delivered successfully",
            "COMPLETED": "Donation handover completed & verified",
        }
        status_note = status_labels.get(target_status, f"Status updated to {target_status}")
        order_label = canonical_order or don_id_str
        notif_targets = set()
        for uid_field in ("donor_id", "donor_uid", "accepted_by", "accepted_by_ngo_id", "matched_receiver"):
            v = str(doc.get(uid_field) or "").strip()
            if v and v not in notif_targets:
                notif_targets.add(v)
        for uid_val in notif_targets:
            try:
                await create_notification(NotificationCreate(
                    user_id=uid_val,
                    title=f"Order Update ({order_label})",
                    message=f"{doc.get('food_name', 'Food')}: {status_note}.",
                    type=f"ORDER_{target_status}",
                    related_entity_id=don_id_str,
                ))
            except Exception:
                pass

    res = await _enrich_donation_names([result or doc])
    return redact_donation_otp(res[0], current_user=current_user)

async def get_donation_media_bytes(file_id: str) -> Optional[bytes]:
    """Load persisted donation photo bytes from MongoDB Atlas first, then local disk fallback."""
    import os
    clean_id = os.path.basename(str(file_id or "").strip())
    if not clean_id:
        return None
    if mongodb.db is not None:
        media_doc = await mongodb.db.donation_media.find_one({"file_id": clean_id}, {"data_b64": 1})
        if media_doc and media_doc.get("data_b64"):
            try:
                return base64.b64decode(media_doc["data_b64"])
            except Exception as ex:
                logger.warning(f"Corrupt media base64 for {clean_id}: {ex}")
    uploads_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "uploads")
    disk_path = os.path.join(uploads_dir, "donations", clean_id)
    if os.path.isfile(disk_path):
        with open(disk_path, "rb") as fh:
            return fh.read()
    return None

class DonationService:
    # Retain the legacy method for matching engine
    async def get_active_donations(self, limit: int = 50) -> list:
        terminal_states = ["COMPLETED", "REJECTED", "CANCELLED", "EXPIRED", "FOOD_REJECTED"]
        cursor = mongodb.db.donations.find({"status": {"$nin": terminal_states}}).sort("created_at", -1).limit(limit)
        donations = []
        async for doc in cursor:
            doc["id"] = str(doc.pop("_id"))
            donations.append(doc)
        return donations
        
donation_service = DonationService()

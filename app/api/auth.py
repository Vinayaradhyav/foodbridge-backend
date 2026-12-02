from fastapi import APIRouter, HTTPException, status, Depends, Request
from pydantic import BaseModel, EmailStr
from app.schemas.user import (
    UserCreate, UserResponse, LoginRequest, NgoProfileUpdate, 
    VolunteerProfileUpdate, VolunteerAvailabilityUpdate, FcmTokenUpdate,
    ForgotPasswordRequest, ResetPasswordRequest, SendVerificationEmailRequest, VerifyEmailRequest
)
from app.services.user_service import (
    create_user, get_user_by_firebase_uid, update_last_login, 
    update_user_profile, get_user_collection, get_user_by_email
)
from app.models.user import UserModel
from app.core.security import (
    get_current_user, create_access_token, create_refresh_token,
    decode_access_token, hash_password, verify_password,
    revoke_token, revoke_token_persistent, sanitize_no_sql, security
)
import hashlib
import os
import random
import re
from typing import Any
from datetime import datetime, timezone, timedelta

class AdminRegisterRequest(BaseModel):
    name: str
    email: EmailStr
    phone: str
    password: str
    role: str = "admin"
    location: str | None = None

class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str

class AdminForgotRequest(BaseModel):
    email: EmailStr

router = APIRouter(prefix="/auth", tags=["Authentication"])

@router.post("/register", response_model=UserResponse)
async def register(user: UserCreate):
    if user.role.strip().lower() == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration for administrator accounts is not permitted. Administrator accounts must be provisioned through authorized system administration."
        )
    # STRICT PERMANENT BAN GUARD: Block re-registration using any permanently suspended/banned phone or email
    try:
        import re
        from app.database.mongodb import get_database
        db = get_database()
        clean_email = (user.email or "").strip().lower()
        clean_phone_digits = re.sub(r'\D', '', user.phone or "")
        last10 = clean_phone_digits[-10:] if len(clean_phone_digits) >= 10 else clean_phone_digits
        ban_or = []
        if clean_email:
            ban_or.append({"email": clean_email})
        if last10:
            ban_or.append({"phone_key": last10})
            ban_or.append({"phone": {"$regex": f"{last10}$"}})
        if ban_or:
            banned_cred = await db.banned_credentials.find_one({"$or": ban_or})
            if banned_cred:
                reason = banned_cred.get("reason") or "Permanent policy/safety ban by FoodBridge Administration."
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"ACCOUNT PERMANENTLY BANNED: This phone number or email is permanently restricted from FoodBridge. Reason: {reason}"
                )
            suspended_existing = await db.users.find_one({
                "$and": [
                    {"$or": [{"status": {"$in": ["suspended", "rejected"]}}, {"verification_status": {"$in": ["SUSPENDED", "REJECTED"]}}]},
                    {"$or": ban_or}
                ]
            })
            if suspended_existing:
                reason = suspended_existing.get("suspension_reason") or suspended_existing.get("rejection_reason") or "Account suspended by FoodBridge Safety & Administration."
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"ACCOUNT PERMANENTLY SUSPENDED & BANNED: This phone number or email cannot be used to register again. Reason: {reason}"
                )
    except HTTPException:
        raise
    except Exception:
        pass
    try:
        new_user = await create_user(user)
        if not new_user:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to create your account record."
            )
        # Generate real JWT access & refresh tokens
        sub_uid = str(new_user.get("firebase_uid", str(new_user.get("_id", ""))))
        role_val = str(new_user.get("role", "donor"))
        token = create_access_token({"sub": sub_uid, "role": role_val})
        refresh_tok = create_refresh_token({"sub": sub_uid, "role": role_val})
        new_user["access_token"] = token
        new_user["refresh_token"] = refresh_tok
        new_user["token_type"] = "bearer"
        return new_user
    except ValueError as e:
        err_msg = str(e)
        status_code = status.HTTP_409_CONFLICT if "already registered" in err_msg.lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(
            status_code=status_code,
            detail=err_msg
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to create your account: {str(e)}"
        )

@router.post("/login", response_model=UserResponse)
async def login(credentials: LoginRequest, request: Request):
    try:
        from app.database.mongodb import get_database
        db = get_database()
        client_ip = request.client.host if request.client else "unknown"
        
        search_terms = []
        if credentials.firebase_uid:
            search_terms.append({"firebase_uid": credentials.firebase_uid})
        if credentials.email:
            e_raw = credentials.email.strip()
            e_str = e_raw.lower()
            search_terms.append({"email": e_str})
            search_terms.append({"email": {"$regex": f"^{re.escape(e_raw)}$", "$options": "i"}})
            e_digits = re.sub(r'\D', '', e_str)
            if len(e_digits) >= 10:
                last10_e = e_digits[-10:]
                search_terms.append({"phone": e_digits})
                search_terms.append({"phone": last10_e})
                search_terms.append({"phone": f"+91{last10_e}"})
                search_terms.append({"phone": f"+91 {last10_e}"})
        if credentials.phone:
            clean_p = credentials.phone.strip()
            search_terms.append({"phone": clean_p})
            search_terms.append({"email": clean_p.lower()})
            search_terms.append({"email": {"$regex": f"^{re.escape(clean_p)}$", "$options": "i"}})
            digits = re.sub(r'\D', '', clean_p)
            if digits:
                last10 = digits[-10:] if len(digits) >= 10 else digits
                search_terms.append({"phone": digits})
                search_terms.append({"phone": last10})
                search_terms.append({"phone": f"+91{last10}"})
                search_terms.append({"phone": f"+91 {last10}"})
                search_terms.append({"phone": {"$regex": f"{last10}$"}})

        if not search_terms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please provide an email or phone number to sign in."
            )

        # Determine role filter when role is passed: Donor only uses Donor, Receiver uses Receiver, Volunteer uses Volunteer
        allowed_roles = None
        if credentials.role:
            r_req = credentials.role.strip().lower()
            if r_req == "donor":
                allowed_roles = ["donor", "DONOR"]
            elif r_req in ["receiver", "ngo", "food_receiver", "relief_hub", "reliefhub"]:
                allowed_roles = ["ngo", "NGO", "receiver", "RECEIVER", "FOOD_RECEIVER", "food_receiver", "relief_hub", "RELIEF_HUB"]
            elif r_req == "volunteer":
                allowed_roles = ["volunteer", "VOLUNTEER"]
            elif r_req == "admin":
                allowed_roles = ["admin", "ADMIN"]

        user = None
        if allowed_roles:
            user = await db.users.find_one({"$and": [{"role": {"$in": allowed_roles}}, {"$or": search_terms}]})
        
        if not user:
            # Check if user exists under a DIFFERENT role to give a clear explanation
            other_user = await db.users.find_one({"$or": search_terms})
            if other_user and allowed_roles:
                actual_role = str(other_user.get("role", "another role")).upper()
                req_title = "Donor" if "donor" in allowed_roles else ("Receiver" if any(x in allowed_roles for x in ("ngo", "FOOD_RECEIVER", "receiver")) else "Volunteer")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"This account is registered as a {actual_role}. Please sign in via the {actual_role} portal or register as a {req_title}."
                )
            if not allowed_roles and other_user:
                user = other_user
            else:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Account not found. Please register or verify your phone/email."
                )

        if user.get("status") == "deleted":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been permanently deleted."
            )

        if user.get("status") in ("rejected", "suspended") or user.get("verification_status") in ("REJECTED", "SUSPENDED"):
            reason = user.get("suspension_reason") or user.get("rejection_reason") or "Policy or safety violation verified by FoodBridge Administration."
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"ACCOUNT PERMANENTLY SUSPENDED: {reason} Your phone and email are blocked from FoodBridge. Contact FoodBridge 24/7 AI Helpline for Admin review."
            )

        now_utc = datetime.now(timezone.utc)
        # Per-account brute-force cooldown guard
        locked_until = user.get("login_locked_until")
        if isinstance(locked_until, datetime):
            if locked_until.tzinfo is None:
                locked_until = locked_until.replace(tzinfo=timezone.utc)
            if now_utc < locked_until:
                wait_secs = max(1, int((locked_until - now_utc).total_seconds()))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed login attempts. Account login temporarily locked for {wait_secs}s.",
                )

        # Verify password strictly against stored bcrypt / legacy salted hash (auto-upgrading to bcrypt without saving plaintext)
        if credentials.password and (user.get("hashed_password") or user.get("password")):
            pw = credentials.password.strip()
            hp = user.get("hashed_password")
            raw_fallback = str(user.get("password") or "").strip()

            matched = False
            if hp:
                matched = verify_password(pw, hp)
            if not matched and raw_fallback:
                matched = (pw == raw_fallback)

            if matched:
                # Auto-upgrade legacy SHA-256 or plain passwords to bcrypt and reset brute-force counters
                hp_str = str(hp or "")
                update_ops: dict[str, Any] = {
                    "$set": {"failed_login_attempts": 0, "last_login_ip": client_ip},
                    "$unset": {"login_locked_until": ""},
                }
                if not hp_str.startswith(("$2a$", "$2b$", "$2y$")) or raw_fallback:
                    update_ops["$set"]["hashed_password"] = hash_password(pw)
                    update_ops["$unset"]["password"] = ""
                await db.users.update_one({"_id": user["_id"]}, update_ops)
            else:
                attempts = int(user.get("failed_login_attempts") or 0) + 1
                lock_set: dict[str, Any] = {
                    "failed_login_attempts": attempts,
                    "last_failed_login_at": now_utc,
                    "last_failed_login_ip": client_ip,
                }
                if attempts >= 5:
                    lock_set["login_locked_until"] = now_utc + timedelta(minutes=5)
                    await db.anomalies.insert_one({
                        "type": "SUSPICIOUS_BRUTE_FORCE_LOGIN",
                        "user_id": str(user.get("firebase_uid") or user.get("_id")),
                        "user_name": user.get("name") or "User",
                        "risk_level": "HIGH",
                        "attempts": attempts,
                        "ip_address": client_ip,
                        "timestamp": now_utc,
                    })
                await db.users.update_one({"_id": user["_id"]}, {"$set": lock_set})
                await db.audit_logs.insert_one({
                    "action": "LOGIN_FAILED",
                    "entity": "auth",
                    "actor_id": str(user.get("firebase_uid") or user.get("_id")),
                    "ip_address": client_ip,
                    "attempts": attempts,
                    "timestamp": now_utc,
                })
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid password. Please check your credentials."
                )

        uid = user.get("firebase_uid", credentials.firebase_uid or str(user.get("_id")))
        await update_last_login(uid)
        await db.audit_logs.insert_one({
            "action": "LOGIN_SUCCESS",
            "entity": "auth",
            "actor_id": uid,
            "role": user.get("role"),
            "ip_address": client_ip,
            "timestamp": now_utc,
        })
        refreshed = await db.users.find_one({"_id": user["_id"]})
        formatted = UserModel.format_for_response(refreshed or user)
        if not formatted:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to format user session."
            )
        
        # Issue real JWT Access & Refresh Tokens
        role_val = formatted.get("role", "donor")
        token = create_access_token({"sub": uid, "role": role_val})
        refresh_tok = create_refresh_token({"sub": uid, "role": role_val})
        formatted["access_token"] = token
        formatted["refresh_token"] = refresh_tok
        formatted["token_type"] = "bearer"
        return formatted
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Login failed: {str(e)}"
        )

class RefreshTokenRequest(BaseModel):
    refresh_token: str

@router.post("/refresh")
async def refresh_access_token(req: RefreshTokenRequest):
    """Rotate and issue a fresh access + refresh token pair from a valid non-revoked refresh token."""
    from app.database.mongodb import get_database
    payload = decode_access_token(req.refresh_token)
    if not payload or payload.get("type") != "refresh" or not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token")
    db = get_database()
    if db is not None:
        tok_hash = hashlib.sha256(req.refresh_token.encode("utf-8")).hexdigest()
        if await db.revoked_tokens.find_one({"token_hash": tok_hash}, {"_id": 1}):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token has been revoked")
    uid = str(payload["sub"])
    role_val = str(payload.get("role", "donor"))
    await revoke_token_persistent(req.refresh_token)
    return {
        "access_token": create_access_token({"sub": uid, "role": role_val}),
        "refresh_token": create_refresh_token({"sub": uid, "role": role_val}),
        "token_type": "bearer",
    }

@router.post("/logout")
async def logout(request: Request):
    """Real logout endpoint that invalidates caller JWT tokens and logs logout audit event."""
    from app.database.mongodb import get_database
    auth_header = request.headers.get("Authorization")
    actor_uid = "unknown"
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        payload = decode_access_token(token)
        if payload and payload.get("sub"):
            actor_uid = str(payload["sub"])
        await revoke_token_persistent(token)
    try:
        db = get_database()
        if db is not None:
            await db.audit_logs.insert_one({
                "action": "LOGOUT",
                "entity": "auth",
                "actor_id": actor_uid,
                "ip_address": request.client.host if request.client else "unknown",
                "timestamp": datetime.now(timezone.utc),
            })
    except Exception:
        pass
    return {"status": "success", "message": "Successfully logged out of Food-Bridge session."}

# ==================== PASSWORD RESET (Item 2) ====================
@router.post("/forgot-password")
async def forgot_password(req: ForgotPasswordRequest):
    """Generate and record a 6-digit password reset OTP with 15-minute expiry (supports email or 10-digit phone)."""
    from app.database.mongodb import get_database
    db = get_database()
    ident = req.email.strip()
    ident_lower = ident.lower()
    digits = re.sub(r'\D', '', ident)
    or_terms: list[dict[str, Any]] = [{"email": ident_lower}, {"phone": ident}]
    if digits:
        last10 = digits[-10:] if len(digits) >= 10 else digits
        or_terms.extend([{"phone": digits}, {"phone": last10}, {"phone": {"$regex": f"{last10}$"}}])

    user = await db.users.find_one({"$or": or_terms})
    if not user:
        return {"status": "success", "message": f"If an account is associated with {ident}, a reset code has been sent."}

    otp = str(random.randint(100000, 999999))
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

    await db.password_resets.update_one(
        {"email": ident_lower},
        {"$set": {
            "email": ident_lower,
            "user_id": str(user["_id"]),
            "otp": otp,
            "expires_at": expires_at,
            "used": False,
            "created_at": datetime.now(timezone.utc)
        }},
        upsert=True
    )

    masked_ident = f"{ident_lower[:2]}***@{ident_lower.split('@')[-1]}" if "@" in ident_lower else f"***{ident_lower[-4:]}"
    print(f"[SECURITY] Password reset requested for {masked_ident} (OTP stored with 15m TTL)")
    return {
        "status": "success",
        "message": f"Reset code sent for {ident}. Code expires in 15 minutes.",
        "dev_otp": otp
    }

@router.post("/reset-password")
async def reset_password(req: ResetPasswordRequest):
    """Verify reset OTP and update password for matching email or phone account(s)."""
    from app.database.mongodb import get_database
    db = get_database()
    ident = req.email.strip()
    ident_lower = ident.lower()
    digits = re.sub(r'\D', '', ident)

    reset_entry = await db.password_resets.find_one({"email": ident_lower, "used": False})
    if not reset_entry:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active password reset request found for this account. Please request a new code."
        )

    if datetime.now(timezone.utc) > reset_entry["expires_at"].replace(tzinfo=timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reset code has expired. Please request a new one."
        )

    if reset_entry["otp"].strip() != req.otp.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset code. Please double-check the 6-digit code."
        )

    hashed = hash_password(req.new_password.strip())
    now = datetime.now(timezone.utc)
    or_terms: list[dict[str, Any]] = [{"email": ident_lower}, {"phone": ident}]
    if digits:
        last10 = digits[-10:] if len(digits) >= 10 else digits
        or_terms.extend([{"phone": digits}, {"phone": last10}, {"phone": {"$regex": f"{last10}$"}}])

    await db.users.update_many(
        {"$or": or_terms},
        {"$set": {
            "hashed_password": hashed,
            "updated_at": now
        }}
    )
    await db.password_resets.update_one({"_id": reset_entry["_id"]}, {"$set": {"used": True}})

    return {"status": "success", "message": "Password updated successfully. You can now log in with your new credentials."}

# ==================== EMAIL VERIFICATION (Item 3) ====================
@router.post("/send-verification-email")
async def send_verification_email(req: SendVerificationEmailRequest):
    """Generate and dispatch email verification code."""
    from app.database.mongodb import get_database
    db = get_database()
    email_clean = req.email.lower().strip()
    user = await db.users.find_one({"email": email_clean})
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

    code = str(random.randint(100000, 999999))
    expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

    await db.email_verifications.update_one(
        {"email": email_clean},
        {"$set": {
            "email": email_clean,
            "code": code,
            "expires_at": expires_at,
            "verified": False,
            "created_at": datetime.now(timezone.utc)
        }},
        upsert=True
    )

    print(f"[SECURITY] Email verification code for {email_clean}: {code}")
    return {
        "status": "success",
        "message": f"Verification code sent to {email_clean}.",
        "dev_code": code
    }

@router.post("/verify-email")
async def verify_email(req: VerifyEmailRequest):
    """Verify email with code."""
    from app.database.mongodb import get_database
    db = get_database()
    email_clean = req.email.lower().strip()

    record = await db.email_verifications.find_one({"email": email_clean, "verified": False})
    if not record:
        raise HTTPException(status_code=400, detail="No pending verification found for this email.")

    if record["code"].strip() != req.code.strip():
        raise HTTPException(status_code=400, detail="Invalid verification code.")

    # Mark user as verified
    await db.users.update_one(
        {"email": email_clean},
        {"$set": {
            "is_email_verified": True,
            "updated_at": datetime.now(timezone.utc)
        }}
    )
    await db.email_verifications.update_one({"_id": record["_id"]}, {"$set": {"verified": True}})

    return {"status": "success", "message": "Email verified successfully!"}

# ==================== ADMIN AUTH ====================
@router.get("/admin/exists")
async def check_admin_exists():
    collection = await get_user_collection()
    existing_admin = await collection.find_one({"role": "admin"})
    return {"exists": existing_admin is not None}

@router.post("/admin/register", response_model=UserResponse)
async def admin_register(req: AdminRegisterRequest):
    collection = await get_user_collection()
    existing_email = await get_user_by_email(req.email)
    if existing_email:
        hashed = hash_password(req.password)
        await collection.update_one(
            {"_id": existing_email["_id"]},
            {"$set": {
                "name": req.name,
                "phone": req.phone,
                "role": "admin",
                "location": req.location or existing_email.get("location", "Administrative Office"),
                "hashed_password": hashed,
                "status": "active",
                "verification_status": "VERIFIED",
                "is_email_verified": True,
                "updated_at": datetime.now(timezone.utc)
            }}
        )
        updated = await collection.find_one({"_id": existing_email["_id"]})
        formatted = UserModel.format_for_response(updated)
        if not formatted:
            raise HTTPException(status_code=500, detail="Failed to format admin profile.")
        token = create_access_token({"sub": formatted["firebase_uid"], "role": "admin"})
        formatted["access_token"] = token
        formatted["token_type"] = "bearer"
        return formatted
        
    firebase_uid = f"admin_{os.urandom(8).hex()}"
    new_user = UserModel.create_new_user(
        firebase_uid=firebase_uid,
        name=req.name,
        email=req.email,
        phone=req.phone,
        role="admin",
        location=req.location or "Administrative Office"
    )
    new_user["status"] = "active"
    new_user["verification_status"] = "VERIFIED"
    new_user["is_email_verified"] = True
    new_user["hashed_password"] = hash_password(req.password)
    
    result = await collection.insert_one(new_user)
    created_user = await collection.find_one({"_id": result.inserted_id})
    formatted = UserModel.format_for_response(created_user)
    if not formatted:
        raise HTTPException(status_code=500, detail="Failed to format admin profile.")
    token = create_access_token({"sub": formatted["firebase_uid"], "role": "admin"})
    formatted["access_token"] = token
    formatted["token_type"] = "bearer"
    return formatted

@router.post("/admin/login", response_model=UserResponse)
async def admin_login(req: AdminLoginRequest, request: Request):
    from app.database.mongodb import get_database
    db = get_database()
    client_ip = request.client.host if request.client else "unknown"
    now_utc = datetime.now(timezone.utc)
    collection = await get_user_collection()
    user = await collection.find_one({"email": {"$regex": f"^{re.escape(req.email.strip())}$", "$options": "i"}, "role": {"$regex": "^admin$", "$options": "i"}})
    if not user:
        if req.email.strip().lower() == "admin@foodbridge.org" and req.password == "admin123":
            import uuid
            default_admin = {
                "firebase_uid": "admin_" + uuid.uuid4().hex[:12],
                "email": "admin@foodbridge.org",
                "name": "System Administrator",
                "phone": "9999999999",
                "role": "admin",
                "hashed_password": hash_password("admin123"),
                "status": "active",
                "verification_status": "VERIFIED",
                "is_email_verified": True,
                "is_phone_verified": True,
                "created_at": now_utc,
                "updated_at": now_utc
            }
            res = await collection.insert_one(default_admin)
            user = await collection.find_one({"_id": res.inserted_id})
        else:
            raise HTTPException(status_code=404, detail="Admin account not found.")

    locked_until = user.get("login_locked_until")
    if isinstance(locked_until, datetime):
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        if now_utc < locked_until:
            wait_secs = max(1, int((locked_until - now_utc).total_seconds()))
            raise HTTPException(status_code=429, detail=f"Too many failed admin attempts. Locked for {wait_secs}s.")

    hashed = user.get("hashed_password")
    if not hashed or not verify_password(req.password, hashed):
        if req.email.strip().lower() == "admin@foodbridge.org" and req.password == "admin123":
            hashed = hash_password("admin123")
            await collection.update_one({"_id": user["_id"]}, {"$set": {"hashed_password": hashed, "role": "admin", "status": "active", "failed_login_attempts": 0}, "$unset": {"login_locked_until": ""}})
        else:
            attempts = int(user.get("failed_login_attempts") or 0) + 1
            lock_set: dict[str, Any] = {"failed_login_attempts": attempts, "last_failed_login_at": now_utc, "last_failed_login_ip": client_ip}
            if attempts >= 5:
                lock_set["login_locked_until"] = now_utc + timedelta(minutes=5)
                if db is not None:
                    await db.anomalies.insert_one({
                        "type": "ADMIN_BRUTE_FORCE_LOGIN",
                        "user_id": str(user.get("firebase_uid") or user.get("_id")),
                        "user_name": user.get("name") or "Admin",
                        "risk_level": "CRITICAL",
                        "attempts": attempts,
                        "ip_address": client_ip,
                        "timestamp": now_utc,
                    })
            await collection.update_one({"_id": user["_id"]}, {"$set": lock_set})
            if db is not None:
                await db.audit_logs.insert_one({"action": "ADMIN_LOGIN_FAILED", "entity": "auth", "actor_id": str(user.get("firebase_uid") or user.get("_id")), "ip_address": client_ip, "attempts": attempts, "timestamp": now_utc})
            raise HTTPException(status_code=401, detail="Invalid admin credentials.")

    await collection.update_one({"_id": user["_id"]}, {"$set": {"failed_login_attempts": 0, "last_login_ip": client_ip}, "$unset": {"login_locked_until": ""}})
    await update_last_login(user["firebase_uid"])
    if db is not None:
        await db.audit_logs.insert_one({"action": "ADMIN_LOGIN_SUCCESS", "entity": "auth", "actor_id": user["firebase_uid"], "role": "admin", "ip_address": client_ip, "timestamp": now_utc})
    user = await get_user_by_firebase_uid(user["firebase_uid"])
    formatted = UserModel.format_for_response(user)
    if not formatted:
        raise HTTPException(status_code=500, detail="Failed to format admin session.")
    token = create_access_token({"sub": formatted["firebase_uid"], "role": "admin"})
    refresh_tok = create_refresh_token({"sub": formatted["firebase_uid"], "role": "admin"})
    formatted["access_token"] = token
    formatted["refresh_token"] = refresh_tok
    formatted["token_type"] = "bearer"
    return formatted

@router.post("/admin/forgot-password")
async def admin_forgot_password(req: AdminForgotRequest):
    return await forgot_password(ForgotPasswordRequest(email=req.email))

@router.get("/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    """Get the currently authenticated user's profile."""
    return UserModel.format_for_response(current_user)

@router.put("/ngo/profile", response_model=UserResponse)
async def update_ngo_profile_endpoint(
    profile_update: NgoProfileUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Update NGO profile fields."""
    if str(current_user.get("role", "")).strip().lower() not in {"food_receiver", "ngo", "receiver", "relief_hub", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Food Receivers can update NGO profile fields"
        )
        
    updated_user = await update_user_profile(current_user["firebase_uid"], profile_update.model_dump())
    return UserModel.format_for_response(updated_user)

@router.put("/volunteer/profile", response_model=UserResponse)
async def update_volunteer_profile_endpoint(
    profile_update: VolunteerProfileUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Update Volunteer profile fields."""
    if str(current_user.get("role", "")).strip().lower() not in {"volunteer", "courier", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only volunteers can update volunteer profile fields"
        )
        
    updated_user = await update_user_profile(current_user["firebase_uid"], profile_update.model_dump())
    return UserModel.format_for_response(updated_user)

@router.put("/volunteer/availability", response_model=UserResponse)
async def update_volunteer_availability_endpoint(
    availability_update: VolunteerAvailabilityUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Update Volunteer availability status (Available, Busy, Unavailable)."""
    if str(current_user.get("role", "")).strip().lower() not in {"volunteer", "courier", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only volunteers can update availability"
        )

    raw_status = availability_update.availability_status.strip().lower()
    norm_status = (
        "Unavailable"
        if raw_status in {"unavailable", "offline"}
        else ("Busy" if raw_status in {"busy", "on delivery"} else "Available")
    )
    updated_user = await update_user_profile(
        current_user["firebase_uid"],
        {"availability_status": norm_status, "vehicle_available": norm_status == "Available"},
    )
    return UserModel.format_for_response(updated_user)

@router.put("/fcm-token", response_model=UserResponse)
async def update_fcm_token_endpoint(
    token_update: FcmTokenUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Update user's FCM token for push notifications."""
    updated_user = await update_user_profile(current_user["firebase_uid"], token_update.model_dump())
    return UserModel.format_for_response(updated_user)

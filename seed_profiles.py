import os
import sys
import uuid
import hashlib
from datetime import datetime, timezone
from typing import Any, Dict
from dotenv import load_dotenv
import pymongo

load_dotenv()

mongo_url = os.getenv("MONGODB_URL")
db_name = os.getenv("DATABASE_NAME", "food-bridge_db")

client = pymongo.MongoClient(mongo_url, serverSelectionTimeoutMS=8000)
db = client[db_name]

def hash_pw(pw: str) -> str:
    salt = uuid.uuid4().hex
    salted = f"{pw}{salt}".encode('utf-8')
    h = hashlib.sha256(salted).hexdigest()
    return f"{salt}${h}"

PROFILES = [
    # 1. RECEIVERS (ALL TYPES)
    {
        "name": "Naganna (Verified Family Beneficiary)",
        "email": "naganna@n.com",
        "phone": "1112211122",
        "role": "FOOD_RECEIVER",
        "receiver_type": "NORMAL_INDIVIDUAL_RECEIVER",
        "password": "naganna",
        "address": "K.R. Mohalla, Mysuru, Karnataka",
        "fssai_verified": False,
        "food_capacity": 50,
        "beneficiary_capacity": 10
    },
    {
        "name": "Smile Foundation Welfare Trust",
        "email": "smile.trust@foodbridge.org",
        "phone": "9800010001",
        "role": "FOOD_RECEIVER",
        "receiver_type": "NGO_TRUST",
        "password": "Smile@123",
        "address": "Jayalakshmipuram 3rd Main, Mysuru, Karnataka",
        "fssai_verified": True,
        "fssai_license_number": "11223344550001",
        "darpan_id": "KA/2021/0123456",
        "food_capacity": 500,
        "beneficiary_capacity": 250
    },
    {
        "name": "Mysuru Central Food Bank",
        "email": "mysore.foodbank@foodbridge.org",
        "phone": "9800010002",
        "role": "FOOD_RECEIVER",
        "receiver_type": "FOOD_BANK",
        "password": "FoodBank@123",
        "address": "Sayyaji Rao Road, Mandi Mohalla, Mysuru, Karnataka",
        "fssai_verified": True,
        "fssai_license_number": "11223344550002",
        "darpan_id": "KA/2019/0088991",
        "food_capacity": 1200,
        "beneficiary_capacity": 600
    },
    {
        "name": "Chamundi Rapid Disaster Relief Hub",
        "email": "relief.hub@foodbridge.org",
        "phone": "9800010003",
        "role": "FOOD_RECEIVER",
        "receiver_type": "RELIEF_HUB",
        "password": "Relief@123",
        "address": "Lalitha Mahal Nagar, Mysuru, Karnataka",
        "fssai_verified": True,
        "fssai_license_number": "11223344550003",
        "food_capacity": 2000,
        "beneficiary_capacity": 1000
    },
    {
        "name": "Mysuru Community Food Coalition",
        "email": "community.org@foodbridge.org",
        "phone": "9800010004",
        "role": "FOOD_RECEIVER",
        "receiver_type": "COMMUNITY_ORGANIZATION",
        "password": "Community@123",
        "address": "Hebbal Industrial Area, Mysuru, Karnataka",
        "fssai_verified": True,
        "food_capacity": 300,
        "beneficiary_capacity": 150
    },
    {
        "name": "Ashraya Children & Elder Shelter",
        "email": "ashraya.shelter@foodbridge.org",
        "phone": "9800010005",
        "role": "FOOD_RECEIVER",
        "receiver_type": "SHELTER_CARE_CENTER",
        "password": "Shelter@123",
        "address": "Vijayanagar 2nd Stage, Mysuru, Karnataka",
        "fssai_verified": True,
        "food_capacity": 250,
        "beneficiary_capacity": 120
    },
    {
        "name": "St. Philomena Social Welfare Trust",
        "email": "welfare.org@foodbridge.org",
        "phone": "9800010006",
        "role": "FOOD_RECEIVER",
        "receiver_type": "OTHER_AUTHORIZED_ORGANIZATION",
        "password": "Welfare@123",
        "address": "Ashoka Road, Mysuru, Karnataka",
        "fssai_verified": True,
        "food_capacity": 400,
        "beneficiary_capacity": 200
    },

    # 2. VOLUNTEERS (ALL TYPES)
    {
        "name": "Karthik Sharma (Bike Volunteer)",
        "email": "volunteer.bike@foodbridge.org",
        "phone": "9800020001",
        "role": "VOLUNTEER",
        "vehicle_type": "bike",
        "max_capacity_kg": 25.0,
        "password": "Volunteer@123",
        "address": "K.R. Circle, Mysuru, Karnataka",
        "is_available": True
    },
    {
        "name": "Suresh Kumar (Van Cargo Carrier)",
        "email": "volunteer.van@foodbridge.org",
        "phone": "9800020002",
        "role": "VOLUNTEER",
        "vehicle_type": "van",
        "max_capacity_kg": 250.0,
        "password": "Volunteer@123",
        "address": "Devaraja Mohalla, Mysuru, Karnataka",
        "is_available": True
    },
    {
        "name": "Deepa Gowda (Local Community Courier)",
        "email": "volunteer.local@foodbridge.org",
        "phone": "9800020003",
        "role": "VOLUNTEER",
        "vehicle_type": "walking",
        "max_capacity_kg": 15.0,
        "password": "Volunteer@123",
        "address": "Agrahara, Mysuru, Karnataka",
        "is_available": True
    }
]

created_count = 0
updated_count = 0

for p in PROFILES:
    email = str(p["email"])
    phone = str(p["phone"])
    role_str = str(p["role"])
    raw_password = str(p["password"])
    existing = db.users.find_one({"$or": [{"email": email}, {"phone": phone}]})
    
    doc: Dict[str, Any] = {
        "name": str(p["name"]),
        "email": email,
        "phone": phone,
        "role": role_str,
        "status": "active",
        "verification_status": "VERIFIED",
        "password": raw_password,
        "hashed_password": hash_pw(raw_password),
        "address": str(p.get("address", "")),
        "location": str(p.get("address", "")),
        "fssai_verified": bool(p.get("fssai_verified", False)),
        "updated_at": datetime.now(timezone.utc)
    }
    if "receiver_type" in p:
        doc["receiver_type"] = str(p["receiver_type"])
        doc["food_capacity"] = int(p.get("food_capacity", 500))
        doc["beneficiary_capacity"] = int(p.get("beneficiary_capacity", 250))
    if "vehicle_type" in p:
        doc["vehicle_type"] = str(p["vehicle_type"])
        doc["max_capacity_kg"] = float(p.get("max_capacity_kg", 20.0))
        doc["is_available"] = bool(p.get("is_available", True))

    if existing:
        db.users.update_one({"_id": existing["_id"]}, {"$set": doc})
        updated_count += 1
        print(f"[UPDATED] {p['name']} ({email})")
    else:
        doc["firebase_uid"] = f"user_{phone}_{role_str.lower()}"
        doc["created_at"] = datetime.now(timezone.utc)
        res = db.users.insert_one(doc)
        created_count += 1
        print(f"[CREATED] {p['name']} ({email}) - ID: {res.inserted_id}")

print(f"\nSeeding complete: {created_count} created, {updated_count} updated.")


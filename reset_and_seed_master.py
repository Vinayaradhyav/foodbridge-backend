import os
import sys
import uuid
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List
from dotenv import load_dotenv
import pymongo

load_dotenv('backend/.env')
mongo_url = os.getenv("MONGODB_URL")
db_name = os.getenv("DATABASE_NAME", "food-bridge_db")

clean_host = (mongo_url.split('@')[-1].split('/')[0]) if (mongo_url and '@' in mongo_url) else 'local'
print(f"Connecting to MongoDB Atlas: {clean_host} -> {db_name}")
client = pymongo.MongoClient(mongo_url, serverSelectionTimeoutMS=10000)
db = client[db_name]

# Authoritative password hasher matching app/core/security.py
def hash_password(password: str, salt: str | None = None) -> str:
    if not salt:
        salt = os.urandom(16).hex()
    hashed = hashlib.sha256((password + salt).encode('utf-8')).hexdigest()
    return f"{salt}${hashed}"

print("\n--- STEP 1: PURGING OLD STALE DATA ---")
# Keep admin account safe if already exists
admin_doc = db.users.find_one({"email": "admin@foodbridge.org"})

# Drop / clear collections
db.donations.delete_many({})
db.assignments.delete_many({})
db.emergencies.delete_many({})
db.emergency_requests.delete_many({})
db.messages.delete_many({})
db.notifications.delete_many({})
db.complaints.delete_many({})
db.anomalies.delete_many({})
db.emergency_voice_drafts.delete_many({})
db.users.delete_many({}) # Clean slate, will re-insert clean admin + demo users

print("[OK] Cleared collections: donations, assignments, emergencies, emergency_requests, messages, notifications, complaints, anomalies, users.")

print("\n--- STEP 2: SEEDING VERIFIED USERS ---")

USERS: List[Dict[str, Any]] = [
    # 1. System Administrator
    {
        "id": "admin_master_001",
        "firebase_uid": "admin_master_001",
        "name": "System Administrator",
        "email": "admin@foodbridge.org",
        "phone": "9999999999",
        "role": "admin",
        "password": "Admin@123",
        "address": "FoodBridge Central Command, Mysuru",
        "location": "FoodBridge Central Command, Mysuru",
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # 2. Donors (2 Users)
    {
        "id": "donor_vinay_001",
        "firebase_uid": "user_9036810241_donor",
        "name": "Vinay Aradhya",
        "email": "vinayaradhya@foodbridge.org",
        "phone": "9036810241",
        "role": "DONOR",
        "password": "vinay",
        "address": "Saraswathipuram 4th Main, Mysuru, Karnataka",
        "location": "Saraswathipuram 4th Main, Mysuru, Karnataka",
        "latitude": 12.3025,
        "longitude": 76.6340,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "donor_priya_002",
        "firebase_uid": "user_9876543210_donor",
        "name": "Priya Sharma (Grand Heritage Banquet)",
        "email": "priya.heritage@foodbridge.org",
        "phone": "9876543210",
        "role": "DONOR",
        "password": "Priya@123",
        "address": "Gokulam 3rd Stage, Mysuru, Karnataka",
        "location": "Gokulam 3rd Stage, Mysuru, Karnataka",
        "latitude": 12.3275,
        "longitude": 76.6260,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # 3. Receivers - All 6 Types (2 of each = 12 Receivers)
    # Type 1: INDIVIDUAL_NEED
    {
        "id": "rec_ind_naganna_001",
        "firebase_uid": "user_1112211122_receiver",
        "name": "Naganna (Verified Family Beneficiary)",
        "email": "naganna@n.com",
        "phone": "1112211122",
        "role": "FOOD_RECEIVER",
        "receiver_type": "INDIVIDUAL_NEED",
        "password": "naganna",
        "address": "K.R. Mohalla, Mysuru, Karnataka",
        "location": "K.R. Mohalla, Mysuru, Karnataka",
        "latitude": 12.2980,
        "longitude": 76.6450,
        "food_capacity": 50,
        "beneficiary_capacity": 10,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_ind_kamala_002",
        "firebase_uid": "user_9800010011_receiver",
        "name": "Kamala Devi (Destitute Elder Support)",
        "email": "kamala.elder@foodbridge.org",
        "phone": "9800010011",
        "role": "FOOD_RECEIVER",
        "receiver_type": "INDIVIDUAL_NEED",
        "password": "Kamala@123",
        "address": "Ashokapuram 5th Cross, Mysuru, Karnataka",
        "location": "Ashokapuram 5th Cross, Mysuru, Karnataka",
        "latitude": 12.2880,
        "longitude": 76.6500,
        "food_capacity": 35,
        "beneficiary_capacity": 8,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # Type 2: NGO_TRUST
    {
        "id": "rec_ngo_smile_001",
        "firebase_uid": "user_9800010001_receiver",
        "name": "Smile Foundation Welfare Trust",
        "email": "smile.trust@foodbridge.org",
        "phone": "9800010001",
        "role": "FOOD_RECEIVER",
        "receiver_type": "NGO_TRUST",
        "password": "Smile@123",
        "address": "Jayalakshmipuram 3rd Main, Mysuru, Karnataka",
        "location": "Jayalakshmipuram 3rd Main, Mysuru, Karnataka",
        "latitude": 12.3220,
        "longitude": 76.6310,
        "fssai_verified": True,
        "fssai_license_number": "11223344550001",
        "darpan_id": "KA/2021/0123456",
        "food_capacity": 600,
        "beneficiary_capacity": 300,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_ngo_aasra_002",
        "firebase_uid": "user_9800010012_receiver",
        "name": "Aasra Hunger Relief Foundation",
        "email": "aasra.relief@foodbridge.org",
        "phone": "9800010012",
        "role": "FOOD_RECEIVER",
        "receiver_type": "NGO_TRUST",
        "password": "Aasra@123",
        "address": "Kuvempunagar M-Block, Mysuru, Karnataka",
        "location": "Kuvempunagar M-Block, Mysuru, Karnataka",
        "latitude": 12.2920,
        "longitude": 76.6210,
        "fssai_verified": True,
        "food_capacity": 800,
        "beneficiary_capacity": 400,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # Type 3: FOOD_BANK
    {
        "id": "rec_foodbank_central_001",
        "firebase_uid": "user_9800010002_receiver",
        "name": "Mysuru Central Food Bank",
        "email": "mysore.foodbank@foodbridge.org",
        "phone": "9800010002",
        "role": "FOOD_RECEIVER",
        "receiver_type": "FOOD_BANK",
        "password": "FoodBank@123",
        "address": "Sayyaji Rao Road, Mandi Mohalla, Mysuru, Karnataka",
        "location": "Sayyaji Rao Road, Mandi Mohalla, Mysuru, Karnataka",
        "latitude": 12.3150,
        "longitude": 76.6520,
        "fssai_verified": True,
        "food_capacity": 1500,
        "beneficiary_capacity": 750,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_foodbank_grain_002",
        "firebase_uid": "user_9800010013_receiver",
        "name": "Karnataka Grain & Ration Reserve",
        "email": "grain.reserve@foodbridge.org",
        "phone": "9800010013",
        "role": "FOOD_RECEIVER",
        "receiver_type": "FOOD_BANK",
        "password": "Grain@123",
        "address": "Yadavagiri Industrial Estate, Mysuru, Karnataka",
        "location": "Yadavagiri Industrial Estate, Mysuru, Karnataka",
        "latitude": 12.3320,
        "longitude": 76.6400,
        "fssai_verified": True,
        "food_capacity": 2500,
        "beneficiary_capacity": 1200,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # Type 4: RELIEF_HUB
    {
        "id": "rec_relief_chamundi_001",
        "firebase_uid": "user_9800010003_receiver",
        "name": "Chamundi Rapid Disaster Relief Hub",
        "email": "relief.hub@foodbridge.org",
        "phone": "9800010003",
        "role": "FOOD_RECEIVER",
        "receiver_type": "RELIEF_HUB",
        "password": "Relief@123",
        "address": "Lalitha Mahal Nagar, Mysuru, Karnataka",
        "location": "Lalitha Mahal Nagar, Mysuru, Karnataka",
        "latitude": 12.2960,
        "longitude": 76.6780,
        "fssai_verified": True,
        "food_capacity": 2000,
        "beneficiary_capacity": 1000,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_relief_cauvery_002",
        "firebase_uid": "user_9800010014_receiver",
        "name": "Cauvery Flood & Crisis Kitchen",
        "email": "crisis.kitchen@foodbridge.org",
        "phone": "9800010014",
        "role": "FOOD_RECEIVER",
        "receiver_type": "RELIEF_HUB",
        "password": "Crisis@123",
        "address": "Bannimantap Highway, Mysuru, Karnataka",
        "location": "Bannimantap Highway, Mysuru, Karnataka",
        "latitude": 12.3410,
        "longitude": 76.6530,
        "fssai_verified": True,
        "food_capacity": 1800,
        "beneficiary_capacity": 900,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # Type 5: SHELTER_CARE_CENTER
    {
        "id": "rec_shelter_ashraya_001",
        "firebase_uid": "user_9800010005_receiver",
        "name": "Ashraya Children & Elder Shelter",
        "email": "ashraya.shelter@foodbridge.org",
        "phone": "9800010005",
        "role": "FOOD_RECEIVER",
        "receiver_type": "SHELTER_CARE_CENTER",
        "password": "Shelter@123",
        "address": "Vijayanagar 2nd Stage, Mysuru, Karnataka",
        "location": "Vijayanagar 2nd Stage, Mysuru, Karnataka",
        "latitude": 12.3380,
        "longitude": 76.6110,
        "fssai_verified": True,
        "food_capacity": 250,
        "beneficiary_capacity": 120,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_shelter_karuna_002",
        "firebase_uid": "user_9800010015_receiver",
        "name": "Karuna Old Age Home & Destitute Care",
        "email": "karuna.home@foodbridge.org",
        "phone": "9800010015",
        "role": "FOOD_RECEIVER",
        "receiver_type": "SHELTER_CARE_CENTER",
        "password": "Karuna@123",
        "address": "Vidyaranyapuram Main Road, Mysuru, Karnataka",
        "location": "Vidyaranyapuram Main Road, Mysuru, Karnataka",
        "latitude": 12.2810,
        "longitude": 76.6430,
        "fssai_verified": True,
        "food_capacity": 180,
        "beneficiary_capacity": 90,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # Type 6: COMMUNITY_ORGANIZATION
    {
        "id": "rec_comm_coalition_001",
        "firebase_uid": "user_9800010004_receiver",
        "name": "Mysuru Community Food Coalition",
        "email": "community.org@foodbridge.org",
        "phone": "9800010004",
        "role": "FOOD_RECEIVER",
        "receiver_type": "COMMUNITY_ORGANIZATION",
        "password": "Community@123",
        "address": "Hebbal Layout, Mysuru, Karnataka",
        "location": "Hebbal Layout, Mysuru, Karnataka",
        "latitude": 12.3550,
        "longitude": 76.6180,
        "fssai_verified": True,
        "food_capacity": 400,
        "beneficiary_capacity": 200,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "rec_comm_sankalpa_002",
        "firebase_uid": "user_9800010016_receiver",
        "name": "Sankalpa Rural Food Seva",
        "email": "sankalpa.seva@foodbridge.org",
        "phone": "9800010016",
        "role": "FOOD_RECEIVER",
        "receiver_type": "COMMUNITY_ORGANIZATION",
        "password": "Sankalpa@123",
        "address": "Nanjangud Road Outskirts, Mysuru, Karnataka",
        "location": "Nanjangud Road Outskirts, Mysuru, Karnataka",
        "latitude": 12.2510,
        "longitude": 76.6620,
        "fssai_verified": True,
        "food_capacity": 350,
        "beneficiary_capacity": 175,
        "status": "active",
        "verification_status": "VERIFIED"
    },

    # 4. Volunteers (2 Users)
    {
        "id": "vol_bike_karthik_001",
        "firebase_uid": "user_9800020001_volunteer",
        "name": "Karthik Sharma (Bike Volunteer)",
        "email": "volunteer.bike@foodbridge.org",
        "phone": "9800020001",
        "role": "VOLUNTEER",
        "vehicle_type": "bike",
        "max_capacity_kg": 25.0,
        "password": "Volunteer@123",
        "address": "K.R. Circle, Mysuru, Karnataka",
        "location": "K.R. Circle, Mysuru, Karnataka",
        "latitude": 12.3080,
        "longitude": 76.6510,
        "is_available": True,
        "status": "active",
        "verification_status": "VERIFIED"
    },
    {
        "id": "vol_van_suresh_002",
        "firebase_uid": "user_9800020002_volunteer",
        "name": "Suresh Kumar (Van Cargo Carrier)",
        "email": "volunteer.van@foodbridge.org",
        "phone": "9800020002",
        "role": "VOLUNTEER",
        "vehicle_type": "van",
        "max_capacity_kg": 250.0,
        "password": "Volunteer@123",
        "address": "Devaraja Mohalla, Mysuru, Karnataka",
        "location": "Devaraja Mohalla, Mysuru, Karnataka",
        "latitude": 12.3120,
        "longitude": 76.6470,
        "is_available": True,
        "status": "active",
        "verification_status": "VERIFIED"
    }
]

for u in USERS:
    pw = str(u["password"])
    doc: Dict[str, Any] = dict(u)
    doc["hashed_password"] = hash_password(pw)
    doc["created_at"] = datetime.now(timezone.utc)
    doc["updated_at"] = datetime.now(timezone.utc)
    res = db.users.insert_one(doc)
    print(f"  [USER] {u['name']} ({u['email']} | {u['phone']}) - Role: {u['role']} -> PW: {pw}")

print(f"\n[OK] Inserted {len(USERS)} verified users.")

print("\n--- STEP 3: SEEDING REALISTIC MULTI-STAGE DONATIONS ---")

DONATIONS = [
    # 1. AVAILABLE - Open Community Donation by Vinay Aradhya
    {
        "id": "don_live_104928",
        "donation_id": "FB-20261130-1430-1049",
        "food_order_id": "#FB-20261130-1430-1049",
        "donor_id": "user_9036810241_donor",
        "donor_name": "Vinay Aradhya",
        "donor_phone": "9036810241",
        "food_name": "Fresh Vegetable Pulao & Curd Raita",
        "food_type": "Prepared Meals",
        "food_category": "Prepared Meals",
        "veg_nonveg": "Vegetarian",
        "quantity": 60,
        "unit": "meals",
        "number_of_meals": 60,
        "pickup_location": "Saraswathipuram 4th Main, Mysuru, Karnataka",
        "latitude": 12.3025,
        "longitude": 76.6340,
        "storage_condition": "Insulated Thermal Containers",
        "packaging_type": "Food-grade Sealed Aluminium Packs",
        "status": "AVAILABLE",
        "pickup_otp": "4821",
        "delivery_otp": "4821",
        "handover_otp": "4821",
        "ai_spoilage_score": 96.5,
        "safe_status": "SAFE",
        "hours_remaining": 5.5,
        "is_emergency": False,
        "created_at": datetime.now(timezone.utc) - timedelta(minutes=25),
        "updated_at": datetime.now(timezone.utc) - timedelta(minutes=25)
    },

    # 2. ACCEPTED - Claimed by Smile Foundation Welfare Trust, awaiting volunteer dispatch
    {
        "id": "don_live_205114",
        "donation_id": "FB-20261130-1400-2051",
        "food_order_id": "#FB-20261130-1400-2051",
        "donor_id": "user_9876543210_donor",
        "donor_name": "Priya Sharma (Grand Heritage Banquet)",
        "donor_phone": "9876543210",
        "food_name": "Dal Makhani, Steamed Basmati Rice & Butter Chapati",
        "food_type": "Prepared Meals",
        "food_category": "Prepared Meals",
        "veg_nonveg": "Vegetarian",
        "quantity": 120,
        "unit": "meals",
        "number_of_meals": 120,
        "pickup_location": "Gokulam 3rd Stage, Mysuru, Karnataka",
        "latitude": 12.3275,
        "longitude": 76.6260,
        "storage_condition": "Stainless Steel Hot Pots",
        "packaging_type": "Hygienic Sealed Containers",
        "status": "ACCEPTED",
        "accepted_by": "rec_ngo_smile_001",
        "accepted_by_ngo_id": "rec_ngo_smile_001",
        "accepted_by_name": "Smile Foundation Welfare Trust",
        "receiver_phone": "9800010001",
        "pickup_otp": "3914",
        "delivery_otp": "3914",
        "handover_otp": "3914",
        "ai_spoilage_score": 94.0,
        "safe_status": "SAFE",
        "hours_remaining": 4.0,
        "is_emergency": False,
        "created_at": datetime.now(timezone.utc) - timedelta(hours=1),
        "updated_at": datetime.now(timezone.utc) - timedelta(minutes=10)
    },

    # 3. IN_TRANSIT - Accepted by Naganna, in transit with volunteer Karthik Sharma
    {
        "id": "don_live_308472",
        "donation_id": "FB-20261130-1300-3084",
        "food_order_id": "#FB-20261130-1300-3084",
        "donor_id": "user_9036810241_donor",
        "donor_name": "Vinay Aradhya",
        "donor_phone": "9036810241",
        "food_name": "Packaged Dry Wheat Flour, Dal & Biscuits",
        "food_type": "Packaged Foods & Groceries",
        "food_category": "Packaged Foods & Groceries",
        "veg_nonveg": "Vegetarian",
        "quantity": 40,
        "unit": "kg",
        "number_of_meals": 80,
        "pickup_location": "Saraswathipuram 4th Main, Mysuru, Karnataka",
        "latitude": 12.3025,
        "longitude": 76.6340,
        "storage_condition": "Airtight Pouch Bags",
        "packaging_type": "Factory Sealed Bags",
        "status": "IN_TRANSIT",
        "accepted_by": "rec_ind_naganna_001",
        "accepted_by_ngo_id": "rec_ind_naganna_001",
        "accepted_by_name": "Naganna (Verified Family Beneficiary)",
        "receiver_phone": "1112211122",
        "assigned_volunteer_id": "Karthik Sharma (Bike Volunteer)",
        "assigned_volunteer_uid": "user_9800020001_volunteer",
        "volunteer_name": "Karthik Sharma (Bike Volunteer)",
        "volunteer_phone": "9800020001",
        "pickup_otp": "7150",
        "delivery_otp": "7150",
        "handover_otp": "7150",
        "ai_spoilage_score": 99.0,
        "safe_status": "SAFE",
        "hours_remaining": 48.0,
        "is_emergency": False,
        "created_at": datetime.now(timezone.utc) - timedelta(hours=2),
        "updated_at": datetime.now(timezone.utc) - timedelta(minutes=5)
    },

    # 4. DELIVERED - Completed successfully by Suresh Kumar to Ashraya Shelter
    {
        "id": "don_live_401925",
        "donation_id": "FB-20261130-1000-4019",
        "food_order_id": "#FB-20261130-1000-4019",
        "donor_id": "user_9876543210_donor",
        "donor_name": "Priya Sharma (Grand Heritage Banquet)",
        "donor_phone": "9876543210",
        "food_name": "South Indian Sambar Rice & Potato Poriyal",
        "food_type": "Prepared Meals",
        "food_category": "Prepared Meals",
        "veg_nonveg": "Vegetarian",
        "quantity": 85,
        "unit": "meals",
        "number_of_meals": 85,
        "pickup_location": "Gokulam 3rd Stage, Mysuru, Karnataka",
        "latitude": 12.3275,
        "longitude": 76.6260,
        "status": "DELIVERED",
        "accepted_by": "rec_shelter_ashraya_001",
        "accepted_by_ngo_id": "rec_shelter_ashraya_001",
        "accepted_by_name": "Ashraya Children & Elder Shelter",
        "receiver_phone": "9800010005",
        "assigned_volunteer_id": "Suresh Kumar (Van Cargo Carrier)",
        "assigned_volunteer_uid": "user_9800020002_volunteer",
        "volunteer_name": "Suresh Kumar (Van Cargo Carrier)",
        "volunteer_phone": "9800020002",
        "pickup_otp": "8492",
        "delivery_otp": "8492",
        "handover_otp": "8492",
        "ai_spoilage_score": 95.0,
        "safe_status": "SAFE",
        "fssai_compliance": "FSSAI Hygiene Verified & Documented",
        "is_emergency": False,
        "created_at": datetime.now(timezone.utc) - timedelta(hours=5),
        "updated_at": datetime.now(timezone.utc) - timedelta(hours=3)
    },

    # 5. REJECTED - AI Spoilage Flagged / Unsafe Food (Edge Case Lifecycle)
    {
        "id": "don_live_509381",
        "donation_id": "FB-20261130-0700-5093",
        "food_order_id": "#FB-20261130-0700-5093",
        "donor_id": "user_9036810241_donor",
        "donor_name": "Vinay Aradhya",
        "donor_phone": "9036810241",
        "food_name": "Excess Gravy Rice Batch (Stored in Open Steel Vessel)",
        "food_type": "Prepared Meals",
        "food_category": "Prepared Meals",
        "veg_nonveg": "Vegetarian",
        "quantity": 30,
        "unit": "meals",
        "number_of_meals": 30,
        "pickup_location": "Saraswathipuram 4th Main, Mysuru, Karnataka",
        "latitude": 12.3025,
        "longitude": 76.6340,
        "storage_condition": "Open Vessel",
        "packaging_type": "Unsealed Trays",
        "status": "REJECTED",
        "ai_spoilage_score": 38.2,
        "safe_status": "UNSAFE_SPOILED",
        "rejection_reason": "Preparation time exceeded safe holding window (> 6 hours). AI spoilage risk flagged. High bacterial risk.",
        "hours_remaining": 0.0,
        "is_emergency": False,
        "created_at": datetime.now(timezone.utc) - timedelta(hours=8),
        "updated_at": datetime.now(timezone.utc) - timedelta(hours=7)
    },

    # 6. EMERGENCY_SOS - High Priority Disaster Food Request
    {
        "id": "don_live_602819",
        "donation_id": "FB-20261130-1500-6028",
        "food_order_id": "#FB-20261130-1500-6028",
        "donor_id": "user_9876543210_donor",
        "donor_name": "Priya Sharma (Grand Heritage Banquet)",
        "donor_phone": "9876543210",
        "food_name": "🚨 EMERGENCY SOS: 150 Rice, Dal & Clean Water Rations",
        "food_type": "Emergency Ration Packs",
        "food_category": "Prepared Meals",
        "veg_nonveg": "Vegetarian",
        "quantity": 150,
        "unit": "meals",
        "number_of_meals": 150,
        "pickup_location": "Gokulam 3rd Stage, Mysuru, Karnataka",
        "latitude": 12.3275,
        "longitude": 76.6260,
        "storage_condition": "Airtight Thermal Emergency Crates",
        "packaging_type": "Emergency Survival Food Packs",
        "status": "AVAILABLE",
        "is_emergency": True,
        "pickup_otp": "9941",
        "delivery_otp": "9941",
        "handover_otp": "9941",
        "ai_spoilage_score": 98.0,
        "safe_status": "SAFE",
        "hours_remaining": 12.0,
        "created_at": datetime.now(timezone.utc) - timedelta(minutes=15),
        "updated_at": datetime.now(timezone.utc) - timedelta(minutes=15)
    }
]

for d in DONATIONS:
    res = db.donations.insert_one(d)
    print(f"  [DONATION] {d['food_order_id']} | Status: {d['status']} | Food: {d['food_name']} (Donor: {d['donor_name']})")

print(f"\n[OK] Inserted {len(DONATIONS)} realistic donations across all lifecycle states.")

print("\n--- STEP 4: SEEDING AI FRAUD DETECTION & AUDIT LOGS ---")

# Seed an AI Fraud / Suspicious Donation Report test record
fraud_record = {
    "complaint_id": "CMP-FRAUD-981240",
    "target_name": "Unverified Bulk User",
    "target_role": "Donor",
    "reason": "AI Fraud Flag: Bulk unverified submission (5000 kg Biryani) with spoofed GPS location and mismatched photo.",
    "ai_fraud_score": 98.5,
    "status": "AUTO_REJECTED_BY_AI",
    "action_taken": "Donation suppressed, donor flagged for Admin review.",
    "created_at": datetime.now(timezone.utc) - timedelta(hours=2)
}
db.complaints.insert_one(fraud_record)
print("  [FRAUD REPORT] CMP-FRAUD-981240 seeded into complaints collection.")

# Seed initial notifications
db.notifications.insert_many([
    {
        "user_id": "user_9036810241_donor",
        "title": "Donation Claimed! 🎉",
        "message": "Naganna (Verified Family Beneficiary) claimed your donation #FB-20261130-1300-3084. Volunteer Karthik is on the way for pickup.",
        "type": "DONATION_CLAIMED",
        "read": False,
        "created_at": datetime.now(timezone.utc) - timedelta(minutes=45)
    },
    {
        "user_id": "user_1112211122_receiver",
        "title": "Delivery In Transit 🚴",
        "message": "Karthik Sharma has picked up donation #FB-20261130-1300-3084. ETA: ~6 mins. Have OTP 7150 ready.",
        "type": "DELIVERY_DISPATCH",
        "read": False,
        "created_at": datetime.now(timezone.utc) - timedelta(minutes=5)
    }
])
print("  [NOTIFICATIONS] System notifications initialized.")

print("\n=======================================================")
print("  FOODBRIDGE DATABASE MASTER RESET & SEED COMPLETE!    ")
print("=======================================================")

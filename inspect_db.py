import os
from dotenv import load_dotenv
import pymongo

load_dotenv('backend/.env')
url = os.getenv('MONGODB_URL')
db_name = os.getenv('DATABASE_NAME', 'food-bridge_db')
client = pymongo.MongoClient(url, serverSelectionTimeoutMS=8000)
db = client[db_name]

print("=== ALL USERS IN ATLAS ===")
for u in db.users.find():
    has_hp = bool(u.get('hashed_password'))
    pw_plain = u.get('password', '')
    print(f"Name: {u.get('name')} | Email: {u.get('email')} | Phone: {u.get('phone')} | Role: {u.get('role')} | Type: {u.get('receiver_type')} | Status: {u.get('status')} | PlainPW: {pw_plain} | HasHash: {has_hp}")

print("\n=== ALL DONATIONS IN ATLAS ===")
for d in db.donations.find():
    print(f"ID: {d.get('_id')} | OrderID: {d.get('food_order_id')} | Status: {d.get('status')} | Food: {d.get('food_name') or d.get('food_type')} | Donor: {d.get('donor_name') or d.get('donor_id')} | AcceptedBy: {d.get('accepted_by_name') or d.get('accepted_by')}")

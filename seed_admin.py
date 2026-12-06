import asyncio, uuid
from datetime import datetime, timezone
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app.database.mongodb import connect_to_mongo, get_database
from app.core.security import hash_password

async def seed_admin():
    await connect_to_mongo()
    db = get_database()
    admin = await db.users.find_one({'email': 'admin@foodbridge.org'})
    hashed = hash_password('admin123')
    if admin:
        await db.users.update_one({'_id': admin['_id']}, {'$set': {'role': 'admin', 'hashed_password': hashed, 'status': 'active', 'verification_status': 'VERIFIED'}})
        print('Updated existing admin: admin@foodbridge.org / admin123')
    else:
        new_admin = {
            'firebase_uid': 'admin_' + uuid.uuid4().hex[:12],
            'email': 'admin@foodbridge.org',
            'name': 'System Administrator',
            'phone': '9999999999',
            'role': 'admin',
            'hashed_password': hashed,
            'status': 'active',
            'verification_status': 'VERIFIED',
            'is_email_verified': True,
            'is_phone_verified': True,
            'created_at': datetime.now(timezone.utc),
            'updated_at': datetime.now(timezone.utc)
        }
        await db.users.insert_one(new_admin)
        print('Successfully created default admin: admin@foodbridge.org / admin123')

if __name__ == '__main__':
    asyncio.run(seed_admin())

import urllib.request
import json

def test_login(identifier, password, label):
    data = json.dumps({'phone': identifier, 'email': identifier, 'password': password}).encode()
    req = urllib.request.Request('http://127.0.0.1:8000/api/auth/login', data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            body = json.loads(res.read().decode())
            user = body.get('user', {})
            token = body.get('access_token', '')
            print(f"[PASS] {label}: Token ({len(token)} chars) | Role: {user.get('role')} | ReceiverType: {user.get('receiver_type', 'N/A')} | Name: {user.get('name')}")
            return token
    except Exception as e:
        print(f"[FAIL] {label}: {e}")
        return None

print("=== 1. DONORS LOGIN TEST ===")
test_login('9036810241', 'vinay', 'Donor 1 (Vinay Aradhya)')
test_login('9876543210', 'Priya@123', 'Donor 2 (Priya Sharma)')

print("\n=== 2. RECEIVERS ALL 6 TYPES LOGIN TEST ===")
test_login('1112211122', 'naganna', 'Receiver Type 1: INDIVIDUAL_NEED (Naganna)')
test_login('9800010011', 'Kamala@123', 'Receiver Type 1: INDIVIDUAL_NEED (Kamala Devi)')
test_login('9800010001', 'Smile@123', 'Receiver Type 2: NGO_TRUST (Smile Foundation)')
test_login('9800010012', 'Aasra@123', 'Receiver Type 2: NGO_TRUST (Aasra Foundation)')
test_login('9800010002', 'FoodBank@123', 'Receiver Type 3: FOOD_BANK (Mysuru Central Food Bank)')
test_login('9800010013', 'Grain@123', 'Receiver Type 3: FOOD_BANK (Karnataka Grain Reserve)')
test_login('9800010003', 'Relief@123', 'Receiver Type 4: RELIEF_HUB (Chamundi Disaster Relief)')
test_login('9800010014', 'Crisis@123', 'Receiver Type 4: RELIEF_HUB (Cauvery Crisis Kitchen)')
test_login('9800010005', 'Shelter@123', 'Receiver Type 5: SHELTER_CARE_CENTER (Ashraya Shelter)')
test_login('9800010015', 'Karuna@123', 'Receiver Type 5: SHELTER_CARE_CENTER (Karuna Old Age Home)')
test_login('9800010004', 'Community@123', 'Receiver Type 6: COMMUNITY_ORGANIZATION (Mysuru Coalition)')
test_login('9800010016', 'Sankalpa@123', 'Receiver Type 6: COMMUNITY_ORGANIZATION (Sankalpa Seva)')

print("\n=== 3. VOLUNTEERS LOGIN TEST ===")
test_login('9800020001', 'Volunteer@123', 'Volunteer 1: Bike (Karthik Sharma)')
test_login('9800020002', 'Volunteer@123', 'Volunteer 2: Van (Suresh Kumar)')

print("\n=== 4. SYSTEM ADMINISTRATOR LOGIN TEST ===")
test_login('admin@foodbridge.org', 'Admin@123', 'System Administrator')

print("\n=== 5. DONATIONS ENDPOINT TEST ===")
req = urllib.request.Request('http://127.0.0.1:8000/api/donations')
try:
    with urllib.request.urlopen(req, timeout=10) as res:
        donations = json.loads(res.read().decode())
        print(f"[PASS] GET /api/donations returned {len(donations)} donations:")
        for d in donations:
            order_id = d.get('food_order_id') or d.get('donation_id') or d.get('id')
            print(f"  * {order_id} | Status: {d.get('status')} | {d.get('food_name')} (Donor: {d.get('donor_name')})")
except Exception as e:
    print(f"[FAIL] GET /api/donations: {e}")

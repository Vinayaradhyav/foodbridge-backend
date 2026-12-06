import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

import json
from app.ai.nlp_v2.entity_extractor import entity_extractor

test_cases = [
    "25 kg rice, 10 litres oil and 100 water bottles at Agrahara Mysuru for 50 people",
    "We have 150 veg meals prepared 2 hours ago in Vijayanagar",
    "Urgent requirement: Need 500 meals for 250 flood victims in Hebbal",
    "Can you donate some laptops and plastic chairs?",
    "Need 20 milk packets and 10 bread loaves in Gokulam"
]

for tc in test_cases:
    print("=" * 60)
    print("INPUT:", tc)
    res = entity_extractor.extract_all(tc)
    print("Extracted items:", len(res["items"]))
    for it in res["items"]:
        print(f"  - {it['item_name']}: {it['quantity']} {it['unit']} ({it['category']})")
    print("Location:", res["location"])
    print("Beneficiaries:", res["beneficiaries"])
    print("Total Quantity:", res["total_quantity"])
    print("Dietary:", res["dietary_type"])
    print("Non-food detected:", res["non_food_detected"])
    print("Is valid food:", res["is_valid_food"])

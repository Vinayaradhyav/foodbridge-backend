"""
FoodBridge NLP V2 — Comprehensive End-to-End Test Suite (Tests A to M)
Validates all 13 core production verification criteria specified in Part 22.
"""

import sys
import os
import json

# Ensure backend root is on path
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

from app.ai.nlp_v2.pipeline import nlp_donation_pipeline
from app.ai.nlp_v2.multi_donor_allocator import multi_donor_allocator

def run_tests():
    print("=" * 70)
    print("FOODBRIDGE NLP V2 — E2E PRODUCTION VERIFICATION SUITE")
    print("=" * 70)
    passed = 0
    total = 13

    # TEST A: Single-item donation offer
    print("\n--- TEST A: Single-item Cooked Food Donation Offer ---")
    t_a = "We have 100 veg lunch meals cooked 2 hours ago in Agrahara Mysuru"
    r_a = nlp_donation_pipeline.analyze(t_a)
    assert_a = (
        r_a["intent"] == "FOOD_DONATION_OFFER" and
        r_a["entities"]["total_quantity"] == 100 and
        r_a["entities"]["items"][0]["perishable"] is True and
        r_a["completeness"]["is_complete"] is True
    )
    print(f"Intent: {r_a['intent']}, Qty: {r_a['entities']['total_quantity']}, Loc: {r_a['entities']['location']}, Perishable: {r_a['entities']['items'][0]['perishable']}")
    print(f"Result: {'PASS' if assert_a else 'FAIL'}")
    if assert_a: passed += 1

    # TEST B: Multi-item grocery donation
    print("\n--- TEST B: Multi-Item Grocery Donation ---")
    t_b = "Donating 25 kg rice, 10 litres oil and 50 kg atta from Saraswathipuram"
    r_b = nlp_donation_pipeline.analyze(t_b)
    items_b = r_b["entities"]["items"]
    assert_b = (
        r_b["intent"] == "GROCERY_DONATION" and
        len(items_b) >= 2 and
        any(it["item_name"] == "Cooked Rice" or it["item_name"] == "Rice Grains" for it in items_b) and
        any(it["unit"] == "litres" for it in items_b)
    )
    print(f"Intent: {r_b['intent']}, Items extracted: {len(items_b)}")
    for it in items_b:
        print(f"  * {it['item_name']}: {it['quantity']} {it['unit']} ({it['category']})")
    print(f"Result: {'PASS' if assert_b else 'FAIL'}")
    if assert_b: passed += 1

    # TEST C: Water donation
    print("\n--- TEST C: Pure Water Donation ---")
    t_c = "We have 500 bottles of drinking water available in Gokulam"
    r_c = nlp_donation_pipeline.analyze(t_c)
    assert_c = (
        r_c["intent"] == "WATER_DONATION" and
        r_c["entities"]["total_quantity"] == 500 and
        r_c["entities"]["items"][0]["category"] == "WATER"
    )
    print(f"Intent: {r_c['intent']}, Qty: {r_c['entities']['total_quantity']}, Category: {r_c['entities']['items'][0]['category']}")
    print(f"Result: {'PASS' if assert_c else 'FAIL'}")
    if assert_c: passed += 1

    # TEST D: High-urgency crisis request
    print("\n--- TEST D: High-Urgency Crisis Request ---")
    t_d = "Urgent flood emergency: 300 people stranded without food in Hebbal, send meals immediately"
    r_d = nlp_donation_pipeline.analyze(t_d)
    assert_d = (
        r_d["intent"] == "EMERGENCY_FOOD_REQUEST" and
        r_d["priority"]["priority_level"] in ["CRITICAL", "HIGH"] and
        r_d["priority"]["score"] >= 70 and
        r_d["priority"]["human_verification_required"] is True
    )
    print(f"Intent: {r_d['intent']}, Priority: {r_d['priority']['priority_level']}, Score: {r_d['priority']['score']}, Verification: {r_d['priority']['verification_status']}")
    print(f"Result: {'PASS' if assert_d else 'FAIL'}")
    if assert_d: passed += 1

    # TEST E: Moderate shortage request
    print("\n--- TEST E: Moderate Shortage Request ---")
    t_e = "Shelter home in Vijayanagar running low on food, need meals for 40 children tonight"
    r_e = nlp_donation_pipeline.analyze(t_e)
    assert_e = (
        r_e["intent"] in ["FOOD_SHORTAGE", "FOOD_DONATION_REQUEST", "EMERGENCY_FOOD_REQUEST"] and
        r_e["entities"]["beneficiaries"]["count"] == 40 and
        r_e["priority"]["score"] >= 40
    )
    print(f"Intent: {r_e['intent']}, Beneficiaries: {r_e['entities']['beneficiaries']}, Score: {r_e['priority']['score']}")
    print(f"Result: {'PASS' if assert_e else 'FAIL'}")
    if assert_e: passed += 1

    # TEST F: Incomplete request missing fields
    print("\n--- TEST F: Incomplete Request Missing Fields ---")
    t_f = "Need food urgently"
    r_f = nlp_donation_pipeline.analyze(t_f)
    assert_f = (
        r_f["completeness"]["is_complete"] is False and
        len(r_f["completeness"]["missing_fields"]) > 0 and
        r_f["completeness"]["clarification_question"] is not None and
        r_f["action_recommendation"] == "REQUEST_CLARIFICATION"
    )
    print(f"Complete: {r_f['completeness']['is_complete']}, Missing: {r_f['completeness']['missing_fields']}")
    print(f"Clarification prompt: {r_f['completeness']['clarification_question']}")
    print(f"Result: {'PASS' if assert_f else 'FAIL'}")
    if assert_f: passed += 1

    # TEST G: Multi-turn session update
    print("\n--- TEST G: Multi-Turn Session Dialog & Coreference ---")
    sid = "test-session-e2e-01"
    r_g1 = nlp_donation_pipeline.analyze("Need food for 200 people in Vijayanagar", session_id=sid)
    r_g2 = nlp_donation_pipeline.analyze("Received 50", session_id=sid)
    rem_qty = r_g2["context"]["resolved_entities"]["remaining_quantity"]
    assert_g = (
        r_g2["context"]["is_continuation"] is True and
        rem_qty == 150.0
    )
    print(f"Turn 1 Qty: {r_g1['entities']['total_quantity']}")
    print(f"Turn 2 ('Received 50') -> Remaining Qty: {rem_qty}")
    print(f"Context notes: {r_g2['context']['context_notes']}")
    print(f"Result: {'PASS' if assert_g else 'FAIL'}")
    if assert_g: passed += 1

    # TEST H: Cancellation
    print("\n--- TEST H: Request Cancellation ---")
    t_h = "Cancel my previous donation request"
    r_h = nlp_donation_pipeline.analyze(t_h, session_id=sid)
    assert_h = (
        r_h["intent"] == "DONATION_CANCELLATION" and
        r_h["action_recommendation"] == "CANCEL_TRANSACTION"
    )
    print(f"Intent: {r_h['intent']}, Action: {r_h['action_recommendation']}")
    print(f"Result: {'PASS' if assert_h else 'FAIL'}")
    if assert_h: passed += 1

    # TEST I: Non-food rejection
    print("\n--- TEST I: Non-Food Rejection ---")
    t_i = "Can you send 5 laptops and chairs to our office?"
    r_i = nlp_donation_pipeline.analyze(t_i)
    assert_i = (
        r_i["entities"]["is_valid_food"] is False and
        "laptop" in r_i["entities"]["non_food_detected"] and
        r_i["action_recommendation"] == "REJECT_NON_FOOD_INQUIRY"
    )
    print(f"Valid Food: {r_i['entities']['is_valid_food']}, Non-Food: {r_i['entities']['non_food_detected']}")
    print(f"Action: {r_i['action_recommendation']}")
    print(f"Result: {'PASS' if assert_i else 'FAIL'}")
    if assert_i: passed += 1

    # TEST J: Multi-donor combinatorial allocation (100% fulfillment)
    print("\n--- TEST J: Multi-Donor Combinatorial Allocation (100% Fulfilled) ---")
    mock_donations = [
        {"donation_id": "D1", "donor_name": "Hotel Mysuru", "category": "COOKED_FOOD", "available_quantity": 200, "status": "AVAILABLE", "distance_km": 2.5},
        {"donation_id": "D2", "donor_name": "Annapoorna Kitchen", "category": "COOKED_FOOD", "available_quantity": 150, "status": "AVAILABLE", "distance_km": 3.1},
        {"donation_id": "D3", "donor_name": "Temple Trust", "category": "COOKED_FOOD", "available_quantity": 150, "status": "AVAILABLE", "distance_km": 4.0},
        {"donation_id": "D4", "donor_name": "Bakery", "category": "COOKED_FOOD", "available_quantity": 50, "status": "AVAILABLE", "distance_km": 15.0}
    ]
    req_j = {"category": "COOKED_FOOD", "target_quantity": 500, "unit": "meals"}
    plan_j = multi_donor_allocator.compute_allocation_plan(req_j, mock_donations)
    assert_j = (
        plan_j["success"] is True and
        plan_j["allocated_total"] == 500.0 and
        plan_j["remaining_shortage"] == 0.0 and
        plan_j["status"] == "FULLY_ALLOCATED" and
        plan_j["donors_count"] == 3
    )
    print(f"Allocated: {plan_j['allocated_total']}/{req_j['target_quantity']}, Donors: {plan_j['donors_count']}, Status: {plan_j['status']}")
    for alloc in plan_j["allocations"]:
        print(f"  * {alloc['donor_name']}: {alloc['allocated_quantity']} {alloc['unit']} (Balance: {alloc['remaining_donor_balance']})")
    print(f"Result: {'PASS' if assert_j else 'FAIL'}")
    if assert_j: passed += 1

    # TEST K: Partial allocation with shortage reporting
    print("\n--- TEST K: Partial Allocation With Unfulfilled Shortage ---")
    req_k = {"category": "COOKED_FOOD", "target_quantity": 700, "unit": "meals"}
    plan_k = multi_donor_allocator.compute_allocation_plan(req_k, mock_donations)
    assert_k = (
        plan_k["success"] is True and
        plan_k["allocated_total"] == 550.0 and
        plan_k["remaining_shortage"] == 150.0 and
        plan_k["status"] == "PARTIALLY_ALLOCATED"
    )
    print(f"Allocated: {plan_k['allocated_total']}/{req_k['target_quantity']}, Shortage: {plan_k['remaining_shortage']}, Pct: {plan_k['fulfillment_percentage']}%")
    print(f"Result: {'PASS' if assert_k else 'FAIL'}")
    if assert_k: passed += 1

    # TEST L: Status query
    print("\n--- TEST L: Donation Status Query ---")
    t_l = "What is the status of my donation FB-4933?"
    r_l = nlp_donation_pipeline.analyze(t_l)
    assert_l = (
        r_l["intent"] == "DONATION_STATUS_QUERY" and
        r_l["action_recommendation"] == "LOOKUP_STATUS"
    )
    print(f"Intent: {r_l['intent']}, Action: {r_l['action_recommendation']}")
    print(f"Result: {'PASS' if assert_l else 'FAIL'}")
    if assert_l: passed += 1

    # TEST M: Explicit Negative Statement
    print("\n--- TEST M: Explicit Negative Statement (No False Positive) ---")
    t_m = "We do not have any food to donate today"
    r_m = nlp_donation_pipeline.analyze(t_m)
    assert_m = (
        r_m["intent"] == "UNKNOWN_OR_UNSUPPORTED" and
        r_m["action_recommendation"] in ["FALLBACK_PROMPT", "REJECT_NON_FOOD_INQUIRY"]
    )
    print(f"Intent: {r_m['intent']}, Action: {r_m['action_recommendation']}")
    print(f"Result: {'PASS' if assert_m else 'FAIL'}")
    if assert_m: passed += 1

    print("\n" + "=" * 70)
    print(f"FINAL RESULT: {passed}/{total} TESTS PASSED ({(passed/total)*100:.1f}%)")
    print("=" * 70)

if __name__ == "__main__":
    run_tests()

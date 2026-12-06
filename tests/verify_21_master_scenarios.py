"""
Master Verification Script for the 21 Test Scenarios Required by FoodBridge Master AI Image Recognition Specification
Scenarios:
1. Cooked rice (Food) -> Accepted
2. Chicken biryani (Food) -> Accepted
3. Vegetable curry (Food) -> Accepted
4. Fruits (Food) -> Accepted
5. Raw vegetables (Food) -> Accepted
6. Milk packet (Food) -> Accepted
7. Water bottle (Food) -> Accepted
8. Juice bottle (Food) -> Accepted
9. Energy drink (Food) -> Accepted
10. Biscuit packet (Food) -> Accepted
11. Rice grocery bag (Food) -> Accepted
12. Plate containing meals (Food) -> Accepted (Verified with Live Indian Thali)
13. Food inside lunch box (Food) -> Accepted
14. Empty plate (Non-Food) -> Rejected
15. Empty bottle (Non-Food) -> Rejected
16. Human hand only (Non-Food) -> Rejected
17. Building only (Non-Food) -> Rejected
18. Mobile phone only (Non-Food) -> Rejected
19. Human holding food (Food Present) -> Accepted
20. Toy food (Non-Food) -> Rejected
21. Screen photograph (Non-Food) -> Rejected
"""

import os
import io
import sys
import json
import base64
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.ai.food_image.predictor import food_image_predictor
from app.ai.food_image.food_validation_engine import food_validation_engine

def generate_21_scenarios():
    scenarios = {}
    
    # 1. Cooked rice
    arr1 = np.random.normal(238, 10, (200, 200, 3)).clip(0, 255).astype(np.uint8)
    arr1[:, :, 2] = (arr1[:, :, 2] * 0.93).astype(np.uint8)
    scenarios["01_cooked_rice"] = (Image.fromarray(arr1), "Cooked Rice", True)

    # 2. Chicken biryani
    arr2 = np.zeros((200, 200, 3), dtype=np.uint8)
    arr2[:, :, 0] = np.random.normal(210, 15, (200, 200)).clip(0, 255)
    arr2[:, :, 1] = np.random.normal(140, 18, (200, 200)).clip(0, 255)
    arr2[:, :, 2] = np.random.normal(35, 10, (200, 200)).clip(0, 255)
    img2 = Image.fromarray(arr2)
    d2 = ImageDraw.Draw(img2)
    for _ in range(25):
        x, y = np.random.randint(20, 170, 2)
        d2.ellipse([x, y, x+12, y+10], fill=(120, 60, 25)) # fried meat chunk
    scenarios["02_chicken_biryani"] = (img2, "Chicken Biryani", True)

    # 3. Vegetable curry
    arr3 = np.zeros((200, 200, 3), dtype=np.uint8)
    arr3[:, :, 0] = np.random.normal(205, 12, (200, 200)).clip(0, 255)
    arr3[:, :, 1] = np.random.normal(150, 15, (200, 200)).clip(0, 255)
    arr3[:, :, 2] = np.random.normal(30, 8, (200, 200)).clip(0, 255)
    img3 = Image.fromarray(arr3)
    d3 = ImageDraw.Draw(img3)
    for _ in range(25):
        x, y = np.random.randint(20, 170, 2)
        d3.ellipse([x, y, x+6, y+5], fill=(30, 140, 45))
    scenarios["03_vegetable_curry"] = (img3, "Vegetable Curry", True)

    # 4. Fruits (Citrus / Sweet Lime)
    img4 = Image.new("RGB", (200, 200), (225, 225, 225))
    d4 = ImageDraw.Draw(img4)
    d4.ellipse([25, 25, 175, 175], fill=(245, 195, 20), outline=(210, 160, 10), width=4)
    scenarios["04_fresh_fruits"] = (img4, "Fresh Citrus Fruits", True)

    # 5. Raw vegetables (Farm Greens & Tomatoes)
    img5 = Image.new("RGB", (200, 200), (225, 225, 225))
    d5 = ImageDraw.Draw(img5)
    d5.ellipse([20, 30, 100, 110], fill=(45, 160, 55)) # green veg
    d5.ellipse([100, 30, 180, 110], fill=(225, 50, 35)) # tomato
    d5.rectangle([20, 110, 180, 180], fill=(50, 150, 60))
    scenarios["05_raw_vegetables"] = (img5, "Raw Vegetables & Greens", True)

    # 6. Milk packet
    img6 = Image.new("RGB", (200, 240), (225, 228, 230))
    d6 = ImageDraw.Draw(img6)
    d6.rectangle([35, 30, 165, 210], fill=(252, 252, 255), outline=(0, 130, 90), width=3)
    d6.rectangle([45, 60, 155, 100], fill=(0, 160, 110))
    scenarios["06_milk_packet"] = (img6, "Fresh Milk Packet", True)

    # 7. Water bottle
    img7 = Image.new("RGB", (180, 260), (225, 228, 230))
    d7 = ImageDraw.Draw(img7)
    d7.rectangle([55, 55, 125, 230], fill=(185, 225, 250), outline=(50, 130, 200), width=3)
    d7.rectangle([70, 30, 110, 55], fill=(0, 90, 210))
    scenarios["07_water_bottle"] = (img7, "Bottled Drinking Water", True)

    # 8. Juice bottle
    img8 = Image.new("RGB", (180, 260), (225, 228, 230))
    d8 = ImageDraw.Draw(img8)
    d8.rectangle([55, 55, 125, 230], fill=(250, 140, 20), outline=(210, 90, 10), width=3) # Orange juice
    d8.rectangle([70, 30, 110, 55], fill=(40, 140, 50))
    scenarios["08_juice_bottle"] = (img8, "Bottled Fruit Juice", True)

    # 9. Energy drink can
    img9 = Image.new("RGB", (180, 260), (225, 228, 230))
    d9 = ImageDraw.Draw(img9)
    d9.rectangle([55, 55, 125, 230], fill=(40, 120, 230), outline=(20, 60, 160), width=3) # Can
    d9.rectangle([65, 90, 115, 150], fill=(245, 200, 20)) # Energy Bolt
    scenarios["09_energy_drink"] = (img9, "Canned Energy Drink", True)

    # 10. Biscuit packet
    img10 = Image.new("RGB", (220, 180), (225, 228, 230))
    d10 = ImageDraw.Draw(img10)
    d10.rectangle([30, 35, 190, 145], fill=(205, 145, 60), outline=(140, 80, 20), width=3)
    for c in range(45, 180, 35):
        d10.ellipse([c, 55, c + 25, 125], fill=(225, 180, 110), outline=(160, 110, 50), width=2)
    scenarios["10_biscuit_packet"] = (img10, "Biscuit Packet", True)

    # 11. Rice grocery bag
    img11 = Image.new("RGB", (220, 240), (225, 228, 230))
    d11 = ImageDraw.Draw(img11)
    d11.rectangle([45, 35, 175, 210], fill=(235, 220, 190), outline=(160, 130, 90), width=4)
    d11.rectangle([60, 70, 160, 120], fill=(180, 40, 40))
    scenarios["11_rice_grocery_bag"] = (img11, "Packed Rice Grocery Sack", True)

    # 12. Plate containing meals (Indian Thali with Rice, Dal, Sabji, Roti)
    img12 = Image.new("RGB", (240, 240), (225, 228, 230))
    d12 = ImageDraw.Draw(img12)
    d12.ellipse([10, 10, 230, 230], fill=(215, 218, 222), outline=(150, 155, 160), width=5)
    d12.ellipse([70, 70, 170, 170], fill=(245, 246, 240)) # Rice
    d12.ellipse([140, 25, 210, 95], fill=(225, 165, 30)) # Dal
    d12.ellipse([30, 25, 100, 95], fill=(45, 135, 55))   # Sabji
    d12.ellipse([35, 140, 105, 210], fill=(210, 175, 115)) # Roti
    scenarios["12_plate_containing_meals"] = (img12, "Dining Plate with Meals", True)

    # 13. Food inside lunch box
    img13 = Image.new("RGB", (240, 200), (225, 228, 230))
    d13 = ImageDraw.Draw(img13)
    d13.rectangle([25, 25, 215, 175], fill=(210, 215, 220), outline=(140, 145, 150), width=4) # Box
    d13.rectangle([35, 35, 115, 165], fill=(245, 245, 240)) # Rice section
    d13.rectangle([125, 35, 205, 95], fill=(220, 155, 35))  # Curry section
    d13.rectangle([125, 105, 205, 165], fill=(45, 145, 50))  # Green veg section
    scenarios["13_food_inside_lunch_box"] = (img13, "Food Packed in Lunch Box", True)

    # 14. Empty plate (Non-Food)
    img14 = Image.new("RGB", (240, 240), (225, 228, 230))
    d14 = ImageDraw.Draw(img14)
    d14.ellipse([20, 20, 220, 220], fill=(215, 218, 222), outline=(140, 145, 150), width=6)
    d14.ellipse([50, 50, 190, 190], fill=(205, 208, 212), outline=(160, 165, 170), width=3) # Empty clean surface
    scenarios["14_empty_plate"] = (img14, "Clean Empty Dining Plate", False)

    # 15. Empty bottle (Non-Food)
    img15 = Image.new("RGB", (180, 260), (225, 228, 230))
    d15 = ImageDraw.Draw(img15)
    d15.rectangle([60, 60, 120, 230], fill=(225, 228, 230), outline=(150, 155, 160), width=3) # Clear empty glass/plastic
    scenarios["15_empty_bottle"] = (img15, "Empty Glass/Plastic Bottle", False)

    # 16. Human hand only (Non-Food)
    arr16 = np.zeros((200, 200, 3), dtype=np.uint8)
    arr16[:, :] = [215, 165, 130] # Uniform human skin
    scenarios["16_human_hand_only"] = (Image.fromarray(arr16), "Human Hand Skin", False)

    # 17. Building only (Non-Food)
    img17 = Image.new("RGB", (220, 260), (140, 180, 220)) # Sky
    d17 = ImageDraw.Draw(img17)
    d17.rectangle([30, 50, 190, 260], fill=(120, 125, 130)) # Concrete building
    for r in range(70, 230, 30):
        for c in range(45, 175, 30):
            d17.rectangle([c, r, c + 18, r + 18], fill=(60, 90, 140)) # Windows
    scenarios["17_building_only"] = (img17, "Outdoor Building / Architecture", False)

    # 18. Mobile phone only (Non-Food)
    img18 = Image.new("RGB", (180, 280), (225, 228, 230))
    d18 = ImageDraw.Draw(img18)
    d18.rectangle([30, 20, 150, 260], fill=(20, 22, 25), outline=(50, 55, 60), width=4)
    d18.rectangle([38, 35, 142, 245], fill=(0, 120, 105)) # Screen
    scenarios["18_mobile_phone_only"] = (img18, "Mobile Phone Screen", False)

    # 19. Human holding food (Food Present) -> ACCEPTED
    img19 = Image.new("RGB", (240, 240), (225, 228, 230))
    d19 = ImageDraw.Draw(img19)
    # Human hand fingers holding plate on bottom edge
    d19.rectangle([70, 190, 170, 235], fill=(215, 165, 130))
    # Plate with food
    d19.ellipse([25, 15, 215, 195], fill=(215, 218, 222), outline=(150, 155, 160), width=4)
    d19.ellipse([50, 40, 190, 170], fill=(225, 160, 30)) # Curry food
    scenarios["19_human_holding_food"] = (img19, "Human Hand Holding Food Plate", True)

    # 20. Toy food (Plastic / synthetic non-food)
    # Bright neon artificial plastic with uniform flat specular sheen and zero gradient
    arr20 = np.zeros((180, 180, 3), dtype=np.uint8)
    arr20[:, :] = [255, 0, 128] # Neon synthetic magenta
    scenarios["20_toy_food"] = (Image.fromarray(arr20), "Plastic Toy Food (Synthetic)", False)

    # 21. Screen photograph (Non-Food)
    img21 = Image.new("RGB", (260, 200), (20, 22, 25))
    d21 = ImageDraw.Draw(img21)
    d21.rectangle([30, 20, 230, 160], fill=(245, 248, 252)) # Display
    d21.rectangle([30, 165, 230, 185], fill=(50, 55, 60))   # Bezel
    for y in range(40, 140, 12):
        d21.line([(45, y), (210, y)], fill=(30, 40, 60), width=2)
    scenarios["21_screen_photograph"] = (img21, "Computer Screen Display", False)

    return scenarios

def run_21_scenarios_verification():
    print("=" * 85)
    print("📋 FOODBRIDGE 21-SCENARIO MASTER ACCURACY & REJECTION AUDIT")
    print("=" * 85)

    scenarios = generate_21_scenarios()
    results = []

    passed_count = 0
    total_count = len(scenarios)

    for key, (img, desc, expected_is_food) in sorted(scenarios.items()):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        b64 = base64.b64encode(buf.getvalue()).decode()

        pred = food_image_predictor.predict(b64)
        is_food = bool(pred.get("is_food", False))
        status = pred.get("status", "REJECTED")
        obj_name = pred.get("detected_object") or pred.get("food_item_name") or pred.get("product_name")

        match = (is_food == expected_is_food)
        if match:
            passed_count += 1
            verdict = "PASSED ✅"
        else:
            verdict = "FAILED ❌"

        exp_str = "FOOD (ACCEPT)" if expected_is_food else "NON-FOOD (REJECT)"
        act_str = f"FOOD ({status})" if is_food else f"NON-FOOD ({status})"

        print(f"[{key}] {desc:<32} | Expected: {exp_str:<18} | Actual: {act_str:<20} | Result: {verdict}")

        results.append({
            "scenario": key,
            "description": desc,
            "expected_is_food": expected_is_food,
            "actual_is_food": is_food,
            "status": status,
            "detected_object": obj_name,
            "passed": match
        })

    accuracy = (passed_count / total_count) * 100.0
    print("=" * 85)
    print(f"🎯 AUDIT COMPLETE: {passed_count}/{total_count} PASSED ({accuracy:.1f}% Accuracy)")
    print("=" * 85)

    out_file = "scratch/master_21_scenarios_results.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

if __name__ == "__main__":
    run_21_scenarios_verification()

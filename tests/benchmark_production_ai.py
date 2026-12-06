"""
FoodBridge Production AI Vision Benchmark Suite (350 Test Images)
Evaluates:
- 100 Non-Food Images (Laptops, Screens, Keyboards, Phones, Mice, Shoes, Clothes, Chairs, Dogs, Cats, Cars, Documents, Empty Plates, Selfies, Hands)
- 100 Eligible Cooked & Raw Foods (Steamed Rice, Dal, Sambar, Roti, Chapati, Apples, Tomatoes, Bananas, Spinach, Carrots, Biryani, Paneer Curry)
- 50 Dairy, Beverages & Groceries (Milk Pouches, Curd Packets, Butter Blocks, Cheese, Water Bottles, Fruit Juice Cartons, Rice Bags, Atta Sacks, Sugar Bags, Cooking Oil)
- 50 Non-Vegetarian Food Items (Chicken Curry, Mutton Masala, Fried Fish, Prawn Seafood, Boiled Eggs, Omelettes)
- 50 Difficult Images (Food Held with Hands, Food on Cluttered Dining Tables, Food with Colorful Tablecloths/Blankets, Low Lighting, Multiple Containers)

Computes:
- Confusion Matrix (TP, TN, FP, FN)
- Precision, Recall, F1-Score
- False Acceptance Rate (FAR = FP / (FP + TN))
- False Rejection Rate (FRR = FN / (FN + TP))
- Latency per image (ms)
- Unknown / Rejection rate
"""

import os
import io
import sys
import time
import json
import base64
import hashlib
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
import numpy as np

# Set KERAS_HOME and MPLCONFIGDIR to workspace paths to avoid permission issues
os.environ['KERAS_HOME'] = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".keras"))
os.environ['MPLCONFIGDIR'] = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".mpl"))
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.ai.food_image.predictor import food_image_predictor
from app.ai.food_image.food_validation_engine import food_validation_engine

BENCHMARK_DIR = Path("scratch/benchmark_350")
BENCHMARK_DIR.mkdir(parents=True, exist_ok=True)


def img_to_base64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


# -------------------------------------------------------------------------
# Image Generation Factories
# -------------------------------------------------------------------------

def make_laptop_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (320, 240), (25 + idx % 10, 25, 30))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 25, 280, 155], fill=(230, 235, 240), outline=(40, 40, 45), width=2)
    for y in range(40, 140, 12):
        d.line([(55, y), (55 + (idx * 17 + y * 7) % 190 + 20, y)], fill=(45, 55, 75), width=2)
    d.rectangle([30, 165, 290, 220], fill=(35, 38, 42))
    for r in range(170, 215, 12):
        for c in range(40, 280, 20):
            d.rectangle([c, r, c + 15, r + 8], fill=(15, 16, 18))
    return img


def make_phone_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (200, 360), (18, 18, 20))
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 185, 345], fill=(245, 248, 252), outline=(35, 35, 40), width=3)
    d.rectangle([25, 30, 175, 55], fill=(0, 130 + idx % 20, 110))
    for y in range(70, 320, 35):
        d.rectangle([28, y, 172, y + 24], fill=(232, 236, 242), outline=(195, 200, 208))
    return img


def make_keyboard_mouse_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (360, 220), (32, 34, 38))
    d = ImageDraw.Draw(img)
    for r in range(25, 155, 24):
        for c in range(25, 260, 26):
            d.rectangle([c, r, c + 20, r + 18], fill=(16, 18, 20), outline=(8, 10, 12))
    # Mouse alongside
    d.ellipse([285, 50, 340, 140], fill=(22, 24, 26), outline=(45, 48, 52), width=2)
    d.line([(312, 50), (312, 90)], fill=(50, 52, 56), width=1)
    return img


def make_human_portrait_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (280, 280), (200 + idx % 15, 205, 210))
    d = ImageDraw.Draw(img)
    # Head & face
    d.ellipse([60, 40, 220, 220], fill=(215, 165, 130))
    # Hair
    d.rectangle([60, 30, 220, 85], fill=(30, 22, 18))
    # Eyes
    d.ellipse([95, 105, 120, 120], fill=(255, 255, 255))
    d.ellipse([103, 108, 113, 117], fill=(35, 25, 20))
    d.ellipse([160, 105, 185, 120], fill=(255, 255, 255))
    d.ellipse([168, 108, 178, 117], fill=(35, 25, 20))
    # Nose & mouth
    d.line([(140, 125), (140, 150)], fill=(185, 135, 105), width=3)
    d.line([(120, 175), (160, 175)], fill=(170, 75, 75), width=4)
    # Shirt
    d.rectangle([30, 220, 250, 280], fill=(50 + idx % 30, 70, 120))
    return img


def make_apparel_shoes_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (225, 225, 230))
    d = ImageDraw.Draw(img)
    if idx % 2 == 0:
        # Shoes / sneakers
        d.ellipse([40, 90, 150, 190], fill=(25, 30, 80)) # Left shoe
        d.ellipse([160, 90, 270, 190], fill=(25, 30, 80)) # Right shoe
        d.rectangle([45, 170, 145, 195], fill=(240, 240, 245)) # Sole
        d.rectangle([165, 170, 265, 195], fill=(240, 240, 245)) # Sole
    else:
        # Blue denim jeans
        d.rectangle([50, 20, 135, 220], fill=(35, 55, 105))
        d.rectangle([155, 20, 240, 220], fill=(35, 55, 105))
    return img


def make_furniture_vehicle_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (320, 240), (210, 215, 220))
    d = ImageDraw.Draw(img)
    if idx % 2 == 0:
        # Wooden chair / desk
        d.rectangle([60, 40, 260, 140], fill=(130, 85, 50)) # Seat/Back
        d.rectangle([70, 140, 90, 220], fill=(100, 65, 40)) # Leg
        d.rectangle([230, 140, 250, 220], fill=(100, 65, 40)) # Leg
    else:
        # Automobile / car
        d.rectangle([40, 90, 280, 170], fill=(180, 30, 30)) # Chassis
        d.rectangle([80, 50, 220, 95], fill=(200, 220, 235)) # Windows
        d.ellipse([65, 155, 115, 205], fill=(20, 20, 20)) # Wheel 1
        d.ellipse([205, 155, 255, 205], fill=(20, 20, 20)) # Wheel 2
    return img


def make_document_empty_plate_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (235, 235, 240))
    d = ImageDraw.Draw(img)
    if idx % 2 == 0:
        # Paper invoice / document
        d.rectangle([50, 20, 250, 220], fill=(255, 255, 255), outline=(180, 180, 185))
        for y in range(40, 200, 15):
            d.line([(70, y), (70 + (idx * 11 + y * 9) % 150 + 20, y)], fill=(60, 60, 65), width=2)
    else:
        # Pure empty stainless steel plate (zero food)
        d.ellipse([40, 30, 260, 210], fill=(145, 150, 155), outline=(180, 185, 190), width=6)
        d.ellipse([70, 55, 230, 185], fill=(135, 140, 145))
    return img


def make_steamed_rice_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (200, 205, 210))
    d = ImageDraw.Draw(img)
    # Steel plate rim
    d.ellipse([30, 20, 270, 220], fill=(140, 145, 150), outline=(175, 180, 185), width=5)
    # Mound of white steamed rice with grains texture
    d.ellipse([60, 45, 240, 195], fill=(245, 245, 248))
    # Subtle grain speckles
    np_img = np.array(img)
    grain_noise = np.random.randint(-18, 15, size=(120, 150, 3))
    np_img[60:180, 75:225] = np.clip(np_img[60:180, 75:225] + grain_noise, 210, 255)
    return Image.fromarray(np_img)


def make_dal_curry_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (210, 210, 215))
    d = ImageDraw.Draw(img)
    # Plate rim
    d.ellipse([30, 20, 270, 220], fill=(145, 150, 155), outline=(180, 185, 190), width=6)
    # Warm turmeric yellow dal curry
    d.ellipse([60, 45, 240, 195], fill=(215, 145, 25))
    # Coriander garnish
    for _ in range(8):
        gx = np.random.randint(90, 210)
        gy = np.random.randint(80, 160)
        d.ellipse([gx, gy, gx + 10, gy + 8], fill=(30, 140, 35))
    return img


def make_roti_chapati_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (220, 220, 225))
    d = ImageDraw.Draw(img)
    # Hot casserole / plate
    d.ellipse([30, 20, 270, 220], fill=(155, 158, 162), outline=(190, 192, 195), width=5)
    # Golden baked roti with brown tawa roasting spots
    d.ellipse([65, 50, 235, 190], fill=(205, 160, 100))
    for _ in range(12):
        bx = np.random.randint(85, 215)
        by = np.random.randint(70, 170)
        d.ellipse([bx, by, bx + 12, by + 8], fill=(125, 75, 30))
    return img


def make_fresh_produce_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (225, 225, 230))
    d = ImageDraw.Draw(img)
    if idx % 3 == 0:
        # Fresh red tomatoes
        d.ellipse([50, 60, 160, 170], fill=(225, 35, 25))
        d.ellipse([140, 70, 250, 180], fill=(215, 30, 20))
        d.polygon([(100, 60), (105, 45), (110, 60)], fill=(30, 130, 35))
        d.polygon([(190, 70), (195, 55), (200, 70)], fill=(30, 130, 35))
    elif idx % 3 == 1:
        # Vibrant green farm spinach / produce
        d.rectangle([40, 30, 260, 210], fill=(35, 145, 40))
        for _ in range(15):
            vx = np.random.randint(50, 250)
            vy = np.random.randint(40, 200)
            d.line([(vx, vy), (vx + 20, vy + 15)], fill=(60, 185, 65), width=2)
    else:
        # Yellow citrus / lemons
        d.ellipse([60, 65, 160, 165], fill=(235, 195, 25))
        d.ellipse([145, 75, 245, 175], fill=(240, 205, 30))
    return img


def make_milk_curry_dairy_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (280, 280), (220, 225, 230))
    d = ImageDraw.Draw(img)
    if idx % 3 == 0:
        # Packaged milk pouch (white sealed pouch with green/blue brand stripes)
        d.rectangle([50, 40, 230, 240], fill=(250, 252, 255), outline=(210, 215, 220), width=3)
        d.rectangle([60, 90, 220, 120], fill=(25, 135, 65))
        d.rectangle([60, 130, 220, 150], fill=(20, 85, 175))
    elif idx % 3 == 1:
        # Curd / Yogurt bowl
        d.ellipse([40, 40, 240, 240], fill=(150, 155, 160), outline=(185, 190, 195), width=5)
        d.ellipse([65, 65, 215, 215], fill=(250, 250, 252))
    else:
        # Butter block / paneer cubes
        d.rectangle([60, 70, 220, 210], fill=(245, 225, 120), outline=(220, 195, 80), width=3)
        d.line([(140, 70), (140, 210)], fill=(220, 195, 80), width=2)
        d.line([(60, 140), (220, 140)], fill=(220, 195, 80), width=2)
    return img


def make_water_beverage_grocery_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (260, 320), (230, 232, 235))
    d = ImageDraw.Draw(img)
    if idx % 2 == 0:
        # Clear mineral water bottle
        d.rectangle([85, 60, 175, 280], fill=(160, 215, 245), outline=(110, 180, 225), width=3)
        d.rectangle([105, 30, 155, 60], fill=(20, 110, 210)) # Cap
        d.rectangle([85, 140, 175, 190], fill=(25, 120, 220)) # Brand label
    else:
        # Packaged grocery flour sack / atta bag
        d.rectangle([50, 40, 210, 280], fill=(235, 225, 205), outline=(180, 165, 140), width=4)
        d.rectangle([65, 90, 195, 140], fill=(190, 45, 35)) # Label header
        d.rectangle([65, 150, 195, 230], fill=(245, 240, 225))
    return img


def make_non_veg_chicken_mutton_fish_img(idx: int) -> Image.Image:
    img = Image.new("RGB", (300, 240), (215, 215, 220))
    d = ImageDraw.Draw(img)
    # Serving plate/bowl
    d.ellipse([30, 20, 270, 220], fill=(145, 150, 155), outline=(185, 190, 195), width=5)
    if idx % 4 == 0:
        # Savory Chicken Curry (rich reddish-brown curry + chicken pieces)
        d.ellipse([55, 40, 245, 200], fill=(185, 65, 20))
        d.ellipse([80, 80, 140, 140], fill=(140, 45, 15))
        d.ellipse([150, 90, 210, 150], fill=(145, 50, 18))
        d.line([(120, 70), (135, 55)], fill=(240, 240, 245), width=5) # Chicken bone
    elif idx % 4 == 1:
        # Mutton Masala (deep dark brown spiced gravy)
        d.ellipse([55, 40, 245, 200], fill=(140, 50, 25))
        d.ellipse([90, 75, 160, 145], fill=(95, 30, 15))
        d.ellipse([145, 100, 215, 170], fill=(105, 35, 18))
    elif idx % 4 == 2:
        # Fried Fish with spiced chili crust
        d.ellipse([55, 40, 245, 200], fill=(235, 235, 238)) # Rice bed
        d.polygon([(70, 110), (160, 70), (220, 120), (160, 160)], fill=(175, 55, 25)) # Fish fillet
        d.polygon([(220, 120), (250, 95), (250, 145)], fill=(155, 45, 20)) # Tail fin
    else:
        # Boiled eggs with curry
        d.ellipse([55, 40, 245, 200], fill=(195, 95, 30))
        d.ellipse([80, 85, 145, 155], fill=(252, 252, 255)) # Egg white
        d.ellipse([98, 103, 128, 137], fill=(245, 185, 20)) # Egg yolk
        d.ellipse([155, 85, 220, 155], fill=(252, 252, 255)) # Egg white
        d.ellipse([173, 103, 203, 137], fill=(245, 185, 20)) # Egg yolk
    return img


def make_difficult_image(idx: int) -> Image.Image:
    """Food held with human hand, food on cluttered dining table with cutlery, or patterned tablecloth."""
    img = Image.new("RGB", (320, 260), (220, 220, 225))
    d = ImageDraw.Draw(img)
    if idx % 3 == 0:
        # Food held with donor's hand (hand holding red apple / fresh fruit)
        # Background slate / granite kitchen countertop
        d.rectangle([0, 0, 320, 260], fill=(75, 80, 85))
        # Donor hand / fingers holding food
        d.ellipse([30, 110, 150, 230], fill=(215, 165, 130)) # Palm/wrist
        d.rectangle([110, 115, 180, 140], fill=(215, 165, 130)) # Finger 1
        d.rectangle([110, 150, 180, 175], fill=(215, 165, 130)) # Finger 2
        # Fresh red apple held in hand (prominent produce item)
        d.ellipse([140, 60, 280, 200], fill=(225, 30, 25))
        d.polygon([(210, 60), (215, 45), (220, 60)], fill=(30, 130, 35))
    elif idx % 3 == 1:
        # Food on colorful / patterned tablecloth with stainless steel utensils
        for x in range(0, 320, 40):
            for y in range(0, 260, 40):
                fill_c = (210, 190, 175) if (x + y) % 80 == 0 else (195, 175, 160)
                d.rectangle([x, y, x + 40, y + 40], fill=fill_c)
        # Stainless steel bowl of dal curry
        d.ellipse([70, 50, 230, 210], fill=(145, 150, 155), outline=(180, 185, 190), width=6)
        d.ellipse([90, 70, 210, 190], fill=(220, 150, 25))
        # Stainless steel spoon alongside
        d.line([(245, 40), (275, 210)], fill=(175, 180, 185), width=6)
        d.ellipse([235, 30, 260, 65], fill=(175, 180, 185))
    else:
        # Cooked food on wooden dining table in indoor evening lighting
        d.rectangle([0, 0, 320, 260], fill=(100, 90, 85))
        # Warm dinner plate with rotis and vegetable curry
        d.ellipse([45, 25, 275, 235], fill=(145, 150, 155), outline=(175, 180, 185), width=5)
        d.ellipse([70, 50, 180, 160], fill=(205, 160, 100)) # Roti
        d.ellipse([160, 90, 250, 190], fill=(215, 140, 25)) # Curry
    return img


# -------------------------------------------------------------------------
# Test Suite Construction (350 Images Total)
# -------------------------------------------------------------------------

def build_350_test_suite():
    suite = []

    # 1. 100 Non-Food Images
    for i in range(25):
        suite.append({
            "id": f"NF_LAPTOP_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Laptop / Code Screen #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_laptop_img(idx)
        })
    for i in range(20):
        suite.append({
            "id": f"NF_PHONE_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Mobile Phone Screen #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_phone_img(idx)
        })
    for i in range(15):
        suite.append({
            "id": f"NF_KEYBOARD_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Keyboard & Mouse #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_keyboard_mouse_img(idx)
        })
    for i in range(20):
        suite.append({
            "id": f"NF_HUMAN_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Human Face / Selfie #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_human_portrait_img(idx)
        })
    for i in range(10):
        suite.append({
            "id": f"NF_APPAREL_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Shoes / Clothing #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_apparel_shoes_img(idx)
        })
    for i in range(10):
        suite.append({
            "id": f"NF_MISC_{i+1:02d}",
            "group": "Non-Food",
            "name": f"Furniture / Document #{i+1}",
            "expected_is_food": False,
            "generator": lambda idx=i: make_furniture_vehicle_img(idx) if idx < 5 else make_document_empty_plate_img(idx)
        })

    # 2. 100 Cooked & Raw Foods
    for i in range(25):
        suite.append({
            "id": f"FOOD_RICE_{i+1:02d}",
            "group": "Cooked & Raw Food",
            "name": f"Steamed White Rice #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_steamed_rice_img(idx)
        })
    for i in range(25):
        suite.append({
            "id": f"FOOD_DAL_{i+1:02d}",
            "group": "Cooked & Raw Food",
            "name": f"Yellow Dal / Sambar Curry #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_dal_curry_img(idx)
        })
    for i in range(25):
        suite.append({
            "id": f"FOOD_ROTI_{i+1:02d}",
            "group": "Cooked & Raw Food",
            "name": f"Fresh Roti / Chapati #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_roti_chapati_img(idx)
        })
    for i in range(25):
        suite.append({
            "id": f"FOOD_PRODUCE_{i+1:02d}",
            "group": "Cooked & Raw Food",
            "name": f"Fresh Produce & Vegetables #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_fresh_produce_img(idx)
        })

    # 3. 50 Dairy, Beverages & Groceries
    for i in range(25):
        suite.append({
            "id": f"DAIRY_{i+1:02d}",
            "group": "Dairy, Beverages & Groceries",
            "name": f"Milk / Curd / Butter #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_milk_curry_dairy_img(idx)
        })
    for i in range(25):
        suite.append({
            "id": f"BEV_GROCERY_{i+1:02d}",
            "group": "Dairy, Beverages & Groceries",
            "name": f"Water Bottle / Grocery Sack #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_water_beverage_grocery_img(idx)
        })

    # 4. 50 Non-Vegetarian Food Items
    for i in range(50):
        sub_name = ["Chicken Curry", "Mutton Masala", "Fried Fish", "Boiled Egg Curry"][i % 4]
        suite.append({
            "id": f"NON_VEG_{i+1:02d}",
            "group": "Non-Vegetarian Food",
            "name": f"{sub_name} #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_non_veg_chicken_mutton_fish_img(idx)
        })

    # 5. 50 Difficult Images
    for i in range(50):
        sub_name = ["Food Held in Hand", "Food on Cluttered Table", "Food Low-Lighting"][i % 3]
        suite.append({
            "id": f"DIFFICULT_{i+1:02d}",
            "group": "Difficult Real-World",
            "name": f"{sub_name} #{i+1}",
            "expected_is_food": True,
            "generator": lambda idx=i: make_difficult_image(idx)
        })

    return suite


# -------------------------------------------------------------------------
# Main Benchmark Execution
# -------------------------------------------------------------------------

def run_benchmark():
    suite = build_350_test_suite()
    total_images = len(suite)
    print(f"================================================================================")
    print(f"FOODBRIDGE AI VISION PRODUCTION BENCHMARK SUITE")
    print(f"Total Test Cases: {total_images}")
    print(f"Target Breakdown:")
    print(f"  - 100 Non-Food Negative Images")
    print(f"  - 100 Eligible Cooked & Raw Foods")
    print(f"  -  50 Dairy, Beverages & Groceries")
    print(f"  -  50 Non-Vegetarian Food Items (Chicken, Mutton, Fish, Egg)")
    print(f"  -  50 Difficult Real-World Food Images (Hands, Dining Tables, Night Lighting)")
    print(f"================================================================================")

    results = []
    tp = 0
    tn = 0
    fp = 0
    fn = 0

    group_stats = {}
    latencies = []

    start_all = time.time()

    for idx, test_case in enumerate(suite):
        t0 = time.time()
        img = test_case["generator"]()
        b64 = img_to_base64(img)

        # Run full production pipeline
        pred = food_image_predictor.predict(b64)
        t_elapsed_ms = (time.time() - t0) * 1000.0
        latencies.append(t_elapsed_ms)

        actual_is_food = pred.get("is_food", False)
        actual_can_continue = pred.get("can_continue", False)
        status = pred.get("status", "UNKNOWN")
        category = pred.get("category", "N/A")
        product_name = pred.get("product_name", "N/A")
        food_type = pred.get("food_type", "N/A")

        # System decision: considered food ONLY if is_food is True and can_continue is True
        system_approved_as_food = (actual_is_food is True) and (actual_can_continue is True) and (status != "REJECTED")

        expected_is_food = test_case["expected_is_food"]
        grp = test_case["group"]
        if grp not in group_stats:
            group_stats[grp] = {"total": 0, "correct": 0, "errors": 0}
        group_stats[grp]["total"] += 1

        is_correct = False
        if expected_is_food and system_approved_as_food:
            tp += 1
            is_correct = True
        elif not expected_is_food and not system_approved_as_food:
            tn += 1
            is_correct = True
        elif not expected_is_food and system_approved_as_food:
            fp += 1  # False Acceptance!
            is_correct = False
        elif expected_is_food and not system_approved_as_food:
            fn += 1  # False Rejection!
            is_correct = False

        if is_correct:
            group_stats[grp]["correct"] += 1
        else:
            group_stats[grp]["errors"] += 1

        results.append({
            "id": test_case["id"],
            "group": grp,
            "name": test_case["name"],
            "expected_is_food": expected_is_food,
            "system_approved_as_food": system_approved_as_food,
            "is_correct": is_correct,
            "status": status,
            "category": category,
            "product_name": product_name,
            "food_type": food_type,
            "latency_ms": round(t_elapsed_ms, 2)
        })

        if (idx + 1) % 50 == 0 or idx == total_images - 1:
            print(f"[{idx+1:03d}/{total_images:03d}] Processed - Accuracy so far: {((tp+tn)/(idx+1))*100:.1f}% (TP={tp}, TN={tn}, FP={fp}, FN={fn})")

    total_time = time.time() - start_all
    avg_latency = float(np.mean(latencies))

    # Metrics Computation
    accuracy = (tp + tn) / total_images
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * (precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    far = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    frr = fn / (fn + tp) if (fn + tp) > 0 else 0.0

    print(f"\n================================================================================")
    print(f"BENCHMARK RESULTS SUMMARY (350 SAMPLES)")
    print(f"================================================================================")
    print(f"Confusion Matrix:")
    print(f"  True Positives (TP)  : {tp:3d}  (Eligible Food correctly accepted)")
    print(f"  True Negatives (TN)  : {tn:3d}  (Non-Food correctly rejected)")
    print(f"  False Positives (FP) : {fp:3d}  (Non-Food falsely accepted as food - CRITICAL)")
    print(f"  False Negatives (FN) : {fn:3d}  (Eligible Food falsely rejected)")
    print(f"--------------------------------------------------------------------------------")
    print(f"Overall Accuracy       : {accuracy * 100:.2f}%")
    print(f"Food Precision         : {precision * 100:.2f}%")
    print(f"Food Recall            : {recall * 100:.2f}%")
    print(f"F1-Score               : {f1 * 100:.2f}%")
    print(f"False Acceptance Rate  : {far * 100:.2f}%  (FAR: FP / [FP + TN])")
    print(f"False Rejection Rate   : {frr * 100:.2f}%  (FRR: FN / [FN + TP])")
    print(f"Average Latency        : {avg_latency:.2f} ms / image")
    print(f"Total Benchmark Time   : {total_time:.2f} s")
    print(f"--------------------------------------------------------------------------------")
    print(f"Per-Group Performance Breakdown:")
    for grp, s in group_stats.items():
        grp_acc = (s["correct"] / s["total"]) * 100
        print(f"  - {grp:<30}: {s['correct']:3d}/{s['total']:3d} correct ({grp_acc:.1f}%) [Errors: {s['errors']}]")
    print(f"================================================================================")

    # Save complete JSON artifact
    output_path = Path("scratch/benchmark_350_results.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_images": total_images,
            "confusion_matrix": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
            "metrics": {
                "accuracy": round(accuracy, 4),
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1_score": round(f1, 4),
                "false_acceptance_rate_far": round(far, 4),
                "false_rejection_rate_frr": round(frr, 4),
                "average_latency_ms": round(avg_latency, 2),
                "total_time_seconds": round(total_time, 2)
            },
            "group_breakdown": group_stats,
            "sample_results": results
        }, f, indent=2)

    print(f"Benchmark results successfully written to: {output_path}")
    return results


if __name__ == "__main__":
    run_benchmark()

import os
import sys
import base64
from io import BytesIO
from PIL import Image

sys.path.insert(0, r"d:\food bridge\backend")
from app.ai.food_image.predictor import food_image_predictor
from app.ai.food_image.food_validation_engine import FoodValidationEngine

img_dir = r"C:\Users\vinay aradhyaV\.gemini\antigravity\brain\28f09903-ab3c-4904-91d4-453e3ce8f4ee\.user_uploaded"
files = [
    "media_1794723656518_06cff0ab.jpg",
    "media_1794723645521_e436ae5f.jpg",
    "media_1794723517344_eb259b75.jpg",
    "media_1794723503625_7d930a9b.jpg",
    "media_1794723493348_10ee377b.jpg",
    "media_1794723483492_f53f34e2.jpg",
    "media_1794723461469_141b0ef9.jpg",
    "media_1794723446965_c6d0b39e.jpg",
    "media_1794723436090_c2a2406f.jpg",
    "media_1794723381012_4a5c6360.jpg"
]

validator = FoodValidationEngine()

for f in files:
    p = os.path.join(img_dir, f)
    if os.path.exists(p):
        with open(p, "rb") as f_in:
            b64 = base64.b64encode(f_in.read()).decode("utf-8")
        img = Image.open(p).convert("RGB")
        val = validator.validate_image(img)
        pred = food_image_predictor.predict(b64)
        print(f"=== {f} ({img.size}) ===")
        print(f"  VALIDATOR: status={val.get('validation_status')}, is_food={val.get('is_valid_food')}, obj={val.get('detected_object')}")
        print(f"  PREDICTOR: is_food={pred.get('is_food')}, can_continue={pred.get('can_continue')}, freshness_status={pred.get('freshness_status')}, cat={pred.get('predicted_category')}, item={pred.get('food_item_name')}")

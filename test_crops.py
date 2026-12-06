import os, sys
sys.path.insert(0, r"d:\food bridge\backend")
from PIL import Image
from app.ai.food_image.food_validation_engine import FoodValidationEngine
from app.ai.food_image.predictor import food_image_predictor

validator = FoodValidationEngine()
for f in sorted(os.listdir(r"d:\food bridge\backend")):
    if f.startswith("crop_media_"):
        p = os.path.join(r"d:\food bridge\backend", f)
        img = Image.open(p).convert("RGB")
        val = validator.validate_image(img)
        print(f"{f}: is_food={val.get('is_valid_food')}, status={val.get('validation_status')}, obj={val.get('detected_object')}")

import os, sys
sys.path.insert(0, r"d:\food bridge\backend")
from app.ai.food_image.predictor import food_image_predictor

for f in sorted(os.listdir(r"d:\food bridge\backend")):
    if f.startswith("crop_media_1794723"):
        p = os.path.join(r"d:\food bridge\backend", f)
        res = food_image_predictor.predict(p)
        print(f"{f}: is_food={res.get('is_food')}, status={res.get('status')}, item={res.get('food_item_name')}, can_continue={res.get('can_continue')}")

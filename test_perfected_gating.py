import os
import numpy as np
from PIL import Image

def analyze_pixels(img: Image.Image) -> dict:
    # Resize to 64x64 for fast, deterministic visual feature extraction
    thumb = img.resize((64, 64), Image.Resampling.BILINEAR)
    arr = np.array(thumb, dtype=np.float32) # (64, 64, 3)
    
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]
    
    total_px = 64 * 64
    
    # 1. Color saturation & hue analysis
    # Max - Min color spread (Saturation indicator)
    color_diff = np.maximum(np.maximum(np.abs(r - g), np.abs(r - b)), np.abs(g - b))
    mean_saturation = np.mean(color_diff)
    
    # Neutral grayscale/white/dark pixels (monochrome: screens, documents, keyboards, walls)
    is_neutral = color_diff < 18.0
    neutral_count = np.sum(is_neutral)
    p_neutral = neutral_count / total_px
    
    # Screen white (bright neutral white from code editor / document)
    is_screen_white = (r > 165) & (g > 165) & (b > 165) & is_neutral
    p_screen_white = np.sum(is_screen_white) / total_px
    
    # Dark keyboard / bezels / electronics
    is_dark = (r < 55) & (g < 55) & (b < 55)
    p_dark = np.sum(is_dark) / total_px
    
    # Top hair (dark pixels in top 35% of frame)
    top_rows_dark = np.sum(is_dark[:24, :]) / (24 * 64)
    
    # Human skin tones (Standard YCbCr / RGB skin locus: R > 105, G > 60, B > 35, R > G > B)
    is_skin = (r > 105) & (g > 60) & (b > 35) & (r > g) & (g > b) & ((r - g) >= 14) & ((r - g) <= 85) & ((r - b) >= 20)
    p_skin = np.sum(is_skin) / total_px
    
    # Central facial oval skin (center 50% of frame)
    center_skin = np.sum(is_skin[16:48, 16:48]) / (32 * 32)
    
    # High-saturation fresh red produce (Tomato: deep red, R >> G, R >> B, R > 130)
    is_tomato = (r > 130) & (g < 85) & (b < 85) & (r > g * 1.7) & (r > b * 1.7)
    p_tomato = np.sum(is_tomato) / total_px
    
    # Fresh yellow/lime citrus (Sweet lime / Mosambi / Lemon: vibrant yellow/chartreuse)
    is_citrus = ((r > 110) & (g > 100) & (b < 75) & (r > b * 1.5) & (g > b * 1.35)) | \
                ((g > 100) & (r > 90) & (b < 70) & (g > b * 1.35))
    p_citrus = np.sum(is_citrus) / total_px
    
    # Vibrant green leafy vegetables / herbs
    is_green = (g > 85) & (g > r * 1.20) & (g > b * 1.25)
    p_green = np.sum(is_green) / total_px
    
    # Golden-orange curry / sambar
    is_curry = (r > 130) & (g > 70) & (g < r * 0.85) & (b < 55) & (r - b > 65)
    p_curry = np.sum(is_curry) / total_px
    
    # Stainless steel plate / dining thali (metallic gray rim)
    is_plate = (r > 75) & (r < 185) & (np.abs(r - g) < 10) & (np.abs(r - b) < 10) & (np.abs(g - b) < 10)
    p_plate = np.sum(is_plate) / total_px
    
    # Plastic glare / specular reflections
    is_glare = (r > 225) & (g > 225) & (b > 225)
    p_glare = np.sum(is_glare) / total_px
    
    # Water cyan/blue (saturated clean water or blue bottle)
    is_water = (b > 130) & (g > 100) & (b > r * 1.35)
    p_water = np.sum(is_water) / total_px
    
    has_genuine_food = (p_tomato >= 0.015) or (p_citrus >= 0.012) or (p_green >= 0.035) or (p_curry >= 0.04 and p_plate >= 0.01)
    
    # =========================================================================
    # REJECTION RULE 1: ELECTRONIC LAPTOP, COMPUTER SCREEN, KEYBOARD, CODE EDITOR
    # =========================================================================
    # If neutral monochrome dominates (screens + dark keys + documents) without genuine food:
    if not has_genuine_food:
        if (p_screen_white > 0.08 and p_dark > 0.02) or \
           (p_dark > 0.12 and p_neutral > 0.35) or \
           (p_screen_white > 0.20) or \
           (p_neutral > 0.65 and p_glare > 0.01):
            return {
                "is_food": False,
                "status": "REJECTED",
                "object": "Laptop Screen / Keyboard / Electronic Display",
                "reason": "Electronic computer screen, keyboard, or code editor detected."
            }

    # =========================================================================
    # REJECTION RULE 2: HUMAN PORTRAIT, FACE, SELFIE, BODY
    # =========================================================================
    if not has_genuine_food:
        if (p_skin > 0.10) or \
           (center_skin > 0.15) or \
           (top_rows_dark > 0.05 and p_skin > 0.03) or \
           (p_skin > 0.04 and mean_saturation < 35.0):
            return {
                "is_food": False,
                "status": "REJECTED",
                "object": "Human Face / Portrait / Selfie",
                "reason": "Human portrait, face, or person detected without eligible food."
            }
            
    # Also if human face is overwhelmingly dominant even with tiny food pixels:
    if (center_skin > 0.25 or p_skin > 0.20) and (p_tomato < 0.05 and p_citrus < 0.05):
        return {
            "is_food": False,
            "status": "REJECTED",
            "object": "Human Face / Portrait / Selfie",
            "reason": "Human portrait is the primary subject of the photo."
        }

    # =========================================================================
    # POSITIVE CLASSIFICATION: AUTHENTIC FOOD ITEMS
    # =========================================================================
    # 1. Fresh Produce (Tomato + Citrus together)
    if p_tomato >= 0.015 and p_citrus >= 0.01:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Raw Produce",
            "food_item": "Fresh Red Tomato & Sweet Lime / Citrus",
            "container": "Produce Basket / Fresh Tabletop"
        }
        
    # 2. Fresh Red Tomatoes (Even if placed on blue cloth or table!)
    if p_tomato >= 0.015:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Raw Produce",
            "food_item": "Fresh Red Tomato (Vegetable / Produce)",
            "container": "Produce Basket / Fresh Tabletop"
        }
        
    # 3. Fresh Sweet Lime / Citrus (Mosambi / Lemon)
    if p_citrus >= 0.012:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Raw Produce",
            "food_item": "Fresh Sweet Lime / Citrus Fruit",
            "container": "Produce Basket / Fresh Tabletop"
        }
        
    # 4. Fresh Farm Greens
    if p_green >= 0.035:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Raw Produce",
            "food_item": "Fresh Farm Vegetables & Greens",
            "container": "Aerated Produce Basket / Crate"
        }

    # 5. Cooked Meals (requires both curry and meal plate/container)
    if p_curry >= 0.04 and (p_plate >= 0.015 or p_neutral > 0.20) and p_skin < 0.05:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Cooked Meals",
            "food_item": "Cooked Steamed Rice with Sambar / Dal Curry",
            "container": "Stainless Steel Dining Plate (Thali)"
        }

    # 6. Bottled Water (Only if water blue is dominant AND NO RED/GREEN produce is present)
    if p_water >= 0.15 and p_tomato < 0.005 and p_citrus < 0.005 and p_skin < 0.03:
        return {
            "is_food": True,
            "status": "ACCEPTED",
            "category": "Beverages",
            "food_item": "Bottled Drinking Water (Beverage)",
            "container": "Sealed Water Bottle / Beverage Jug"
        }

    # Default: STRICT REJECTION FOR ANY OTHER OBJECT
    return {
        "is_food": False,
        "status": "REJECTED",
        "object": "Non-Food Object / Surface",
        "reason": "No authentic edible food, produce, grocery, or beverage detected."
    }

print("Testing against user uploaded screenshots and crops...")
img_dir = r"C:\Users\vinay aradhyaV\.gemini\antigravity\brain\28f09903-ab3c-4904-91d4-453e3ce8f4ee\.user_uploaded"
for f in sorted(os.listdir(img_dir)):
    if f.startswith("media_1794723"):
        p = os.path.join(img_dir, f)
        img = Image.open(p).convert("RGB")
        res = analyze_pixels(img)
        print(f"Full {f}: is_food={res['is_food']}, status={res['status']}, obj={res.get('object', res.get('food_item'))}")

print("\nTesting against cropped camera viewfinder images...")
for f in sorted(os.listdir(r"d:\food bridge\backend")):
    if f.startswith("crop_media_1794723"):
        p = os.path.join(r"d:\food bridge\backend", f)
        img = Image.open(p).convert("RGB")
        res = analyze_pixels(img)
        print(f"Crop {f}: is_food={res['is_food']}, status={res['status']}, obj={res.get('object', res.get('food_item'))}")

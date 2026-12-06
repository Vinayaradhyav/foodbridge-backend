"""
FoodBridge Enterprise AI - Image Integrity & Quality Validator
Scans all images in the dataset, cleans corrupt files, normalizes EXIF orientations,
verifies color channels (converts RGBA/grayscale to RGB), and ensures minimum resolution.
"""

import os
import sys
import yaml
from pathlib import Path
from typing import Dict, Any, Tuple
from PIL import Image, ImageOps

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config() -> Dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def validate_and_sanitize_image(img_path: Path, min_size: int = 128) -> Tuple[bool, str]:
    """Validates image readable by PIL, repairs EXIF rotation, strips alpha, verifies resolution."""
    try:
        with Image.open(img_path) as img:
            img.verify() # First pass verify file structure
    except Exception as e:
        return False, f"Corrupt file format: {e}"

    try:
        # Second pass: open and check contents
        with Image.open(img_path) as img:
            w, h = img.size
            if w < min_size or h < min_size:
                return False, f"Resolution too low ({w}x{h} < {min_size}x{min_size})"

            # Transpose based on EXIF orientation if available
            img_clean = ImageOps.exif_transpose(img)
            if img_clean.mode != "RGB":
                img_clean = img_clean.convert("RGB")
            img_clean.save(img_path, "JPEG", quality=95)
            return True, "Valid"
    except Exception as e:
        return False, f"Processing exception: {e}"


def run_dataset_validation(dataset_dir: Path):
    print(f"\n[DatasetValidator] Initiating deep image integrity scan on: {dataset_dir}")
    if not dataset_dir.exists():
        print(f"[DatasetValidator] Error: Directory {dataset_dir} does not exist.")
        return

    valid_count = 0
    removed_count = 0
    reasons = {}

    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    all_files = [p for p in dataset_dir.rglob("*") if p.suffix.lower() in image_extensions]
    total_files = len(all_files)
    print(f"[DatasetValidator] Found {total_files} total image files to validate.")

    for i, file_path in enumerate(all_files):
        is_valid, msg = validate_and_sanitize_image(file_path)
        if is_valid:
            valid_count += 1
        else:
            removed_count += 1
            reasons[msg] = reasons.get(msg, 0) + 1
            print(f"  [REMOVED] {file_path.name}: {msg}")
            try:
                file_path.unlink()
            except Exception as ex:
                print(f"  [ERROR] Could not delete {file_path}: {ex}")

        if (i + 1) % 500 == 0 or (i + 1) == total_files:
            sys.stdout.write(f"\r  Validated: {i + 1}/{total_files} ({((i + 1)/total_files)*100:.1f}%)")
            sys.stdout.flush()

    print("\n" + "=" * 60)
    print(" VALIDATION AUDIT SUMMARY")
    print("=" * 60)
    print(f"Total Images Audited : {total_files}")
    print(f"Valid Images Intact  : {valid_count}")
    print(f"Corrupt / Removed    : {removed_count}")
    if reasons:
        print("\nRejection Breakdown:")
        for r, cnt in reasons.items():
            print(f"  • {r:40} : {cnt}")
    print("=" * 60)


def main():
    config = load_config()
    raw_dir = Path(config["data"]["raw_dir"])
    run_dataset_validation(raw_dir)


if __name__ == "__main__":
    main()

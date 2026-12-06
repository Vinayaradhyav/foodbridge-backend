"""
FoodBridge Enterprise AI - Deduplication & Perceptual Hashing Engine
Computes MD5 exact hashes and difference/perceptual hashes (dHash) to eliminate
identical duplicates and near-duplicate copies across training splits.
"""

import os
import sys
import hashlib
import yaml
from pathlib import Path
from typing import Dict, Any, List, Set
from PIL import Image

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config() -> Dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def calculate_md5(file_path: Path) -> str:
    """Calculates standard MD5 checksum."""
    h = hashlib.md5()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def calculate_dhash(image_path: Path, hash_size: int = 8) -> int:
    """
    Computes difference hash (dHash):
    Resizes image to (hash_size + 1, hash_size), converts to grayscale,
    and computes relative horizontal gradient bits.
    """
    try:
        with Image.open(image_path) as img:
            img = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            pixels = list(img.getdata())

            difference = []
            for row in range(hash_size):
                for col in range(hash_size):
                    pixel_left = pixels[row * (hash_size + 1) + col]
                    pixel_right = pixels[row * (hash_size + 1) + col + 1]
                    difference.append(pixel_left > pixel_right)

            decimal_value = 0
            for index, value in enumerate(difference):
                if value:
                    decimal_value += 2 ** index
            return decimal_value
    except Exception:
        return 0


def hamming_distance(hash1: int, hash2: int) -> int:
    """Calculates bitwise Hamming distance between two integer hashes."""
    x = hash1 ^ hash2
    return bin(x).count("1")


def run_deduplication(target_dir: Path, max_hamming_distance: int = 2):
    print(f"\n[DuplicateDetector] Scanning {target_dir} for duplicates...")
    if not target_dir.exists():
        print(f"[DuplicateDetector] Directory {target_dir} does not exist.")
        return

    md5_seen: Dict[str, Path] = {}
    dhash_seen: Dict[int, Path] = {}
    exact_duplicates = 0
    near_duplicates = 0

    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    all_files = [p for p in target_dir.rglob("*") if p.suffix.lower() in image_extensions]
    total_files = len(all_files)
    print(f"[DuplicateDetector] Analyzing {total_files} images...")

    for i, file_path in enumerate(all_files):
        # 1. Exact MD5 check
        file_md5 = calculate_md5(file_path)
        if file_md5 in md5_seen:
            exact_duplicates += 1
            print(f"  [EXACT DUPLICATE] {file_path.name} == {md5_seen[file_md5].name} -> Deleting")
            try:
                file_path.unlink()
            except Exception as e:
                print(f"  Error deleting: {e}")
            continue
        else:
            md5_seen[file_md5] = file_path

        # 2. Perceptual dHash check
        file_dhash = calculate_dhash(file_path)
        if file_dhash != 0:
            is_near_dup = False
            for seen_hash, orig_path in dhash_seen.items():
                if hamming_distance(file_dhash, seen_hash) <= max_hamming_distance:
                    is_near_dup = True
                    near_duplicates += 1
                    print(f"  [NEAR DUPLICATE] {file_path.name} ≈ {orig_path.name} -> Deleting")
                    try:
                        file_path.unlink()
                    except Exception as e:
                        print(f"  Error deleting: {e}")
                    break
            if not is_near_dup:
                dhash_seen[file_dhash] = file_path

        if (i + 1) % 500 == 0 or (i + 1) == total_files:
            sys.stdout.write(f"\r  Scanned: {i + 1}/{total_files} ({((i + 1)/total_files)*100:.1f}%)")
            sys.stdout.flush()

    print("\n" + "=" * 60)
    print(" DEDUPLICATION AUDIT SUMMARY")
    print("=" * 60)
    print(f"Total Unique Images Retained : {len(md5_seen) - exact_duplicates - near_duplicates}")
    print(f"Exact Byte Duplicates Removed: {exact_duplicates}")
    print(f"Near-Duplicates Removed (pHash): {near_duplicates}")
    print("=" * 60)


def main():
    config = load_config()
    raw_dir = Path(config["data"]["raw_dir"])
    run_deduplication(raw_dir)


if __name__ == "__main__":
    main()

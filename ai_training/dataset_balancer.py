"""
FoodBridge Enterprise AI - Dataset Balancer & Stratified Split Generator
Partitions verified dataset into balanced target distributions and creates
deterministic Train (80%), Validation (10%), and Test (10%) splits.
"""

import os
import sys
import yaml
import random
import shutil
from pathlib import Path
from typing import Dict, Any, List

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config() -> Dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def create_stratified_splits():
    config = load_config()
    raw_dir = Path(config["data"]["raw_dir"])
    splits_dir = Path(config["data"]["splits_dir"])
    train_pct = config["data"]["train_split"]
    val_pct = config["data"]["val_split"]
    test_pct = config["data"]["test_split"]
    seed = config["data"]["seed"]
    random.seed(seed)

    print("=" * 70)
    print(" FOODBRIDGE AI - DATASET BALANCER & SPLIT GENERATOR")
    print(f" Train: {train_pct*100:.0f}% | Val: {val_pct*100:.0f}% | Test: {test_pct*100:.0f}% | Seed: {seed}")
    print("=" * 70)

    for split in ["train", "val", "test"]:
        (splits_dir / split).mkdir(parents=True, exist_ok=True)

    summary = []
    target_dist = config["classes"]["target_distribution"]

    for class_name, target_count in target_dist.items():
        src_class_dir = raw_dir / class_name
        if not src_class_dir.exists():
            src_class_dir.mkdir(parents=True, exist_ok=True)

        images = [p for p in src_class_dir.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}]
        random.shuffle(images)

        # Cap at target count if more exist
        selected_images = images[:target_count]
        total_selected = len(selected_images)

        train_end = int(total_selected * train_pct)
        val_end = train_end + int(total_selected * val_pct)

        train_set = selected_images[:train_end]
        val_set = selected_images[train_end:val_end]
        test_set = selected_images[val_end:]

        # Create subfolders in splits
        for split_name, split_files in [("train", train_set), ("val", val_set), ("test", test_set)]:
            dest_dir = splits_dir / split_name / class_name
            dest_dir.mkdir(parents=True, exist_ok=True)
            for file_path in split_files:
                dest_file = dest_dir / file_path.name
                if not dest_file.exists():
                    shutil.copy2(file_path, dest_file)

        summary.append({
            "class": class_name,
            "target": target_count,
            "available": len(images),
            "train": len(train_set),
            "val": len(val_set),
            "test": len(test_set)
        })

    # Print Formatted Report Table
    print(f"\n{'Class Name':32} | {'Target':8} | {'Available':9} | {'Train':7} | {'Val':5} | {'Test':5}")
    print("-" * 76)
    tot_target = tot_avail = tot_train = tot_val = tot_test = 0
    for row in summary:
        print(f"{row['class']:32} | {row['target']:8,d} | {row['available']:9,d} | {row['train']:7,d} | {row['val']:5,d} | {row['test']:5,d}")
        tot_target += row['target']
        tot_avail += row['available']
        tot_train += row['train']
        tot_val += row['val']
        tot_test += row['test']
    print("-" * 76)
    print(f"{'TOTAL':32} | {tot_target:8,d} | {tot_avail:9,d} | {tot_train:7,d} | {tot_val:5,d} | {tot_test:5,d}")
    print("\n[DatasetBalancer] Stratified split generation complete in:", splits_dir)


def main():
    create_stratified_splits()


if __name__ == "__main__":
    main()

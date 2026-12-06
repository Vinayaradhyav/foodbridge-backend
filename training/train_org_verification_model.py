"""
Food-Bridge AI Organization Verification Model Trainer.
Generates a 6,000-sample multi-profile credential dataset and trains a
calibrated RandomForestClassifier to predict organization legitimacy probability
from 12 structural, linguistic, telecom, geographic, and operational features.
"""

import os
import json
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, classification_report, roc_auc_score

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(BASE_DIR, "models", "verification")
DATA_DIR = os.path.join(BASE_DIR, "data")

FEATURE_COLS = [
    "reg_id_official_match",   # 1 if matches DARPAN / State / 12A / 80G / FCRA / CSR regex, else 0
    "reg_id_len",              # Length of registration ID string
    "reg_id_unique_ratio",     # Unique chars / len (detects repeating chars like 'hhh22677' or '111111')
    "org_name_word_count",     # Number of words in organization name
    "org_has_relief_keyword",  # 1 if charity/ngo/trust/foundation/shelter/kitchen/relief keyword present
    "signatory_word_count",    # Words in authorized signatory name (>=2 expected)
    "phone_valid_indian",      # 1 if starts with 6/7/8/9 and 10 digits
    "phone_unique_digits",     # Distinct digits in 10-digit phone (rejects 9700097000 = 3 unique)
    "email_domain_valid",      # 1 if non-disposable, realistic domain (>= 4 char SLD)
    "has_valid_6digit_pin",    # 1 if valid 6-digit Indian PIN code present
    "address_word_count",      # Multi-part street/area/city tokens
    "fleet_per_100_meals",     # Vehicles per 100 daily meals (detects 10 vans for 90 meals)
]


def generate_verification_dataset(n_samples: int = 6000) -> pd.DataFrame:
    rng = np.random.default_rng(42)

    n_legit = int(n_samples * 0.50)       # 3,000 verified/legitimate NGOs & relief orgs
    n_grassroots = int(n_samples * 0.20)  # 1,200 borderline grassroots (valid but partial)
    n_suspicious = n_samples - n_legit - n_grassroots  # 1,800 fake/spoof/gibberish

    # 1. Legitimate Established NGOs / Trusts (Label = 1)
    legit_df = pd.DataFrame({
        "reg_id_official_match": rng.choice([1, 0], n_legit, p=[0.88, 0.12]),
        "reg_id_len": rng.integers(10, 20, n_legit),
        "reg_id_unique_ratio": rng.uniform(0.55, 0.95, n_legit),
        "org_name_word_count": rng.integers(2, 6, n_legit),
        "org_has_relief_keyword": rng.choice([1, 0], n_legit, p=[0.85, 0.15]),
        "signatory_word_count": rng.choice([2, 3, 1], n_legit, p=[0.75, 0.20, 0.05]),
        "phone_valid_indian": np.ones(n_legit, dtype=int),
        "phone_unique_digits": rng.integers(6, 10, n_legit),
        "email_domain_valid": rng.choice([1, 0], n_legit, p=[0.96, 0.04]),
        "has_valid_6digit_pin": rng.choice([1, 0], n_legit, p=[0.92, 0.08]),
        "address_word_count": rng.integers(4, 10, n_legit),
        "fleet_per_100_meals": rng.uniform(0.1, 1.5, n_legit),
        "is_legitimate": 1,
    })

    # 2. Grassroots / Borderline Small Charities (Label = 1, lower feature scores -> 65-80 range)
    grass_df = pd.DataFrame({
        "reg_id_official_match": rng.choice([1, 0], n_grassroots, p=[0.35, 0.65]),
        "reg_id_len": rng.integers(6, 14, n_grassroots),
        "reg_id_unique_ratio": rng.uniform(0.50, 0.85, n_grassroots),
        "org_name_word_count": rng.integers(1, 4, n_grassroots),
        "org_has_relief_keyword": rng.choice([1, 0], n_grassroots, p=[0.60, 0.40]),
        "signatory_word_count": rng.choice([1, 2], n_grassroots, p=[0.35, 0.65]),
        "phone_valid_indian": rng.choice([1, 0], n_grassroots, p=[0.90, 0.10]),
        "phone_unique_digits": rng.integers(5, 9, n_grassroots),
        "email_domain_valid": rng.choice([1, 0], n_grassroots, p=[0.80, 0.20]),
        "has_valid_6digit_pin": rng.choice([1, 0], n_grassroots, p=[0.70, 0.30]),
        "address_word_count": rng.integers(2, 6, n_grassroots),
        "fleet_per_100_meals": rng.uniform(0.2, 2.5, n_grassroots),
        "is_legitimate": 1,
    })

    # 3. Suspicious / Spoofed / Gibberish / Incomplete Profiles (Label = 0)
    fake_df = pd.DataFrame({
        "reg_id_official_match": rng.choice([0, 1], n_suspicious, p=[0.96, 0.04]),
        "reg_id_len": rng.integers(0, 10, n_suspicious),
        "reg_id_unique_ratio": rng.uniform(0.15, 0.65, n_suspicious),
        "org_name_word_count": rng.choice([1, 2], n_suspicious, p=[0.80, 0.20]),
        "org_has_relief_keyword": rng.choice([0, 1], n_suspicious, p=[0.92, 0.08]),
        "signatory_word_count": rng.choice([0, 1, 2], n_suspicious, p=[0.20, 0.70, 0.10]),
        "phone_valid_indian": rng.choice([0, 1], n_suspicious, p=[0.55, 0.45]),
        "phone_unique_digits": rng.integers(1, 6, n_suspicious),
        "email_domain_valid": rng.choice([0, 1], n_suspicious, p=[0.65, 0.35]),
        "has_valid_6digit_pin": rng.choice([0, 1], n_suspicious, p=[0.85, 0.15]),
        "address_word_count": rng.integers(1, 4, n_suspicious),
        "fleet_per_100_meals": rng.uniform(3.0, 25.0, n_suspicious),
        "is_legitimate": 0,
    })

    df = pd.concat([legit_df, grass_df, fake_df], ignore_index=True)
    return df.sample(frac=1.0, random_state=42).reset_index(drop=True)


def train_and_export() -> None:
    os.makedirs(MODEL_DIR, exist_ok=True)
    os.makedirs(DATA_DIR, exist_ok=True)

    df = generate_verification_dataset(6000)
    dataset_path = os.path.join(DATA_DIR, "org_verification_training_data.csv")
    df.to_csv(dataset_path, index=False)

    X = df[FEATURE_COLS]
    y = df["is_legitimate"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=42, stratify=y
    )

    clf = RandomForestClassifier(
        n_estimators=150,
        max_depth=8,
        min_samples_leaf=4,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
    )
    clf.fit(X_train, y_train)

    preds = clf.predict(X_test)
    probs = clf.predict_proba(X_test)[:, 1]
    acc = accuracy_score(y_test, preds)
    auc = roc_auc_score(y_test, probs)

    print(f"Dataset saved: {dataset_path} ({len(df)} samples)")
    print(f"Test Accuracy: {acc * 100:.2f}% | ROC-AUC: {auc:.4f}")
    print(classification_report(y_test, preds, target_names=["Suspicious/Flagged", "Legitimate"]))

    model_path = os.path.join(MODEL_DIR, "org_verifier_rf.joblib")
    joblib.dump(clf, model_path)

    meta = {
        "model_type": "RandomForestClassifier (150 trees, max_depth=8, Gini impurity)",
        "features": FEATURE_COLS,
        "dataset_size": len(df),
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "test_accuracy": round(float(acc), 4),
        "roc_auc": round(float(auc), 4),
        "feature_importances": {
            col: round(float(imp), 4) for col, imp in zip(FEATURE_COLS, clf.feature_importances_)
        },
    }
    meta_path = os.path.join(MODEL_DIR, "metadata.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"Saved model: {model_path}")
    print(f"Saved metadata: {meta_path}")


if __name__ == "__main__":
    train_and_export()


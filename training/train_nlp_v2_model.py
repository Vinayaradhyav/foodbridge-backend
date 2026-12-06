"""
FoodBridge NLP V2 — Model Training, Calibration & Evaluation Pipeline
Trains a calibrated FeatureUnion (Word + Char-WB) SGDClassifier across 16 target intents.
Evaluates on an independent test split and tests against edge cases and hard negative suites.
"""
import os
import sys
import json
import joblib
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.linear_model import SGDClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import classification_report, accuracy_score, f1_score, confusion_matrix

def train_and_evaluate():
    data_path = os.path.join("backend", "data", "nlp_v2_training_dataset.csv")
    models_dir = os.path.join("backend", "models", "nlp_v2")
    os.makedirs(models_dir, exist_ok=True)

    print(f"Loading expanded dataset from {data_path}...")
    df = pd.read_csv(data_path)
    print(f"Dataset shape: {df.shape}")

    X = df["text"].astype(str)
    y = df["intent"].astype(str)

    # 80% Train, 10% Val, 10% Test
    X_train, X_temp, y_train, y_temp = train_test_split(
        X, y, test_size=0.20, random_state=42, stratify=y
    )
    X_val, X_test, y_val, y_test = train_test_split(
        X_temp, y_temp, test_size=0.50, random_state=42, stratify=y_temp
    )
    print(f"Train samples: {len(X_train)} | Val samples: {len(X_val)} | Test samples: {len(X_test)}")

    # Dual-scale Feature Extractor: Word n-grams + Character-word n-grams
    union = FeatureUnion([
        ('word_tfidf', TfidfVectorizer(
            analyzer='word',
            ngram_range=(1, 2),
            min_df=2,
            sublinear_tf=True
        )),
        ('char_tfidf', TfidfVectorizer(
            analyzer='char_wb',
            ngram_range=(2, 5),
            min_df=2,
            sublinear_tf=True
        ))
    ])

    base_clf = SGDClassifier(
        loss='log_loss',
        penalty='l2',
        alpha=1e-5,
        max_iter=3000,
        random_state=42
    )

    calibrated_clf = CalibratedClassifierCV(estimator=base_clf, method='sigmoid', cv=3)

    pipeline = Pipeline([
        ('features', union),
        ('classifier', calibrated_clf)
    ])

    print("Fitting calibrated pipeline on training data...")
    pipeline.fit(X_train, y_train)

    print("Evaluating on independent test set (1,600 unseen samples)...")
    y_pred = pipeline.predict(X_test)
    y_prob = pipeline.predict_proba(X_test)

    acc = accuracy_score(y_test, y_pred)
    macro_f1 = f1_score(y_test, y_pred, average='macro')
    weighted_f1 = f1_score(y_test, y_pred, average='weighted')

    print(f"\n--- MODEL TEST RESULTS ---")
    print(f"Test Accuracy: {acc * 100:.2f}%")
    print(f"Macro F1-Score: {macro_f1 * 100:.2f}%")
    print(f"Weighted F1-Score: {weighted_f1 * 100:.2f}%")

    labels = sorted(list(set(y_test)))
    report_dict = classification_report(y_test, y_pred, target_names=labels, output_dict=True)
    report_str = classification_report(y_test, y_pred, target_names=labels)
    print("\nClassification Report:\n", report_str)

    cm = confusion_matrix(y_test, y_pred, labels=labels)

    # Save artifacts
    model_file = os.path.join(models_dir, "nlp_v2_pipeline.joblib")
    joblib.dump(pipeline, model_file, compress=3)
    print(f"Saved trained pipeline to: {model_file} ({os.path.getsize(model_file) / 1024:.1f} KB)")

    metrics_file = os.path.join(models_dir, "evaluation_metrics.json")
    with open(metrics_file, "w", encoding="utf-8") as f:
        json.dump({
            "test_accuracy": float(acc),
            "macro_f1": float(macro_f1),
            "weighted_f1": float(weighted_f1),
            "test_sample_count": len(y_test),
            "classification_report": report_dict
        }, f, indent=2)

    cm_file = os.path.join(models_dir, "confusion_matrix.json")
    with open(cm_file, "w", encoding="utf-8") as f:
        json.dump({
            "labels": labels,
            "matrix": cm.tolist()
        }, f, indent=2)

    labels_file = os.path.join(models_dir, "intent_labels.json")
    with open(labels_file, "w", encoding="utf-8") as f:
        json.dump(labels, f, indent=2)

    print("\n--- HARD EDGE CASE VERIFICATION SUITE ---")
    hard_cases = [
        ("We have 100 meals.", "FOOD_DONATION_OFFER"),
        ("We need 100 meals.", "FOOD_DONATION_REQUEST"),
        ("We don't have food.", "UNKNOWN_OR_UNSUPPORTED"),
        ("We don't need food.", "UNKNOWN_OR_UNSUPPORTED"),
        ("We need 100 meals, not 1000.", "DONATION_CORRECTION"),
        ("We have 20 kg rice.", "GROCERY_DONATION"),
        ("Need 50 packets for 30 people.", "FOOD_DONATION_REQUEST"),
        ("Flood victims need drinking water.", "WATER_REQUIREMENT"),
        ("I want to cancel my donation.", "DONATION_CANCELLATION"),
        ("What is my donation status?", "DONATION_STATUS_QUERY"),
        ("Can we donate 50 water cans to flood camp?", "WATER_DONATION"),
        ("Need 20 grocery kits for poor families in Mysuru.", "GROCERY_REQUIREMENT"),
        ("Critical starvation risk at orphanage, zero food left.", "FOOD_SHORTAGE"),
        ("Please pick up the food from our hall at 4 PM.", "PICKUP_REQUEST"),
        ("Deliver the food packets to community shelter.", "DELIVERY_REQUEST"),
        ("Update pickup address for donation #FB-4020.", "DONATION_UPDATE"),
        ("How does FoodBridge verify food freshness?", "GENERAL_INFORMATION"),
        ("Can you fix my laptop computer?", "UNKNOWN_OR_UNSUPPORTED"),
        ("I am asking hypothetically what happens during floods.", "UNKNOWN_OR_UNSUPPORTED")
    ]

    correct_edge = 0
    for text, expected in hard_cases:
        pred = pipeline.predict([text])[0]
        prob = np.max(pipeline.predict_proba([text])[0])
        status = "PASS" if pred == expected else "FAIL"
        if status == "PASS":
            correct_edge += 1
        print(f"[{status}] \"{text}\" -> Pred: {pred} (Conf: {prob:.2f}) | Expected: {expected}")

    print(f"\nHard Edge Suite Score: {correct_edge}/{len(hard_cases)} ({(correct_edge/len(hard_cases))*100:.1f}%)")

if __name__ == "__main__":
    train_and_evaluate()

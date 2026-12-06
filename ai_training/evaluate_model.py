"""
FoodBridge Enterprise AI - Rigorous Model Evaluator & Metrics Suite
Evaluates trained vision models on the unseen holdout Test Split.
Computes: Accuracy, Top-3 Accuracy, Macro/Micro Precision & Recall, F1-Score,
False Acceptance Rate (FAR), and Per-Category Performance.
"""

import os
import sys
import json
import tempfile
import yaml
from pathlib import Path
import numpy as np

# Redirect KERAS_HOME to temp directory to avoid permission issues
if 'KERAS_HOME' not in os.environ:
    os.environ['KERAS_HOME'] = os.path.join(tempfile.gettempdir(), '.keras')
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

import tensorflow as tf
from sklearn.metrics import classification_report, confusion_matrix, precision_recall_fscore_support

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def evaluate_test_split(model_path: Path):
    config = load_config()
    splits_dir = Path(config["data"]["splits_dir"])
    test_dir = splits_dir / "test"
    export_dir = Path(config["export"]["export_dir"])

    print("=" * 70)
    print(" FOODBRIDGE AI - MODEL EVALUATION & SAFETY VERIFICATION SUITE")
    print(f" Model Path: {model_path}")
    print(f" Test Dir  : {test_dir}")
    print("=" * 70)

    if not model_path.exists():
        print(f"[Evaluator] Model {model_path} not found.")
        return

    model = tf.keras.models.load_model(model_path)

    test_ds = tf.keras.preprocessing.image_dataset_from_directory(
        test_dir,
        labels="inferred",
        label_mode="categorical",
        batch_size=32,
        image_size=(224, 224),
        shuffle=False
    )

    class_names = test_ds.class_names
    num_classes = len(class_names)

    y_true_list = []
    y_pred_list = []
    y_probs_list = []

    print("\n[Evaluator] Running batch inference across test set...")
    for images, labels in test_ds:
        proc_images = tf.keras.applications.mobilenet_v2.preprocess_input(images)
        preds = model.predict(proc_images, verbose=0)
        y_true_list.extend(np.argmax(labels.numpy(), axis=1))
        y_pred_list.extend(np.argmax(preds, axis=1))
        y_probs_list.extend(preds)

    y_true = np.array(y_true_list)
    y_pred = np.array(y_pred_list)
    y_probs = np.array(y_probs_list)

    # 1. Overall Metrics
    acc = np.mean(y_true == y_pred)
    prec, rec, f1, _ = precision_recall_fscore_support(y_true, y_pred, average="macro", zero_division=0)

    # 2. Top-3 Accuracy
    top3_correct = 0
    for i, true_idx in enumerate(y_true):
        top3_indices = np.argsort(y_probs[i])[-3:]
        if true_idx in top3_indices:
            top3_correct += 1
    top3_acc = top3_correct / max(1, len(y_true))

    # 3. False Acceptance Rate (Non-Food classified as genuine Food)
    nf_idx = class_names.index("Non_Food_Negative") if "Non_Food_Negative" in class_names else -1
    far = 0.0
    if nf_idx != -1:
        nf_mask = (y_true == nf_idx)
        total_nf = np.sum(nf_mask)
        if total_nf > 0:
            accepted_as_food = np.sum((y_pred != nf_idx) & nf_mask)
            far = (accepted_as_food / total_nf) * 100.0

    print("\n" + "=" * 70)
    print(" OVERALL MODEL PERFORMANCE BENCHMARK")
    print("=" * 70)
    print(f"Overall Accuracy        : {acc * 100:.2f}%")
    print(f"Top-3 Accuracy          : {top3_acc * 100:.2f}%")
    print(f"Macro Precision         : {prec * 100:.2f}%")
    print(f"Macro Recall            : {rec * 100:.2f}%")
    print(f"Macro F1-Score          : {f1 * 100:.2f}%")
    print(f"False Acceptance (FAR)  : {far:.2f}% (Target: < 0.5%)")

    # 4. Per-Class Breakdown
    print("\n" + "-" * 70)
    print(f"{'Class Name':32} | {'Precision':10} | {'Recall':8} | {'F1-Score':8}")
    print("-" * 70)
    class_prec, class_rec, class_f1, _ = precision_recall_fscore_support(y_true, y_pred, average=None, zero_division=0)
    per_class_results = {}
    for idx, name in enumerate(class_names):
        print(f"{name:32} | {class_prec[idx]*100:9.1f}% | {class_rec[idx]*100:7.1f}% | {class_f1[idx]*100:7.1f}%")
        per_class_results[name] = {
            "precision": float(round(class_prec[idx], 4)),
            "recall": float(round(class_rec[idx], 4)),
            "f1_score": float(round(class_f1[idx], 4))
        }
    print("-" * 70)

    # 5. Export JSON report
    report = {
        "model_path": str(model_path),
        "overall_accuracy": float(round(acc, 4)),
        "top_3_accuracy": float(round(top3_acc, 4)),
        "macro_precision": float(round(prec, 4)),
        "macro_recall": float(round(rec, 4)),
        "macro_f1_score": float(round(f1, 4)),
        "false_acceptance_rate_pct": float(round(far, 4)),
        "per_class": per_class_results
    }
    report_file = export_dir / "evaluation_report.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\n[Evaluator] JSON benchmark report saved to: {report_file}")


def main():
    config = load_config()
    model_path = Path(__file__).parent.parent / "models" / "food_image" / "mobilenet_classifier.h5"
    evaluate_test_split(model_path)


if __name__ == "__main__":
    main()

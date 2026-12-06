"""
FoodBridge Enterprise AI - Confusion Matrix Visualization & Analysis
Generates high-resolution normalized confusion matrix plot and JSON matrix export.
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
from sklearn.metrics import confusion_matrix
import matplotlib.pyplot as plt

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def plot_confusion_matrix():
    config = load_config()
    splits_dir = Path(config["data"]["splits_dir"])
    test_dir = splits_dir / "test"
    export_dir = Path(config["export"]["export_dir"])
    model_path = Path(__file__).parent.parent / "models" / "food_image" / "mobilenet_classifier.h5"

    print("=" * 70)
    print(" FOODBRIDGE AI - CONFUSION MATRIX GENERATOR")
    print("=" * 70)

    if not model_path.exists():
        print(f"[MatrixGenerator] Error: Model {model_path} not found.")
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

    y_true = []
    y_pred = []
    for images, labels in test_ds:
        proc = tf.keras.applications.mobilenet_v2.preprocess_input(images)
        preds = model.predict(proc, verbose=0)
        y_true.extend(np.argmax(labels.numpy(), axis=1))
        y_pred.extend(np.argmax(preds, axis=1))

    cm = confusion_matrix(y_true, y_pred)
    cm_norm = cm.astype("float") / np.maximum(cm.sum(axis=1)[:, np.newaxis], 1e-6)

    # Plot figure
    plt.figure(figsize=(10, 8))
    plt.imshow(cm_norm, interpolation="nearest", cmap=plt.cm.Blues)
    plt.title("FoodBridge AI Multi-Class Vision Confusion Matrix", fontsize=14, pad=16)
    plt.colorbar()

    tick_marks = np.arange(len(class_names))
    plt.xticks(tick_marks, class_names, rotation=45, ha="right", fontsize=10)
    plt.yticks(tick_marks, class_names, fontsize=10)

    thresh = cm_norm.max() / 2.0
    for i in range(cm.shape[0]):
        for j in range(cm.shape[1]):
            val_str = f"{cm[i, j]}\n({cm_norm[i, j]*100:.1f}%)"
            plt.text(j, i, val_str,
                     horizontalalignment="center",
                     verticalalignment="center",
                     color="white" if cm_norm[i, j] > thresh else "black",
                     fontsize=9)

    plt.ylabel("True Class Annotation", fontsize=12)
    plt.xlabel("AI Predicted Class", fontsize=12)
    plt.tight_layout()

    out_png = export_dir / "confusion_matrix.png"
    plt.savefig(out_png, dpi=300)
    plt.close()
    print(f"[MatrixGenerator] Plot saved to: {out_png}")

    # Export JSON
    out_json = export_dir / "confusion_matrix.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({
            "classes": class_names,
            "raw_matrix": cm.tolist(),
            "normalized_matrix": [[round(float(c), 4) for c in row] for row in cm_norm]
        }, f, indent=2)
    print(f"[MatrixGenerator] Matrix JSON saved to: {out_json}")


def main():
    plot_confusion_matrix()


if __name__ == "__main__":
    main()

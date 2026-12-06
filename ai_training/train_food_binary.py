"""
FoodBridge Enterprise AI - Model A: Binary Food vs Non-Food Gate Trainer
Trains a high-precision binary validator to reject non-food (walls, screens, furniture,
clothing, documents, medicines, pets) with near-zero False Acceptance Rate (FAR).
"""

import os
import sys
import tempfile
import yaml
from pathlib import Path

# Redirect KERAS_HOME to temp directory to avoid permission issues
if 'KERAS_HOME' not in os.environ:
    os.environ['KERAS_HOME'] = os.path.join(tempfile.gettempdir(), '.keras')
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

import tensorflow as tf
from tensorflow.keras import layers, models, optimizers, callbacks

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_binary_dataset(splits_dir: Path, split_name: str, batch_size: int = 32, img_size=(224, 224)):
    """Loads images and remaps 8 classes into 2: Food (0) vs Non-Food (1)."""
    split_path = splits_dir / split_name
    ds = tf.keras.preprocessing.image_dataset_from_directory(
        split_path,
        labels="inferred",
        label_mode="binary",
        batch_size=batch_size,
        image_size=img_size,
        shuffle=(split_name == "train"),
        seed=42
    )
    # Class names are alphabetically sorted:
    # "Non_Food_Negative" is class 1, all others mapped to Food (0)
    class_names = ds.class_names
    nf_idx = class_names.index("Non_Food_Negative") if "Non_Food_Negative" in class_names else -1

    def remap_labels(images, labels):
        # 1 if Non-Food, 0 if Food
        is_non_food = tf.cast(tf.equal(labels, float(nf_idx)), tf.float32)
        # Preprocess for MobileNetV2
        images = tf.keras.applications.mobilenet_v2.preprocess_input(images)
        return images, is_non_food

    return ds.map(remap_labels, num_parallel_calls=tf.data.AUTOTUNE).prefetch(tf.data.AUTOTUNE)


def build_binary_model(input_shape=(224, 224, 3)):
    """Constructs MobileNetV2 with binary sigmoid classification head."""
    base_model = tf.keras.applications.MobileNetV2(
        input_shape=input_shape,
        include_top=False,
        weights="imagenet"
    )
    base_model.trainable = False # Frozen initial phase

    inputs = tf.keras.Input(shape=input_shape)
    x = base_model(inputs, training=False)
    x = layers.GlobalAveragePooling2D()(x)
    x = layers.BatchNormalization()(x)
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.3)(x)
    outputs = layers.Dense(1, activation="sigmoid", name="non_food_probability")(x)

    model = models.Model(inputs, outputs, name="FoodBridge_Binary_Gate")
    return model, base_model


def train_binary_model():
    config = load_config()
    splits_dir = Path(config["data"]["splits_dir"])
    export_dir = Path(config["export"]["export_dir"])
    export_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print(" FOODBRIDGE AI - MODEL A: BINARY FOOD VS NON-FOOD GATE TRAINER")
    print("=" * 70)

    train_ds = build_binary_dataset(splits_dir, "train")
    val_ds = build_binary_dataset(splits_dir, "val")

    model, base_model = build_binary_model()

    model.compile(
        optimizer=optimizers.Adam(learning_rate=1e-3),
        loss="binary_crossentropy",
        metrics=[
            "accuracy",
            tf.keras.metrics.Precision(name="precision"),
            tf.keras.metrics.Recall(name="recall"),
            tf.keras.metrics.AUC(name="pr_auc", curve="PR")
        ]
    )

    cb = [
        callbacks.EarlyStopping(monitor="val_pr_auc", mode="max", patience=4, restore_best_weights=True),
        callbacks.ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=2, min_lr=1e-6)
    ]

    print("\n[Stage 1] Training binary classification head (Base Frozen)...")
    model.fit(train_ds, validation_data=val_ds, epochs=config["training"]["epochs_stage1"], callbacks=cb)

    print("\n[Stage 2] Fine-tuning top 30 MobileNetV2 layers...")
    base_model.trainable = True
    for layer in base_model.layers[:-30]:
        layer.trainable = False

    model.compile(
        optimizer=optimizers.Adam(learning_rate=1e-4),
        loss="binary_crossentropy",
        metrics=["accuracy", tf.keras.metrics.Precision(name="precision"), tf.keras.metrics.Recall(name="recall")]
    )
    model.fit(train_ds, validation_data=val_ds, epochs=config["training"]["epochs_stage2"], callbacks=cb)

    out_path = export_dir / "food_binary_gate.h5"
    model.save(out_path)
    print(f"\n[Model A] Binary gate successfully trained and saved to: {out_path}")


if __name__ == "__main__":
    train_binary_model()

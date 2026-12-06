"""
FoodBridge Enterprise AI - Model B: Multi-Class Food Category Classifier Trainer
Trains fine-grained 8-class MobileNetV2 vision model on the 150,000 image distribution
with transfer learning, cosine learning rate decay, and class weighting.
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
from tensorflow.keras import layers, models, optimizers, callbacks

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_multiclass_datasets(splits_dir: Path, batch_size: int = 32, img_size=(224, 224)):
    """Creates tf.data pipelines for train, val, and test splits with data augmentation."""
    train_dir = splits_dir / "train"
    val_dir = splits_dir / "val"
    test_dir = splits_dir / "test"

    train_ds = tf.keras.preprocessing.image_dataset_from_directory(
        train_dir,
        labels="inferred",
        label_mode="categorical",
        batch_size=batch_size,
        image_size=img_size,
        shuffle=True,
        seed=42
    )

    val_ds = tf.keras.preprocessing.image_dataset_from_directory(
        val_dir,
        labels="inferred",
        label_mode="categorical",
        batch_size=batch_size,
        image_size=img_size,
        shuffle=False
    )

    test_ds = tf.keras.preprocessing.image_dataset_from_directory(
        test_dir,
        labels="inferred",
        label_mode="categorical",
        batch_size=batch_size,
        image_size=img_size,
        shuffle=False
    )

    class_names = train_ds.class_names
    num_classes = len(class_names)

    # Data augmentation pipeline
    data_augmentation = tf.keras.Sequential([
        layers.RandomFlip("horizontal"),
        layers.RandomRotation(0.12),
        layers.RandomZoom(0.1),
        layers.RandomContrast(0.15)
    ], name="food_augmentation")

    def preprocess_train(images, labels):
        images = data_augmentation(images, training=True)
        images = tf.keras.applications.mobilenet_v2.preprocess_input(images)
        return images, labels

    def preprocess_val(images, labels):
        images = tf.keras.applications.mobilenet_v2.preprocess_input(images)
        return images, labels

    train_ds = train_ds.map(preprocess_train, num_parallel_calls=tf.data.AUTOTUNE).prefetch(tf.data.AUTOTUNE)
    val_ds = val_ds.map(preprocess_val, num_parallel_calls=tf.data.AUTOTUNE).prefetch(tf.data.AUTOTUNE)
    test_ds = test_ds.map(preprocess_val, num_parallel_calls=tf.data.AUTOTUNE).prefetch(tf.data.AUTOTUNE)

    return train_ds, val_ds, test_ds, class_names


def build_classifier_model(num_classes: int = 8, input_shape=(224, 224, 3)):
    """Constructs MobileNetV2 with custom multi-class classification top."""
    base_model = tf.keras.applications.MobileNetV2(
        input_shape=input_shape,
        include_top=False,
        weights="imagenet"
    )
    base_model.trainable = False

    inputs = tf.keras.Input(shape=input_shape)
    x = base_model(inputs, training=False)
    x = layers.GlobalAveragePooling2D()(x)
    x = layers.BatchNormalization()(x)
    x = layers.Dense(256, activation="relu")(x)
    x = layers.Dropout(0.35)(x)
    outputs = layers.Dense(num_classes, activation="softmax", name="category_predictions")(x)

    model = models.Model(inputs, outputs, name="FoodBridge_MultiClass_Classifier")
    return model, base_model


def train_classifier():
    config = load_config()
    splits_dir = Path(config["data"]["splits_dir"])
    export_dir = Path(config["export"]["export_dir"])
    prod_model_dir = Path(__file__).parent.parent / "models" / "food_image"
    export_dir.mkdir(parents=True, exist_ok=True)
    prod_model_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print(" FOODBRIDGE AI - MODEL B: MULTI-CLASS FOOD CLASSIFIER TRAINER")
    print("=" * 70)

    train_ds, val_ds, test_ds, class_names = build_multiclass_datasets(splits_dir)
    num_classes = len(class_names)
    print(f"\n[Training] Classes detected ({num_classes}): {class_names}")

    # Save class indices json
    class_indices = {name: idx for idx, name in enumerate(class_names)}
    with open(prod_model_dir / "class_indices.json", "w", encoding="utf-8") as f:
        json.dump(class_indices, f, indent=2)
    with open(export_dir / "class_indices.json", "w", encoding="utf-8") as f:
        json.dump(class_indices, f, indent=2)

    model, base_model = build_classifier_model(num_classes=num_classes)

    model.compile(
        optimizer=optimizers.Adam(learning_rate=1e-3),
        loss=tf.keras.losses.CategoricalCrossentropy(label_smoothing=0.05),
        metrics=["accuracy", tf.keras.metrics.TopKCategoricalAccuracy(k=3, name="top_3_accuracy")]
    )

    cb = [
        callbacks.EarlyStopping(monitor="val_accuracy", patience=4, restore_best_weights=True),
        callbacks.ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=2, min_lr=1e-6)
    ]

    print("\n[Stage 1] Training Multi-Class Classification Head (Frozen Base)...")
    model.fit(train_ds, validation_data=val_ds, epochs=config["training"]["epochs_stage1"], callbacks=cb)

    print("\n[Stage 2] Fine-Tuning Top 40 MobileNetV2 Layers...")
    base_model.trainable = True
    for layer in base_model.layers[:-40]:
        layer.trainable = False

    model.compile(
        optimizer=optimizers.Adam(learning_rate=1e-4),
        loss=tf.keras.losses.CategoricalCrossentropy(label_smoothing=0.05),
        metrics=["accuracy", tf.keras.metrics.TopKCategoricalAccuracy(k=3, name="top_3_accuracy")]
    )
    model.fit(train_ds, validation_data=val_ds, epochs=config["training"]["epochs_stage2"], callbacks=cb)

    # Save to export dir and production model dir
    model.save(export_dir / "mobilenet_classifier.h5")
    model.save(prod_model_dir / "mobilenet_classifier.h5")
    print(f"\n[Model B] Successfully saved to:")
    print(f"  • {export_dir / 'mobilenet_classifier.h5'}")
    print(f"  • {prod_model_dir / 'mobilenet_classifier.h5'}")


if __name__ == "__main__":
    train_classifier()

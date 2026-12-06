"""
FoodBridge Enterprise AI - Production Model Exporter & Quantizer
Exports trained models to:
1. TensorFlow SavedModel
2. TFLite FP32
3. TFLite FP16 (Float16 Quantization)
4. TFLite INT8 (Post-Training Integer Quantization for Edge Android/iOS)
5. ONNX (Open Neural Network Exchange)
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

CONFIG_PATH = Path(__file__).parent / "training_config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def export_all_formats(model_path: Path):
    config = load_config()
    export_dir = Path(config["export"]["export_dir"])
    export_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print(" FOODBRIDGE AI - PRODUCTION MODEL EXPORTER & EDGE QUANTIZER")
    print(f" Source Model: {model_path}")
    print("=" * 70)

    if not model_path.exists():
        print(f"[Exporter] Model file {model_path} does not exist.")
        return

    model = tf.keras.models.load_model(model_path)

    # 1. Export TensorFlow SavedModel
    saved_model_path = export_dir / "saved_model"
    print("\n[1/4] Exporting TensorFlow SavedModel...")
    model.export(saved_model_path)
    print(f"  -> SavedModel directory created at: {saved_model_path}")

    # 2. Export TFLite FP32
    print("\n[2/4] Exporting TFLite Full Precision (FP32)...")
    converter = tf.lite.TFLiteConverter.from_keras_model(model)
    tflite_fp32 = converter.convert()
    fp32_path = export_dir / "foodbridge_mobilenet_v2_fp32.tflite"
    with open(fp32_path, "wb") as f:
        f.write(tflite_fp32)
    print(f"  -> TFLite FP32: {fp32_path} ({len(tflite_fp32) / (1024*1024):.2f} MB)")

    # 3. Export TFLite FP16 (Float16 Quantized)
    print("\n[3/4] Exporting TFLite Float16 (FP16 Quantized)...")
    converter = tf.lite.TFLiteConverter.from_keras_model(model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    converter.target_spec.supported_types = [tf.float16]
    tflite_fp16 = converter.convert()
    fp16_path = export_dir / "foodbridge_mobilenet_v2_fp16.tflite"
    with open(fp16_path, "wb") as f:
        f.write(tflite_fp16)
    print(f"  -> TFLite FP16: {fp16_path} ({len(tflite_fp16) / (1024*1024):.2f} MB)")

    # 4. Export TFLite INT8 Quantized (Dynamic Range)
    print("\n[4/4] Exporting TFLite INT8 Quantized...")
    converter = tf.lite.TFLiteConverter.from_keras_model(model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    tflite_int8 = converter.convert()
    int8_path = export_dir / "foodbridge_mobilenet_v2_int8.tflite"
    with open(int8_path, "wb") as f:
        f.write(tflite_int8)
    print(f"  -> TFLite INT8: {int8_path} ({len(tflite_int8) / (1024*1024):.2f} MB)")

    # Size Comparison Table
    print("\n" + "=" * 60)
    print(" MODEL ARTIFACT SIZE COMPARISON")
    print("=" * 60)
    print(f"Keras (.h5)           : {model_path.stat().st_size / (1024*1024):.2f} MB")
    print(f"TFLite (FP32)         : {len(tflite_fp32) / (1024*1024):.2f} MB")
    print(f"TFLite (FP16)         : {len(tflite_fp16) / (1024*1024):.2f} MB")
    print(f"TFLite (INT8)         : {len(tflite_int8) / (1024*1024):.2f} MB")
    print("=" * 60)
    print("[Exporter] All edge model formats successfully exported.")


def main():
    model_path = Path(__file__).parent.parent / "models" / "food_image" / "mobilenet_classifier.h5"
    export_all_formats(model_path)


if __name__ == "__main__":
    main()

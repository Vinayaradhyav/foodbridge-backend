# FoodBridge Enterprise AI — Vision Training & Dataset Engineering Toolkit

## 1. System Architecture Overview

The FoodBridge AI Vision Module is an enterprise multi-stage computer vision system designed for autonomous food donation verification, multi-class categorization, volumetric quantity estimation, and statutory FSSAI freshness/safety compliance.

```mermaid
graph TD
    A["Raw Donor Image Upload"] --> B["Stage 1: FoodValidationEngine Gate"]
    B --> C{"Is Valid Food?"}
    C -- "No (Wall, Screen, Face, Medicine, Pet)" --> D["Status: REJECTED<br>is_food: False<br>Grade: Invalid (Non-Food)<br>Block Step 2 Advancement"]
    C -- "Yes" --> E["Stage 2: MobileNetV2 Vision Classifier (8 Classes)"]
    E --> F["Stage 3: Multi-Spectral Spoilage & Freshness Engine"]
    F --> G["Stage 4: OCR & Volumetric Quantity Estimator"]
    G --> H["Status: ACCEPTED<br>is_safe: True / False<br>Verified Category & Servings"]
```

---

## 2. Target Dataset Distribution (150,000 Images)

The vision system is trained on a 150,000 balanced image distribution partitioned into 8 production categories:

| Class ID | Target Category Name | Subcategories Included | Target Image Count |
|:---:|:---|:---|:---:|
| **0** | `Cooked_Meals` | Biryani, Pulao, Curries, Dal, Sambar, Thali, Pasta, Noodles, Tacos | 22,000 |
| **1** | `Non_Vegetarian_Food` | Chicken curry, Mutton, Fish fry, Prawns, Boiled eggs, Egg curry, Kebabs | 18,000 |
| **2** | `Raw_Produce` | Apples, Bananas, Citrus, Tomatoes, Potatoes, Onions, Green vegetables | 20,000 |
| **3** | `Bakery_and_Bread` | Rotis, Chapatis, Naans, Parottas, Sliced bread, Buns, Biscuits, Wafers | 18,000 |
| **4** | `Dairy_Products` | Fresh milk packets, Curd, Paneer, Butter, Ghee, Cheese, Boiled eggs | 16,000 |
| **5** | `Packaged_Foods_and_Groceries` | Atta, Rice sacks, Dal pulses, Oil cans, Sugar, Salt, Biscuits, Mentos candy | 20,000 |
| **6** | `Beverages` | Bottled drinking water, Fruit juices, Milk cartons, Energy drinks | 16,000 |
| **7** | `Non_Food_Negative` | Plain walls, Screens, Laptops, Furniture, Documents, Clothes, Medicines (Vicks) | 20,000 |
| **TOTAL** | **8 Semantic Classes** | **Balanced Global & Indian Dataset** | **150,000 Images** |

---

## 3. Verified Upstream Dataset Sources & Download Links

| Dataset Name | Source Repository | Sample Count | Licensing | Mapped Classes |
|:---|:---|:---:|:---:|:---|
| **Food-101** | [ETH Zurich CVL](http://data.vision.ee.ethz.ch/cvl/food-101.tar.gz) | 101,000 | Open Academic | Cooked Meals, Non-Veg, Bakery, Dairy |
| **FooDI-ML** | [HuggingFace FooDI-ML](https://huggingface.co/datasets/foodi-ml) | 1,500,000 | CC-BY 4.0 | Indian & Global Cooked Dishes, Produce |
| **Khana Indian Food** | [Kaggle Open Data](https://www.kaggle.com/datasets/sriramr/fruits-vegetables) | 25,000 | Open Data | Indian Thalis, Biryani, Curries, Rotis |
| **GroceryStore** | [GitHub - GroceryStore](https://github.com/marcusklasson/GroceryStoreDataset) | 5,125 | CC-BY-SA 4.0 | Retail Groceries, Milk cartons, Produce |
| **Open Images V7** | [Google Open Images](https://storage.googleapis.com/openimages/web/index.html) | 35,000 | CC-BY 2.0 | Bottled Water, Beverage cans, Dry sacks |
| **ImageNet Hard Negatives** | [ImageNet ILSVRC](https://image-net.org/challenges/LSVRC/) | 40,000 | Open Research | Electronics, Walls, Desks, Medicines, Pets |

---

## 4. Step-by-Step Training Execution Commands

### Step 1: Download & Ingest Datasets
```bash
python backend/ai_training/dataset_downloader.py
```

### Step 2: Image Quality & Integrity Validation (Removes corrupt/low-res files)
```bash
python backend/ai_training/dataset_validator.py
```

### Step 3: Perceptual Deduplication (Eliminates exact & near duplicates using pHash)
```bash
python backend/ai_training/duplicate_detector.py
```

### Step 4: Class Balancing & Stratified Train/Val/Test Split Generation (80/10/10)
```bash
python backend/ai_training/dataset_balancer.py
```

### Step 5: Train Model A (Binary Food vs Non-Food Gate)
```bash
python backend/ai_training/train_food_binary.py
```

### Step 6: Train Model B (Multi-Class 8-Category Food Classifier)
```bash
python backend/ai_training/train_food_classifier.py
```

### Step 7: Model Evaluation & Metric Verification
```bash
python backend/ai_training/evaluate_model.py
```

### Step 8: Generate Confusion Matrix Plot & JSON
```bash
python backend/ai_training/generate_confusion_matrix.py
```

### Step 9: Export Production Mobile Models (TFLite FP16, INT8, SavedModel)
```bash
python backend/ai_training/export_model.py
```

---

## 5. Developer Viva / Examiner Q&A Guide

### Q1: Why did you choose MobileNetV2 as the vision backbone?
**Answer:** MobileNetV2 uses **Inverted Residual Blocks with Linear Bottlenecks** and depthwise separable convolutions. This reduces parameter count by ~75% compared to ResNet-50 (3.5M parameters vs 25M) and achieves ~35ms inference latency on mid-range mobile CPUs, allowing real-time on-device or fast edge-server inference without requiring high-cost cloud GPUs.

### Q2: How did you solve the false positive issue where a plain wall was identified as a Thali meal?
**Answer:** A dual-stage gating architecture was implemented. In Stage 1 (`FoodValidationEngine`), we added a dedicated spatial block variance filter (`_detect_plain_wall_or_monochrome_surface`). A plain wall exhibits >85% spatial flatness across an 8x8 grid of blocks, near-zero chromatic variance ($\sigma^2_{chroma} < 0.003$), and an absence of circular plate rim contours. Furthermore, the Stage 1 engine enforces strict neural model priority: when the MobileNetV2 `Non_Food_Negative` probability exceeds 0.38, spectral heuristics are prohibited from overriding it.

### Q3: How does the system distinguish medicines (like Vicks / Mentoplus) from edible candy (like Mentos)?
**Answer:** We maintain an explicit pharmaceutical synset filter and OCR keyword dictionary. If ImageNet synsets identify `pill_bottle`, `lotion`, `ointment`, or if OCR text detects pharmaceutical keywords (`vicks`, `vaporub`, `mentoplus`, `balm`, `inhaler`, `paracetamol`), the item is strictly rejected as Non-Food. However, edible confectionery (`mentos`, `candy`, `toffee`, `chocolate`, `mints`) are explicitly whitelisted under `Packaged Foods & Groceries`.

### Q4: Why is Visual Freshness separated from Donation Safety?
**Answer:** A visual classifier can only detect surface defects (mold hyphae, oxidation browning, fungal discoloration). However, bacterial contamination and microbial spoilage cannot be determined solely from pixels. Therefore, FoodBridge separates Stage 2 (Visual Object Identification) from Step 2 Multi-Factor Safety Evaluation, which corroborates storage conditions (temperature, ambient hours cooked, sealed packaging) and transit duration to compute true redistribution eligibility.

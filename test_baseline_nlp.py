import sys
import os
sys.path.insert(0, os.path.abspath('backend'))
from app.ai.chatbot.intent_classifier import IntentClassifier
from app.ai.chatbot.indic_nlp_engine import indic_nlp_engine

test_cases = [
    "We have 500 meals.",
    "We need 500 meals.",
    "We do not have 500 meals.",
    "We need 500 meals, but we already received 200.",
    "We have 25 kg rice, 10 litres oil and 100 water bottles.",
    "Need 50 packets for 30 people.",
    "Flood victims need drinking water.",
    "I want to cancel my donation.",
    "What is my donation status?",
    "We have 100 cooked meals available in Mysuru."
]

print("=== BASELINE NLP AUDIT TEST ===")
for t in test_cases:
    intent = IntentClassifier.classify(t)
    entities = indic_nlp_engine.extract_entities(t)
    print(f"Text: '{t}'")
    print(f"  Classified Intent: {intent}")
    print(f"  Extracted Entities: food_name={entities.get('food_name')}, qty={entities.get('quantity')}, people={entities.get('number_of_people')}, loc={entities.get('delivery_location')}")

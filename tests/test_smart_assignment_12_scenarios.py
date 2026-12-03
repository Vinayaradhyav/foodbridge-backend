from datetime import datetime, timedelta, timezone
import pytest
from app.services.smart_assignment_service import is_donation_expired, SmartAssignmentService


def test_food_safety_expiry_guard():
    now = datetime.now(timezone.utc)
    expired_doc = {"expiry_time": (now - timedelta(minutes=5)).isoformat()}
    valid_doc = {"expiry_time": (now + timedelta(hours=2)).isoformat()}
    assert is_donation_expired(expired_doc, now) is True
    assert is_donation_expired(valid_doc, now) is False


def test_stage_1_2_3_escalation_thresholds():
    # Verify default 5 / 10 / 15 minute thresholds
    from app.services.smart_assignment_service import STAGE_1_MINUTES, STAGE_2_MINUTES, STAGE_3_MINUTES
    assert STAGE_1_MINUTES == 5
    assert STAGE_2_MINUTES == 10
    assert STAGE_3_MINUTES == 15

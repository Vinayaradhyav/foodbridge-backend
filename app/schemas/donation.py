from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from datetime import datetime
from enum import Enum

class DonationStatus(str, Enum):
    # Core Flow
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    MATCHING = "MATCHING"
    NGO_PENDING = "NGO_PENDING"
    ACCEPTED = "ACCEPTED"
    VOLUNTEER_REQUESTED = "VOLUNTEER_REQUESTED"
    AWAITING_VOLUNTEER = "AWAITING_VOLUNTEER"
    VOLUNTEER_ASSIGNMENT = "VOLUNTEER_ASSIGNMENT"
    VOLUNTEER_ASSIGNED = "VOLUNTEER_ASSIGNED"
    PICKUP_ASSIGNED = "PICKUP_ASSIGNED"
    VOLUNTEER_ON_THE_WAY = "VOLUNTEER_ON_THE_WAY"
    ARRIVED = "ARRIVED"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    RECEIVER_CONFIRMED = "RECEIVER_CONFIRMED"
    COMPLETED = "COMPLETED"
    AVAILABLE = "AVAILABLE"
    MATCHED = "MATCHED"

    # Failure States
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    FAILED_PICKUP = "FAILED_PICKUP"
    FAILED_DELIVERY = "FAILED_DELIVERY"

class DonationBase(BaseModel):
    food_name: str
    food_type: str
    quantity: float
    unit: str
    number_of_meals: int
    preparation_time: Optional[datetime] = None
    available_from: Optional[datetime] = None
    pickup_deadline: Optional[datetime] = None
    pickup_location: str
    latitude: float
    longitude: float
    storage_condition: Optional[str] = "Room Temp"
    packaging_type: Optional[str] = "Boxes"
    description: Optional[str] = ""
    food_image: Optional[str] = ""
    food_images: Optional[list[str]] = []
    image_metadata: Optional[list[dict]] = []
    category: Optional[str] = None
    veg_nonveg: Optional[str] = None
    ai_vision_status: Optional[str] = None
    ai_spoilage_score: Optional[float] = None
    safe_status: Optional[str] = None
    hours_remaining: Optional[float] = None
    storage_container: Optional[str] = None
    temperature_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    ai_risk_score: Optional[float] = None
    donor_has_transport: Optional[bool] = None
    delivery_mode: Optional[str] = None
    is_emergency: Optional[bool] = False
    emergency_id: Optional[str] = None

class DonationCreate(DonationBase):
    idempotency_key: Optional[str] = None
    status: Optional[str] = None
    accepted_by: Optional[str] = None
    accepted_by_name: Optional[str] = None
    ngo_id: Optional[str] = None
    delivery_location: Optional[str] = None

class DonationUpdate(BaseModel):
    food_name: Optional[str] = None
    food_type: Optional[str] = None
    quantity: Optional[float] = None
    unit: Optional[str] = None
    number_of_meals: Optional[int] = None
    preparation_time: Optional[datetime] = None
    available_from: Optional[datetime] = None
    pickup_deadline: Optional[datetime] = None
    pickup_location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    storage_condition: Optional[str] = None
    packaging_type: Optional[str] = None
    description: Optional[str] = None
    food_image: Optional[str] = None
    food_images: Optional[list[str]] = None
    image_metadata: Optional[list[dict]] = None
    status: Optional[str] = None
    ngo_id: Optional[str] = None
    accepted_by: Optional[str] = None
    accepted_by_name: Optional[str] = None
    assigned_volunteer_id: Optional[str] = None
    assigned_volunteer_uid: Optional[str] = None
    volunteer_name: Optional[str] = None
    volunteer_phone: Optional[str] = None

class DonationResponse(DonationBase):
    id: str
    donor_id: str
    status: str
    created_at: datetime
    updated_at: datetime
    donation_id: Optional[str] = None
    food_order_id: Optional[str] = None
    donor_name: Optional[str] = None
    donor_phone: Optional[str] = None
    ngo_id: Optional[str] = None
    accepted_by: Optional[str] = None
    accepted_by_name: Optional[str] = None
    receiver_phone: Optional[str] = None
    delivery_location: Optional[str] = None
    assigned_volunteer_id: Optional[str] = None
    assigned_volunteer_uid: Optional[str] = None
    volunteer_name: Optional[str] = None
    volunteer_phone: Optional[str] = None
    pickup_otp: Optional[str] = None
    delivery_otp: Optional[str] = None
    handover_otp: Optional[str] = None
    delivery_mode: Optional[str] = None
    donor_has_transport: Optional[bool] = None
    is_own_vehicle: Optional[bool] = None
    rejected_by: Optional[list[str]] = []
    cancelled_volunteers: Optional[list[str]] = []

    model_config = ConfigDict(from_attributes=True)

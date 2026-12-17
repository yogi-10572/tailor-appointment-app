"""
Tailor Booking: Cloud-Based Tailoring Appointment, Order Management
and Delivery Scheduling System Using Flask and AWS.

All backend routes, DynamoDB data access, AWS S3/SNS integrations,
Razorpay payment verification, Google Places search, ReportLab PDF
invoice generation, and Flask CLI commands are implemented in this module.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import boto3
import razorpay
import requests
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from werkzeug.utils import secure_filename

# Load .env configuration in local development; in EC2 production use env/systemd
load_dotenv()
# ---------------- AWS CONNECTION ----------------
REGION = os.environ.get("AWS_REGION", "ap-south-1")

dynamodb = boto3.resource('dynamodb', region_name=REGION)
sns = boto3.client('sns', region_name=REGION)

users_table = dynamodb.Table('Tailor_Users')
data_table = dynamodb.Table('Tailor_OTP')
data_table = dynamodb.Table('Tailor_Notifications')
data_table = dynamodb.Table('Tailor_Shops')

SNS_TOPIC_ARN = "arn:aws:sns:ap-southeast-2:117442930463:tailor_book:840a587f-a718-4cb6-93d9-69d86fe823f4"
# ---------------------------------------------------------------------------
# Timezone & Constants (Asia/Kolkata, INR)
# ---------------------------------------------------------------------------
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        IST = ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        IST = timezone(timedelta(hours=5, minutes=30), name="IST")
except ImportError:
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

BASE_DIR = Path(__file__).resolve().parent
LOCAL_DEV_DB_FILE = BASE_DIR / "local_dev_db.json"
LOCAL_DEV_UPLOADS_DIR = BASE_DIR / "local_dev_uploads"

SERVICE_CATEGORIES = [
    "Shirt stitching",
    "Pant stitching",
    "Blouse stitching",
    "Kurta stitching",
    "Salwar suit stitching",
    "Saree alterations",
    "Lehenga stitching",
    "Bridal dress stitching",
    "Suit stitching",
    "Kidswear stitching",
    "Uniform stitching",
    "Clothing alterations",
    "Custom clothing designs",
]

APPOINTMENT_STATUSES = [
    "Pending",
    "Confirmed",
    "Rejected",
    "Rescheduled",
    "Cancelled",
    "Completed",
]

ORDER_STAGES = [
    "Order placed",
    "Order confirmed",
    "Measurements collected",
    "Fabric received",
    "Fabric cutting",
    "Stitching in progress",
    "Quality checking",
    "Ready for delivery or pickup",
    "Out for delivery",
    "Delivered or collected",
]
ALL_ORDER_STATUSES = ORDER_STAGES + ["Cancelled"]

HOME_DELIVERY_STATUSES = [
    "Not scheduled",
    "Scheduled",
    "Ready for dispatch",
    "Out for delivery",
    "Delivered",
    "Rescheduled",
    "Cancelled",
]

PICKUP_STATUSES = [
    "Not scheduled",
    "Scheduled",
    "Ready for pickup",
    "Collected",
    "Rescheduled",
    "Cancelled",
]

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_PHOTOS_PER_ORDER = 5

OTP_VALIDITY_SECONDS = 300       # 5 minutes
OTP_RESEND_COOLDOWN_SECONDS = 60  # 60 seconds
OTP_MAX_VERIFY_ATTEMPTS = 5
OTP_MAX_REQUESTS_PER_WINDOW = 5
OTP_RATE_WINDOW_SECONDS = 1800   # 30 minutes

DYNAMODB_TABLE_NAMES = [
    "Tailor_Users",
    "Tailor_Shops",
    "Tailor_Services",
    "Tailor_Slots",
    "Tailor_Appointments",
    "Tailor_Measurements",
    "Tailor_Orders",
    "Tailor_Payments",
    "Tailor_Deliveries",
    "Tailor_Reviews",
    "Tailor_OTP",
    "Tailor_Notifications",
]


# ---------------------------------------------------------------------------
# Application Initialization & Security Settings
# ---------------------------------------------------------------------------
app = Flask(__name__, template_folder="templates")

APP_MODE = os.environ.get("APP_MODE", "development").strip().lower()
if APP_MODE not in ("development", "production"):
    APP_MODE = "development"
IS_PRODUCTION = APP_MODE == "production"

_raw_secret = os.environ.get("FLASK_SECRET_KEY", "").strip()
if not _raw_secret or _raw_secret == "replace-with-a-strong-random-64-char-secret":
    if IS_PRODUCTION:
        raise RuntimeError(
            "FLASK_SECRET_KEY must be set to a strong random secret in production."
        )
    _raw_secret = "dev-only-tailor-booking-secret-change-in-production"

app.secret_key = _raw_secret
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024  # 30 MB request ceiling
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    True
    if IS_PRODUCTION
    else os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)

# Never allow development shortcuts in production
DEV_OTP_MODE = (
    False
    if IS_PRODUCTION
    else os.environ.get("DEV_OTP_MODE", "true").strip().lower() == "true"
)
USE_LOCAL_MOCK_DB = (
    False
    if IS_PRODUCTION
    else os.environ.get("USE_LOCAL_MOCK_DB", "true").strip().lower() == "true"
)

AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1").strip()
DYNAMODB_ENDPOINT_URL = os.environ.get("DYNAMODB_ENDPOINT_URL", "").strip() or None
DYNAMODB_TABLE_PREFIX = os.environ.get("DYNAMODB_TABLE_PREFIX", "").strip()
AWS_S3_BUCKET = os.environ.get("AWS_S3_BUCKET", "").strip()
S3_PRESIGNED_URL_EXPIRY = int(os.environ.get("S3_PRESIGNED_URL_EXPIRY", "900"))
SNS_SENDER_ID = os.environ.get("SNS_SENDER_ID", "TAILOR").strip()
SNS_SMS_TYPE = os.environ.get("SNS_SMS_TYPE", "Transactional").strip()

GOOGLE_MAPS_BROWSER_API_KEY = os.environ.get("GOOGLE_MAPS_BROWSER_API_KEY", "").strip()
GOOGLE_MAPS_SERVER_API_KEY = os.environ.get("GOOGLE_MAPS_SERVER_API_KEY", "").strip()

RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()

ADMIN_BOOTSTRAP_MOBILE = os.environ.get("ADMIN_BOOTSTRAP_MOBILE", "").strip()
TAX_RATE_PERCENT = Decimal(os.environ.get("TAX_RATE_PERCENT", "0") or "0")
PLATFORM_BASE_URL = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:5000").strip()

# Logging setup without exposing sensitive credentials or secrets
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tailor_booking")


# ---------------------------------------------------------------------------
# Helper Functions: Time, Money, Validation, Formatting
# ---------------------------------------------------------------------------
def now_ist() -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata."""
    return datetime.now(IST)


def now_iso() -> str:
    """Return ISO-8601 timestamp in Asia/Kolkata."""
    return now_ist().isoformat(timespec="seconds")


def format_ist_datetime(iso_str: Optional[str]) -> str:
    """Format an ISO timestamp cleanly in IST for templates."""
    if not iso_str:
        return "-"
    try:
        dt = datetime.fromisoformat(str(iso_str))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        else:
            dt = dt.astimezone(IST)
        return dt.strftime("%d %b %Y, %I:%M %p IST")
    except ValueError:
        return str(iso_str)


def format_inr(paise: Any) -> str:
    """Convert integer paise (or Decimal) to formatted INR currency string."""
    try:
        p = int(paise or 0)
    except (TypeError, ValueError):
        p = 0
    rupees = Decimal(p) / Decimal(100)
    if rupees == rupees.to_integral_value():
        return f"₹{int(rupees):,}"
    return f"₹{rupees:,.2f}"


def rupees_to_paise(rupees_val: Any) -> int:
    """Safely convert rupee input string/number into integer paise."""
    dec = Decimal(str(rupees_val).strip())
    if dec < 0:
        raise ValueError("Amount cannot be negative.")
    return int((dec * Decimal(100)).quantize(Decimal("1")))


def paise_to_rupees_float(paise: Any) -> float:
    """Convert integer paise to decimal rupee number for form defaults."""
    return float(Decimal(int(paise or 0)) / Decimal(100))


def normalize_indian_mobile(raw_mobile: str) -> Optional[str]:
    """
    Validate and normalize Indian mobile numbers to +91XXXXXXXXXX.
    Accepts '+919876543210', '919876543210', '09876543210', or '9876543210'.
    Rejects numbers not starting with 6, 7, 8, or 9 after +91.
    """
    if not raw_mobile:
        return None
    cleaned = re.sub(r"[\s\-()]+", "", raw_mobile.strip())
    if cleaned.startswith("+91"):
        digits = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        digits = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        digits = cleaned[1:]
    else:
        digits = cleaned
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return f"+91{digits}"
    return None


def mask_mobile(mobile: str) -> str:
    """Mask mobile number for logs and public displays (e.g., +91******3210)."""
    if not mobile or len(mobile) < 6:
        return "******"
    return f"{mobile[:3]}******{mobile[-4:]}"


def new_id(prefix: str) -> str:
    """Generate a unique readable identifier with a prefix."""
    ts = now_ist().strftime("%y%m%d")
    token = secrets.token_hex(4).upper()
    return f"{prefix}-{ts}-{token}"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometres between two coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


def is_placeholder(val: str) -> bool:
    """Check whether an API credential is unset or still a placeholder."""
    if not val:
        return True
    lowered = val.lower()
    return any(
        marker in lowered
        for marker in ("your-", "your_", "replace-with", "placeholder", "example")
    )


def razorpay_configured() -> bool:
    """Return True when real Razorpay test/live keys are configured."""
    return not is_placeholder(RAZORPAY_KEY_ID) and not is_placeholder(RAZORPAY_KEY_SECRET)


def s3_configured() -> bool:
    """Return True when a real S3 bucket name is configured."""
    return not is_placeholder(AWS_S3_BUCKET)


def google_browser_maps_configured() -> bool:
    return not is_placeholder(GOOGLE_MAPS_BROWSER_API_KEY)


def google_server_places_configured() -> bool:
    return not is_placeholder(GOOGLE_MAPS_SERVER_API_KEY)


def to_dynamo_safe(obj: Any) -> Any:
    """Convert floats/tuples recursively into DynamoDB-safe Decimals/lists."""
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: to_dynamo_safe(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [to_dynamo_safe(v) for v in obj]
    return obj


def from_dynamo_safe(obj: Any) -> Any:
    """Convert DynamoDB Decimals to int/float cleanly for JSON or templates."""
    if isinstance(obj, Decimal):
        if obj == obj.to_integral_value():
            return int(obj)
        return float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamo_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_dynamo_safe(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Local Development DynamoDB Emulator (Disabled in Production!)
# ---------------------------------------------------------------------------
class ConditionalCheckFailedException(Exception):
    """Mirrors DynamoDB ConditionalCheckFailedException in local dev mode."""


class LocalDynamoTable:
    """
    Lightweight thread-safe DynamoDB table emulator for Development Mode.
    Supports put_item, get_item, update_item, delete_item, query (GSI & PK),
    and scan with basic ConditionExpression and FilterExpression support.
    """

    def __init__(self, name: str, pk: str, store: Dict[str, Any], lock: threading.RLock, save_cb):
        self.name = name
        self.pk = pk
        self._store = store
        self._lock = lock
        self._save_cb = save_cb

    def _rows(self) -> Dict[str, Dict[str, Any]]:
        return self._store.setdefault("tables", {}).setdefault(self.name, {})

    def _eval_condition(self, item: Optional[Dict[str, Any]], expr: Optional[str],
                        names: Optional[Dict[str, str]], vals: Optional[Dict[str, Any]]) -> bool:
        if not expr:
            return True
        names = names or {}
        vals = vals or {}
        clauses = [c.strip() for c in expr.split(" AND ")]
        for clause in clauses:
            if clause.startswith("attribute_not_exists("):
                attr = clause[len("attribute_not_exists("):-1].strip()
                attr = names.get(attr, attr)
                if item is not None and attr in item:
                    return False
            elif clause.startswith("attribute_exists("):
                attr = clause[len("attribute_exists("):-1].strip()
                attr = names.get(attr, attr)
                if item is None or attr not in item:
                    return False
            elif "<" in clause:
                left, right = [p.strip() for p in clause.split("<", 1)]
                left_attr = names.get(left, left)
                right_attr = names.get(right, right)
                left_val = item.get(left_attr) if item else None
                right_val = vals[right] if right in vals else (item.get(right_attr) if item else None)
                if left_val is None or right_val is None or not (left_val < right_val):
                    return False
            elif "=" in clause:
                left, right = [p.strip() for p in clause.split("=", 1)]
                left_attr = names.get(left, left)
                left_val = item.get(left_attr) if item else None
                right_val = vals.get(right, right)
                if left_val != right_val:
                    return False
        return True

    def _match_boto_condition(self, item: Dict[str, Any], cond: Any) -> bool:
        if cond is None:
            return True
        expr = cond.get_expression()
        op = expr["operator"]
        values = expr["values"]
        if op == "AND":
            return all(self._match_boto_condition(item, sub) for sub in values)
        if op == "OR":
            return any(self._match_boto_condition(item, sub) for sub in values)
        if op == "NOT":
            return not self._match_boto_condition(item, values[0])
        attr_name = values[0].name
        actual = item.get(attr_name)
        if op in ("=", "EQ"):
            return actual == values[1]
        if op in ("<>", "NE"):
            return actual != values[1]
        if op in ("<", "LT"):
            return actual is not None and actual < values[1]
        if op in ("<=", "LTE"):
            return actual is not None and actual <= values[1]
        if op in (">", "GT"):
            return actual is not None and actual > values[1]
        if op in (">=", "GTE"):
            return actual is not None and actual >= values[1]
        if op in ("begins_with", "BEGINS_WITH"):
            return isinstance(actual, str) and actual.startswith(str(values[1]))
        if op in ("contains", "CONTAINS"):
            return actual is not None and values[1] in actual
        raise ValueError(f"Unsupported condition operator in LocalDynamoTable: {op}")

    def get_item(self, Key: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            key_val = Key[self.pk]
            row = self._rows().get(key_val)
            return {"Item": copy.deepcopy(row)} if row is not None else {}

    def put_item(
        self,
        Item: Dict[str, Any],
        ConditionExpression: Optional[str] = None,
        ExpressionAttributeNames: Optional[Dict[str, str]] = None,
        ExpressionAttributeValues: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            key_val = Item[self.pk]
            existing = self._rows().get(key_val)
            if not self._eval_condition(
                existing, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues
            ):
                raise ConditionalCheckFailedException("Conditional check failed on put_item")
            self._rows()[key_val] = copy.deepcopy(Item)
            self._save_cb()
            return {}

    def update_item(
        self,
        Key: Dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: Optional[str] = None,
        ExpressionAttributeNames: Optional[Dict[str, str]] = None,
        ExpressionAttributeValues: Optional[Dict[str, Any]] = None,
        ReturnValues: str = "NONE",
    ) -> Dict[str, Any]:
        with self._lock:
            names = ExpressionAttributeNames or {}
            vals = ExpressionAttributeValues or {}
            key_val = Key[self.pk]
            existing = self._rows().get(key_val)
            if not self._eval_condition(existing, ConditionExpression, names, vals):
                raise ConditionalCheckFailedException("Conditional check failed on update_item")
            item = copy.deepcopy(existing) if existing is not None else copy.deepcopy(Key)
            # Parse SET and ADD clauses cleanly
            expr = UpdateExpression.strip()
            parts = re.split(r"\b(SET|ADD)\b", expr)
            current_op = None
            for part in parts:
                token = part.strip()
                if token in ("SET", "ADD"):
                    current_op = token
                elif token and current_op == "SET":
                    for assignment in token.split(","):
                        left, right = [x.strip() for x in assignment.split("=", 1)]
                        attr = names.get(left, left)
                        item[attr] = copy.deepcopy(vals[right])
                elif token and current_op == "ADD":
                    for addition in token.split(","):
                        left, right = [x.strip() for x in addition.split(None, 1)]
                        attr = names.get(left, left)
                        item[attr] = item.get(attr, 0) + vals[right]
            self._rows()[key_val] = item
            self._save_cb()
            if ReturnValues == "ALL_NEW":
                return {"Attributes": copy.deepcopy(item)}
            return {}

    def delete_item(self, Key: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._rows().pop(Key[self.pk], None)
            self._save_cb()
            return {}

    def query(
        self,
        KeyConditionExpression: Any,
        IndexName: Optional[str] = None,
        FilterExpression: Any = None,
        ScanIndexForward: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            items = [
                copy.deepcopy(row)
                for row in self._rows().values()
                if self._match_boto_condition(row, KeyConditionExpression)
                and self._match_boto_condition(row, FilterExpression)
            ]
            if not ScanIndexForward:
                items.reverse()
            return {"Items": items, "Count": len(items)}

    def scan(self, FilterExpression: Any = None) -> Dict[str, Any]:
        with self._lock:
            items = [
                copy.deepcopy(row)
                for row in self._rows().values()
                if self._match_boto_condition(row, FilterExpression)
            ]
            return {"Items": items, "Count": len(items)}


class LocalDynamoManager:
    """Manages local JSON-backed mock tables for Development Mode."""

    TABLE_PKS = {
        "Tailor_Users": "mobile_number",
        "Tailor_Shops": "tailor_id",
        "Tailor_Services": "service_id",
        "Tailor_Slots": "slot_id",
        "Tailor_Appointments": "appointment_id",
        "Tailor_Measurements": "measurement_id",
        "Tailor_Orders": "order_id",
        "Tailor_Payments": "payment_id",
        "Tailor_Deliveries": "delivery_id",
        "Tailor_Reviews": "review_id",
        "Tailor_OTP": "mobile_number",
        "Tailor_Notifications": "notification_id",
    }

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self._lock = threading.RLock()
        self._store: Dict[str, Any] = {"tables": {}, "seeded": False}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.filepath.exists():
                try:
                    data = json.loads(self.filepath.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "tables" in data:
                        self._store = data
                except (OSError, json.JSONDecodeError):
                    logger.warning("Could not parse local_dev_db.json; starting clean.")

    def _save(self) -> None:
        with self._lock:
            serializable = from_dynamo_safe(self._store)
            self.filepath.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

    def table(self, name: str) -> LocalDynamoTable:
        pk = self.TABLE_PKS[name]
        return LocalDynamoTable(name, pk, self._store, self._lock, self._save)


# ---------------------------------------------------------------------------
# AWS / DynamoDB / S3 / SNS Clients
# ---------------------------------------------------------------------------
_local_db_manager: Optional[LocalDynamoManager] = None
_boto_ddb_resource = None
_boto_ddb_client = None
_boto_s3_client = None
_boto_sns_client = None


def _table_name(base_name: str) -> str:
    return f"{DYNAMODB_TABLE_PREFIX}{base_name}"


def get_local_db() -> LocalDynamoManager:
    global _local_db_manager
    if _local_db_manager is None:
        _local_db_manager = LocalDynamoManager(LOCAL_DEV_DB_FILE)
    return _local_db_manager


def get_ddb_resource():
    global _boto_ddb_resource
    if _boto_ddb_resource is None:
        kwargs: Dict[str, Any] = {"region_name": AWS_REGION}
        if DYNAMODB_ENDPOINT_URL:
            kwargs["endpoint_url"] = DYNAMODB_ENDPOINT_URL
        _boto_ddb_resource = boto3.resource("dynamodb", **kwargs)
    return _boto_ddb_resource


def get_ddb_client():
    global _boto_ddb_client
    if _boto_ddb_client is None:
        kwargs: Dict[str, Any] = {"region_name": AWS_REGION}
        if DYNAMODB_ENDPOINT_URL:
            kwargs["endpoint_url"] = DYNAMODB_ENDPOINT_URL
        _boto_ddb_client = boto3.client("dynamodb", **kwargs)
    return _boto_ddb_client


def get_s3_client():
    global _boto_s3_client
    if _boto_s3_client is None:
        _boto_s3_client = boto3.client("s3", region_name=AWS_REGION)
    return _boto_s3_client


def get_sns_client():
    global _boto_sns_client
    if _boto_sns_client is None:
        _boto_sns_client = boto3.client("sns", region_name=AWS_REGION)
    return _boto_sns_client


def db_table(name: str):
    """Return either the Local dev table wrapper or real Boto3 DynamoDB Table."""
    if USE_LOCAL_MOCK_DB:
        return get_local_db().table(name)
    return get_ddb_resource().Table(_table_name(name))


def is_conditional_error(exc: Exception) -> bool:
    """Detect conditional check / transaction cancellation across Boto3 and local mock."""
    if isinstance(exc, ConditionalCheckFailedException):
        return True
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        return code in ("ConditionalCheckFailedException", "TransactionCanceledException")
    return False


# ---------------------------------------------------------------------------
# Sample Data Seeding (Development Mode Only)
# ---------------------------------------------------------------------------
def seed_sample_data_if_needed(force: bool = False) -> None:
    """
    Seed clearly labelled [Sample] tailor shops, services, slots, and demo users
    in Development Mode only. Never runs when IS_PRODUCTION is True.
    """
    if IS_PRODUCTION:
        return

    if USE_LOCAL_MOCK_DB:
        mgr = get_local_db()
        if mgr._store.get("seeded") and not force:
            return
    elif not force:
        # Avoid scanning production-like tables automatically
        return

    now = now_iso()
    sample_users = [
        {
            "mobile_number": "+919876543210",
            "user_id": "USR-CUST-SAMPLE01",
            "full_name": "Ananya Sharma (Demo Customer)",
            "email": "ananya.demo@example.com",
            "role": "customer",
            "status": "active",
            "city": "Bengaluru",
            "address": "12th Main, Indiranagar",
            "pincode": "560038",
            "created_at": now,
            "updated_at": now,
        },
        {
            "mobile_number": "+919876500001",
            "user_id": "USR-TAILOR-SAMPLE01",
            "full_name": "Rajesh Verma",
            "role": "tailor",
            "status": "active",
            "city": "Bengaluru",
            "address": "100 Feet Road, Indiranagar",
            "pincode": "560038",
            "created_at": now,
            "updated_at": now,
        },
        {
            "mobile_number": "+919876500002",
            "user_id": "USR-TAILOR-SAMPLE02",
            "full_name": "Meena Iyer",
            "role": "tailor",
            "status": "active",
            "city": "Mumbai",
            "address": "Linking Road, Bandra West",
            "pincode": "400050",
            "created_at": now,
            "updated_at": now,
        },
        {
            "mobile_number": "+919999999999",
            "user_id": "USR-ADMIN-01",
            "full_name": "Platform Administrator",
            "role": "admin",
            "status": "active",
            "city": "Bengaluru",
            "created_at": now,
            "updated_at": now,
        },
    ]

    for u in sample_users:
        try:
            db_table("Tailor_Users").put_item(
                Item=to_dynamo_safe(u),
                ConditionExpression="attribute_not_exists(mobile_number)",
            )
        except Exception:
            pass

    sample_shops = [
        {
            "tailor_id": "TLR-SAMPLE-01",
            "owner_mobile": "+919876500001",
            "shop_name": "[Sample] Royal Stitch & Bespoke Tailors",
            "owner_name": "Rajesh Verma",
            "description": "Sample registered shop specializing in bespoke suits, shirts, kurtas, and formal alterations.",
            "address": "42, 100 Feet Road, Indiranagar",
            "area": "Indiranagar",
            "city": "Bengaluru",
            "city_lower": "bengaluru",
            "state": "Karnataka",
            "pincode": "560038",
            "latitude": Decimal("12.9784"),
            "longitude": Decimal("77.6408"),
            "opening_time": "10:00",
            "closing_time": "20:30",
            "working_days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
            "specialties": ["Suit stitching", "Shirt stitching", "Pant stitching", "Kurta stitching"],
            "delivery_available": True,
            "delivery_charge_paise": 6000,
            "delivery_days_ahead": 5,
            "delivery_slots": ["10:00 AM - 01:00 PM", "02:00 PM - 05:00 PM", "05:30 PM - 08:00 PM"],
            "approval_status": "approved",
            "avg_rating": Decimal("4.8"),
            "review_count": 2,
            "is_sample": True,
            "created_at": now,
        },
        {
            "tailor_id": "TLR-SAMPLE-02",
            "owner_mobile": "+919876500002",
            "shop_name": "[Sample] Zari & Silk Bridal Boutique",
            "owner_name": "Meena Iyer",
            "description": "Sample registered boutique for designer blouses, bridal lehengas, salwar suits, and saree fall-pico.",
            "address": "18, Linking Road, Bandra West",
            "area": "Bandra West",
            "city": "Mumbai",
            "city_lower": "mumbai",
            "state": "Maharashtra",
            "pincode": "400050",
            "latitude": Decimal("19.0607"),
            "longitude": Decimal("72.8362"),
            "opening_time": "10:30",
            "closing_time": "21:00",
            "working_days": ["Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "specialties": ["Bridal dress stitching", "Blouse stitching", "Lehenga stitching", "Salwar suit stitching"],
            "delivery_available": True,
            "delivery_charge_paise": 8000,
            "delivery_days_ahead": 7,
            "delivery_slots": ["11:00 AM - 02:00 PM", "03:00 PM - 06:00 PM"],
            "approval_status": "approved",
            "avg_rating": Decimal("4.9"),
            "review_count": 1,
            "is_sample": True,
            "created_at": now,
        },
    ]

    for s in sample_shops:
        try:
            db_table("Tailor_Shops").put_item(
                Item=to_dynamo_safe(s),
                ConditionExpression="attribute_not_exists(tailor_id)",
            )
        except Exception:
            pass

    sample_services = [
        ("SRV-SAMPLE-01", "TLR-SAMPLE-01", "Shirt stitching", "Custom Formal Shirt Stitching", "Precision collar & cuff fitting with hand-finished buttonholes.", 65000, 4),
        ("SRV-SAMPLE-02", "TLR-SAMPLE-01", "Pant stitching", "Tailored Trousers Stitching", "Pleated or slim-fit trousers stitched to exact measurements.", 75000, 4),
        ("SRV-SAMPLE-03", "TLR-SAMPLE-01", "Suit stitching", "Two-Piece Bespoke Suit", "Canvas-fused structured blazer and matching trousers.", 550000, 10),
        ("SRV-SAMPLE-04", "TLR-SAMPLE-01", "Kurta stitching", "Classic Cotton/Linen Kurta", "Comfortable festive and daily wear kurta tailoring.", 85000, 5),
        ("SRV-SAMPLE-05", "TLR-SAMPLE-01", "Clothing alterations", "Express Fit Alterations", "Hemming, waist tapering, sleeve adjustment.", 25000, 2),
        ("SRV-SAMPLE-06", "TLR-SAMPLE-02", "Blouse stitching", "Designer Padded Saree Blouse", "Princess-cut or boat-neck blouse with lining and tassels.", 120000, 5),
        ("SRV-SAMPLE-07", "TLR-SAMPLE-02", "Lehenga stitching", "Bridal & Festive Lehenga", "Can-can layered lehenga skirt with tailored choli.", 450000, 12),
        ("SRV-SAMPLE-08", "TLR-SAMPLE-02", "Salwar suit stitching", "Anarkali / Patiala Salwar Suit", "Custom churidar, palazzo, or salwar suit stitching.", 150000, 6),
        ("SRV-SAMPLE-09", "TLR-SAMPLE-02", "Saree alterations", "Saree Fall, Pico & Pre-Pleating", "Clean hand-stitched fall and ready-to-wear pleating.", 40000, 2),
    ]

    for sid, tid, cat, name, desc, price, days in sample_services:
        try:
            db_table("Tailor_Services").put_item(
                Item={
                    "service_id": sid,
                    "tailor_id": tid,
                    "category": cat,
                    "service_name": name,
                    "description": desc,
                    "starting_price_paise": price,
                    "estimated_days": days,
                    "is_available": True,
                    "created_at": now,
                },
                ConditionExpression="attribute_not_exists(service_id)",
            )
        except Exception:
            pass

    # Seed appointment slots for the next 7 days for both sample shops
    today = now_ist().date()
    times = ["10:30", "12:00", "14:30", "16:00", "18:00"]
    for day_offset in range(1, 8):
        d_str = (today + timedelta(days=day_offset)).isoformat()
        for tid in ("TLR-SAMPLE-01", "TLR-SAMPLE-02"):
            for t in times:
                slot_id = f"{tid}#{d_str}#{t}"
                try:
                    db_table("Tailor_Slots").put_item(
                        Item={
                            "slot_id": slot_id,
                            "tailor_id": tid,
                            "slot_date": d_str,
                            "slot_time": t,
                            "capacity": 1,
                            "booked_count": 0,
                            "is_booked": False,
                            "appointment_id": "",
                            "is_active": True,
                            "created_at": now,
                        },
                        ConditionExpression="attribute_not_exists(slot_id)",
                    )
                except Exception:
                    pass

    # Sample reviews on platform
    sample_reviews = [
        {
            "review_id": "REV-SAMPLE-01",
            "order_id": "ORD-SAMPLE-01",
            "tailor_id": "TLR-SAMPLE-01",
            "customer_mobile": "+919876543210",
            "customer_name": "Ananya Sharma",
            "overall_rating": 5,
            "stitching_quality_rating": 5,
            "timely_delivery_rating": 5,
            "customer_service_rating": 5,
            "review_text": "Impeccable fitting on the linen kurta and formal shirt. Delivered right on schedule!",
            "moderation_status": "approved",
            "created_at": now,
        },
        {
            "review_id": "REV-SAMPLE-02",
            "order_id": "ORD-SAMPLE-02",
            "tailor_id": "TLR-SAMPLE-02",
            "customer_mobile": "+919876543210",
            "customer_name": "Ananya Sharma",
            "overall_rating": 5,
            "stitching_quality_rating": 5,
            "timely_delivery_rating": 4,
            "customer_service_rating": 5,
            "review_text": "Beautifully finished bridal blouse and neat zari lining work.",
            "moderation_status": "approved",
            "created_at": now,
        },
    ]
    for rev in sample_reviews:
        try:
            db_table("Tailor_Reviews").put_item(
                Item=rev,
                ConditionExpression="attribute_not_exists(review_id)",
            )
        except Exception:
            pass

    if USE_LOCAL_MOCK_DB:
        mgr = get_local_db()
        mgr._store["seeded"] = True
        mgr._save()


# ---------------------------------------------------------------------------
# Notification & Amazon SNS Helper
# ---------------------------------------------------------------------------
def send_sms_notification(
    recipient_mobile: str,
    event_type: str,
    message: str,
    related_id: str = "",
    dedup_key: str = "",
) -> Dict[str, Any]:
    """
    Send a personalized transactional SMS via Amazon SNS to a specific mobile number.
    Never publishes customer-specific info to shared public SNS topics.
    Stores notification audit status in Tailor_Notifications and deduplicates when dedup_key is given.
    """
    if dedup_key:
        existing = db_table("Tailor_Notifications").query(
            IndexName="dedup_key-index",
            KeyConditionExpression=Key("dedup_key").eq(dedup_key),
        ).get("Items", [])
        if any(item.get("status") in ("SENT", "SKIPPED_DEV") for item in existing):
            return {"status": "DUPLICATE_SKIPPED", "notification_id": existing[0]["notification_id"]}

    notification_id = new_id("NTF")
    status = "FAILED"
    channel = "SNS_SMS"
    sns_message_id = ""
    error_detail = ""

    if DEV_OTP_MODE and not IS_PRODUCTION:
        channel = "DEV_CONSOLE"
        status = "SKIPPED_DEV"
        logger.info(
            "[DEV SMS - %s] To %s: %s",
            event_type,
            mask_mobile(recipient_mobile),
            message,
        )
    else:
        try:
            sns = get_sns_client()
            resp = sns.publish(
                PhoneNumber=recipient_mobile,
                Message=message,
                MessageAttributes={
                    "AWS.SNS.SMS.SenderID": {
                        "DataType": "String",
                        "StringValue": SNS_SENDER_ID[:11] or "TAILOR",
                    },
                    "AWS.SNS.SMS.SMSType": {
                        "DataType": "String",
                        "StringValue": SNS_SMS_TYPE or "Transactional",
                    },
                },
            )
            sns_message_id = resp.get("MessageId", "")
            status = "SENT"
        except (BotoCoreError, ClientError, Exception) as exc:
            error_detail = str(exc)[:250]
            status = "FAILED"
            logger.error("SNS SMS failed for %s (%s): %s", mask_mobile(recipient_mobile), event_type, error_detail)

    record = {
        "notification_id": notification_id,
        "dedup_key": dedup_key or notification_id,
        "recipient_mobile": recipient_mobile,
        "event_type": event_type,
        "message": message,
        "channel": channel,
        "status": status,
        "sns_message_id": sns_message_id,
        "error_detail": error_detail,
        "related_id": related_id,
        "created_at": now_iso(),
    }
    try:
        db_table("Tailor_Notifications").put_item(Item=to_dynamo_safe(record))
    except Exception as exc:
        logger.error("Could not log notification to DynamoDB: %s", exc)

    return record


# ---------------------------------------------------------------------------
# CSRF Protection, Session & Auth Decorators
# ---------------------------------------------------------------------------
def get_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        # External payment gateway webhook uses HMAC signature verification instead of session CSRF
        if request.path == "/api/payments/webhook":
            return None
        session_token = session.get("csrf_token")
        submitted_token = (
            request.form.get("csrf_token")
            or request.headers.get("X-CSRF-Token")
            or (request.get_json(silent=True) or {}).get("csrf_token")
        )
        if not session_token or not submitted_token or not hmac.compare_digest(
            str(session_token), str(submitted_token)
        ):
            if request.path.startswith("/api/"):
                return jsonify({"error": "Invalid or missing CSRF token. Please refresh the page."}), 403
            abort(403, description="Security validation (CSRF) failed. Please refresh and try again.")
    return None


@app.after_request
def apply_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def current_user() -> Optional[Dict[str, Any]]:
    mobile = session.get("user_mobile")
    if not mobile:
        return None
    try:
        resp = db_table("Tailor_Users").get_item(Key={"mobile_number": mobile})
        user = resp.get("Item")
        if not user:
            session.clear()
            return None
        return from_dynamo_safe(user)
    except Exception as exc:
        logger.error("Failed loading current user: %s", exc)
        return None


@app.context_processor
def inject_globals():
    user = current_user()
    tailor_shop = None
    if user and user.get("role") == "tailor":
        tailor_shop = get_shop_by_owner(user["mobile_number"])
    return {
        "csrf_token": get_csrf_token(),
        "current_user": user,
        "current_shop": tailor_shop,
        "app_mode": APP_MODE,
        "is_production": IS_PRODUCTION,
        "dev_otp_mode": DEV_OTP_MODE,
        "service_categories": SERVICE_CATEGORIES,
        "order_stages": ORDER_STAGES,
        "format_inr": format_inr,
        "format_ist": format_ist_datetime,
        "google_maps_browser_key": GOOGLE_MAPS_BROWSER_API_KEY if google_browser_maps_configured() else "",
    }


def login_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            flash("Please log in with your mobile number and OTP to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        if user.get("status") == "suspended":
            session.clear()
            flash("Your account has been suspended by the administrator.", "danger")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def role_required(*allowed_roles: str):
    def decorator(fn):
        @functools.wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user or user.get("role") not in allowed_roles:
                abort(403, description="You do not have permission to access this resource.")
            return fn(*args, **kwargs)
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Data Access Helpers
# ---------------------------------------------------------------------------
def get_shop_by_owner(owner_mobile: str) -> Optional[Dict[str, Any]]:
    items = db_table("Tailor_Shops").query(
        IndexName="owner_mobile-index",
        KeyConditionExpression=Key("owner_mobile").eq(owner_mobile),
    ).get("Items", [])
    return from_dynamo_safe(items[0]) if items else None


def get_shop_by_id(tailor_id: str) -> Optional[Dict[str, Any]]:
    item = db_table("Tailor_Shops").get_item(Key={"tailor_id": tailor_id}).get("Item")
    return from_dynamo_safe(item) if item else None


def get_approved_shops() -> List[Dict[str, Any]]:
    items = db_table("Tailor_Shops").query(
        IndexName="approval_status-index",
        KeyConditionExpression=Key("approval_status").eq("approved"),
    ).get("Items", [])
    return [from_dynamo_safe(i) for i in items]


def get_services_for_shop(tailor_id: str, only_available: bool = False) -> List[Dict[str, Any]]:
    items = db_table("Tailor_Services").query(
        IndexName="tailor_id-index",
        KeyConditionExpression=Key("tailor_id").eq(tailor_id),
    ).get("Items", [])
    services = [from_dynamo_safe(i) for i in items]
    if only_available:
        services = [s for s in services if s.get("is_available", True)]
    return services


def get_order_by_id(order_id: str) -> Optional[Dict[str, Any]]:
    item = db_table("Tailor_Orders").get_item(Key={"order_id": order_id}).get("Item")
    return from_dynamo_safe(item) if item else None


def user_can_access_order(user: Dict[str, Any], order: Dict[str, Any]) -> bool:
    if not user or not order:
        return False
    role = user.get("role")
    if role == "admin":
        return True
    if role == "customer":
        return order.get("customer_mobile") == user.get("mobile_number")
    if role == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        return bool(shop and order.get("tailor_id") == shop.get("tailor_id"))
    return False


def generate_design_photo_url(order_id: str, photo: Dict[str, Any]) -> str:
    """Return authorized URL (S3 presigned URL in cloud mode, or guarded local route in dev)."""
    if s3_configured() and photo.get("storage") == "s3":
        try:
            return get_s3_client().generate_presigned_url(
                "get_object",
                Params={"Bucket": AWS_S3_BUCKET, "Key": photo["key"]},
                ExpiresIn=S3_PRESIGNED_URL_EXPIRY,
            )
        except Exception as exc:
            logger.error("Failed generating S3 presigned URL: %s", exc)
    return url_for("serve_design_photo", order_id=order_id, photo_id=photo["photo_id"])


def refresh_tailor_rating(tailor_id: str) -> None:
    """Recalculate average platform rating for a tailor from approved reviews."""
    reviews = db_table("Tailor_Reviews").query(
        IndexName="tailor_id-index",
        KeyConditionExpression=Key("tailor_id").eq(tailor_id),
    ).get("Items", [])
    approved = [
        from_dynamo_safe(r)
        for r in reviews
        if r.get("moderation_status", "approved") == "approved"
    ]
    count = len(approved)
    avg = round(sum(r["overall_rating"] for r in approved) / count, 2) if count else 0.0
    db_table("Tailor_Shops").update_item(
        Key={"tailor_id": tailor_id},
        UpdateExpression="SET avg_rating = :avg, review_count = :cnt",
        ExpressionAttributeValues={":avg": Decimal(str(avg)), ":cnt": count},
    )


# ---------------------------------------------------------------------------
# OTP Hashing & Verification Logic
# ---------------------------------------------------------------------------
def _hash_otp(otp_code: str, salt: str) -> str:
    payload = f"{salt}:{otp_code}".encode("utf-8")
    return hmac.new(app.secret_key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def issue_otp(mobile_number: str, purpose: str, pending_role: str = "", pending_name: str = "") -> Tuple[bool, str, Optional[str]]:
    """
    Generate a 6-digit OTP, store its salted HMAC hash in Tailor_OTP with 5-minute TTL,
    enforce cooldown & rate limits, and dispatch via Amazon SNS (or Dev Console in dev mode).
    Returns (ok, user_message, dev_otp_preview_or_none).
    """
    now_ts = int(time.time())
    existing = db_table("Tailor_OTP").get_item(Key={"mobile_number": mobile_number}).get("Item")
    existing = from_dynamo_safe(existing) if existing else None

    request_count = 1
    window_start = now_ts
    if existing:
        last_sent = int(existing.get("last_sent_at", 0))
        elapsed = now_ts - last_sent
        if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
            wait = OTP_RESEND_COOLDOWN_SECONDS - elapsed
            return False, f"Please wait {wait} seconds before requesting another OTP.", None

        prev_window = int(existing.get("request_window_start", 0))
        if now_ts - prev_window < OTP_RATE_WINDOW_SECONDS:
            prev_count = int(existing.get("request_count", 0))
            if prev_count >= OTP_MAX_REQUESTS_PER_WINDOW:
                return False, "Too many OTP requests. Please try again after 30 minutes.", None
            request_count = prev_count + 1
            window_start = prev_window

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    otp_hash = _hash_otp(otp_code, salt)
    expires_at = now_ts + OTP_VALIDITY_SECONDS

    otp_item = {
        "mobile_number": mobile_number,
        "otp_hash": otp_hash,
        "otp_salt": salt,
        "purpose": purpose,
        "pending_role": pending_role,
        "pending_name": pending_name,
        "expires_at": expires_at,
        "ttl": expires_at,
        "last_sent_at": now_ts,
        "request_count": request_count,
        "request_window_start": window_start,
        "verify_attempts": 0,
        "used": False,
    }
    db_table("Tailor_OTP").put_item(Item=to_dynamo_safe(otp_item))

    sms_text = (
        f"Your Tailor Booking verification OTP is {otp_code}. "
        f"Valid for 5 minutes. Do not share this code with anyone."
    )
    if DEV_OTP_MODE and not IS_PRODUCTION:
        logger.info("[DEV OTP] Mobile %s | Purpose: %s | OTP: %s", mask_mobile(mobile_number), purpose, otp_code)
        send_sms_notification(mobile_number, "OTP", "[DEV OTP REDACTED IN LOG]", related_id=purpose)
        return True, "OTP generated in Development Mode (no SMS sent).", otp_code

    res = send_sms_notification(mobile_number, "OTP", sms_text, related_id=purpose)
    if res.get("status") == "FAILED":
        return False, "Unable to send SMS OTP right now. Check Amazon SNS configuration.", None
    return True, f"A 6-digit OTP has been sent to {mask_mobile(mobile_number)}.", None


def verify_otp_code(mobile_number: str, submitted_otp: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Verify OTP hash, expiry (5 min), attempt limits, and invalidate after success."""
    record = db_table("Tailor_OTP").get_item(Key={"mobile_number": mobile_number}).get("Item")
    record = from_dynamo_safe(record) if record else None
    if not record:
        return False, "No active OTP found. Please request a new OTP.", None

    if record.get("used"):
        return False, "This OTP has already been used. Please request a new OTP.", None

    now_ts = int(time.time())
    if now_ts > int(record.get("expires_at", 0)):
        return False, "Your OTP has expired (5-minute limit). Please request a new OTP.", None

    attempts = int(record.get("verify_attempts", 0))
    if attempts >= OTP_MAX_VERIFY_ATTEMPTS:
        return False, "Maximum verification attempts exceeded. Please request a new OTP.", None

    expected_hash = record.get("otp_hash", "")
    actual_hash = _hash_otp(submitted_otp.strip(), record.get("otp_salt", ""))
    if not hmac.compare_digest(expected_hash, actual_hash):
        new_attempts = attempts + 1
        db_table("Tailor_OTP").update_item(
            Key={"mobile_number": mobile_number},
            UpdateExpression="SET verify_attempts = :att",
            ExpressionAttributeValues={":att": new_attempts},
        )
        remaining = max(0, OTP_MAX_VERIFY_ATTEMPTS - new_attempts)
        return False, f"Invalid OTP. {remaining} attempt(s) remaining.", None

    # Invalidate OTP after successful verification
    db_table("Tailor_OTP").update_item(
        Key={"mobile_number": mobile_number},
        UpdateExpression="SET #u = :true",
        ExpressionAttributeNames={"#u": "used"},
        ExpressionAttributeValues={":true": True},
    )
    return True, "OTP verified successfully.", record


# ---------------------------------------------------------------------------
# Public Routes: Homepage, Services, About, Contact
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    seed_sample_data_if_needed()
    approved_shops = get_approved_shops()
    featured_shops = sorted(
        approved_shops, key=lambda s: float(s.get("avg_rating", 0)), reverse=True
    )[:4]

    # Collect approved reviews for homepage showcase
    all_reviews = db_table("Tailor_Reviews").scan(
        FilterExpression=Attr("moderation_status").eq("approved")
    ).get("Items", [])
    reviews = sorted(
        [from_dynamo_safe(r) for r in all_reviews],
        key=lambda r: r.get("created_at", ""),
        reverse=True,
    )[:3]

    return render_template(
        "index.html",
        featured_shops=featured_shops,
        reviews=reviews,
    )


@app.route("/services")
def services_page():
    seed_sample_data_if_needed()
    selected_cat = request.args.get("category", "").strip()
    approved_shops = {s["tailor_id"]: s for s in get_approved_shops()}
    raw_services = db_table("Tailor_Services").scan(
        FilterExpression=Attr("is_available").eq(True)
    ).get("Items", [])

    enriched = []
    for srv in raw_services:
        srv_clean = from_dynamo_safe(srv)
        shop = approved_shops.get(srv_clean.get("tailor_id"))
        if not shop:
            continue
        if selected_cat and srv_clean.get("category") != selected_cat:
            continue
        srv_clean["shop_name"] = shop["shop_name"]
        srv_clean["city"] = shop["city"]
        srv_clean["is_sample"] = shop.get("is_sample", False)
        enriched.append(srv_clean)

    return render_template(
        "services.html",
        services=enriched,
        selected_category=selected_cat,
    )


@app.route("/about")
def about_page():
    return render_template("about.html")


@app.route("/contact", methods=["GET", "POST"])
def contact_page():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        mobile_raw = request.form.get("mobile_number", "").strip()
        subject = request.form.get("subject", "").strip()
        message_body = request.form.get("message", "").strip()

        mobile = normalize_indian_mobile(mobile_raw) if mobile_raw else "NOT_PROVIDED"
        if not name or not subject or not message_body or (mobile_raw and not mobile):
            flash("Please provide your name, a valid +91 mobile number, subject, and message.", "danger")
            return redirect(url_for("contact_page"))

        complaint_id = new_id("CMP")
        item = {
            "notification_id": complaint_id,
            "dedup_key": complaint_id,
            "recipient_mobile": mobile or "+910000000000",
            "event_type": "COMPLAINT",
            "message": f"[{subject}] {name}: {message_body}",
            "channel": "WEB_FORM",
            "status": "OPEN",
            "sns_message_id": "",
            "error_detail": "",
            "related_id": subject,
            "created_at": now_iso(),
        }
        db_table("Tailor_Notifications").put_item(Item=to_dynamo_safe(item))
        flash("Thank you! Your inquiry/complaint has been submitted to our support team.", "success")
        return redirect(url_for("contact_page"))

    return render_template("contact.html")


# ---------------------------------------------------------------------------
# Authentication Routes: Register, Login, Verify OTP, Resend, Logout
# ---------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("dashboard_redirect"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        raw_mobile = request.form.get("mobile_number", "").strip()
        role = request.form.get("role", "customer").strip().lower()

        # Security: Never allow self-registration as admin
        if role not in ("customer", "tailor"):
            flash("Invalid account type selected. Only Customer or Tailor registration is permitted.", "danger")
            return redirect(url_for("register"))

        mobile = normalize_indian_mobile(raw_mobile)
        if not full_name or len(full_name) < 2:
            flash("Please enter your full name (at least 2 characters).", "danger")
            return redirect(url_for("register"))
        if not mobile:
            flash("Please enter a valid 10-digit Indian mobile number (+91).", "danger")
            return redirect(url_for("register"))

        existing = db_table("Tailor_Users").get_item(Key={"mobile_number": mobile}).get("Item")
        if existing:
            flash("This mobile number is already registered. Please log in instead.", "warning")
            return redirect(url_for("login"))

        ok, msg, dev_otp = issue_otp(mobile, purpose="register", pending_role=role, pending_name=full_name)
        if not ok:
            flash(msg, "danger")
            return redirect(url_for("register"))

        session["otp_mobile"] = mobile
        session["otp_purpose"] = "register"
        if dev_otp and DEV_OTP_MODE and not IS_PRODUCTION:
            session["dev_otp_preview"] = dev_otp
        else:
            session.pop("dev_otp_preview", None)
        flash(msg, "info")
        return redirect(url_for("verify_otp_page"))

    preselected_role = request.args.get("role", "customer")
    if preselected_role not in ("customer", "tailor"):
        preselected_role = "customer"
    return render_template("register.html", preselected_role=preselected_role)


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard_redirect"))

    if request.method == "POST":
        raw_mobile = request.form.get("mobile_number", "").strip()
        mobile = normalize_indian_mobile(raw_mobile)
        if not mobile:
            flash("Please enter a valid Indian mobile number with +91 country code.", "danger")
            return redirect(url_for("login"))

        user = db_table("Tailor_Users").get_item(Key={"mobile_number": mobile}).get("Item")
        if not user:
            # Bootstrap admin account if configured by server operator
            if ADMIN_BOOTSTRAP_MOBILE and normalize_indian_mobile(ADMIN_BOOTSTRAP_MOBILE) == mobile:
                admin_user = {
                    "mobile_number": mobile,
                    "user_id": new_id("USR-ADM"),
                    "full_name": "Platform Administrator",
                    "role": "admin",
                    "status": "active",
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                }
                db_table("Tailor_Users").put_item(Item=admin_user)
                user = admin_user
            else:
                flash("Mobile number not registered. Please create an account first.", "warning")
                return redirect(url_for("register"))

        if user.get("status") == "suspended":
            flash("This account has been suspended. Please contact support.", "danger")
            return redirect(url_for("login"))

        ok, msg, dev_otp = issue_otp(mobile, purpose="login")
        if not ok:
            flash(msg, "danger")
            return redirect(url_for("login"))

        session["otp_mobile"] = mobile
        session["otp_purpose"] = "login"
        if dev_otp and DEV_OTP_MODE and not IS_PRODUCTION:
            session["dev_otp_preview"] = dev_otp
        else:
            session.pop("dev_otp_preview", None)
        flash(msg, "info")
        return redirect(url_for("verify_otp_page"))

    return render_template("login.html")


@app.route("/verify-otp", methods=["GET", "POST"])
def verify_otp_page():
    mobile = session.get("otp_mobile")
    purpose = session.get("otp_purpose", "login")
    if not mobile:
        flash("Please enter your mobile number to receive an OTP.", "warning")
        return redirect(url_for("login"))

    if request.method == "POST":
        otp_code = request.form.get("otp", "").strip()
        if not re.fullmatch(r"\d{6}", otp_code):
            flash("Please enter a valid 6-digit numeric OTP.", "danger")
            return redirect(url_for("verify_otp_page"))

        ok, msg, otp_record = verify_otp_code(mobile, otp_code)
        if not ok:
            flash(msg, "danger")
            return redirect(url_for("verify_otp_page"))

        user = db_table("Tailor_Users").get_item(Key={"mobile_number": mobile}).get("Item")
        if not user and otp_record and otp_record.get("purpose") == "register":
            role = otp_record.get("pending_role", "customer")
            if role not in ("customer", "tailor"):
                role = "customer"
            user = {
                "mobile_number": mobile,
                "user_id": new_id("USR"),
                "full_name": otp_record.get("pending_name", "User"),
                "email": "",
                "role": role,
                "status": "active",
                "city": "",
                "address": "",
                "pincode": "",
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }
            try:
                db_table("Tailor_Users").put_item(
                    Item=user,
                    ConditionExpression="attribute_not_exists(mobile_number)",
                )
            except Exception as exc:
                if is_conditional_error(exc):
                    user = db_table("Tailor_Users").get_item(Key={"mobile_number": mobile}).get("Item")
                else:
                    raise

        if not user:
            flash("Account could not be loaded. Please try again.", "danger")
            return redirect(url_for("login"))

        # Establish clean authenticated session
        csrf = session.get("csrf_token")
        session.clear()
        session["csrf_token"] = csrf or secrets.token_urlsafe(32)
        session["user_mobile"] = user["mobile_number"]
        session["user_role"] = user["role"]
        session.permanent = True

        flash(f"Welcome, {user.get('full_name', 'User')}! Mobile verification successful.", "success")
        if user["role"] == "tailor" and not get_shop_by_owner(user["mobile_number"]):
            return redirect(url_for("tailor_registration"))
        return redirect(url_for("dashboard_redirect"))

    otp_rec = db_table("Tailor_OTP").get_item(Key={"mobile_number": mobile}).get("Item") or {}
    last_sent = int(otp_rec.get("last_sent_at", 0))
    cooldown_remaining = max(0, OTP_RESEND_COOLDOWN_SECONDS - (int(time.time()) - last_sent))

    return render_template(
        "verify_otp.html",
        masked_mobile=mask_mobile(mobile),
        purpose=purpose,
        cooldown_remaining=cooldown_remaining,
        dev_otp_preview=session.get("dev_otp_preview") if (DEV_OTP_MODE and not IS_PRODUCTION) else None,
    )


@app.route("/resend-otp", methods=["POST"])
def resend_otp():
    mobile = session.get("otp_mobile")
    purpose = session.get("otp_purpose", "login")
    if not mobile:
        return redirect(url_for("login"))

    existing_otp = db_table("Tailor_OTP").get_item(Key={"mobile_number": mobile}).get("Item") or {}
    ok, msg, dev_otp = issue_otp(
        mobile,
        purpose=purpose,
        pending_role=existing_otp.get("pending_role", ""),
        pending_name=existing_otp.get("pending_name", ""),
    )
    if ok and dev_otp and DEV_OTP_MODE and not IS_PRODUCTION:
        session["dev_otp_preview"] = dev_otp
    flash(msg, "info" if ok else "warning")
    return redirect(url_for("verify_otp_page"))


@app.route("/logout", methods=["POST", "GET"])
def logout():
    session.clear()
    flash("You have been safely logged out.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Dashboards & Profile
# ---------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard_redirect():
    user = current_user()
    role = user["role"]
    if role == "admin":
        return redirect(url_for("admin_dashboard"))
    if role == "tailor":
        return redirect(url_for("tailor_dashboard"))
    return redirect(url_for("customer_dashboard"))


@app.route("/customer/dashboard")
@role_required("customer")
def customer_dashboard():
    user = current_user()
    mobile = user["mobile_number"]

    appointments = [
        from_dynamo_safe(a)
        for a in db_table("Tailor_Appointments").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(mobile),
        ).get("Items", [])
    ]
    appointments.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    orders = [
        from_dynamo_safe(o)
        for o in db_table("Tailor_Orders").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(mobile),
        ).get("Items", [])
    ]
    orders.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    deliveries = [
        from_dynamo_safe(d)
        for d in db_table("Tailor_Deliveries").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(mobile),
        ).get("Items", [])
    ]
    deliveries.sort(key=lambda x: x.get("scheduled_date", ""), reverse=True)

    measurements = [
        from_dynamo_safe(m)
        for m in db_table("Tailor_Measurements").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(mobile),
        ).get("Items", [])
    ]

    return render_template(
        "customer_dashboard.html",
        appointments=appointments,
        orders=orders,
        deliveries=deliveries,
        measurements_count=len(measurements),
    )


@app.route("/tailor/dashboard")
@role_required("tailor")
def tailor_dashboard():
    user = current_user()
    shop = get_shop_by_owner(user["mobile_number"])
    if not shop:
        flash("Please complete your tailor shop registration first.", "info")
        return redirect(url_for("tailor_registration"))

    tid = shop["tailor_id"]
    appointments = [
        from_dynamo_safe(a)
        for a in db_table("Tailor_Appointments").query(
            IndexName="tailor_id-index",
            KeyConditionExpression=Key("tailor_id").eq(tid),
        ).get("Items", [])
    ]
    appointments.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    orders = [
        from_dynamo_safe(o)
        for o in db_table("Tailor_Orders").query(
            IndexName="tailor_id-index",
            KeyConditionExpression=Key("tailor_id").eq(tid),
        ).get("Items", [])
    ]
    orders.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    services = get_services_for_shop(tid)
    reviews = [
        from_dynamo_safe(r)
        for r in db_table("Tailor_Reviews").query(
            IndexName="tailor_id-index",
            KeyConditionExpression=Key("tailor_id").eq(tid),
        ).get("Items", [])
    ]

    total_earnings_paise = sum(
        int(o.get("final_price_paise") or 0)
        for o in orders
        if o.get("payment_status") == "Successful"
    )
    pending_appointments = sum(1 for a in appointments if a.get("status") == "Pending")
    active_orders = sum(
        1 for o in orders if o.get("order_status") not in ("Delivered or collected", "Cancelled")
    )

    return render_template(
        "tailor_dashboard.html",
        shop=shop,
        appointments=appointments[:10],
        orders=orders[:10],
        services_count=len(services),
        reviews=reviews[:5],
        total_earnings_paise=total_earnings_paise,
        pending_appointments=pending_appointments,
        active_orders=active_orders,
    )


@app.route("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    users = [from_dynamo_safe(u) for u in db_table("Tailor_Users").scan().get("Items", [])]
    shops = [from_dynamo_safe(s) for s in db_table("Tailor_Shops").scan().get("Items", [])]
    appointments = [from_dynamo_safe(a) for a in db_table("Tailor_Appointments").scan().get("Items", [])]
    orders = [from_dynamo_safe(o) for o in db_table("Tailor_Orders").scan().get("Items", [])]
    payments = [from_dynamo_safe(p) for p in db_table("Tailor_Payments").scan().get("Items", [])]
    deliveries = [from_dynamo_safe(d) for d in db_table("Tailor_Deliveries").scan().get("Items", [])]
    reviews = [from_dynamo_safe(r) for r in db_table("Tailor_Reviews").scan().get("Items", [])]
    complaints = [
        from_dynamo_safe(n)
        for n in db_table("Tailor_Notifications").scan(
            FilterExpression=Attr("event_type").eq("COMPLAINT")
        ).get("Items", [])
    ]

    total_gmv_paise = sum(
        int(p.get("amount_paise") or 0)
        for p in payments
        if p.get("payment_status") == "Successful"
    )

    stats = {
        "customers_count": sum(1 for u in users if u.get("role") == "customer"),
        "tailors_count": sum(1 for u in users if u.get("role") == "tailor"),
        "pending_shops": sum(1 for s in shops if s.get("approval_status") == "pending"),
        "approved_shops": sum(1 for s in shops if s.get("approval_status") == "approved"),
        "appointments_count": len(appointments),
        "orders_count": len(orders),
        "total_gmv_paise": total_gmv_paise,
        "open_complaints": sum(1 for c in complaints if c.get("status") == "OPEN"),
    }

    return render_template(
        "admin_dashboard.html",
        stats=stats,
        users=users,
        shops=shops,
        appointments=appointments[:25],
        orders=orders[:25],
        payments=payments[:25],
        deliveries=deliveries[:25],
        reviews=reviews,
        complaints=complaints,
    )


@app.route("/admin/tailors/<tailor_id>/status", methods=["POST"])
@role_required("admin")
def admin_update_shop_status(tailor_id: str):
    new_status = request.form.get("approval_status", "").strip().lower()
    if new_status not in ("approved", "rejected", "suspended", "pending"):
        flash("Invalid shop status.", "danger")
        return redirect(url_for("admin_dashboard"))

    shop = get_shop_by_id(tailor_id)
    if not shop:
        flash("Tailor shop not found.", "danger")
        return redirect(url_for("admin_dashboard"))

    db_table("Tailor_Shops").update_item(
        Key={"tailor_id": tailor_id},
        UpdateExpression="SET approval_status = :st",
        ExpressionAttributeValues={":st": new_status},
    )
    send_sms_notification(
        shop["owner_mobile"],
        "SHOP_APPROVAL",
        f"Your shop '{shop['shop_name']}' status is now: {new_status.upper()}.",
        related_id=tailor_id,
    )
    flash(f"Shop '{shop['shop_name']}' updated to {new_status}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users/<path:mobile_number>/status", methods=["POST"])
@role_required("admin")
def admin_update_user_status(mobile_number: str):
    new_status = request.form.get("status", "").strip().lower()
    if new_status not in ("active", "suspended"):
        flash("Invalid user status.", "danger")
        return redirect(url_for("admin_dashboard"))

    if mobile_number == current_user()["mobile_number"]:
        flash("You cannot suspend your own active admin session.", "warning")
        return redirect(url_for("admin_dashboard"))

    db_table("Tailor_Users").update_item(
        Key={"mobile_number": mobile_number},
        UpdateExpression="SET #s = :st, updated_at = :u",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":st": new_status, ":u": now_iso()},
    )
    flash(f"User {mask_mobile(mobile_number)} status updated to {new_status}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/reviews/<review_id>/moderate", methods=["POST"])
@role_required("admin")
def admin_moderate_review(review_id: str):
    mod_status = request.form.get("moderation_status", "").strip().lower()
    if mod_status not in ("approved", "flagged", "hidden"):
        flash("Invalid moderation status.", "danger")
        return redirect(url_for("admin_dashboard"))

    rev = db_table("Tailor_Reviews").get_item(Key={"review_id": review_id}).get("Item")
    if not rev:
        flash("Review not found.", "danger")
        return redirect(url_for("admin_dashboard"))

    db_table("Tailor_Reviews").update_item(
        Key={"review_id": review_id},
        UpdateExpression="SET moderation_status = :ms",
        ExpressionAttributeValues={":ms": mod_status},
    )
    refresh_tailor_rating(rev["tailor_id"])
    flash(f"Review {review_id} marked as {mod_status}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/complaints/<notification_id>/resolve", methods=["POST"])
@role_required("admin")
def admin_resolve_complaint(notification_id: str):
    db_table("Tailor_Notifications").update_item(
        Key={"notification_id": notification_id},
        UpdateExpression="SET #s = :st",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":st": "RESOLVED"},
    )
    flash(f"Complaint {notification_id} marked as resolved.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile_page():
    user = current_user()
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        city = request.form.get("city", "").strip()
        address = request.form.get("address", "").strip()
        pincode = request.form.get("pincode", "").strip()

        if not full_name:
            flash("Full name cannot be empty.", "danger")
            return redirect(url_for("profile_page"))
        if pincode and not re.fullmatch(r"\d{6}", pincode):
            flash("PIN code must be a valid 6-digit Indian postal code.", "danger")
            return redirect(url_for("profile_page"))

        db_table("Tailor_Users").update_item(
            Key={"mobile_number": user["mobile_number"]},
            UpdateExpression="SET full_name = :n, email = :e, city = :c, address = :a, pincode = :p, updated_at = :u",
            ExpressionAttributeValues={
                ":n": full_name,
                ":e": email,
                ":c": city,
                ":a": address,
                ":p": pincode,
                ":u": now_iso(),
            },
        )
        flash("Profile updated successfully.", "success")
        return redirect(url_for("profile_page"))

    return render_template("profile.html", user=user)


# ---------------------------------------------------------------------------
# Google Maps & Tailor Shop Discovery Routes
# ---------------------------------------------------------------------------
@app.route("/search-tailors")
def search_tailors():
    seed_sample_data_if_needed()
    query_text = request.args.get("q", "").strip()
    lat = request.args.get("lat", "").strip()
    lng = request.args.get("lng", "").strip()
    radius_km = request.args.get("radius", "10").strip()
    return render_template(
        "search_tailors.html",
        initial_query=query_text,
        initial_lat=lat,
        initial_lng=lng,
        initial_radius=radius_km,
        places_server_configured=google_server_places_configured(),
    )


@app.route("/api/maps/search")
def api_maps_search():
    """
    Search nearby tailor shops, strictly separating:
    1. Registered & approved Tailor_Shops available for online booking.
    2. Real nearby tailor shops discovered via Google Places API (New).
    Never fabricates fictional shops as Google Maps results.
    """
    seed_sample_data_if_needed()
    q = request.args.get("q", "").strip()
    lat_str = request.args.get("lat", "").strip()
    lng_str = request.args.get("lng", "").strip()
    try:
        radius_km = max(1.0, min(50.0, float(request.args.get("radius", "10"))))
    except ValueError:
        radius_km = 10.0

    user_lat: Optional[float] = None
    user_lng: Optional[float] = None
    if lat_str and lng_str:
        try:
            user_lat = float(lat_str)
            user_lng = float(lng_str)
        except ValueError:
            user_lat, user_lng = None, None

    # 1. Search Registered & Approved Shops
    approved_shops = get_approved_shops()
    registered_results = []
    q_lower = q.lower()
    for shop in approved_shops:
        s_lat = shop.get("latitude")
        s_lng = shop.get("longitude")
        dist = None
        if user_lat is not None and user_lng is not None and s_lat is not None and s_lng is not None:
            dist = haversine_km(user_lat, user_lng, float(s_lat), float(s_lng))

        text_blob = " ".join([
            str(shop.get("shop_name", "")),
            str(shop.get("area", "")),
            str(shop.get("city", "")),
            str(shop.get("address", "")),
            str(shop.get("pincode", "")),
            " ".join(shop.get("specialties", [])),
        ]).lower()

        matches_text = (not q_lower) or (q_lower in text_blob)
        matches_radius = (dist is None) or (dist <= radius_km)
        if matches_text and (not q_lower or matches_radius or dist is None):
            if user_lat is not None and user_lng is not None and dist is not None and not q_lower and dist > radius_km:
                continue
            item = dict(shop)
            item["distance_km"] = dist
            item["directions_url"] = (
                f"https://www.google.com/maps/dir/?api=1&destination={s_lat},{s_lng}"
                if s_lat is not None and s_lng is not None
                else f"https://www.google.com/maps/search/?api=1&query={shop.get('shop_name','')}"
            )
            registered_results.append(item)

    if user_lat is not None and user_lng is not None:
        registered_results.sort(key=lambda x: (x["distance_km"] is None, x["distance_km"] or 9999))

    # 2. Search Google Places API (New) for real nearby shops
    google_places_results = []
    places_notice = ""
    if google_server_places_configured():
        search_terms = f"{q} tailor shop" if q else "tailor shop boutique stitching"
        payload: Dict[str, Any] = {
            "textQuery": search_terms,
            "regionCode": "IN",
            "maxResultCount": 10,
        }
        if user_lat is not None and user_lng is not None:
            payload["locationBias"] = {
                "circle": {
                    "center": {"latitude": user_lat, "longitude": user_lng},
                    "radius": radius_km * 1000.0,
                }
            }
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": GOOGLE_MAPS_SERVER_API_KEY,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.formattedAddress,"
                "places.location,places.rating,places.userRatingCount,"
                "places.regularOpeningHours.openNow,places.googleMapsUri"
            ),
        }
        try:
            resp = requests.post(
                "https://places.googleapis.com/v1/places:searchText",
                json=payload,
                headers=headers,
                timeout=8,
            )
            if resp.status_code == 200:
                data = resp.json()
                for place in data.get("places", []):
                    loc = place.get("location", {})
                    p_lat = loc.get("latitude")
                    p_lng = loc.get("longitude")
                    p_dist = (
                        haversine_km(user_lat, user_lng, p_lat, p_lng)
                        if (user_lat is not None and user_lng is not None and p_lat and p_lng)
                        else None
                    )
                    google_places_results.append({
                        "place_id": place.get("id", ""),
                        "name": (place.get("displayName") or {}).get("text", "Tailor Shop"),
                        "address": place.get("formattedAddress", ""),
                        "latitude": p_lat,
                        "longitude": p_lng,
                        "rating": place.get("rating"),
                        "user_rating_count": place.get("userRatingCount"),
                        "open_now": (place.get("regularOpeningHours") or {}).get("openNow"),
                        "google_maps_uri": place.get("googleMapsUri")
                        or f"https://www.google.com/maps/dir/?api=1&destination={p_lat},{p_lng}",
                        "distance_km": p_dist,
                    })
            else:
                places_notice = f"Google Places API returned status {resp.status_code}. Verify API billing and key restrictions."
                logger.warning("Google Places API error %s: %s", resp.status_code, resp.text[:200])
        except requests.RequestException as exc:
            places_notice = "Unable to reach Google Places API right now."
            logger.warning("Google Places request failed: %s", exc)
    else:
        places_notice = (
            "Google Places API (New) server key is not configured. Showing only registered platform tailor shops. "
            "Configure GOOGLE_MAPS_SERVER_API_KEY in .env to discover external Google Maps tailor shops."
        )

    return jsonify({
        "registered_shops": registered_results,
        "google_places_shops": google_places_results,
        "places_notice": places_notice,
    })


@app.route("/tailor/<tailor_id>")
def tailor_details(tailor_id: str):
    shop = get_shop_by_id(tailor_id)
    if not shop:
        abort(404, description="Tailor shop not found.")

    user = current_user()
    is_owner_or_admin = bool(
        user and (user["role"] == "admin" or shop["owner_mobile"] == user["mobile_number"])
    )
    if shop.get("approval_status") != "approved" and not is_owner_or_admin:
        abort(403, description="This tailor shop is pending approval or currently unavailable.")

    services = get_services_for_shop(tailor_id, only_available=True)
    today_str = now_ist().date().isoformat()
    slots = [
        from_dynamo_safe(sl)
        for sl in db_table("Tailor_Slots").query(
            IndexName="tailor_date-index",
            KeyConditionExpression=Key("tailor_id").eq(tailor_id) & Key("slot_date").gte(today_str),
        ).get("Items", [])
        if sl.get("is_active") and not sl.get("is_booked")
    ]
    slots.sort(key=lambda s: (s["slot_date"], s["slot_time"]))

    reviews = [
        from_dynamo_safe(r)
        for r in db_table("Tailor_Reviews").query(
            IndexName="tailor_id-index",
            KeyConditionExpression=Key("tailor_id").eq(tailor_id),
        ).get("Items", [])
        if r.get("moderation_status", "approved") == "approved"
    ]
    reviews.sort(key=lambda r: r.get("created_at", ""), reverse=True)

    return render_template(
        "tailor_details.html",
        shop=shop,
        services=services,
        upcoming_slots=slots[:12],
        reviews=reviews,
    )


# ---------------------------------------------------------------------------
# Tailor Shop Registration, Services & Slots Management
# ---------------------------------------------------------------------------
@app.route("/tailor/register-shop", methods=["GET", "POST"])
@role_required("tailor")
def tailor_registration():
    user = current_user()
    existing_shop = get_shop_by_owner(user["mobile_number"])

    if request.method == "POST":
        shop_name = request.form.get("shop_name", "").strip()
        description = request.form.get("description", "").strip()
        address = request.form.get("address", "").strip()
        area = request.form.get("area", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip()
        pincode = request.form.get("pincode", "").strip()
        opening_time = request.form.get("opening_time", "10:00").strip()
        closing_time = request.form.get("closing_time", "20:00").strip()
        lat_raw = request.form.get("latitude", "").strip()
        lng_raw = request.form.get("longitude", "").strip()
        delivery_available = request.form.get("delivery_available") == "on"
        delivery_charge_raw = request.form.get("delivery_charge", "0").strip() or "0"
        delivery_slots_raw = request.form.get("delivery_slots", "").strip()
        specialties = request.form.getlist("specialties")

        if not shop_name or not address or not city or not state or not re.fullmatch(r"\d{6}", pincode):
            flash("Please complete shop name, full address, city, state, and a valid 6-digit PIN code.", "danger")
            return redirect(url_for("tailor_registration"))

        try:
            delivery_charge_paise = rupees_to_paise(delivery_charge_raw)
        except ValueError:
            flash("Delivery charge must be a valid non-negative amount in INR.", "danger")
            return redirect(url_for("tailor_registration"))

        lat_val = Decimal(lat_raw) if lat_raw else Decimal("20.5937")
        lng_val = Decimal(lng_raw) if lng_raw else Decimal("78.9629")
        delivery_slots = [s.strip() for s in delivery_slots_raw.split(",") if s.strip()] or [
            "10:00 AM - 01:00 PM",
            "02:00 PM - 06:00 PM",
        ]

        if existing_shop:
            db_table("Tailor_Shops").update_item(
                Key={"tailor_id": existing_shop["tailor_id"]},
                UpdateExpression=(
                    "SET shop_name = :sn, description = :d, address = :ad, area = :ar, "
                    "city = :c, city_lower = :cl, #st = :s, pincode = :p, latitude = :lat, longitude = :lng, "
                    "opening_time = :ot, closing_time = :ct, specialties = :sp, "
                    "delivery_available = :da, delivery_charge_paise = :dc, delivery_slots = :ds"
                ),
                ExpressionAttributeNames={"#st": "state"},
                ExpressionAttributeValues={
                    ":sn": shop_name,
                    ":d": description,
                    ":ad": address,
                    ":ar": area,
                    ":c": city,
                    ":cl": city.lower(),
                    ":s": state,
                    ":p": pincode,
                    ":lat": lat_val,
                    ":lng": lng_val,
                    ":ot": opening_time,
                    ":ct": closing_time,
                    ":sp": specialties,
                    ":da": delivery_available,
                    ":dc": delivery_charge_paise,
                    ":ds": delivery_slots,
                },
            )
            flash("Tailor shop details updated successfully.", "success")
            return redirect(url_for("tailor_dashboard"))

        tailor_id = new_id("TLR")
        shop_item = {
            "tailor_id": tailor_id,
            "owner_mobile": user["mobile_number"],
            "shop_name": shop_name,
            "owner_name": user["full_name"],
            "description": description,
            "address": address,
            "area": area,
            "city": city,
            "city_lower": city.lower(),
            "state": state,
            "pincode": pincode,
            "latitude": lat_val,
            "longitude": lng_val,
            "opening_time": opening_time,
            "closing_time": closing_time,
            "working_days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
            "specialties": specialties,
            "delivery_available": delivery_available,
            "delivery_charge_paise": delivery_charge_paise,
            "delivery_days_ahead": 5,
            "delivery_slots": delivery_slots,
            "approval_status": "pending",
            "avg_rating": Decimal("0"),
            "review_count": 0,
            "is_sample": False,
            "created_at": now_iso(),
        }
        db_table("Tailor_Shops").put_item(Item=to_dynamo_safe(shop_item))
        flash("Your tailor shop has been registered and submitted for admin approval.", "success")
        return redirect(url_for("tailor_dashboard"))

    return render_template("tailor_registration.html", shop=existing_shop)


@app.route("/tailor/services", methods=["GET", "POST"])
@role_required("tailor")
def manage_services():
    user = current_user()
    shop = get_shop_by_owner(user["mobile_number"])
    if not shop:
        flash("Register your tailor shop first.", "warning")
        return redirect(url_for("tailor_registration"))

    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            category = request.form.get("category", "").strip()
            service_name = request.form.get("service_name", "").strip()
            description = request.form.get("description", "").strip()
            price_raw = request.form.get("starting_price", "").strip()
            days_raw = request.form.get("estimated_days", "3").strip()

            if category not in SERVICE_CATEGORIES or not service_name:
                flash("Please choose a valid category and service name.", "danger")
                return redirect(url_for("manage_services"))
            try:
                price_paise = rupees_to_paise(price_raw)
                est_days = max(1, int(days_raw))
            except ValueError:
                flash("Enter a valid starting price (INR) and estimated completion days.", "danger")
                return redirect(url_for("manage_services"))

            item = {
                "service_id": new_id("SRV"),
                "tailor_id": shop["tailor_id"],
                "category": category,
                "service_name": service_name,
                "description": description,
                "starting_price_paise": price_paise,
                "estimated_days": est_days,
                "is_available": True,
                "created_at": now_iso(),
            }
            db_table("Tailor_Services").put_item(Item=to_dynamo_safe(item))
            flash(f"Service '{service_name}' added.", "success")

        elif action == "edit":
            service_id = request.form.get("service_id", "").strip()
            srv = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item")
            if not srv or srv.get("tailor_id") != shop["tailor_id"]:
                abort(403)
            try:
                price_paise = rupees_to_paise(request.form.get("starting_price", "0"))
                est_days = max(1, int(request.form.get("estimated_days", "3")))
            except ValueError:
                flash("Invalid price or duration.", "danger")
                return redirect(url_for("manage_services"))

            is_available = request.form.get("is_available") == "on"
            db_table("Tailor_Services").update_item(
                Key={"service_id": service_id},
                UpdateExpression="SET service_name = :n, description = :d, starting_price_paise = :p, estimated_days = :e, is_available = :a",
                ExpressionAttributeValues={
                    ":n": request.form.get("service_name", srv["service_name"]).strip(),
                    ":d": request.form.get("description", srv.get("description", "")).strip(),
                    ":p": price_paise,
                    ":e": est_days,
                    ":a": is_available,
                },
            )
            flash("Service updated.", "success")

        elif action == "delete":
            service_id = request.form.get("service_id", "").strip()
            srv = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item")
            if not srv or srv.get("tailor_id") != shop["tailor_id"]:
                abort(403)
            db_table("Tailor_Services").delete_item(Key={"service_id": service_id})
            flash("Service removed.", "info")

        return redirect(url_for("manage_services"))

    services = get_services_for_shop(shop["tailor_id"])
    return render_template("manage_services.html", shop=shop, services=services)


@app.route("/tailor/slots", methods=["GET", "POST"])
@role_required("tailor")
def manage_slots():
    user = current_user()
    shop = get_shop_by_owner(user["mobile_number"])
    if not shop:
        flash("Register your tailor shop first.", "warning")
        return redirect(url_for("tailor_registration"))

    tid = shop["tailor_id"]
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "add":
            slot_date = request.form.get("slot_date", "").strip()
            times_list = [t.strip() for t in request.form.get("slot_times", "").split(",") if t.strip()]
            try:
                parsed_date = datetime.strptime(slot_date, "%Y-%m-%d").date()
            except ValueError:
                flash("Enter a valid date in YYYY-MM-DD format.", "danger")
                return redirect(url_for("manage_slots"))
            if parsed_date < now_ist().date():
                flash("Cannot create appointment slots for past dates.", "danger")
                return redirect(url_for("manage_slots"))

            created = 0
            for t in times_list:
                if not re.fullmatch(r"\d{2}:\d{2}", t):
                    continue
                slot_id = f"{tid}#{slot_date}#{t}"
                try:
                    db_table("Tailor_Slots").put_item(
                        Item={
                            "slot_id": slot_id,
                            "tailor_id": tid,
                            "slot_date": slot_date,
                            "slot_time": t,
                            "capacity": 1,
                            "booked_count": 0,
                            "is_booked": False,
                            "appointment_id": "",
                            "is_active": True,
                            "created_at": now_iso(),
                        },
                        ConditionExpression="attribute_not_exists(slot_id)",
                    )
                    created += 1
                except Exception:
                    pass
            flash(f"Added {created} appointment slot(s) for {slot_date}.", "success")

        elif action == "toggle":
            slot_id = request.form.get("slot_id", "").strip()
            sl = db_table("Tailor_Slots").get_item(Key={"slot_id": slot_id}).get("Item")
            if not sl or sl.get("tailor_id") != tid:
                abort(403)
            if sl.get("is_booked"):
                flash("Cannot disable a slot that currently has a booked appointment.", "warning")
            else:
                db_table("Tailor_Slots").update_item(
                    Key={"slot_id": slot_id},
                    UpdateExpression="SET is_active = :a",
                    ExpressionAttributeValues={":a": not bool(sl.get("is_active", True))},
                )
                flash("Slot availability toggled.", "info")

        return redirect(url_for("manage_slots"))

    today_str = now_ist().date().isoformat()
    slots = [
        from_dynamo_safe(s)
        for s in db_table("Tailor_Slots").query(
            IndexName="tailor_date-index",
            KeyConditionExpression=Key("tailor_id").eq(tid) & Key("slot_date").gte(today_str),
        ).get("Items", [])
    ]
    slots.sort(key=lambda s: (s["slot_date"], s["slot_time"]))
    return render_template("manage_slots.html", shop=shop, slots=slots)


# ---------------------------------------------------------------------------
# Appointment Booking, Cancellation & Rescheduling (Atomic Slot Locking)
# ---------------------------------------------------------------------------
def _reserve_slot_atomically(slot_id: str, appointment_id: str) -> bool:
    """
    Prevent double booking using DynamoDB conditional UpdateItem:
    Only succeeds if slot exists, is_active=True, and is_booked=False.
    """
    try:
        db_table("Tailor_Slots").update_item(
            Key={"slot_id": slot_id},
            UpdateExpression="SET is_booked = :true, booked_count = :one, appointment_id = :aid",
            ConditionExpression="attribute_exists(slot_id) AND is_active = :true AND is_booked = :false",
            ExpressionAttributeValues={
                ":true": True,
                ":false": False,
                ":one": 1,
                ":aid": appointment_id,
            },
        )
        return True
    except Exception as exc:
        if is_conditional_error(exc):
            return False
        raise


def _release_slot(slot_id: str) -> None:
    if not slot_id:
        return
    try:
        db_table("Tailor_Slots").update_item(
            Key={"slot_id": slot_id},
            UpdateExpression="SET is_booked = :false, booked_count = :zero, appointment_id = :empty",
            ExpressionAttributeValues={":false": False, ":zero": 0, ":empty": ""},
        )
    except Exception as exc:
        logger.error("Failed releasing slot %s: %s", slot_id, exc)


@app.route("/api/slots/<tailor_id>")
def api_available_slots(tailor_id: str):
    date_str = request.args.get("date", "").strip()
    now_dt = now_ist()
    today_str = now_dt.date().isoformat()
    current_hm = now_dt.strftime("%H:%M")

    if date_str:
        kce = Key("tailor_id").eq(tailor_id) & Key("slot_date").eq(date_str)
    else:
        kce = Key("tailor_id").eq(tailor_id) & Key("slot_date").gte(today_str)

    raw_slots = db_table("Tailor_Slots").query(
        IndexName="tailor_date-index",
        KeyConditionExpression=kce,
    ).get("Items", [])

    available = []
    for s in raw_slots:
        s_clean = from_dynamo_safe(s)
        if not s_clean.get("is_active") or s_clean.get("is_booked"):
            continue
        if s_clean["slot_date"] < today_str:
            continue
        if s_clean["slot_date"] == today_str and s_clean["slot_time"] <= current_hm:
            continue
        available.append(s_clean)

    available.sort(key=lambda x: (x["slot_date"], x["slot_time"]))
    return jsonify({"slots": available})


@app.route("/book-appointment", methods=["GET", "POST"])
@app.route("/book-appointment/<tailor_id>", methods=["GET", "POST"])
@role_required("customer")
def book_appointment(tailor_id: Optional[str] = None):
    seed_sample_data_if_needed()
    user = current_user()
    approved_shops = get_approved_shops()

    if request.method == "POST":
        sel_tailor_id = request.form.get("tailor_id", "").strip()
        service_id = request.form.get("service_id", "").strip()
        slot_id = request.form.get("slot_id", "").strip()
        purpose = request.form.get("purpose", "Measurement & Design Consultation").strip()
        special_instructions = request.form.get("special_instructions", "").strip()

        shop = get_shop_by_id(sel_tailor_id)
        if not shop or shop.get("approval_status") != "approved":
            flash("Appointments can only be booked with registered and approved tailor shops.", "danger")
            return redirect(url_for("book_appointment"))

        srv = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item")
        if not srv or srv.get("tailor_id") != sel_tailor_id:
            flash("Please select a valid service offered by this tailor shop.", "danger")
            return redirect(url_for("book_appointment", tailor_id=sel_tailor_id))

        slot = db_table("Tailor_Slots").get_item(Key={"slot_id": slot_id}).get("Item")
        if not slot or slot.get("tailor_id") != sel_tailor_id:
            flash("Selected appointment slot was not found.", "danger")
            return redirect(url_for("book_appointment", tailor_id=sel_tailor_id))

        # Prevent past date/time booking
        slot_dt_str = f"{slot['slot_date']} {slot['slot_time']}"
        slot_dt = datetime.strptime(slot_dt_str, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        if slot_dt <= now_ist():
            flash("Cannot book an appointment in the past. Please choose an upcoming slot.", "danger")
            return redirect(url_for("book_appointment", tailor_id=sel_tailor_id))

        appointment_id = new_id("APT")
        if not _reserve_slot_atomically(slot_id, appointment_id):
            flash("Sorry, that slot was just booked by another customer. Please choose another slot.", "warning")
            return redirect(url_for("book_appointment", tailor_id=sel_tailor_id))

        appt_item = {
            "appointment_id": appointment_id,
            "customer_mobile": user["mobile_number"],
            "customer_name": user["full_name"],
            "tailor_id": sel_tailor_id,
            "shop_name": shop["shop_name"],
            "service_id": service_id,
            "service_name": srv["service_name"],
            "slot_id": slot_id,
            "appointment_date": slot["slot_date"],
            "appointment_time": slot["slot_time"],
            "purpose": purpose,
            "special_instructions": special_instructions,
            "status": "Pending",
            "history": [
                {
                    "timestamp": now_iso(),
                    "action": "Booked",
                    "actor": user["mobile_number"],
                    "note": f"Slot {slot['slot_date']} at {slot['slot_time']} IST reserved.",
                }
            ],
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        db_table("Tailor_Appointments").put_item(Item=to_dynamo_safe(appt_item))

        send_sms_notification(
            user["mobile_number"],
            "APPOINTMENT_BOOKED",
            f"Appointment {appointment_id} requested at {shop['shop_name']} for {slot['slot_date']} {slot['slot_time']} IST.",
            related_id=appointment_id,
        )
        send_sms_notification(
            shop["owner_mobile"],
            "NEW_APPOINTMENT_REQUEST",
            f"New appointment {appointment_id} from {user['full_name']} on {slot['slot_date']} at {slot['slot_time']} IST.",
            related_id=appointment_id,
        )
        flash(f"Appointment {appointment_id} booked! Waiting for tailor confirmation.", "success")
        return redirect(url_for("appointments_list"))

    selected_shop = get_shop_by_id(tailor_id) if tailor_id else (approved_shops[0] if approved_shops else None)
    services = get_services_for_shop(selected_shop["tailor_id"], only_available=True) if selected_shop else []
    selected_service_id = request.args.get("service_id", "")

    return render_template(
        "appointment.html",
        shops=approved_shops,
        selected_shop=selected_shop,
        services=services,
        selected_service_id=selected_service_id,
        min_date=now_ist().date().isoformat(),
    )


@app.route("/appointments")
@login_required
def appointments_list():
    user = current_user()
    role = user["role"]
    if role == "customer":
        items = db_table("Tailor_Appointments").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(user["mobile_number"]),
        ).get("Items", [])
    elif role == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        items = (
            db_table("Tailor_Appointments").query(
                IndexName="tailor_id-index",
                KeyConditionExpression=Key("tailor_id").eq(shop["tailor_id"]),
            ).get("Items", [])
            if shop
            else []
        )
    else:
        items = db_table("Tailor_Appointments").scan().get("Items", [])

    appts = [from_dynamo_safe(a) for a in items]
    appts.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return render_template("appointments.html", appointments=appts)


@app.route("/appointments/<appointment_id>/action", methods=["POST"])
@login_required
def appointment_action(appointment_id: str):
    user = current_user()
    appt = db_table("Tailor_Appointments").get_item(Key={"appointment_id": appointment_id}).get("Item")
    if not appt:
        abort(404)
    appt = from_dynamo_safe(appt)

    shop = get_shop_by_id(appt["tailor_id"])
    is_customer = user["role"] == "customer" and appt["customer_mobile"] == user["mobile_number"]
    is_tailor = user["role"] == "tailor" and shop and shop["owner_mobile"] == user["mobile_number"]
    is_admin = user["role"] == "admin"
    if not (is_customer or is_tailor or is_admin):
        abort(403)

    action = request.form.get("action", "").strip().lower()
    note = request.form.get("note", "").strip()
    history = list(appt.get("history", []))

    if action == "confirm" and (is_tailor or is_admin):
        if appt["status"] not in ("Pending", "Rescheduled"):
            flash("Only pending or rescheduled appointments can be confirmed.", "warning")
            return redirect(url_for("appointments_list"))
        new_status = "Confirmed"
        history.append({"timestamp": now_iso(), "action": "Confirmed", "actor": user["mobile_number"], "note": note or "Confirmed by tailor"})
        db_table("Tailor_Appointments").update_item(
            Key={"appointment_id": appointment_id},
            UpdateExpression="SET #s = :st, history = :h, updated_at = :u",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": new_status, ":h": history, ":u": now_iso()},
        )
        send_sms_notification(
            appt["customer_mobile"],
            "APPOINTMENT_CONFIRMED",
            f"Your appointment {appointment_id} at {appt['shop_name']} on {appt['appointment_date']} {appt['appointment_time']} IST is CONFIRMED.",
            related_id=appointment_id,
        )
        flash(f"Appointment {appointment_id} confirmed.", "success")

    elif action == "reject" and (is_tailor or is_admin):
        _release_slot(appt.get("slot_id", ""))
        history.append({"timestamp": now_iso(), "action": "Rejected", "actor": user["mobile_number"], "note": note or "Rejected by tailor"})
        db_table("Tailor_Appointments").update_item(
            Key={"appointment_id": appointment_id},
            UpdateExpression="SET #s = :st, history = :h, updated_at = :u",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": "Rejected", ":h": history, ":u": now_iso()},
        )
        send_sms_notification(
            appt["customer_mobile"],
            "APPOINTMENT_REJECTED",
            f"Your appointment {appointment_id} at {appt['shop_name']} could not be accommodated. Please select another slot.",
            related_id=appointment_id,
        )
        flash(f"Appointment {appointment_id} rejected and slot released.", "info")

    elif action == "cancel" and (is_customer or is_tailor or is_admin):
        if appt["status"] in ("Completed", "Cancelled", "Rejected"):
            flash("This appointment cannot be cancelled.", "warning")
            return redirect(url_for("appointments_list"))
        _release_slot(appt.get("slot_id", ""))
        history.append({"timestamp": now_iso(), "action": "Cancelled", "actor": user["mobile_number"], "note": note or "Cancelled"})
        db_table("Tailor_Appointments").update_item(
            Key={"appointment_id": appointment_id},
            UpdateExpression="SET #s = :st, history = :h, updated_at = :u",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": "Cancelled", ":h": history, ":u": now_iso()},
        )
        # Process refund if any paid advance existed on a linked payment
        linked_orders = db_table("Tailor_Orders").query(
            IndexName="tailor_id-index",
            KeyConditionExpression=Key("tailor_id").eq(appt["tailor_id"]),
        ).get("Items", [])
        for lo in linked_orders:
            if lo.get("appointment_id") == appointment_id and lo.get("payment_status") == "Successful":
                _attempt_order_refund(lo["order_id"], "Appointment cancelled")

        send_sms_notification(
            appt["customer_mobile"],
            "APPOINTMENT_CANCELLED",
            f"Appointment {appointment_id} at {appt['shop_name']} has been cancelled.",
            related_id=appointment_id,
        )
        if shop:
            send_sms_notification(
                shop["owner_mobile"],
                "APPOINTMENT_CANCELLED",
                f"Appointment {appointment_id} ({appt['appointment_date']} {appt['appointment_time']}) was cancelled.",
                related_id=appointment_id,
            )
        flash(f"Appointment {appointment_id} cancelled and slot released.", "info")

    elif action == "reschedule" and (is_customer or is_tailor or is_admin):
        new_slot_id = request.form.get("new_slot_id", "").strip()
        if appt["status"] in ("Completed", "Cancelled", "Rejected"):
            flash("Completed or cancelled appointments cannot be rescheduled.", "warning")
            return redirect(url_for("appointments_list"))
        new_slot = db_table("Tailor_Slots").get_item(Key={"slot_id": new_slot_id}).get("Item")
        if not new_slot or new_slot.get("tailor_id") != appt["tailor_id"]:
            flash("Invalid new slot selected.", "danger")
            return redirect(url_for("appointments_list"))

        slot_dt = datetime.strptime(f"{new_slot['slot_date']} {new_slot['slot_time']}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        if slot_dt <= now_ist():
            flash("Cannot reschedule to a past date or time.", "danger")
            return redirect(url_for("appointments_list"))

        # Atomically reserve new slot first before releasing old slot
        if not _reserve_slot_atomically(new_slot_id, appointment_id):
            flash("Selected new slot is no longer available. Choose another.", "warning")
            return redirect(url_for("appointments_list"))

        _release_slot(appt.get("slot_id", ""))
        history.append({
            "timestamp": now_iso(),
            "action": "Rescheduled",
            "actor": user["mobile_number"],
            "note": f"Moved from {appt['appointment_date']} {appt['appointment_time']} to {new_slot['slot_date']} {new_slot['slot_time']}. {note}".strip(),
        })
        db_table("Tailor_Appointments").update_item(
            Key={"appointment_id": appointment_id},
            UpdateExpression="SET slot_id = :sid, appointment_date = :d, appointment_time = :t, #s = :st, history = :h, updated_at = :u",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":sid": new_slot_id,
                ":d": new_slot["slot_date"],
                ":t": new_slot["slot_time"],
                ":st": "Rescheduled",
                ":h": history,
                ":u": now_iso(),
            },
        )
        send_sms_notification(
            appt["customer_mobile"],
            "APPOINTMENT_RESCHEDULED",
            f"Appointment {appointment_id} rescheduled to {new_slot['slot_date']} at {new_slot['slot_time']} IST.",
            related_id=appointment_id,
        )
        if shop:
            send_sms_notification(
                shop["owner_mobile"],
                "APPOINTMENT_RESCHEDULED",
                f"Appointment {appointment_id} rescheduled to {new_slot['slot_date']} at {new_slot['slot_time']} IST.",
                related_id=appointment_id,
            )
        flash(f"Appointment {appointment_id} rescheduled to {new_slot['slot_date']} {new_slot['slot_time']}.", "success")

    elif action == "complete" and (is_tailor or is_admin):
        history.append({"timestamp": now_iso(), "action": "Completed", "actor": user["mobile_number"], "note": note or "Appointment completed"})
        db_table("Tailor_Appointments").update_item(
            Key={"appointment_id": appointment_id},
            UpdateExpression="SET #s = :st, history = :h, updated_at = :u",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": "Completed", ":h": history, ":u": now_iso()},
        )
        flash(f"Appointment {appointment_id} marked as completed.", "success")

    return redirect(url_for("appointments_list"))


# ---------------------------------------------------------------------------
# Measurements Management
# ---------------------------------------------------------------------------
@app.route("/measurements", methods=["GET", "POST"])
@login_required
def measurements_page():
    user = current_user()
    if user["role"] not in ("customer", "tailor", "admin"):
        abort(403)

    target_mobile = user["mobile_number"]
    if user["role"] == "tailor":
        requested_cust = request.args.get("customer_mobile") or request.form.get("customer_mobile", "")
        if requested_cust:
            target_mobile = normalize_indian_mobile(requested_cust) or requested_cust

    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "delete":
            mid = request.form.get("measurement_id", "").strip()
            m_item = db_table("Tailor_Measurements").get_item(Key={"measurement_id": mid}).get("Item")
            if not m_item or (user["role"] == "customer" and m_item["customer_mobile"] != user["mobile_number"]):
                abort(403)
            db_table("Tailor_Measurements").delete_item(Key={"measurement_id": mid})
            flash("Saved measurement profile deleted.", "info")
            return redirect(url_for("measurements_page"))

        profile_label = request.form.get("profile_label", "").strip() or "My Fit"
        garment_type = request.form.get("garment_type", "Shirt stitching").strip()
        unit = request.form.get("unit", "inches").strip().lower()
        if unit not in ("inches", "cm"):
            unit = "inches"

        # If tailor is recording for a customer, verify customer exists
        recorded_by_tailor_id = ""
        if user["role"] == "tailor":
            shop = get_shop_by_owner(user["mobile_number"])
            recorded_by_tailor_id = shop["tailor_id"] if shop else ""
            cust_mobile = normalize_indian_mobile(request.form.get("customer_mobile", ""))
            if not cust_mobile:
                flash("Enter a valid customer +91 mobile number when recording measurements.", "danger")
                return redirect(url_for("measurements_page"))
            target_mobile = cust_mobile

        measurement_id = request.form.get("measurement_id", "").strip()
        if measurement_id:
            existing = db_table("Tailor_Measurements").get_item(Key={"measurement_id": measurement_id}).get("Item")
            if not existing:
                abort(404)
            if user["role"] == "customer" and existing["customer_mobile"] != user["mobile_number"]:
                abort(403)
        else:
            measurement_id = new_id("MSR")

        fields = [
            "chest", "waist", "hip", "shoulder", "neck",
            "sleeve_length", "shirt_length", "trouser_length",
            "inseam", "blouse_length", "armhole",
        ]
        record: Dict[str, Any] = {
            "measurement_id": measurement_id,
            "customer_mobile": target_mobile,
            "recorded_by_tailor_id": recorded_by_tailor_id,
            "profile_label": profile_label,
            "garment_type": garment_type,
            "unit": unit,
            "additional_measurements": request.form.get("additional_measurements", "").strip(),
            "special_instructions": request.form.get("special_instructions", "").strip(),
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        for f in fields:
            val = request.form.get(f, "").strip()
            if val:
                try:
                    record[f] = Decimal(val)
                except Exception:
                    flash(f"Invalid numeric value for {f.replace('_', ' ')}.", "danger")
                    return redirect(url_for("measurements_page"))

        db_table("Tailor_Measurements").put_item(Item=to_dynamo_safe(record))
        flash(f"Measurements '{profile_label}' saved ({unit}).", "success")
        return redirect(url_for("measurements_page", customer_mobile=target_mobile if user["role"] == "tailor" else None))

    # Load saved measurements
    if user["role"] == "customer":
        saved = db_table("Tailor_Measurements").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(user["mobile_number"]),
        ).get("Items", [])
    elif user["role"] == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        if request.args.get("customer_mobile"):
            saved = db_table("Tailor_Measurements").query(
                IndexName="customer_mobile-index",
                KeyConditionExpression=Key("customer_mobile").eq(target_mobile),
            ).get("Items", [])
        else:
            saved = db_table("Tailor_Measurements").scan(
                FilterExpression=Attr("recorded_by_tailor_id").eq(shop["tailor_id"] if shop else "")
            ).get("Items", [])
    else:
        saved = db_table("Tailor_Measurements").scan().get("Items", [])

    saved_list = [from_dynamo_safe(m) for m in saved]
    saved_list.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return render_template("measurements.html", measurements=saved_list, target_mobile=target_mobile)


# ---------------------------------------------------------------------------
# Clothing Design Reference Photo Upload (Private S3 + Pillow Validation)
# ---------------------------------------------------------------------------
def _validate_and_store_design_image(file_storage, order_id: str) -> Dict[str, Any]:
    filename = secure_filename(file_storage.filename or "")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("Only JPG, JPEG, PNG, and WEBP image files are allowed.")

    raw_bytes = file_storage.read()
    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise ValueError("Each photo must be 5 MB or smaller.")

    # Validate actual image binary content using Pillow
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.verify()
        if img.format not in ALLOWED_PIL_FORMATS:
            raise ValueError("Unsupported or invalid image format.")
    except (UnidentifiedImageError, Exception) as exc:
        raise ValueError(f"Uploaded file is not a valid image: {exc}")

    photo_id = uuid.uuid4().hex
    clean_ext = "jpg" if ext == "jpeg" else ext
    object_key = f"designs/{order_id}/{photo_id}.{clean_ext}"
    content_type = f"image/{'jpeg' if clean_ext == 'jpg' else clean_ext}"

    if s3_configured():
        get_s3_client().put_object(
            Bucket=AWS_S3_BUCKET,
            Key=object_key,
            Body=raw_bytes,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )
        storage_mode = "s3"
    else:
        if IS_PRODUCTION:
            raise RuntimeError("AWS_S3_BUCKET must be configured in production.")
        dest_dir = LOCAL_DEV_UPLOADS_DIR / order_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / f"{photo_id}.{clean_ext}").write_bytes(raw_bytes)
        storage_mode = "local_dev"

    return {
        "photo_id": photo_id,
        "key": object_key,
        "filename": filename or f"{photo_id}.{clean_ext}",
        "ext": clean_ext,
        "content_type": content_type,
        "size_bytes": len(raw_bytes),
        "storage": storage_mode,
        "uploaded_at": now_iso(),
    }


@app.route("/upload-design", methods=["GET", "POST"])
@app.route("/orders/<order_id>/upload-design", methods=["GET", "POST"])
@login_required
def upload_design(order_id: Optional[str] = None):
    user = current_user()
    if user["role"] == "customer":
        orders = [
            from_dynamo_safe(o)
            for o in db_table("Tailor_Orders").query(
                IndexName="customer_mobile-index",
                KeyConditionExpression=Key("customer_mobile").eq(user["mobile_number"]),
            ).get("Items", [])
        ]
    elif user["role"] == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        orders = (
            [
                from_dynamo_safe(o)
                for o in db_table("Tailor_Orders").query(
                    IndexName="tailor_id-index",
                    KeyConditionExpression=Key("tailor_id").eq(shop["tailor_id"]),
                ).get("Items", [])
            ]
            if shop
            else []
        )
    else:
        orders = [from_dynamo_safe(o) for o in db_table("Tailor_Orders").scan().get("Items", [])]

    selected_order = get_order_by_id(order_id) if order_id else (orders[0] if orders else None)
    if selected_order and not user_can_access_order(user, selected_order):
        abort(403)

    if request.method == "POST":
        target_order_id = request.form.get("order_id", "").strip()
        target_order = get_order_by_id(target_order_id)
        if not target_order or not user_can_access_order(user, target_order):
            abort(403)

        action = request.form.get("action", "upload")
        photos = list(target_order.get("design_photo_keys", []))

        if action == "remove":
            photo_id = request.form.get("photo_id", "").strip()
            target_photo = next((p for p in photos if p["photo_id"] == photo_id), None)
            if target_photo:
                if s3_configured() and target_photo.get("storage") == "s3":
                    try:
                        get_s3_client().delete_object(Bucket=AWS_S3_BUCKET, Key=target_photo["key"])
                    except Exception as exc:
                        logger.warning("S3 delete failed: %s", exc)
                else:
                    local_file = LOCAL_DEV_UPLOADS_DIR / target_order_id / f"{photo_id}.{target_photo.get('ext', 'jpg')}"
                    if local_file.exists():
                        local_file.unlink()
                photos = [p for p in photos if p["photo_id"] != photo_id]
                db_table("Tailor_Orders").update_item(
                    Key={"order_id": target_order_id},
                    UpdateExpression="SET design_photo_keys = :p, updated_at = :u",
                    ExpressionAttributeValues={":p": photos, ":u": now_iso()},
                )
                flash("Reference photo removed.", "info")
            return redirect(url_for("upload_design", order_id=target_order_id))

        uploaded_files = [f for f in request.files.getlist("design_photos") if f and f.filename]
        if not uploaded_files:
            flash("Please choose at least one image to upload.", "warning")
            return redirect(url_for("upload_design", order_id=target_order_id))
        if len(photos) + len(uploaded_files) > MAX_PHOTOS_PER_ORDER:
            flash(f"You can attach up to {MAX_PHOTOS_PER_ORDER} reference photos per order.", "danger")
            return redirect(url_for("upload_design", order_id=target_order_id))

        added = 0
        for file_storage in uploaded_files:
            try:
                meta = _validate_and_store_design_image(file_storage, target_order_id)
                photos.append(meta)
                added += 1
            except ValueError as exc:
                flash(str(exc), "danger")

        if added:
            db_table("Tailor_Orders").update_item(
                Key={"order_id": target_order_id},
                UpdateExpression="SET design_photo_keys = :p, updated_at = :u",
                ExpressionAttributeValues={":p": photos, ":u": now_iso()},
            )
            flash(f"Successfully uploaded {added} reference photo(s) securely.", "success")
        return redirect(url_for("upload_design", order_id=target_order_id))

    photo_views = []
    if selected_order:
        for p in selected_order.get("design_photo_keys", []):
            pv = dict(p)
            pv["url"] = generate_design_photo_url(selected_order["order_id"], p)
            photo_views.append(pv)

    return render_template(
        "upload_design.html",
        orders=orders,
        selected_order=selected_order,
        photos=photo_views,
    )


@app.route("/design-photo/<order_id>/<photo_id>")
@login_required
def serve_design_photo(order_id: str, photo_id: str):
    """Serve private design photo only to the order's customer, assigned tailor, or admin."""
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)

    photo = next((p for p in order.get("design_photo_keys", []) if p.get("photo_id") == photo_id), None)
    if not photo:
        abort(404)

    if s3_configured() and photo.get("storage") == "s3":
        presigned = get_s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": AWS_S3_BUCKET, "Key": photo["key"]},
            ExpiresIn=S3_PRESIGNED_URL_EXPIRY,
        )
        return redirect(presigned)

    local_path = LOCAL_DEV_UPLOADS_DIR / order_id / f"{photo_id}.{photo.get('ext', 'jpg')}"
    if not local_path.exists():
        abort(404)
    return send_file(local_path, mimetype=photo.get("content_type", "image/jpeg"))


# ---------------------------------------------------------------------------
# Tailoring Orders, Quotations & 10-Stage Progress Tracking
# ---------------------------------------------------------------------------
@app.route("/orders")
@login_required
def orders_list():
    user = current_user()
    role = user["role"]
    if role == "customer":
        items = db_table("Tailor_Orders").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(user["mobile_number"]),
        ).get("Items", [])
        shop_appts = []
        cust_measurements = []
        services = []
    elif role == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        tid = shop["tailor_id"] if shop else ""
        items = (
            db_table("Tailor_Orders").query(
                IndexName="tailor_id-index",
                KeyConditionExpression=Key("tailor_id").eq(tid),
            ).get("Items", [])
            if tid
            else []
        )
        shop_appts = (
            [
                from_dynamo_safe(a)
                for a in db_table("Tailor_Appointments").query(
                    IndexName="tailor_id-index",
                    KeyConditionExpression=Key("tailor_id").eq(tid),
                ).get("Items", [])
                if a.get("status") in ("Confirmed", "Completed", "Pending")
            ]
            if tid
            else []
        )
        services = get_services_for_shop(tid) if tid else []
        cust_measurements = []
    else:
        items = db_table("Tailor_Orders").scan().get("Items", [])
        shop_appts, services, cust_measurements = [], [], []

    orders = [from_dynamo_safe(o) for o in items]
    orders.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    # Also allow customers to place a direct order with an approved shop
    approved_shops = get_approved_shops() if role == "customer" else []
    return render_template(
        "orders.html",
        orders=orders,
        shop_appts=shop_appts,
        services=services,
        approved_shops=approved_shops,
        cust_measurements=cust_measurements,
    )


@app.route("/orders/create", methods=["POST"])
@login_required
def create_order():
    user = current_user()
    role = user["role"]

    if role == "tailor":
        shop = get_shop_by_owner(user["mobile_number"])
        if not shop:
            flash("Register your tailor shop first.", "warning")
            return redirect(url_for("tailor_registration"))
        appointment_id = request.form.get("appointment_id", "").strip()
        if appointment_id:
            appt = db_table("Tailor_Appointments").get_item(Key={"appointment_id": appointment_id}).get("Item")
            if not appt or appt.get("tailor_id") != shop["tailor_id"]:
                abort(403)
            cust_mobile = appt["customer_mobile"]
            cust_name = appt["customer_name"]
            service_id = appt["service_id"]
            service_name = appt["service_name"]
        else:
            cust_mobile = normalize_indian_mobile(request.form.get("customer_mobile", ""))
            if not cust_mobile:
                flash("Provide a valid customer mobile number (+91).", "danger")
                return redirect(url_for("orders_list"))
            cust_user = db_table("Tailor_Users").get_item(Key={"mobile_number": cust_mobile}).get("Item")
            if not cust_user:
                flash("Customer mobile number not found on platform.", "danger")
                return redirect(url_for("orders_list"))
            cust_name = cust_user["full_name"]
            service_id = request.form.get("service_id", "").strip()
            srv = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item")
            if not srv or srv.get("tailor_id") != shop["tailor_id"]:
                flash("Select a valid service from your shop.", "danger")
                return redirect(url_for("orders_list"))
            service_name = srv["service_name"]

    elif role == "customer":
        tailor_id = request.form.get("tailor_id", "").strip()
        shop = get_shop_by_id(tailor_id)
        if not shop or shop.get("approval_status") != "approved":
            flash("Orders can only be placed with approved tailor shops.", "danger")
            return redirect(url_for("orders_list"))
        service_id = request.form.get("service_id", "").strip()
        srv = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item")
        if not srv or srv.get("tailor_id") != tailor_id:
            flash("Please choose a valid tailoring service.", "danger")
            return redirect(url_for("tailor_details", tailor_id=tailor_id))
        appointment_id = request.form.get("appointment_id", "").strip()
        cust_mobile = user["mobile_number"]
        cust_name = user["full_name"]
        service_name = srv["service_name"]
    else:
        abort(403)

    srv_rec = db_table("Tailor_Services").get_item(Key={"service_id": service_id}).get("Item") or {}
    try:
        quantity = max(1, int(request.form.get("quantity", "1")))
    except ValueError:
        quantity = 1

    est_unit_paise = int(srv_rec.get("starting_price_paise") or 50000)
    estimated_paise = est_unit_paise * quantity
    final_raw = request.form.get("final_price", "").strip()
    if final_raw and role == "tailor":
        try:
            final_paise = rupees_to_paise(final_raw)
        except ValueError:
            final_paise = estimated_paise
    else:
        final_paise = estimated_paise

    # Snapshot measurement so future edits to saved profile do not alter this order
    measurement_id = request.form.get("measurement_id", "").strip()
    measurement_snapshot: Dict[str, Any] = {}
    if measurement_id:
        m_item = db_table("Tailor_Measurements").get_item(Key={"measurement_id": measurement_id}).get("Item")
        if m_item and m_item.get("customer_mobile") == cust_mobile:
            measurement_snapshot = copy.deepcopy(from_dynamo_safe(m_item))

    est_days = int(srv_rec.get("estimated_days") or 5)
    expected_date = (
        request.form.get("expected_completion_date", "").strip()
        or (now_ist().date() + timedelta(days=est_days)).isoformat()
    )
    tax_paise = int((Decimal(final_paise) * TAX_RATE_PERCENT / Decimal(100)).quantize(Decimal("1")))
    order_id = new_id("ORD")
    ts = now_iso()

    order_item = {
        "order_id": order_id,
        "customer_mobile": cust_mobile,
        "customer_name": cust_name,
        "tailor_id": shop["tailor_id"],
        "shop_name": shop["shop_name"],
        "appointment_id": appointment_id,
        "service_id": service_id,
        "service_name": service_name,
        "quantity": quantity,
        "measurement_id": measurement_id,
        "measurement_snapshot": measurement_snapshot,
        "design_photo_keys": [],
        "special_instructions": request.form.get("special_instructions", "").strip(),
        "estimated_price_paise": estimated_paise,
        "final_price_paise": final_paise,
        "delivery_charge_paise": 0,
        "tax_paise": tax_paise,
        "total_payable_paise": final_paise + tax_paise,
        "quotation_approved": False,
        "order_date": now_ist().date().isoformat(),
        "expected_completion_date": expected_date,
        "payment_status": "Pending",
        "order_status": "Order placed",
        "status_history": [
            {"status": "Order placed", "timestamp": ts, "note": "Order created", "updated_by": user["mobile_number"]}
        ],
        "delivery_mode": "not_selected",
        "delivery_id": "",
        "created_at": ts,
        "updated_at": ts,
    }
    db_table("Tailor_Orders").put_item(Item=to_dynamo_safe(order_item))

    send_sms_notification(
        cust_mobile,
        "ORDER_PLACED",
        f"Tailoring order {order_id} ({service_name}) created at {shop['shop_name']}. Estimated total: {format_inr(final_paise)}.",
        related_id=order_id,
    )
    flash(f"Order {order_id} created successfully!", "success")
    return redirect(url_for("order_details", order_id=order_id))


@app.route("/orders/<order_id>")
@login_required
def order_details(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order:
        abort(404)
    if not user_can_access_order(user, order):
        abort(403)

    shop = get_shop_by_id(order["tailor_id"])
    photos = []
    for p in order.get("design_photo_keys", []):
        pv = dict(p)
        pv["url"] = generate_design_photo_url(order_id, p)
        photos.append(pv)

    delivery = None
    if order.get("delivery_id"):
        delivery = db_table("Tailor_Deliveries").get_item(Key={"delivery_id": order["delivery_id"]}).get("Item")
        delivery = from_dynamo_safe(delivery) if delivery else None

    payments = [
        from_dynamo_safe(p)
        for p in db_table("Tailor_Payments").query(
            IndexName="order_id-index",
            KeyConditionExpression=Key("order_id").eq(order_id),
        ).get("Items", [])
    ]

    cust_measurements = [
        from_dynamo_safe(m)
        for m in db_table("Tailor_Measurements").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(order["customer_mobile"]),
        ).get("Items", [])
    ]

    existing_review = db_table("Tailor_Reviews").query(
        IndexName="order_id-index",
        KeyConditionExpression=Key("order_id").eq(order_id),
    ).get("Items", [])

    return render_template(
        "order_details.html",
        order=order,
        shop=shop,
        photos=photos,
        delivery=delivery,
        payments=payments,
        cust_measurements=cust_measurements,
        has_review=bool(existing_review),
    )


@app.route("/orders/<order_id>/attach-measurement", methods=["POST"])
@login_required
def attach_order_measurement(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)
    measurement_id = request.form.get("measurement_id", "").strip()
    m_item = db_table("Tailor_Measurements").get_item(Key={"measurement_id": measurement_id}).get("Item")
    if not m_item or m_item.get("customer_mobile") != order["customer_mobile"]:
        flash("Measurement profile not found for this customer.", "danger")
        return redirect(url_for("order_details", order_id=order_id))

    snapshot = copy.deepcopy(from_dynamo_safe(m_item))
    db_table("Tailor_Orders").update_item(
        Key={"order_id": order_id},
        UpdateExpression="SET measurement_id = :mid, measurement_snapshot = :ms, updated_at = :u",
        ExpressionAttributeValues={":mid": measurement_id, ":ms": to_dynamo_safe(snapshot), ":u": now_iso()},
    )
    flash("Measurement snapshot attached to this order.", "success")
    return redirect(url_for("order_details", order_id=order_id))


@app.route("/orders/<order_id>/quote", methods=["POST"])
@role_required("tailor")
def tailor_set_quote(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)
    if order.get("payment_status") == "Successful":
        flash("Cannot modify quotation after payment has succeeded.", "warning")
        return redirect(url_for("order_details", order_id=order_id))

    try:
        final_paise = rupees_to_paise(request.form.get("final_price", "0"))
    except ValueError:
        flash("Invalid quotation price.", "danger")
        return redirect(url_for("order_details", order_id=order_id))

    expected_date = request.form.get("expected_completion_date", order.get("expected_completion_date", "")).strip()
    deliv_paise = int(order.get("delivery_charge_paise") or 0)
    tax_paise = int((Decimal(final_paise) * TAX_RATE_PERCENT / Decimal(100)).quantize(Decimal("1")))
    total_paise = final_paise + deliv_paise + tax_paise

    db_table("Tailor_Orders").update_item(
        Key={"order_id": order_id},
        UpdateExpression=(
            "SET final_price_paise = :fp, tax_paise = :tp, total_payable_paise = :tot, "
            "expected_completion_date = :ecd, quotation_approved = :qa, updated_at = :u"
        ),
        ExpressionAttributeValues={
            ":fp": final_paise,
            ":tp": tax_paise,
            ":tot": total_paise,
            ":ecd": expected_date,
            ":qa": False,
            ":u": now_iso(),
        },
    )
    send_sms_notification(
        order["customer_mobile"],
        "QUOTATION_SENT",
        f"Final quotation of {format_inr(final_paise)} set for order {order_id}. Please review and approve to pay.",
        related_id=order_id,
    )
    flash("Final quotation updated and sent to customer for approval.", "success")
    return redirect(url_for("order_details", order_id=order_id))


@app.route("/orders/<order_id>/approve-quote", methods=["POST"])
@role_required("customer")
def customer_approve_quote(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)

    history = list(order.get("status_history", []))
    new_status = order.get("order_status", "Order placed")
    if new_status == "Order placed":
        new_status = "Order confirmed"
        history.append({
            "status": "Order confirmed",
            "timestamp": now_iso(),
            "note": "Customer approved final quotation",
            "updated_by": user["mobile_number"],
        })

    db_table("Tailor_Orders").update_item(
        Key={"order_id": order_id},
        UpdateExpression="SET quotation_approved = :qa, order_status = :os, status_history = :sh, updated_at = :u",
        ExpressionAttributeValues={
            ":qa": True,
            ":os": new_status,
            ":sh": to_dynamo_safe(history),
            ":u": now_iso(),
        },
    )
    send_sms_notification(
        order["customer_mobile"],
        "ORDER_CONFIRMED",
        f"Order {order_id} quotation approved ({format_inr(order['total_payable_paise'])}). You may now schedule delivery and pay.",
        related_id=order_id,
    )
    flash("Quotation approved! You can now schedule delivery/pickup and proceed to payment.", "success")
    return redirect(url_for("order_details", order_id=order_id))


@app.route("/orders/<order_id>/status", methods=["POST"])
@role_required("tailor", "admin")
def update_order_status(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)

    new_status = request.form.get("order_status", "").strip()
    note = request.form.get("note", "").strip()
    if new_status not in ALL_ORDER_STATUSES:
        flash("Invalid order status selected.", "danger")
        return redirect(url_for("order_details", order_id=order_id))

    history = list(order.get("status_history", []))
    history.append({
        "status": new_status,
        "timestamp": now_iso(),
        "note": note or f"Updated to {new_status}",
        "updated_by": user["mobile_number"],
    })
    db_table("Tailor_Orders").update_item(
        Key={"order_id": order_id},
        UpdateExpression="SET order_status = :os, status_history = :sh, updated_at = :u",
        ExpressionAttributeValues={
            ":os": new_status,
            ":sh": to_dynamo_safe(history),
            ":u": now_iso(),
        },
    )

    # Trigger SNS SMS for key progress milestones
    milestone_map = {
        "Order confirmed": "ORDER_CONFIRMED",
        "Stitching in progress": "STITCHING_PROGRESS",
        "Ready for delivery or pickup": "ORDER_COMPLETED",
        "Out for delivery": "OUT_FOR_DELIVERY",
        "Delivered or collected": "ORDER_DELIVERED",
    }
    event_type = milestone_map.get(new_status, "ORDER_PROGRESS")
    send_sms_notification(
        order["customer_mobile"],
        event_type,
        f"Order {order_id} ({order['service_name']}) update: {new_status}. {note}".strip(),
        related_id=order_id,
    )
    flash(f"Order status updated to '{new_status}'.", "success")
    return redirect(url_for("order_details", order_id=order_id))


@app.route("/orders/<order_id>/tracking")
@login_required
def track_order(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order:
        abort(404)
    if not user_can_access_order(user, order):
        abort(403)

    current_idx = -1
    if order.get("order_status") in ORDER_STAGES:
        current_idx = ORDER_STAGES.index(order["order_status"])

    delivery = None
    if order.get("delivery_id"):
        delivery = db_table("Tailor_Deliveries").get_item(Key={"delivery_id": order["delivery_id"]}).get("Item")
        delivery = from_dynamo_safe(delivery) if delivery else None

    return render_template(
        "tracking.html",
        order=order,
        current_idx=current_idx,
        delivery=delivery,
    )


# ---------------------------------------------------------------------------
# Online Payment Integration (Razorpay UPI / QR + Webhook + Refunds)
# ---------------------------------------------------------------------------
def _attempt_order_refund(order_id: str, reason: str) -> None:
    payments = db_table("Tailor_Payments").query(
        IndexName="order_id-index",
        KeyConditionExpression=Key("order_id").eq(order_id),
    ).get("Items", [])
    for p in payments:
        if p.get("payment_status") == "Successful":
            refund_id = ""
            if razorpay_configured() and p.get("gateway_payment_id", "").startswith("pay_"):
                try:
                    rzp = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
                    res = rzp.payment.refund(p["gateway_payment_id"], {"amount": int(p["amount_paise"]), "notes": {"reason": reason}})
                    refund_id = res.get("id", "")
                except Exception as exc:
                    logger.error("Razorpay refund failed for %s: %s", p["payment_id"], exc)
            db_table("Tailor_Payments").update_item(
                Key={"payment_id": p["payment_id"]},
                UpdateExpression="SET payment_status = :ps, refund_id = :rid, updated_at = :u",
                ExpressionAttributeValues={":ps": "Refunded", ":rid": refund_id or "REFUND-INIT", ":u": now_iso()},
            )
            db_table("Tailor_Orders").update_item(
                Key={"order_id": order_id},
                UpdateExpression="SET payment_status = :ps, updated_at = :u",
                ExpressionAttributeValues={":ps": "Refunded", ":u": now_iso()},
            )


@app.route("/orders/<order_id>/checkout")
@role_required("customer")
def checkout_page(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        abort(403)
    if not order.get("quotation_approved"):
        flash("Please approve the final quotation before proceeding to payment.", "warning")
        return redirect(url_for("order_details", order_id=order_id))
    if order.get("payment_status") == "Successful":
        flash("This order is already paid.", "info")
        return redirect(url_for("order_details", order_id=order_id))

    shop = get_shop_by_id(order["tailor_id"])
    return render_template(
        "checkout.html",
        order=order,
        shop=shop,
        razorpay_ready=razorpay_configured(),
        razorpay_key_id=RAZORPAY_KEY_ID if razorpay_configured() else "",
    )


@app.route("/api/payments/create-order", methods=["POST"])
@role_required("customer")
def api_create_payment_order():
    user = current_user()
    data = request.get_json(silent=True) or {}
    order_id = str(data.get("order_id", "")).strip()
    payment_method = str(data.get("payment_method", "UPI")).strip()

    order = get_order_by_id(order_id)
    if not order or not user_can_access_order(user, order):
        return jsonify({"error": "Unauthorized or order not found."}), 403
    if not order.get("quotation_approved"):
        return jsonify({"error": "Customer must approve final quotation before payment."}), 400
    if order.get("payment_status") == "Successful":
        return jsonify({"error": "Order is already paid."}), 400

    # Calculate payable amount strictly on the backend from confirmed order price
    amount_paise = (
        int(order.get("final_price_paise") or 0)
        + int(order.get("delivery_charge_paise") or 0)
        + int(order.get("tax_paise") or 0)
    )
    if amount_paise <= 0:
        return jsonify({"error": "Invalid payable amount."}), 400

    payment_id = new_id("PAY")
    gateway_order_id = ""

    if razorpay_configured():
        try:
            rzp = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
            rzp_order = rzp.order.create({
                "amount": amount_paise,
                "currency": "INR",
                "receipt": payment_id,
                "notes": {"order_id": order_id, "customer_mobile": user["mobile_number"]},
            })
            gateway_order_id = rzp_order["id"]
        except Exception as exc:
            logger.error("Razorpay order creation failed: %s", exc)
            return jsonify({"error": "Payment gateway error while creating order."}), 502
    else:
        if IS_PRODUCTION:
            return jsonify({"error": "Payment gateway credentials are not configured in production."}), 503
        gateway_order_id = f"dev_rzp_order_{secrets.token_hex(6)}"

    payment_record = {
        "payment_id": payment_id,
        "order_id": order_id,
        "customer_mobile": user["mobile_number"],
        "tailor_id": order["tailor_id"],
        "amount_paise": amount_paise,
        "currency": "INR",
        "gateway": "razorpay",
        "gateway_order_id": gateway_order_id,
        "gateway_payment_id": "",
        "gateway_signature": "",
        "payment_method": payment_method,
        "payment_status": "Pending",
        "invoice_number": "",
        "webhook_processed_events": [],
        "refund_id": "",
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    db_table("Tailor_Payments").put_item(Item=to_dynamo_safe(payment_record))

    return jsonify({
        "payment_id": payment_id,
        "gateway_order_id": gateway_order_id,
        "amount_paise": amount_paise,
        "currency": "INR",
        "key_id": RAZORPAY_KEY_ID if razorpay_configured() else "DEV_TEST_SANDBOX",
        "razorpay_ready": razorpay_configured(),
        "customer_name": user["full_name"],
        "customer_mobile": user["mobile_number"],
        "customer_email": user.get("email", ""),
    })


def _finalize_successful_payment(payment: Dict[str, Any], gw_payment_id: str, gw_signature: str, method: str) -> str:
    """Idempotently mark payment & order as paid and assign unique invoice number."""
    if payment.get("payment_status") == "Successful":
        return payment.get("invoice_number", "")

    invoice_number = payment.get("invoice_number") or new_id("INV")
    db_table("Tailor_Payments").update_item(
        Key={"payment_id": payment["payment_id"]},
        UpdateExpression=(
            "SET payment_status = :ps, gateway_payment_id = :pid, "
            "gateway_signature = :sig, payment_method = :pm, invoice_number = :inv, updated_at = :u"
        ),
        ExpressionAttributeValues={
            ":ps": "Successful",
            ":pid": gw_payment_id,
            ":sig": gw_signature,
            ":pm": method or payment.get("payment_method", "UPI"),
            ":inv": invoice_number,
            ":u": now_iso(),
        },
    )
    db_table("Tailor_Orders").update_item(
        Key={"order_id": payment["order_id"]},
        UpdateExpression="SET payment_status = :ps, updated_at = :u",
        ExpressionAttributeValues={":ps": "Successful", ":u": now_iso()},
    )
    send_sms_notification(
        payment["customer_mobile"],
        "PAYMENT_CONFIRMED",
        f"Payment of {format_inr(payment['amount_paise'])} received for order {payment['order_id']}. Invoice {invoice_number} is ready.",
        related_id=payment["order_id"],
        dedup_key=f"PAY_SUCCESS_{payment['payment_id']}",
    )
    return invoice_number


@app.route("/api/payments/verify", methods=["POST"])
@role_required("customer")
def api_verify_payment():
    user = current_user()
    data = request.get_json(silent=True) or {}
    payment_id = str(data.get("payment_id", "")).strip()
    gw_order_id = str(data.get("razorpay_order_id", "")).strip()
    gw_payment_id = str(data.get("razorpay_payment_id", "")).strip()
    gw_signature = str(data.get("razorpay_signature", "")).strip()

    payment = db_table("Tailor_Payments").get_item(Key={"payment_id": payment_id}).get("Item")
    if not payment or payment.get("customer_mobile") != user["mobile_number"]:
        return jsonify({"error": "Payment record not found or unauthorized."}), 403
    payment = from_dynamo_safe(payment)

    if payment.get("gateway_order_id") != gw_order_id:
        return jsonify({"error": "Order ID mismatch."}), 400

    if payment.get("payment_status") == "Successful":
        return jsonify({"status": "Successful", "redirect_url": url_for("payment_status_page", payment_id=payment_id)})

    if not razorpay_configured():
        return jsonify({"error": "Real Razorpay verification requires configured test/live keys."}), 400

    try:
        rzp = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
        rzp.utility.verify_payment_signature({
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": gw_signature,
        })
        # Also verify payment status & amount directly from Razorpay server
        gw_payment = rzp.payment.fetch(gw_payment_id)
        if gw_payment.get("status") not in ("captured", "authorized") or int(gw_payment.get("amount", 0)) != int(payment["amount_paise"]):
            raise ValueError("Gateway payment status or amount mismatch.")
    except Exception as exc:
        logger.warning("Razorpay signature/status verification failed for %s: %s", payment_id, exc)
        db_table("Tailor_Payments").update_item(
            Key={"payment_id": payment_id},
            UpdateExpression="SET payment_status = :ps, gateway_payment_id = :pid, updated_at = :u",
            ExpressionAttributeValues={":ps": "Failed", ":pid": gw_payment_id, ":u": now_iso()},
        )
        return jsonify({"error": "Payment signature verification failed.", "status": "Failed"}), 400

    _finalize_successful_payment(payment, gw_payment_id, gw_signature, gw_payment.get("method", "UPI").upper())
    return jsonify({"status": "Successful", "redirect_url": url_for("payment_status_page", payment_id=payment_id)})


@app.route("/api/payments/dev-simulate", methods=["POST"])
@role_required("customer")
def api_dev_simulate_payment():
    """
    Development-only sandbox endpoint to test signature verification, failure,
    and duplicate handling locally when Razorpay test credentials are not set.
    Strictly disabled in production or when real Razorpay keys are active.
    """
    if IS_PRODUCTION or razorpay_configured():
        return jsonify({"error": "Development sandbox is disabled when production mode or real Razorpay keys are active."}), 403

    user = current_user()
    data = request.get_json(silent=True) or {}
    payment_id = str(data.get("payment_id", "")).strip()
    outcome = str(data.get("outcome", "success")).strip().lower()
    method = str(data.get("payment_method", "UPI")).strip()

    payment = db_table("Tailor_Payments").get_item(Key={"payment_id": payment_id}).get("Item")
    if not payment or payment.get("customer_mobile") != user["mobile_number"]:
        return jsonify({"error": "Unauthorized or payment not found."}), 403
    payment = from_dynamo_safe(payment)

    if outcome == "invalid_signature":
        db_table("Tailor_Payments").update_item(
            Key={"payment_id": payment_id},
            UpdateExpression="SET payment_status = :ps, updated_at = :u",
            ExpressionAttributeValues={":ps": "Failed", ":u": now_iso()},
        )
        return jsonify({"error": "Simulated invalid HMAC signature rejected.", "status": "Failed"}), 400

    if outcome == "failed":
        db_table("Tailor_Payments").update_item(
            Key={"payment_id": payment_id},
            UpdateExpression="SET payment_status = :ps, updated_at = :u",
            ExpressionAttributeValues={":ps": "Failed", ":u": now_iso()},
        )
        return jsonify({"status": "Failed", "redirect_url": url_for("payment_status_page", payment_id=payment_id)})

    if outcome == "success":
        # Verify internal HMAC signature using local dev secret
        gw_order_id = payment["gateway_order_id"]
        gw_pay_id = f"dev_pay_{secrets.token_hex(6)}"
        expected_sig = hmac.new(
            app.secret_key.encode("utf-8"),
            f"{gw_order_id}|{gw_pay_id}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        _finalize_successful_payment(payment, gw_pay_id, expected_sig, f"{method} (Dev Test)")
        return jsonify({"status": "Successful", "redirect_url": url_for("payment_status_page", payment_id=payment_id)})

    return jsonify({"error": "Unknown test outcome."}), 400


@app.route("/api/payments/webhook", methods=["POST"])
def api_payment_webhook():
    """Verify Razorpay webhook signature and enforce idempotent event processing."""
    raw_body = request.get_data(as_text=True)
    signature = request.headers.get("X-Razorpay-Signature", "")
    webhook_secret = RAZORPAY_WEBHOOK_SECRET or ("" if IS_PRODUCTION else app.secret_key)
    if not webhook_secret or not signature:
        return jsonify({"error": "Missing webhook signature or secret."}), 400

    expected_sig = hmac.new(
        webhook_secret.encode("utf-8"), raw_body.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, signature):
        logger.warning("Rejected Razorpay webhook with invalid signature.")
        return jsonify({"error": "Invalid webhook signature."}), 400

    payload = request.get_json(silent=True) or {}
    event_id = request.headers.get("X-Razorpay-Event-Id") or payload.get("event_id") or hashlib.sha256(raw_body.encode("utf-8")).hexdigest()
    event_name = payload.get("event", "")
    pay_entity = (((payload.get("payload") or {}).get("payment") or {}).get("entity") or {})
    gw_order_id = pay_entity.get("order_id", "")
    gw_payment_id = pay_entity.get("id", "")

    if not gw_order_id:
        return jsonify({"status": "ignored"}), 200

    matches = db_table("Tailor_Payments").query(
        IndexName="gateway_order_id-index",
        KeyConditionExpression=Key("gateway_order_id").eq(gw_order_id),
    ).get("Items", [])
    if not matches:
        return jsonify({"status": "order_not_found"}), 200

    payment = from_dynamo_safe(matches[0])
    processed_events = list(payment.get("webhook_processed_events", []))
    if event_id in processed_events:
        return jsonify({"status": "duplicate_ignored"}), 200

    processed_events.append(event_id)
    db_table("Tailor_Payments").update_item(
        Key={"payment_id": payment["payment_id"]},
        UpdateExpression="SET webhook_processed_events = :ev, updated_at = :u",
        ExpressionAttributeValues={":ev": processed_events, ":u": now_iso()},
    )

    if event_name == "payment.captured" and int(pay_entity.get("amount", 0)) == int(payment["amount_paise"]):
        _finalize_successful_payment(payment, gw_payment_id, signature, pay_entity.get("method", "UPI").upper())
    elif event_name == "payment.failed":
        if payment.get("payment_status") != "Successful":
            db_table("Tailor_Payments").update_item(
                Key={"payment_id": payment["payment_id"]},
                UpdateExpression="SET payment_status = :ps, gateway_payment_id = :pid, updated_at = :u",
                ExpressionAttributeValues={":ps": "Failed", ":pid": gw_payment_id, ":u": now_iso()},
            )

    return jsonify({"status": "ok"}), 200


@app.route("/payment-status/<payment_id>")
@login_required
def payment_status_page(payment_id: str):
    user = current_user()
    payment = db_table("Tailor_Payments").get_item(Key={"payment_id": payment_id}).get("Item")
    if not payment:
        abort(404)
    payment = from_dynamo_safe(payment)
    order = get_order_by_id(payment["order_id"])
    if not order or not user_can_access_order(user, order):
        abort(403)
    return render_template("payment_status.html", payment=payment, order=order)


# ---------------------------------------------------------------------------
# ReportLab Downloadable PDF Invoice
# ---------------------------------------------------------------------------
@app.route("/orders/<order_id>/invoice")
@login_required
def download_invoice(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order:
        abort(404)
    if not user_can_access_order(user, order):
        abort(403)

    payments = [
        from_dynamo_safe(p)
        for p in db_table("Tailor_Payments").query(
            IndexName="order_id-index",
            KeyConditionExpression=Key("order_id").eq(order_id),
        ).get("Items", [])
        if p.get("payment_status") == "Successful"
    ]
    if not payments:
        flash("PDF invoices are available only after a confirmed successful payment.", "warning")
        return redirect(url_for("order_details", order_id=order_id))

    payment = payments[-1]
    shop = get_shop_by_id(order["tailor_id"]) or {}
    delivery = None
    if order.get("delivery_id"):
        delivery = db_table("Tailor_Deliveries").get_item(Key={"delivery_id": order["delivery_id"]}).get("Item")

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    # Header bar (Navy Blue + Gold accent)
    pdf.setFillColor(colors.HexColor("#0F2342"))
    pdf.rect(0, height - 36 * mm, width, 36 * mm, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#D4AF37"))
    pdf.rect(0, height - 38 * mm, width, 2 * mm, fill=1, stroke=0)

    # Simple vector needle/thread emblem
    pdf.setStrokeColor(colors.HexColor("#D4AF37"))
    pdf.setLineWidth(1.8)
    pdf.circle(24 * mm, height - 18 * mm, 7 * mm, stroke=1, fill=0)
    pdf.line(19 * mm, height - 22 * mm, 29 * mm, height - 14 * mm)

    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(35 * mm, height - 16 * mm, "TAILOR BOOKING")
    pdf.setFont("Helvetica", 9.5)
    pdf.setFillColor(colors.HexColor("#F5E6B3"))
    pdf.drawString(35 * mm, height - 23 * mm, "Cloud-Based Tailoring & Delivery Platform | India")

    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawRightString(width - 18 * mm, height - 16 * mm, "PAYMENT RECEIPT & INVOICE")
    pdf.setFont("Helvetica", 9.5)
    pdf.drawRightString(width - 18 * mm, height - 23 * mm, f"Invoice No: {payment.get('invoice_number', '-')}")
    pdf.drawRightString(width - 18 * mm, height - 29 * mm, f"Date: {format_ist_datetime(payment.get('updated_at'))}")

    y = height - 50 * mm
    pdf.setFillColor(colors.HexColor("#0F2342"))
    pdf.setFont("Helvetica-Bold", 10.5)
    pdf.drawString(18 * mm, y, "Billed To (Customer)")
    pdf.drawString(110 * mm, y, "Tailor Shop Details")

    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica", 9.5)
    y -= 6 * mm
    pdf.drawString(18 * mm, y, f"Name: {order.get('customer_name', '-')}")
    pdf.drawString(110 * mm, y, f"Shop: {shop.get('shop_name', order.get('shop_name', '-'))}")
    y -= 5 * mm
    pdf.drawString(18 * mm, y, f"Mobile: {order.get('customer_mobile', '-')}")
    pdf.drawString(110 * mm, y, f"Address: {shop.get('address', '-')[:42]}")
    y -= 5 * mm
    pdf.drawString(18 * mm, y, f"Order ID: {order['order_id']}")
    pdf.drawString(110 * mm, y, f"City: {shop.get('city', '-')}, {shop.get('pincode', '')}")

    # Table Header
    y -= 14 * mm
    pdf.setFillColor(colors.HexColor("#F4EFE6"))
    pdf.rect(18 * mm, y - 2 * mm, width - 36 * mm, 8 * mm, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#0F2342"))
    pdf.setFont("Helvetica-Bold", 9.5)
    pdf.drawString(21 * mm, y + 0.5 * mm, "Tailoring Service")
    pdf.drawString(105 * mm, y + 0.5 * mm, "Qty")
    pdf.drawRightString(150 * mm, y + 0.5 * mm, "Stitching (INR)")
    pdf.drawRightString(width - 21 * mm, y + 0.5 * mm, "Amount (INR)")

    y -= 9 * mm
    pdf.setFillColor(colors.black)
    pdf.setFont("Helvetica", 9.5)
    stitch_rs = f"Rs. {paise_to_rupees_float(order['final_price_paise']):,.2f}"
    pdf.drawString(21 * mm, y, order.get("service_name", "Tailoring Service"))
    pdf.drawString(105 * mm, y, str(order.get("quantity", 1)))
    pdf.drawRightString(150 * mm, y, stitch_rs)
    pdf.drawRightString(width - 21 * mm, y, stitch_rs)

    y -= 7 * mm
    deliv_paise = int(order.get("delivery_charge_paise") or 0)
    pdf.drawString(21 * mm, y, f"Delivery / Pickup ({order.get('delivery_mode', 'shop_pickup').replace('_', ' ').title()})")
    pdf.drawRightString(width - 21 * mm, y, f"Rs. {paise_to_rupees_float(deliv_paise):,.2f}")

    tax_paise = int(order.get("tax_paise") or 0)
    if tax_paise > 0:
        y -= 7 * mm
        pdf.drawString(21 * mm, y, f"Configured Tax ({TAX_RATE_PERCENT}%)")
        pdf.drawRightString(width - 21 * mm, y, f"Rs. {paise_to_rupees_float(tax_paise):,.2f}")

    y -= 6 * mm
    pdf.setStrokeColor(colors.HexColor("#D4AF37"))
    pdf.line(18 * mm, y, width - 18 * mm, y)

    y -= 8 * mm
    pdf.setFont("Helvetica-Bold", 11)
    pdf.setFillColor(colors.HexColor("#0F2342"))
    total_rs = f"Rs. {paise_to_rupees_float(payment['amount_paise']):,.2f}"
    pdf.drawString(105 * mm, y, "Total Paid:")
    pdf.drawRightString(width - 21 * mm, y, total_rs)

    y -= 16 * mm
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(18 * mm, y, "Transaction & Delivery Summary")
    pdf.setFont("Helvetica", 9.5)
    pdf.setFillColor(colors.black)
    y -= 6 * mm
    pdf.drawString(18 * mm, y, f"Payment Status: {payment.get('payment_status')}   |   Method: {payment.get('payment_method')}")
    y -= 5 * mm
    pdf.drawString(18 * mm, y, f"Transaction Reference: {payment.get('gateway_payment_id') or payment['payment_id']}")
    y -= 5 * mm
    exp_deliv = delivery.get("scheduled_date") if delivery else order.get("expected_completion_date", "-")
    pdf.drawString(18 * mm, y, f"Expected Delivery / Completion Date: {exp_deliv}")

    pdf.setFont("Helvetica-Oblique", 8.5)
    pdf.setFillColor(colors.HexColor("#555555"))
    pdf.drawString(18 * mm, 20 * mm, "Computer-generated invoice from Tailor Booking. No physical signature required.")
    pdf.showPage()
    pdf.save()
    buf.seek(0)

    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{payment.get('invoice_number', order_id)}.pdf",
    )


# ---------------------------------------------------------------------------
# Delivery Scheduling & Tracking
# ---------------------------------------------------------------------------
@app.route("/orders/<order_id>/delivery", methods=["GET", "POST"])
@login_required
def delivery_page(order_id: str):
    user = current_user()
    order = get_order_by_id(order_id)
    if not order:
        abort(404)
    if not user_can_access_order(user, order):
        abort(403)

    shop = get_shop_by_id(order["tailor_id"]) or {}
    delivery = None
    if order.get("delivery_id"):
        delivery = db_table("Tailor_Deliveries").get_item(Key={"delivery_id": order["delivery_id"]}).get("Item")
        delivery = from_dynamo_safe(delivery) if delivery else None

    if request.method == "POST":
        action = request.form.get("action", "schedule")

        if action == "tailor_status" and user["role"] in ("tailor", "admin"):
            if not delivery:
                flash("Customer has not scheduled delivery/pickup yet.", "warning")
                return redirect(url_for("delivery_page", order_id=order_id))
            new_d_status = request.form.get("delivery_status", "").strip()
            valid = HOME_DELIVERY_STATUSES if delivery["delivery_mode"] == "home_delivery" else PICKUP_STATUSES
            if new_d_status not in valid:
                flash("Invalid delivery status for selected mode.", "danger")
                return redirect(url_for("delivery_page", order_id=order_id))

            history = list(delivery.get("history", []))
            history.append({"status": new_d_status, "timestamp": now_iso(), "actor": user["mobile_number"]})
            db_table("Tailor_Deliveries").update_item(
                Key={"delivery_id": delivery["delivery_id"]},
                UpdateExpression="SET delivery_status = :ds, history = :h, updated_at = :u",
                ExpressionAttributeValues={":ds": new_d_status, ":h": to_dynamo_safe(history), ":u": now_iso()},
            )

            # Sync order status for final dispatch / completion
            if new_d_status == "Out for delivery":
                db_table("Tailor_Orders").update_item(
                    Key={"order_id": order_id},
                    UpdateExpression="SET order_status = :os, updated_at = :u",
                    ExpressionAttributeValues={":os": "Out for delivery", ":u": now_iso()},
                )
            elif new_d_status in ("Delivered", "Collected"):
                db_table("Tailor_Orders").update_item(
                    Key={"order_id": order_id},
                    UpdateExpression="SET order_status = :os, updated_at = :u",
                    ExpressionAttributeValues={":os": "Delivered or collected", ":u": now_iso()},
                )

            send_sms_notification(
                order["customer_mobile"],
                "DELIVERY_UPDATE",
                f"Delivery update for order {order_id}: {new_d_status}.",
                related_id=delivery["delivery_id"],
            )
            flash(f"Delivery status updated to '{new_d_status}'.", "success")
            return redirect(url_for("delivery_page", order_id=order_id))

        # Schedule or reschedule by customer
        mode = request.form.get("delivery_mode", "shop_pickup").strip()
        if mode not in ("home_delivery", "shop_pickup"):
            flash("Invalid delivery option.", "danger")
            return redirect(url_for("delivery_page", order_id=order_id))

        if mode == "home_delivery" and not shop.get("delivery_available", True):
            flash("Home delivery is not offered by this shop; please choose shop pickup.", "warning")
            return redirect(url_for("delivery_page", order_id=order_id))

        sched_date = request.form.get("scheduled_date", "").strip()
        sched_slot = request.form.get("scheduled_slot", "").strip()
        try:
            parsed_d = datetime.strptime(sched_date, "%Y-%m-%d").date()
            if parsed_d < now_ist().date():
                raise ValueError("Past date")
        except ValueError:
            flash("Please choose today or a future date for delivery/pickup.", "danger")
            return redirect(url_for("delivery_page", order_id=order_id))

        deliv_charge = int(shop.get("delivery_charge_paise") or 0) if mode == "home_delivery" else 0
        payload = {
            "delivery_mode": mode,
            "scheduled_date": sched_date,
            "scheduled_slot": sched_slot or "10:00 AM - 01:00 PM",
            "delivery_instructions": request.form.get("delivery_instructions", "").strip(),
            "delivery_charge_paise": deliv_charge,
        }

        if mode == "home_delivery":
            rec_mobile = normalize_indian_mobile(request.form.get("recipient_mobile", user["mobile_number"]))
            rec_name = request.form.get("recipient_name", "").strip()
            pincode = request.form.get("pincode", "").strip()
            house = request.form.get("house_flat_no", "").strip()
            street = request.form.get("street", "").strip()
            city = request.form.get("city", "").strip()
            state = request.form.get("state", "").strip()
            if not rec_name or not rec_mobile or not house or not street or not city or not state or not re.fullmatch(r"\d{6}", pincode):
                flash("Please fill in complete home delivery address fields and a valid 6-digit PIN code.", "danger")
                return redirect(url_for("delivery_page", order_id=order_id))
            payload.update({
                "recipient_name": rec_name,
                "recipient_mobile": rec_mobile,
                "house_flat_no": house,
                "street": street,
                "landmark": request.form.get("landmark", "").strip(),
                "area": request.form.get("area", "").strip(),
                "city": city,
                "state": state,
                "pincode": pincode,
            })
        else:
            payload.update({
                "recipient_name": order["customer_name"],
                "recipient_mobile": order["customer_mobile"],
                "house_flat_no": "",
                "street": shop.get("address", ""),
                "landmark": "",
                "area": shop.get("area", ""),
                "city": shop.get("city", ""),
                "state": shop.get("state", ""),
                "pincode": shop.get("pincode", ""),
            })

        is_reschedule = delivery is not None
        delivery_id = delivery["delivery_id"] if is_reschedule else new_id("DLV")
        status_label = "Rescheduled" if is_reschedule else "Scheduled"
        history = list(delivery.get("history", [])) if is_reschedule else []
        history.append({"status": status_label, "timestamp": now_iso(), "actor": user["mobile_number"]})

        full_delivery = {
            "delivery_id": delivery_id,
            "order_id": order_id,
            "customer_mobile": order["customer_mobile"],
            "tailor_id": order["tailor_id"],
            "delivery_status": status_label,
            "reminder_sent": "PENDING",
            "reminder_sent_at": "",
            "history": history,
            "created_at": delivery["created_at"] if is_reschedule else now_iso(),
            "updated_at": now_iso(),
            **payload,
        }
        db_table("Tailor_Deliveries").put_item(Item=to_dynamo_safe(full_delivery))

        # Update order's delivery charge & total payable if not yet paid
        new_deliv_paise = deliv_charge if order.get("payment_status") != "Successful" else int(order.get("delivery_charge_paise") or 0)
        new_total = int(order["final_price_paise"]) + new_deliv_paise + int(order.get("tax_paise") or 0)
        db_table("Tailor_Orders").update_item(
            Key={"order_id": order_id},
            UpdateExpression="SET delivery_id = :did, delivery_mode = :dm, delivery_charge_paise = :dc, total_payable_paise = :tot, updated_at = :u",
            ExpressionAttributeValues={
                ":did": delivery_id,
                ":dm": mode,
                ":dc": new_deliv_paise,
                ":tot": new_total,
                ":u": now_iso(),
            },
        )

        event = "DELIVERY_RESCHEDULED" if is_reschedule else "DELIVERY_SCHEDULED"
        send_sms_notification(
            order["customer_mobile"],
            event,
            f"Order {order_id} {mode.replace('_', ' ')} {status_label.lower()} for {sched_date} ({payload['scheduled_slot']}).",
            related_id=delivery_id,
        )
        flash(f"Delivery {status_label.lower()} for {sched_date} ({payload['scheduled_slot']}).", "success")
        return redirect(url_for("delivery_page", order_id=order_id))

    return render_template(
        "delivery.html",
        order=order,
        shop=shop,
        delivery=delivery,
        home_statuses=HOME_DELIVERY_STATUSES,
        pickup_statuses=PICKUP_STATUSES,
        min_date=now_ist().date().isoformat(),
    )


# ---------------------------------------------------------------------------
# Ratings & Reviews
# ---------------------------------------------------------------------------
@app.route("/reviews", methods=["GET", "POST"])
@app.route("/orders/<order_id>/review", methods=["GET", "POST"])
def reviews_page(order_id: Optional[str] = None):
    user = current_user()
    target_order = get_order_by_id(order_id) if order_id else None

    if request.method == "POST":
        if not user or user["role"] != "customer":
            abort(403)
        ord_id = request.form.get("order_id", "").strip()
        order = get_order_by_id(ord_id)
        if not order or order["customer_mobile"] != user["mobile_number"]:
            abort(403)
        if order.get("order_status") != "Delivered or collected":
            flash("Verified reviews can only be submitted after your order is delivered or collected.", "warning")
            return redirect(url_for("order_details", order_id=ord_id))

        existing = db_table("Tailor_Reviews").query(
            IndexName="order_id-index",
            KeyConditionExpression=Key("order_id").eq(ord_id),
        ).get("Items", [])
        if existing:
            flash("You have already submitted a review for this completed order.", "warning")
            return redirect(url_for("order_details", order_id=ord_id))

        try:
            overall = max(1, min(5, int(request.form.get("overall_rating", "5"))))
            stitching = max(1, min(5, int(request.form.get("stitching_quality_rating", "5"))))
            timely = max(1, min(5, int(request.form.get("timely_delivery_rating", "5"))))
            service = max(1, min(5, int(request.form.get("customer_service_rating", "5"))))
        except ValueError:
            flash("Ratings must be between 1 and 5 stars.", "danger")
            return redirect(url_for("reviews_page", order_id=ord_id))

        review_text = request.form.get("review_text", "").strip()
        if not review_text:
            flash("Please write a short review about your tailoring experience.", "danger")
            return redirect(url_for("reviews_page", order_id=ord_id))

        review_item = {
            "review_id": new_id("REV"),
            "order_id": ord_id,
            "tailor_id": order["tailor_id"],
            "customer_mobile": user["mobile_number"],
            "customer_name": user["full_name"],
            "overall_rating": overall,
            "stitching_quality_rating": stitching,
            "timely_delivery_rating": timely,
            "customer_service_rating": service,
            "review_text": review_text,
            "moderation_status": "approved",
            "created_at": now_iso(),
        }
        db_table("Tailor_Reviews").put_item(Item=to_dynamo_safe(review_item))
        refresh_tailor_rating(order["tailor_id"])
        flash("Thank you! Your verified review has been published.", "success")
        return redirect(url_for("reviews_page"))

    all_reviews = [
        from_dynamo_safe(r)
        for r in db_table("Tailor_Reviews").scan(
            FilterExpression=Attr("moderation_status").eq("approved")
        ).get("Items", [])
    ]
    all_reviews.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    shops_map = {s["tailor_id"]: s["shop_name"] for s in get_approved_shops()}

    eligible_orders = []
    if user and user["role"] == "customer":
        cust_orders = db_table("Tailor_Orders").query(
            IndexName="customer_mobile-index",
            KeyConditionExpression=Key("customer_mobile").eq(user["mobile_number"]),
        ).get("Items", [])
        reviewed_order_ids = {r["order_id"] for r in all_reviews}
        eligible_orders = [
            from_dynamo_safe(o)
            for o in cust_orders
            if o.get("order_status") == "Delivered or collected" and o["order_id"] not in reviewed_order_ids
        ]

    return render_template(
        "reviews.html",
        reviews=all_reviews,
        shops_map=shops_map,
        target_order=target_order,
        eligible_orders=eligible_orders,
    )


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def handle_error(err):
    code = getattr(err, "code", 500)
    message = getattr(err, "description", "An unexpected error occurred.")
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), code
    return render_template("error.html", code=code, message=message), code


# ---------------------------------------------------------------------------
# Flask CLI Commands (DB Init, Dev Seed, Delivery & Appointment Reminders)
# ---------------------------------------------------------------------------
@app.cli.command("init-db")
def cli_init_db():
    """Create all 12 DynamoDB tables, GSIs, and OTP TTL in AWS or DynamoDB Local."""
    if USE_LOCAL_MOCK_DB:
        print("USE_LOCAL_MOCK_DB is true; local JSON store initializes automatically.")
        return

    client = get_ddb_client()
    table_specs = [
        ("Tailor_Users", "mobile_number", [("role-index", "role", "created_at"), ("user_id-index", "user_id", None)]),
        ("Tailor_Shops", "tailor_id", [("owner_mobile-index", "owner_mobile", None), ("approval_status-index", "approval_status", "created_at"), ("city-index", "city_lower", "approval_status")]),
        ("Tailor_Services", "service_id", [("tailor_id-index", "tailor_id", "category")]),
        ("Tailor_Slots", "slot_id", [("tailor_date-index", "tailor_id", "slot_date")]),
        ("Tailor_Appointments", "appointment_id", [("customer_mobile-index", "customer_mobile", "created_at"), ("tailor_id-index", "tailor_id", "appointment_date")]),
        ("Tailor_Measurements", "measurement_id", [("customer_mobile-index", "customer_mobile", "updated_at")]),
        ("Tailor_Orders", "order_id", [("customer_mobile-index", "customer_mobile", "created_at"), ("tailor_id-index", "tailor_id", "created_at")]),
        ("Tailor_Payments", "payment_id", [("order_id-index", "order_id", "created_at"), ("customer_mobile-index", "customer_mobile", "created_at"), ("gateway_order_id-index", "gateway_order_id", None)]),
        ("Tailor_Deliveries", "delivery_id", [("order_id-index", "order_id", None), ("customer_mobile-index", "customer_mobile", "scheduled_date"), ("tailor_id-index", "tailor_id", "scheduled_date"), ("reminder_status-index", "reminder_sent", "scheduled_date")]),
        ("Tailor_Reviews", "review_id", [("tailor_id-index", "tailor_id", "created_at"), ("order_id-index", "order_id", None)]),
        ("Tailor_OTP", "mobile_number", []),
        ("Tailor_Notifications", "notification_id", [("recipient_mobile-index", "recipient_mobile", "created_at"), ("dedup_key-index", "dedup_key", None)]),
    ]

    for base_name, pk, gsis in table_specs:
        tname = _table_name(base_name)
        attr_names = {pk}
        for _, gpk, gsk in gsis:
            attr_names.add(gpk)
            if gsk:
                attr_names.add(gsk)

        kwargs: Dict[str, Any] = {
            "TableName": tname,
            "KeySchema": [{"AttributeName": pk, "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": a, "AttributeType": "S"} for a in sorted(attr_names)],
            "BillingMode": "PAY_PER_REQUEST",
        }
        if gsis:
            kwargs["GlobalSecondaryIndexes"] = [
                {
                    "IndexName": idx_name,
                    "KeySchema": (
                        [{"AttributeName": gpk, "KeyType": "HASH"}, {"AttributeName": gsk, "KeyType": "RANGE"}]
                        if gsk
                        else [{"AttributeName": gpk, "KeyType": "HASH"}]
                    ),
                    "Projection": {"ProjectionType": "ALL"},
                }
                for idx_name, gpk, gsk in gsis
            ]
        try:
            client.create_table(**kwargs)
            print(f"Created table: {tname}")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ResourceInUseException":
                print(f"Table already exists: {tname}")
            else:
                raise

    # Enable TTL on Tailor_OTP
    otp_table = _table_name("Tailor_OTP")
    try:
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=otp_table)
        client.update_time_to_live(
            TableName=otp_table,
            TimeToLiveSpecification={"Enabled": True, "AttributeName": "ttl"},
        )
        print(f"Enabled TTL on {otp_table}")
    except ClientError as exc:
        print(f"TTL setup note for {otp_table}: {exc}")


@app.cli.command("seed-dev")
def cli_seed_dev():
    """Seed clearly labelled sample data for Development Mode."""
    if IS_PRODUCTION:
        print("Refusing to seed sample data in production mode.")
        return
    seed_sample_data_if_needed(force=True)
    print("Development sample data seeded successfully.")


def process_pending_reminders() -> Dict[str, int]:
    """
    Check deliveries (and upcoming confirmed appointments) scheduled for tomorrow (~24 hours ahead)
    and dispatch deduplicated SMS reminders via Amazon SNS.
    """
    tomorrow_str = (now_ist().date() + timedelta(days=1)).isoformat()
    sent_count = 0
    failed_count = 0

    pending_deliveries = db_table("Tailor_Deliveries").query(
        IndexName="reminder_status-index",
        KeyConditionExpression=Key("reminder_sent").eq("PENDING") & Key("scheduled_date").eq(tomorrow_str),
    ).get("Items", [])

    for d in pending_deliveries:
        d_clean = from_dynamo_safe(d)
        if d_clean.get("delivery_status") in ("Cancelled", "Delivered", "Collected"):
            continue
        mode_text = "home delivery" if d_clean["delivery_mode"] == "home_delivery" else "shop pickup"
        msg = (
            f"Reminder: Your tailoring order {d_clean['order_id']} {mode_text} is scheduled for "
            f"tomorrow ({d_clean['scheduled_date']}) during {d_clean['scheduled_slot']}."
        )
        res = send_sms_notification(
            d_clean["customer_mobile"],
            "DELIVERY_REMINDER",
            msg,
            related_id=d_clean["delivery_id"],
            dedup_key=f"DELIVERY_REMINDER_{d_clean['delivery_id']}_{tomorrow_str}",
        )
        new_rem_status = "SENT" if res.get("status") in ("SENT", "SKIPPED_DEV", "DUPLICATE_SKIPPED") else "FAILED"
        db_table("Tailor_Deliveries").update_item(
            Key={"delivery_id": d_clean["delivery_id"]},
            UpdateExpression="SET reminder_sent = :rs, reminder_sent_at = :rat",
            ExpressionAttributeValues={":rs": new_rem_status, ":rat": now_iso()},
        )
        if new_rem_status == "SENT":
            sent_count += 1
        else:
            failed_count += 1

    # Also send 24-hour reminders for confirmed appointments scheduled tomorrow
    upcoming_appts = db_table("Tailor_Appointments").scan(
        FilterExpression=Attr("appointment_date").eq(tomorrow_str) & Attr("status").eq("Confirmed")
    ).get("Items", [])
    for a in upcoming_appts:
        a_clean = from_dynamo_safe(a)
        res = send_sms_notification(
            a_clean["customer_mobile"],
            "APPOINTMENT_REMINDER",
            f"Reminder: Your appointment {a_clean['appointment_id']} at {a_clean['shop_name']} is tomorrow at {a_clean['appointment_time']} IST.",
            related_id=a_clean["appointment_id"],
            dedup_key=f"APPT_REMINDER_{a_clean['appointment_id']}_{tomorrow_str}",
        )
        if res.get("status") in ("SENT", "SKIPPED_DEV"):
            sent_count += 1

    return {"sent": sent_count, "failed": failed_count}


@app.cli.command("process-reminders")
def cli_process_reminders():
    """Flask CLI command (for EC2 cron) to send 24-hour delivery & appointment reminders."""
    result = process_pending_reminders()
    print(f"Reminder processing finished: sent={result['sent']}, failed={result['failed']}")


if __name__ == "__main__":
    if not IS_PRODUCTION:
        seed_sample_data_if_needed()
    app.run(
        host="127.0.0.1" if IS_PRODUCTION else "0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=False if IS_PRODUCTION else True,
    )

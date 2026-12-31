"""
Shared helpers for AAROH two-way AWS IoT Core + Lambda + DynamoDB backend.
- Recursive float <-> Decimal conversion (prevents boto3 DynamoDB TypeErrors).
- Safe extraction of priority & metadata for both plain AAROH JSON and opaque
  SetuCare AES-256-GCM envelopes (secure_payload).
- Standard API Gateway response builder with configurable CORS origin.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def to_dynamo(value: Any) -> Any:
    """Convert Python floats recursively to Decimal for DynamoDB compatibility."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {str(k): to_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_dynamo(v) for v in value]
    return value


def from_dynamo(value: Any) -> Any:
    """Convert DynamoDB Decimals back to JSON-safe int/float recursively."""
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    return value


def json_dumps(payload: Any) -> str:
    return json.dumps(from_dynamo(payload), ensure_ascii=False, separators=(",", ":"))


def api_response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    allowed_origin = os.environ.get("ALLOWED_ORIGIN", "").strip()
    headers = {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
    }
    if allowed_origin:
        headers["Access-Control-Allow-Origin"] = allowed_origin
        headers["Access-Control-Allow-Headers"] = "Content-Type,X-API-Key"
        headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    return {
        "statusCode": status_code,
        "headers": headers,
        "body": json_dumps(body),
    }


def extract_priority(record: dict[str, Any]) -> tuple[str, list[str]]:
    """
    Extract clinical priority & reasons without failing on encrypted payloads.
    Returns (priority, reasons) where priority is one of:
      "emergency" | "priority" | "routine" | "encrypted_unknown"
    """
    if record.get("type") == "secure_payload" or (
        "iv" in record and "data" in record and "observations" not in record
    ):
        # Preserve optional unencrypted triage hint only if gateway/app explicitly sent one
        hint = str(record.get("priorityHint") or "").lower().strip()
        if hint in ("emergency", "priority", "routine"):
            return hint, ["Priority hint supplied alongside encrypted envelope"]
        return "encrypted_unknown", ["Encrypted AES-256-GCM payload — inspect at Doctor Station"]

    obs = record.get("observations") if isinstance(record.get("observations"), dict) else {}
    prio = str(obs.get("priority") or record.get("priority") or "routine").lower().strip()
    if prio not in ("emergency", "priority", "routine"):
        prio = "routine"
    reasons = obs.get("priorityReasons") or record.get("priorityReasons") or []
    if not isinstance(reasons, list):
        reasons = [str(reasons)]
    return prio, [str(r) for r in reasons]


def is_demo_record(record: dict[str, Any]) -> bool:
    return record.get("mode") == "wifi_demo" or bool(record.get("isDemo"))

"""
AWS Lambda handler for AAROH Hybrid Mode cloud sync (DynamoDB + API Gateway).
Rejects Wi-Fi Demo records so demo data can never pollute real clinical tables.
"""

import json
import os
from datetime import datetime, timezone

import boto3

TABLE_NAME = os.environ.get("AAROH_TABLE_NAME", "aaroh_consultations")
dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)


def response(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body),
    }


def handler(event, context):
    try:
        raw = event.get("body") or "{}"
        record = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return response(400, {"ok": False, "error": "Invalid JSON body"})

    if record.get("mode") == "wifi_demo" or record.get("isDemo"):
        return response(400, {"ok": False, "error": "Demo records are blocked from cloud sync"})

    cid = str(record.get("consultationId") or "").strip()
    if not cid:
        return response(400, {"ok": False, "error": "consultationId is required"})

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    item = dict(record)
    item["consultationId"] = cid
    item["syncStatus"] = "synced"
    item["cloudSyncedAt"] = now

    # Idempotent upsert keyed by consultationId
    table.put_item(Item=item)
    return response(200, {
        "ok": True,
        "ackType": "aws_ack",
        "consultationId": cid,
        "syncedAt": now,
    })

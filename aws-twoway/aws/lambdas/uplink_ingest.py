"""
AWS IoT Core Rule Lambda — Uplink Ingestion & Emergency Alerting.

Triggered by IoT Topic Rule:
  SELECT *, topic(4) AS gatewayId FROM 'aaroh/v1/gateways/+/uplink'

Supported uplink event types from the ESP32 LoRa Relay Gateway:
  1. "consultation" (or "secure_payload")
       - Rejects demo records (mode == "wifi_demo" or isDemo == true).
       - Idempotently persists into DynamoDB (aaroh_consultations).
       - If priority is "emergency" (or "priority" when ALERT_ON_PRIORITY=true):
           * Writes alert record to DynamoDB (aaroh_alerts) with TTL.
           * Publishes notification to Amazon SNS Alert Topic.
       - Publishes aws_ack (QoS 1) to aaroh/v1/gateways/{gatewayId}/ack.
       - Publishes live notification (QoS 1) to aaroh/v1/doctors/inbox.
  2. "anm_response_ack" / "response_ack"
       - Marks downlinkStatus="delivered_to_anm" and sets acks.anmResponseAckAt.
       - Publishes receipt notification to aaroh/v1/doctors/inbox.
  3. "gateway_downlink_ack"
       - Marks downlinkStatus="forwarded_to_lora" (ESP32 accepted downlink).
  4. "gateway_status"
       - Records gateway heartbeat (RSSI/SNR/freeHeap) onto optional status log.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

from common import extract_priority, from_dynamo, is_demo_record, json_dumps, to_dynamo, utc_now

CONSULTATIONS_TABLE_NAME = os.environ.get("AAROH_TABLE_NAME", "aaroh_consultations")
ALERTS_TABLE_NAME = os.environ.get("AAROH_ALERTS_TABLE_NAME", "aaroh_alerts")
ALERT_TOPIC_ARN = os.environ.get("AAROH_ALERT_TOPIC_ARN", "").strip()
ALERT_ON_PRIORITY = os.environ.get("ALERT_ON_PRIORITY", "false").lower() == "true"
ALERT_TTL_DAYS = int(os.environ.get("ALERT_TTL_DAYS", "30"))
TOPIC_PREFIX = os.environ.get("IOT_TOPIC_PREFIX", "aaroh/v1").rstrip("/")

# Lazy AWS clients (allows clean unit testing with injected fakes)
_clients: dict[str, Any] = {}


def _get_consultations_table():
    if "consultations_table" not in _clients:
        import boto3
        _clients["consultations_table"] = boto3.resource("dynamodb").Table(CONSULTATIONS_TABLE_NAME)
    return _clients["consultations_table"]


def _get_alerts_table():
    if "alerts_table" not in _clients:
        import boto3
        _clients["alerts_table"] = boto3.resource("dynamodb").Table(ALERTS_TABLE_NAME)
    return _clients["alerts_table"]


def _get_iot_client():
    if "iot_data" not in _clients:
        import boto3
        _clients["iot_data"] = boto3.client("iot-data")
    return _clients["iot_data"]


def _get_sns_client():
    if "sns" not in _clients:
        import boto3
        _clients["sns"] = boto3.client("sns")
    return _clients["sns"]


def _publish_mqtt(topic: str, payload: dict[str, Any], qos: int = 1) -> None:
    _get_iot_client().publish(
        topic=topic,
        qos=qos,
        payload=json_dumps(payload).encode("utf-8"),
    )


def _create_alert(
    cid: str,
    gateway_id: str,
    priority: str,
    reasons: list[str],
    created_at: str,
) -> dict[str, Any]:
    alert_id = f"ALT-{uuid.uuid4().hex[:12].upper()}"
    expires_at = int(time.time()) + (ALERT_TTL_DAYS * 86400)
    alert_item = {
        "alertId": alert_id,
        "createdAt": created_at,
        "consultationId": cid,
        "gatewayId": gateway_id,
        "severity": priority,
        "reasons": reasons,
        "status": "open",
        "expiresAt": expires_at,
    }
    _get_alerts_table().put_item(Item=to_dynamo(alert_item))

    if ALERT_TOPIC_ARN:
        summary = f"AAROH {priority.upper()} Alert | Case {cid} | Gateway {gateway_id}"
        detail = (
            f"Priority: {priority.upper()}\n"
            f"Consultation ID: {cid}\n"
            f"Relay Gateway: {gateway_id}\n"
            f"Reasons: {', '.join(reasons) if reasons else 'Not specified'}\n"
            f"Time (UTC): {created_at}\n"
            "Open the Doctor Station immediately to review and send orders."
        )
        _get_sns_client().publish(
            TopicArn=ALERT_TOPIC_ARN,
            Subject=summary[:100],
            Message=detail,
        )
    return alert_item


def _handle_consultation(event: dict[str, Any], gateway_id: str, now: str) -> dict[str, Any]:
    if is_demo_record(event):
        return {"ok": False, "rejected": True, "error": "Demo records blocked from AWS IoT Core"}

    cid = str(event.get("consultationId") or event.get("id") or "").strip()
    if not cid:
        return {"ok": False, "error": "consultationId is required"}

    msg_id = str(event.get("messageId") or f"uplink-{cid}").strip()
    table = _get_consultations_table()
    existing_resp = table.get_item(Key={"consultationId": cid})
    existing = from_dynamo(existing_resp.get("Item")) if existing_resp.get("Item") else None

    if existing and msg_id in (existing.get("processedMessageIds") or []):
        ack_payload = {
            "type": "aws_ack",
            "version": 1,
            "consultationId": cid,
            "messageId": msg_id,
            "duplicate": True,
            "status": "received",
            "ackedAt": now,
        }
        _publish_mqtt(f"{TOPIC_PREFIX}/gateways/{gateway_id}/ack", ack_payload, qos=1)
        return {"ok": True, "duplicate": True, "consultationId": cid}

    priority, reasons = extract_priority(event)
    processed = list((existing or {}).get("processedMessageIds") or [])
    if msg_id not in processed:
        processed.append(msg_id)

    record = dict(existing or {})
    # Preserve original consultation payload fields cleanly
    for key in (
        "schemaVersion",
        "timestamp",
        "patient",
        "observations",
        "type",
        "iv",
        "data",
        "priorityHint",
    ):
        if key in event:
            record[key] = event[key]

    record["schemaVersion"] = int(record.get("schemaVersion") or 1)
    record["consultationId"] = cid
    record["mode"] = "hybrid"
    record["isDemo"] = False
    record["gatewayId"] = gateway_id
    record["messageId"] = msg_id
    record["priority"] = priority
    record["priorityReasons"] = reasons
    record["deliveryStatus"] = "delivered"
    record["reviewStatus"] = record.get("reviewStatus") or "waiting"
    record["downlinkStatus"] = record.get("downlinkStatus") or "none"
    record["syncStatus"] = "synced"
    record["cloudSyncedAt"] = now
    record["updatedAt"] = now
    record["timestamp"] = record.get("timestamp") or now
    record["processedMessageIds"] = processed[-100:]
    acks = dict(record.get("acks") or {})
    acks["awsAckAt"] = now
    acks.setdefault("serverAckAt", now)
    record["acks"] = acks

    if isinstance(event.get("rfMeta"), dict):
        record["rfMeta"] = event["rfMeta"]

    table.put_item(Item=to_dynamo(record))

    alert_obj = None
    should_alert = (priority == "emergency") or (ALERT_ON_PRIORITY and priority == "priority")
    if should_alert:
        alert_obj = _create_alert(cid, gateway_id, priority, reasons, now)

    ack_payload = {
        "type": "aws_ack",
        "version": 1,
        "consultationId": cid,
        "messageId": msg_id,
        "duplicate": False,
        "status": "received",
        "alertId": alert_obj["alertId"] if alert_obj else None,
        "ackedAt": now,
    }
    _publish_mqtt(f"{TOPIC_PREFIX}/gateways/{gateway_id}/ack", ack_payload, qos=1)
    _publish_mqtt(
        f"{TOPIC_PREFIX}/doctors/inbox",
        {
            "event": "consultation",
            "consultationId": cid,
            "gatewayId": gateway_id,
            "priority": priority,
            "alertId": alert_obj["alertId"] if alert_obj else None,
            "ts": now,
        },
        qos=1,
    )
    return {
        "ok": True,
        "duplicate": False,
        "consultationId": cid,
        "priority": priority,
        "alertTriggered": bool(alert_obj),
        "alertId": alert_obj["alertId"] if alert_obj else None,
    }


def _handle_downlink_ack(event: dict[str, Any], gateway_id: str, now: str, kind: str) -> dict[str, Any]:
    cid = str(event.get("consultationId") or event.get("id") or "").strip()
    if not cid:
        return {"ok": False, "error": "consultationId is required"}

    table = _get_consultations_table()
    resp = table.get_item(Key={"consultationId": cid})
    rec = from_dynamo(resp.get("Item")) if resp.get("Item") else None
    if not rec:
        return {"ok": False, "error": f"Consultation {cid} not found"}

    rec["updatedAt"] = now
    acks = dict(rec.get("acks") or {})
    if kind == "anm_response_ack":
        rec["downlinkStatus"] = "delivered_to_anm"
        acks["anmResponseAckAt"] = now
        if isinstance(rec.get("doctorResponse"), dict):
            rec["doctorResponse"]["ackedByAnmAt"] = now
    else:
        # ESP32 accepted command from AWS IoT Core and queued/sent over LoRa
        if rec.get("downlinkStatus") != "delivered_to_anm":
            rec["downlinkStatus"] = "forwarded_to_lora"
        acks["gatewayDownlinkAckAt"] = now
        if "rfAttempts" in event:
            rec["downlinkAttempts"] = event["rfAttempts"]

    rec["acks"] = acks
    table.put_item(Item=to_dynamo(rec))

    _publish_mqtt(
        f"{TOPIC_PREFIX}/doctors/inbox",
        {
            "event": kind,
            "consultationId": cid,
            "gatewayId": gateway_id,
            "downlinkStatus": rec["downlinkStatus"],
            "ts": now,
        },
        qos=1,
    )
    return {"ok": True, "consultationId": cid, "downlinkStatus": rec["downlinkStatus"]}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    now = utc_now()
    gateway_id = str(event.get("gatewayId") or "gw-unknown").strip()
    msg_type = str(event.get("type") or "consultation").lower().strip()

    if msg_type in ("anm_response_ack", "response_ack"):
        return _handle_downlink_ack(event, gateway_id, now, "anm_response_ack")
    if msg_type == "gateway_downlink_ack":
        return _handle_downlink_ack(event, gateway_id, now, "gateway_downlink_ack")
    if msg_type == "gateway_status":
        _publish_mqtt(
            f"{TOPIC_PREFIX}/doctors/inbox",
            {"event": "gateway_status", "gatewayId": gateway_id, "status": event, "ts": now},
            qos=0,
        )
        return {"ok": True, "type": "gateway_status", "gatewayId": gateway_id}

    return _handle_consultation(event, gateway_id, now)

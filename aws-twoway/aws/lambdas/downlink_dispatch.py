"""
API Gateway Lambda — Doctor Two-Way Downlink Dispatcher & Read APIs.

Routes (all protected by API Gateway API key):
  GET  /consultations                      -> List consultations (supports ?status= & ?gatewayId=)
  GET  /consultations/{id}                 -> Single consultation + downlink/alert status
  GET  /alerts                             -> Recent alerts from aaroh_alerts table
  GET  /gateways/{gatewayId}/pending       -> Unacknowledged downlinks for reconnect recovery
  POST /consultations/{id}/response        -> Save doctor response + publish QoS 1 MQTT downlink
  POST /consultations/{id}/status          -> Update review status (+ optional downlink notify)
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from common import api_response, from_dynamo, json_dumps, to_dynamo, utc_now

CONSULTATIONS_TABLE_NAME = os.environ.get("AAROH_TABLE_NAME", "aaroh_consultations")
ALERTS_TABLE_NAME = os.environ.get("AAROH_ALERTS_TABLE_NAME", "aaroh_alerts")
TOPIC_PREFIX = os.environ.get("IOT_TOPIC_PREFIX", "aaroh/v1").rstrip("/")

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


def _publish_downlink(gateway_id: str, payload: dict[str, Any]) -> None:
    _get_iot_client().publish(
        topic=f"{TOPIC_PREFIX}/gateways/{gateway_id}/downlink",
        qos=1,
        payload=json_dumps(payload).encode("utf-8"),
    )


def _handle_list_consultations(qs: dict[str, str]) -> dict[str, Any]:
    table = _get_consultations_table()
    scan_res = table.scan(Limit=200)
    items = [from_dynamo(x) for x in scan_res.get("Items", [])]
    status_filter = (qs.get("status") or "").strip().lower()
    gw_filter = (qs.get("gatewayId") or "").strip()
    if status_filter:
        items = [r for r in items if str(r.get("reviewStatus") or "").lower() == status_filter]
    if gw_filter:
        items = [r for r in items if r.get("gatewayId") == gw_filter]
    items.sort(key=lambda r: str(r.get("updatedAt") or r.get("timestamp") or ""), reverse=True)
    return api_response(200, {"ok": True, "consultations": items, "count": len(items)})


def _handle_get_consultation(cid: str) -> dict[str, Any]:
    resp = _get_consultations_table().get_item(Key={"consultationId": cid})
    item = resp.get("Item")
    if not item:
        return api_response(404, {"ok": False, "error": f"Consultation {cid} not found"})
    return api_response(200, {"ok": True, "consultation": from_dynamo(item)})


def _handle_list_alerts() -> dict[str, Any]:
    resp = _get_alerts_table().scan(Limit=100)
    items = [from_dynamo(x) for x in resp.get("Items", [])]
    items.sort(key=lambda a: str(a.get("createdAt") or ""), reverse=True)
    return api_response(200, {"ok": True, "alerts": items, "count": len(items)})


def _handle_pending_downlinks(gateway_id: str) -> dict[str, Any]:
    table = _get_consultations_table()
    scan_res = table.scan(Limit=200)
    pending = []
    for raw in scan_res.get("Items", []):
        rec = from_dynamo(raw)
        if rec.get("gatewayId") != gateway_id:
            continue
        if rec.get("downlinkStatus") in ("queued_for_gateway", "forwarded_to_lora") and rec.get("doctorResponse"):
            pending.append({
                "type": "doctor_response",
                "version": 1,
                "consultationId": rec["consultationId"],
                "messageId": rec["doctorResponse"].get("messageId"),
                "timestamp": rec["doctorResponse"].get("sentAt"),
                "doctor": rec["doctorResponse"].get("doctor") or {"name": "Doctor"},
                "assessment": rec["doctorResponse"].get("assessment") or "",
                "recommendations": rec["doctorResponse"].get("recommendations") or [],
                "prescriptions": rec["doctorResponse"].get("prescriptions") or [],
                "followUp": rec["doctorResponse"].get("followUp") or "",
                "priority": rec["doctorResponse"].get("priority") or "",
                "secureEnvelope": rec["doctorResponse"].get("secureEnvelope"),
            })
    return api_response(200, {"ok": True, "gatewayId": gateway_id, "pending": pending, "count": len(pending)})


def _handle_post_response(cid: str, body: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    table = _get_consultations_table()
    resp = table.get_item(Key={"consultationId": cid})
    rec = from_dynamo(resp.get("Item")) if resp.get("Item") else None
    if not rec:
        return api_response(404, {"ok": False, "error": f"Consultation {cid} not found"})

    msg_id = str(body.get("messageId") or f"resp-{uuid.uuid4().hex[:10]}").strip()
    processed = list(rec.get("processedMessageIds") or [])
    if msg_id in processed:
        return api_response(200, {
            "ok": True,
            "ackType": "aws_downlink_ack",
            "duplicate": True,
            "consultationId": cid,
            "messageId": msg_id,
            "downlinkStatus": rec.get("downlinkStatus"),
        })

    gateway_id = str(body.get("gatewayId") or rec.get("gatewayId") or "gw-01").strip()
    doc_response = {
        "messageId": msg_id,
        "doctor": body.get("doctor") or {"name": "Doctor"},
        "assessment": body.get("assessment") or "",
        "recommendations": body.get("recommendations") or [],
        "prescriptions": body.get("prescriptions") or [],
        "followUp": body.get("followUp") or "",
        "notes": body.get("notes") or "",
        "priority": body.get("priority") or "",
        "sentAt": body.get("timestamp") or now,
        "queuedAt": now,
        "ackedByAnmAt": None,
    }
    if body.get("type") == "secure_payload" and body.get("iv") and body.get("data"):
        doc_response["secureEnvelope"] = {
            "type": "secure_payload",
            "iv": body["iv"],
            "data": body["data"],
        }

    rec["doctorResponse"] = doc_response
    rec["gatewayId"] = gateway_id
    if rec.get("reviewStatus") != "completed":
        rec["reviewStatus"] = "responded"
    rec["downlinkStatus"] = "queued_for_gateway"
    rec["updatedAt"] = now
    processed.append(msg_id)
    rec["processedMessageIds"] = processed[-100:]
    acks = dict(rec.get("acks") or {})
    acks["doctorRespondedAt"] = now
    rec["acks"] = acks

    table.put_item(Item=to_dynamo(rec))

    # Real-time QoS 1 MQTT push to the ESP32 Relay Gateway
    if doc_response.get("secureEnvelope"):
        downlink_packet = dict(doc_response["secureEnvelope"])
        downlink_packet["consultationId"] = cid
        downlink_packet["messageId"] = msg_id
    else:
        downlink_packet = {
            "type": "doctor_response",
            "version": 1,
            "consultationId": cid,
            "messageId": msg_id,
            "timestamp": doc_response["sentAt"],
            "doctor": doc_response["doctor"],
            "assessment": doc_response["assessment"],
            "recommendations": doc_response["recommendations"],
            "prescriptions": doc_response["prescriptions"],
            "followUp": doc_response["followUp"],
            "priority": doc_response["priority"],
        }

    _publish_downlink(gateway_id, downlink_packet)

    return api_response(200, {
        "ok": True,
        "ackType": "aws_downlink_ack",
        "duplicate": False,
        "consultationId": cid,
        "gatewayId": gateway_id,
        "messageId": msg_id,
        "downlinkStatus": "queued_for_gateway",
        "queuedAt": now,
    })


def _handle_post_status(cid: str, body: dict[str, Any]) -> dict[str, Any]:
    new_status = str(body.get("reviewStatus") or "").strip().lower()
    if new_status not in ("waiting", "reviewing", "responded", "completed"):
        return api_response(400, {"ok": False, "error": "Invalid reviewStatus"})

    table = _get_consultations_table()
    resp = table.get_item(Key={"consultationId": cid})
    rec = from_dynamo(resp.get("Item")) if resp.get("Item") else None
    if not rec:
        return api_response(404, {"ok": False, "error": f"Consultation {cid} not found"})

    now = utc_now()
    rec["reviewStatus"] = new_status
    rec["updatedAt"] = now
    table.put_item(Item=to_dynamo(rec))

    gateway_id = str(body.get("gatewayId") or rec.get("gatewayId") or "").strip()
    if gateway_id and new_status in ("reviewing", "completed"):
        _publish_downlink(
            gateway_id,
            {
                "type": "status_update",
                "version": 1,
                "consultationId": cid,
                "reviewStatus": new_status,
                "timestamp": now,
            },
        )

    return api_response(200, {
        "ok": True,
        "consultationId": cid,
        "reviewStatus": new_status,
        "updatedAt": now,
    })


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    method = str(event.get("httpMethod") or "GET").upper()
    path = str(event.get("path") or "/")
    path_params = event.get("pathParameters") or {}
    qs = event.get("queryStringParameters") or {}

    if method == "OPTIONS":
        return api_response(204, {})

    if method == "GET" and path == "/consultations":
        return _handle_list_consultations(qs)

    if method == "GET" and path.startswith("/consultations/"):
        cid = str(path_params.get("id") or path.split("/")[2])
        return _handle_get_consultation(cid)

    if method == "GET" and path == "/alerts":
        return _handle_list_alerts()

    if method == "GET" and path.startswith("/gateways/") and path.endswith("/pending"):
        gw_id = str(path_params.get("gatewayId") or path.split("/")[2])
        return _handle_pending_downlinks(gw_id)

    try:
        raw = event.get("body") or "{}"
        body = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return api_response(400, {"ok": False, "error": "Invalid JSON body"})

    if method == "POST" and path.endswith("/response"):
        cid = str(path_params.get("id") or path.split("/")[2])
        return _handle_post_response(cid, body)

    if method == "POST" and path.endswith("/status"):
        cid = str(path_params.get("id") or path.split("/")[2])
        return _handle_post_status(cid, body)

    return api_response(404, {"ok": False, "error": f"Route not found: {method} {path}"})

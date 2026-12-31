"""
Local offline unit tests for AAROH two-way AWS Lambda handlers.
Uses in-memory fake DynamoDB/SNS/IoT-Data clients (zero AWS credentials needed)
and validates float->Decimal safety, alerts, demo rejection, and full two-way ACK loop.
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "aws" / "lambdas"))

os.environ["AAROH_ALERT_TOPIC_ARN"] = "arn:aws:sns:ap-south-1:123456789012:aaroh-emergency-alerts"
os.environ["ALERT_ON_PRIORITY"] = "false"

import common
import downlink_dispatch
import uplink_ingest


def assert_no_raw_float(obj):
    if isinstance(obj, float):
        raise AssertionError(f"Raw Python float leaked into DynamoDB item: {obj}")
    if isinstance(obj, dict):
        for v in obj.values():
            assert_no_raw_float(v)
    elif isinstance(obj, list):
        for v in obj:
            assert_no_raw_float(v)


class FakeTable:
    def __init__(self, key_name: str):
        self.key_name = key_name
        self.items: dict[str, dict] = {}

    def put_item(self, Item: dict):
        assert_no_raw_float(Item)
        self.items[Item[self.key_name]] = Item

    def get_item(self, Key: dict):
        item = self.items.get(Key[self.key_name])
        return {"Item": item} if item is not None else {}

    def scan(self, Limit: int = 200):
        return {"Items": list(self.items.values())[:Limit]}


class FakeIoT:
    def __init__(self):
        self.published: list[dict] = []

    def publish(self, topic: str, qos: int, payload: bytes):
        self.published.append({"topic": topic, "qos": qos, "payload": json.loads(payload.decode("utf-8"))})


class FakeSNS:
    def __init__(self):
        self.messages: list[dict] = []

    def publish(self, TopicArn: str, Subject: str, Message: str):
        self.messages.append({"TopicArn": TopicArn, "Subject": Subject, "Message": Message})


def run_tests():
    consult_tbl = FakeTable("consultationId")
    alerts_tbl = FakeTable("alertId")
    fake_iot = FakeIoT()
    fake_sns = FakeSNS()

    uplink_ingest._clients.update({
        "consultations_table": consult_tbl,
        "alerts_table": alerts_tbl,
        "iot_data": fake_iot,
        "sns": fake_sns,
    })
    downlink_dispatch._clients.update({
        "consultations_table": consult_tbl,
        "alerts_table": alerts_tbl,
        "iot_data": fake_iot,
    })

    # 1) Reject Wi-Fi Demo record from entering AWS
    r_demo = uplink_ingest.handler({"gatewayId": "aaroh-gw-01", "consultationId": "DEMO-1", "mode": "wifi_demo", "isDemo": True}, None)
    assert r_demo["rejected"] is True and not consult_tbl.items, f"Demo record was not blocked: {r_demo}"

    # 2) Emergency uplink with raw floats (must convert to Decimal, create DB alert, fire SNS, publish aws_ack + inbox)
    em_event = {
        "gatewayId": "aaroh-gw-01",
        "type": "consultation",
        "consultationId": "SC-9001",
        "messageId": "m-9001",
        "patient": {"name": "Meena", "age": 54, "sex": "Female", "weight": 58.5},
        "observations": {
            "vitals": {"temp": 39.4, "spo2": 89, "bpSys": 182, "bpDia": 112},
            "symptoms": ["Fever", "Difficulty breathing"],
            "priority": "emergency",
            "priorityReasons": ["SpO2 below 90%"],
        },
    }
    r_em = uplink_ingest.handler(em_event, None)
    assert r_em["ok"] and r_em["alertTriggered"] and r_em["alertId"], r_em
    assert isinstance(consult_tbl.items["SC-9001"]["observations"]["vitals"]["temp"], Decimal)
    assert len(alerts_tbl.items) == 1
    assert len(fake_sns.messages) == 1
    topics = [p["topic"] for p in fake_iot.published]
    assert "aaroh/v1/gateways/aaroh-gw-01/ack" in topics
    assert "aaroh/v1/doctors/inbox" in topics

    # 3) Duplicate uplink is idempotent (no second alert or SNS!)
    r_dup = uplink_ingest.handler(em_event, None)
    assert r_dup["duplicate"] is True
    assert len(alerts_tbl.items) == 1
    assert len(fake_sns.messages) == 1

    # 4) Opaque AES-256-GCM envelope passes through without crashing or leaking
    r_enc = uplink_ingest.handler({
        "gatewayId": "aaroh-gw-01",
        "type": "secure_payload",
        "consultationId": "SC-ENC-1",
        "messageId": "m-enc-1",
        "iv": "YWJjZGVmZ2hpamts",
        "data": "Y2lwaGVydGV4dA==",
    }, None)
    assert r_enc["ok"] and r_enc["priority"] == "encrypted_unknown", r_enc

    # 5) Doctor posts response -> saved + QoS 1 MQTT downlink pushed to gateway
    fake_iot.published.clear()
    dl_resp = downlink_dispatch.handler({
        "httpMethod": "POST",
        "path": "/consultations/SC-9001/response",
        "pathParameters": {"id": "SC-9001"},
        "body": json.dumps({
            "messageId": "resp-9001",
            "doctor": {"name": "Dr. A. Kumar"},
            "assessment": "Acute hypoxia — start O2 and transfer",
            "recommendations": ["Administer O2 4L/min", "Transfer to District Hospital"],
            "followUp": "Re-check SpO2 every 10 min",
        }),
    }, None)
    assert dl_resp["statusCode"] == 200
    assert consult_tbl.items["SC-9001"]["downlinkStatus"] == "queued_for_gateway"
    assert len(fake_iot.published) == 1
    assert fake_iot.published[0]["topic"] == "aaroh/v1/gateways/aaroh-gw-01/downlink"
    assert fake_iot.published[0]["qos"] == 1

    # 6) Gateway pending recovery endpoint returns un-ACKed downlink
    pend_resp = downlink_dispatch.handler({
        "httpMethod": "GET",
        "path": "/gateways/aaroh-gw-01/pending",
        "pathParameters": {"gatewayId": "aaroh-gw-01"},
    }, None)
    pend_body = json.loads(pend_resp["body"])
    assert pend_body["count"] == 1 and pend_body["pending"][0]["consultationId"] == "SC-9001"

    # 7) Gateway acknowledges accepting downlink -> forwarded_to_lora
    r_gwa = uplink_ingest.handler({
        "gatewayId": "aaroh-gw-01",
        "type": "gateway_downlink_ack",
        "consultationId": "SC-9001",
        "rfAttempts": 1,
    }, None)
    assert r_gwa["downlinkStatus"] == "forwarded_to_lora"

    # 8) ANM sends response_ack over LoRa -> ESP32 -> AWS -> delivered_to_anm
    r_anma = uplink_ingest.handler({
        "gatewayId": "aaroh-gw-01",
        "type": "anm_response_ack",
        "consultationId": "SC-9001",
    }, None)
    assert r_anma["downlinkStatus"] == "delivered_to_anm"
    assert consult_tbl.items["SC-9001"]["doctorResponse"]["ackedByAnmAt"] is not None

    # 9) Pending queue is now empty!
    pend_after = json.loads(downlink_dispatch.handler({
        "httpMethod": "GET",
        "path": "/gateways/aaroh-gw-01/pending",
        "pathParameters": {"gatewayId": "aaroh-gw-01"},
    }, None)["body"])
    assert pend_after["count"] == 0

    # 10) GET /alerts returns the emergency alert cleanly (JSON-serializable, no Decimal errors)
    alerts_resp = json.loads(downlink_dispatch.handler({"httpMethod": "GET", "path": "/alerts"}, None)["body"])
    assert alerts_resp["count"] == 1 and alerts_resp["alerts"][0]["severity"] == "emergency"

    print("ALL 10 TWO-WAY AWS TESTS PASSED!")


if __name__ == "__main__":
    run_tests()

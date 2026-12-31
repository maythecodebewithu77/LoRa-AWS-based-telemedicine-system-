#!/usr/bin/env python3
"""
AAROH Doctor-End Two-Way AWS Bridge (ZERO Frontend Changes Required!).

Connects your existing local backend (`D:\\ky\\aaroh-unified-system\\server\\aaroh_server.py`)
to the two-way AWS API (`aws/template.yaml`) so the untouched Doctor UI stays 100% intact:

  1. CLOUD -> DOCTOR (Uplink Sync):
       Polls GET /consultations and GET /alerts from AWS API Gateway.
       Upserts new consultations into local aaroh_server.py (mode=hybrid),
       triggering live SSE push into the untouched Doctor browser window.
       Prints new EMERGENCY alerts immediately in the console.

  2. DOCTOR -> CLOUD -> ESP32 -> LoRa -> ANM (Downlink Sync):
       Watches local aaroh_server.py (mode=hybrid) for new Doctor responses
       and reviewStatus updates ("reviewing" / "completed").
       POSTs them to AWS /consultations/{id}/response or /status.
       AWS Lambda stores in DynamoDB & publishes QoS 1 MQTT downlink to the
       ESP32 Relay Gateway (`aaroh/v1/gateways/{gatewayId}/downlink`).

  3. RECEIPT CONFIRMATION (ANM -> LoRa -> ESP32 -> AWS -> Doctor):
       When AWS reports `anmResponseAckAt` / `downlinkStatus == "delivered_to_anm"`,
       records `anm_response_received` back into local aaroh_server.py so the
       Doctor UI updates to confirmed delivered automatically!

Usage (no pip packages required — Python 3 stdlib only!):
  set AAROH_AWS_API_BASE=https://xxxx.execute-api.ap-south-1.amazonaws.com/Prod
  set AAROH_AWS_API_KEY=<your-api-key>
  py -3.12 doctor_bridge/doctor_iot_bridge.py --local-server http://localhost:8787
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any


def http_json(method: str, url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: int = 8) -> dict[str, Any]:
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def run_sync_cycle(
    aws_base: str,
    aws_key: str,
    local_base: str,
    seen_alerts: set[str],
    pushed_responses: set[str],
    pushed_statuses: dict[str, str],
    recorded_acks: set[str],
) -> None:
    aws_hdrs = {"X-API-Key": aws_key} if aws_key else {}

    # 1) Pull consultations from AWS -> push into untouched local aaroh_server.py
    cloud_data = http_json("GET", f"{aws_base}/consultations", headers=aws_hdrs)
    cloud_list = cloud_data.get("consultations") or []
    local_data = http_json("GET", f"{local_base}/api/consultations?mode=hybrid")
    local_by_id = {r["consultationId"]: r for r in (local_data.get("consultations") or [])}

    for crec in cloud_list:
        cid = crec.get("consultationId")
        if not cid:
            continue
        if cid not in local_by_id:
            payload = dict(crec)
            payload["mode"] = "hybrid"
            payload["isDemo"] = False
            res = http_json("POST", f"{local_base}/api/consultations", payload)
            if res.get("ok"):
                print(f"[AWS -> Doctor] Imported {cid} (priority={crec.get('priority', 'unknown')})")
                local_by_id[cid] = res.get("record") or payload
        else:
            # Propagate ANM receipt ACK from AWS back into local Doctor server
            acks = crec.get("acks") or {}
            if acks.get("anmResponseAckAt") and cid not in recorded_acks:
                local_rec = local_by_id[cid]
                local_acks = local_rec.get("acks") or {}
                if not local_acks.get("anmResponseAckAt"):
                    http_json(
                        "POST",
                        f"{local_base}/api/consultations/{cid}/ack",
                        {"mode": "hybrid", "ackKind": "anm_response_received", "by": "anm"},
                    )
                    print(f"[AWS -> Doctor] ANM delivery ACK confirmed for {cid}")
                recorded_acks.add(cid)

    # 2) Pull open alerts from AWS aaroh_alerts DB
    alert_data = http_json("GET", f"{aws_base}/alerts", headers=aws_hdrs)
    for alert in alert_data.get("alerts") or []:
        aid = alert.get("alertId")
        if aid and aid not in seen_alerts:
            seen_alerts.add(aid)
            print(
                f"[ALERT] {alert.get('severity', '').upper()} | {aid} | "
                f"Case {alert.get('consultationId')} | GW {alert.get('gatewayId')} | "
                f"Reasons: {', '.join(alert.get('reasons') or [])}"
            )

    # 3) Push local Doctor responses & status updates -> AWS (triggers QoS 1 MQTT downlink to ESP32)
    cloud_by_id = {r["consultationId"]: r for r in cloud_list}
    for cid, lrec in local_by_id.items():
        if lrec.get("isDemo") or lrec.get("mode") == "wifi_demo":
            continue
        crec = cloud_by_id.get(cid)
        if not crec:
            continue

        # 3a) Doctor response -> AWS downlink
        dr = lrec.get("doctorResponse")
        if isinstance(dr, dict):
            msg_id = str(dr.get("messageId") or f"{cid}-resp")
            cloud_dr = crec.get("doctorResponse") if isinstance(crec.get("doctorResponse"), dict) else {}
            if msg_id not in pushed_responses and cloud_dr.get("messageId") != msg_id:
                res = http_json(
                    "POST",
                    f"{aws_base}/consultations/{cid}/response",
                    {
                        "messageId": msg_id,
                        "gatewayId": crec.get("gatewayId"),
                        "doctor": dr.get("doctor") or {"name": "Doctor"},
                        "assessment": dr.get("assessment") or "",
                        "recommendations": dr.get("recommendations") or [],
                        "prescriptions": dr.get("prescriptions") or [],
                        "followUp": dr.get("followUp") or "",
                        "notes": dr.get("notes") or "",
                        "priority": dr.get("priority") or "",
                        "timestamp": dr.get("sentAt"),
                    },
                    headers=aws_hdrs,
                )
                if res.get("ok"):
                    pushed_responses.add(msg_id)
                    print(f"[Doctor -> AWS -> ESP32] Dispatched response for {cid} (msg={msg_id})")

        # 3b) Review status update -> AWS downlink
        l_status = str(lrec.get("reviewStatus") or "")
        if l_status in ("reviewing", "completed") and pushed_statuses.get(cid) != l_status:
            if crec.get("reviewStatus") != l_status:
                res = http_json(
                    "POST",
                    f"{aws_base}/consultations/{cid}/status",
                    {"reviewStatus": l_status, "gatewayId": crec.get("gatewayId")},
                    headers=aws_hdrs,
                )
                if res.get("ok"):
                    print(f"[Doctor -> AWS -> ESP32] Status {cid} -> {l_status}")
            pushed_statuses[cid] = l_status


def main() -> None:
    parser = argparse.ArgumentParser(description="AAROH Doctor Two-Way AWS Bridge")
    parser.add_argument("--aws-base", default=os.environ.get("AAROH_AWS_API_BASE", "").strip())
    parser.add_argument("--aws-key", default=os.environ.get("AAROH_AWS_API_KEY", "").strip())
    parser.add_argument("--local-server", default="http://localhost:8787")
    parser.add_argument("--interval", type=float, default=3.0, help="Poll interval in seconds")
    args = parser.parse_args()

    aws_base = args.aws_base.rstrip("/")
    local_base = args.local_server.rstrip("/")
    if not aws_base:
        print("Error: set --aws-base or AAROH_AWS_API_BASE to your SAM ApiBaseUrl output.", file=sys.stderr)
        sys.exit(2)

    print(f"[Bridge] AWS: {aws_base}  <->  Local Doctor Server: {local_base}")
    seen_alerts: set[str] = set()
    pushed_responses: set[str] = set()
    pushed_statuses: dict[str, str] = {}
    recorded_acks: set[str] = set()

    try:
        while True:
            try:
                run_sync_cycle(aws_base, args.aws_key, local_base, seen_alerts, pushed_responses, pushed_statuses, recorded_acks)
            except urllib.error.HTTPError as err:
                print(f"[Bridge] HTTP error {err.code}: {err.reason}")
            except Exception as err:
                print(f"[Bridge] Sync retry in {args.interval}s ({err})")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[Bridge] Stopped.")


if __name__ == "__main__":
    main()

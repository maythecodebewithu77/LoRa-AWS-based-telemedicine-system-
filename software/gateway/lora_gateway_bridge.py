#!/usr/bin/env python3
"""
AAROH Hybrid Mode — LoRa Gateway Serial <-> Local Server Bridge.
Connects an ESP32 + SX1278 LoRa gateway over USB serial to the local
AAROH backend server (and triggers AWS cloud sync when internet is available).

Usage (requires pyserial: pip install pyserial):
  python gateway/lora_gateway_bridge.py --port COM5 --server http://localhost:8787
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

try:
    import serial
except ImportError:
    print("pyserial is required for hardware gateway bridging: pip install pyserial")
    sys.exit(1)


def http_post(base, path, payload, timeout=6):
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_get(base, path, timeout=4):
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description="AAROH ESP32/SX1278 LoRa Gateway Bridge")
    parser.add_argument("--port", required=True, help="Serial port (e.g. COM5 or /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--server", default="http://localhost:8787")
    parser.add_argument("--sync-interval", type=int, default=30, help="Seconds between AWS sync attempts")
    args = parser.parse_args()

    print(f"[Gateway] Opening {args.port} @ {args.baud} baud -> {args.server}")
    ser = serial.Serial(args.port, args.baud, timeout=0.5)
    last_sync = 0.0
    sent_responses = {}

    try:
        while True:
            raw = ser.readline().decode("utf-8", errors="ignore").strip()
            if raw:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    print(f"[Gateway] Ignored non-JSON line: {raw[:80]}")
                    continue

                mtype = msg.get("type")
                if mtype == "consultation":
                    cid = msg.get("id")
                    payload = {
                        "schemaVersion": 1,
                        "consultationId": cid,
                        "mode": "hybrid",
                        "isDemo": False,
                        "messageId": msg.get("messageId") or f"lora-{cid}",
                        "timestamp": msg.get("timestamp"),
                        "patient": msg.get("patient") or {},
                        "observations": {
                            "vitals": msg.get("vitals") or {},
                            "symptoms": msg.get("symptoms") or [],
                            "symptomSeverity": msg.get("symptomSeverity") or {},
                            "otherSymptom": msg.get("otherSymptom") or "",
                            "history": msg.get("history") or [],
                            "historySource": msg.get("historySource") or {},
                            "otherHistory": msg.get("otherHistory") or "",
                            "notes": msg.get("observations") or "",
                            "priority": msg.get("priority") or "routine",
                            "priorityReasons": msg.get("priorityReasons") or [],
                            "overridden": bool(msg.get("overridden")),
                            "overrideReason": msg.get("overrideReason") or "",
                            "uhi": msg.get("uhi"),
                        },
                    }
                    try:
                        ack = http_post(args.server, "/api/consultations", payload)
                        if ack.get("ok"):
                            ser.write((json.dumps({
                                "type": "ack",
                                "version": 1,
                                "id": cid,
                                "status": "received",
                            }) + "\n").encode("utf-8"))
                            print(f"[Gateway] Consultation {cid} stored & ACK sent (dup={ack.get('duplicate')})")
                    except Exception as err:
                        print(f"[Gateway] Failed to forward {cid}: {err}")

                elif mtype == "response_ack":
                    cid = msg.get("consultationId") or msg.get("id")
                    try:
                        http_post(args.server, f"/api/consultations/{cid}/ack", {
                            "mode": "hybrid",
                            "ackKind": "anm_response_received",
                            "by": "anm",
                        })
                    except Exception as err:
                        print(f"[Gateway] Failed to record response_ack for {cid}: {err}")

            # Forward any new un-ACKed doctor responses from server -> LoRa
            now = time.time()
            if now - last_sync >= args.sync_interval:
                last_sync = now
                try:
                    data = http_get(args.server, "/api/consultations?mode=hybrid")
                    for rec in data.get("consultations", []):
                        dr = rec.get("doctorResponse")
                        if dr and not dr.get("ackedByAnmAt"):
                            rmid = dr.get("messageId") or rec["consultationId"]
                            if sent_responses.get(rmid, 0) < now - 15:
                                packet = {
                                    "type": "doctor_response",
                                    "version": 1,
                                    "consultationId": rec["consultationId"],
                                    "timestamp": dr.get("sentAt"),
                                    "doctor": dr.get("doctor") or {"name": "Doctor"},
                                    "assessment": dr.get("assessment") or "",
                                    "recommendations": dr.get("recommendations") or [],
                                    "prescriptions": dr.get("prescriptions") or [],
                                    "followUp": dr.get("followUp") or "",
                                }
                                ser.write((json.dumps(packet) + "\n").encode("utf-8"))
                                sent_responses[rmid] = now
                                print(f"[Gateway] Forwarded doctor_response for {rec['consultationId']}")
                except Exception as err:
                    print(f"[Gateway] Poll error: {err}")

                # Trigger AWS cloud sync if configured on server (safe no-op otherwise)
                try:
                    sync_res = http_post(args.server, "/api/sync/trigger", {"mode": "hybrid"})
                    if sync_res.get("awsConfigured") and sync_res.get("synced", 0) > 0:
                        print(f"[Gateway] AWS synced {sync_res['synced']} record(s)")
                except (urllib.error.URLError, Exception):
                    pass
    except KeyboardInterrupt:
        print("\n[Gateway] Stopped.")
    finally:
        ser.close()


if __name__ == "__main__":
    main()

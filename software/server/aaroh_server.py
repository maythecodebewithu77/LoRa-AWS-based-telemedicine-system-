#!/usr/bin/env python3
"""
AAROH Unified Local Backend & Hybrid Cloud-Sync Server (Python 3 stdlib only).
Zero external dependencies required to run Wi-Fi Demo Mode across two computers.

Endpoints:
  GET  /                                      -> Launcher (ANM & Doctor links + LAN IPs)
  GET  /anm/  | /doctor/ | /shared/           -> Separate static applications
  GET  /api/health                            -> Live health, mode counts, LAN IPs, AWS status
  GET  /api/consultations?mode=hybrid|wifi_demo
  POST /api/consultations                     -> Idempotent create + genuine server ACK
  POST /api/consultations/<id>/response       -> Doctor response + genuine server ACK
  POST /api/consultations/<id>/status         -> Review status update
  POST /api/consultations/<id>/ack            -> End-to-end receipt ACK (doctor/ANM)
  GET  /api/sync/queue?mode=hybrid            -> Pending AWS cloud sync items
  POST /api/sync/trigger                      -> Real AWS HTTPS sync (honest if unconfigured)
  POST /api/demo/seed                         -> Seed clearly-labelled Wi-Fi Demo records
  POST /api/demo/reset                        -> Reset Wi-Fi Demo store ONLY (never Hybrid)

Environment variables (optional, for Mode A Hybrid AWS sync):
  AAROH_PORT=8787
  AAROH_HOST=0.0.0.0
  AAROH_AWS_ENDPOINT=https://xxxx.execute-api.region.amazonaws.com/prod/sync
  AAROH_AWS_API_KEY=<your-api-key>
"""

import json
import mimetypes
import os
import queue
import socket
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

HYBRID_FILE = DATA_DIR / "hybrid_store.json"
DEMO_FILE = DATA_DIR / "wifi_demo_store.json"
AWS_ENDPOINT = os.environ.get("AAROH_AWS_ENDPOINT", "").strip()
AWS_API_KEY = os.environ.get("AAROH_AWS_API_KEY", "").strip()
HOST = os.environ.get("AAROH_HOST", "0.0.0.0")
PORT = int(os.environ.get("AAROH_PORT", "8787"))

LOCK = threading.Lock()


SSE_LOCK = threading.Lock()
SSE_CLIENTS = []  # list of (mode, queue.Queue)


def broadcast_event(mode, event_type, payload):
    data = json.dumps({"event": event_type, "mode": mode, "ts": utc_now(), "data": payload}, ensure_ascii=False)
    msg = f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")
    with SSE_LOCK:
        alive = []
        for c_mode, q in SSE_CLIENTS:
            if c_mode == mode:
                try:
                    q.put_nowait(msg)
                except Exception:
                    pass
            alive.append((c_mode, q))
        SSE_CLIENTS[:] = alive


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def get_lan_addresses():
    addrs = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                addrs.add(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127."):
            addrs.add(ip)
    except Exception:
        pass
    return sorted(addrs)


def store_path(mode):
    return DEMO_FILE if mode == "wifi_demo" else HYBRID_FILE


def load_store(mode):
    path = store_path(mode)
    if not path.exists():
        return {"mode": mode, "consultations": [], "processedMessageIds": []}
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data.get("consultations"), list):
                data["consultations"] = []
            if not isinstance(data.get("processedMessageIds"), list):
                data["processedMessageIds"] = []
            return data
    except Exception:
        return {"mode": mode, "consultations": [], "processedMessageIds": []}


def save_store(mode, data):
    path = store_path(mode)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    tmp.replace(path)


def validate_mode(mode):
    return "wifi_demo" if mode == "wifi_demo" else "hybrid"


def find_record(store, cid):
    for r in store["consultations"]:
        if r.get("consultationId") == cid:
            return r
    return None


def sample_demo_records():
    now = utc_now()
    return [
        {
            "schemaVersion": 1,
            "consultationId": "P-2001",
            "mode": "wifi_demo",
            "isDemo": True,
            "messageId": "seed-2001",
            "timestamp": now,
            "updatedAt": now,
            "patient": {"name": "Kavitha R.", "age": 49, "sex": "Female", "weight": 60},
            "observations": {
                "vitals": {"temp": "38.7", "bpSys": "146", "bpDia": "92", "hr": "98", "spo2": "93", "resp": "24"},
                "symptoms": ["Fever", "Cough", "Difficulty breathing"],
                "symptomSeverity": {"Difficulty breathing": "Moderate", "Fever": "Moderate"},
                "otherSymptom": "",
                "history": ["Diabetes"],
                "historySource": {"Diabetes": "anm"},
                "otherHistory": "",
                "notes": "Patient reports worsening cough over 2 days.",
                "priority": "emergency",
                "priorityReasons": ["Oxygen level is lower than normal", "Difficulty breathing reported", "High fever"],
                "overridden": False,
                "overrideReason": "",
                "uhi": None,
            },
            "deliveryStatus": "delivered",
            "reviewStatus": "waiting",
            "doctorResponse": None,
            "syncStatus": "local_only",
            "acks": {"serverAckAt": now, "doctorReceivedAt": None, "anmResponseAckAt": None},
            "processedMessageIds": ["seed-2001"],
        },
        {
            "schemaVersion": 1,
            "consultationId": "P-2002",
            "mode": "wifi_demo",
            "isDemo": True,
            "messageId": "seed-2002",
            "timestamp": now,
            "updatedAt": now,
            "patient": {"name": "Murugan S.", "age": 31, "sex": "Male", "weight": 68},
            "observations": {
                "vitals": {"temp": "37.8", "bpSys": "122", "bpDia": "78", "hr": "84", "spo2": "98", "resp": "18"},
                "symptoms": ["Headache", "Body pain"],
                "symptomSeverity": {"Headache": "Mild"},
                "otherSymptom": "",
                "history": [],
                "historySource": {},
                "otherHistory": "",
                "notes": "Mild viral symptoms, alert and hydrated.",
                "priority": "routine",
                "priorityReasons": ["No concerning readings or symptoms were identified."],
                "overridden": False,
                "overrideReason": "",
                "uhi": None,
            },
            "deliveryStatus": "delivered",
            "reviewStatus": "waiting",
            "doctorResponse": None,
            "syncStatus": "local_only",
            "acks": {"serverAckAt": now, "doctorReceivedAt": None, "anmResponseAckAt": None},
            "processedMessageIds": ["seed-2002"],
        },
    ]


class AarohHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write("[AAROH] " + (fmt % args) + "\n")

    def send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Accept, Cache-Control, Content-Type, X-API-Key")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Accept, Cache-Control, Content-Type, X-API-Key")
        self.end_headers()

    def serve_static(self, rel_path):
        clean = rel_path.lstrip("/").split("?")[0]
        if clean == "" or clean == "/":
            target = ROOT_DIR / "launcher" / "index.html"
        elif clean in ("anm", "anm/"):
            target = ROOT_DIR / "anm" / "index.html"
        elif clean in ("doctor", "doctor/"):
            target = ROOT_DIR / "doctor" / "index.html"
        else:
            target = (ROOT_DIR / clean).resolve()
            if not str(target).startswith(str(ROOT_DIR.resolve())):
                self.send_json(403, {"ok": False, "error": "Forbidden"})
                return
            if target.is_dir():
                target = target / "index.html"
        if not target.exists() or not target.is_file():
            self.send_json(404, {"ok": False, "error": "Not found"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mime or "application/octet-stream") + ("; charset=utf-8" if (mime or "").startswith("text/") or mime == "application/javascript" else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            with LOCK:
                h_store = load_store("hybrid")
                d_store = load_store("wifi_demo")
                pending_cloud = sum(1 for r in h_store["consultations"] if r.get("syncStatus") in ("pending_cloud", "sync_failed"))
            self.send_json(200, {
                "ok": True,
                "serverTime": utc_now(),
                "port": PORT,
                "lanAddresses": get_lan_addresses(),
                "awsConfigured": bool(AWS_ENDPOINT),
                "counts": {
                    "hybrid": len(h_store["consultations"]),
                    "wifi_demo": len(d_store["consultations"]),
                    "pendingCloud": pending_cloud,
                },
            })
            return

        if path == "/api/consultations":
            mode = validate_mode((qs.get("mode") or ["hybrid"])[0])
            with LOCK:
                store = load_store(mode)
            self.send_json(200, {"ok": True, "mode": mode, "consultations": store["consultations"], "serverTime": utc_now()})
            return

        if path == "/api/events":
            mode = validate_mode((qs.get("mode") or ["hybrid"])[0])
            client_q = queue.Queue(maxsize=100)
            with SSE_LOCK:
                SSE_CLIENTS.append((mode, client_q))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                hello = f"event: connected\ndata: {json.dumps({'ok': True, 'mode': mode, 'ts': utc_now()})}\n\n".encode("utf-8")
                self.wfile.write(hello)
                self.wfile.flush()
                while True:
                    try:
                        chunk = client_q.get(timeout=15)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except Exception:
                pass
            finally:
                with SSE_LOCK:
                    if (mode, client_q) in SSE_CLIENTS:
                        SSE_CLIENTS.remove((mode, client_q))
            return

        if path == "/api/sync/queue":
            with LOCK:
                store = load_store("hybrid")
                pending = [r for r in store["consultations"] if r.get("syncStatus") in ("pending_cloud", "sync_failed")]
            self.send_json(200, {"ok": True, "mode": "hybrid", "pending": pending, "awsConfigured": bool(AWS_ENDPOINT)})
            return

        self.serve_static(path)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self.read_json()
        except Exception:
            self.send_json(400, {"ok": False, "error": "Invalid JSON body"})
            return

        # 1. Create consultation (idempotent, mode-isolated)
        if path == "/api/consultations":
            mode = validate_mode(body.get("mode"))
            cid = str(body.get("consultationId") or body.get("id") or "").strip()
            mid = str(body.get("messageId") or "").strip()
            if not cid:
                self.send_json(400, {"ok": False, "error": "consultationId is required"})
                return
            with LOCK:
                store = load_store(mode)
                existing = find_record(store, cid)
                if existing or (mid and mid in store["processedMessageIds"]):
                    self.send_json(200, {
                        "ok": True,
                        "ackType": "server_ack",
                        "duplicate": True,
                        "messageId": mid,
                        "consultationId": cid,
                        "mode": mode,
                        "deliveryStatus": "delivered",
                        "ackedAt": utc_now(),
                        "record": existing,
                    })
                    return
                now = utc_now()
                record = dict(body)
                record["schemaVersion"] = 1
                record["consultationId"] = cid
                record["mode"] = mode
                record["isDemo"] = (mode == "wifi_demo")
                record["messageId"] = mid or f"c-{cid}"
                record["timestamp"] = record.get("timestamp") or now
                record["updatedAt"] = now
                record["deliveryStatus"] = "delivered"
                record["reviewStatus"] = record.get("reviewStatus") or "waiting"
                record["doctorResponse"] = record.get("doctorResponse")
                record["syncStatus"] = "local_only" if mode == "wifi_demo" else "pending_cloud"
                acks = record.get("acks") or {}
                acks["serverAckAt"] = now
                record["acks"] = acks
                processed = list(record.get("processedMessageIds") or [])
                if record["messageId"] not in processed:
                    processed.append(record["messageId"])
                record["processedMessageIds"] = processed

                store["consultations"].insert(0, record)
                store["processedMessageIds"].append(record["messageId"])
                save_store(mode, store)
            broadcast_event(mode, "consultation", record)

            self.send_json(201, {
                "ok": True,
                "ackType": "server_ack",
                "duplicate": False,
                "messageId": record["messageId"],
                "consultationId": cid,
                "mode": mode,
                "deliveryStatus": "delivered",
                "ackedAt": now,
                "record": record,
            })
            return

        # 2. Doctor response
        if path.startswith("/api/consultations/") and path.endswith("/response"):
            parts = path.split("/")
            cid = urllib.parse.unquote(parts[3])
            mode = validate_mode(body.get("mode"))
            mid = str(body.get("messageId") or "").strip()
            with LOCK:
                store = load_store(mode)
                rec = find_record(store, cid)
                if not rec:
                    self.send_json(404, {"ok": False, "error": f"Consultation {cid} not found in {mode} store"})
                    return
                if mid and mid in store["processedMessageIds"]:
                    self.send_json(200, {
                        "ok": True,
                        "ackType": "server_ack",
                        "duplicate": True,
                        "messageId": mid,
                        "consultationId": cid,
                        "ackedAt": utc_now(),
                        "record": rec,
                    })
                    return
                now = utc_now()
                rec["doctorResponse"] = {
                    "messageId": mid,
                    "doctor": body.get("doctor") or {"name": "Doctor"},
                    "assessment": body.get("assessment") or "",
                    "recommendations": body.get("recommendations") or [],
                    "prescriptions": body.get("prescriptions") or [],
                    "followUp": body.get("followUp") or "",
                    "notes": body.get("notes") or "",
                    "priority": body.get("priority") or "",
                    "sentAt": body.get("timestamp") or now,
                    "deliveredAt": now,
                    "ackedByAnmAt": None,
                }
                if rec.get("reviewStatus") != "completed":
                    rec["reviewStatus"] = "responded"
                rec["updatedAt"] = now
                if mode == "hybrid":
                    rec["syncStatus"] = "pending_cloud"
                if mid:
                    rec.setdefault("processedMessageIds", []).append(mid)
                    store["processedMessageIds"].append(mid)
                save_store(mode, store)
            broadcast_event(mode, "response", rec)

            self.send_json(200, {
                "ok": True,
                "ackType": "server_ack",
                "duplicate": False,
                "messageId": mid,
                "consultationId": cid,
                "ackedAt": now,
                "record": rec,
            })
            return

        # 3. Review status update
        if path.startswith("/api/consultations/") and path.endswith("/status"):
            parts = path.split("/")
            cid = urllib.parse.unquote(parts[3])
            mode = validate_mode(body.get("mode"))
            new_status = str(body.get("reviewStatus") or "").strip()
            mid = str(body.get("messageId") or "").strip()
            if new_status not in ("waiting", "reviewing", "responded", "completed"):
                self.send_json(400, {"ok": False, "error": "Invalid reviewStatus"})
                return
            with LOCK:
                store = load_store(mode)
                rec = find_record(store, cid)
                if not rec:
                    self.send_json(404, {"ok": False, "error": "Consultation not found"})
                    return
                if not (mid and mid in store["processedMessageIds"]):
                    rec["reviewStatus"] = new_status
                    rec["updatedAt"] = utc_now()
                    if mode == "hybrid":
                        rec["syncStatus"] = "pending_cloud"
                    if mid:
                        store["processedMessageIds"].append(mid)
                    save_store(mode, store)
            broadcast_event(mode, "status", {"consultationId": cid, "reviewStatus": new_status})
            self.send_json(200, {"ok": True, "ackType": "server_ack", "consultationId": cid, "reviewStatus": new_status, "ackedAt": utc_now()})
            return

        # 4. End-to-end receipt ACK (doctor_received / anm_response_received)
        if path.startswith("/api/consultations/") and path.endswith("/ack"):
            parts = path.split("/")
            cid = urllib.parse.unquote(parts[3])
            mode = validate_mode(body.get("mode"))
            ack_kind = str(body.get("ackKind") or "")
            with LOCK:
                store = load_store(mode)
                rec = find_record(store, cid)
                if not rec:
                    self.send_json(404, {"ok": False, "error": "Consultation not found"})
                    return
                now = utc_now()
                rec.setdefault("acks", {})
                if ack_kind == "doctor_received":
                    rec["acks"]["doctorReceivedAt"] = now
                elif ack_kind == "anm_response_received":
                    rec["acks"]["anmResponseAckAt"] = now
                    if rec.get("doctorResponse"):
                        rec["doctorResponse"]["ackedByAnmAt"] = now
                rec["updatedAt"] = now
                save_store(mode, store)
            broadcast_event(mode, "ack", {"consultationId": cid, "ackKind": ack_kind, "ackedAt": now})
            self.send_json(200, {"ok": True, "ackType": "receipt_ack", "consultationId": cid, "ackKind": ack_kind, "ackedAt": now})
            return

        # 5. Real AWS Cloud Sync (never fakes success when unconfigured!)
        if path == "/api/sync/trigger":
            if not AWS_ENDPOINT:
                with LOCK:
                    store = load_store("hybrid")
                    pending_count = sum(1 for r in store["consultations"] if r.get("syncStatus") in ("pending_cloud", "sync_failed"))
                self.send_json(200, {
                    "ok": False,
                    "awsConfigured": False,
                    "synced": 0,
                    "pending": pending_count,
                    "message": "AAROH_AWS_ENDPOINT is not configured on this server. Pending hybrid records remain safely queued locally.",
                })
                return
            synced = 0
            failed = 0
            with LOCK:
                store = load_store("hybrid")
                for rec in store["consultations"]:
                    if rec.get("syncStatus") not in ("pending_cloud", "sync_failed"):
                        continue
                    try:
                        headers = {"Content-Type": "application/json"}
                        if AWS_API_KEY:
                            headers["X-API-Key"] = AWS_API_KEY
                        req = urllib.request.Request(AWS_ENDPOINT, data=json.dumps(rec).encode("utf-8"), headers=headers, method="POST")
                        with urllib.request.urlopen(req, timeout=6) as resp:
                            if 200 <= resp.status < 300:
                                rec["syncStatus"] = "synced"
                                rec["syncedAt"] = utc_now()
                                synced += 1
                            else:
                                rec["syncStatus"] = "sync_failed"
                                failed += 1
                    except (urllib.error.URLError, TimeoutError, Exception):
                        rec["syncStatus"] = "sync_failed"
                        failed += 1
                save_store("hybrid", store)
            self.send_json(200, {"ok": failed == 0, "awsConfigured": True, "synced": synced, "failed": failed})
            return

        # 6. Wi-Fi Demo Seed / Reset (strictly isolated from Hybrid!)
        if path == "/api/demo/seed":
            with LOCK:
                store = load_store("wifi_demo")
                added = 0
                for rec in sample_demo_records():
                    if not find_record(store, rec["consultationId"]):
                        store["consultations"].append(rec)
                        store["processedMessageIds"].append(rec["messageId"])
                        added += 1
                save_store("wifi_demo", store)
            if added > 0:
                broadcast_event("wifi_demo", "consultation", {"added": added})
            self.send_json(200, {"ok": True, "mode": "wifi_demo", "added": added, "total": len(store["consultations"])})
            return

        if path == "/api/demo/reset":
            with LOCK:
                save_store("wifi_demo", {"mode": "wifi_demo", "consultations": [], "processedMessageIds": []})
            broadcast_event("wifi_demo", "demo_reset", {"cleared": True})
            self.send_json(200, {"ok": True, "mode": "wifi_demo", "cleared": True})
            return

        self.send_json(404, {"ok": False, "error": "Unknown API endpoint"})


def main():
    lan = get_lan_addresses()
    server = ThreadingHTTPServer((HOST, PORT), AarohHandler)
    print("=" * 64)
    print("  AAROH Unified Local Backend Server")
    print("=" * 64)
    print(f"  Local URL:      http://localhost:{PORT}/")
    for ip in lan:
        print(f"  Wi-Fi LAN URL:  http://{ip}:{PORT}/")
        print(f"    -> ANM:       http://{ip}:{PORT}/anm/")
        print(f"    -> Doctor:    http://{ip}:{PORT}/doctor/")
    print(f"  AWS Sync:       {'Configured (' + AWS_ENDPOINT + ')' if AWS_ENDPOINT else 'Not configured (records stay queued locally)'}")
    print(f"  Hybrid Store:   {HYBRID_FILE}")
    print(f"  Demo Store:     {DEMO_FILE}")
    print("=" * 64)
    print("  Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AAROH server...")
        server.server_close()


if __name__ == "__main__":
    main()

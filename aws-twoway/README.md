# AAROH — Two-Way AWS IoT Core + Lambda + DynamoDB Backend

> **Zero Frontend Changes · Zero AWS on ANM Device**  
> This package is completely **standalone** (NOT integrated into `D:\ky` or `setucare-lora-telemedicine`). It contains:
> - **Standalone AWS Backend (`aws/`):** `cloudformation_console.yaml` (32 resources, CloudShell-ready), `template.yaml` (SAM), `lambdas/`, `dist/*.zip`, and `iot/gateway_policy_example.json`.
> - **Standalone AWS Frontend (`frontend/index.html`):** Zero-dependency Doctor & Two-Way AWS Operations Dashboard (works immediately in **Offline Preview Mode** with clearly labeled sample data, and connects to your live `ApiBaseUrl` + API Key once your AWS account activates).
> - **Optional Bridge & Firmware:** `doctor_bridge/doctor_iot_bridge.py` and `gateway_esp32/aaroh_gateway_esp32_iot/`.
> Neither the ANM device nor any existing HTML app is modified.

---

## Two-Way Architecture

```text
  [OFFLINE ANM]               [4G/Wi-Fi RELAY GATEWAY]                    [AWS CLOUD (ap-south-1)]                      [HOSPITAL DOCTOR END]
  Zero AWS!                   ESP32 + SX1278 LoRa                         mTLS MQTT + Lambda + DynamoDB + SNS           Zero Frontend Changes!

  ANM Node (LoRa) ──433 MHz──▶ ESP32 Gateway
                                 │  Publish (mTLS QoS 1)
                                 │  aaroh/v1/gateways/{id}/uplink
                                 ▼
                               AWS IoT Core Rule ──▶ uplink_ingest.py ──▶ DynamoDB (aaroh_consultations)
                                                       │               ├──▶ DynamoDB (aaroh_alerts, TTL 30d) [if emergency]
                                                       │               └──▶ Amazon SNS (SMS / Email Alert)   [if emergency]
                                                       ├──▶ aws_ack ──▶ aaroh/v1/gateways/{id}/ack ──▶ ESP32 ──▶ LoRa ACK to ANM
                                                       └──▶ event   ──▶ aaroh/v1/doctors/inbox
                                                                                                                  ▲
                                                                                                                  │ Poll / Sync
                                                                                                            doctor_iot_bridge.py
                                                                                                                  │
                                                                                                            aaroh_server.py (SSE)
                                                                                                                  │
                                                                                                          Doctor UI (unchanged)
                                                                                                                  │
  ANM Node (LoRa) ◀──433 MHz── ESP32 Gateway ◀──QoS 1 MQTT Downlink── downlink_dispatch.py ◀── POST /response ◀───┘
     │                         (retries 3×,      aaroh/v1/gateways/{id}/downlink   │
     │                          sends            & persistent session)               └──▶ DynamoDB (downlinkStatus)
     └── response_ack ──LoRa──▶ gateway_downlink_ack / anm_response_ack ──▶ uplink_ingest.py ──▶ delivered_to_anm
```

---

## MQTT Topic Contract (Least-Privilege Policy)

Each ESP32 gateway authenticates using its own **X.509 certificate** and can ONLY access its own `${iot:Connection.Thing.ThingName}` topics:

| Direction | MQTT Topic | QoS | Purpose |
| :--- | :--- | :---: | :--- |
| Gateway → AWS | `aaroh/v1/gateways/{gatewayId}/uplink` | 1 | `consultation`, `secure_payload`, `gateway_downlink_ack`, `anm_response_ack`, `gateway_status` |
| AWS → Gateway | `aaroh/v1/gateways/{gatewayId}/ack` | 1 | `aws_ack` confirming DynamoDB persistence (triggers LoRa ACK to ANM) |
| AWS → Gateway | `aaroh/v1/gateways/{gatewayId}/downlink` | 1 | Doctor updates (`doctor_response`, `status_update`, or encrypted `secure_payload`) |
| AWS → Doctor | `aaroh/v1/doctors/inbox` | 1 | Real-time notification when new consultation, alert, or ANM ACK arrives |

---

## Step 1 — Deploy AWS Stack (SAM)

```bash
cd aws
sam build
sam deploy --guided
```
Recommended parameters:
- `AlertEmail`: your email address (optional; confirm the SNS subscription email)
- `AlertOnPriority`: `false` (alerts on `emergency` only) or `true` (also alerts on `priority`)

Copy these outputs after deploy:
- `ApiBaseUrl` (e.g. `https://xxxx.execute-api.ap-south-1.amazonaws.com/Prod`)
- Retrieve your API Gateway key from **AWS Console → API Gateway → API Keys**.

## Step 2 — Provision ESP32 Gateway Thing in AWS IoT Core

1. Open **AWS IoT Core → Manage → Things → Create Thing** named `aaroh-gw-01`.
2. Auto-generate a certificate, download:
   - `AmazonRootCA1.pem`
   - `device-certificate.pem.crt`
   - `private.pem.key`
3. Attach the policy created by SAM: **`AarohGatewayTwoWayPolicy`** (also saved in [aws/iot/gateway_policy_example.json](aws/iot/gateway_policy_example.json)).
4. Copy [secrets.h.example](gateway_esp32/aaroh_gateway_esp32_iot/secrets.h.example) → `secrets.h` (gitignored!) and paste Wi-Fi, IoT endpoint, and PEM certs.

## Step 3 — Test the FULL Two-Way Loop RIGHT NOW (Without Working LoRa!)

Since your LoRa module is currently unavailable, flash the **`gateway_esp32_sim_no_lora`** environment (`SIM_LORA_LOOPBACK=1`):

```bash
pio run -d gateway_esp32/aaroh_gateway_esp32_iot -e gateway_esp32_sim_no_lora -t upload
```

Then run **3 terminals** on your computer (zero frontend edits!):
1. **Unmodified local backend (`D:\ky`):**
   ```powershell
   py -3.12 D:\ky\aaroh-unified-system\server\aaroh_server.py
   ```
2. **Doctor Two-Way AWS Bridge:**
   ```powershell
   $env:AAROH_AWS_API_BASE = "https://xxxx.execute-api.ap-south-1.amazonaws.com/Prod"
   $env:AAROH_AWS_API_KEY  = "<your-api-key>"
   py -3.12 doctor_bridge\doctor_iot_bridge.py --local-server http://localhost:8787
   ```
3. **Open the untouched Doctor UI:** `http://localhost:8787/doctor/` (keep in **Hybrid Mode**).

Now test:
1. Open **ESP32 Serial Monitor (`115200`)** and type `test_emergency` → press Enter.
2. Watch:
   - ESP32 publishes to **AWS IoT Core** → `uplink_ingest.py` saves to **DynamoDB (`aaroh_consultations`)**, writes alert to **`aaroh_alerts`**, and fires **SNS Alert**.
   - ESP32 receives **`aws_ack`** over MQTT.
   - `doctor_iot_bridge.py` prints `[ALERT] EMERGENCY` and imports `SC-TEST-9001` into the **Doctor UI live**.
3. Write a clinical response & click **Send response** in the Doctor UI.
4. Watch:
   - `doctor_iot_bridge.py` pushes response → **AWS API Gateway** → `downlink_dispatch.py` publishes **QoS 1 MQTT downlink**.
   - ESP32 receives the doctor's exact response over MQTT, logs `[SIM LoRa TX -> ANM]`, waits `1.5 s`, and sends **`anm_response_ack`** back through AWS IoT Core!
   - DynamoDB updates `downlinkStatus = "delivered_to_anm"`, and the Doctor UI confirms delivery!

Once your LoRa hardware is fixed, simply flash `-e gateway_esp32_lora` (`SIM_LORA_LOOPBACK=0`) — **no AWS or backend changes needed**.

---

## Key Improvements Over `D:\ky`'s Original AWS Files
- **True Two-Way Messaging:** Original `D:\ky` only had one-way write (`POST /sync`). This adds **AWS IoT Core mTLS MQTT**, QoS 1 downlinks, persistent sessions, reconnect recovery (`GET /gateways/{id}/pending`), and end-to-end `anm_response_ack` confirmation.
- **Dedicated Alerts DB + SNS:** Adds `aaroh_alerts` DynamoDB table (with 30-day TTL) + Amazon SNS emergency notifications.
- **DynamoDB Float Safety:** `common.py` recursively converts Python `float ↔ Decimal`, preventing DynamoDB write crashes on vitals like `38.9` or `58.5`.
- **Encrypted-Envelope Ready:** Transparently relays opaque `secure_payload` (AES-256-GCM) envelopes without breaking ingestion or exposing plaintext keys in AWS.
- **Least-Privilege IoT Policy:** Strictly scopes `Connect`/`Publish`/`Subscribe`/`Receive` to `${iot:Connection.Thing.ThingName}` (no wildcard device access).

---

## Local Verification Status
- **Python Lambdas & Two-Way Loop (`tests/test_lambdas_local.py`):** Verified offline with in-memory DynamoDB/SNS/IoT-Data fakes (10 test cases: demo rejection, Decimal conversion, alert + SNS trigger, idempotent dedup, encrypted envelope pass-through, QoS 1 downlink publish, reconnect pending queue, `gateway_downlink_ack`, `anm_response_ack`, alerts read API).
- **Not yet deployed / compiled locally:** `aws` CLI, `sam` CLI, and `boto3` are not installed on this machine, and `PubSubClient`/`ArduinoJson` haven't been downloaded for `gateway_esp32` yet.

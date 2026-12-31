# AAROH — Unified Telemedicine System (Hybrid + Wi-Fi Demo)

**Tagline:** Connecting Care, Beyond Distance.

Separate **ANM Interface** (`/anm/`) and **Doctor Station** (`/doctor/`) connected through one shared consultation data model, reliable ACK/retry protocol, and two strictly isolated operating modes.

---

## Project Structure

```text
aaroh-system/
├── anm/index.html                  # AAROH ANM Interface (separate dashboard & workflow)
├── doctor/index.html               # AAROH Doctor Station (separate dashboard & workflow)
├── launcher/index.html             # Start page showing LAN URLs & live health
├── shared/aaroh-protocol.js        # Shared schema, message IDs, retries, ACKs, dedup, queue
├── server/
│   ├── aaroh_server.py             # Cross-platform Python 3 stdlib backend (recommended for LAN)
│   ├── aaroh-server.ps1            # Zero-install Windows PowerShell backend (same API)
│   ├── data/                       # Separate persistent stores (created automatically)
│   │   ├── hybrid_store.json       # Real Hybrid Mode records ONLY
│   │   └── wifi_demo_store.json    # Wi-Fi Demo records ONLY
│   └── aws/
│       ├── cloud_sync_lambda.py    # AWS Lambda DynamoDB sync handler (rejects demo data)
│       └── template.yaml           # AWS SAM template (API Gateway + Lambda + DynamoDB)
├── gateway/
│   └── lora_gateway_bridge.py      # ESP32 + SX1278 LoRa USB Serial <-> server bridge
├── start-aaroh-windows.bat         # Windows launcher
└── start-aaroh.sh                  # macOS / Linux / Raspberry Pi launcher
```

---

## Quick Start — Mode B: Wi-Fi Demo (Two Computers, Same Wi-Fi)

No LoRa hardware, no AWS account, and no internet connection required.

### 1. Start the local server on Computer A

- **Recommended (Python 3 — zero pip packages required):**
  ```bash
  python3 server/aaroh_server.py
  ```
  (On Windows, double-click `start-aaroh-windows.bat` or run `python server\aaroh_server.py`.)
  The console prints your Wi-Fi LAN URL, for example:
  ```text
  Wi-Fi LAN URL:  http://192.168.1.42:8787/
    -> ANM:       http://192.168.1.42:8787/anm/
    -> Doctor:    http://192.168.1.42:8787/doctor/
  ```
  If Windows Firewall prompts, allow **Private networks**.

- **Windows fallback (no Python installed):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File server\aaroh-server.ps1 -Port 8787 -BindHost localhost
  ```
  To accept connections from a second computer using the PowerShell server, run PowerShell as Administrator with `-BindHost "+"`.

### 2. Open both interfaces separately

- **Computer A (ANM):** Open `http://localhost:8787/anm/` (or the LAN URL).
- **Computer B (Doctor, same Wi-Fi):** Open `http://<COMPUTER-A-LAN-IP>:8787/doctor/`.

### 3. Switch both apps to **Wi-Fi Demo Mode**

- On **ANM**: Go to **Settings → Connection mode → Wi-Fi Demo Mode** (confirm switch).
- On **Doctor**: Go to **Communication → Connection mode → Wi-Fi Demo Mode** (confirm switch).
- Click **Save & check** if you need to change the server URL (you can also append `?server=http://<LAN-IP>:8787` to the browser URL).
- When the local Wi-Fi server is reachable, **both** ANM and Doctor topbars and dashboards show:
  - `Wi-Fi: Connected`
  - `LoRa: Connected` *(virtual demonstration indicator — reflects active Wi-Fi server connectivity, not physical hardware)*
  - `ESP32: Connected` *(virtual demonstration indicator — reflects active Wi-Fi server connectivity, not physical hardware)*
- If the local Wi-Fi server stops or disconnects, all three indicators automatically switch to `Disconnected`.

### 4. Test the live workflow

1. (Optional) Click **Load sample demo records** to seed two sample cases (`P-2001`, `P-2002`).
2. On **ANM**, complete **New Consultation** and click **Submit consultation**.
   - Marked delivered **only after** the server returns a genuine `server_ack`.
3. On **Doctor**, the case appears automatically in **Incoming Consultations** (real-time via Server-Sent Events with 2-second polling fallback), triggers a toast notification, and sends a `doctor_received` receipt ACK.
4. Doctor opens the case (status updates to `reviewing` and syncs back to the server), writes an assessment/recommendations/follow-up, and clicks **Send response**.
5. On **ANM**, the response arrives automatically, sends an `anm_response_received` receipt ACK, marks the case `responded` with a breathing unread indicator, and lets the ANM review instructions and log medicines.
6. Refresh both browsers — records remain persisted on both the server (`server/data/wifi_demo_store.json`) and local browser storage.
7. Disconnect test: stop the server, confirm indicators change to `Disconnected`, submit a consultation or response (queued locally as pending—never falsely marked delivered), restart the server, and watch both reconnect and auto-flush without creating duplicates.

---

## Setup — Mode A: Hybrid (ESP32 + SX1278 LoRa + Gateway + AWS)

### 1. Local LoRa Communication (Existing Web Serial Flow Preserved)

1. Keep both ANM and Doctor Station in **Hybrid Mode**.
2. Open `/anm/` and `/doctor/` in Chrome or Edge.
3. Connect each station's ESP32 + SX1278 over USB via **Settings → Connect ESP32** (ANM) and **Communication → Connect ESP32** (Doctor).
4. Serial settings: `115200` baud, 8N1, newline-delimited JSON (`version: 1`, `consultation`, `ack`, `doctor_response`, `response_ack`, `ping`, `pong`, `status`, `error`).

### 2. Optional Local Gateway Bridge (LoRa ↔ Local Server / AWS)

```bash
pip install pyserial
python gateway/lora_gateway_bridge.py --port COM5 --server http://localhost:8787
```

### 3. Optional AWS Cloud Sync Deployment

1. Deploy `server/aws/template.yaml` using AWS SAM CLI:
   ```bash
   cd server/aws
   sam build
   sam deploy --guided
   ```
2. Export the returned `SyncEndpoint` and your API Gateway key before starting the server:
   ```bash
   export AAROH_AWS_ENDPOINT="https://xxxx.execute-api.region.amazonaws.com/Prod/sync"
   export AAROH_AWS_API_KEY="<your-api-key>"
   python3 server/aaroh_server.py
   ```
3. When internet is unavailable, records remain `pending_cloud` in `server/data/hybrid_store.json`. Once internet returns, trigger **Sync pending to AWS** from ANM Settings or let `lora_gateway_bridge.py` sync automatically. When `AAROH_AWS_ENDPOINT` is not set, the server honestly reports `AWS sync not configured` and never fakes sync success.

---

## Shared Data Model

Every consultation uses the same normalized schema (`schemaVersion: 1`):

- `consultationId` — unique consultation ID
- `mode` / `isDemo` — `"hybrid"` (`false`) or `"wifi_demo"` (`true`)
- `messageId` — unique per-message ID for idempotent duplicate prevention
- `patient` — demographics (`name`, `age`, `sex`, `weight`)
- `observations` — `vitals`, `symptoms`, `symptomSeverity`, `history`, `historySource`, `notes`, `priority`, `priorityReasons`, `overridden`, `overrideReason`, `uhi`
- `timestamp` / `updatedAt` — ISO 8601 timestamps
- `deliveryStatus` — `pending` | `transmitting` | `delivered` | `failed` | `queued_offline`
- `reviewStatus` — `waiting` | `reviewing` | `responded` | `completed`
- `doctorResponse` — `assessment`, `recommendations`, `prescriptions`, `followUp`, `notes`, `priority`, `doctor`, `deliveredAt`, `ackedByAnmAt`
- `syncStatus` — `local_only` (Wi-Fi Demo) | `pending_cloud` | `syncing` | `synced` | `sync_failed`
- `acks` — `serverAckAt`, `doctorReceivedAt`, `anmResponseAckAt`

## Mode Isolation Guarantees

- Separate browser `localStorage` keys (`aaroh_anm_hybrid_v1` / `setucare_doctor_v1` vs `aaroh_anm_wifi_demo_v1` / `aaroh_doctor_wifi_demo_v1`).
- Separate server data files (`hybrid_store.json` vs `wifi_demo_store.json`).
- AWS Lambda explicitly rejects any record with `mode === "wifi_demo"` or `isDemo === true`.
- Mode switching always requires explicit user confirmation—never silent.

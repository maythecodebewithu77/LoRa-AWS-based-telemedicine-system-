# AAROH — LoRa + AWS Telemedicine System

**Connecting Care, Beyond Distance.**  
An offline-first rural telemedicine system built on a **433 MHz LoRa (`SX1278`) hardware link**, a **custom 4-layer RP2040-LoRa PCB (`v3`)**, an **offline ANM field interface**, and an **AWS-interfaced Doctor Station backend**.

> **Core Architecture Rule:**  
> - **ANM Side (100% Offline):** Connects strictly over **433 MHz LoRa (`ESP8266` / `ESP32` + `SX1278`)** — zero internet and zero AWS interface on the ANM device.  
> - **LoRa Receiver / Relay Side:** Receives consultations over 433 MHz LoRa at a reliable 4G/Wi-Fi point and pushes them into **AWS** (`API Gateway / AWS IoT Core → Lambda → DynamoDB + SNS Alerts`).  
> - **Doctor Dashboard Side:** The **Doctor Station alone** interfaces with the **AWS cloud backend** to fetch consultations/alerts and dispatch doctor responses back through the relay.

---

## Table of Contents
1. [System Architecture](#system-architecture)
2. [Custom PCB & Hardware Stack (`v3`)](#custom-pcb--hardware-stack-v3)
3. [Software Interfaces & Screenshots (`ANM` & `Doctor Station`)](#software-interfaces--screenshots)
4. [AWS Interfacing Architecture (Receiver & Doctor Side)](#aws-interfacing-architecture-receiver--doctor-side)
5. [How to Connect Both Servers & Run the System](#how-to-connect-both-servers--run-the-system)
6. [Bill of Materials & Pinouts](#bill-of-materials--pinouts)
7. [Firmware Flashing & RF Settings](#firmware-flashing--rf-settings)
8. [Repository Structure](#repository-structure)
9. [Verification Status & Technical Notes](#verification-status--technical-notes)
10. [License & Attributions](#license--attributions)

---

## System Architecture

```text
┌────────────────────────────────────────────────────────────────────────────┐
│  RURAL SUB-CENTRE (100% OFFLINE — NO AWS, NO INTERNET)                     │
│  [ANM Interface: software/anm/index.html]                                  │
│         │  USB Serial (115200 8N1, newline-delimited JSON)                 │
│         ▼                                                                  │
│  [ANM LoRa Node: ESP8266 NodeMCU / ESP32 + SX1278 Ra-01/Ra-02]             │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ 433.0 MHz LoRa RF (SF10 · BW 125 kHz · SW 0x42)
                                ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  LORA RELAY / RECEIVER POINT (RELIABLE 4G / WI-FI)                         │
│  [LoRa Receiver: RP2040-LoRa v3 Dongle / ESP32 + SX1278]                   │
│         │  gateway/lora_gateway_bridge.py   OR   aws-twoway/gateway_esp32  │
│         ▼                                                                  │
│  [AWS Cloud (ap-south-1) — Architecture Ready]                             │
│   • REST Sync Stack (software/server/aws/):                                │
│       API Gateway (POST /sync) -> Lambda -> DynamoDB (aaroh_consultations) │
│   • Two-Way IoT Core Stack (aws-twoway/):                                  │
│       AWS IoT Core mTLS MQTT -> Lambda -> DynamoDB + aaroh_alerts + SNS    │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ HTTPS REST API + Live SSE
                                ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  HOSPITAL / PRIMARY HEALTH CENTRE (DOCTOR SIDE ONLY HAS AWS INTERFACE)     │
│  [Doctor Backend: software/server/aaroh_server.py]                         │
│         │  Real-time Server-Sent Events (SSE) + 2s polling fallback        │
│         ▼                                                                  │
│  [Doctor Station UI: software/doctor/index.html]                           │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Custom PCB & Hardware Stack (`v3`)

Compact 4-layer (`28 × 58 mm`) direct-plug **male USB-C** (`Molex 105444-0001`) dongle with **RP2040** MCU, **16 MB QSPI Flash**, **AP2112K-3.3** LDO, **USBLC6-2SC6** ESD protection, ferrite-isolated `+3V3_RF`, **Ai-Thinker Ra-01 (`SX1278`, 433 MHz)**, and **50 Ω edge-mount SMA** connector (`Amphenol 132289`).

| PCB Layout (`v3` Routed) | PCB — Top (`RP2040`, USB-C, SMA) | PCB — Bottom (`Ra-01/02`, Flash, LDO) |
| :---: | :---: | :---: |
| ![PCB v3 Layout](docs/images/dongle_v3_pcb_layout.png) | ![PCB Top](docs/images/dongle_v3_3d_top.png) | ![PCB Bottom](docs/images/dongle_v3_3d_bottom.png) |

- **Schematic (`A4` Landscape):** [View PDF](docs/images/schematic_a4.pdf) · [Vector SVG](hardware/exports/schematic_a4.svg)
- **KiCad Files:** [PCB (`v3`)](hardware/setucare_rp2040_dongle_routed_v3.kicad_pcb) · [Schematic (`A4`)](hardware/setucare_rp2040_dongle_a4.kicad_sch) · [Gerbers](hardware/exports/gerbers/) · [STEP Model](hardware/exports/setucare_rp2040_dongle_routed_v3.step)
- **STEP Model Note:** `hardware/3dmodels/lora-ra-02-ai-thinker.STEP` is visually scaled to fit the bare `Ai-Thinker Ra-01` (`16 × 17 mm`, `2.0 mm` pitch) footprint.

> **RF & Power Safety:** Always attach a tuned **433 MHz 50 Ω antenna** before powering on or transmitting. Power `Ra-01`/`Ra-02` strictly at **3.3 V** (≥ 300 mA peak). Leave π-match shunts `C15` and `C21` **DNP** and populate `R8 = 0 Ω`.

---

## Software Interfaces & Screenshots

### Launcher (`software/launcher/index.html`)
Shows live backend status, consultation counts, pending cloud sync count, and AWS interface readiness.

![AAROH Launcher](docs/images/screenshots/01_launcher.png)

### ANM Interface — 100% Offline LoRa (`software/anm/index.html`)
- **Daily Summary Dashboard:** Total consultations, Emergency/Priority counts, awaiting confirmations, LoRa connection pill, recent cases, and assigned PHC destination card.
- **Navigation:** `Dashboard`, `Patient Registration`, `New Consultation` (6-step wizard: Patient/ABHA, Vitals, Symptoms, History, Priority Assistant, Review), `Patient Records`, `Messages`, `Sync Queue`, `PHC Directory`, and `Settings`.
- **Offline LoRa Only (`Settings`):** Explicitly operates strictly over **433 MHz LoRa (`ESP32` / `ESP8266` + `SX1278`)** — **no Wi-Fi Demo and no AWS interface on the ANM side**.

| ANM Dashboard | ANM New Consultation Wizard | ANM Settings — Offline LoRa Only |
| :---: | :---: | :---: |
| ![ANM Dashboard](docs/images/screenshots/02_anm_dashboard.png) | ![ANM Wizard](docs/images/screenshots/03_anm_wizard.png) | ![ANM Offline LoRa Settings](docs/images/screenshots/04_anm_lora_settings.png) |

### Doctor Station — AWS Cloud & LoRa Receiver Backend (`software/doctor/index.html`)
- **Triage Overview (`Dashboard`):** Live KPI cards (`Waiting for review`, `Emergency`, `Priority`, `Routine`) and incoming queue updated in real time via Server-Sent Events (SSE) with 2-second polling fallback.
- **Clinical Workflow Queues:** `Incoming`, `In Review`, `Responded`, `Completed`, `Communication`, and `Settings`.
- **Consultation Detail & Response Panel:** Patient demographics, vital signs, reported symptoms, ANM priority rationale, and Doctor Response editor (`Assessment`, `Recommendations`, `Follow-up instructions`, `Doctor notes`, `Send response`, `Save draft`, `Mark completed`).
- **AWS Cloud & LoRa Receiver Backend (`Communication`):** Connects strictly to the **AWS-interfaced backend** fed by the LoRa relay receiver (`API Gateway / IoT Core → Lambda → DynamoDB + SNS`), displaying backend status, retry queue, and AWS readiness.

| Doctor Station Dashboard | Doctor Communication — AWS Cloud & LoRa Receiver Backend |
| :---: | :---: |
| ![Doctor Dashboard](docs/images/screenshots/05_doctor_dashboard.png) | ![Doctor AWS Backend](docs/images/screenshots/06_doctor_aws_backend.png) |

---

## AWS Interfacing Architecture (Receiver & Doctor Side)

The **ANM node itself stays completely offline over LoRa**. The AWS interfacing architecture is ready in **two backend layers** on the **LoRa relay/receiver side and Doctor backend**:

### 1. REST Sync Stack (`software/server/aws/` + `software/server/aaroh_server.py`)
- **Doctor Backend APIs (`software/server/aaroh_server.py` / `aaroh-server.ps1`):**
  - `GET /api/health` — backend status, `awsConfigured`, consultation & pending cloud counts.
  - `GET /api/sync/queue?mode=hybrid` — consultations awaiting upload (`pending_cloud` / `sync_failed`).
  - `POST /api/sync/trigger` — reads `AAROH_AWS_ENDPOINT` & `AAROH_AWS_API_KEY`, POSTs records over HTTPS with `X-API-Key`, and queues safely when offline/unconfigured.
- **AWS SAM Stack (`software/server/aws/template.yaml` & `cloud_sync_lambda.py`):**
  - **Amazon API Gateway (`POST /sync`, API Key required)** → **AWS Lambda (`python3.12`)** → **Amazon DynamoDB (`aaroh_consultations`, SSE enabled)**.
- **Relay Auto-Sync (`software/gateway/lora_gateway_bridge.py`):** Bridges LoRa USB serial ↔ `aaroh_server.py` and calls `/api/sync/trigger` every `30 s`.

### 2. Two-Way AWS IoT Core + Alerts Stack (`aws-twoway/`)
Full **bi-directional Doctor ↔ AWS ↔ ESP32 LoRa Relay** architecture with emergency alerting:
- **CloudFormation Template:** [`aws-twoway/aws/cloudformation_console.yaml`](aws-twoway/aws/cloudformation_console.yaml) (32 resources: 2 DynamoDB tables, SNS topic, least-privilege IoT Policy, IoT Topic Rule, 2 Python 3.12 Lambdas, API Gateway REST API + API Key).
- **MQTT Topics (Least-Privilege X.509 mTLS Policy):**
  - `aaroh/v1/gateways/{gatewayId}/uplink` — ESP32 publishes consultations, encrypted envelopes, and ACKs (`QoS 1`).
  - `aaroh/v1/gateways/{gatewayId}/ack` — AWS publishes `aws_ack` after DynamoDB persistence.
  - `aaroh/v1/gateways/{gatewayId}/downlink` — Doctor responses & status updates pushed to ESP32 (`QoS 1`, persistent session + `GET /gateways/{id}/pending` recovery).
  - `aaroh/v1/doctors/inbox` — live inbox, alerts, and delivery receipt notifications.
- **Emergency Alerts:** `uplink_ingest.py` converts floats to `Decimal` safely, writes emergency alerts to **`aaroh_alerts`** (30-day TTL), and publishes to **Amazon SNS (`aaroh-emergency-alerts`)**.
- **Doctor AWS Bridge:** `aws-twoway/doctor_bridge/doctor_iot_bridge.py` pulls consultations/alerts from AWS into `aaroh_server.py` and sends Doctor replies back through AWS IoT Core.
- **ESP32 Relay Gateway Firmware:** `aws-twoway/gateway_esp32/aaroh_gateway_esp32_iot/` (includes `SIM_LORA_LOOPBACK=1` for bench testing).

---

## How to Connect Both Servers & Run the System

### Step 1 — Connect the LoRa Relay Receiver ↔ Local Server
1. Start the local backend server (`software/server/aaroh_server.py` — zero pip packages required):
   ```powershell
   # Windows
   py -3.12 software\server\aaroh_server.py
   # (or double-click software\start-aaroh-windows.bat)
   ```
   ```bash
   # Linux / macOS / Raspberry Pi
   python3 software/server/aaroh_server.py
   ```
2. Start the LoRa USB serial bridge on the receiver machine:
   ```bash
   pip install pyserial
   python software/gateway/lora_gateway_bridge.py --port COM5 --server http://localhost:8787
   ```
   *(Replace `COM5` with `/dev/ttyUSB0` or `/dev/ttyACM0` on Linux/Raspberry Pi.)*

### Step 2 — Connect the Local Backend ↔ AWS REST API (`software/server/aws/`)
1. Deploy the AWS stack:
   ```bash
   cd software/server/aws
   sam build
   sam deploy --guided
   ```
2. Export the returned `SyncEndpoint` and API key, then restart the backend server:
   - **Windows PowerShell:**
     ```powershell
     $env:AAROH_AWS_ENDPOINT = "https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod/sync"
     $env:AAROH_AWS_API_KEY  = "<your-api-key>"
     py -3.12 software\server\aaroh_server.py
     ```
   - **Linux / macOS:**
     ```bash
     export AAROH_AWS_ENDPOINT="https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod/sync"
     export AAROH_AWS_API_KEY="<your-api-key>"
     python3 software/server/aaroh_server.py
     ```
3. The Doctor Station `Communication` tab automatically displays **`AWS sync configured`**, and records push every `30 s` via `lora_gateway_bridge.py`.

### Step 3 — Connect Two-Way AWS IoT Core Server ↔ Doctor Server (`aws-twoway/`)
1. Deploy [`aws-twoway/aws/cloudformation_console.yaml`](aws-twoway/aws/cloudformation_console.yaml) (full CloudShell commands in [`aws-twoway/README.md`](aws-twoway/README.md)) and save `ApiBaseUrl`, `ApiKey`, IoT Endpoint, and Thing `aaroh-gw-01` certificates into `secrets.h`.
2. **Terminal 1 — Doctor local backend:**
   ```powershell
   py -3.12 software\server\aaroh_server.py
   ```
3. **Terminal 2 — Two-Way AWS ↔ Doctor Bridge:**
   ```powershell
   $env:AAROH_AWS_API_BASE = "https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod"
   $env:AAROH_AWS_API_KEY  = "<your-api-key>"
   py -3.12 aws-twoway\doctor_bridge\doctor_iot_bridge.py --local-server http://localhost:8787
   ```
4. **Flash the ESP32 Relay Gateway** (`gateway_esp32_lora` for live LoRa, or `gateway_esp32_sim_no_lora` with `SIM_LORA_LOOPBACK=1` for bench testing).
5. **Open Interfaces:**
   - **Launcher:** `http://localhost:8787/`
   - **ANM (Offline LoRa UI):** `http://localhost:8787/anm/`
   - **Doctor Station (AWS + LoRa Backend):** `http://localhost:8787/doctor/`

---

## Bill of Materials & Pinouts

- **Grouped BOM (21 items: 36 populated + 2 DNP):** [docs/BOM.csv](docs/BOM.csv)
- **Per-RefDes BOM (exact 38 components from `netlist_a4.xml`):** [docs/BOM_per_refdes.csv](docs/BOM_per_refdes.csv)
- **Pinout & Wiring Tables (RP2040 v3, ESP8266 NodeMCU/D1 Mini, ESP32 DevKit V1):** [docs/PINOUT.md](docs/PINOUT.md)

---

## Firmware Flashing & RF Settings

All LoRa sketches use **`RadioLib 7.x`** with identical RF settings: **`433.0 MHz`**, **`BW 125 kHz`**, **`SF10`**, **`CR 4/5`**, **`Sync Word 0x42`**, **`+17 dBm`**, `8`-symbol preamble, HW CRC ON, `120 mA` current limit, `200 B` chunks / `45 ms` gap.

| Target | Firmware Folder | Notes |
| :--- | :--- | :--- |
| Doctor Station (`RP2040 Dongle v3` / `Pico`) | `firmware/doctor_rp2040_lora/` | `BOARD_PICO_DEV_LED=0` for `v3` (`GP25` NC); `=1` for stock Pico |
| ANM Field Node (`ESP8266 NodeMCU / D1 Mini`) | `firmware/anm_esp8266_lora/` | Boot-safe HSPI (`D5–D8`, `D0–D2`), Wi-Fi OFF |
| ANM Field Node (`ESP32 DevKit V1`, optional) | `firmware/anm_esp32_lora/` | VSPI (`18/19/23/5/14/26/33`), Wi-Fi/BT OFF |
| Two-Way Relay Gateway (`ESP32` + AWS IoT) | `aws-twoway/gateway_esp32/aaroh_gateway_esp32_iot/` | mTLS X.509 MQTT; includes `SIM_LORA_LOOPBACK=1` |

---

## Repository Structure

```text
LoRa-AWS-based-telemedicine-system-/
├── aws-twoway/               # Two-way AWS IoT Core + Lambda + DynamoDB Alerts + SNS stack
│   ├── aws/                  # cloudformation_console.yaml, template.yaml, lambdas/, dist/*.zip, iot/
│   ├── doctor_bridge/        # Bridge connecting aaroh_server.py <-> two-way AWS API
│   ├── gateway_esp32/        # ESP32 mTLS MQTT <-> SX1278 LoRa relay gateway firmware
│   └── tests/                # 10 offline unit tests (Decimal safety, alerts, ACKs, dedup)
├── docs/
│   ├── BOM.csv / BOM_per_refdes.csv / PINOUT.md
│   └── images/               # KiCad v3 PCB views, schematic_a4.pdf, clean UI screenshots/
├── firmware/                 # SX1278 LoRa sketches (RP2040 v3, ESP8266, ESP32)
├── hardware/                 # Canonical KiCad v3 PCB, A4 schematic, footprints, 3D models, Gerbers
├── software/                 # AAROH platform (Offline ANM, AWS-backed Doctor, Launcher, Server)
├── .gitignore
├── LICENSE                   # MIT (+ third-party attributions)
└── README.md
```

---

## Verification Status & Technical Notes

- **AWS Two-Way Lambdas (`aws-twoway/tests/test_lambdas_local.py`):** **`10/10` unit tests passed** offline (demo rejection, `float → Decimal` conversion, emergency `aaroh_alerts` DB + SNS trigger, idempotent dedup, encrypted envelope pass-through, QoS 1 downlink publish, reconnect pending queue, `gateway_downlink_ack`, `anm_response_ack`, `GET /alerts`).
- **CloudFormation & Policy Validation:** `cloudformation_console.yaml` (`32` resources) and `gateway_policy_example.json` validated cleanly with `PyYAML` / `json`.
- **UI Runtime & Screenshots:** `software/launcher`, `software/anm`, and `software/doctor` rendered against `aaroh_server.py` in headless Chrome with **`0` JS errors** (no Wi-Fi Demo UI remaining).
- **Firmware:** `firmware/anm_esp32_lora` compiled cleanly via PlatformIO (`espressif32 @ 8.0.0`, `RadioLib @ 7.8.1`). `doctor_rp2040_lora`, `anm_esp8266_lora`, and `gateway_esp32` are source/API-verified.
- **Technical Notes:**
  1. `software/server/aws/cloud_sync_lambda.py` passes raw dicts to DynamoDB without `Decimal` conversion — prefer `aws-twoway/aws/lambdas/` for numeric float safety.
  2. `software/gateway/lora_gateway_bridge.py` emits `"type": "doctor_response"`, whereas the standalone `firmware/` LoRa sketches relay `"type": "response"` / `"secure_payload"` lines transparently.
  3. `software/anm` & `software/doctor` send JSON over USB/LAN HTTP; AWS traffic uses HTTPS / mTLS X.509 and DynamoDB server-side encryption (SSE).

---

## License & Attributions

Released under the [MIT License](LICENSE). Third-party libraries retain their own licenses (`RadioLib` MIT; `arduino-pico`, ESP8266, and ESP32 Arduino cores LGPL-2.1).

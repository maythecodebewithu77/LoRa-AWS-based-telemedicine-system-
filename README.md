# AAROH — LoRa + AWS Hybrid Telemedicine System

**Connecting Care, Beyond Distance.**  
An offline-first rural telemedicine platform combining a **433 MHz LoRa (`SX1278`) hardware stack & custom 4-layer RP2040-LoRa dongle PCB (`v3`)** with a **dual-mode software platform** (`Hybrid Mode: LoRa + AWS` and `Wi-Fi Demo Mode`).

> **Architecture Scope:**  
> - **ANM Field Side is 100% Offline:** Rural sub-centre ANM nodes communicate strictly over **433 MHz LoRa** — zero internet, zero cellular signal, and zero AWS interface on ANM devices.  
> - **AWS Interface on the LoRa Relay / Receiver Side & Doctor Side:** Both AWS integration stacks are built and ready (`software/server/aws/` REST sync + `aws-twoway/` two-way AWS IoT Core, Lambda, DynamoDB, and SNS alerts) and wired into the local backend and `Hybrid Mode` interface controls.

---

## Table of Contents
1. [System Architecture](#system-architecture)
2. [Hardware Stack — Prototypes & Custom PCB (Rev v3)](#hardware-stack--prototypes--custom-pcb-rev-v3)
3. [Software Interfaces & Screenshots (`ANM` & `Doctor Station`)](#software-interfaces--screenshots)
4. [AWS Integration Architecture (Ready on LoRa Relay & Doctor Side)](#aws-integration-architecture-ready-on-lora-relay--doctor-side)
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
│  RELIABLE 4G / WI-FI RELAY POINT (AWS INTERFACE LIVES HERE)                │
│  [LoRa Relay Receiver: RP2040-LoRa v3 Dongle / ESP32 + SX1278]             │
│         │  gateway/lora_gateway_bridge.py   OR   aws-twoway/gateway_esp32  │
│         ▼                                                                  │
│  [AWS Cloud (ap-south-1) — Implemented & Ready]                            │
│   • REST Sync Stack (software/server/aws/):                                │
│       API Gateway (POST /sync) -> Lambda -> DynamoDB (aaroh_consultations) │
│   • Two-Way IoT Core Stack (aws-twoway/):                                  │
│       AWS IoT Core mTLS MQTT -> Lambda -> DynamoDB + aaroh_alerts + SNS    │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ HTTPS / REST API + Live SSE
                                ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  PRIMARY HEALTH CENTRE / DISTRICT HOSPITAL                                 │
│  [Local Backend: software/server/aaroh_server.py]                          │
│         │  Real-time Server-Sent Events (SSE) + 2s polling fallback        │
│         ▼                                                                  │
│  [Doctor Station UI: software/doctor/index.html]                           │
│   • Hybrid Mode (LoRa + AWS Interface)   • Wi-Fi Demo Mode (LAN only)      │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Hardware Stack — Prototypes & Custom PCB (Rev v3)

### Working Bench Prototypes
| Doctor Station (`Raspberry Pi Pico` + `Ra-02` + 433 MHz Antenna) | ANM Field Node (`ESP8266 NodeMCU` + `Ra-02` + 433 MHz Antenna) |
| :---: | :---: |
| ![Doctor RP2040 Pico + Ra-02 Prototype](docs/images/prototype_doctor_pico_ra02.jpg) | ![ANM ESP8266 NodeMCU + Ra-02 Prototype](docs/images/prototype_anm_esp8266_ra02.jpg) |

### Custom 4-Layer PCB — RP2040-LoRa Dongle (`v3`, 28 × 58 mm)
Direct-plug **male USB-C** (`Molex 105444-0001`), **RP2040** MCU, **16 MB QSPI Flash**, **AP2112K-3.3** LDO, **USBLC6-2SC6** ESD protection, ferrite-isolated `+3V3_RF`, **Ai-Thinker Ra-01 (`SX1278`, 433 MHz)**, and **50 Ω edge-mount SMA** connector (`Amphenol 132289`).

| PCB Layout (`v3` Routed) | PCB — Top (`RP2040`, USB-C, SMA) | PCB — Bottom (`Ra-01/02`, Flash, LDO) |
| :---: | :---: | :---: |
| ![PCB v3 Layout](docs/images/dongle_v3_pcb_layout.png) | ![PCB Top](docs/images/dongle_v3_3d_top.png) | ![PCB Bottom](docs/images/dongle_v3_3d_bottom.png) |

- **Schematic (`A4` Landscape):** [View PDF](docs/images/schematic_a4.pdf) · [Vector SVG](hardware/exports/schematic_a4.svg)
- **KiCad Files:** [PCB (`v3`)](hardware/setucare_rp2040_dongle_routed_v3.kicad_pcb) · [Schematic (`A4`)](hardware/setucare_rp2040_dongle_a4.kicad_sch) · [Gerbers](hardware/exports/gerbers/) · [STEP Model](hardware/exports/setucare_rp2040_dongle_routed_v3.step)
- **STEP Model Note:** `hardware/3dmodels/lora-ra-02-ai-thinker.STEP` is visually scaled to fit the bare `Ai-Thinker Ra-01` (`16 × 17 mm`, `2.0 mm` pitch) footprint.

> **RF & Power Safety:** Always attach a tuned **433 MHz 50 Ω antenna** before powering on or transmitting. Power `Ra-01`/`Ra-02` strictly at **3.3 V** (≥ 300 mA peak). Leave π-match shunts `C15` and `C21` **DNP** and populate `R8 = 0 Ω`.

---

## Software Interfaces & Screenshots

### Unified Launcher (`software/launcher/index.html`)
Displays live local server health, isolated **Hybrid** vs. **Wi-Fi Demo** record counts, AWS sync configuration status, and LAN URLs for opening ANM & Doctor on separate devices.

![AAROH Unified Launcher](docs/images/screenshots/ky_01_launcher.png)

### ANM Interface (`software/anm/index.html`)
- **Daily Summary Dashboard:** Total consultations, Emergency/Priority counts, awaiting confirmations, live connection status pills, recent cases table, and assigned PHC destination card.
- **Navigation:** `Dashboard`, `Patient Registration`, `New Consultation`, `Patient Records`, `Messages` (with unread badge), `Sync Queue`, `PHC Directory`, and `Settings`.
- **Offline Operation & Mode Isolation (`Settings`):** Explicit toggle between **`Hybrid Mode` (ESP32 + SX1278 LoRa; local queue synced via the relay gateway)** and **`Wi-Fi Demo Mode`** (local LAN server only — never mixed with Hybrid records or uploaded to AWS).

| ANM Dashboard (Synced Cases) | ANM New Consultation Wizard | ANM Settings — Hybrid & Wi-Fi Modes |
| :---: | :---: | :---: |
| ![ANM Dashboard](docs/images/screenshots/ky_02_anm_home.png) | ![ANM Consultation Wizard](docs/images/screenshots/ky_09_anm_wizard.png) | ![ANM Settings & Mode Switch](docs/images/screenshots/ky_03_anm_settings_aws.png) |

### Doctor Station (`software/doctor/index.html`)
- **Triage Overview (`Dashboard`):** Live KPI cards (`Waiting for review`, `Emergency`, `Priority`, `Routine`) and incoming queue updated in real time via Server-Sent Events (SSE) with 2-second polling fallback.
- **Clinical Workflow Queues:** `Incoming`, `In Review`, `Responded`, `Completed`, `Communication`, and `Settings`.
- **Consultation Detail & Response Panel:** Patient demographics, vital signs cards, reported symptoms, ANM priority rationale, and side-by-side Doctor Response editor (`Assessment`, `Recommendations`, `Follow-up instructions`, `Doctor notes`, optional priority tag, `Send response`, `Save draft`, `Mark completed`).
- **Communication & AWS Interface (`Communication`):** Exposes **Hybrid Mode (ESP32 + LoRa + AWS cloud sync)** vs. **Wi-Fi Demo Mode**, gateway link status breakdown, pending retries counter, and server health verification.

| Doctor Station Dashboard | Consultation Detail & Response Panel | Doctor Communication — Hybrid (AWS) & Gateway Link |
| :---: | :---: | :---: |
| ![Doctor Dashboard](docs/images/screenshots/ky_06_doctor_seeded_queue.png) | ![Doctor Consultation Detail](docs/images/screenshots/ky_07_doctor_detail.png) | ![Doctor Communication & AWS Mode](docs/images/screenshots/ky_05_doctor_comm_aws.png) |

---

## AWS Integration Architecture (Ready on LoRa Relay & Doctor Side)

The **ANM node itself remains completely offline over LoRa**. Both AWS stacks live strictly on the **LoRa relay/receiver side and Doctor backend**:

### Option 1 — Integrated Hybrid REST Sync (`software/server/aws/` + `aaroh_server.py`)
Wired directly into the local backend and `Hybrid Mode` controls:
- **Local Server APIs (`software/server/aaroh_server.py` / `aaroh-server.ps1`):**
  - `GET /api/health` — live health, `awsConfigured`, mode counts, and LAN IPs.
  - `GET /api/sync/queue?mode=hybrid` — lists consultations queued for cloud upload (`pending_cloud` / `sync_failed`).
  - `POST /api/sync/trigger` — reads `AAROH_AWS_ENDPOINT` and `AAROH_AWS_API_KEY`, POSTs queued Hybrid records over HTTPS with `X-API-Key`, and safely retains records locally when unconfigured.
- **AWS SAM Stack (`software/server/aws/template.yaml` & `cloud_sync_lambda.py`):**
  - **API Gateway (`POST /sync`, API Key required)** → **Lambda (`python3.12`)** → **DynamoDB (`aaroh_consultations`, SSE enabled)**.
  - Rejects any record with `mode == "wifi_demo"` or `isDemo == true`.
- **Gateway Auto-Sync (`software/gateway/lora_gateway_bridge.py`):** Bridges LoRa USB serial ↔ `aaroh_server.py` and invokes `/api/sync/trigger` every `30 s`.

### Option 2 — Two-Way AWS IoT Core + Alerts Stack (`aws-twoway/`)
Full **bi-directional Doctor ↔ AWS ↔ ESP32 LoRa Relay** backend with emergency alerting:
- **CloudFormation Template:** [`aws-twoway/aws/cloudformation_console.yaml`](aws-twoway/aws/cloudformation_console.yaml) (32 resources: 2 DynamoDB tables, SNS topic, least-privilege IoT Policy, IoT Topic Rule, 2 Python 3.12 Lambdas, API Gateway REST API + API Key).
- **MQTT Topics (Least-Privilege X.509 mTLS Policy):**
  - `aaroh/v1/gateways/{gatewayId}/uplink` — ESP32 publishes consultations, encrypted envelopes, and ACKs (`QoS 1`).
  - `aaroh/v1/gateways/{gatewayId}/ack` — AWS publishes `aws_ack` after DynamoDB persistence.
  - `aaroh/v1/gateways/{gatewayId}/downlink` — Doctor responses & status updates pushed to ESP32 (`QoS 1`, persistent session + `GET /gateways/{id}/pending` recovery).
  - `aaroh/v1/doctors/inbox` — live inbox, alerts, and delivery receipt notifications.
- **Emergency Alerting:** `uplink_ingest.py` converts floats to `Decimal` safely, writes emergency alerts to **`aaroh_alerts`** (30-day TTL), and publishes to **Amazon SNS (`aaroh-emergency-alerts`)**.
- **Doctor Bridge:** `aws-twoway/doctor_bridge/doctor_iot_bridge.py` syncs AWS consultations/alerts into `aaroh_server.py` and dispatches Doctor replies back via AWS IoT Core.
- **ESP32 Relay Gateway Firmware:** `aws-twoway/gateway_esp32/aaroh_gateway_esp32_iot/` (supports `SIM_LORA_LOOPBACK=1` for bench testing without physical LoRa).

---

## How to Connect Both Servers & Run the System

### A. Connect Two Computers on the Same Wi-Fi (`Wi-Fi Demo Mode` — Zero Hardware Needed)
1. **On Computer A (Host Server + ANM):**
   - Double-click `software\start-aaroh-windows.bat`, **or** run:
     ```bash
     python3 software/server/aaroh_server.py
     ```
   - *(Windows fallback without Python:)*
     ```powershell
     powershell -ExecutionPolicy Bypass -File software\server\aaroh-server.ps1 -Port 8787 -BindHost "+"
     ```
     *(Run PowerShell as Administrator when using `-BindHost "+"` for LAN access.)*
   - Note the printed LAN IP, e.g. `http://192.168.1.42:8787/`. Allow **Private networks** if Windows Firewall prompts.
   - Open ANM: **`http://localhost:8787/anm/`**
2. **On Computer B (Doctor Station — same Wi-Fi):**
   - Open Doctor: **`http://<COMPUTER-A-IP>:8787/doctor/`**
   - *(Optional override: append `?server=http://<COMPUTER-A-IP>:8787` to the URL if saved localhost URL was cached.)*
3. **Switch Both Apps to `Wi-Fi Demo Mode`:**
   - **ANM:** `Settings → Connection mode → Wi-Fi Demo Mode`
   - **Doctor:** `Communication → Connection mode → Wi-Fi Demo Mode`
   - Click **Save & check** if editing the server URL. Both headers update live via **SSE** (`2 s` polling fallback).
4. **Verify:** Click **Load sample demo records** (`P-2001`, `P-2002`), submit a case on ANM, reply on Doctor, and confirm delivery ACK updates on both screens.

### B. Connect LoRa Relay Receiver ↔ Local Server (`Hybrid Mode`)
```bash
pip install pyserial
python software/gateway/lora_gateway_bridge.py --port COM5 --server http://localhost:8787
```
*(On Linux/Raspberry Pi, replace `COM5` with `/dev/ttyUSB0` or `/dev/ttyACM0`.)*

### C. Connect Local Server ↔ AWS REST Sync (`software/server/aws/`)
1. **Deploy the AWS stack:**
   ```bash
   cd software/server/aws
   sam build
   sam deploy --guided
   ```
2. **Export the returned endpoint & API key, then start the local server:**
   - **PowerShell (Windows):**
     ```powershell
     $env:AAROH_AWS_ENDPOINT = "https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod/sync"
     $env:AAROH_AWS_API_KEY  = "<your-api-key>"
     py -3.12 software\server\aaroh_server.py
     ```
   - **Bash (Linux / macOS):**
     ```bash
     export AAROH_AWS_ENDPOINT="https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod/sync"
     export AAROH_AWS_API_KEY="<your-api-key>"
     python3 software/server/aaroh_server.py
     ```
3. Switch both UIs to **`Hybrid Mode`**. The status chip turns to **`AWS sync configured`**, and records sync automatically every `30 s` via `lora_gateway_bridge.py` or manually via **`Sync pending to AWS`**.

### D. Connect Two-Way AWS IoT Core Server ↔ Local Doctor Server (`aws-twoway/`)
1. **Deploy `aws-twoway/aws/cloudformation_console.yaml`** in AWS CloudShell (full copy-paste commands in [`aws-twoway/README.md`](aws-twoway/README.md)) and retrieve `ApiBaseUrl`, `ApiKey`, IoT Endpoint, and Thing `aaroh-gw-01` certificates (`secrets.h`).
2. **Start the local Doctor backend** (Terminal 1):
   ```powershell
   py -3.12 software\server\aaroh_server.py
   ```
3. **Start the Two-Way AWS ↔ Doctor Bridge** (Terminal 2):
   ```powershell
   $env:AAROH_AWS_API_BASE = "https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod"
   $env:AAROH_AWS_API_KEY  = "<your-api-key>"
   py -3.12 aws-twoway\doctor_bridge\doctor_iot_bridge.py --local-server http://localhost:8787
   ```
4. **Flash the ESP32 Relay Gateway** (`gateway_esp32_lora` for live LoRa, or `gateway_esp32_sim_no_lora` with `SIM_LORA_LOOPBACK=1` for bench testing).
5. **Open Doctor UI:** `http://localhost:8787/doctor/` — incoming AWS cases and alerts sync into the local server live via SSE, and Doctor responses automatically dispatch down through AWS IoT Core → ESP32 → LoRa → ANM.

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
│   └── images/               # Prototype photos, KiCad v3 PCB views, schematic_a4.pdf, screenshots/
├── firmware/                 # SX1278 LoRa sketches (RP2040 v3, ESP8266, ESP32)
├── hardware/                 # Canonical KiCad v3 PCB, A4 schematic, footprints, 3D models, Gerbers
├── software/                 # Unified AAROH dual-mode platform (ANM, Doctor, Launcher, Server, REST AWS)
├── .gitignore
├── LICENSE                   # MIT (+ third-party attributions)
└── README.md
```

---

## Verification Status & Technical Notes

- **AWS Two-Way Lambdas (`aws-twoway/tests/test_lambdas_local.py`):** **`10/10` unit tests passed** offline (demo rejection, `float → Decimal` conversion, emergency `aaroh_alerts` DB + SNS trigger, idempotent dedup, encrypted envelope pass-through, QoS 1 downlink publish, reconnect pending queue, `gateway_downlink_ack`, `anm_response_ack`, `GET /alerts`).
- **CloudFormation & Policy Validation:** `cloudformation_console.yaml` (`32` resources) and `gateway_policy_example.json` validated cleanly with `PyYAML` / `json`.
- **UI Runtime & Screenshots:** `software/launcher`, `software/anm`, and `software/doctor` rendered against live `aaroh_server.py` in headless Chrome with **`0` JS errors**.
- **Firmware:** `firmware/anm_esp32_lora` compiled cleanly via PlatformIO (`espressif32 @ 8.0.0`, `RadioLib @ 7.8.1`). `doctor_rp2040_lora`, `anm_esp8266_lora`, and `gateway_esp32` are source/API-verified.
- **Technical Notes:**
  1. `software/server/aws/cloud_sync_lambda.py` passes raw dicts to DynamoDB without `Decimal` conversion — prefer `aws-twoway/aws/lambdas/` for numeric float safety.
  2. `software/gateway/lora_gateway_bridge.py` uses `"type": "doctor_response"`, whereas the standalone `firmware/` LoRa sketches relay `"type": "response"` / `"secure_payload"` lines transparently.
  3. `software/anm` & `software/doctor` send JSON over USB/LAN HTTP; AWS traffic uses HTTPS / mTLS X.509 and DynamoDB server-side encryption (SSE).

---

## License & Attributions

Released under the [MIT License](LICENSE). Third-party libraries retain their own licenses (`RadioLib` MIT; `arduino-pico`, ESP8266, and ESP32 Arduino cores LGPL-2.1).

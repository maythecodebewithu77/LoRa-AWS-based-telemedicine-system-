# AAROH (SetuCare Hardware) — Hybrid LoRa + AWS Telemedicine System

**Connecting Care, Beyond Distance.**  
Combines the **SetuCare 433 MHz LoRa (`SX1278`) hardware stack & custom 4-layer RP2040 dongle PCB (`v3`)** with the **AAROH unified dual-mode software platform** (`Hybrid Mode: LoRa + AWS` and `Wi-Fi Demo Mode`).

> **Strict AWS Scope & Honest Deployment Status:**  
> - **ANM Field Nodes stay 100% offline over LoRa** — zero AWS credentials or internet required at the rural sub-centre.  
> - **The AWS integration system IS implemented and ready** in both the **Doctor Station** and **ANM** backends/interfaces (`Hybrid Mode` status chips, `/api/sync/queue`, `/api/sync/trigger`, `software/server/aws/`, and the upgraded two-way `aws-twoway/` IoT Core + Alerts SNS stack).  
> - **Live AWS deployment status:** Code, CloudFormation/SAM templates, Lambda zips, and local unit tests (`10/10` passed) are ready to deploy; **live cloud deployment is pending AWS account activation** in `ap-south-1` (Mumbai).

---

## Table of Contents
1. [System Architecture](#system-architecture)
2. [Hardware Stack — SetuCare Prototypes & Custom PCB (Rev v3)](#hardware-stack--setucare-prototypes--custom-pcb-rev-v3)
3. [Software Interfaces & Screenshots (`ANM` & `Doctor Station`)](#software-interfaces--screenshots)
4. [AWS Integration Architecture (Ready in Backend & Doctor Interface)](#aws-integration-architecture-ready-in-backend--doctor-interface)
5. [Quick Start — Running Locally (Wi-Fi Demo & Hybrid Modes)](#quick-start--running-locally)
6. [Bill of Materials & Pinouts](#bill-of-materials--pinouts)
7. [Firmware Flashing & RF Settings](#firmware-flashing--rf-settings)
8. [Repository Structure](#repository-structure)
9. [Verification Status & Security Notes](#verification-status--security-notes)
10. [License & Attributions](#license--attributions)

---

## System Architecture

```text
┌────────────────────────────────────────────────────────────────────────────┐
│  RURAL SUB-CENTRE (OFFLINE — ZERO AWS, ZERO INTERNET)                      │
│  [ANM Interface: software/anm/index.html]                                  │
│         │  USB Serial (115200 8N1, JSON)                                   │
│         ▼                                                                  │
│  [ANM LoRa Node: ESP8266 NodeMCU / ESP32 + SX1278 Ra-01/Ra-02]             │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ 433.0 MHz LoRa RF (SF10 · BW 125 kHz · SW 0x42)
                                ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  RELIABLE 4G / WI-FI RELAY POINT                                           │
│  [Relay Receiver: RP2040-LoRa v3 Dongle / ESP32 + SX1278]                  │
│         │  gateway/lora_gateway_bridge.py   OR   aws-twoway/gateway_esp32  │
│         ▼                                                                  │
│  [AWS Cloud (ap-south-1) — Implemented & Ready to Deploy]                  │
│   • Rest Sync Stack (software/server/aws/):                                │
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
│   • Hybrid Mode (LoRa + AWS Sync Ready)   • Wi-Fi Demo Mode (LAN only)     │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Hardware Stack — SetuCare Prototypes & Custom PCB (Rev v3)

### Working Bench Prototypes
| Doctor Station (`Raspberry Pi Pico` + `Ra-02` + 433 MHz Antenna) | ANM Field Node (`ESP8266 NodeMCU` + `Ra-02` + 433 MHz Antenna) |
| :---: | :---: |
| ![Doctor RP2040 Pico + Ra-02 Prototype](docs/images/prototype_doctor_pico_ra02.jpg) | ![ANM ESP8266 NodeMCU + Ra-02 Prototype](docs/images/prototype_anm_esp8266_ra02.jpg) |

### Custom 4-Layer PCB — SetuCare RP2040-LoRa Dongle (`v3`, 28 × 58 mm)
Direct-plug **male USB-C** (`Molex 105444-0001`), **RP2040** MCU, **16 MB QSPI Flash**, **AP2112K-3.3** LDO, **USBLC6-2SC6** ESD protection, ferrite-isolated `+3V3_RF`, **Ai-Thinker Ra-01 (`SX1278`, 433 MHz)**, and **50 Ω edge-mount SMA** connector (`Amphenol 132289`).

| PCB Layout (`v3` Routed) | 3D View — Top (`RP2040`, USB-C, SMA) | 3D View — Bottom (`Ra-01/02`, Flash, LDO) |
| :---: | :---: | :---: |
| ![PCB v3 Layout](docs/images/dongle_v3_pcb_layout.png) | ![PCB v3 3D Top](docs/images/dongle_v3_3d_top.png) | ![PCB v3 3D Bottom](docs/images/dongle_v3_3d_bottom.png) |

- **Schematic (`A4` Landscape):** [View PDF](docs/images/schematic_a4.pdf) · [Vector SVG](hardware/exports/schematic_a4.svg)
- **KiCad Files:** [PCB (`v3`)](hardware/setucare_rp2040_dongle_routed_v3.kicad_pcb) · [Schematic (`A4`)](hardware/setucare_rp2040_dongle_a4.kicad_sch) · [Gerbers](hardware/exports/gerbers/) · [3D STEP](hardware/exports/setucare_rp2040_dongle_routed_v3.step)
- **3D Model Note:** `hardware/3dmodels/lora-ra-02-ai-thinker.STEP` is visually scaled to fit the bare `Ai-Thinker Ra-01` (`16 × 17 mm`, `2.0 mm` pitch) footprint.

> **RF & Power Safety:** Always attach a tuned **433 MHz 50 Ω antenna** before powering on or transmitting. Power `Ra-01`/`Ra-02` strictly at **3.3 V** (≥ 300 mA peak). Leave π-match shunts `C15` and `C21` **DNP** and populate `R8 = 0 Ω`.

---

## Software Interfaces & Screenshots

### Unified Launcher (`software/launcher/index.html`)
Shows live server health, Hybrid vs. Wi-Fi Demo record counts, AWS sync configuration status (`AWS sync not configured` until `AAROH_AWS_ENDPOINT` is exported), and LAN URLs for opening ANM & Doctor on separate devices.

![AAROH Unified Launcher](docs/images/screenshots/ky_01_launcher.png)

### ANM Interface (`software/anm/index.html`)
- **Daily Summary Dashboard:** Total consultations, Emergency/Priority counts, Pending transmissions, live connection pills, recent consultations table, and assigned PHC destination card.
- **Navigation:** `Dashboard`, `Patient Registration`, `New Consultation`, `Patient Records`, `Messages` (with unread badge), `Sync Queue`, `PHC Directory`, and `Settings`.
- **Mode Isolation & AWS Controls (`Settings`):** Explicit toggle between **`Hybrid Mode` (ESP32 + SX1278 LoRa + AWS cloud sync with offline pending queue)** and **`Wi-Fi Demo Mode`** (strictly isolated storage so demo data never uploads to AWS).

| ANM Dashboard (Synced Cases) | ANM New Consultation Wizard | ANM Settings — Hybrid (LoRa + AWS) & Wi-Fi Modes |
| :---: | :---: | :---: |
| ![ANM Dashboard](docs/images/screenshots/ky_02_anm_home.png) | ![ANM Consultation Wizard](docs/images/screenshots/ky_09_anm_wizard.png) | ![ANM Settings & Mode Switch](docs/images/screenshots/ky_03_anm_settings_aws.png) |

### Doctor Station (`software/doctor/index.html`)
- **Triage Overview (`Dashboard`):** Live KPI cards (`Waiting for review`, `Emergency`, `Priority`, `Routine`) and incoming consultation queue updated in real time via Server-Sent Events (SSE) with 2-second polling fallback.
- **Clinical Workflow Queues:** `Incoming`, `In Review`, `Responded`, `Completed`, `Communication`, and `Settings`.
- **Consultation Detail & Response Panel:** Displays patient demographics, vital signs cards, reported symptoms, ANM priority rationale, and side-by-side Doctor Response editor (`Assessment`, `Recommendations`, `Follow-up instructions`, `Doctor notes`, optional priority tag, `Send response`, `Save draft`, `Mark completed`).
- **Communication & AWS Readiness (`Communication`):** Exposes **Hybrid Mode (ESP32 + LoRa + AWS cloud sync)** vs. **Wi-Fi Demo Mode**, gateway link status breakdown, pending retries counter, and server health verification.

| Doctor Station Dashboard | Consultation Detail & Response Panel | Doctor Communication — Hybrid (AWS) & Gateway Link |
| :---: | :---: | :---: |
| ![Doctor Dashboard](docs/images/screenshots/ky_06_doctor_seeded_queue.png) | ![Doctor Consultation Detail](docs/images/screenshots/ky_07_doctor_detail.png) | ![Doctor Communication & AWS Mode](docs/images/screenshots/ky_05_doctor_comm_aws.png) |

*(Note: Screenshots `ky_02`–`ky_09` were captured against `software/server/aaroh_server.py` running locally with seeded demo records `P-2001` & `P-2002` in Wi-Fi Demo Mode; `Hybrid Mode` and `AWS sync` badges reflect the real implemented backend controls.)*

---

## AWS Integration Architecture (Ready in Backend & Doctor Interface)

This repository includes **two ready-to-deploy AWS backend options** (both keeping the ANM device 100% offline):

### 1. Integrated Hybrid Sync Stack (`software/server/aws/` + `aaroh_server.py`)
Already wired into both the **ANM** and **Doctor Station** interfaces:
- **Backend Endpoints (`software/server/aaroh_server.py` & `aaroh-server.ps1`):**
  - `GET /api/health` — reports `awsConfigured` (`true`/`false`), record counts, and LAN IPs.
  - `GET /api/sync/queue?mode=hybrid` — lists consultations awaiting cloud sync (`pending_cloud` / `sync_failed`).
  - `POST /api/sync/trigger` — reads `AAROH_AWS_ENDPOINT` and `AAROH_AWS_API_KEY`, POSTs Hybrid records over HTTPS with `X-API-Key`, and honestly reports when unconfigured.
- **AWS SAM Template (`software/server/aws/template.yaml` & `cloud_sync_lambda.py`):**
  - **API Gateway (`POST /sync`, API Key required)** → **Lambda (`python3.12`)** → **DynamoDB (`aaroh_consultations`, SSE enabled)**.
  - Explicitly rejects any record with `mode == "wifi_demo"` or `isDemo == true`.
- **Gateway Auto-Sync (`software/gateway/lora_gateway_bridge.py`):** Bridges USB serial ↔ `aaroh_server.py` and invokes `/api/sync/trigger` every `30 s`.

### 2. Upgraded Two-Way AWS IoT Core + Alerts Stack (`aws-twoway/`)
Complete standalone upgrade enabling **bi-directional Doctor ↔ AWS ↔ ESP32 ↔ LoRa communication** + emergency alerting:
- **One-file CloudFormation:** [`aws-twoway/aws/cloudformation_console.yaml`](aws-twoway/aws/cloudformation_console.yaml) (32 resources, zero `sam` CLI needed — ready for AWS CloudShell in `ap-south-1`).
- **Two-Way MQTT Topics (Least-Privilege X.509 Policy):**
  - `aaroh/v1/gateways/{gatewayId}/uplink` — ESP32 publishes consultations & ACKs (`QoS 1`).
  - `aaroh/v1/gateways/{gatewayId}/ack` — AWS publishes `aws_ack` after DynamoDB save.
  - `aaroh/v1/gateways/{gatewayId}/downlink` — Doctor responses & status updates pushed to ESP32 (`QoS 1`, persistent session + `GET /gateways/{id}/pending` recovery).
  - `aaroh/v1/doctors/inbox` — live inbox, alerts, and delivery receipt notifications.
- **Emergency Alerting:** `uplink_ingest.py` converts floats to `Decimal` safely, writes emergency alerts to **`aaroh_alerts`** DynamoDB table (30-day TTL), and publishes to **Amazon SNS (`aaroh-emergency-alerts`)**.
- **Zero-Frontend-Change Bridge:** `aws-twoway/doctor_bridge/doctor_iot_bridge.py` syncs live AWS consultations/alerts into `aaroh_server.py` and dispatches Doctor responses back through AWS IoT Core.
- **ESP32 Relay Firmware:** `aws-twoway/gateway_esp32/aaroh_gateway_esp32_iot/` (includes `SIM_LORA_LOOPBACK=1` mode for testing the full two-way AWS loop without working LoRa hardware).

---

## Quick Start — Running Locally

### 1. Start the Unified Backend
```bash
# Cross-platform (Python 3 stdlib only — zero pip packages required)
python3 software/server/aaroh_server.py
```
On Windows, double-click `software\start-aaroh-windows.bat` (auto-selects Python 3 or falls back to `aaroh-server.ps1`).

### 2. Open Interfaces
- **Launcher:** `http://localhost:8787/`
- **ANM Interface:** `http://localhost:8787/anm/`
- **Doctor Station:** `http://localhost:8787/doctor/`

### 3. Enable Live AWS Sync (Once AWS Account Is Active)
- **For `software/server/aws/` (REST sync):**
  ```bash
  cd software/server/aws
  sam build && sam deploy --guided
  export AAROH_AWS_ENDPOINT="https://<api-id>.execute-api.ap-south-1.amazonaws.com/Prod/sync"
  export AAROH_AWS_API_KEY="<your-api-key>"
  python3 software/server/aaroh_server.py
  ```
- **For `aws-twoway/` (Two-Way IoT Core + Alerts SNS):** See [`aws-twoway/README.md`](aws-twoway/README.md) for the 3-step CloudShell deploy commands using `cloudformation_console.yaml` + `aws/dist/*.zip`.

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
aaroh-hybrid-github/
├── aws-twoway/               # Upgraded two-way AWS IoT Core + Lambda + DynamoDB Alerts + SNS stack
│   ├── aws/                  # cloudformation_console.yaml, template.yaml, lambdas/, dist/*.zip, iot/
│   ├── doctor_bridge/        # Zero-frontend-change bridge connecting aaroh_server.py <-> AWS API
│   ├── gateway_esp32/        # ESP32 mTLS MQTT <-> SX1278 LoRa relay gateway firmware
│   └── tests/                # 10 offline unit tests (Decimal safety, alerts, ACKs, dedup)
├── docs/
│   ├── BOM.csv / BOM_per_refdes.csv / PINOUT.md
│   └── images/               # Prototype photos, KiCad v3 PCB/3D views, schematic_a4.pdf, screenshots/
├── firmware/                 # SetuCare SX1278 sketches (RP2040 v3, ESP8266, ESP32)
├── hardware/                 # Canonical KiCad v3 PCB, A4 schematic, footprints, 3D models, Gerbers
├── software/                 # Unified AAROH dual-mode platform (ANM, Doctor, Launcher, Server, REST AWS)
├── .gitignore
├── LICENSE                   # MIT (+ third-party attributions)
└── README.md
```

---

## Verification Status & Security Notes

- **AWS Two-Way Lambdas (`aws-twoway/tests/test_lambdas_local.py`):** **`10/10` unit tests passed** offline (demo rejection, `float → Decimal` conversion, emergency `aaroh_alerts` DB + SNS trigger, idempotent dedup, encrypted envelope pass-through, QoS 1 downlink publish, reconnect pending queue, `gateway_downlink_ack`, `anm_response_ack`, `GET /alerts`).
- **CloudFormation & Policy Validation:** `cloudformation_console.yaml` (`32` resources) and `gateway_policy_example.json` validated cleanly with `PyYAML` / `json`.
- **UI Screenshots & Runtime:** `software/launcher`, `software/anm`, and `software/doctor` rendered against live `aaroh_server.py` in headless Chrome with **`0` JS errors**.
- **Firmware:** `firmware/anm_esp32_lora` compiled cleanly via PlatformIO (`espressif32 @ 8.0.0`, `RadioLib @ 7.8.1`). `doctor_rp2040_lora`, `anm_esp8266_lora`, and `gateway_esp32` are source/API-verified (not yet compiled locally).
- **Known Integration Notes (Honest Disclosure):**
  1. `software/server/aws/cloud_sync_lambda.py` passes raw dicts to DynamoDB without `Decimal` conversion — use `aws-twoway/aws/lambdas/` for production float safety.
  2. `software/gateway/lora_gateway_bridge.py` emits `"type": "doctor_response"`, whereas `SetuCare` firmware uses `"type": "response"` / `"secure_payload"`.
  3. `software/anm` & `software/doctor` send plain JSON (no app-layer AES-256-GCM inside `software/`); HTTPS/mTLS + DynamoDB SSE protect data in transit/rest on AWS.

---

## License & Attributions

Released under the [MIT License](LICENSE). Third-party libraries retain their own licenses (`RadioLib` MIT; `arduino-pico`, ESP8266, and ESP32 Arduino cores LGPL-2.1).

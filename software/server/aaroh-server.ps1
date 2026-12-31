# ============================================================================
# AAROH Unified Local Backend Server (Zero-Install Windows PowerShell 5.1+)
# Implements the exact same API contract as server/aaroh_server.py so it runs
# on any Windows 10/11 PC with zero Python or Node.js installation required.
# ============================================================================
param(
  [int]$Port = 8787,
  [string]$BindHost = "localhost",
  [string]$AwsEndpoint = $env:AAROH_AWS_ENDPOINT,
  [string]$AwsApiKey = $env:AAROH_AWS_API_KEY
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $ScriptDir
$DataDir = Join-Path $ScriptDir "data"
if (-not (Test-Path $DataDir)) { New-Item -ItemType Directory -Force -Path $DataDir | Out-Null }

$HybridFile = Join-Path $DataDir "hybrid_store.json"
$DemoFile = Join-Path $DataDir "wifi_demo_store.json"

function Get-UtcNow { (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ") }
function Get-StorePath([string]$mode) { if ($mode -eq "wifi_demo") { return $DemoFile } return $HybridFile }
function Validate-Mode([string]$mode) { if ($mode -eq "wifi_demo") { return "wifi_demo" } return "hybrid" }

function Get-LanIps {
  try {
    return @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
      Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
      Select-Object -ExpandProperty IPAddress -Unique)
  } catch { return @() }
}

function Load-Store([string]$mode) {
  $p = Get-StorePath $mode
  if (-not (Test-Path $p)) {
    return @{ mode = $mode; consultations = @(); processedMessageIds = @() }
  }
  try {
    $raw = Get-Content -Raw -Encoding UTF8 $p | ConvertFrom-Json
    $list = @()
    if ($raw.consultations) { $list = @($raw.consultations) }
    $pids = @()
    if ($raw.processedMessageIds) { $pids = @($raw.processedMessageIds) }
    return @{ mode = $mode; consultations = $list; processedMessageIds = $pids }
  } catch {
    return @{ mode = $mode; consultations = @(); processedMessageIds = @() }
  }
}

function Save-Store([string]$mode, $store) {
  $p = Get-StorePath $mode
  $tmp = "$p.tmp"
  ($store | ConvertTo-Json -Depth 20) | Set-Content -Path $tmp -Encoding UTF8
  Move-Item -Path $tmp -Destination $p -Force
}

function Find-Record($store, [string]$cid) {
  foreach ($r in $store.consultations) {
    if ($r.consultationId -eq $cid) { return $r }
  }
  return $null
}

function Set-Prop($obj, [string]$name, $val) {
  if ($obj -is [hashtable]) {
    $obj[$name] = $val
  } else {
    $existing = $obj.PSObject.Properties[$name]
    if ($existing) { $existing.Value = $val }
    else { $obj | Add-Member -NotePropertyName $name -NotePropertyValue $val -Force }
  }
}

function Get-Prop($obj, [string]$name) {
  if ($null -eq $obj) { return $null }
  if ($obj -is [hashtable]) { if ($obj.ContainsKey($name)) { return $obj[$name] } return $null }
  $p = $obj.PSObject.Properties[$name]
  if ($p) { return $p.Value }
  return $null
}

function Send-Json($res, [int]$code, $obj) {
  $json = $obj | ConvertTo-Json -Depth 20 -Compress
  $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
  $res.StatusCode = $code
  $res.ContentType = "application/json; charset=utf-8"
  $res.Headers.Add("Cache-Control", "no-store")
  $res.Headers.Add("Access-Control-Allow-Origin", "*")
  $res.Headers.Add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
  $res.Headers.Add("Access-Control-Allow-Headers", "Accept, Cache-Control, Content-Type, X-API-Key")
  $res.ContentLength64 = $bytes.Length
  $res.OutputStream.Write($bytes, 0, $bytes.Length)
  $res.OutputStream.Close()
}

function Get-MimeType([string]$ext) {
  switch ($ext.ToLower()) {
    ".html" { return "text/html; charset=utf-8" }
    ".js"   { return "application/javascript; charset=utf-8" }
    ".css"  { return "text/css; charset=utf-8" }
    ".json" { return "application/json; charset=utf-8" }
    ".svg"  { return "image/svg+xml" }
    ".png"  { return "image/png" }
    default { return "application/octet-stream" }
  }
}

function Get-DemoSeedRecords {
  $now = Get-UtcNow
  return @(
    @{
      schemaVersion = 1; consultationId = "P-2001"; mode = "wifi_demo"; isDemo = $true
      messageId = "seed-2001"; timestamp = $now; updatedAt = $now
      patient = @{ name = "Kavitha R."; age = 49; sex = "Female"; weight = 60 }
      observations = @{
        vitals = @{ temp = "38.7"; bpSys = "146"; bpDia = "92"; hr = "98"; spo2 = "93"; resp = "24" }
        symptoms = @("Fever", "Cough", "Difficulty breathing")
        symptomSeverity = @{ "Difficulty breathing" = "Moderate"; "Fever" = "Moderate" }
        otherSymptom = ""; history = @("Diabetes"); historySource = @{ "Diabetes" = "anm" }; otherHistory = ""
        notes = "Patient reports worsening cough over 2 days."
        priority = "emergency"; priorityReasons = @("Oxygen level is lower than normal", "Difficulty breathing reported", "High fever")
        overridden = $false; overrideReason = ""; uhi = $null
      }
      deliveryStatus = "delivered"; reviewStatus = "waiting"; doctorResponse = $null; syncStatus = "local_only"
      acks = @{ serverAckAt = $now; doctorReceivedAt = $null; anmResponseAckAt = $null }
      processedMessageIds = @("seed-2001")
    },
    @{
      schemaVersion = 1; consultationId = "P-2002"; mode = "wifi_demo"; isDemo = $true
      messageId = "seed-2002"; timestamp = $now; updatedAt = $now
      patient = @{ name = "Murugan S."; age = 31; sex = "Male"; weight = 68 }
      observations = @{
        vitals = @{ temp = "37.8"; bpSys = "122"; bpDia = "78"; hr = "84"; spo2 = "98"; resp = "18" }
        symptoms = @("Headache", "Body pain")
        symptomSeverity = @{ "Headache" = "Mild" }
        otherSymptom = ""; history = @(); historySource = @{}; otherHistory = ""
        notes = "Mild viral symptoms, alert and hydrated."
        priority = "routine"; priorityReasons = @("No concerning readings or symptoms were identified.")
        overridden = $false; overrideReason = ""; uhi = $null
      }
      deliveryStatus = "delivered"; reviewStatus = "waiting"; doctorResponse = $null; syncStatus = "local_only"
      acks = @{ serverAckAt = $now; doctorReceivedAt = $null; anmResponseAckAt = $null }
      processedMessageIds = @("seed-2002")
    }
  )
}

$listener = New-Object System.Net.HttpListener
$prefix = "http://${BindHost}:${Port}/"
$listener.Prefixes.Add($prefix)
$listener.Start()

$lanIps = Get-LanIps
Write-Host "================================================================"
Write-Host "  AAROH Unified Local Backend Server (PowerShell)"
Write-Host "================================================================"
Write-Host "  Listening:   $prefix"
foreach ($ip in $lanIps) {
  Write-Host "  Wi-Fi LAN:   http://${ip}:${Port}/  (ANM: /anm/  Doctor: /doctor/)"
}
Write-Host "  AWS Sync:    $(if($AwsEndpoint){"Configured"}else{"Not configured (queued locally)"})"
Write-Host "  Ready. Press Ctrl+C to stop."
Write-Host "================================================================"

try {
  while ($listener.IsListening) {
    $ctx = $listener.GetContext()
    $req = $ctx.Request
    $res = $ctx.Response
    try {
      $path = $req.Url.AbsolutePath
      $method = $req.HttpMethod

      if ($method -eq "OPTIONS") {
        $res.StatusCode = 204
        $res.Headers.Add("Access-Control-Allow-Origin", "*")
        $res.Headers.Add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        $res.Headers.Add("Access-Control-Allow-Headers", "Accept, Cache-Control, Content-Type, X-API-Key")
        $res.OutputStream.Close()
        continue
      }

      if ($method -eq "GET" -and $path -eq "/api/events") {
        # Return 204 so browser EventSource cleanly stops reconnecting and polling takes over
        $res.StatusCode = 204
        $res.Headers.Add("Access-Control-Allow-Origin", "*")
        $res.OutputStream.Close()
        continue
      }

      if ($method -eq "GET" -and $path -eq "/api/health") {
        $hs = Load-Store "hybrid"
        $ds = Load-Store "wifi_demo"
        $pc = @($hs.consultations | Where-Object { $_.syncStatus -eq "pending_cloud" -or $_.syncStatus -eq "sync_failed" }).Count
        Send-Json $res 200 @{
          ok = $true
          serverTime = Get-UtcNow
          port = $Port
          lanAddresses = $lanIps
          awsConfigured = [bool]$AwsEndpoint
          counts = @{ hybrid = $hs.consultations.Count; wifi_demo = $ds.consultations.Count; pendingCloud = $pc }
        }
        continue
      }

      if ($method -eq "GET" -and $path -eq "/api/consultations") {
        $mode = Validate-Mode $req.QueryString["mode"]
        $store = Load-Store $mode
        Send-Json $res 200 @{ ok = $true; mode = $mode; consultations = @($store.consultations); serverTime = Get-UtcNow }
        continue
      }

      if ($method -eq "GET" -and $path -eq "/api/sync/queue") {
        $hs = Load-Store "hybrid"
        $pend = @($hs.consultations | Where-Object { $_.syncStatus -eq "pending_cloud" -or $_.syncStatus -eq "sync_failed" })
        Send-Json $res 200 @{ ok = $true; mode = "hybrid"; pending = $pend; awsConfigured = [bool]$AwsEndpoint }
        continue
      }

      if ($method -eq "POST") {
        $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
        $rawBody = $reader.ReadToEnd()
        $reader.Close()
        $body = if ([string]::IsNullOrWhiteSpace($rawBody)) { @{} } else { $rawBody | ConvertFrom-Json }

        if ($path -eq "/api/consultations") {
          $mode = Validate-Mode (Get-Prop $body "mode")
          $cid = [string](Get-Prop $body "consultationId")
          if (-not $cid) { $cid = [string](Get-Prop $body "id") }
          $mid = [string](Get-Prop $body "messageId")
          if (-not $cid) { Send-Json $res 400 @{ ok = $false; error = "consultationId is required" }; continue }

          $store = Load-Store $mode
          $existing = Find-Record $store $cid
          if ($existing -or ($mid -and $store.processedMessageIds -contains $mid)) {
            Send-Json $res 200 @{
              ok = $true; ackType = "server_ack"; duplicate = $true; messageId = $mid
              consultationId = $cid; mode = $mode; deliveryStatus = "delivered"; ackedAt = Get-UtcNow; record = $existing
            }
            continue
          }

          $now = Get-UtcNow
          $recMsgId = if ($mid) { $mid } else { "c-$cid" }
          $rec = @{
            schemaVersion = 1
            consultationId = $cid
            mode = $mode
            isDemo = ($mode -eq "wifi_demo")
            messageId = $recMsgId
            timestamp = if (Get-Prop $body "timestamp") { Get-Prop $body "timestamp" } else { $now }
            updatedAt = $now
            patient = Get-Prop $body "patient"
            observations = Get-Prop $body "observations"
            deliveryStatus = "delivered"
            reviewStatus = if (Get-Prop $body "reviewStatus") { Get-Prop $body "reviewStatus" } else { "waiting" }
            doctorResponse = Get-Prop $body "doctorResponse"
            syncStatus = if ($mode -eq "wifi_demo") { "local_only" } else { "pending_cloud" }
            acks = @{ serverAckAt = $now; doctorReceivedAt = $null; anmResponseAckAt = $null }
            processedMessageIds = @($recMsgId)
          }
          $store.consultations = @($rec) + @($store.consultations)
          $store.processedMessageIds = @($store.processedMessageIds) + @($recMsgId)
          Save-Store $mode $store

          Send-Json $res 201 @{
            ok = $true; ackType = "server_ack"; duplicate = $false; messageId = $recMsgId
            consultationId = $cid; mode = $mode; deliveryStatus = "delivered"; ackedAt = $now; record = $rec
          }
          continue
        }

        if ($path -match "^/api/consultations/([^/]+)/response$") {
          $cid = [System.Uri]::UnescapeDataString($matches[1])
          $mode = Validate-Mode (Get-Prop $body "mode")
          $mid = [string](Get-Prop $body "messageId")
          $store = Load-Store $mode
          $rec = Find-Record $store $cid
          if (-not $rec) { Send-Json $res 404 @{ ok = $false; error = "Consultation $cid not found" }; continue }
          if ($mid -and $store.processedMessageIds -contains $mid) {
            Send-Json $res 200 @{ ok = $true; ackType = "server_ack"; duplicate = $true; messageId = $mid; consultationId = $cid; ackedAt = Get-UtcNow; record = $rec }
            continue
          }
          $now = Get-UtcNow
          $docObj = Get-Prop $body "doctor"
          if (-not $docObj) { $docObj = @{ name = "Doctor" } }
          $dr = @{
            messageId = $mid
            doctor = $docObj
            assessment = [string](Get-Prop $body "assessment")
            recommendations = @(Get-Prop $body "recommendations" | Where-Object { $null -ne $_ })
            prescriptions = @(Get-Prop $body "prescriptions" | Where-Object { $null -ne $_ })
            followUp = [string](Get-Prop $body "followUp")
            notes = [string](Get-Prop $body "notes")
            priority = [string](Get-Prop $body "priority")
            sentAt = if (Get-Prop $body "timestamp") { Get-Prop $body "timestamp" } else { $now }
            deliveredAt = $now
            ackedByAnmAt = $null
          }
          Set-Prop $rec "doctorResponse" $dr
          if ((Get-Prop $rec "reviewStatus") -ne "completed") { Set-Prop $rec "reviewStatus" "responded" }
          Set-Prop $rec "updatedAt" $now
          if ($mode -eq "hybrid") { Set-Prop $rec "syncStatus" "pending_cloud" }
          if ($mid) { $store.processedMessageIds = @($store.processedMessageIds) + @($mid) }
          Save-Store $mode $store
          Send-Json $res 200 @{ ok = $true; ackType = "server_ack"; duplicate = $false; messageId = $mid; consultationId = $cid; ackedAt = $now; record = $rec }
          continue
        }

        if ($path -match "^/api/consultations/([^/]+)/status$") {
          $cid = [System.Uri]::UnescapeDataString($matches[1])
          $mode = Validate-Mode (Get-Prop $body "mode")
          $newStatus = [string](Get-Prop $body "reviewStatus")
          $mid = [string](Get-Prop $body "messageId")
          if (@("waiting","reviewing","responded","completed") -notcontains $newStatus) {
            Send-Json $res 400 @{ ok = $false; error = "Invalid reviewStatus" }; continue
          }
          $store = Load-Store $mode
          $rec = Find-Record $store $cid
          if (-not $rec) { Send-Json $res 404 @{ ok = $false; error = "Consultation not found" }; continue }
          if (-not ($mid -and $store.processedMessageIds -contains $mid)) {
            Set-Prop $rec "reviewStatus" $newStatus
            Set-Prop $rec "updatedAt" (Get-UtcNow)
            if ($mode -eq "hybrid") { Set-Prop $rec "syncStatus" "pending_cloud" }
            if ($mid) { $store.processedMessageIds = @($store.processedMessageIds) + @($mid) }
            Save-Store $mode $store
          }
          Send-Json $res 200 @{ ok = $true; ackType = "server_ack"; consultationId = $cid; reviewStatus = $newStatus; ackedAt = Get-UtcNow }
          continue
        }

        if ($path -match "^/api/consultations/([^/]+)/ack$") {
          $cid = [System.Uri]::UnescapeDataString($matches[1])
          $mode = Validate-Mode (Get-Prop $body "mode")
          $ackKind = [string](Get-Prop $body "ackKind")
          $store = Load-Store $mode
          $rec = Find-Record $store $cid
          if (-not $rec) { Send-Json $res 404 @{ ok = $false; error = "Consultation not found" }; continue }
          $now = Get-UtcNow
          $acks = Get-Prop $rec "acks"
          if (-not $acks) { $acks = @{ serverAckAt = $null; doctorReceivedAt = $null; anmResponseAckAt = $null }; Set-Prop $rec "acks" $acks }
          if ($ackKind -eq "doctor_received") { Set-Prop $acks "doctorReceivedAt" $now }
          elseif ($ackKind -eq "anm_response_received") {
            Set-Prop $acks "anmResponseAckAt" $now
            $dr = Get-Prop $rec "doctorResponse"
            if ($dr) { Set-Prop $dr "ackedByAnmAt" $now }
          }
          Set-Prop $rec "updatedAt" $now
          Save-Store $mode $store
          Send-Json $res 200 @{ ok = $true; ackType = "receipt_ack"; consultationId = $cid; ackKind = $ackKind; ackedAt = $now }
          continue
        }

        if ($path -eq "/api/sync/trigger") {
          $hs = Load-Store "hybrid"
          if (-not $AwsEndpoint) {
            $pc = @($hs.consultations | Where-Object { $_.syncStatus -eq "pending_cloud" -or $_.syncStatus -eq "sync_failed" }).Count
            Send-Json $res 200 @{
              ok = $false; awsConfigured = $false; synced = 0; pending = $pc
              message = "AAROH_AWS_ENDPOINT is not configured. Pending hybrid records remain safely queued locally."
            }
            continue
          }
          $synced = 0; $failed = 0
          foreach ($rec in $hs.consultations) {
            if ($rec.syncStatus -ne "pending_cloud" -and $rec.syncStatus -ne "sync_failed") { continue }
            try {
              $hdrs = @{ "Content-Type" = "application/json" }
              if ($AwsApiKey) { $hdrs["X-API-Key"] = $AwsApiKey }
              $awsRes = Invoke-WebRequest -Uri $AwsEndpoint -Method POST -Headers $hdrs -Body ($rec | ConvertTo-Json -Depth 20) -TimeoutSec 6 -UseBasicParsing
              if ($awsRes.StatusCode -ge 200 -and $awsRes.StatusCode -lt 300) {
                Set-Prop $rec "syncStatus" "synced"
                Set-Prop $rec "syncedAt" (Get-UtcNow)
                $synced++
              } else { Set-Prop $rec "syncStatus" "sync_failed"; $failed++ }
            } catch { Set-Prop $rec "syncStatus" "sync_failed"; $failed++ }
          }
          Save-Store "hybrid" $hs
          Send-Json $res 200 @{ ok = ($failed -eq 0); awsConfigured = $true; synced = $synced; failed = $failed }
          continue
        }

        if ($path -eq "/api/demo/seed") {
          $ds = Load-Store "wifi_demo"
          $added = 0
          foreach ($sr in (Get-DemoSeedRecords)) {
            if (-not (Find-Record $ds $sr.consultationId)) {
              $ds.consultations = @($ds.consultations) + @($sr)
              $ds.processedMessageIds = @($ds.processedMessageIds) + @($sr.messageId)
              $added++
            }
          }
          Save-Store "wifi_demo" $ds
          Send-Json $res 200 @{ ok = $true; mode = "wifi_demo"; added = $added; total = $ds.consultations.Count }
          continue
        }

        if ($path -eq "/api/demo/reset") {
          Save-Store "wifi_demo" @{ mode = "wifi_demo"; consultations = @(); processedMessageIds = @() }
          Send-Json $res 200 @{ ok = $true; mode = "wifi_demo"; cleared = $true }
          continue
        }

        Send-Json $res 404 @{ ok = $false; error = "Unknown API endpoint" }
        continue
      }

      # Static file serving
      $rel = $path.TrimStart("/")
      if ($rel -eq "") { $target = Join-Path $RootDir "launcher\index.html" }
      elseif ($rel -eq "anm" -or $rel -eq "anm/") { $target = Join-Path $RootDir "anm\index.html" }
      elseif ($rel -eq "doctor" -or $rel -eq "doctor/") { $target = Join-Path $RootDir "doctor\index.html" }
      else { $target = Join-Path $RootDir ($rel -replace "/", "\") }

      if (-not (Test-Path $target -PathType Leaf)) {
        Send-Json $res 404 @{ ok = $false; error = "Not found" }
        continue
      }
      $bytes = [System.IO.File]::ReadAllBytes($target)
      $ext = [System.IO.Path]::GetExtension($target)
      $res.StatusCode = 200
      $res.ContentType = Get-MimeType $ext
      $res.Headers.Add("Cache-Control", "no-store")
      $res.Headers.Add("Access-Control-Allow-Origin", "*")
      $res.ContentLength64 = $bytes.Length
      $res.OutputStream.Write($bytes, 0, $bytes.Length)
      $res.OutputStream.Close()
    } catch {
      try { Send-Json $res 500 @{ ok = $false; error = $_.Exception.Message } } catch {}
    }
  }
} finally {
  $listener.Stop()
  $listener.Close()
}

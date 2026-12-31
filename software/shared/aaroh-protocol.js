/* ============================================================================
   AAROH Shared Protocol, Data Model & Reliable Transport Layer
   Used by both the ANM Interface (/anm/) and Doctor Station (/doctor/).
   - Preserves strict separation between Hybrid Mode and Wi-Fi Demo Mode.
   - Zero external dependencies. Works with server/aaroh_server.py and
     server/aaroh-server.ps1.
   ============================================================================ */
(function(global){
  "use strict";

  var SCHEMA_VERSION = 1;
  var MODES = { HYBRID:"hybrid", WIFI_DEMO:"wifi_demo" };
  var MODE_KEY = "aaroh_connection_mode_v1";
  var SERVER_URL_KEY = "aaroh_server_url_v1";

  function uuid(){
    if(typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"){
      return crypto.randomUUID();
    }
    return "msg-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }
  function createMessageId(prefix){
    return (prefix || "msg") + "-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 8);
  }
  function nowIso(){ return new Date().toISOString(); }

  /* ---------- Mode & Server URL Persistence (explicit user choice only) ---------- */
  function getStoredMode(){
    try {
      var m = localStorage.getItem(MODE_KEY);
      if(m === MODES.HYBRID || m === MODES.WIFI_DEMO) return m;
    } catch(e){}
    return MODES.HYBRID;
  }
  function setStoredMode(mode){
    if(mode !== MODES.HYBRID && mode !== MODES.WIFI_DEMO) return getStoredMode();
    try { localStorage.setItem(MODE_KEY, mode); } catch(e){}
    return mode;
  }
  function defaultServerUrl(){
    try {
      if(global.location && /^https?:/.test(global.location.protocol)){
        return global.location.origin;
      }
    } catch(e){}
    return "http://localhost:8787";
  }
  function isLocalHostUrl(u){
    return /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/i.test(String(u || "").trim());
  }
  function getQueryServerUrl(){
    try {
      if(!global.location || !global.location.search) return "";
      var params = new URLSearchParams(global.location.search);
      var s = (params.get("server") || "").trim().replace(/\/+$/, "");
      if(!s) return "";
      if(!/^https?:\/\//.test(s)) s = "http://" + s;
      return s;
    } catch(e){ return ""; }
  }
  function getServerUrl(){
    var qUrl = getQueryServerUrl();
    if(qUrl){
      try { localStorage.setItem(SERVER_URL_KEY, qUrl); } catch(e){}
      return qUrl;
    }
    var origin = defaultServerUrl();
    var onHttpLan = false;
    try {
      onHttpLan = !!(global.location && /^https?:/.test(global.location.protocol) && !isLocalHostUrl(origin));
    } catch(e){}
    try {
      var saved = localStorage.getItem(SERVER_URL_KEY);
      if(saved && /^https?:\/\//.test(saved)){
        saved = saved.replace(/\/+$/, "");
        // Prevent a second computer opened at http://<LAN-IP>:8787 from calling a stale localhost URL
        if(onHttpLan && isLocalHostUrl(saved)){
          localStorage.setItem(SERVER_URL_KEY, origin);
          return origin;
        }
        return saved;
      }
    } catch(e){}
    return origin;
  }
  function setServerUrl(url){
    var clean = String(url || "").trim().replace(/\/+$/, "");
    if(!clean) clean = defaultServerUrl();
    if(!/^https?:\/\//.test(clean)) clean = "http://" + clean;
    try { localStorage.setItem(SERVER_URL_KEY, clean); } catch(e){}
    return clean;
  }

  /* ---------- Shared Consultation Data Model (identical in both modes) ---------- */
  function normalizeConsultation(raw, mode){
    raw = raw || {};
    var id = raw.consultationId || raw.id || ("P-" + Math.floor(1000 + Math.random()*9000));
    var patient = raw.patient ? Object.assign({}, raw.patient) : {
      name: raw.name || "",
      age: raw.age !== undefined ? raw.age : "",
      sex: raw.sex || "",
      weight: raw.weight !== undefined ? raw.weight : ""
    };
    var obs = (raw.observations && typeof raw.observations === "object") ? raw.observations : {
      vitals: raw.vitals || {},
      symptoms: Array.isArray(raw.symptoms) ? raw.symptoms.slice() : [],
      symptomSeverity: raw.symptomSeverity || {},
      otherSymptom: raw.otherSymptom || "",
      history: Array.isArray(raw.history) ? raw.history.slice() : [],
      historySource: raw.historySource || {},
      otherHistory: raw.otherHistory || "",
      notes: typeof raw.observations === "string" ? raw.observations : (raw.notes || ""),
      priority: raw.priority || "routine",
      priorityReasons: Array.isArray(raw.priorityReasons) ? raw.priorityReasons.slice() : [],
      overridden: !!raw.overridden,
      overrideReason: raw.overrideReason || "",
      uhi: raw.uhi || (raw.uhiLinked ? { linked:true, abhaId: raw.abhaId || "" } : null)
    };
    var resolvedMode = (mode === MODES.WIFI_DEMO || raw.mode === MODES.WIFI_DEMO) ? MODES.WIFI_DEMO : MODES.HYBRID;
    return {
      schemaVersion: SCHEMA_VERSION,
      consultationId: String(id),
      mode: resolvedMode,
      isDemo: resolvedMode === MODES.WIFI_DEMO || !!raw.isDemo,
      messageId: raw.messageId || createMessageId("c"),
      timestamp: raw.timestamp || (raw.createdAt ? new Date(raw.createdAt).toISOString() : nowIso()),
      updatedAt: raw.updatedAt || nowIso(),
      patient: patient,
      observations: obs,
      deliveryStatus: raw.deliveryStatus || "pending",
      reviewStatus: raw.reviewStatus || raw.clinicalStatus || "waiting",
      doctorResponse: raw.doctorResponse || raw.response || null,
      syncStatus: raw.syncStatus || (resolvedMode === MODES.WIFI_DEMO ? "local_only" : "pending_cloud"),
      acks: raw.acks || {
        serverAckAt: null,
        doctorReceivedAt: null,
        anmResponseAckAt: null
      },
      processedMessageIds: Array.isArray(raw.processedMessageIds) ? raw.processedMessageIds.slice() : []
    };
  }

  /* ---------- HTTP fetch with timeout & real error reporting ---------- */
  function fetchWithTimeout(url, options, timeoutMs){
    var controller = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = setTimeout(function(){ if(controller) controller.abort(); }, timeoutMs || 4500);
    var opts = Object.assign({ cache:"no-store" }, options || {});
    if(controller) opts.signal = controller.signal;
    return fetch(url, opts).then(function(res){
      clearTimeout(timer);
      return res.text().then(function(txt){
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch(e){ data = null; }
        if(!res.ok){
          var errMsg = (data && data.error) ? data.error : ("HTTP " + res.status);
          var err = new Error(errMsg);
          err.status = res.status;
          err.payload = data;
          throw err;
        }
        return data;
      });
    }, function(err){
      clearTimeout(timer);
      if(err && err.name === "AbortError"){
        throw new Error("Request timed out");
      }
      throw err;
    });
  }

  /* ---------- Reliable Mode-Isolated Client ---------- */
  function createClient(config){
    var role = config.role || "anm"; // "anm" | "doctor"
    var queueKey = "aaroh_pending_queue_" + role + "_v1";
    var seenKey = "aaroh_seen_msgs_" + role + "_v1";
    var maxRetries = config.maxRetries || 3;
    var retryDelayMs = config.retryDelayMs || 1800;
    var timeoutMs = config.timeoutMs || 4500;
    var pollTimer = null;
    var eventSource = null;
    var flushing = false;
    var onlineListeners = [];
    var serverState = {
      reachable: false,
      checking: false,
      lastCheckAt: null,
      lastError: "",
      awsConfigured: false,
      awsStatus: "unknown",
      lanAddresses: [],
      counts: { hybrid:0, wifi_demo:0, pendingCloud:0 }
    };

    function loadJson(key, fallback){
      try { var r = localStorage.getItem(key); return r ? JSON.parse(r) : fallback; } catch(e){ return fallback; }
    }
    function saveJson(key, val){
      try { localStorage.setItem(key, JSON.stringify(val)); } catch(e){}
    }

    var queue = loadJson(queueKey, []);
    var seen = loadJson(seenKey, {});

    function markSeen(msgId){
      if(!msgId) return false;
      if(seen[msgId]) return true; // already seen (duplicate)
      seen[msgId] = Date.now();
      var keys = Object.keys(seen);
      if(keys.length > 500){
        keys.sort(function(a,b){ return seen[a] - seen[b]; });
        for(var i=0; i < keys.length - 400; i++) delete seen[keys[i]];
      }
      saveJson(seenKey, seen);
      return false;
    }

    function persistQueue(){ saveJson(queueKey, queue); }

    function enqueue(item){
      // Prevent duplicate pending operations for same messageId
      for(var i=0; i<queue.length; i++){
        if(queue[i].messageId === item.messageId) return queue[i];
      }
      var entry = {
        messageId: item.messageId || createMessageId("q"),
        mode: item.mode,
        kind: item.kind, // "consultation" | "response" | "status" | "ack"
        consultationId: item.consultationId,
        payload: item.payload,
        retries: 0,
        createdAt: nowIso(),
        lastError: ""
      };
      queue.push(entry);
      persistQueue();
      return entry;
    }

    function removeFromQueue(messageId){
      queue = queue.filter(function(q){ return q.messageId !== messageId; });
      persistQueue();
    }

    function getPending(mode){
      return mode ? queue.filter(function(q){ return q.mode === mode; }) : queue.slice();
    }

    function notifyStatus(){
      onlineListeners.forEach(function(fn){ try { fn(Object.assign({}, serverState)); } catch(e){} });
    }

    function apiBase(){ return getServerUrl(); }

    function checkHealth(){
      serverState.checking = true;
      return fetchWithTimeout(apiBase() + "/api/health", { method:"GET" }, 3000)
        .then(function(data){
          serverState.reachable = !!(data && data.ok);
          serverState.checking = false;
          serverState.lastCheckAt = nowIso();
          serverState.lastError = "";
          serverState.awsConfigured = !!(data && data.awsConfigured);
          serverState.awsStatus = (data && data.awsConfigured) ? "configured" : "not_configured";
          serverState.lanAddresses = (data && Array.isArray(data.lanAddresses)) ? data.lanAddresses : [];
          serverState.counts = (data && data.counts) ? data.counts : serverState.counts;
          notifyStatus();
          return data;
        })
        .catch(function(err){
          serverState.reachable = false;
          serverState.checking = false;
          serverState.lastCheckAt = nowIso();
          serverState.lastError = err.message || "Server unreachable";
          notifyStatus();
          return null;
        });
    }

    function sendWithRetry(method, path, body, attempt){
      attempt = attempt || 0;
      return fetchWithTimeout(apiBase() + path, {
        method: method,
        headers: { "Content-Type":"application/json" },
        body: body !== undefined ? JSON.stringify(body) : undefined
      }, timeoutMs).then(function(data){
        if(!serverState.reachable){
          serverState.reachable = true;
          serverState.lastError = "";
          notifyStatus();
        }
        return data;
      }).catch(function(err){
        if(attempt + 1 < maxRetries){
          return new Promise(function(resolve){
            setTimeout(resolve, retryDelayMs * (attempt + 1));
          }).then(function(){
            return sendWithRetry(method, path, body, attempt + 1);
          });
        }
        serverState.reachable = false;
        serverState.lastError = err.message || "Transmission failed";
        notifyStatus();
        throw err;
      });
    }

    function submitConsultation(record, mode){
      var norm = normalizeConsultation(record, mode);
      norm.messageId = norm.messageId || createMessageId("c");
      norm.deliveryStatus = "transmitting";
      return sendWithRetry("POST", "/api/consultations", norm)
        .then(function(ack){
          if(!ack || !ack.ok || !ack.ackType){
            throw new Error("Missing genuine server acknowledgement");
          }
          removeFromQueue(norm.messageId);
          return ack;
        })
        .catch(function(err){
          enqueue({
            messageId: norm.messageId,
            mode: norm.mode,
            kind: "consultation",
            consultationId: norm.consultationId,
            payload: norm
          });
          throw err;
        });
    }

    function submitResponse(consultationId, responseObj, mode){
      var msgId = createMessageId("resp");
      var payload = Object.assign({
        messageId: msgId,
        mode: mode,
        consultationId: consultationId,
        timestamp: nowIso()
      }, responseObj);
      return sendWithRetry("POST", "/api/consultations/" + encodeURIComponent(consultationId) + "/response", payload)
        .then(function(ack){
          if(!ack || !ack.ok || !ack.ackType){
            throw new Error("Missing genuine server acknowledgement");
          }
          removeFromQueue(msgId);
          return ack;
        })
        .catch(function(err){
          enqueue({
            messageId: msgId,
            mode: mode,
            kind: "response",
            consultationId: consultationId,
            payload: payload
          });
          throw err;
        });
    }

    function updateStatus(consultationId, reviewStatus, mode){
      var msgId = createMessageId("st");
      var payload = { messageId: msgId, mode: mode, reviewStatus: reviewStatus, timestamp: nowIso() };
      return sendWithRetry("POST", "/api/consultations/" + encodeURIComponent(consultationId) + "/status", payload)
        .then(function(ack){
          removeFromQueue(msgId);
          return ack;
        })
        .catch(function(err){
          enqueue({
            messageId: msgId,
            mode: mode,
            kind: "status",
            consultationId: consultationId,
            payload: payload
          });
          throw err;
        });
    }

    function sendAck(consultationId, ackKind, refMessageId, mode){
      var msgId = createMessageId("ack");
      var payload = {
        messageId: msgId,
        mode: mode,
        ackKind: ackKind, // "doctor_received" | "anm_response_received"
        refMessageId: refMessageId || "",
        by: role,
        timestamp: nowIso()
      };
      return sendWithRetry("POST", "/api/consultations/" + encodeURIComponent(consultationId) + "/ack", payload)
        .catch(function(err){
          enqueue({
            messageId: msgId,
            mode: mode,
            kind: "ack",
            consultationId: consultationId,
            payload: payload
          });
          throw err;
        });
    }

    function fetchConsultations(mode){
      return fetchWithTimeout(apiBase() + "/api/consultations?mode=" + encodeURIComponent(mode), { method:"GET" }, 3500)
        .then(function(data){
          serverState.reachable = true;
          serverState.lastError = "";
          serverState.lastCheckAt = nowIso();
          notifyStatus();
          return (data && Array.isArray(data.consultations)) ? data.consultations : [];
        })
        .catch(function(err){
          serverState.reachable = false;
          serverState.lastError = err.message || "Server unreachable";
          notifyStatus();
          throw err;
        });
    }

    function triggerCloudSync(){
      return fetchWithTimeout(apiBase() + "/api/sync/trigger", {
        method: "POST",
        headers: { "Content-Type":"application/json" },
        body: JSON.stringify({ mode: MODES.HYBRID })
      }, 6000);
    }

    function seedWifiDemo(){
      return fetchWithTimeout(apiBase() + "/api/demo/seed", {
        method: "POST",
        headers: { "Content-Type":"application/json" },
        body: JSON.stringify({ mode: MODES.WIFI_DEMO })
      }, 4500);
    }

    function resetWifiDemo(){
      return fetchWithTimeout(apiBase() + "/api/demo/reset", {
        method: "POST",
        headers: { "Content-Type":"application/json" },
        body: JSON.stringify({ mode: MODES.WIFI_DEMO })
      }, 4500);
    }

    function flushQueue(mode, onItemResult){
      if(flushing) return Promise.resolve({ flushed:0 });
      var items = getPending(mode);
      if(!items.length) return Promise.resolve({ flushed:0 });
      flushing = true;
      var flushed = 0;
      var p = Promise.resolve();
      items.forEach(function(item){
        p = p.then(function(){
          var path, method = "POST";
          if(item.kind === "consultation") path = "/api/consultations";
          else if(item.kind === "response") path = "/api/consultations/" + encodeURIComponent(item.consultationId) + "/response";
          else if(item.kind === "status") path = "/api/consultations/" + encodeURIComponent(item.consultationId) + "/status";
          else if(item.kind === "ack") path = "/api/consultations/" + encodeURIComponent(item.consultationId) + "/ack";
          else return;
          return fetchWithTimeout(apiBase() + path, {
            method: method,
            headers: { "Content-Type":"application/json" },
            body: JSON.stringify(item.payload)
          }, timeoutMs).then(function(ack){
            if(ack && ack.ok){
              removeFromQueue(item.messageId);
              flushed++;
              if(onItemResult) onItemResult(item, ack, null);
            }
          }).catch(function(err){
            item.retries = (item.retries || 0) + 1;
            item.lastError = err.message || "Retry failed";
            persistQueue();
            if(onItemResult) onItemResult(item, null, err);
          });
        });
      });
      return p.then(function(){ flushing = false; return { flushed: flushed, remaining: getPending(mode).length }; });
    }

    var sseRetryTimer = null;
    var sseBackoffMs = 2000;
    var pollingActive = false;
    function startPolling(modeGetter, onSync, intervalMs){
      stopPolling();
      pollingActive = true;
      var ms = intervalMs || 2000;
      var onResetCb = config.onDemoReset || null;
      var currentSseMode = null;

      function tick(){
        if(!pollingActive) return;
        var mode = modeGetter();
        fetchConsultations(mode).then(function(list){
          // If SSE died while offline, reconnect it now that server is reachable again
          if((!eventSource || eventSource.readyState === 2) && pollingActive){
            sseBackoffMs = 2000;
            connectSSE();
          }
          if(getPending(mode).length > 0){
            flushQueue(mode, config.onQueueFlushed).then(function(){
              return fetchConsultations(mode).then(function(fresh){
                if(onSync) onSync(fresh);
              }).catch(function(){ if(onSync) onSync(list); });
            });
          } else {
            if(onSync) onSync(list);
          }
        }).catch(function(){
          // Keep offline cleanly; never fake connectivity
        });
      }

      // Real-time Server-Sent Events stream for instant updates without refresh
      function scheduleSseReconnect(){
        if(!pollingActive || sseRetryTimer) return;
        sseRetryTimer = setTimeout(function(){
          sseRetryTimer = null;
          if(pollingActive) connectSSE();
        }, sseBackoffMs);
        sseBackoffMs = Math.min(sseBackoffMs * 2, 10000);
      }

      function connectSSE(){
        if(!pollingActive || typeof EventSource === "undefined") return;
        var mode = modeGetter();
        if(eventSource && currentSseMode === mode && eventSource.readyState !== 2) return;
        try {
          if(eventSource){ eventSource.close(); eventSource = null; }
          currentSseMode = mode;
          eventSource = new EventSource(apiBase() + "/api/events?mode=" + encodeURIComponent(mode));
          var onPush = function(){
            sseBackoffMs = 2000;
            if(!serverState.reachable){
              serverState.reachable = true;
              serverState.lastError = "";
              notifyStatus();
            }
            tick();
          };
          eventSource.addEventListener("connected", function(){
            sseBackoffMs = 2000;
            serverState.reachable = true;
            serverState.lastError = "";
            notifyStatus();
          });
          eventSource.addEventListener("consultation", onPush);
          eventSource.addEventListener("response", onPush);
          eventSource.addEventListener("status", onPush);
          eventSource.addEventListener("ack", onPush);
          eventSource.addEventListener("demo_reset", function(){
            if(onResetCb) onResetCb();
            tick();
          });
          eventSource.onerror = function(){
            if(eventSource && eventSource.readyState === 2){
              try { eventSource.close(); } catch(e){}
              eventSource = null;
              scheduleSseReconnect();
            }
          };
        } catch(e){}
      }
      connectSSE();
      tick();
      pollTimer = setInterval(tick, ms);
    }

    function stopPolling(){
      pollingActive = false;
      if(pollTimer){ clearInterval(pollTimer); pollTimer = null; }
      if(sseRetryTimer){ clearTimeout(sseRetryTimer); sseRetryTimer = null; }
      if(eventSource){ try { eventSource.close(); } catch(e){} eventSource = null; }
    }

    return {
      MODES: MODES,
      SCHEMA_VERSION: SCHEMA_VERSION,
      getServerState: function(){ return Object.assign({}, serverState); },
      onStatusChange: function(fn){ onlineListeners.push(fn); },
      checkHealth: checkHealth,
      submitConsultation: submitConsultation,
      submitResponse: submitResponse,
      updateStatus: updateStatus,
      sendAck: sendAck,
      fetchConsultations: fetchConsultations,
      triggerCloudSync: triggerCloudSync,
      seedWifiDemo: seedWifiDemo,
      resetWifiDemo: resetWifiDemo,
      getPending: getPending,
      enqueue: enqueue,
      flushQueue: flushQueue,
      markSeen: markSeen,
      startPolling: startPolling,
      stopPolling: stopPolling
    };
  }

  global.AarohProtocol = {
    SCHEMA_VERSION: SCHEMA_VERSION,
    MODES: MODES,
    uuid: uuid,
    createMessageId: createMessageId,
    getStoredMode: getStoredMode,
    setStoredMode: setStoredMode,
    defaultServerUrl: defaultServerUrl,
    getServerUrl: getServerUrl,
    setServerUrl: setServerUrl,
    normalizeConsultation: normalizeConsultation,
    createClient: createClient
  };
})(window);

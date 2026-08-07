/* DriveScope Benchmark — multi-vehicle, multi-recording batch UI */
const DriveScopeBench = (() => {
  const fmtSize = (b) => {
    if (!b) return "—";
    if (b >= 1e9) return (b / 1e9).toFixed(2) + " GB";
    if (b >= 1e6) return (b / 1e6).toFixed(1) + " MB";
    if (b >= 1e3) return (b / 1e3).toFixed(0) + " KB";
    return b + " B";
  };

  const STATUS_COL = {
    pending: "#7d8a99",
    uploading: "#79c0ff",
    processing: "#e3b341",
    completed: "#3fce6a",
    failed: "#ff5347",
    draft: "#7d8a99",
    running: "#e3b341",
  };

  let session = null;
  let pollTimer = null;
  let registry = [];

  async function api(url, opts = {}) {
    const r = await fetch(url, opts);
    if (!r.ok) {
      const text = await r.text();
      try {
        const j = JSON.parse(text);
        throw new Error(j.detail || j.message || text);
      } catch (e) {
        if (e instanceof Error && e.message !== text) throw e;
        throw new Error(text.slice(0, 300) || ("HTTP " + r.status));
      }
    }
    return r.json();
  }

  async function loadRegistry() {
    registry = await api("/api/vehicles");
    return registry;
  }

  async function createSession(name) {
    session = await api("/api/benchmarks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    return session;
  }

  async function refreshSession() {
    if (!session) return null;
    session = await api("/api/benchmarks/" + session.id);
    return session;
  }

  function mount(root) {
    root.innerHTML = `
      <div class="bench-wrap">
        <div class="bench-head">
          <div class="up-logo">Drive<span>Scope</span> <span class="bench-tag">Benchmark</span></div>
          <p class="bench-sub">Compare multiple vehicles across many recordings. Large .dat / .mf4 files (200 MB+) are streamed to disk and processed in the background (2 files at a time).</p>
        </div>
        <div id="benchSetup" class="bench-setup">
          <div class="bench-row">
            <input id="benchName" class="bench-input" placeholder="Benchmark name (e.g. Q4 2026 drivability study)" />
            <button id="benchCreate" class="bench-primary">Create benchmark</button>
          </div>
          <div id="benchSessionBar" class="bench-session" style="display:none">
            <span id="benchSessionLabel"></span>
            <span id="benchProgress" class="bench-progress"></span>
            <button id="benchRun" class="bench-primary" disabled>Run benchmark</button>
          </div>
          <div id="benchVehicles" class="bench-vehicles"></div>
          <button id="benchAddVehicle" class="bench-secondary" style="display:none">+ Add vehicle</button>
        </div>
        <div id="benchResults" class="bench-results" style="display:none"></div>
        <div id="benchMsg" class="bench-msg"></div>
      </div>`;

    root.querySelector("#benchCreate").onclick = async () => {
      const name = root.querySelector("#benchName").value.trim() || "Benchmark " + new Date().toLocaleDateString();
      try {
        await createSession(name);
        await loadRegistry();
        renderSetup(root);
        setMsg(root, "Benchmark created — add vehicles and upload recordings.", "ok");
      } catch (e) { setMsg(root, e.message, "err"); }
    };

    root.querySelector("#benchAddVehicle").onclick = () => showAddVehicle(root);
    root.querySelector("#benchRun").onclick = () => runBenchmark(root);

    loadRegistry().then(() => {
      if (session) renderSetup(root);
    });
  }

  function setMsg(root, text, kind) {
    const el = root.querySelector("#benchMsg");
    el.textContent = text;
    el.className = "bench-msg" + (kind === "err" ? " bench-err" : kind === "ok" ? " bench-ok" : "");
  }

  function renderSetup(root) {
    if (!session) return;
    root.querySelector("#benchSetup").style.display = "block";
    root.querySelector("#benchResults").style.display = "none";
    root.querySelector("#benchSessionBar").style.display = "flex";
    root.querySelector("#benchAddVehicle").style.display = "inline-block";
    const p = session.progress || {};
    root.querySelector("#benchSessionLabel").innerHTML = `<b>${session.name}</b> <span class="bench-id">${session.id}</span>`;
    root.querySelector("#benchProgress").textContent =
      session.status === "running"
        ? `Processing ${p.current || "…"} (${p.done}/${p.total})`
        : `${p.total || 0} recording(s) · ${p.done || 0} done` + (p.failed ? ` · ${p.failed} failed` : "");
    const runBtn = root.querySelector("#benchRun");
    runBtn.disabled = session.status === "running" || !(p.total > 0);
    runBtn.textContent = session.status === "running" ? "Processing…" : "Run benchmark";

    const container = root.querySelector("#benchVehicles");
    container.innerHTML = "";
    (session.vehicles || []).forEach((v) => container.appendChild(vehicleCard(root, v)));
  }

  function vehicleCard(root, v) {
    const card = document.createElement("div");
    card.className = "bench-vehicle";
    const reg = v.vehicle_id ? registry.find((r) => r.id === v.vehicle_id) : null;
    card.innerHTML = `
      <div class="bench-vhead">
        <b>${v.name}</b>
        ${reg ? `<span class="bench-reg">registry: ${reg.name}${reg.has_cdl ? " · CDL ✓" : ""}</span>` : ""}
        <button class="bench-x" title="Remove vehicle">✕</button>
      </div>
      <div class="bench-vactions">
        <label class="bench-file-btn">+ Add recordings (.dat / .mf4)
          <input type="file" accept=".dat,.mf4,.mdf,.mf3" multiple hidden></label>
        <select class="bench-reg-select" title="Link to saved vehicle profile (uses its CDL + config)">
          <option value="">— no registry link —</option>
          ${registry.map((r) => `<option value="${r.id}" ${r.id === v.vehicle_id ? "selected" : ""}>${r.name}${r.has_cdl ? " (CDL)" : ""}</option>`).join("")}
        </select>
      </div>
      <div class="bench-filelist"></div>`;

    card.querySelector(".bench-x").onclick = async () => {
      if (!confirm("Remove this vehicle and all its recordings?")) return;
      try {
        session = await api(`/api/benchmarks/${session.id}/vehicles/${v.id}`, { method: "DELETE" });
        renderSetup(root);
      } catch (e) { setMsg(root, e.message, "err"); }
    };

    const sel = card.querySelector(".bench-reg-select");
    sel.onchange = async () => {
      const regId = sel.value || null;
      try {
        session = await api(`/api/benchmarks/${session.id}/vehicles/${v.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ vehicle_id: regId }),
        });
        renderSetup(root);
      } catch (e) { setMsg(root, e.message, "err"); }
    };

    const fileInput = card.querySelector('input[type="file"]');
    fileInput.onchange = () => uploadFiles(root, v.id, [...fileInput.files]);
    const list = card.querySelector(".bench-filelist");
    (v.recordings || []).forEach((r) => list.appendChild(recordingRow(root, v.id, r)));
    return card;
  }

  function recordingRow(root, sessionVehicleId, r) {
    const row = document.createElement("div");
    row.className = "bench-rec";
    const col = STATUS_COL[r.status] || "#7d8a99";
    const sum = r.summary;
    row.innerHTML = `
      <span class="bench-rec-dot" style="background:${col}"></span>
      <span class="bench-rec-name">${r.filename}</span>
      <span class="bench-rec-size">${fmtSize(r.size_bytes)}</span>
      <span class="bench-rec-st">${r.status}</span>
      ${sum ? `<span class="bench-rec-ev">${sum.n_events} events</span>` : ""}
      ${r.error ? `<span class="bench-rec-err" title="${r.error}">⚠</span>` : ""}
      <button class="bench-rec-view" ${r.status !== "completed" ? "disabled" : ""}>View</button>
      <button class="bench-rec-del">✕</button>`;
    row.querySelector(".bench-rec-del").onclick = async () => {
      try {
        session = await api(`/api/benchmarks/${session.id}/vehicles/${sessionVehicleId}/recordings/${r.id}`, { method: "DELETE" });
        renderSetup(root);
      } catch (e) { setMsg(root, e.message, "err"); }
    };
    row.querySelector(".bench-rec-view").onclick = async () => {
      try {
        const result = await api(`/api/benchmarks/${session.id}/vehicles/${sessionVehicleId}/recordings/${r.id}/result`);
        showDetail(root, result);
      } catch (e) { setMsg(root, e.message, "err"); }
    };
    return row;
  }

  async function uploadFiles(root, sessionVehicleId, files) {
    for (const f of files) {
      setMsg(root, `Uploading ${f.name} (${fmtSize(f.size)})…`, "");
      const fd = new FormData();
      fd.append("file", f);
      try {
        const xhr = new XMLHttpRequest();
        await new Promise((resolve, reject) => {
          xhr.open("POST", `/api/benchmarks/${session.id}/vehicles/${sessionVehicleId}/recordings`);
          xhr.onload = () => {
            if (xhr.status >= 200 && xhr.status < 300) resolve();
            else {
              try { reject(new Error(JSON.parse(xhr.responseText).detail)); }
              catch (_) { reject(new Error("Upload failed")); }
            }
          };
          xhr.onerror = () => reject(new Error("Network error during upload"));
          xhr.send(fd);
        });
        session = await refreshSession();
        renderSetup(root);
        setMsg(root, `Uploaded ${f.name}`, "ok");
      } catch (e) {
        setMsg(root, `Failed to upload ${f.name}: ${e.message}`, "err");
      }
    }
  }

  function showAddVehicle(root) {
    const name = prompt("Vehicle name:", "Vehicle " + ((session.vehicles || []).length + 1));
    if (!name) return;
    api(`/api/benchmarks/${session.id}/vehicles`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    }).then((s) => { session = s; renderSetup(root); })
      .catch((e) => setMsg(root, e.message, "err"));
  }

  async function runBenchmark(root) {
    try {
      session = await api(`/api/benchmarks/${session.id}/run`, { method: "POST" });
      setMsg(root, "Benchmark started — processing recordings in the background.", "ok");
      renderSetup(root);
      startPoll(root);
    } catch (e) { setMsg(root, e.message, "err"); }
  }

  function startPoll(root) {
    stopPoll();
    pollTimer = setInterval(async () => {
      try {
        session = await refreshSession();
        if (session.status === "running") {
          renderSetup(root);
          const p = session.progress || {};
          setMsg(root, `Processing ${p.current || "…"} — ${p.done}/${p.total} complete`, "");
        } else {
          stopPoll();
          renderResults(root);
        }
      } catch (_) {}
    }, 2000);
  }

  function stopPoll() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function renderResults(root) {
    root.querySelector("#benchSetup").style.display = "none";
    const res = root.querySelector("#benchResults");
    res.style.display = "block";
    const agg = session.aggregate || {};
    let html = `
      <button class="bench-back">← Back to setup</button>
      <button class="bench-primary" id="benchPedalBtn" style="margin-left:10px">📊 Pedal Benchmark Charts</button>
      <h2 class="bench-res-title">${session.name} — Results</h2>
      <div class="bench-agg">
        <div class="bench-stat"><span>${agg.completed_recordings || 0}</span><label>Recordings</label></div>
        <div class="bench-stat"><span>${agg.total_events || 0}</span><label>Events detected</label></div>
        <div class="bench-stat"><span>${(agg.pedal_benchmark || {}).total_tip_ins || 0}</span><label>Tip-in events</label></div>
        <div class="bench-stat"><span id="pbMetricCount">—</span><label>Pedal metrics</label></div>
      </div>`;

    if (agg.by_vehicle && agg.by_vehicle.length) {
      html += `<h3 class="bench-h3">By vehicle</h3><table class="bench-table"><thead><tr>
        <th>Vehicle</th><th>Recordings</th><th>Events</th><th>Verdicts</th></tr></thead><tbody>`;
      agg.by_vehicle.forEach((v) => {
        const vc = Object.entries(v.verdict_counts || {}).map(([k, n]) => `${k}: ${n}`).join(", ") || "—";
        html += `<tr><td>${v.name}</td><td>${v.completed}/${v.recordings}</td><td>${v.events}</td><td>${vc}</td></tr>`;
      });
      html += "</tbody></table>";
    }

    html += `<h3 class="bench-h3">All recordings</h3>`;
    (session.vehicles || []).forEach((v) => {
      html += `<div class="bench-vblock"><b>${v.name}</b><table class="bench-table"><thead><tr>
        <th>File</th><th>Size</th><th>Status</th><th>Events</th><th>Unresolved channels</th></tr></thead><tbody>`;
      (v.recordings || []).forEach((r) => {
        const s = r.summary || {};
        html += `<tr><td>${r.filename}</td><td>${fmtSize(r.size_bytes)}</td><td>${r.status}</td>
          <td>${s.n_events ?? "—"}</td><td>${(s.channels_unresolved || []).join(", ") || "—"}</td></tr>`;
      });
      html += "</tbody></table></div>";
    });

    html += `<p class="bench-note">PedalBenchmark metrics across 7 categories (Time to Distance, Average Acceleration, Acceleration in Gear, Feel Metrics, Brake/Pedal, ESS, Turbo). Click <b>Pedal Benchmark Charts</b> to compare vehicles like Cadet PedalBenchmark. Send additional metric definitions to extend the catalog.</p>`;
    res.innerHTML = html;
    fetch("/api/pedal-benchmark/metrics").then(r=>r.json()).then(m=>{
      const el=document.getElementById("pbMetricCount");
      if(el) el.textContent=m.length;
    }).catch(()=>{});
    res.querySelector(".bench-back").onclick = () => renderSetup(root);
    res.querySelector("#benchPedalBtn").onclick = () => {
      let pbRoot = document.getElementById("pedalBenchmark");
      if (!pbRoot) {
        pbRoot = document.createElement("div");
        pbRoot.id = "pedalBenchmark";
        pbRoot.className = "pb-root";
        root.parentElement.appendChild(pbRoot);
      }
      res.style.display = "none";
      pbRoot.style.display = "block";
      DriveScopePedal.mount(pbRoot, session.id);
    };
  }

  function showDetail(root, result) {
    const overlay = document.createElement("div");
    overlay.className = "bench-overlay";
    const panel = document.createElement("div");
    panel.className = "bench-overlay-panel";
    overlay.appendChild(panel);
    document.body.appendChild(overlay);
    overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
    const close = document.createElement("button");
    close.className = "bench-back";
    close.textContent = "✕ Close";
    close.onclick = () => overlay.remove();
    panel.appendChild(close);
    const app = document.createElement("div");
    app.className = "ds-app";
    panel.appendChild(app);
    // Batch results omit signal traces — show summary cards
    if (!result.events || !result.events.length || !result.events[0].signals) {
      app.innerHTML = `<div class="ds-head"><div class="ds-title">${result.file}</div>
        <div class="ds-fname">${result.n_events} event(s) · channels: ${Object.keys(result.channels_resolved || {}).length} resolved</div></div>`;
      const tbl = document.createElement("div");
      tbl.className = "ds-sect";
      tbl.innerHTML = "<h3>Event summary</h3><table><thead><tr><th>Event</th><th>Verdict</th><th>Resp ms</th><th>Exec ms</th></tr></thead><tbody>" +
        (result.events || []).map((e) => {
          const m = e.metrics || {};
          return `<tr><td>${e.label || e.type}</td><td>${e.verdict}</td><td class="num">${m.tot_ms ?? "—"}</td><td class="num">${m.exec_ms ?? "—"}</td></tr>`;
        }).join("") + "</tbody></table>";
      app.appendChild(tbl);
    } else {
      DriveScope.renderApp(app, result);
    }
  }

  return { mount, stopPoll };
})();

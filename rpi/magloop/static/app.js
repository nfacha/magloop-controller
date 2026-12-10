/* MagLoop Tuner web UI - no build step, no external dependencies. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const NS = "http://www.w3.org/2000/svg";

  let token = localStorage.getItem("magloop_token") || "";
  let ws = null, wsOpen = false, retry = 0, pingTimer = null;
  let st = null;               // latest server state
  let stepSize = 10;           // "turn" resolves to steps_per_rev
  let press = null;            // active press-and-hold
  let shownAngle = null;       // animated (unwrapped) knob angle
  let settingsDirty = false;

  // ------------------------------------------------------------ helpers
  const fmt = (n) => Number(n).toLocaleString("en-US").replace(/,/g, "\u202f");
  function toast(msg, kind = "") {
    const t = document.createElement("div");
    t.className = "toast " + kind; t.textContent = msg;
    $("#toasts").appendChild(t);
    setTimeout(() => t.remove(), 3200);
  }
  function stepsFor(size) { return size === "turn" ? (st ? st.steps_per_rev : 4096) : size; }

  async function api(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers["Authorization"] = "Bearer " + token;
    const r = await fetch("/api" + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    if (r.status === 401) { askToken(); throw new Error("unauthorized"); }
    if (!r.ok) {
      let d = r.statusText;
      try { d = (await r.json()).detail || d; } catch (_) {}
      throw new Error(typeof d === "string" ? d : JSON.stringify(d));
    }
    return r.status === 204 ? null : r.json();
  }
  const apiSafe = (...a) => api(...a).catch((e) => { if (e.message !== "unauthorized") toast(e.message, "err"); });

  function send(msg) {
    if (wsOpen) { ws.send(JSON.stringify(msg)); return true; }
    // REST fallback for the essential commands
    const map = { jog: ["/jog", { steps: msg.steps }], goto: ["/goto", { position: msg.position }], stop: ["/stop"],
      hold: ["/hold", { direction: msg.direction, speed: msg.speed }], release: ["/release"],
      preset_go: ["/presets/" + msg.id + "/goto"], zero: ["/zero", { position: 0 }] };
    const m = map[msg.cmd];
    if (m) apiSafe("POST", m[0], m[1]);
    return false;
  }

  // ------------------------------------------------------------ websocket
  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws${token ? "?token=" + encodeURIComponent(token) : ""}`);
    ws.onopen = () => { wsOpen = true; retry = 0; setConn(true);
      clearInterval(pingTimer); pingTimer = setInterval(() => wsOpen && ws.send('{"cmd":"ping"}'), 5000); };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.type === "state") render(m);
      else if (m.type === "error") toast(m.message, "err");
    };
    ws.onclose = (ev) => {
      wsOpen = false; setConn(false); clearInterval(pingTimer);
      if (press) endPress(true);
      if (ev.code === 4401) { askToken(); return; }
      retry = Math.min(retry + 1, 6);
      setTimeout(connect, 300 * 2 ** retry);
    };
    ws.onerror = () => {};
  }
  function setConn(ok) {
    const p = $("#pill-conn");
    p.classList.toggle("ok", ok); p.classList.toggle("bad", !ok);
    $("span", p).textContent = ok ? "Live" : "Offline";
  }
  function askToken() {
    const d = $("#token-dialog");
    if (!d.open) { $("#token-input").value = token; d.showModal(); }
  }
  $("#token-form").addEventListener("submit", () => {
    token = $("#token-input").value.trim();
    localStorage.setItem("magloop_token", token);
    try { ws && ws.close(); } catch (_) {}
    setTimeout(connect, 50);
  });

  // ------------------------------------------------------------ dial
  function polar(r, deg) { const a = (deg - 90) * Math.PI / 180; return [r * Math.cos(a), r * Math.sin(a)]; }
  function buildDial() {
    const ticks = $("#ticks"), labels = $("#labels"), grip = $("#knob-grip");
    for (let i = 0; i < 64; i++) {
      const deg = i * 360 / 64, major = i % 8 === 0;
      const [x1, y1] = polar(major ? 136 : 139, deg), [x2, y2] = polar(146, deg);
      const l = document.createElementNS(NS, "line");
      l.setAttribute("x1", x1); l.setAttribute("y1", y1); l.setAttribute("x2", x2); l.setAttribute("y2", y2);
      l.setAttribute("class", "tick" + (major ? " major" : ""));
      ticks.appendChild(l);
    }
    for (let i = 0; i < 24; i++) {
      const [x1, y1] = polar(92, i * 15), [x2, y2] = polar(100, i * 15);
      const l = document.createElementNS(NS, "line");
      l.setAttribute("x1", x1); l.setAttribute("y1", y1); l.setAttribute("x2", x2); l.setAttribute("y2", y2);
      l.setAttribute("class", "grip"); grip.appendChild(l);
    }
    [0, 90, 180, 270].forEach((deg) => {
      const [x, y] = polar(deg % 180 ? 116 : 119, deg);
      const t = document.createElementNS(NS, "text");
      t.setAttribute("x", x); t.setAttribute("y", y); t.setAttribute("class", "tick-label");
      t.textContent = deg + "°"; labels.appendChild(t);
    });
  }
  function arcPath(r, deg) {
    if (deg <= 0.05) return "";
    if (deg >= 359.95) deg = 359.95;
    const [x0, y0] = polar(r, 0), [x1, y1] = polar(r, deg);
    return `M${x0},${y0} A${r},${r} 0 ${deg > 180 ? 1 : 0} 1 ${x1},${y1}`;
  }
  function animate() {
    if (st) {
      const goal = st.position * 360 / st.steps_per_rev;
      if (shownAngle === null || Math.abs(goal - shownAngle) > 720) shownAngle = goal;
      shownAngle += (goal - shownAngle) * 0.35;
      if (Math.abs(goal - shownAngle) < 0.01) shownAngle = goal;
      $("#knob").setAttribute("transform", `rotate(${shownAngle.toFixed(3)})`);
      const within = ((shownAngle % 360) + 360) % 360;
      $("#travel-arc").setAttribute("d", arcPath(132, within));
    }
    requestAnimationFrame(animate);
  }

  // ------------------------------------------------------------ render
  function render(s) {
    const first = !st; st = s;
    $("#dial-pos").textContent = fmt(s.position);
    $("#dial-sub").textContent = `${s.turns.toFixed(3)} turns · ${s.angle.toFixed(1)}°`;
    const tm = $("#target-marker");
    tm.setAttribute("transform", `rotate(${s.target_angle})`);
    tm.style.opacity = s.target !== s.position ? 1 : 0.35;
    $("#ro-target").textContent = s.holding ? (s.holding > 0 ? "hold +" : "hold −") : fmt(s.target);
    $("#ro-speed").textContent = Math.round(s.speed);
    const coils = $("#ro-coils"); coils.textContent = s.coils_on ? "ON" : "off"; coils.classList.toggle("on", s.coils_on);

    const pm = $("#pill-motor");
    pm.classList.toggle("moving", s.state === "moving");
    pm.classList.toggle("ok", s.state !== "moving" && !s.last_error);
    pm.classList.toggle("bad", !!s.last_error && s.state !== "moving");
    $("span", pm).textContent = s.state === "moving" ? (s.direction > 0 ? "Moving CW" : "Moving CCW")
      : (s.last_error ? s.last_error : (s.last_event === "stopped" ? "Stopped" : "Idle"));
    const pb = $("#pill-backend"); pb.hidden = s.backend !== "mock";
    $("#pill-zero").hidden = s.zeroed;
    $("#zero-banner").hidden = s.zeroed;
    const unit = $(".dial-unit");
    unit.textContent = s.zeroed ? "steps" : "steps · not zeroed";
    unit.classList.toggle("unzeroed", !s.zeroed);
    $("#limits-note").hidden = !(s.settings.limits_enabled && !s.zeroed);
    pb.title = "Simulated motor: not running on a Raspberry Pi (or gpio.backend: mock)";

    renderPresets(s);
    if (first || !settingsDirty) fillSettings(s.settings);
    updateHint();
  }

  function renderPresets(s) {
    const list = $("#preset-list");
    const key = JSON.stringify(s.presets) + "|" + s.position;
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.innerHTML = "";
    $("#preset-count").textContent = s.presets.length ? s.presets.length + " saved" : "";
    if (!s.presets.length) {
      const li = document.createElement("li"); li.className = "preset-empty";
      li.textContent = "No presets yet this boot. Tune to a band, type a name and press “Save here”.";
      list.appendChild(li); return;
    }
    for (const p of s.presets) {
      const li = document.createElement("li");
      li.className = "preset" + (p.position === s.position ? " current" : "");
      li.innerHTML = `<div class="info"><div class="name"></div><div class="pos"></div></div>
        <button class="icon" data-act="rename" title="Rename">✎</button>
        <button class="icon" data-act="update" title="Move preset to current position">⤓</button>
        <button class="icon del" data-act="delete" title="Delete">✕</button>
        <button class="btn primary sm" data-act="go">Go</button>`;
      $(".name", li).textContent = p.name;
      $(".pos", li).textContent = `${fmt(p.position)} steps · ${(p.position / s.steps_per_rev).toFixed(3)} turns`;
      li.addEventListener("click", (e) => {
        const act = e.target.closest("button")?.dataset.act;
        if (!act) return;
        if (act === "go") send({ cmd: "preset_go", id: p.id });
        if (act === "delete" && confirm(`Delete preset “${p.name}”?`)) apiSafe("DELETE", "/presets/" + p.id);
        if (act === "rename") {
          const n = prompt("New name", p.name);
          if (n && n.trim()) apiSafe("PATCH", "/presets/" + p.id, { name: n.trim() });
        }
        if (act === "update" && confirm(`Move “${p.name}” to the current position (${fmt(s.position)})?`))
          apiSafe("PATCH", "/presets/" + p.id, { to_current: true }).then((r) => r && toast("Preset updated", "ok"));
      });
      list.appendChild(li);
    }
  }

  function fillSettings(cfg) {
    const f = $("#settings-form");
    for (const [k, v] of Object.entries(cfg)) {
      const el = f.elements[k]; if (!el) continue;
      if (el.type === "checkbox") el.checked = !!v;
      else if (el.tagName === "SELECT") el.value = String(v);
      else el.value = Math.round(v * 100) / 100;
    }
    $("#settings-info").textContent = `${st ? st.steps_per_rev : 4096} steps per knob turn · full turn at max speed ≈ ${
      ((st ? st.steps_per_rev : 4096) / cfg.max_speed).toFixed(1)} s. Changes apply to the next move.`;
  }

  function updateHint() {
    const n = stepsFor(stepSize);
    $("#step-hint").textContent = `Tap: fine ±${fmt(n)} · coarse ±${fmt(n * 10)} · hold to run`;
  }

  // ------------------------------------------------------------ jog buttons (tap / hold)
  const HOLD_DELAY = 350, KEEPALIVE = 200;
  function startPress(dir, coarse, el) {
    if (press) return;
    press = { dir, coarse, el, held: false };
    el && el.classList.add("pressed");
    press.timer = setTimeout(() => {
      if (!press) return;
      press.held = true; el && el.classList.add("holding");
      const keep = () => send({ cmd: "hold", direction: dir, speed: coarse ? null : (st ? st.settings.fine_speed : 80) });
      keep(); press.iv = setInterval(keep, KEEPALIVE);
    }, HOLD_DELAY);
  }
  function endPress(cancel = false) {
    if (!press) return;
    clearTimeout(press.timer); clearInterval(press.iv);
    press.el && press.el.classList.remove("pressed", "holding");
    if (press.held) send({ cmd: "release" });
    else if (!cancel) send({ cmd: "jog", steps: press.dir * stepsFor(stepSize) * (press.coarse ? 10 : 1) });
    press = null;
  }
  $$(".jog").forEach((b) => {
    b.addEventListener("pointerdown", (e) => {
      e.preventDefault(); b.setPointerCapture(e.pointerId);
      startPress(+b.dataset.dir, b.dataset.coarse === "1", b);
    });
    b.addEventListener("pointerup", () => endPress(false));
    b.addEventListener("pointercancel", () => endPress(true));
    b.addEventListener("contextmenu", (e) => e.preventDefault());
  });
  window.addEventListener("blur", () => press && endPress(true));
  document.addEventListener("visibilitychange", () => document.hidden && press && endPress(true));

  // dial: mouse wheel / trackpad = fine jog
  let wheelAcc = 0, wheelT = null;
  $("#dial").addEventListener("wheel", (e) => {
    e.preventDefault();
    wheelAcc += e.deltaY < 0 ? 1 : -1;
    clearTimeout(wheelT);
    wheelT = setTimeout(() => { send({ cmd: "jog", steps: wheelAcc * stepsFor(stepSize) }); wheelAcc = 0; }, 80);
  }, { passive: false });

  // chips
  function selectChip(btn) {
    $$(".chip").forEach((c) => c.classList.toggle("active", c === btn));
    stepSize = btn.dataset.size === "turn" ? "turn" : +btn.dataset.size;
    localStorage.setItem("magloop_step", btn.dataset.size);
    updateHint();
  }
  $$(".chip").forEach((c) => c.addEventListener("click", () => selectChip(c)));
  const savedStep = localStorage.getItem("magloop_step");
  if (savedStep) { const c = $(`.chip[data-size="${savedStep}"]`); c && selectChip(c); }

  // stop: send over WS *and* REST for belt and braces
  function stopNow() {
    if (press) { clearTimeout(press.timer); clearInterval(press.iv); press.el && press.el.classList.remove("pressed", "holding"); press = null; }
    send({ cmd: "stop" });
    if (wsOpen) api("POST", "/stop").catch(() => {});
  }
  $("#btn-stop").addEventListener("click", stopNow);

  $("#goto-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("#goto-input").value.trim();
    if (v === "" || !Number.isFinite(+v)) return toast("Enter a step number", "err");
    send({ cmd: "goto", position: Math.round(+v) });
    $("#goto-input").blur();
  });
  function setZero() {
    if (!st) return;
    if (st.busy) return toast("Stop the motor first", "err");
    const msg = "Set the current knob position as step 0?\n" +
      (st.settings.limits_enabled ? "Soft limits become active (relative to this zero).\n" : "") +
      (st.presets.length ? "Presets keep pointing at the same knob positions." : "");
    if (confirm(msg.trim()))
      apiSafe("POST", "/zero", { position: 0 }).then((r) => r && toast("Zero set", "ok"));
  }
  $("#btn-zero").addEventListener("click", setZero);
  $("#btn-zero-banner").addEventListener("click", setZero);

  // presets
  $("#preset-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const name = $("#preset-name").value.trim();
    if (!name) return toast("Give the preset a name", "err");
    apiSafe("POST", "/presets", { name }).then((r) => { if (r) { $("#preset-name").value = ""; toast(`Saved “${r.name}”`, "ok"); } });
  });

  // settings
  const sf = $("#settings-form");
  sf.addEventListener("input", () => { settingsDirty = true; });
  sf.addEventListener("submit", (e) => {
    e.preventDefault();
    const body = {};
    for (const el of sf.elements) {
      if (!el.name) continue;
      body[el.name] = el.type === "checkbox" ? el.checked : Number(el.value);
    }
    api("PATCH", "/settings", body).then(() => { settingsDirty = false; toast("Settings saved", "ok"); })
      .catch((err) => err.message !== "unauthorized" && toast(err.message, "err"));
  });
  $$("[data-here]").forEach((b) => b.addEventListener("click", () => {
    if (!st) return; sf.elements[b.dataset.here].value = st.position; settingsDirty = true;
  }));
  $("#btn-reset-settings").addEventListener("click", () => {
    if (confirm("Reset speed, limits, backlash and invert to the config-file defaults?"))
      api("DELETE", "/settings").then((s) => { settingsDirty = false; fillSettings(s); toast("Settings reset", "ok"); })
        .catch((err) => toast(err.message, "err"));
  });

  // keyboard
  const typing = () => ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
  const keyBtn = (dir, coarse) => $(`.jog[data-dir="${dir}"][data-coarse="${coarse ? 1 : 0}"]`);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { stopNow(); return; }
    if (typing()) return;
    if (e.key === " ") { e.preventDefault(); stopNow(); return; }
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault(); if (e.repeat) return;
      const dir = e.key === "ArrowRight" ? 1 : -1;
      startPress(dir, e.shiftKey, keyBtn(dir, e.shiftKey));
    }
    if (["1", "2", "3", "4"].includes(e.key)) selectChip($$(".chip")[+e.key - 1]);
    if (e.key === "g" || e.key === "G") { e.preventDefault(); $("#goto-input").focus(); }
  });
  document.addEventListener("keyup", (e) => {
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && press) endPress(false);
  });

  // ------------------------------------------------------------ wifi (ESP32 only)
  function renderWifi(w) {
    if (!w) return;
    $("#wifi-section").hidden = false;
    const modeLabel = w.mode === "sta" ? `Wi-Fi: ${w.ssid} (${w.ip})`
      : w.mode === "ap_sta" ? `AP + connecting to ${w.pending_ssid || w.ssid}…`
      : `Hotspot: ${w.ap_ssid} (${w.ip})`;
    $("#wifi-status").textContent = modeLabel + (w.rssi ? ` · ${w.rssi} dBm` : "");
    if (w.saved_ssid && !$("#wifi-ssid").value) $("#wifi-ssid").value = w.saved_ssid;
    if (w.last_error) $("#wifi-info").textContent = w.last_error;
  }
  async function loadWifi() {
    try {
      const r = await fetch("/api/wifi", { headers: token ? { Authorization: "Bearer " + token } : {} });
      if (r.ok) renderWifi(await r.json());
    } catch (_) {}
  }
  $("#btn-wifi-scan").addEventListener("click", async () => {
    const btn = $("#btn-wifi-scan");
    btn.disabled = true; btn.textContent = "Scanning…";
    try {
      let res = await api("GET", "/wifi/scan");
      for (let i = 0; i < 12 && res.scanning; i++) {
        await new Promise((r) => setTimeout(r, 700));
        res = await api("GET", "/wifi/scan");
      }
      const sel = $("#wifi-scan-list");
      sel.innerHTML = '<option value="">Select a network…</option>';
      (res.networks || []).forEach((n) => {
        const o = document.createElement("option");
        o.value = n.ssid; o.textContent = `${n.ssid} (${n.rssi} dBm${n.open ? ", open" : ""})`;
        sel.appendChild(o);
      });
      sel.hidden = !(res.networks && res.networks.length);
      if (!res.networks || !res.networks.length) toast("No networks found", "err");
    } catch (e) { toast(e.message, "err"); }
    finally { btn.disabled = false; btn.textContent = "Scan"; }
  });
  $("#wifi-scan-list").addEventListener("change", (e) => {
    if (e.target.value) $("#wifi-ssid").value = e.target.value;
  });
  $("#wifi-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ssid = $("#wifi-ssid").value.trim(), password = $("#wifi-pass").value;
    if (!ssid) return toast("Enter an SSID", "err");
    const btn = $("#btn-wifi-connect"), info = $("#wifi-info");
    btn.disabled = true; info.textContent = `Testing connection to “${ssid}”…`;
    try {
      await api("POST", "/wifi", { ssid, password });
      for (let i = 0; i < 20; i++) {
        await new Promise((r) => setTimeout(r, 800));
        const w = await api("GET", "/wifi");
        renderWifi(w);
        if (w.connect_state === "connected") {
          const url = `http://${w.ip}/`;
          info.innerHTML = `Connected! Open <a href="${url}" style="color:var(--accent)">${url}</a> or <a href="http://${w.mdns}/" style="color:var(--accent)">http://${w.mdns}/</a>`;
          toast("Wi-Fi connected", "ok");
          break;
        }
        if (w.connect_state === "failed") {
          info.textContent = w.last_error || "Could not connect — staying in hotspot mode.";
          toast("Wi-Fi connection failed", "err");
          break;
        }
      }
    } catch (err) {
      info.textContent = err.message; toast(err.message, "err");
    } finally { btn.disabled = false; }
  });
  $("#btn-wifi-forget").addEventListener("click", () => {
    if (!confirm("Clear saved Wi-Fi credentials and switch to hotspot mode?")) return;
    apiSafe("DELETE", "/wifi").then((w) => {
      if (w) { $("#wifi-ssid").value = ""; $("#wifi-pass").value = ""; $("#wifi-info").textContent = "Switched to hotspot mode."; renderWifi(w); }
    });
  });

  // ------------------------------------------------------------ boot
  buildDial();
  requestAnimationFrame(animate);
  fetch("/api/health").then((r) => r.json()).then((h) => { if (h.auth_required && !token) askToken(); loadWifi(); }).catch(() => {});
  connect();
})();

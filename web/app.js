(() => {
  "use strict";

  const state = {
    tab: "airfoil",
    cliPath: "",
    connectAddr: "",
    airfoil: {
      filename: "",
      datText: "",
      method: "midpoint",
      baseScB64: null,
      data: null,
      viewMode: "vector", // "vector" | "render"
      viewBox: { x: -10, y: -30, w: 120, h: 60 },
      baseBox: { x: -10, y: -30, w: 120, h: 60 },
      dragging: false,
      dragStart: null,
      renderUrl: null,
    },
    spline: {
      baseScB64: null,
      parsed: null,
      viewMode: "3d", // "3d" | "render"
      yaw: -0.68,
      pitch: 0.44,
      zoom: 1.0,
      dragging: false,
      lastMouse: null,
      renderUrl: null,
    },
  };

  const $ = (id) => document.getElementById(id);

  function debounce(fn, ms) {
    let t = null;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  }

  function showBanner(targetId, kind, text) {
    const el = $(targetId);
    if (!text) {
      el.className = "banner";
      el.textContent = "";
      return;
    }
    el.className = `banner show ${kind}`;
    el.textContent = text;
  }

  async function fileToBase64(file) {
    const buf = await file.arrayBuffer();
    let binary = "";
    const bytes = new Uint8Array(buf);
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // -------------------- CLI STATUS & SETTINGS --------------------

  function renderCliStatus(cli) {
    const dot = $("cli-status-dot");
    const txt = $("cli-status-text");
    if (cli && cli.found) {
      dot.className = "status-dot ok";
      txt.textContent = `${cli.version || "solidcraft-cli"} hazir`;
    } else {
      dot.className = "status-dot err";
      txt.textContent = "solidcraft-cli bulunamadi (Ayarlar)";
    }
  }

  async function fetchStatus() {
    try {
      const res = await fetch("/api/status");
      const json = await res.json();
      if (json.ok) {
        renderCliStatus(json.cli);
      }
    } catch {
      renderCliStatus({ found: false });
    }
  }

  $("btn-open-settings").addEventListener("click", () => {
    $("cfg-cli-path").value = state.cliPath;
    $("cfg-connect-addr").value = state.connectAddr;
    $("settings-modal").classList.add("open");
  });

  $("btn-close-settings").addEventListener("click", () => {
    $("settings-modal").classList.remove("open");
  });

  $("settings-modal").addEventListener("click", (e) => {
    if (e.target === $("settings-modal")) {
      $("settings-modal").classList.remove("open");
    }
  });

  $("btn-save-settings").addEventListener("click", async () => {
    state.cliPath = $("cfg-cli-path").value.trim();
    state.connectAddr = $("cfg-connect-addr").value.trim();
    try {
      const res = await fetch("/api/check-cli", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cli_path: state.cliPath }),
      });
      const json = await res.json();
      if (json.ok) {
        renderCliStatus(json.cli);
      }
    } catch {
      renderCliStatus({ found: false });
    }
    $("settings-modal").classList.remove("open");
  });

  // -------------------- MODE TABS --------------------

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      state.tab = target;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b.dataset.tab === target;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      $("workspace-airfoil").classList.toggle("hidden", target !== "airfoil");
      $("workspace-spline").classList.toggle("hidden", target !== "spline");
      if (target === "spline") {
        resizeSplineCanvas();
        drawSpline3D();
      }
    });
  });

  // ==================== AIRFOIL & CAMBERLINE ====================

  function getAirfoilPayload() {
    return {
      dat_text: state.airfoil.datText,
      filename: state.airfoil.filename || "airfoil.dat",
      chord: parseFloat($("af-chord").value) || 100,
      pivot: parseFloat($("af-pivot").value) || 0,
      at_x: parseFloat($("af-at-x").value) || 0,
      at_y: parseFloat($("af-at-y").value) || 0,
      angle: parseFloat($("af-angle").value) || 0,
      flip: $("af-flip").checked,
      plane: $("af-plane").value,
      method: state.airfoil.method,
      stations: parseInt($("af-stations").value, 10) || 41,
      spacing: $("af-spacing").value,
      x_start: parseFloat($("af-x-start").value) || 0,
      x_end: parseFloat($("af-x-end").value) || 100,
      curve_type: $("af-curve-type").value,
      chord_line: $("af-chord-line").checked,
      mark_max_camber: $("af-mark-max-camber").checked,
      airfoil_name: $("af-sketch-name").value.trim(),
      camber_name: $("af-camber-name").value.trim(),
      base_sc_b64: state.airfoil.baseScB64,
      cli_path: state.cliPath,
      connect_addr: state.connectAddr,
    };
  }

  function setAirfoilButtonsEnabled(enabled) {
    ["btn-af-live", "btn-af-sc", "btn-af-csv", "btn-af-png", "btn-af-json"].forEach((id) => {
      $(id).disabled = !enabled;
    });
  }

  function setAirfoilViewMode(mode) {
    state.airfoil.viewMode = mode;
    $("af-view-vector").classList.toggle("active", mode === "vector");
    $("af-view-render").classList.toggle("active", mode === "render");
    $("af-render-overlay").classList.toggle("hidden", mode !== "render" || !state.airfoil.renderUrl);
  }

  $("af-view-vector").addEventListener("click", () => setAirfoilViewMode("vector"));
  $("af-view-render").addEventListener("click", () => {
    if (state.airfoil.renderUrl) {
      setAirfoilViewMode("render");
    } else if (state.airfoil.datText) {
      triggerAirfoilPngRender();
    }
  });

  function updateMethodUI(method) {
    state.airfoil.method = method;
    $("btn-method-midpoint").classList.toggle("active", method === "midpoint");
    $("btn-method-medial").classList.toggle("active", method === "medial");
    $("method-hint").innerHTML =
      method === "midpoint"
        ? "Standart aerodinamik tanim: y<sub>c</sub>(x) = (y<sub>ust</sub> + y<sub>alt</sub>) / 2. Ayri sketch icine normal cizgi olarak cizilir."
        : "Ic teget cember (Medial Axis): ust ve alt yuzeye ayni anda teget cemberlerin merkezi. Kalin veya yuksek kamburluklu kesitler icin idealdir.";
    if (state.airfoil.datText) analyzeAirfoil();
  }

  $("btn-method-midpoint").addEventListener("click", () => updateMethodUI("midpoint"));
  $("btn-method-medial").addEventListener("click", () => updateMethodUI("medial"));

  // Sync stations range <-> number
  $("af-stations-range").addEventListener("input", () => {
    $("af-stations").value = $("af-stations-range").value;
    debouncedAnalyzeAirfoil();
  });
  $("af-stations").addEventListener("input", () => {
    const v = Math.max(5, Math.min(200, parseInt($("af-stations").value, 10) || 41));
    $("af-stations-range").value = String(v);
    debouncedAnalyzeAirfoil();
  });

  // Pivot quick presets
  document.querySelectorAll(".preset-btn[data-pivot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("af-pivot").value = btn.dataset.pivot;
      debouncedAnalyzeAirfoil();
    });
  });

  [
    "af-spacing",
    "af-curve-type",
    "af-x-start",
    "af-x-end",
    "af-chord-line",
    "af-mark-max-camber",
    "af-chord",
    "af-plane",
    "af-pivot",
    "af-at-x",
    "af-at-y",
    "af-angle",
    "af-flip",
  ].forEach((id) => {
    $(id).addEventListener("input", () => debouncedAnalyzeAirfoil());
    $(id).addEventListener("change", () => debouncedAnalyzeAirfoil());
  });

  $("af-base-sc").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    state.airfoil.baseScB64 = f ? await fileToBase64(f) : null;
  });

  async function loadAirfoilText(filename, text) {
    state.airfoil.filename = filename;
    state.airfoil.datText = text;
    state.airfoil.renderUrl = null;
    setAirfoilViewMode("vector");
    await analyzeAirfoil(true);
  }

  async function handleAirfoilFile(file) {
    if (!file) return;
    const text = await file.text();
    await loadAirfoilText(file.name, text);
  }

  $("airfoil-file-input").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) handleAirfoilFile(e.target.files[0]);
  });

  const afDrop = $("airfoil-dropzone");
  afDrop.addEventListener("dragover", (e) => {
    e.preventDefault();
    afDrop.classList.add("dragover");
  });
  afDrop.addEventListener("dragleave", () => afDrop.classList.remove("dragover"));
  afDrop.addEventListener("drop", (e) => {
    e.preventDefault();
    afDrop.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) handleAirfoilFile(e.dataTransfer.files[0]);
  });

  async function loadSampleAirfoil() {
    try {
      const res = await fetch("/api/sample/airfoil");
      const json = await res.json();
      if (!json.ok) throw new Error(json.error);
      await loadAirfoilText(json.filename, json.dat_text);
    } catch (err) {
      showBanner("airfoil-banner", "err", `Ornek yuklenemedi: ${err.message}`);
    }
  }

  $("btn-load-sample-airfoil").addEventListener("click", loadSampleAirfoil);
  $("btn-empty-load-sample").addEventListener("click", loadSampleAirfoil);

  async function analyzeAirfoil(resetZoom = false) {
    if (!state.airfoil.datText) return;
    showBanner("airfoil-banner", "", "");
    try {
      const res = await fetch("/api/airfoil/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getAirfoilPayload()),
      });
      const json = await res.json();
      if (!json.ok) throw new Error(json.error || "Analiz hatasi");

      state.airfoil.data = json;
      const s = json.summary;
      const badge = $("airfoil-file-badge");
      badge.className = "file-badge";
      badge.textContent = `${state.airfoil.filename} · ${s.dat_format.toUpperCase()} · ${s.source_points} nokta`;

      $("af-empty-stage").classList.add("hidden");
      setAirfoilButtonsEnabled(true);
      renderAirfoilSummary(json);
      renderAirfoilSvg(json, resetZoom);
    } catch (err) {
      showBanner("airfoil-banner", "err", err.message);
    }
  }

  const debouncedAnalyzeAirfoil = debounce(() => analyzeAirfoil(false), 120);

  function renderAirfoilSummary(data) {
    const s = data.summary;
    $("m-max-camber").textContent = `%${s.max_camber_pct.toFixed(3)} (${s.max_camber_mm.toFixed(2)} mm)`;
    $("m-max-camber-sub").textContent = `Konum: %${s.max_camber_x_pct.toFixed(2)} chord`;

    $("m-max-thick").textContent = `%${s.max_thickness_pct.toFixed(3)} (${s.max_thickness_mm.toFixed(2)} mm)`;
    $("m-max-thick-sub").textContent = `Konum: %${s.max_thickness_x_pct.toFixed(2)} chord`;

    $("m-arc-len").textContent = `${s.camberline_length_mm.toFixed(3)} mm`;
    $("m-te-gap").textContent = `TE Gap: %${s.te_gap_pct.toFixed(4)} (${s.te_gap_mm.toFixed(3)} mm)`;

    const leSign = s.le_angle_deg >= 0 ? "+" : "";
    const teSign = s.te_angle_deg >= 0 ? "+" : "";
    $("m-angles").textContent = `${leSign}${s.le_angle_deg.toFixed(2)}° / ${teSign}${s.te_angle_deg.toFixed(2)}°`;
    $("m-method-label").textContent =
      s.method === "midpoint"
        ? `Yontem: Midpoint (${s.stations} pt)`
        : `Yontem: Medial Axis (${s.stations} pt)`;

    const tbody = $("af-table-body");
    tbody.innerHTML = data.samples
      .map(
        (r) => `<tr>
          <td>${r.index}</td>
          <td>${r.x_norm.toFixed(5)}</td>
          <td>${r.y_norm.toFixed(5)}</td>
          <td>${r.t_norm.toFixed(5)}</td>
          <td>${r.x_mm.toFixed(3)}</td>
          <td>${r.y_mm.toFixed(3)}</td>
          <td>${r.t_mm.toFixed(3)}</td>
        </tr>`
      )
      .join("");
  }

  $("btn-toggle-af-table").addEventListener("click", () => {
    const wrap = $("af-table-wrap");
    const open = wrap.style.display === "none";
    wrap.style.display = open ? "block" : "none";
    $("btn-toggle-af-table").textContent = open
      ? "Camberline Noktalarini Gizle"
      : "Camberline Noktalarini Goster";
  });

  function applySvgViewBox() {
    const vb = state.airfoil.viewBox;
    $("af-svg").setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
  }

  function renderAirfoilSvg(data, resetZoom) {
    const svg = $("af-svg");
    const allPts = [...data.upper, ...data.lower, ...data.camber];
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const [x, y] of allPts) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }

    const spanX = Math.max(1e-3, maxX - minX);
    const spanY = Math.max(1e-3, maxY - minY);
    const padX = spanX * 0.14;
    const padY = Math.max(spanY * 0.42, spanX * 0.12);
    const base = {
      x: minX - padX,
      y: -(maxY + padY), // SVG y flipped
      w: spanX + 2 * padX,
      h: spanY + 2 * padY,
    };
    state.airfoil.baseBox = base;
    if (resetZoom || !state.airfoil.viewBox) {
      state.airfoil.viewBox = { ...base };
    }

    const strokeScale = Math.max(base.w, base.h) / 560;
    const toPath = (pts) =>
      pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(4)},${(-y).toFixed(4)}`).join(" ");

    const contourPts = [...data.upper, ...[...data.lower].reverse()];
    const contourD = toPath(contourPts) + " Z";
    const camberD = toPath(data.camber);
    const [[lx, ly], [tx, ty]] = data.chord_line;
    const [mcx, mcy] = data.max_camber_point;
    const [mtx, mty] = data.max_thickness_point;

    const axisLen = spanX * 0.12;
    const dotR = strokeScale * 3.1;

    svg.innerHTML = `
      <g>
        <line x1="${(minX - padX * 2).toFixed(2)}" y1="0" x2="${(maxX + padX * 2).toFixed(2)}" y2="0" stroke="#e4e1d8" stroke-width="${(strokeScale * 0.7).toFixed(4)}" />
        <line x1="0" y1="${(-(maxY + padY * 2)).toFixed(2)}" x2="0" y2="${(-(minY - padY * 2)).toFixed(2)}" stroke="#e4e1d8" stroke-width="${(strokeScale * 0.7).toFixed(4)}" />
        <line x1="0" y1="0" x2="${axisLen.toFixed(3)}" y2="0" stroke="#dc2626" stroke-width="${(strokeScale * 1.1).toFixed(4)}" />
        <line x1="0" y1="0" x2="0" y2="${(-axisLen).toFixed(3)}" stroke="#16a34a" stroke-width="${(strokeScale * 1.1).toFixed(4)}" />

        <line x1="${lx.toFixed(4)}" y1="${(-ly).toFixed(4)}" x2="${tx.toFixed(4)}" y2="${(-ty).toFixed(4)}"
              stroke="#94a3b8" stroke-width="${(strokeScale * 0.95).toFixed(4)}"
              stroke-dasharray="${(strokeScale * 3.2).toFixed(3)} ${(strokeScale * 2.2).toFixed(3)}" />

        <path d="${contourD}" fill="rgba(29, 78, 216, 0.05)" stroke="#151821"
              stroke-width="${(strokeScale * 1.55).toFixed(4)}" stroke-linejoin="round" />

        <path d="${camberD}" fill="none" stroke="#d9480f"
              stroke-width="${(strokeScale * 1.65).toFixed(4)}" stroke-linecap="round" stroke-linejoin="round" />

        ${data.camber
          .map(
            ([x, y]) =>
              `<circle cx="${x.toFixed(4)}" cy="${(-y).toFixed(4)}" r="${(strokeScale * 1.15).toFixed(4)}" fill="#d9480f" opacity="0.65" />`
          )
          .join("")}

        <circle cx="${mcx.toFixed(4)}" cy="${(-mcy).toFixed(4)}" r="${dotR.toFixed(4)}" fill="#d9480f" stroke="#ffffff" stroke-width="${(strokeScale * 1.0).toFixed(4)}" />
        <circle cx="${mtx.toFixed(4)}" cy="${(-mty).toFixed(4)}" r="${dotR.toFixed(4)}" fill="#1d4ed8" stroke="#ffffff" stroke-width="${(strokeScale * 1.0).toFixed(4)}" />
      </g>
    `;

    applySvgViewBox();
  }

  // SVG Pan & Zoom + Coordinate Readout
  const afSvg = $("af-svg");
  function svgScreenToWorld(clientX, clientY) {
    const rect = afSvg.getBoundingClientRect();
    const vb = state.airfoil.viewBox;
    const rx = (clientX - rect.left) / rect.width;
    const ry = (clientY - rect.top) / rect.height;
    return {
      x: vb.x + rx * vb.w,
      y: -(vb.y + ry * vb.h),
    };
  }

  afSvg.addEventListener("mousemove", (e) => {
    const w = svgScreenToWorld(e.clientX, e.clientY);
    $("af-coord-readout").textContent = `X: ${w.x.toFixed(2)} mm · Y: ${w.y.toFixed(2)} mm`;
    if (state.airfoil.dragging && state.airfoil.dragStart) {
      const rect = afSvg.getBoundingClientRect();
      const dx = ((e.clientX - state.airfoil.dragStart.cx) / rect.width) * state.airfoil.dragStart.vb.w;
      const dy = ((e.clientY - state.airfoil.dragStart.cy) / rect.height) * state.airfoil.dragStart.vb.h;
      state.airfoil.viewBox.x = state.airfoil.dragStart.vb.x - dx;
      state.airfoil.viewBox.y = state.airfoil.dragStart.vb.y - dy;
      applySvgViewBox();
    }
  });

  afSvg.addEventListener("mousedown", (e) => {
    state.airfoil.dragging = true;
    state.airfoil.dragStart = { cx: e.clientX, cy: e.clientY, vb: { ...state.airfoil.viewBox } };
  });
  window.addEventListener("mouseup", () => {
    state.airfoil.dragging = false;
    state.spline.dragging = false;
  });

  function zoomAirfoil(factor) {
    const vb = state.airfoil.viewBox;
    const cx = vb.x + vb.w / 2;
    const cy = vb.y + vb.h / 2;
    vb.w *= factor;
    vb.h *= factor;
    vb.x = cx - vb.w / 2;
    vb.y = cy - vb.h / 2;
    applySvgViewBox();
  }

  afSvg.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      zoomAirfoil(e.deltaY > 0 ? 1.15 : 0.87);
    },
    { passive: false }
  );

  $("af-zoom-in").addEventListener("click", () => zoomAirfoil(0.8));
  $("af-zoom-out").addEventListener("click", () => zoomAirfoil(1.25));
  $("af-zoom-reset").addEventListener("click", () => {
    state.airfoil.viewBox = { ...state.airfoil.baseBox };
    applySvgViewBox();
  });

  // Airfoil Actions (Export / Render / Live MCP)
  async function exportAirfoil(format, btnId) {
    const btn = $(btnId);
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Calisiyor...";
    showBanner("airfoil-banner", "", "");
    try {
      const payload = { ...getAirfoilPayload(), export_format: format };
      const res = await fetch("/api/airfoil/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ error: "Disa aktarma basarisiz" }));
        throw new Error(err.error);
      }
      const blob = await res.blob();
      if (format === "png") {
        if (state.airfoil.renderUrl) URL.revokeObjectURL(state.airfoil.renderUrl);
        state.airfoil.renderUrl = URL.createObjectURL(blob);
        $("af-render-img").src = state.airfoil.renderUrl;
        setAirfoilViewMode("render");
        showBanner("airfoil-banner", "ok", "SolidCraft gercek PNG onizlemesi olusturuldu.");
      } else {
        const disp = res.headers.get("Content-Disposition") || "";
        const m = disp.match(/filename="([^"]+)"/);
        const fname = m ? m[1] : `airfoil.${format}`;
        downloadBlob(blob, fname);
        showBanner("airfoil-banner", "ok", `Dosya indirildi: ${fname}`);
      }
    } catch (err) {
      showBanner("airfoil-banner", "err", err.message);
    } finally {
      btn.textContent = orig;
      btn.disabled = !state.airfoil.datText;
    }
  }

  function triggerAirfoilPngRender() {
    exportAirfoil("png", "btn-af-png");
  }

  $("btn-af-sc").addEventListener("click", () => exportAirfoil("sc", "btn-af-sc"));
  $("btn-af-csv").addEventListener("click", () => exportAirfoil("csv", "btn-af-csv"));
  $("btn-af-json").addEventListener("click", () => exportAirfoil("json", "btn-af-json"));
  $("btn-af-png").addEventListener("click", triggerAirfoilPngRender);

  $("btn-af-live").addEventListener("click", async () => {
    const btn = $("btn-af-live");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "SolidCraft'a gonderiliyor...";
    showBanner("airfoil-banner", "", "");
    try {
      const res = await fetch("/api/airfoil/live", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getAirfoilPayload()),
      });
      const json = await res.json();
      if (!json.ok) throw new Error(json.error);
      showBanner("airfoil-banner", "ok", json.message);
    } catch (err) {
      showBanner("airfoil-banner", "err", err.message);
    } finally {
      btn.textContent = orig;
      btn.disabled = !state.airfoil.datText;
    }
  });

  // ==================== 3B SPLINE ====================

  function getSplinePayload() {
    return {
      points_text: $("sp-points-text").value,
      type: $("sp-type").value,
      unit: $("sp-unit").value,
      name: $("sp-name").value.trim() || "Spline3D",
      closed: $("sp-closed").checked,
      mark_points: $("sp-mark-points").checked,
      keep_open: $("sp-keep-open").checked,
      skip_first_col: $("sp-skip-first").checked,
      base_sc_b64: state.spline.baseScB64,
      cli_path: state.cliPath,
      connect_addr: state.connectAddr,
    };
  }

  function setSplineButtonsEnabled(enabled) {
    ["btn-sp-live", "btn-sp-sc", "btn-sp-png", "btn-sp-json"].forEach((id) => {
      $(id).disabled = !enabled;
    });
  }

  function setSplineViewMode(mode) {
    state.spline.viewMode = mode;
    $("sp-view-3d").classList.toggle("active", mode === "3d");
    $("sp-view-render").classList.toggle("active", mode === "render");
    $("sp-render-overlay").classList.toggle("hidden", mode !== "render" || !state.spline.renderUrl);
  }

  $("sp-view-3d").addEventListener("click", () => setSplineViewMode("3d"));
  $("sp-view-render").addEventListener("click", () => {
    if (state.spline.renderUrl) {
      setSplineViewMode("render");
    } else if (state.spline.parsed) {
      exportSpline("png", "btn-sp-png");
    }
  });

  async function parseSplineLive() {
    const raw = $("sp-points-text").value.trim();
    if (!raw) {
      state.spline.parsed = null;
      $("sp-count-label").textContent = "0 nokta";
      $("sp-table-body").innerHTML = "";
      $("sp-warn-text").textContent = "";
      setSplineButtonsEnabled(false);
      drawSpline3D();
      return;
    }

    showBanner("spline-banner", "", "");
    try {
      const res = await fetch("/api/spline/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getSplinePayload()),
      });
      const json = await res.json();
      if (!json.ok) throw new Error(json.error);

      state.spline.parsed = json;
      $("sp-count-label").textContent = `${json.count} nokta`;
      $("sp-warn-text").textContent = (json.warnings || []).join(" ");
      setSplineButtonsEnabled(true);

      const bb = json.bbox;
      $("sp-bbox-readout").textContent =
        `X[${bb.min[0].toFixed(1)}..${bb.max[0].toFixed(1)}] Y[${bb.min[1].toFixed(1)}..${bb.max[1].toFixed(1)}] Z[${bb.min[2].toFixed(1)}..${bb.max[2].toFixed(1)}]`;

      $("sp-table-body").innerHTML = json.points_mm
        .map(
          (p, i) => `<tr>
            <td>${i + 1}</td>
            <td>${p[0].toFixed(3)}</td>
            <td>${p[1].toFixed(3)}</td>
            <td>${p[2].toFixed(3)}</td>
          </tr>`
        )
        .join("");

      drawSpline3D();
    } catch (err) {
      state.spline.parsed = null;
      setSplineButtonsEnabled(false);
      showBanner("spline-banner", "err", err.message);
      drawSpline3D();
    }
  }

  const debouncedParseSpline = debounce(parseSplineLive, 150);

  ["sp-points-text", "sp-type", "sp-unit", "sp-name", "sp-closed", "sp-mark-points", "sp-keep-open", "sp-skip-first"].forEach(
    (id) => {
      $(id).addEventListener("input", debouncedParseSpline);
      $(id).addEventListener("change", debouncedParseSpline);
    }
  );

  $("sp-base-sc").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    state.spline.baseScB64 = f ? await fileToBase64(f) : null;
  });

  async function handleSplineFile(file) {
    if (!file) return;
    $("sp-points-text").value = await file.text();
    state.spline.renderUrl = null;
    setSplineViewMode("3d");
    parseSplineLive();
  }

  $("spline-file-input").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) handleSplineFile(e.target.files[0]);
  });

  const spDrop = $("spline-dropzone");
  spDrop.addEventListener("dragover", (e) => {
    e.preventDefault();
    spDrop.classList.add("dragover");
  });
  spDrop.addEventListener("dragleave", () => spDrop.classList.remove("dragover"));
  spDrop.addEventListener("drop", (e) => {
    e.preventDefault();
    spDrop.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) handleSplineFile(e.dataTransfer.files[0]);
  });

  $("btn-load-sample-points").addEventListener("click", async () => {
    try {
      const res = await fetch("/api/sample/points");
      const json = await res.json();
      if (!json.ok) throw new Error(json.error);
      $("sp-points-text").value = json.points_text.trim();
      state.spline.renderUrl = null;
      setSplineViewMode("3d");
      parseSplineLive();
    } catch (err) {
      showBanner("spline-banner", "err", err.message);
    }
  });

  // 3D Orbit Canvas Renderer (pure HTML5 Canvas, Z-up matching SolidCraft)
  const spCanvas = $("sp-canvas");
  const spCtx = spCanvas.getContext("2d");

  function resizeSplineCanvas() {
    const rect = spCanvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    spCanvas.width = Math.max(1, Math.floor(rect.width * dpr));
    spCanvas.height = Math.max(1, Math.floor(rect.height * dpr));
    spCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function catmullRom3D(pts, segs = 14) {
    if (pts.length < 3) return pts;
    const out = [];
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(0, i - 1)];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[Math.min(pts.length - 1, i + 2)];
      for (let s = 0; s < segs; s++) {
        const t = s / segs;
        const t2 = t * t;
        const t3 = t2 * t;
        const pt = [0, 1, 2].map(
          (k) =>
            0.5 *
            (2 * p1[k] +
              (-p0[k] + p2[k]) * t +
              (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2 +
              (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3)
        );
        out.push(pt);
      }
    }
    out.push(pts[pts.length - 1]);
    return out;
  }

  function drawSpline3D() {
    resizeSplineCanvas();
    const w = spCanvas.clientWidth;
    const h = spCanvas.clientHeight;
    spCtx.clearRect(0, 0, w, h);

    const parsed = state.spline.parsed;
    if (!parsed || !parsed.points_mm.length) {
      spCtx.fillStyle = "#7a8294";
      spCtx.font = "500 13px Inter, sans-serif";
      spCtx.textAlign = "center";
      spCtx.fillText("3B onizleme icin sol taraftan nokta listesi girin", w / 2, h / 2);
      return;
    }

    const pts = parsed.points_mm;
    const bb = parsed.bbox;
    const cx = 0.5 * (bb.min[0] + bb.max[0]);
    const cy = 0.5 * (bb.min[1] + bb.max[1]);
    const cz = 0.5 * (bb.min[2] + bb.max[2]);
    const span = Math.max(
      1,
      Math.hypot(bb.max[0] - bb.min[0], bb.max[1] - bb.min[1], bb.max[2] - bb.min[2])
    );

    const scale = (Math.min(w, h) * 0.42 * state.spline.zoom) / (span * 0.55);
    const cyaw = Math.cos(state.spline.yaw);
    const syaw = Math.sin(state.spline.yaw);
    const cpitch = Math.cos(state.spline.pitch);
    const spitch = Math.sin(state.spline.pitch);

    function project(p) {
      const dx = p[0] - cx;
      const dy = p[1] - cy;
      const dz = p[2] - cz;
      // Z-up rotation
      const x1 = dx * cyaw - dy * syaw;
      const y1 = dx * syaw + dy * cyaw;
      const z1 = dz;
      const y2 = y1 * spitch + z1 * cpitch;
      return [w / 2 + x1 * scale, h / 2 - y2 * scale];
    }

    // Draw world axes at origin
    const axLen = span * 0.25;
    const o = project([0, 0, 0]);
    [
      { pt: [axLen, 0, 0], color: "#dc2626", label: "X" },
      { pt: [0, axLen, 0], color: "#16a34a", label: "Y" },
      { pt: [0, 0, axLen], color: "#2563eb", label: "Z" },
    ].forEach((ax) => {
      const end = project(ax.pt);
      spCtx.beginPath();
      spCtx.moveTo(o[0], o[1]);
      spCtx.lineTo(end[0], end[1]);
      spCtx.strokeStyle = ax.color;
      spCtx.lineWidth = 1.6;
      spCtx.stroke();
      spCtx.fillStyle = ax.color;
      spCtx.font = "600 11px JetBrains Mono, monospace";
      spCtx.fillText(ax.label, end[0] + 4, end[1] + 4);
    });

    // Draw dashed control polygon if control spline
    const modeType = $("sp-type").value;
    if (modeType !== "line") {
      spCtx.beginPath();
      pts.forEach((p, idx) => {
        const [sx, sy] = project(p);
        if (idx === 0) spCtx.moveTo(sx, sy);
        else spCtx.lineTo(sx, sy);
      });
      spCtx.strokeStyle = "rgba(148, 163, 184, 0.55)";
      spCtx.setLineDash([4, 4]);
      spCtx.lineWidth = 1;
      spCtx.stroke();
      spCtx.setLineDash([]);
    }

    // Draw curve
    const curvePts = modeType === "line" ? pts : catmullRom3D(pts, 14);
    spCtx.beginPath();
    curvePts.forEach((p, idx) => {
      const [sx, sy] = project(p);
      if (idx === 0) spCtx.moveTo(sx, sy);
      else spCtx.lineTo(sx, sy);
    });
    spCtx.strokeStyle = "#151821";
    spCtx.lineWidth = 2.2;
    spCtx.lineJoin = "round";
    spCtx.lineCap = "round";
    spCtx.stroke();

    // Draw numbered points in exact order
    pts.forEach((p, idx) => {
      const [sx, sy] = project(p);
      spCtx.beginPath();
      spCtx.arc(sx, sy, 4, 0, Math.PI * 2);
      spCtx.fillStyle = idx === 0 ? "#0f766e" : idx === pts.length - 1 ? "#d9480f" : "#1d4ed8";
      spCtx.fill();
      spCtx.strokeStyle = "#ffffff";
      spCtx.lineWidth = 1.4;
      spCtx.stroke();

      if (pts.length <= 40) {
        spCtx.fillStyle = "#4e5666";
        spCtx.font = "600 10.5px JetBrains Mono, monospace";
        spCtx.fillText(String(idx + 1), sx + 6, sy - 5);
      }
    });
  }

  spCanvas.addEventListener("mousedown", (e) => {
    state.spline.dragging = true;
    state.spline.lastMouse = { x: e.clientX, y: e.clientY };
  });

  window.addEventListener("mousemove", (e) => {
    if (!state.spline.dragging || !state.spline.lastMouse) return;
    const dx = e.clientX - state.spline.lastMouse.x;
    const dy = e.clientY - state.spline.lastMouse.y;
    state.spline.lastMouse = { x: e.clientX, y: e.clientY };
    state.spline.yaw += dx * 0.008;
    state.spline.pitch = Math.max(-1.45, Math.min(1.45, state.spline.pitch + dy * 0.008));
    drawSpline3D();
  });

  spCanvas.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      state.spline.zoom = Math.max(0.25, Math.min(4.0, state.spline.zoom * (e.deltaY > 0 ? 0.9 : 1.1)));
      drawSpline3D();
    },
    { passive: false }
  );

  $("sp-orbit-reset").addEventListener("click", () => {
    state.spline.yaw = -0.68;
    state.spline.pitch = 0.44;
    state.spline.zoom = 1.0;
    drawSpline3D();
  });

  async function exportSpline(format, btnId) {
    const btn = $(btnId);
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Calisiyor...";
    showBanner("spline-banner", "", "");
    try {
      const payload = { ...getSplinePayload(), export_format: format };
      const res = await fetch("/api/spline/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ error: "Disa aktarma basarisiz" }));
        throw new Error(err.error);
      }
      const blob = await res.blob();
      if (format === "png") {
        if (state.spline.renderUrl) URL.revokeObjectURL(state.spline.renderUrl);
        state.spline.renderUrl = URL.createObjectURL(blob);
        $("sp-render-img").src = state.spline.renderUrl;
        setSplineViewMode("render");
        showBanner("spline-banner", "ok", "SolidCraft gercek 3B PNG onizlemesi olusturuldu.");
      } else {
        const disp = res.headers.get("Content-Disposition") || "";
        const m = disp.match(/filename="([^"]+)"/);
        const fname = m ? m[1] : `spline_3d.${format}`;
        downloadBlob(blob, fname);
        showBanner("spline-banner", "ok", `Dosya indirildi: ${fname}`);
      }
    } catch (err) {
      showBanner("spline-banner", "err", err.message);
    } finally {
      btn.textContent = orig;
      btn.disabled = !state.spline.parsed;
    }
  }

  $("btn-sp-sc").addEventListener("click", () => exportSpline("sc", "btn-sp-sc"));
  $("btn-sp-json").addEventListener("click", () => exportSpline("json", "btn-sp-json"));
  $("btn-sp-png").addEventListener("click", () => exportSpline("png", "btn-sp-png"));

  $("btn-sp-live").addEventListener("click", async () => {
    const btn = $("btn-sp-live");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "SolidCraft'a gonderiliyor...";
    showBanner("spline-banner", "", "");
    try {
      const res = await fetch("/api/spline/live", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getSplinePayload()),
      });
      const json = await res.json();
      if (!json.ok) throw new Error(json.error);
      showBanner("spline-banner", "ok", json.message);
    } catch (err) {
      showBanner("spline-banner", "err", err.message);
    } finally {
      btn.textContent = orig;
      btn.disabled = !state.spline.parsed;
    }
  });

  window.addEventListener("resize", () => {
    if (state.tab === "spline") drawSpline3D();
  });

  // Boot: detect CLI and auto-load sample NACA 3515 + sample points for instant preview
  fetchStatus();
  loadSampleAirfoil();
  $("sp-points-text").value = "1 3 5\n2 4 6\n4 3 8\n5 2 9\n6 3 10\n9 5 6";
  parseSplineLive();
})();

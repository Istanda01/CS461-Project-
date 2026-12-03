(() => {
  const CLASS_COLORS = {
    D00: "#2563EB",
    D10: "#D97706",
    D20: "#7C3AED",
    D40: "#DC2626",
  };
  const CLASS_NAMES_TH = {
    D00: "รอยแตกตามยาว",
    D10: "รอยแตกตามขวาง",
    D20: "รอยแตกหนังจระเข้",
    D40: "หลุมบ่อ",
  };
  const CLASSES = ["D00", "D10", "D20", "D40"];
  const SEVERITY_ORDER = ["D40", "D20", "D10", "D00"];
  const SEVERITY_PRIORITY = { D40: 0, D20: 1, D10: 2, D00: 3 };

  const state = {
    modelInfo: null,
    sampleSets: [],
    inspectMode: "upload",
    queue: [], // { id, name, file, url, width, height, actual, collection, sampleFile, cropped }
    inspectResults: [],
    inspectErrors: [],
    inspectFilter: "ALL",
    cropTargetId: null,
    cropResultId: null,
    cropMode: "queue",
    cropImg: null,
    cropRect: null, // { x, y, w, h } in natural image pixels
    cropDragging: false,
    cropStart: null,
    survey: null,
    surveyStep: 1,
    selectedReviewKey: null,
    confirmChoice: null,
    master: null,
    masterClassFilter: "ALL",
    inspectScreen: "welcome",
    isViewerMode: window.location.pathname === "/view",
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function toast(msg, type = "info") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("#toast-root").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, options);
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        detail = body.detail || detail;
      } catch {}
      throw new Error(detail);
    }
    return res.json();
  }

  // ---- Navigation Tabs ----
  function switchMainTab(target) {
    $$(".nav-tab").forEach((b) => {
      const active = b.dataset.tab === target;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
    $("#nav-tools").classList.add("hidden");
    $("#btn-tools-menu").setAttribute("aria-expanded", "false");
    if (target === "master") loadMasterReport();
  }

  $$(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchMainTab(btn.dataset.tab));
  });

  function showInspectScreen(screen) {
    state.inspectScreen = screen;
    const activeId = {
      welcome: "inspect-welcome",
      select: "inspect-select",
      results: "inspect-results-screen",
    }[screen];
    $$("#tab-inspect .inspect-screen").forEach((panel) => {
      const active = panel.id === activeId;
      panel.classList.toggle("active", active);
      panel.setAttribute("aria-hidden", active ? "false" : "true");
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  $("#btn-tools-menu").addEventListener("click", () => {
    const menu = $("#nav-tools");
    menu.classList.toggle("hidden");
    const isOpen = !menu.classList.contains("hidden");
    $("#btn-tools-menu").setAttribute("aria-expanded", String(isOpen));
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest(".tools-menu")) return;
    $("#nav-tools").classList.add("hidden");
    $("#btn-tools-menu").setAttribute("aria-expanded", "false");
  });

  $("#btn-home").addEventListener("click", () => {
    if (state.isViewerMode) {
      switchMainTab("master");
      return;
    }
    switchMainTab("inspect");
    showInspectScreen("welcome");
  });

  $("#btn-start-inspection").addEventListener("click", () => showInspectScreen("select"));
  $("#btn-back-welcome").addEventListener("click", () => showInspectScreen("welcome"));
  $("#btn-back-to-images").addEventListener("click", () => showInspectScreen("select"));
  $("#btn-results-back").addEventListener("click", () => showInspectScreen("select"));

  function clearInspection() {
    state.queue.forEach((q) => URL.revokeObjectURL(q.url));
    state.queue = [];
    state.inspectResults = [];
    state.inspectErrors = [];
    state.inspectFilter = "ALL";
    renderQueue();
    renderInspectResults();
  }

  $("#btn-start-over").addEventListener("click", () => {
    clearInspection();
    switchInspectMode("upload");
    showInspectScreen("select");
  });

  // ---- Load Initial Metadata & Samples ----
  async function init() {
    try {
      if (state.isViewerMode) {
        $$(".nav-tab").forEach((b) => {
          if (b.dataset.tab === "survey") b.classList.add("hidden");
        });
        $("#master-merge-label").classList.add("hidden");
        $("#master-action-col").classList.add("hidden");
        switchMainTab("master");
      } else {
        showInspectScreen("welcome");
      }
      const [info, samples, master] = await Promise.all([
        apiJson("/api/model-info"),
        apiJson("/api/samples"),
        apiJson("/api/master"),
      ]);
      state.modelInfo = info;
      state.sampleSets = samples.sets || [];
      state.master = master;
      renderGuide();
      renderSampleControls();
      renderMaster();
    } catch (err) {
      toast("โหลดข้อมูลระบบไม่สำเร็จ: " + err.message, "error");
    }
  }

  // ---- TAB 1: IMAGE INSPECTION + CROPPER ----
  $("#btn-mode-upload").addEventListener("click", () => switchInspectMode("upload"));
  $("#btn-mode-sample").addEventListener("click", () => switchInspectMode("sample"));

  function switchInspectMode(mode) {
    state.inspectMode = mode;
    $("#btn-mode-upload").classList.toggle("active", mode === "upload");
    $("#btn-mode-sample").classList.toggle("active", mode === "sample");
    $("#panel-upload").classList.toggle("hidden", mode !== "upload");
    $("#panel-sample").classList.toggle("hidden", mode !== "sample");
  }

  function renderSampleControls() {
    const sel = $("#sample-set-select");
    sel.innerHTML = state.sampleSets
      .map((s) => `<option value="${esc(s.key)}">${esc(s.label)}</option>`)
      .join("");
    sel.addEventListener("change", renderSampleGallery);
    renderSampleGallery();
  }

  function renderSampleGallery() {
    const key = $("#sample-set-select").value;
    const set = state.sampleSets.find((s) => s.key === key) || state.sampleSets[0];
    if (!set) return;
    $("#sample-set-desc").textContent = set.description;
    const gal = $("#sample-gallery");
    gal.innerHTML = set.items
      .map(
        (item, idx) => `
      <button type="button" class="sample-tile" data-idx="${idx}" title="คลิกเพื่อเลือก ${esc(item.file)}">
        <img src="${esc(item.url)}" alt="${esc(item.file)}" loading="lazy" />
        <span>#${idx + 1} · ${esc(item.file)}</span>
      </button>`
      )
      .join("");

    gal.querySelectorAll(".sample-tile").forEach((tile) => {
      tile.addEventListener("click", async () => {
        const item = set.items[Number(tile.dataset.idx)];
        await addSampleToQueue(item);
      });
    });
  }

  async function addSampleToQueue(item) {
    try {
      const res = await fetch(item.url);
      const blob = await res.blob();
      const file = new File([blob], item.file, { type: blob.type || "image/jpeg" });
      await addFilesToQueue([file], { actual: item.true_class, collection: item.collection, sampleFile: item.file });
      toast(`เพิ่มภาพตัวอย่าง ${item.file} แล้ว`, "success");
    } catch (err) {
      toast("โหลดภาพตัวอย่างไม่สำเร็จ: " + err.message, "error");
    }
  }

  function readImageDims(url) {
    return new Promise((resolve) => {
      const im = new Image();
      im.onload = () => resolve({ width: im.naturalWidth, height: im.naturalHeight });
      im.onerror = () => resolve({ width: 0, height: 0 });
      im.src = url;
    });
  }

  async function addFilesToQueue(fileList, extra = {}) {
    const incoming = Array.from(fileList || []).filter((f) => {
      const n = (f.name || "").toLowerCase();
      return /\.(jpe?g|png)$/i.test(n) || f.type === "image/jpeg" || f.type === "image/png";
    });
    if (!incoming.length) {
      if ((fileList || []).length) toast("ไม่พบไฟล์ภาพ JPG หรือ PNG", "error");
      return;
    }
    const readDims = incoming.length <= 60;
    for (const file of incoming) {
      const url = URL.createObjectURL(file);
      const dims = readDims ? await readImageDims(url) : { width: 0, height: 0 };
      const relName = file.webkitRelativePath ? file.webkitRelativePath : file.name;
      state.queue.push({
        id: crypto.randomUUID ? crypto.randomUUID() : String(Math.random()),
        name: relName,
        file,
        url,
        width: dims.width,
        height: dims.height,
        actual: extra.actual || null,
        collection: extra.collection || null,
        sampleFile: extra.sampleFile || null,
        cropped: false,
      });
    }
    renderQueue();
  }

  async function readEntryFiles(entry, prefix = "") {
    if (entry.isFile) {
      return new Promise((resolve) => {
        entry.file(
          (file) => {
            if (prefix && !file.webkitRelativePath) {
              Object.defineProperty(file, "_relPath", { value: prefix + file.name });
            }
            resolve([file]);
          },
          () => resolve([])
        );
      });
    }
    if (entry.isDirectory) {
      const reader = entry.createReader();
      const allEntries = [];
      while (true) {
        const batch = await new Promise((resolve) => reader.readEntries(resolve, () => resolve([])));
        if (!batch.length) break;
        allEntries.push(...batch);
      }
      const nested = await Promise.all(allEntries.map((e) => readEntryFiles(e, `${prefix}${entry.name}/`)));
      return nested.flat();
    }
    return [];
  }

  async function extractDroppedFiles(dataTransfer) {
    const items = Array.from(dataTransfer.items || []);
    if (items.length && typeof items[0].webkitGetAsEntry === "function") {
      const entries = items.map((i) => i.webkitGetAsEntry()).filter(Boolean);
      const nested = await Promise.all(entries.map((e) => readEntryFiles(e)));
      return nested.flat();
    }
    return Array.from(dataTransfer.files || []);
  }

  const dropzone = $("#dropzone");
  const fileInput = $("#file-input");
  const folderInput = $("#folder-input");

  $("#btn-pick-files").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  $("#btn-pick-folder").addEventListener("click", (e) => {
    e.stopPropagation();
    folderInput.click();
  });
  dropzone.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    fileInput.click();
  });

  fileInput.addEventListener("change", (e) => {
    addFilesToQueue(e.target.files);
    fileInput.value = "";
  });
  folderInput.addEventListener("change", async (e) => {
    const before = state.queue.length;
    await addFilesToQueue(e.target.files);
    const added = state.queue.length - before;
    if (added > 0) toast(`เพิ่มภาพจากโฟลเดอร์ ${added} ภาพ`, "success");
    folderInput.value = "";
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const before = state.queue.length;
    const files = await extractDroppedFiles(e.dataTransfer);
    await addFilesToQueue(files);
    const added = state.queue.length - before;
    if (added > 0) toast(`เพิ่ม ${added} ภาพแล้ว`, "success");
  });

  $("#btn-clear-queue").addEventListener("click", () => {
    clearInspection();
  });

  function renderQueue() {
    const sec = $("#queue-section");
    const list = $("#queue-list");
    $("#inspect-preview-placeholder").classList.toggle("hidden", state.queue.length > 0);
    $("#queue-title").textContent = `ภาพที่เลือก (${state.queue.length})`;
    $("#btn-analyze-images").disabled = state.queue.length === 0;
    sec.classList.toggle("hidden", state.queue.length === 0);
    if (!state.queue.length) {
      list.innerHTML = "";
      return;
    }
    const maxShow = 100;
    const visible = state.queue.slice(0, maxShow);
    const extraNote =
      state.queue.length > maxShow
        ? `<div class="muted small" style="padding:6px 4px">แสดง ${maxShow} รายการแรก จากทั้งหมด ${state.queue.length} ภาพ (ระบบจะวิเคราะห์ครบทุกภาพ)</div>`
        : "";
    list.innerHTML =
      visible
        .map(
          (q) => `
      <div class="queue-item">
        <img src="${esc(q.url)}" alt="${esc(q.name)}" loading="lazy" />
        <div class="queue-meta">
          <div class="queue-name">${esc(q.file._relPath || q.name)} ${q.cropped ? '<span class="badge badge-ok">ครอบแล้ว</span>' : ""}</div>
          <div class="queue-sub">${q.width && q.height ? `${q.width} × ${q.height} px` : "พร้อมวิเคราะห์"}</div>
        </div>
        <div class="btn-group">
          <button class="btn btn-outline btn-sm" type="button" data-crop="${esc(q.id)}">ครอบตัด</button>
          <button class="btn btn-ghost btn-sm" type="button" data-remove="${esc(q.id)}">ลบ</button>
        </div>
      </div>`
        )
        .join("") + extraNote;

    list.querySelectorAll("[data-crop]").forEach((btn) =>
      btn.addEventListener("click", () => openCropper(btn.dataset.crop))
    );
    list.querySelectorAll("[data-remove]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const idx = state.queue.findIndex((x) => x.id === btn.dataset.remove);
        if (idx >= 0) {
          URL.revokeObjectURL(state.queue[idx].url);
          state.queue.splice(idx, 1);
          renderQueue();
        }
      })
    );
  }

  // ---- Cropper Modal ----
  function loadCropImageFromUrl(url) {
    state.cropRect = null;
    const im = new Image();
    im.onload = () => {
      state.cropImg = im;
      const canvas = $("#crop-canvas");
      canvas.width = im.naturalWidth;
      canvas.height = im.naturalHeight;
      drawCropCanvas();
      updateCropDims();
      $("#crop-modal").classList.remove("hidden");
    };
    im.src = url;
  }

  function openCropper(id) {
    const item = state.queue.find((q) => q.id === id);
    if (!item) return;
    state.cropMode = "queue";
    state.cropTargetId = id;
    state.cropResultId = null;
    $("#crop-delete").classList.add("hidden");
    $("#crop-apply").classList.remove("hidden");
    $("#crop-analyze").textContent = "ครอบและวิเคราะห์ทันที";
    loadCropImageFromUrl(item.url);
  }

  function openResultCropper(resultId) {
    const resItem = state.inspectResults.find((r) => r.resultId === resultId);
    if (!resItem) return;
    state.cropMode = "result";
    state.cropResultId = resultId;
    state.cropTargetId = resItem.queueId || null;
    $("#crop-delete").classList.remove("hidden");
    $("#crop-apply").classList.add("hidden");
    $("#crop-analyze").textContent = "ครอบและวิเคราะห์ภาพนี้ใหม่";
    loadCropImageFromUrl(resItem.previewUrl);
  }

  function drawCropCanvas() {
    const canvas = $("#crop-canvas");
    const ctx = canvas.getContext("2d");
    const im = state.cropImg;
    if (!im) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(im, 0, 0);
    if (state.cropRect && state.cropRect.w > 2 && state.cropRect.h > 2) {
      const { x, y, w, h } = state.cropRect;
      ctx.save();
      ctx.fillStyle = "rgba(0,0,0,0.52)";
      ctx.beginPath();
      ctx.rect(0, 0, canvas.width, canvas.height);
      ctx.rect(x, y, w, h);
      ctx.fill("evenodd");
      ctx.strokeStyle = "#14b8a6";
      ctx.lineWidth = Math.max(2, canvas.width / 250);
      ctx.strokeRect(x, y, w, h);
      ctx.restore();
    }
  }

  function canvasPoint(ev) {
    const canvas = $("#crop-canvas");
    const rect = canvas.getBoundingClientRect();
    const x = ((ev.clientX - rect.left) / rect.width) * canvas.width;
    const y = ((ev.clientY - rect.top) / rect.height) * canvas.height;
    return {
      x: Math.max(0, Math.min(canvas.width, x)),
      y: Math.max(0, Math.min(canvas.height, y)),
    };
  }

  function updateCropDims() {
    const r = state.cropRect;
    if (!r || r.w < 5 || r.h < 5) {
      $("#crop-dims").textContent = "ยังไม่ได้ลากกรอบ (จะใช้ภาพทั้งหมด)";
      return;
    }
    const w = Math.round(r.w);
    const h = Math.round(r.h);
    const warn = w < 50 || h < 50 ? " • ⚠️ ขนาดเล็กกว่า 50 px อาจลดความแม่นยำ" : "";
    $("#crop-dims").textContent = `ขนาดที่เลือก: ${w} × ${h} พิกเซล${warn}`;
  }

  const cropCanvas = $("#crop-canvas");
  cropCanvas.addEventListener("pointerdown", (e) => {
    cropCanvas.setPointerCapture(e.pointerId);
    state.cropDragging = true;
    state.cropStart = canvasPoint(e);
    state.cropRect = { x: state.cropStart.x, y: state.cropStart.y, w: 0, h: 0 };
  });
  cropCanvas.addEventListener("pointermove", (e) => {
    if (!state.cropDragging || !state.cropStart) return;
    const p = canvasPoint(e);
    state.cropRect = {
      x: Math.min(state.cropStart.x, p.x),
      y: Math.min(state.cropStart.y, p.y),
      w: Math.abs(p.x - state.cropStart.x),
      h: Math.abs(p.y - state.cropStart.y),
    };
    drawCropCanvas();
    updateCropDims();
  });
  cropCanvas.addEventListener("pointerup", () => {
    state.cropDragging = false;
    updateCropDims();
  });

  $("#crop-reset").addEventListener("click", () => {
    state.cropRect = null;
    drawCropCanvas();
    updateCropDims();
  });
  $("#crop-close").addEventListener("click", () => $("#crop-modal").classList.add("hidden"));

  async function buildCroppedFile(baseName) {
    const r = state.cropRect;
    if (!state.cropImg || !r || r.w < 8 || r.h < 8) return null;
    const sx = Math.round(r.x);
    const sy = Math.round(r.y);
    const sw = Math.round(r.w);
    const sh = Math.round(r.h);
    const out = document.createElement("canvas");
    out.width = sw;
    out.height = sh;
    out.getContext("2d").drawImage(state.cropImg, sx, sy, sw, sh, 0, 0, sw, sh);
    const blob = await new Promise((res) => out.toBlob(res, "image/png"));
    const cleanBase = String(baseName || "image").replace(/\.[^.]+$/, "");
    const file = new File([blob], `${cleanBase}_crop.png`, { type: "image/png" });
    return { file, sw, sh };
  }

  async function commitQueueCrop() {
    const item = state.queue.find((q) => q.id === state.cropTargetId);
    if (!item || !state.cropImg) return;
    const cropped = await buildCroppedFile(item.name);
    if (cropped) {
      URL.revokeObjectURL(item.url);
      item.file = cropped.file;
      item.name = cropped.file.name;
      item.url = URL.createObjectURL(cropped.file);
      item.width = cropped.sw;
      item.height = cropped.sh;
      item.cropped = true;
      item.sampleFile = null;
      renderQueue();
      toast(`ครอบตัดเป็น ${cropped.sw} × ${cropped.sh} px แล้ว`, "success");
    }
    $("#crop-modal").classList.add("hidden");
  }

  async function reanalyzeSingleResult() {
    const resItem = state.inspectResults.find((r) => r.resultId === state.cropResultId);
    if (!resItem) return;
    const btn = $("#crop-analyze");
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "กำลังวิเคราะห์...";
    try {
      const cropped = await buildCroppedFile(resItem.name);
      let targetFile = resItem.file;
      let newPreview = resItem.previewUrl;
      let newName = resItem.name;
      if (cropped) {
        targetFile = cropped.file;
        newName = cropped.file.name;
        newPreview = URL.createObjectURL(cropped.file);
        const qItem = state.queue.find((q) => q.id === resItem.queueId);
        if (qItem) {
          URL.revokeObjectURL(qItem.url);
          qItem.file = cropped.file;
          qItem.name = cropped.file.name;
          qItem.url = newPreview;
          qItem.width = cropped.sw;
          qItem.height = cropped.sh;
          qItem.cropped = true;
          qItem.sampleFile = null;
          renderQueue();
        }
      }
      const fd = new FormData();
      fd.append("images", targetFile, newName);
      const data = await apiJson("/api/predict", { method: "POST", body: fd });
      if (data.results && data.results[0]) {
        const updated = data.results[0];
        Object.assign(resItem, updated, {
          name: newName,
          file: targetFile,
          previewUrl: newPreview,
        });
        sortInspectResults();
        renderInspectResults();
        toast(`อัปเดตผล: ${updated.class_name_th} (${(updated.confidence * 100).toFixed(1)}%)`, "success");
      }
      $("#crop-modal").classList.add("hidden");
    } catch (err) {
      toast("วิเคราะห์ใหม่ไม่สำเร็จ: " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  }

  $("#crop-delete").addEventListener("click", () => {
    if (state.cropMode !== "result" || !state.cropResultId) return;
    const idx = state.inspectResults.findIndex((r) => r.resultId === state.cropResultId);
    if (idx >= 0) {
      const removed = state.inspectResults[idx];
      state.inspectResults.splice(idx, 1);
      if (removed.queueId) {
        const qIdx = state.queue.findIndex((q) => q.id === removed.queueId);
        if (qIdx >= 0) {
          URL.revokeObjectURL(state.queue[qIdx].url);
          state.queue.splice(qIdx, 1);
          renderQueue();
        }
      }
      sortInspectResults();
      renderInspectResults();
      toast(`ลบ ${removed.name} ออกจากรายการแล้ว`, "info");
    }
    $("#crop-modal").classList.add("hidden");
  });

  $("#crop-apply").addEventListener("click", commitQueueCrop);
  $("#crop-analyze").addEventListener("click", async () => {
    if (state.cropMode === "result") {
      await reanalyzeSingleResult();
    } else {
      await commitQueueCrop();
      await analyzeQueue();
    }
  });

  // ---- Analyze Queue ----
  $("#btn-analyze-images").addEventListener("click", analyzeQueue);

  function setAnalyzeProgress(done, total) {
    const box = $("#inspect-progress");
    if (!total) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const pct = Math.round((done / total) * 100);
    $("#inspect-progress-text").textContent = `กำลังวิเคราะห์ ${done} / ${total} ภาพ...`;
    $("#inspect-progress-pct").textContent = `${pct}%`;
    $("#inspect-progress-fill").style.width = `${pct}%`;
  }

  async function analyzeQueue() {
    if (!state.queue.length) return;
    const btn = $("#btn-analyze-images");
    btn.disabled = true;
    const oldHtml = btn.innerHTML;
    btn.textContent = "กำลังวิเคราะห์...";
    const total = state.queue.length;
    let done = 0;
    setAnalyzeProgress(0, total);
    try {
      const results = [];
      const errors = [];

      const uploads = state.queue.filter((q) => !q.sampleFile || q.cropped);
      const samples = state.queue.filter((q) => q.sampleFile && !q.cropped);

      for (const s of samples) {
        const fd = new FormData();
        fd.append("collection", s.collection);
        fd.append("filename", s.sampleFile);
        const data = await apiJson("/api/predict-sample", { method: "POST", body: fd });
        results.push({
          ...data.result,
          resultId: crypto.randomUUID ? crypto.randomUUID() : String(Math.random()),
          queueId: s.id,
          previewUrl: s.url,
          file: s.file,
          actual: s.actual,
        });
        done += 1;
        setAnalyzeProgress(done, total);
      }

      const CHUNK_SIZE = 15;
      for (let start = 0; start < uploads.length; start += CHUNK_SIZE) {
        const chunk = uploads.slice(start, start + CHUNK_SIZE);
        const fd = new FormData();
        chunk.forEach((u) => fd.append("images", u.file, u.file._relPath || u.name));
        const data = await apiJson("/api/predict", { method: "POST", body: fd });
        const errNames = new Set((data.errors || []).map((e) => e.name));
        const validChunk = chunk.filter((u) => !errNames.has(u.file._relPath || u.name));
        data.results.forEach((r, idx) => {
          const matched = validChunk[idx] || chunk[idx];
          results.push({
            ...r,
            resultId: crypto.randomUUID ? crypto.randomUUID() : String(Math.random()),
            queueId: matched ? matched.id : null,
            previewUrl: matched ? matched.url : "",
            file: matched ? matched.file : null,
            actual: matched ? matched.actual : null,
          });
        });
        (data.errors || []).forEach((e) => errors.push(e));
        done += chunk.length;
        setAnalyzeProgress(done, total);
      }

      state.inspectResults = results;
      state.inspectErrors = errors;
      state.inspectFilter = "ALL";
      sortInspectResults();
      renderInspectResults();
      showInspectScreen("results");
      toast(`วิเคราะห์เสร็จสิ้น ${results.length} ภาพ (เรียงความมั่นใจต่ำสุดขึ้นก่อน)`, "success");
    } catch (err) {
      toast("วิเคราะห์ไม่สำเร็จ: " + err.message, "error");
    } finally {
      setTimeout(() => setAnalyzeProgress(0, 0), 500);
      btn.disabled = state.queue.length === 0;
      btn.innerHTML = oldHtml;
    }
  }

  function sortInspectResults() {
    // Web UI: sort by confidence ascending (least confident first for review)
    state.inspectResults.sort((a, b) => (a.confidence || 0) - (b.confidence || 0));
    state.inspectResults.forEach((r, idx) => {
      r.record_id = `#${idx + 1}`;
    });
  }

  function renderInspectResults() {
    const area = $("#inspect-results");
    const exp = $("#result-exports");
    const sumEl = $("#inspect-summary");
    const allResults = state.inspectResults;
    const errors = state.inspectErrors || [];

    exp.classList.toggle("hidden", allResults.length === 0);
    sumEl.classList.toggle("hidden", allResults.length === 0);

    if (!allResults.length && !errors.length) {
      area.innerHTML = `
        <div class="empty-state inspect-empty-state">
          <div class="inspect-empty-icon" aria-hidden="true">
            <svg viewBox="0 0 48 48" fill="none">
              <circle cx="21" cy="21" r="11" stroke="currentColor" stroke-width="2.2"/>
              <path d="m29 29 9 9M15 22h12M21 16v12" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
            </svg>
          </div>
          <div class="empty-title">ผลวิเคราะห์จะแสดงที่นี่</div>
          <div class="empty-sub">เพิ่มภาพทางซ้าย แล้วกด “วิเคราะห์ภาพ” เพื่อเริ่มต้น</div>
        </div>`;
      return;
    }

    if (allResults.length) {
      const counts = { D40: 0, D20: 0, D10: 0, D00: 0 };
      allResults.forEach((r) => {
        if (counts[r.class_code] !== undefined) counts[r.class_code] += 1;
      });
      const chips = [
        { key: "ALL", label: `ทั้งหมด (${allResults.length})` },
        ...SEVERITY_ORDER.map((c) => ({
          key: c,
          label: `${CLASS_NAMES_TH[c]} (${counts[c]})`,
          color: CLASS_COLORS[c],
        })),
      ];
      sumEl.innerHTML = `
        <div class="muted small">หน้าเว็บเรียงจาก <strong>ความมั่นใจต่ำสุดขึ้นก่อน</strong> (คลิกที่ภาพเพื่อครอบตัดใหม่หรือลบออก) • ไฟล์ .xlsx จะเรียงตามความรุนแรงให้อัตโนมัติ</div>
        <div class="summary-chips">
          ${chips
            .map(
              (ch) => `
            <button type="button" class="filter-chip ${state.inspectFilter === ch.key ? "active" : ""}" data-inspect-filter="${ch.key}">
              ${ch.color ? `<span style="width:8px;height:8px;border-radius:50%;background:${ch.color};display:inline-block"></span>` : ""}
              ${esc(ch.label)}
            </button>`
            )
            .join("")}
        </div>`;
      sumEl.querySelectorAll("[data-inspect-filter]").forEach((b) =>
        b.addEventListener("click", () => {
          state.inspectFilter = b.dataset.inspectFilter;
          renderInspectResults();
        })
      );
    }

    const visibleResults =
      state.inspectFilter === "ALL"
        ? allResults
        : allResults.filter((r) => r.class_code === state.inspectFilter);

    const cards = visibleResults.map((r) => {
      const color = CLASS_COLORS[r.class_code] || "#0f766e";
      const probsHtml = SEVERITY_ORDER.map((c) => {
        const val = (r.probabilities?.[c] || 0) * 100;
        return `
          <div class="prob-row">
            <span>${esc(CLASS_NAMES_TH[c])} (${c})</span>
            <div class="prob-bar-bg"><div class="prob-bar-fill" style="width:${val.toFixed(1)}%;--c:${CLASS_COLORS[c]}"></div></div>
            <span style="text-align:right;font-weight:600">${val.toFixed(1)}%</span>
          </div>`;
      }).join("");

      let actualHtml = "";
      if (r.actual) {
        const match = r.actual === r.class_code;
        actualHtml = `<div class="actual-box ${match ? "match" : "miss"}">${
          match
            ? `✓ ตรงกับคำตอบจริง (${esc(CLASS_NAMES_TH[r.actual])})`
            : `✗ คำตอบจริงคือ ${esc(CLASS_NAMES_TH[r.actual])} (${esc(r.actual)})`
        }</div>`;
      }

      const lowHtml = r.low_confidence
        ? `<div class="alert-warn">⚠️ ความมั่นใจต่ำกว่า 50% กรุณาตรวจสอบภาพด้วยตนเอง</div>`
        : "";
      const confidence = (r.confidence * 100).toFixed(1);

      return `
        <div class="result-card">
          <button type="button" class="result-thumb-wrap" data-result-crop="${esc(r.resultId)}" title="คลิกเพื่อครอบตัด หรือลบภาพนี้">
            <img class="result-thumb" src="${esc(r.previewUrl)}" alt="${esc(r.name)}" loading="lazy" />
            <span class="result-thumb-hint">คลิกเพื่อครอบตัด / ลบ</span>
          </button>
          <div class="result-card-content">
            <div class="result-topline">
              <div class="result-identity">
                <span class="record-id-pill">${esc(r.record_id || "")}</span>
                <span class="badge badge-class" style="--c:${color}">${esc(r.class_code)} • ${esc(r.class_name_en || "")}</span>
              </div>
              <span class="muted small result-speed">${r.inference_ms ?? ""} ms</span>
            </div>
            <div class="muted small result-meta-name" title="${esc(r.name)}">${esc(r.name)}</div>
            <div class="result-prediction">
              <div>
                <div class="result-prediction-label">AI แนะนำ</div>
                <div class="result-title">${esc(r.class_name_th)}</div>
              </div>
              <div class="result-confidence-donut" role="img" aria-label="ความมั่นใจ ${confidence}%">
                <svg viewBox="0 0 100 100" aria-hidden="true">
                  <circle class="result-confidence-ring-track" cx="50" cy="50" r="42" pathLength="100"></circle>
                  <circle class="result-confidence-ring-value" cx="50" cy="50" r="42" pathLength="100" stroke-dasharray="${confidence} 100" style="--c:${color}"></circle>
                </svg>
                <span class="result-confidence-donut-label" aria-hidden="true">
                  <strong>${confidence}%</strong>
                  <small>ความมั่นใจ</small>
                </span>
              </div>
            </div>
            ${lowHtml}
            ${actualHtml}
            <div class="prob-list">${probsHtml}</div>
          </div>
        </div>`;
    });

    const errCards = errors.map(
      (e) => `<div class="alert-warn">ไฟล์ ${esc(e.name)}: ${esc(e.message)}</div>`
    );

    area.innerHTML = errCards.join("") + cards.join("");
    area.querySelectorAll("[data-result-crop]").forEach((btn) =>
      btn.addEventListener("click", () => openResultCropper(btn.dataset.resultCrop))
    );
  }

  async function resizeForExcelUpload(file) {
    try {
      const bmp = await createImageBitmap(file);
      const maxDim = 420;
      const scale = Math.min(1, maxDim / Math.max(bmp.width, bmp.height));
      const w = Math.max(1, Math.round(bmp.width * scale));
      const h = Math.max(1, Math.round(bmp.height * scale));
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      canvas.getContext("2d").drawImage(bmp, 0, 0, w, h);
      bmp.close();
      const blob = await new Promise((res) => canvas.toBlob(res, "image/jpeg", 0.86));
      if (blob) return new File([blob], (file.name || "img") + ".jpg", { type: "image/jpeg" });
    } catch {}
    return file;
  }

  async function buildBatchFormData() {
    const fd = new FormData();
    const meta = state.inspectResults.map((r) => ({
      record_id: r.record_id,
      name: r.name,
      class_code: r.class_code,
      class_name_th: r.class_name_th,
      confidence: r.confidence,
      low_confidence: r.low_confidence,
    }));
    fd.append("items_json", JSON.stringify(meta));
    for (const r of state.inspectResults) {
      const upFile = await resizeForExcelUpload(r.file);
      fd.append("images", upFile, r.name);
    }
    return fd;
  }

  $("#btn-save-master").addEventListener("click", async () => {
    if (!state.inspectResults.length) return;
    const btn = $("#btn-save-master");
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "กำลังบันทึก...";
    try {
      const fd = await buildBatchFormData();
      const data = await apiJson("/api/master/append", { method: "POST", body: fd });
      state.master = data.master;
      renderMaster();
      toast(`บันทึกลงไฟล์หลักแล้ว (+${data.added_count} รายการ • รวมทั้งหมด ${data.master.summary.total} รายการ)`, "success");
    } catch (err) {
      toast("บันทึกลงไฟล์หลักไม่สำเร็จ: " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  $("#btn-export-xlsx").addEventListener("click", async () => {
    if (!state.inspectResults.length) return;
    const btn = $("#btn-export-xlsx");
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "กำลังสร้าง .xlsx...";
    try {
      const fd = await buildBatchFormData();
      const res = await fetch("/api/export-batch-xlsx", { method: "POST", body: fd });
      if (!res.ok) {
        const body = await res.json();
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      downloadBlob(blob, "RoadScope_inspection_report.xlsx");
      toast("ดาวน์โหลดรายงาน .xlsx สำเร็จ", "success");
    } catch (err) {
      toast("สร้างรายงาน .xlsx ไม่สำเร็จ: " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  // ---- TAB: MASTER ACCUMULATED REPORT ----
  async function loadMasterReport() {
    try {
      state.master = await apiJson("/api/master");
      renderMaster();
    } catch (err) {
      toast("โหลดรายงานสะสมไม่สำเร็จ: " + err.message, "error");
    }
  }

  $("#master-status-filter").addEventListener("change", renderMaster);
  $("#master-conf-filter").addEventListener("change", renderMaster);
  $("#master-search").addEventListener("input", renderMaster);

  $("#master-merge-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    try {
      const fd = new FormData();
      fd.append("file", file, file.name);
      const data = await apiJson("/api/master/merge-file", { method: "POST", body: fd });
      state.master = data.master;
      renderMaster();
      toast(`นำเข้าต่อท้ายไฟล์หลักแล้ว (+${data.added_count} รายการ)`, "success");
    } catch (err) {
      toast("นำเข้าไฟล์ .xlsx ไม่สำเร็จ: " + err.message, "error");
    }
  });

  $("#btn-copy-view-link").addEventListener("click", async () => {
    const url = `${window.location.origin}/view`;
    try {
      await navigator.clipboard.writeText(url);
      toast("คัดลอกลิงก์หน้าดูรายงานแล้ว: " + url, "success");
    } catch {
      toast("ลิงก์หน้าดูรายงาน: " + url, "info");
    }
  });

  function renderMaster() {
    const m = state.master;
    if (!m) return;
    const s = m.summary || { total: 0, low_confidence: 0, class_counts: {} };
    $("#btn-download-master").classList.toggle("hidden", !m.exists || s.total === 0);
    $("#master-meta").textContent = m.exists
      ? `ไฟล์: exports/${m.filename} • ทั้งหมด ${s.total} รายการ • อัปเดตล่าสุด ${m.updated_at || "—"}`
      : "ยังไม่มีข้อมูลสะสม — วิเคราะห์ภาพในแท็บ “ตรวจภาพถนน” แล้วกด “บันทึกลงไฟล์หลัก (.xlsx เดียว)”";

    const cc = s.class_counts || {};
    $("#master-kpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">รายการสะสมทั้งหมด</div><div class="kpi-value" style="color:var(--primary)">${s.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">รอซ่อม / กำลังซ่อม</div><div class="kpi-value" style="color:var(--danger)">${s.pending_repair ?? s.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">ซ่อมแล้ว</div><div class="kpi-value" style="color:var(--success)">${s.repaired || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">ความมั่นใจต่ำ (&lt; 50%)</div><div class="kpi-value" style="color:${s.low_confidence ? "var(--warning)" : "var(--muted)"}">${s.low_confidence || 0}</div></div>
    `;

    const chips = [
      { key: "ALL", label: `ทั้งหมด (${s.total})` },
      ...SEVERITY_ORDER.map((c) => ({
        key: c,
        label: `${CLASS_NAMES_TH[c]} (${cc[c] || 0})`,
        color: CLASS_COLORS[c],
      })),
    ];
    $("#master-class-chips").innerHTML = chips
      .map(
        (ch) => `
      <button type="button" class="filter-chip ${state.masterClassFilter === ch.key ? "active" : ""}" data-master-class="${ch.key}">
        ${ch.color ? `<span style="width:8px;height:8px;border-radius:50%;background:${ch.color};display:inline-block"></span>` : ""}
        ${esc(ch.label)}
      </button>`
      )
      .join("");
    $$("[data-master-class]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.masterClassFilter = btn.dataset.masterClass;
        renderMaster();
      })
    );

    const statusFilter = $("#master-status-filter").value;
    const confFilter = $("#master-conf-filter").value;
    const query = ($("#master-search").value || "").trim().toLowerCase();
    const filtered = (m.records || []).filter((r) => {
      const rStatus = r.repair_status || "รอซ่อม";
      if (state.masterClassFilter !== "ALL" && r.class_code !== state.masterClassFilter) return false;
      if (statusFilter !== "ALL" && rStatus !== statusFilter) return false;
      if (confFilter === "LOW" && !r.low_confidence) return false;
      if (confFilter === "OK" && r.low_confidence) return false;
      if (query) {
        const hay = `${r.record_id} ${r.class_code} ${r.class_name_th} ${rStatus}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    const tbody = $("#master-tbody");
    if (!filtered.length) {
      const cols = state.isViewerMode ? 6 : 7;
      tbody.innerHTML = `<tr><td colspan="${cols}" class="muted" style="text-align:center;padding:24px">ไม่พบรายการที่ตรงกับตัวกรอง</td></tr>`;
      return;
    }

    const statusCss = { "รอซ่อม": "status-wait", "กำลังซ่อม": "status-doing", "ซ่อมแล้ว": "status-done" };
    const statusBadgeCls = { "รอซ่อม": "badge-err", "กำลังซ่อม": "badge-warn", "ซ่อมแล้ว": "badge-ok" };

    tbody.innerHTML = filtered
      .map((r) => {
        const color = CLASS_COLORS[r.class_code] || "#0f766e";
        const rStatus = r.repair_status || "รอซ่อม";
        const confBadge = r.low_confidence
          ? `<span class="badge badge-warn">${(r.confidence * 100).toFixed(1)}% (ควรตรวจ)</span>`
          : `<span class="badge badge-ok">${(r.confidence * 100).toFixed(1)}%</span>`;
        const statusCell = state.isViewerMode
          ? `<td><span class="badge ${statusBadgeCls[rStatus] || "badge-neutral"}">${esc(rStatus)}</span></td>`
          : `<td>
               <select class="status-select ${statusCss[rStatus] || "status-wait"}" data-master-status="${r.index}">
                 ${["รอซ่อม", "กำลังซ่อม", "ซ่อมแล้ว"]
                   .map((opt) => `<option value="${opt}" ${rStatus === opt ? "selected" : ""}>${opt}</option>`)
                   .join("")}
               </select>
             </td>`;
        const actionTd = state.isViewerMode
          ? ""
          : `<td><button class="btn btn-ghost btn-sm" type="button" data-master-del="${r.index}">ลบ</button></td>`;
        return `
          <tr class="${rStatus === "ซ่อมแล้ว" ? "row-repaired" : ""}">
            <td><span class="record-id-pill">${esc(r.record_id)}</span></td>
            <td>${r.image_url ? `<img class="table-thumb" src="${esc(r.image_url)}" alt="${esc(r.record_id)}" loading="lazy" />` : "—"}</td>
            <td><span class="badge badge-class" style="--c:${color}">${esc(r.class_code)}</span> ${esc(r.class_name_th)}</td>
            <td>${confBadge}</td>
            ${statusCell}
            <td class="small muted">${esc(r.saved_at || "—")}</td>
            ${actionTd}
          </tr>`;
      })
      .join("");

    if (!state.isViewerMode) {
      $$("[data-master-status]").forEach((sel) =>
        sel.addEventListener("change", async () => {
          const idx = sel.dataset.masterStatus;
          const val = sel.value;
          try {
            const fd = new FormData();
            fd.append("repair_status", val);
            state.master = await apiJson(`/api/master/status/${idx}`, { method: "POST", body: fd });
            renderMaster();
            toast(val === "ซ่อมแล้ว" ? "อัปเดตเป็น “ซ่อมแล้ว” และย้ายลงด้านล่างแล้ว" : `เปลี่ยนสถานะเป็น “${val}” แล้ว`, "success");
          } catch (err) {
            toast("อัปเดตสถานะไม่สำเร็จ: " + err.message, "error");
            renderMaster();
          }
        })
      );
      $$("[data-master-del]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const idx = btn.dataset.masterDel;
          try {
            state.master = await apiJson(`/api/master/delete/${idx}`, { method: "POST" });
            renderMaster();
            toast("ลบรายการออกจากไฟล์หลักแล้ว", "info");
          } catch (err) {
            toast("ลบรายการไม่สำเร็จ: " + err.message, "error");
          }
        })
      );
    }
  }

  $("#btn-export-json").addEventListener("click", () => {
    const clean = state.inspectResults.map(({ previewUrl, file, ...rest }) => rest);
    downloadBlob(
      new Blob([JSON.stringify(clean, null, 2)], { type: "application/json" }),
      "road_predictions.json"
    );
  });

  $("#btn-export-csv").addEventListener("click", () => {
    const headers = ["รหัสรายการ", "ชื่อไฟล์", "รหัสความเสียหาย", "ความเสียหาย", "เปอร์เซ็นความมั่นใจ (%)", "Low Confidence"];
    const lines = [
      headers.join(","),
      ...state.inspectResults.map((r) =>
        [
          `"${r.record_id || ""}"`,
          `"${String(r.name).replaceAll('"', '""')}"`,
          r.class_code,
          `"${r.class_name_th}"`,
          (r.confidence * 100).toFixed(2),
          r.low_confidence ? "true" : "false",
        ].join(",")
      ),
    ];
    downloadBlob(
      new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8" }),
      "road_predictions.csv"
    );
  });

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ---- TAB 2: EXCEL SURVEY WORKFLOW ----
  $$("#survey-stepper .step-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      const step = Number(pill.dataset.step);
      if (step > 1 && !state.survey) {
        toast("กรุณานำเข้าไฟล์ Excel หรือลองไฟล์ตัวอย่างก่อน", "error");
        return;
      }
      setSurveyStep(step);
    });
  });

  function setSurveyStep(step) {
    state.surveyStep = step;
    $$("#survey-stepper .step-pill").forEach((p) =>
      p.classList.toggle("active", Number(p.dataset.step) === step)
    );
    $$(".survey-step-panel").forEach((panel) =>
      panel.classList.toggle("active", panel.id === `survey-step-${step}`)
    );
    if (state.survey) renderSurveyState();
  }

  const excelDrop = $("#excel-dropzone");
  const excelInput = $("#excel-input");
  excelInput.addEventListener("change", (e) => {
    if (e.target.files[0]) importExcelFile(e.target.files[0]);
    excelInput.value = "";
  });
  excelDrop.addEventListener("dragover", (e) => {
    e.preventDefault();
    excelDrop.classList.add("dragover");
  });
  excelDrop.addEventListener("dragleave", () => excelDrop.classList.remove("dragover"));
  excelDrop.addEventListener("drop", (e) => {
    e.preventDefault();
    excelDrop.classList.remove("dragover");
    if (e.dataTransfer.files[0]) importExcelFile(e.dataTransfer.files[0]);
  });

  async function importExcelFile(file) {
    try {
      const fd = new FormData();
      fd.append("file", file, file.name);
      state.survey = await apiJson("/api/survey/import", { method: "POST", body: fd });
      state.selectedReviewKey = state.survey.records[0]?.key || null;
      setSurveyStep(2);
      toast(`นำเข้า ${state.survey.summary.total} รายการเรียบร้อย`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("#btn-load-example").addEventListener("click", async () => {
    try {
      const fd = new FormData();
      fd.append("use_example", "true");
      state.survey = await apiJson("/api/survey/import", { method: "POST", body: fd });
      state.selectedReviewKey = state.survey.records[0]?.key || null;
      setSurveyStep(2);
      toast("โหลดไฟล์ตัวอย่าง 4 รายการแล้ว", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#btn-back-import").addEventListener("click", () => setSurveyStep(1));
  $("#btn-to-step2").addEventListener("click", () => setSurveyStep(2));
  $("#btn-to-step4").addEventListener("click", () => setSurveyStep(4));
  $("#btn-back-review").addEventListener("click", () => setSurveyStep(3));

  $("#btn-analyze-survey").addEventListener("click", async () => {
    if (!state.survey) return;
    const btn = $("#btn-analyze-survey");
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "กำลังวิเคราะห์...";
    try {
      state.survey = await apiJson(`/api/survey/${state.survey.session_id}/analyze`, { method: "POST" });
      setSurveyStep(3);
      toast(`วิเคราะห์เสร็จสิ้น ${state.survey.analyzed_count} รายการ`, "success");
    } catch (err) {
      toast("วิเคราะห์ไม่สำเร็จ: " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  function renderKpis(containerId) {
    const s = state.survey.summary;
    $(containerId).innerHTML = `
      <div class="kpi-card"><div class="kpi-label">รายการทั้งหมด</div><div class="kpi-value">${s.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">ข้อมูลพร้อม</div><div class="kpi-value" style="color:var(--primary)">${s.ready}</div></div>
      <div class="kpi-card"><div class="kpi-label">ต้องแก้ไขข้อมูล</div><div class="kpi-value" style="color:${s.needs_fix ? "var(--danger)" : "var(--muted)"}">${s.needs_fix}</div></div>
      <div class="kpi-card"><div class="kpi-label">ยืนยันผลแล้ว</div><div class="kpi-value" style="color:var(--success)">${s.confirmed}</div></div>
    `;
  }

  function statusBadge(st) {
    if (st === "ยืนยันแล้ว") return `<span class="badge badge-ok">${esc(st)}</span>`;
    if (st === "ข้อมูลไม่ครบ" || st === "วิเคราะห์ไม่สำเร็จ") return `<span class="badge badge-err">${esc(st)}</span>`;
    if (st === "รอตรวจทาน") return `<span class="badge badge-warn">${esc(st)}</span>`;
    return `<span class="badge badge-neutral">${esc(st)}</span>`;
  }

  function renderSurveyState() {
    if (!state.survey) return;
    const { filename, summary, records } = state.survey;
    $("#survey-file-label").textContent = `ไฟล์: ${filename} • ${summary.total} รายการ`;

    // Step 2 table
    renderKpis("#survey-kpis-2");
    const analyzeBtn = $("#btn-analyze-survey");
    if (summary.pending > 0) {
      analyzeBtn.textContent = `เริ่มวิเคราะห์ ${summary.pending} รายการที่พร้อม`;
      analyzeBtn.disabled = false;
    } else if (summary.predicted > 0) {
      analyzeBtn.textContent = "ไปหน้าตรวจทานผล →";
      analyzeBtn.disabled = false;
      analyzeBtn.onclick = () => setSurveyStep(3);
    } else {
      analyzeBtn.textContent = "ยังไม่มีรายการพร้อมวิเคราะห์";
      analyzeBtn.disabled = true;
    }
    if (summary.pending > 0) {
      analyzeBtn.onclick = null;
    }

    $("#survey-validate-tbody").innerHTML = records
      .map((r) => {
        const coords = r.lat !== "" && r.lon !== "" ? `${esc(r.lat)}, ${esc(r.lon)}` : "—";
        const errText = r.errors.length ? `<div class="small" style="color:var(--danger)">${esc(r.errors.join("; "))}</div>` : "";
        return `
          <tr>
            <td>${r.excel_row}</td>
            <td>${r.image_url ? `<img class="table-thumb" src="${esc(r.image_url)}" alt="${esc(r.record_id)}" />` : "—"}</td>
            <td><strong>${esc(r.record_id || "(ไม่มีรหัส)")}</strong>${errText}</td>
            <td>${esc(r.road || "—")}</td>
            <td>${esc(r.landmark || "—")}</td>
            <td class="small">${coords}</td>
            <td>${statusBadge(r.status)}</td>
            <td><button class="btn btn-outline btn-sm" type="button" data-edit-row="${esc(r.key)}">แก้ไข</button></td>
          </tr>`;
      })
      .join("");

    $$("[data-edit-row]").forEach((btn) =>
      btn.addEventListener("click", () => openEditModal(btn.dataset.editRow))
    );

    // Step 3 Dashboard + Split Review
    renderKpis("#survey-kpis-3");
    renderSurveyDashboard();
    renderSurveyReview();

    // Step 4 Export counts
    $("#export-confirmed-count").textContent = summary.confirmed;
    $("#export-all-count").textContent = summary.total;
  }

  function renderSurveyDashboard() {
    const counts = state.survey.summary.class_counts || {};
    const total = Object.values(counts).reduce((a, b) => a + b, 0);

    // SVG Donut
    const r = 64;
    const cx = 80;
    const cy = 80;
    const circ = 2 * Math.PI * r;
    let offset = 0;
    const segments = CLASSES.map((c) => {
      const n = counts[c] || 0;
      const frac = total ? n / total : 0;
      const len = frac * circ;
      const seg = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${CLASS_COLORS[c]}" stroke-width="20" stroke-dasharray="${len} ${circ}" stroke-dashoffset="${-offset}" transform="rotate(-90 ${cx} ${cy})" />`;
      offset += len;
      return seg;
    }).join("");

    $("#survey-donut").innerHTML = `
      <svg width="160" height="160" viewBox="0 0 160 160">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#e5ecef" stroke-width="20" />
        ${segments}
        <text x="${cx}" y="${cy - 4}" text-anchor="middle" font-size="22" font-weight="700" fill="#142830">${total}</text>
        <text x="${cx}" y="${cy + 16}" text-anchor="middle" font-size="11" fill="#5a717a">รายการที่วิเคราะห์</text>
      </svg>`;

    $("#survey-dist-bars").innerHTML = CLASSES.map((c) => {
      const n = counts[c] || 0;
      const pct = total ? (n / total) * 100 : 0;
      return `
        <div class="prob-row">
          <span>${esc(CLASS_NAMES_TH[c])} (${c})</span>
          <div class="prob-bar-bg"><div class="prob-bar-fill" style="width:${pct.toFixed(1)}%;--c:${CLASS_COLORS[c]}"></div></div>
          <span style="text-align:right;font-weight:600">${n}</span>
        </div>`;
    }).join("");

    const lc = state.survey.summary.low_confidence || 0;
    $("#survey-lowconf-note").textContent = lc
      ? `⚠️ มี ${lc} รายการที่ AI ความมั่นใจต่ำกว่า 50% กรุณาตรวจทานเป็นพิเศษ`
      : "ทุกรายการที่วิเคราะห์มีความมั่นใจ ≥ 50%";
  }

  $("#filter-class").addEventListener("change", renderSurveyReview);
  $("#filter-status").addEventListener("change", renderSurveyReview);

  function renderSurveyReview() {
    const cFilter = $("#filter-class").value;
    const sFilter = $("#filter-status").value;
    const filtered = state.survey.records.filter((r) => {
      const code = r.prediction?.class_code;
      const cOk = cFilter === "ALL" || code === cFilter;
      const sOk = sFilter === "ALL" || r.status === sFilter;
      return cOk && sOk;
    });

    const listEl = $("#review-list");
    if (!filtered.length) {
      listEl.innerHTML = `<div class="muted small" style="padding:12px">ไม่มีรายการตรงกับตัวกรอง</div>`;
      $("#review-detail").innerHTML = `<div class="empty-state"><div class="empty-sub">เลือกตัวกรองอื่นเพื่อตรวจทานรายการ</div></div>`;
      return;
    }

    if (!filtered.some((r) => r.key === state.selectedReviewKey)) {
      state.selectedReviewKey = filtered[0].key;
    }

    listEl.innerHTML = filtered
      .map((r) => {
        const predLabel = r.prediction ? `${r.prediction.class_name_th} (${(r.prediction.confidence * 100).toFixed(0)}%)` : "ยังไม่วิเคราะห์";
        return `
          <button type="button" class="review-row-item ${r.key === state.selectedReviewKey ? "active" : ""}" data-select-review="${esc(r.key)}">
            ${r.image_url ? `<img src="${esc(r.image_url)}" alt="${esc(r.record_id)}" />` : `<div style="width:56px;height:44px;background:#e2e8f0;border-radius:7px"></div>`}
            <div style="min-width:0">
              <div style="display:flex;justify-content:space-between;gap:6px;align-items:center">
                <strong class="small">${esc(r.record_id || "(ไม่มีรหัส)")}</strong>
                ${statusBadge(r.status)}
              </div>
              <div class="muted small" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(r.road || r.landmark || "ไม่ระบุสถานที่")}</div>
              <div class="small">${esc(predLabel)}</div>
            </div>
          </button>`;
      })
      .join("");

    listEl.querySelectorAll("[data-select-review]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.selectedReviewKey = btn.dataset.selectReview;
        state.confirmChoice = null;
        renderSurveyReview();
      })
    );

    const rec = filtered.find((r) => r.key === state.selectedReviewKey) || filtered[0];
    renderReviewDetail(rec, filtered);
  }

  function renderReviewDetail(rec, filtered) {
    const pred = rec.prediction;
    const defaultChoice = state.confirmChoice || rec.confirmed_code || pred?.class_code || "D00";
    state.confirmChoice = defaultChoice;

    const probsHtml = pred
      ? CLASSES.map((c) => {
          const val = (pred.probabilities?.[c] || 0) * 100;
          return `
            <div class="prob-row">
              <span>${esc(CLASS_NAMES_TH[c])}</span>
              <div class="prob-bar-bg"><div class="prob-bar-fill" style="width:${val.toFixed(1)}%;--c:${CLASS_COLORS[c]}"></div></div>
              <span style="text-align:right;font-weight:600">${val.toFixed(1)}%</span>
            </div>`;
        }).join("")
      : `<div class="muted small">ยังไม่มีผลทำนายจากโมเดล</div>`;

    const hasCoords = rec.lat !== "" && rec.lon !== "" && !isNaN(Number(rec.lat)) && !isNaN(Number(rec.lon));
    const mapLink = hasCoords
      ? `<a class="btn btn-outline btn-sm" href="https://maps.google.com/?q=${encodeURIComponent(rec.lat + "," + rec.lon)}" target="_blank" rel="noopener">เปิดพิกัดใน Google Maps ↗</a>`
      : "";

    const pills = CLASSES.map(
      (c) => `
      <button type="button" class="confirm-pill ${defaultChoice === c ? "selected" : ""}" style="--c:${CLASS_COLORS[c]}" data-pick-class="${c}">
        <strong>${c}</strong> · ${esc(CLASS_NAMES_TH[c])}
      </button>`
    ).join("");

    $("#review-detail").innerHTML = `
      <div class="review-detail-grid">
        <div>
          ${rec.image_url ? `<img class="review-big-img" src="${esc(rec.image_url)}" alt="${esc(rec.record_id)}" />` : `<div class="empty-state">ไม่มีภาพ</div>`}
          <div style="margin-top:10px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <span class="muted small">แถว ${rec.excel_row} • ${esc(rec.road || "—")} ${rec.landmark ? `(${esc(rec.landmark)})` : ""}</span>
            ${mapLink}
          </div>
          ${
            pred
              ? `<div style="margin-top:12px">
                   <span class="badge badge-class" style="--c:${CLASS_COLORS[pred.class_code]}">AI เสนอ: ${esc(pred.class_code)} • ${(pred.confidence * 100).toFixed(1)}%</span>
                   ${pred.low_confidence ? `<div class="alert-warn">⚠️ ความมั่นใจต่ำกว่า 50% กรุณาตรวจสอบด้วยตนเอง</div>` : ""}
                   <div class="prob-list">${probsHtml}</div>
                 </div>`
              : ""
          }
        </div>
        <div>
          <h3 style="margin-top:0">ยืนยันผลการตรวจทาน · ${esc(rec.record_id)}</h3>
          <div class="muted small">เลือกประเภทที่ถูกต้องจากภาพ แล้วกดยืนยัน</div>
          <div class="confirm-pills">${pills}</div>
          <label class="small" style="display:flex;flex-direction:column;gap:4px;font-weight:600">หมายเหตุตรวจทาน
            <textarea id="review-note-input" class="input" rows="2">${esc(rec.review_note || "")}</textarea>
          </label>
          ${rec.errors.length ? `<div class="alert-warn">${esc(rec.errors.join("; "))}</div>` : ""}
          <div class="btn-row wrap">
            <button id="btn-confirm-next" class="btn btn-primary" type="button" ${!pred || rec.errors.length ? "disabled" : ""}>ยืนยันผลและไปรายการถัดไป</button>
            <button id="btn-open-edit-inline" class="btn btn-outline btn-sm" type="button">แก้ไขข้อมูล/รูป</button>
            ${rec.confirmed_code ? `<button id="btn-unconfirm" class="btn btn-ghost btn-sm" type="button">ยกเลิกยืนยัน</button>` : ""}
          </div>
        </div>
      </div>`;

    $$("[data-pick-class]").forEach((b) =>
      b.addEventListener("click", () => {
        state.confirmChoice = b.dataset.pickClass;
        $$("[data-pick-class]").forEach((x) => x.classList.toggle("selected", x === b));
      })
    );

    $("#btn-open-edit-inline").addEventListener("click", () => openEditModal(rec.key));

    const confirmBtn = $("#btn-confirm-next");
    if (confirmBtn) {
      confirmBtn.addEventListener("click", async () => {
        try {
          const fd = new FormData();
          fd.append("record_id", rec.record_id);
          fd.append("road", rec.road);
          fd.append("landmark", rec.landmark);
          fd.append("lat", rec.lat);
          fd.append("lon", rec.lon);
          fd.append("note", rec.note);
          fd.append("review_note", $("#review-note-input").value);
          fd.append("confirmed_code", state.confirmChoice);
          fd.append("confirm", "true");
          state.survey = await apiJson(`/api/survey/${state.survey.session_id}/record/${rec.key}`, {
            method: "POST",
            body: fd,
          });
          const next = state.survey.records.find(
            (x) => x.key !== rec.key && x.prediction && !x.confirmed_code && !x.errors.length
          );
          if (next) state.selectedReviewKey = next.key;
          state.confirmChoice = null;
          renderSurveyState();
          toast(`ยืนยันรายการ ${rec.record_id} แล้ว`, "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    const unconfirmBtn = $("#btn-unconfirm");
    if (unconfirmBtn) {
      unconfirmBtn.addEventListener("click", async () => {
        try {
          const fd = new FormData();
          fd.append("record_id", rec.record_id);
          fd.append("road", rec.road);
          fd.append("landmark", rec.landmark);
          fd.append("lat", rec.lat);
          fd.append("lon", rec.lon);
          fd.append("note", rec.note);
          fd.append("review_note", rec.review_note || "");
          fd.append("unconfirm", "true");
          state.survey = await apiJson(`/api/survey/${state.survey.session_id}/record/${rec.key}`, {
            method: "POST",
            body: fd,
          });
          renderSurveyState();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }
  }

  // ---- Survey Row Edit Modal ----
  function openEditModal(key) {
    const rec = state.survey?.records.find((r) => r.key === key);
    if (!rec) return;
    $("#edit-key").value = rec.key;
    $("#edit-record-id").value = rec.record_id || "";
    $("#edit-road").value = rec.road || "";
    $("#edit-landmark").value = rec.landmark || "";
    $("#edit-lat").value = rec.lat || "";
    $("#edit-lon").value = rec.lon || "";
    $("#edit-note").value = rec.note || "";
    $("#edit-file").value = "";
    $("#edit-modal").classList.remove("hidden");
  }

  $("#edit-close").addEventListener("click", () => $("#edit-modal").classList.add("hidden"));
  $("#edit-cancel").addEventListener("click", () => $("#edit-modal").classList.add("hidden"));

  $("#edit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = $("#edit-key").value;
    const fd = new FormData();
    fd.append("record_id", $("#edit-record-id").value);
    fd.append("road", $("#edit-road").value);
    fd.append("landmark", $("#edit-landmark").value);
    fd.append("lat", $("#edit-lat").value);
    fd.append("lon", $("#edit-lon").value);
    fd.append("note", $("#edit-note").value);
    const f = $("#edit-file").files[0];
    if (f) fd.append("replacement", f, f.name);
    try {
      state.survey = await apiJson(`/api/survey/${state.survey.session_id}/record/${key}`, {
        method: "POST",
        body: fd,
      });
      $("#edit-modal").classList.add("hidden");
      renderSurveyState();
      toast("บันทึกข้อมูลเรียบร้อย", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // ---- Step 4 Export Excel ----
  $("#btn-download-report").addEventListener("click", async () => {
    if (!state.survey) return;
    const kind = document.querySelector('input[name="export-kind"]:checked')?.value || "confirmed";
    const fd = new FormData();
    fd.append("kind", kind);
    try {
      const res = await fetch(`/api/survey/${state.survey.session_id}/export`, { method: "POST", body: fd });
      if (!res.ok) {
        const body = await res.json();
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      downloadBlob(blob, "RoadScope_reviewed_report.xlsx");
      toast("สร้างรายงาน Excel สำเร็จ", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // ---- TAB 3: GUIDE ----
  function renderGuide() {
    const info = state.modelInfo;
    if (!info) return;
    $("#guide-classes").innerHTML = (info.classes || [])
      .map(
        (c) => `
      <div class="class-guide-card" style="--c:${c.color}">
        <span class="badge badge-class" style="--c:${c.color}">${esc(c.code)}</span>
        <h3 style="margin:8px 0 4px">${esc(c.name_th)}</h3>
        <div class="muted small" style="margin-bottom:6px">${esc(c.name_en)}</div>
        <div class="small">${esc(c.desc)}</div>
      </div>`
      )
      .join("");

    const card = info.model_card || {};
    const tm = card.test_metrics || {};
    $("#guide-metrics").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Test Accuracy (${(tm.n_images || 0).toLocaleString()} ภาพ)</div><div class="kpi-value" style="color:var(--primary)">${((tm.accuracy || 0) * 100).toFixed(2)}%</div></div>
      <div class="kpi-card"><div class="kpi-label">Test Macro F1</div><div class="kpi-value">${(tm.macro_f1 || 0).toFixed(4)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Validation Macro F1</div><div class="kpi-value">${(card.validation_macro_f1 || 0).toFixed(4)}</div></div>
      <div class="kpi-card"><div class="kpi-label">เกณฑ์แจ้งเตือนความมั่นใจต่ำ</div><div class="kpi-value">&lt; ${((card.low_confidence_threshold || 0.5) * 100).toFixed(0)}%</div></div>
    `;

    const perClass = tm.per_class || {};
    $("#guide-class-table").innerHTML = CLASSES.map((code) => {
      const m = perClass[code] || {};
      return `
        <tr>
          <td><span class="badge badge-class" style="--c:${CLASS_COLORS[code]}">${code}</span></td>
          <td>${esc(CLASS_NAMES_TH[code])}</td>
          <td>${((m.precision || 0) * 100).toFixed(2)}%</td>
          <td>${((m.recall || 0) * 100).toFixed(2)}%</td>
          <td>${(m.f1 || 0).toFixed(4)}</td>
          <td>${(m.support || 0).toLocaleString()}</td>
        </tr>`;
    }).join("");
  }

  init();
})();

(() => {
  const state = {
    systemInfo: null,
    selectedVideos: [],
    recentVideos: [],
    selectedEncoder: "libx264",
    selectedWatermarkMode: "floating",
    selectedSpeed: 1.0,
    studentMode: "paste", // "paste" | "table"
    parsedPaste: { students: [], errors: [], duplicates: 0, skipped_headers: 0 },
    tableStudents: [{ name: "", phone: "" }],
    tasks: [],
    taskPage: 1,
    taskPageSize: 5,
    taskTotal: 0,
    taskTotalPages: 1,
    taskFilter: "all",
    expandedTasks: new Set(),
    eventSources: new Map(),
    uploading: false,
    pendingSubmission: null,
    submitting: false,
    pendingCleanTask: null,
    cleaning: false,
  };

  const STATUS_LABELS = {
    pending: "排队中",
    running: "处理中",
    completed: "已完成",
    partial_failed: "部分失败",
    failed: "失败",
    cancelled: "已取消",
  };

  const ENCODER_SHORT_LABELS = {
    libx264: "libx264 软编",
    videotoolbox: "VideoToolbox 硬编",
    nvenc: "NVENC 硬编",
    qsv: "Intel QSV 硬编",
    amf: "AMD AMF 硬编",
  };

  const MODE_SHORT_LABELS = {
    floating: "缓慢漂移",
    jumping: "10秒跳动",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val.toFixed(idx >= 2 ? 2 : 0)} ${units[idx]}`;
  }

  function formatDuration(sec) {
    if (!sec || sec <= 0) return "未知时长";
    const total = Math.round(sec);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${h}时${m}分${s}秒`;
    if (m > 0) return `${m}分${s}秒`;
    return `${s}秒`;
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function formatElapsed(startIso, endIso) {
    if (!startIso) return "";
    const startMs = Date.parse(startIso);
    if (Number.isNaN(startMs)) return "";
    const endMs = endIso ? Date.parse(endIso) : Date.now();
    if (Number.isNaN(endMs)) return "";
    const diffSec = Math.max(0, (endMs - startMs) / 1000);
    if (diffSec < 10) return `${diffSec.toFixed(1)}秒`;
    const total = Math.round(diffSec);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${h}时${m}分${s}秒`;
    if (m > 0) return `${m}分${s}秒`;
    return `${s}秒`;
  }

  function renderElapsedSpan(startIso, endIso, isRunning, extraClass = "") {
    if (!startIso) return "";
    const prefix = isRunning ? "已耗时 " : "耗时 ";
    const text = formatElapsed(startIso, isRunning ? null : endIso);
    if (!text) return "";
    if (isRunning) {
      return `<span class="js-live-elapsed ${extraClass}" data-start-iso="${escapeHtml(startIso)}" data-prefix="${prefix}">${prefix}${text}</span>`;
    }
    return `<span class="${extraClass}">${prefix}${text}</span>`;
  }

  function tickLiveElapsed() {
    document.querySelectorAll(".js-live-elapsed").forEach((el) => {
      const startIso = el.dataset.startIso;
      const prefix = el.dataset.prefix || "已耗时 ";
      const text = formatElapsed(startIso, null);
      if (text) {
        el.textContent = `${prefix}${text}`;
      }
    });
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 3000);
  }

  function setFormError(msg) {
    const box = $("formError");
    if (!msg) {
      box.classList.add("hidden");
      box.textContent = "";
      return;
    }
    box.textContent = msg;
    box.classList.remove("hidden");
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `请求失败 (${resp.status})`);
    }
    return data;
  }

  // ---------- System Info, Watermark Modes & Encoders ----------
  async function loadSystemInfo() {
    try {
      const info = await apiJson("/api/system/info");
      state.systemInfo = info;
      state.selectedEncoder = info.default_encoder || "libx264";
      state.selectedWatermarkMode = info.default_watermark_mode || "floating";
      state.selectedSpeed = Number(info.default_speed || 1.0);
      const cpuText = info.cpu_count ? `${info.cpu_count} 线程 · ` : "";
      $("systemInfoBadge").textContent = `${info.platform} (${info.machine}) · ${cpuText}并发 ${info.max_workers} 路`;
      renderWatermarkModes(info.watermark_modes || []);
      renderSpeedOptions(info.speed_options || []);
      renderEncoderOptions(info.encoders || []);
    } catch (err) {
      $("systemInfoBadge").textContent = "无法获取本机信息";
      renderSpeedOptions([]);
    }
  }

  function renderWatermarkModes(modes) {
    const container = $("watermarkModeOptions");
    container.innerHTML = modes
      .map((m) => {
        const checked = m.id === state.selectedWatermarkMode;
        return `
          <label class="choice-option ${checked ? "selected" : ""}" data-mode-id="${escapeHtml(m.id)}">
            <input type="radio" name="watermarkMode" value="${escapeHtml(m.id)}" ${checked ? "checked" : ""} />
            <div>
              <div class="choice-title">
                <span>${escapeHtml(m.label)}</span>
                ${m.recommended ? '<span class="tag-rec">推荐</span>' : ""}
              </div>
              <div class="choice-desc">${escapeHtml(m.description)}</div>
            </div>
          </label>
        `;
      })
      .join("");

    container.querySelectorAll('input[name="watermarkMode"]').forEach((radio) => {
      radio.addEventListener("change", (e) => {
        state.selectedWatermarkMode = e.target.value;
        container.querySelectorAll(".choice-option").forEach((el) => {
          el.classList.toggle("selected", el.dataset.modeId === state.selectedWatermarkMode);
        });
      });
    });
  }

  function renderSpeedOptions(options) {
    const list =
      options && options.length
        ? options
        : [
            { value: 1.0, label: "原速", short_label: "原速 (1x)" },
            { value: 1.3, label: "1.3x", short_label: "1.3x" },
            { value: 1.5, label: "1.5x", short_label: "1.5x" },
            { value: 1.8, label: "1.8x", short_label: "1.8x" },
            { value: 2.0, label: "2x", short_label: "2x" },
          ];
    const container = $("speedOptions");
    container.innerHTML = list
      .map((opt) => {
        const val = Number(opt.value);
        const checked = Math.abs(val - state.selectedSpeed) < 1e-6;
        return `
          <label class="speed-pill ${checked ? "selected" : ""}" data-speed="${val}">
            <input type="radio" name="videoSpeed" value="${val}" ${checked ? "checked" : ""} />
            <span>${escapeHtml(opt.label)}</span>
          </label>
        `;
      })
      .join("");

    container.querySelectorAll('input[name="videoSpeed"]').forEach((radio) => {
      radio.addEventListener("change", (e) => {
        state.selectedSpeed = Number(e.target.value) || 1.0;
        container.querySelectorAll(".speed-pill").forEach((el) => {
          el.classList.toggle(
            "selected",
            Math.abs(Number(el.dataset.speed) - state.selectedSpeed) < 1e-6
          );
        });
      });
    });
  }

  function renderEncoderOptions(encoders) {
    const container = $("encoderOptions");
    container.innerHTML = encoders
      .map((enc) => {
        const checked = enc.id === state.selectedEncoder;
        return `
          <label class="choice-option ${checked ? "selected" : ""}" data-enc="${escapeHtml(enc.id)}">
            <input type="radio" name="encoder" value="${escapeHtml(enc.id)}" ${checked ? "checked" : ""} />
            <div>
              <div class="choice-title">
                <span>${escapeHtml(enc.label)}</span>
                ${enc.recommended ? '<span class="tag-rec">推荐</span>' : ""}
              </div>
              <div class="choice-desc">${escapeHtml(enc.description)}</div>
            </div>
          </label>
        `;
      })
      .join("");

    container.querySelectorAll('input[name="encoder"]').forEach((radio) => {
      radio.addEventListener("change", (e) => {
        state.selectedEncoder = e.target.value;
        container.querySelectorAll(".choice-option").forEach((el) => {
          el.classList.toggle("selected", el.dataset.enc === state.selectedEncoder);
        });
      });
    });
  }

  // ---------- Video Sources (Multi-Video) ----------
  function addSelectedVideos(videos, suggestedTaskName = "") {
    if (!Array.isArray(videos) || !videos.length) return;
    setFormError("");
    const existingIds = new Set(state.selectedVideos.map((v) => v.id));
    for (const v of videos) {
      if (!existingIds.has(v.id)) {
        state.selectedVideos.push(v);
        existingIds.add(v.id);
      }
    }

    const taskNameInput = $("taskName");
    if (!taskNameInput.value.trim()) {
      if (suggestedTaskName) {
        taskNameInput.value = suggestedTaskName;
      } else if (state.selectedVideos.length === 1) {
        taskNameInput.value = state.selectedVideos[0].filename.replace(/\.[^.]+$/, "");
      }
    }
    renderSelectedVideos();
    renderRecentVideos();
    updateSubmitButton();
  }

  function removeSelectedVideo(videoId) {
    state.selectedVideos = state.selectedVideos.filter((v) => v.id !== videoId);
    renderSelectedVideos();
    renderRecentVideos();
    updateSubmitButton();
  }

  function clearSelectedVideos() {
    state.selectedVideos = [];
    renderSelectedVideos();
    renderRecentVideos();
    updateSubmitButton();
  }

  function renderSelectedVideos() {
    const box = $("selectedVideosBox");
    if (!state.selectedVideos.length) {
      box.classList.add("hidden");
      return;
    }
    const totalDuration = state.selectedVideos.reduce(
      (sum, v) => sum + Number(v.duration || 0),
      0
    );
    const totalBytes = state.selectedVideos.reduce(
      (sum, v) => sum + Number(v.size_bytes || 0),
      0
    );
    $("selectedVideosSummary").textContent = `已选 ${state.selectedVideos.length} 个视频 · 总时长 ${formatDuration(totalDuration)} · ${formatBytes(totalBytes)}`;

    const listEl = $("selectedVideosList");
    listEl.innerHTML = state.selectedVideos
      .map((v, idx) => {
        const dims = v.width && v.height ? `${v.width}×${v.height}` : "";
        const meta = [dims, formatDuration(v.duration), formatBytes(v.size_bytes)]
          .filter(Boolean)
          .join(" · ");
        return `
          <div class="selected-video-row">
            <div class="selected-video-info">
              <div class="selected-video-name">${idx + 1}. ${escapeHtml(v.filename)}</div>
              <div class="selected-video-meta">${meta}</div>
            </div>
            <button type="button" class="btn-remove-sm js-remove-video" data-vid="${escapeHtml(v.id)}" title="移除">&times;</button>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".js-remove-video").forEach((btn) => {
      btn.addEventListener("click", () => removeSelectedVideo(btn.dataset.vid));
    });
    box.classList.remove("hidden");
  }

  function uploadSingleFile(file, index, total) {
    return new Promise((resolve, reject) => {
      const textEl = $("uploadProgressText");
      const pctEl = $("uploadProgressPct");
      const fillEl = $("uploadProgressFill");
      fillEl.style.width = "0%";
      pctEl.textContent = "0%";
      const prefix = total > 1 ? `(${index + 1}/${total}) ` : "";
      textEl.textContent = `${prefix}正在上传 ${file.name} (${formatBytes(file.size)})...`;

      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/videos/upload-stream?filename=${encodeURIComponent(file.name)}`);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");

      xhr.upload.onprogress = (ev) => {
        if (!ev.lengthComputable) return;
        const pct = Math.min(99, Math.round((ev.loaded / ev.total) * 100));
        fillEl.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (pct >= 99) {
          textEl.textContent = `${prefix}上传完成，正在解析视频参数...`;
        }
      };

      xhr.onload = () => {
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch (_) {}
        if (xhr.status >= 200 && xhr.status < 300) {
          fillEl.style.width = "100%";
          pctEl.textContent = "100%";
          resolve(data);
        } else {
          reject(new Error(`${file.name}: ${data.detail || `上传失败 (${xhr.status})`}`));
        }
      };

      xhr.onerror = () => reject(new Error(`${file.name}: 上传连接中断`));
      xhr.send(file);
    });
  }

  async function uploadVideoFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    setFormError("");
    state.uploading = true;
    updateSubmitButton();

    const box = $("uploadProgressBox");
    box.classList.remove("hidden");

    const uploaded = [];
    const errors = [];

    for (let i = 0; i < files.length; i += 1) {
      try {
        const video = await uploadSingleFile(files[i], i, files.length);
        uploaded.push(video);
        addSelectedVideos([video]);
      } catch (err) {
        errors.push(err.message);
      }
    }

    state.uploading = false;
    updateSubmitButton();
    setTimeout(() => box.classList.add("hidden"), 700);
    loadRecentVideos();

    if (uploaded.length) {
      showToast(`已成功导入 ${uploaded.length} 个视频`);
    }
    if (errors.length) {
      setFormError(errors.join("\n"));
    }
  }

  async function loadLocalVideos() {
    const pathVal = $("localVideoPath").value.trim();
    if (!pathVal) {
      setFormError("请输入本机视频文件或课程文件夹路径");
      return;
    }
    setFormError("");
    const btn = $("loadLocalVideoBtn");
    btn.disabled = true;
    btn.textContent = "扫描中...";
    try {
      const res = await apiJson("/api/videos/local-batch", {
        method: "POST",
        body: JSON.stringify({
          path: pathVal,
          recursive: $("localRecursiveCheckbox").checked,
        }),
      });
      const folderName = res.is_folder
        ? res.source_path.split(/[\\/]/).filter(Boolean).pop() || ""
        : "";
      addSelectedVideos(res.videos || [], folderName);
      loadRecentVideos();
      let msg = res.is_folder
        ? `已从文件夹导入 ${res.videos.length} 个视频`
        : `已加载本机视频：${res.videos[0].filename}`;
      if (res.skipped && res.skipped.length) {
        msg += `（跳过 ${res.skipped.length} 个无效文件）`;
      }
      showToast(msg);
    } catch (err) {
      setFormError(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "加载";
    }
  }

  async function loadRecentVideos() {
    try {
      state.recentVideos = await apiJson("/api/videos");
      renderRecentVideos();
    } catch (_) {}
  }

  function renderRecentVideos() {
    const container = $("recentVideosList");
    const list = state.recentVideos || [];
    if (!list.length) {
      container.innerHTML = '<div class="empty-hint">暂无历史视频记录</div>';
      return;
    }
    const selectedIds = new Set(state.selectedVideos.map((v) => v.id));
    container.innerHTML = list
      .map((v) => {
        const isChecked = selectedIds.has(v.id);
        return `
          <button type="button" class="recent-item ${isChecked ? "checked" : ""}" data-vid="${escapeHtml(v.id)}">
            <span class="recent-item-left">
              <input type="checkbox" ${isChecked ? "checked" : ""} tabindex="-1" />
              <span class="recent-item-title">${escapeHtml(v.filename)}</span>
            </span>
            <span class="recent-item-meta">${formatDuration(v.duration)} · ${formatBytes(v.size_bytes)}</span>
          </button>
        `;
      })
      .join("");

    container.querySelectorAll(".recent-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const vid = btn.dataset.vid;
        if (selectedIds.has(vid)) {
          removeSelectedVideo(vid);
        } else {
          const found = list.find((v) => v.id === vid);
          if (found) addSelectedVideos([found]);
        }
      });
    });
  }

  // ---------- Students Input ----------
  let parseTimer = null;
  function scheduleParsePaste() {
    clearTimeout(parseTimer);
    parseTimer = setTimeout(runParsePaste, 220);
  }

  async function runParsePaste() {
    const text = $("studentsPasteInput").value;
    if (!text.trim()) {
      state.parsedPaste = { students: [], errors: [], duplicates: 0, skipped_headers: 0 };
      renderPasteResult();
      updateSubmitButton();
      return;
    }
    try {
      const res = await apiJson("/api/students/parse", {
        method: "POST",
        body: JSON.stringify({ text }),
      });
      state.parsedPaste = res;
      renderPasteResult();
      updateSubmitButton();
    } catch (_) {}
  }

  function renderPasteResult() {
    const { students, errors, duplicates, skipped_headers } = state.parsedPaste;
    const summaryEl = $("pasteSummary");
    const errBox = $("pasteErrorsBox");
    const previewBox = $("pastePreviewBox");
    const moveBtn = $("movePasteToTableBtn");

    if (!students.length && !errors.length) {
      summaryEl.textContent = "粘贴后将自动识别姓名与手机号";
      errBox.classList.add("hidden");
      previewBox.classList.add("hidden");
      moveBtn.classList.add("hidden");
      return;
    }

    const hints = [`已识别 ${students.length} 位学员`];
    if (duplicates > 0) hints.push(`自动去重 ${duplicates} 条`);
    if (skipped_headers > 0) hints.push(`忽略表头 ${skipped_headers} 行`);
    summaryEl.textContent = hints.join(" · ");

    if (students.length > 0) {
      moveBtn.classList.remove("hidden");
      previewBox.classList.remove("hidden");
      previewBox.innerHTML = students
        .map((s) => `<span class="chip">${escapeHtml(s.name)} · ${escapeHtml(s.phone)}</span>`)
        .join("");
    } else {
      moveBtn.classList.add("hidden");
      previewBox.classList.add("hidden");
    }

    if (errors.length > 0) {
      errBox.classList.remove("hidden");
      errBox.textContent = errors
        .map((e) => `第 ${e.line_no} 行（${e.raw}）：${e.reason}`)
        .join("\n");
    } else {
      errBox.classList.add("hidden");
    }
  }

  function renderStudentTable() {
    const container = $("studentRowsContainer");
    if (!state.tableStudents.length) {
      state.tableStudents = [{ name: "", phone: "" }];
    }
    container.innerHTML = state.tableStudents
      .map(
        (stu, idx) => `
        <div class="student-row" data-idx="${idx}">
          <input type="text" class="stu-name" placeholder="学员姓名" value="${escapeHtml(stu.name)}" />
          <input type="text" class="stu-phone" placeholder="手机号" value="${escapeHtml(stu.phone)}" />
          <button type="button" class="btn-icon-del" title="删除此行">&times;</button>
        </div>
      `
      )
      .join("");

    container.querySelectorAll(".student-row").forEach((row) => {
      const idx = Number(row.dataset.idx);
      const nameInput = row.querySelector(".stu-name");
      const phoneInput = row.querySelector(".stu-phone");
      const delBtn = row.querySelector(".btn-icon-del");

      nameInput.addEventListener("input", (e) => {
        state.tableStudents[idx].name = e.target.value;
        updateSubmitButton();
      });
      phoneInput.addEventListener("input", (e) => {
        state.tableStudents[idx].phone = e.target.value;
        updateSubmitButton();
      });
      delBtn.addEventListener("click", () => {
        state.tableStudents.splice(idx, 1);
        renderStudentTable();
        updateSubmitButton();
      });
    });
  }

  function getActiveStudents() {
    if (state.studentMode === "paste") {
      return state.parsedPaste.students || [];
    }
    return state.tableStudents
      .map((s) => ({ name: s.name.trim(), phone: s.phone.trim() }))
      .filter((s) => s.name && s.phone);
  }

  function updateSubmitButton() {
    const btn = $("submitTaskBtn");
    const vidCount = state.selectedVideos.length;
    const stuCount = getActiveStudents().length;
    if (state.uploading) {
      btn.disabled = true;
      btn.textContent = "视频上传中...";
      return;
    }
    btn.disabled = false;
    if (vidCount > 0 && stuCount > 0) {
      const total = vidCount * stuCount;
      btn.textContent =
        vidCount > 1
          ? `开始执行（${vidCount} 视频 × ${stuCount} 学员 = 共 ${total} 个输出）`
          : `开始执行（共 ${stuCount} 位学员）`;
    } else if (stuCount > 0) {
      btn.textContent = `开始执行（共 ${stuCount} 位学员）`;
    } else {
      btn.textContent = "开始执行";
    }
  }

  // ---------- Task Submission, Confirmation Modal & Clean Modal ----------
  function resetTaskForm() {
    $("taskName").value = "";
    $("localVideoPath").value = "";
    clearSelectedVideos();

    $("studentsPasteInput").value = "";
    state.parsedPaste = { students: [], errors: [], duplicates: 0, skipped_headers: 0 };
    renderPasteResult();

    state.tableStudents = [{ name: "", phone: "" }];
    renderStudentTable();

    state.selectedSpeed = 1.0;
    renderSpeedOptions(state.systemInfo?.speed_options || []);

    setFormError("");
    updateSubmitButton();
  }

  function getEncoderLabel(encoderId) {
    const found = (state.systemInfo?.encoders || []).find((e) => e.id === encoderId);
    return found ? found.label : ENCODER_SHORT_LABELS[encoderId] || encoderId;
  }

  function getModeLabel(modeId) {
    const found = (state.systemInfo?.watermark_modes || []).find((m) => m.id === modeId);
    return found ? found.label : MODE_SHORT_LABELS[modeId] || modeId;
  }

  function openConfirmModal(payload) {
    state.pendingSubmission = payload;
    const vidCount = payload.videos.length;
    const stuCount = payload.students.length;
    const totalOut = vidCount * stuCount;
    const totalDur = payload.videos.reduce((s, v) => s + Number(v.duration || 0), 0);

    $("confirmTaskName").textContent = payload.taskName;
    $("confirmTotalOutputs").textContent = `${vidCount} 个视频 × ${stuCount} 位学员 = 共 ${totalOut} 个输出`;
    $("confirmModeInfo").textContent = getModeLabel(payload.positionMode);
    const speedVal = Number(payload.speedFactor || 1.0);
    if (speedVal > 1.0) {
      const targetDur = totalDur > 0 ? `（预计总时长 ${formatDuration(totalDur / speedVal)}）` : "";
      $("confirmSpeedInfo").textContent = `${speedVal}x 加速${targetDur}`;
    } else {
      $("confirmSpeedInfo").textContent = "原速 (1x)";
    }
    $("confirmEncoderInfo").textContent = getEncoderLabel(payload.encoder);
    $("confirmVideosTitle").textContent = `教学视频（共 ${vidCount} 个 · 总时长 ${formatDuration(totalDur)}）`;
    $("confirmVideosList").innerHTML = payload.videos
      .map((v) => `<span class="chip">${escapeHtml(v.filename)}</span>`)
      .join("");
    $("confirmStudentsTitle").textContent = `学员名单（共 ${stuCount} 位）`;
    $("confirmStudentsList").innerHTML = payload.students
      .map((s) => `<span class="chip">${escapeHtml(s.name)} · ${escapeHtml(s.phone)}</span>`)
      .join("");

    $("confirmModalNote").textContent =
      vidCount > 1
        ? "多视频任务将按「学员姓名_手机号」自动分子文件夹归档。确认提交后将清空左侧表单以防重复提交。"
        : "确认提交后将立即开始渲染，并自动清空左侧表单以防重复提交（源视频可在「最近使用」中复用）。";

    const confirmBtn = $("confirmSubmitBtn");
    confirmBtn.disabled = false;
    confirmBtn.textContent = `确认开始执行（共 ${totalOut} 个视频）`;
    $("confirmModal").classList.remove("hidden");
  }

  function closeConfirmModal() {
    if (state.submitting) return;
    state.pendingSubmission = null;
    $("confirmModal").classList.add("hidden");
  }

  function openCleanModal(task) {
    state.pendingCleanTask = task;
    const summary = task.summary || {};
    const fileCount = summary.existing_output_files || 0;
    const sizeBytes = summary.output_size_bytes || 0;
    $("cleanTaskName").textContent = task.name;
    $("cleanFilesSummary").textContent = `${fileCount} 个带水印视频文件`;
    $("cleanSpaceSummary").textContent = formatBytes(sizeBytes);

    const btn = $("cleanConfirmBtn");
    btn.disabled = false;
    btn.textContent = "确认清空视频";
    $("cleanModal").classList.remove("hidden");
  }

  function closeCleanModal() {
    if (state.cleaning) return;
    state.pendingCleanTask = null;
    $("cleanModal").classList.add("hidden");
  }

  async function executeCleanTaskOutputs() {
    const task = state.pendingCleanTask;
    if (!task || state.cleaning) return;

    state.cleaning = true;
    const confirmBtn = $("cleanConfirmBtn");
    const cancelBtn = $("cleanCancelBtn");
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    confirmBtn.textContent = "正在清理...";

    try {
      const res = await apiJson(
        `/api/tasks/${encodeURIComponent(task.id)}/clean-outputs`,
        { method: "POST" }
      );
      state.cleaning = false;
      closeCleanModal();
      if (res.task) {
        upsertTask(res.task);
      }
      showToast(
        `已清空 ${res.removed_files || 0} 个文件，释放 ${formatBytes(res.freed_bytes || 0)} 空间`
      );
    } catch (err) {
      state.cleaning = false;
      closeCleanModal();
      showToast(`清理失败：${err.message}`);
    } finally {
      cancelBtn.disabled = false;
    }
  }

  async function handleSubmitTask(e) {
    e.preventDefault();
    setFormError("");

    const taskName = $("taskName").value.trim();
    if (!taskName) {
      setFormError("请填写任务名称");
      return;
    }
    if (!state.selectedVideos.length) {
      setFormError("请至少上传或选择 1 个教学视频");
      return;
    }

    if (state.studentMode === "paste") {
      await runParsePaste();
      if (state.parsedPaste.errors.length > 0) {
        setFormError("学员名单中存在格式错误行，请先修正后再开始执行");
        return;
      }
    }

    const students = getActiveStudents();
    if (!students.length) {
      setFormError("请至少填写一位学员的姓名和手机号");
      return;
    }

    openConfirmModal({
      taskName,
      videos: [...state.selectedVideos],
      encoder: state.selectedEncoder,
      positionMode: state.selectedWatermarkMode,
      speedFactor: state.selectedSpeed,
      students,
    });
  }

  async function executeConfirmedTask() {
    const payload = state.pendingSubmission;
    if (!payload || state.submitting) return;

    state.submitting = true;
    const confirmBtn = $("confirmSubmitBtn");
    const cancelBtn = $("confirmCancelBtn");
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    confirmBtn.textContent = "正在提交...";

    try {
      const task = await apiJson("/api/tasks", {
        method: "POST",
        body: JSON.stringify({
          name: payload.taskName,
          video_ids: payload.videos.map((v) => v.id),
          students: payload.students,
          encoder: payload.encoder,
          position_mode: payload.positionMode,
          speed_factor: payload.speedFactor,
        }),
      });
      state.submitting = false;
      closeConfirmModal();
      resetTaskForm();
      state.expandedTasks.add(task.id);
      // Jump back to page 1 under "all" so the newly created task is immediately visible
      state.taskFilter = "all";
      state.taskPage = 1;
      syncTaskFilterTabs();
      await loadTasks();
      showToast(`任务「${task.name}」已开始执行，表单已清空`);
    } catch (err) {
      state.submitting = false;
      closeConfirmModal();
      setFormError(err.message);
    } finally {
      cancelBtn.disabled = false;
      updateSubmitButton();
    }
  }

  function upsertTask(task) {
    const idx = state.tasks.findIndex((t) => t.id === task.id);
    if (idx >= 0) {
      state.tasks[idx] = task;
    } else {
      state.tasks.unshift(task);
    }
    renderTasks();
  }

  function ensureEventStream(task) {
    const isActive = task.status === "pending" || task.status === "running";
    const existing = state.eventSources.get(task.id);

    if (!isActive) {
      if (existing) {
        existing.close();
        state.eventSources.delete(task.id);
      }
      return;
    }

    if (existing) return;

    const es = new EventSource(`/api/tasks/${encodeURIComponent(task.id)}/events`);
    state.eventSources.set(task.id, es);

    es.onmessage = (ev) => {
      try {
        const updated = JSON.parse(ev.data);
        upsertTask(updated);
        if (updated.status !== "pending" && updated.status !== "running") {
          es.close();
          state.eventSources.delete(task.id);
        }
      } catch (_) {}
    };

    es.onerror = () => {
      es.close();
      state.eventSources.delete(task.id);
    };
  }

  function syncTaskFilterTabs() {
    $("taskFilterTabs").querySelectorAll(".mini-tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.filter === state.taskFilter);
    });
  }

  function closeStaleEventSources(activeIds) {
    for (const [taskId, es] of state.eventSources.entries()) {
      if (!activeIds.has(taskId)) {
        es.close();
        state.eventSources.delete(taskId);
      }
    }
  }

  async function loadTasks() {
    try {
      const qs = new URLSearchParams({
        page: String(state.taskPage),
        page_size: String(state.taskPageSize),
        status: state.taskFilter,
      });
      const data = await apiJson(`/api/tasks?${qs.toString()}`);
      const tasks = Array.isArray(data) ? data : data.items || [];
      state.tasks = tasks;
      state.taskTotal = Array.isArray(data) ? tasks.length : Number(data.total || 0);
      state.taskPage = Array.isArray(data) ? 1 : Number(data.page || 1);
      state.taskTotalPages = Array.isArray(data) ? 1 : Number(data.total_pages || 1);

      const currentIds = new Set(tasks.map((t) => t.id));
      closeStaleEventSources(currentIds);

      tasks.forEach((t, index) => {
        if (
          (state.taskPage === 1 && index === 0) ||
          t.status === "running" ||
          t.status === "pending"
        ) {
          state.expandedTasks.add(t.id);
        }
        ensureEventStream(t);
      });
      renderTasks();
      renderPagination();
    } catch (err) {
      showToast(`加载任务失败：${err.message}`);
    }
  }

  function buildPageNumbers(current, total) {
    if (total <= 7) {
      return Array.from({ length: total }, (_, i) => i + 1);
    }
    const pages = [1];
    const start = Math.max(2, current - 1);
    const end = Math.min(total - 1, current + 1);
    if (start > 2) pages.push("...");
    for (let p = start; p <= end; p += 1) pages.push(p);
    if (end < total - 1) pages.push("...");
    pages.push(total);
    return pages;
  }

  function renderPagination() {
    const bar = $("tasksPagination");
    if (state.taskTotal <= 0) {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    $("paginationSummary").textContent = `共 ${state.taskTotal} 条任务 · 第 ${state.taskPage} / ${state.taskTotalPages} 页`;
    $("pageSizeSelect").value = String(state.taskPageSize);

    const pages = buildPageNumbers(state.taskPage, state.taskTotalPages);
    const controls = $("paginationControls");
    controls.innerHTML = [
      `<button type="button" class="page-btn" data-page="${state.taskPage - 1}" ${state.taskPage <= 1 ? "disabled" : ""}>上一页</button>`,
      ...pages.map((p) =>
        p === "..."
          ? '<span class="page-ellipsis">…</span>'
          : `<button type="button" class="page-btn ${p === state.taskPage ? "active" : ""}" data-page="${p}">${p}</button>`
      ),
      `<button type="button" class="page-btn" data-page="${state.taskPage + 1}" ${state.taskPage >= state.taskTotalPages ? "disabled" : ""}>下一页</button>`,
    ].join("");

    controls.querySelectorAll(".page-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetPage = Number(btn.dataset.page);
        if (
          Number.isNaN(targetPage) ||
          targetPage < 1 ||
          targetPage > state.taskTotalPages ||
          targetPage === state.taskPage
        ) {
          return;
        }
        state.taskPage = targetPage;
        loadTasks();
      });
    });
  }

  function renderTasks() {
    const container = $("tasksList");
    if (!state.tasks.length) {
      const emptyMsg =
        state.taskFilter === "all"
          ? "暂无任务，请在左侧创建第一个批量水印任务。"
          : "当前筛选条件下暂无任务。";
      container.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      return;
    }

    container.innerHTML = state.tasks
      .map((task) => {
        const summary = task.summary || {
          total: task.items.length,
          video_count: task.video_count || 1,
          student_count: task.items.length,
          completed: 0,
          failed: 0,
          cancelled: 0,
          overall_progress: 0,
        };
        const isMultiVideo = (summary.video_count || 1) > 1;
        const isActive = task.status === "running" || task.status === "pending";
        const isCleaned = Boolean(task.outputs_cleaned);
        const hasOutputs =
          !isCleaned &&
          ((summary.existing_output_files || 0) > 0 || summary.output_dir_exists);
        const canClean = !isActive && hasOutputs;
        const canRetry =
          !isActive &&
          !isCleaned &&
          (summary.failed > 0 || summary.cancelled > 0);
        const isExpanded = state.expandedTasks.has(task.id);

        const encLabel =
          ENCODER_SHORT_LABELS[task.encoder] || task.encoder || "libx264";
        const modeLabel =
          MODE_SHORT_LABELS[task.position_mode] || task.position_mode || "缓慢漂移";
        const speedVal = Number(task.speed_factor || 1.0);
        const speedBadgeHtml =
          speedVal > 1.0
            ? `<span class="speed-badge">${speedVal}x 加速</span>`
            : "";
        const cleanSizeText =
          (summary.output_size_bytes || 0) > 0
            ? ` (${formatBytes(summary.output_size_bytes)})`
            : "";

        const progressClass =
          task.status === "completed"
            ? "success"
            : task.status === "failed"
            ? "danger"
            : "";

        const itemsHtml = isExpanded
          ? `
            <div class="sub-items">
              ${task.items
                .map((it) => {
                  const barCls =
                    it.status === "completed"
                      ? "success"
                      : it.status === "failed"
                      ? "danger"
                      : "";
                  const speedHtml =
                    it.status === "running" && it.speed
                      ? `<span>${escapeHtml(it.speed)}</span>`
                      : "";
                  const itemElapsedHtml = renderElapsedSpan(
                    it.started_at,
                    it.finished_at,
                    it.status === "running",
                    "sub-item-elapsed"
                  );
                  const downloadHtml =
                    it.status === "completed" && !isCleaned && it.output_exists !== false
                      ? `<a class="download-link" href="/api/items/${encodeURIComponent(it.id)}/download">下载 MP4</a>`
                      : it.status === "completed" && (isCleaned || it.output_exists === false)
                      ? '<span class="sub-item-elapsed">已清理</span>'
                      : "";
                  const videoTagHtml = isMultiVideo
                    ? `<span class="sub-item-video-tag" title="${escapeHtml(it.source_filename)}">${escapeHtml(it.source_filename)}</span>`
                    : "";
                  const errHtml = it.error_message
                    ? `<div class="sub-item-error">${escapeHtml(it.error_message)}</div>`
                    : "";
                  return `
                    <div class="sub-item">
                      <div class="sub-item-head">
                        <div class="sub-item-left">
                          <span class="sub-item-student">${escapeHtml(it.student_name)}</span>
                          <span class="sub-item-phone">${escapeHtml(it.student_phone)}</span>
                          ${videoTagHtml}
                        </div>
                        <div class="sub-item-right">
                          ${itemElapsedHtml}
                          ${speedHtml}
                          <span>${Number(it.progress || 0).toFixed(1)}%</span>
                          <span class="badge badge-${escapeHtml(it.status)}">${STATUS_LABELS[it.status] || it.status}</span>
                          ${downloadHtml}
                        </div>
                      </div>
                      <div class="progress-track">
                        <div class="progress-fill ${barCls}" style="width: ${Math.min(100, Number(it.progress || 0))}%"></div>
                      </div>
                      ${errHtml}
                    </div>
                  `;
                })
                .join("")}
            </div>
          `
          : "";

        const taskElapsedHtml = renderElapsedSpan(
          task.started_at || task.created_at,
          task.finished_at,
          isActive,
          "elapsed-pill"
        );

        const scopeMeta = isMultiVideo
          ? `${summary.video_count} 个视频 × ${summary.student_count} 位学员 · 总时长 ${formatDuration(task.video_duration)}`
          : `源视频：${escapeHtml(task.source_filename)}（${formatDuration(task.video_duration)}）`;

        return `
          <div class="task-item-card ${isActive ? "running" : ""}" data-task-id="${escapeHtml(task.id)}">
            <div class="task-top">
              <div>
                <div class="task-title-row">
                  <span class="task-title">${escapeHtml(task.name)}</span>
                  <span class="badge badge-${escapeHtml(task.status)}">${STATUS_LABELS[task.status] || task.status}</span>
                  <span class="encoder-pill">${modeLabel}</span>
                  ${speedBadgeHtml}
                  <span class="encoder-pill">${encLabel}</span>
                  ${taskElapsedHtml}
                  ${isCleaned ? '<span class="badge badge-cleaned">视频已清理</span>' : ""}
                </div>
                <div class="task-meta">
                  ${scopeMeta} · 创建于 ${formatTime(task.created_at)}
                </div>
              </div>
              <div class="task-actions">
                <button type="button" class="btn btn-secondary btn-sm js-toggle-expand">
                  ${isExpanded ? "收起明细" : `展开 (${summary.total})`}
                </button>
                ${
                  !isCleaned && summary.output_dir_exists !== false
                    ? '<button type="button" class="btn btn-secondary btn-sm js-open-folder">打开输出目录</button>'
                    : ""
                }
                ${
                  canClean
                    ? `<button type="button" class="btn btn-danger btn-sm js-clean-outputs">清空视频${cleanSizeText}</button>`
                    : ""
                }
                ${
                  isActive
                    ? '<button type="button" class="btn btn-danger btn-sm js-cancel-task">取消</button>'
                    : ""
                }
                ${
                  canRetry
                    ? '<button type="button" class="btn btn-primary btn-sm js-retry-task">重试失败项</button>'
                    : ""
                }
              </div>
            </div>

            <div class="task-overall">
              <div class="progress-meta">
                <span>已完成 ${summary.completed} / ${summary.total}${summary.failed ? ` · 失败 ${summary.failed}` : ""}</span>
                <span>${Number(summary.overall_progress || 0).toFixed(1)}%</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill ${progressClass}" style="width: ${Math.min(100, Number(summary.overall_progress || 0))}%"></div>
              </div>
            </div>

            ${itemsHtml}
          </div>
        `;
      })
      .join("");

    container.querySelectorAll(".task-item-card").forEach((card) => {
      const taskId = card.dataset.taskId;
      card.querySelector(".js-toggle-expand")?.addEventListener("click", () => {
        if (state.expandedTasks.has(taskId)) {
          state.expandedTasks.delete(taskId);
        } else {
          state.expandedTasks.add(taskId);
        }
        renderTasks();
      });

      card.querySelector(".js-open-folder")?.addEventListener("click", async () => {
        try {
          const res = await apiJson(`/api/tasks/${encodeURIComponent(taskId)}/open-folder`, {
            method: "POST",
          });
          showToast(`已打开目录：${res.path}`);
        } catch (err) {
          showToast(err.message);
        }
      });

      card.querySelector(".js-clean-outputs")?.addEventListener("click", () => {
        const target = state.tasks.find((t) => t.id === taskId);
        if (target) openCleanModal(target);
      });

      card.querySelector(".js-cancel-task")?.addEventListener("click", async () => {
        try {
          const updated = await apiJson(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, {
            method: "POST",
          });
          upsertTask(updated);
          showToast("已请求取消任务");
        } catch (err) {
          showToast(err.message);
        }
      });

      card.querySelector(".js-retry-task")?.addEventListener("click", async () => {
        try {
          const updated = await apiJson(`/api/tasks/${encodeURIComponent(taskId)}/retry`, {
            method: "POST",
          });
          state.expandedTasks.add(taskId);
          upsertTask(updated);
          ensureEventStream(updated);
          showToast("已重新提交失败子项");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
  }

  // ---------- Event Wiring ----------
  function bindEvents() {
    $("videoSourceTabs").querySelectorAll(".mini-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.tab;
        $("videoSourceTabs").querySelectorAll(".mini-tab").forEach((t) => {
          t.classList.toggle("active", t === tab);
        });
        ["upload", "local", "recent"].forEach((name) => {
          $(`panel-${name}`).classList.toggle("hidden", name !== target);
        });
        if (target === "recent") loadRecentVideos();
      });
    });

    const dropzone = $("dropzone");
    const fileInput = $("videoFileInput");
    dropzone.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", (e) => {
      if (e.target.files && e.target.files.length) {
        uploadVideoFiles(e.target.files);
        fileInput.value = "";
      }
    });
    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
      if (e.dataTransfer?.files?.length) {
        uploadVideoFiles(e.dataTransfer.files);
      }
    });

    $("loadLocalVideoBtn").addEventListener("click", loadLocalVideos);
    $("clearVideosBtn").addEventListener("click", clearSelectedVideos);

    $("studentModeTabs").querySelectorAll(".mini-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const mode = tab.dataset.mode;
        state.studentMode = mode;
        $("studentModeTabs").querySelectorAll(".mini-tab").forEach((t) => {
          t.classList.toggle("active", t === tab);
        });
        $("studentPanelPaste").classList.toggle("hidden", mode !== "paste");
        $("studentPanelTable").classList.toggle("hidden", mode !== "table");
        if (mode === "table") renderStudentTable();
        updateSubmitButton();
      });
    });

    $("studentsPasteInput").addEventListener("input", scheduleParsePaste);

    $("movePasteToTableBtn").addEventListener("click", () => {
      if (!state.parsedPaste.students.length) return;
      state.tableStudents = state.parsedPaste.students.map((s) => ({ ...s }));
      state.studentMode = "table";
      $("studentModeTabs").querySelectorAll(".mini-tab").forEach((t) => {
        t.classList.toggle("active", t.dataset.mode === "table");
      });
      $("studentPanelPaste").classList.add("hidden");
      $("studentPanelTable").classList.remove("hidden");
      renderStudentTable();
      updateSubmitButton();
      showToast(`已导入 ${state.tableStudents.length} 位学员到表格`);
    });

    $("addStudentRowBtn").addEventListener("click", () => {
      state.tableStudents.push({ name: "", phone: "" });
      renderStudentTable();
    });

    $("clearStudentRowsBtn").addEventListener("click", () => {
      state.tableStudents = [{ name: "", phone: "" }];
      renderStudentTable();
      updateSubmitButton();
    });

    $("taskForm").addEventListener("submit", handleSubmitTask);
    $("refreshTasksBtn").addEventListener("click", loadTasks);

    $("taskFilterTabs").querySelectorAll(".mini-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const nextFilter = tab.dataset.filter;
        if (nextFilter === state.taskFilter) return;
        state.taskFilter = nextFilter;
        state.taskPage = 1;
        syncTaskFilterTabs();
        loadTasks();
      });
    });

    $("pageSizeSelect").addEventListener("change", (e) => {
      state.taskPageSize = Number(e.target.value) || 5;
      state.taskPage = 1;
      loadTasks();
    });

    $("confirmSubmitBtn").addEventListener("click", executeConfirmedTask);
    $("confirmCancelBtn").addEventListener("click", closeConfirmModal);
    $("confirmModalClose").addEventListener("click", closeConfirmModal);
    $("confirmModal").addEventListener("click", (e) => {
      if (e.target === $("confirmModal")) closeConfirmModal();
    });

    $("cleanConfirmBtn").addEventListener("click", executeCleanTaskOutputs);
    $("cleanCancelBtn").addEventListener("click", closeCleanModal);
    $("cleanModalClose").addEventListener("click", closeCleanModal);
    $("cleanModal").addEventListener("click", (e) => {
      if (e.target === $("cleanModal")) closeCleanModal();
    });

    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("confirmModal").classList.contains("hidden")) {
        closeConfirmModal();
      }
      if (!$("cleanModal").classList.contains("hidden")) {
        closeCleanModal();
      }
    });
  }

  // ---------- Init ----------
  bindEvents();
  renderStudentTable();
  renderSpeedOptions([]);
  loadSystemInfo();
  loadRecentVideos();
  loadTasks();
  setInterval(tickLiveElapsed, 1000);
})();

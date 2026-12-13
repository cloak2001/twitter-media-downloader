const state = {
  settings: null,
  currentInspect: null,
  lastClipboardSeen: "",
  pollTimer: null,
  clipboardTimer: null,
  pollFailures: 0,
};

const el = {
  urlInput: document.getElementById("urlInput"),
  clearInputBtn: document.getElementById("clearInputBtn"),
  pasteBtn: document.getElementById("pasteBtn"),
  fetchBtn: document.getElementById("fetchBtn"),
  inspectForm: document.getElementById("inspectForm"),
  autoDownloadToggle: document.getElementById("autoDownloadToggle"),
  clipboardWatchToggle: document.getElementById("clipboardWatchToggle"),
  savePathHint: document.getElementById("savePathHint"),
  statusBanner: document.getElementById("statusBanner"),
  previewSection: document.getElementById("previewSection"),
  tweetAuthor: document.getElementById("tweetAuthor"),
  tweetText: document.getElementById("tweetText"),
  extractorBadge: document.getElementById("extractorBadge"),
  mediaGrid: document.getElementById("mediaGrid"),
  downloadsList: document.getElementById("downloadsList"),
  clearHistoryBtn: document.getElementById("clearHistoryBtn"),
  openFolderBtn: document.getElementById("openFolderBtn"),
  settingsBtn: document.getElementById("settingsBtn"),
  settingsModal: document.getElementById("settingsModal"),
  closeSettingsBtn: document.getElementById("closeSettingsBtn"),
  cancelSettingsBtn: document.getElementById("cancelSettingsBtn"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),
  browseFolderBtn: document.getElementById("browseFolderBtn"),
  settingDownloadDir: document.getElementById("settingDownloadDir"),
  settingGifOutput: document.getElementById("settingGifOutput"),
  settingCookiesBrowser: document.getElementById("settingCookiesBrowser"),
  settingGifFps: document.getElementById("settingGifFps"),
  settingGifWidth: document.getElementById("settingGifWidth"),
  settingsStatus: document.getElementById("settingsStatus"),
  pillYtdlp: document.getElementById("pillYtdlp"),
  pillFfmpeg: document.getElementById("pillFfmpeg"),
};

const TWITTER_URL_RE = /(?:https?:\/\/)?(?:[a-zA-Z0-9-]+\.)*(?:twitter\.com|x\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|t\.co|video\.twimg\.com)\/\S+/i;

function showBanner(message, type = "info") {
  el.statusBanner.textContent = message;
  el.statusBanner.className = `status-banner ${type}`;
}

function hideBanner() {
  el.statusBanner.className = "status-banner hidden";
  el.statusBanner.textContent = "";
}

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  for (const u of units) {
    if (val < 1024 || u === "GB") return `${val.toFixed(u === "B" ? 0 : 1)} ${u}`;
    val /= 1024;
  }
  return "";
}

function formatDuration(sec) {
  if (!sec && sec !== 0) return "";
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `Request failed (${resp.status})`);
  }
  return data;
}

async function loadHealthAndSettings() {
  const health = await api("/api/health");
  state.settings = health.settings;

  el.pillYtdlp.className = `pill ${health.yt_dlp_available ? "ok" : "warn"}`;
  el.pillYtdlp.textContent = health.yt_dlp_available ? "yt-dlp ready" : "yt-dlp missing";
  el.pillFfmpeg.className = `pill ${health.ffmpeg_available ? "ok" : "warn"}`;
  el.pillFfmpeg.textContent = health.ffmpeg_available ? "ffmpeg ready" : "ffmpeg missing";

  applySettingsToUI(health.settings);
}

function applySettingsToUI(cfg) {
  if (!cfg) return;
  state.settings = cfg;
  el.autoDownloadToggle.checked = Boolean(cfg.auto_download_on_paste);
  el.clipboardWatchToggle.checked = Boolean(cfg.clipboard_watch);
  el.savePathHint.textContent = `Saving to: ${cfg.download_dir}`;
  el.savePathHint.title = cfg.download_dir;
  configureClipboardWatcher();
}

async function saveQuickToggle(updates) {
  const updated = await api("/api/settings", {
    method: "POST",
    body: JSON.stringify(updates),
  });
  applySettingsToUI(updated);
}

async function inspectUrl(rawUrl, { fromAutoPaste = false } = {}) {
  const url = (rawUrl || el.urlInput.value || "").trim();
  if (!url) {
    showBanner("Paste a Twitter / X link first.", "error");
    return;
  }

  el.fetchBtn.disabled = true;
  el.fetchBtn.textContent = "Fetching...";
  showBanner("Looking up Twitter/X media...", "info");

  try {
    const result = await api("/api/inspect", {
      method: "POST",
      body: JSON.stringify({ url }),
    });
    state.currentInspect = result;
    renderInspectResult(result);
    hideBanner();

    if (fromAutoPaste && state.settings?.auto_download_on_paste && result.items?.length) {
      const first = result.items[0];
      const defaultFmt = first.media_type === "gif" ? (state.settings.default_gif_output || "mp4") : "mp4";
      const bestQuality = first.qualities?.[0]?.id || "best";
      await queueDownload(first, { targetFormat: defaultFmt, quality: bestQuality });
      showBanner("Link pasted — download started automatically!", "success");
    }
  } catch (err) {
    el.previewSection.classList.add("hidden");
    showBanner(err.message || "Could not load media for that link.", "error");
  } finally {
    el.fetchBtn.disabled = false;
    el.fetchBtn.textContent = "Fetch Media";
  }
}

function renderInspectResult(result) {
  el.tweetAuthor.textContent = `${result.author_name} (@${result.author_handle})`;
  el.tweetText.textContent = result.text || "";
  el.extractorBadge.textContent = `via ${result.extractor_used}`;
  el.mediaGrid.innerHTML = "";

  for (const item of result.items || []) {
    const card = document.createElement("div");
    card.className = "media-item";

    const previewBox = document.createElement("div");
    previewBox.className = "media-preview-box";

    if (item.preview_url) {
      const video = document.createElement("video");
      video.src = item.preview_url;
      video.controls = true;
      video.playsInline = true;
      video.setAttribute("referrerpolicy", "no-referrer");
      if (item.thumbnail) video.poster = item.thumbnail;
      if (item.media_type === "gif") {
        video.autoplay = true;
        video.loop = true;
        video.muted = true;
      }
      previewBox.appendChild(video);
    } else if (item.thumbnail) {
      const img = document.createElement("img");
      img.src = item.thumbnail;
      img.setAttribute("referrerpolicy", "no-referrer");
      previewBox.appendChild(img);
    }

    const badge = document.createElement("span");
    badge.className = `media-type-badge ${item.media_type === "gif" ? "gif" : "video"}`;
    const durText = item.duration ? ` • ${formatDuration(item.duration)}` : "";
    badge.textContent = `${item.media_type === "gif" ? "GIF" : "VIDEO"}${durText}`;
    previewBox.appendChild(badge);

    const controls = document.createElement("div");
    controls.className = "media-controls";

    const row = document.createElement("div");
    row.className = "control-row";

    const formatSelect = document.createElement("select");
    formatSelect.innerHTML = `
      <option value="mp4">MP4 Video</option>
      <option value="gif">Animated .GIF</option>
    `;
    if (item.media_type === "gif" && state.settings?.default_gif_output === "gif") {
      formatSelect.value = "gif";
    }

    const qualitySelect = document.createElement("select");
    for (const q of item.qualities || []) {
      const opt = document.createElement("option");
      opt.value = q.id;
      const sizeStr = q.filesize_bytes ? ` (~${formatBytes(q.filesize_bytes)})` : "";
      opt.textContent = `${q.label}${sizeStr}`;
      qualitySelect.appendChild(opt);
    }

    const syncFormatUI = () => {
      qualitySelect.disabled = formatSelect.value === "gif";
    };
    formatSelect.addEventListener("change", syncFormatUI);
    syncFormatUI();

    row.appendChild(formatSelect);
    row.appendChild(qualitySelect);

    const dlBtn = document.createElement("button");
    dlBtn.type = "button";
    dlBtn.className = "btn btn-primary";
    dlBtn.textContent = item.media_type === "gif" ? "Download GIF / Video" : "Download Video";
    dlBtn.addEventListener("click", async () => {
      dlBtn.disabled = true;
      dlBtn.textContent = "Starting...";
      try {
        await queueDownload(item, {
          targetFormat: formatSelect.value,
          quality: qualitySelect.value,
        });
      } catch (err) {
        showBanner(err.message, "error");
      } finally {
        dlBtn.disabled = false;
        dlBtn.textContent = item.media_type === "gif" ? "Download GIF / Video" : "Download Video";
      }
    });

    controls.appendChild(row);
    controls.appendChild(dlBtn);
    card.appendChild(previewBox);
    card.appendChild(controls);
    el.mediaGrid.appendChild(card);
  }

  el.previewSection.classList.remove("hidden");
}

async function queueDownload(item, { targetFormat, quality }) {
  const chosenQ = (item.qualities || []).find((q) => q.id === quality);
  await api("/api/download", {
    method: "POST",
    body: JSON.stringify({
      source_url: item.source_url,
      title: item.title,
      author_handle: item.author_handle,
      tweet_id: item.tweet_id,
      media_index: item.index,
      media_type: item.media_type,
      target_format: targetFormat,
      quality,
      thumbnail: item.thumbnail,
      direct_url: chosenQ?.direct_url || item.direct_download_url || null,
    }),
  });
  await refreshJobs();
}

async function refreshJobs() {
  try {
    const data = await api("/api/jobs");
    if (state.pollFailures >= 2) {
      hideBanner();
    }
    state.pollFailures = 0;
    renderDownloads(data.jobs || [], data.history || []);
  } catch {
    state.pollFailures += 1;
    if (state.pollFailures === 2) {
      showBanner("Lost connection to local backend server. Please relaunch via Launch Twitter Downloader.bat.", "error");
    }
  }
}

function renderDownloads(activeAndSessionJobs, history) {
  const seenIds = new Set();
  const merged = [];

  for (const job of activeAndSessionJobs) {
    seenIds.add(job.job_id);
    merged.push(job);
  }
  for (const item of history) {
    if (!seenIds.has(item.job_id)) {
      merged.push(item);
    }
  }

  if (!merged.length) {
    el.downloadsList.innerHTML = `<div class="empty-state">Paste a Twitter or X link above to download a video or GIF.</div>`;
    return;
  }

  el.downloadsList.innerHTML = "";
  for (const job of merged) {
    const row = document.createElement("div");
    row.className = "job-row";

    if (job.thumbnail) {
      const thumb = document.createElement("img");
      thumb.className = "job-thumb";
      thumb.src = job.thumbnail;
      thumb.setAttribute("referrerpolicy", "no-referrer");
      row.appendChild(thumb);
    }

    const info = document.createElement("div");
    info.className = "job-info";

    const titleLine = document.createElement("div");
    titleLine.className = "job-title-line";

    const fmtBadge = document.createElement("span");
    fmtBadge.className = `fmt-badge ${job.target_format === "gif" ? "gif" : "mp4"}`;
    fmtBadge.textContent = job.target_format || "mp4";

    const name = document.createElement("span");
    name.className = "job-filename";
    name.textContent = job.filename || job.title || "Twitter Media";

    titleLine.appendChild(fmtBadge);
    titleLine.appendChild(name);
    info.appendChild(titleLine);

    const meta = document.createElement("div");
    meta.className = "job-meta";

    if (job.status === "completed") {
      const sizeStr = job.file_size ? formatBytes(job.file_size) : "Saved";
      meta.innerHTML = `<span>@${escapeHtml(job.author_handle || "twitter")}</span><span>${sizeStr}</span><span>Completed</span>`;
    } else if (job.status === "failed" || job.status === "cancelled") {
      meta.innerHTML = `<span style="color:#fca5a5">${escapeHtml(job.error || job.status)}</span>`;
    } else {
      const parts = [job.status === "converting" ? "Converting to GIF..." : `Downloading ${job.progress || 0}%`];
      if (job.speed) parts.push(job.speed);
      if (job.eta) parts.push(`ETA ${job.eta}`);
      meta.textContent = parts.join(" • ");
    }
    info.appendChild(meta);

    if (["queued", "downloading", "converting"].includes(job.status)) {
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = `progress-fill ${job.status === "converting" ? "converting" : ""}`;
      fill.style.width = `${Math.max(4, job.progress || 0)}%`;
      track.appendChild(fill);
      info.appendChild(track);
    }

    const actions = document.createElement("div");
    actions.className = "job-actions";

    if (["queued", "downloading", "converting"].includes(job.status)) {
      const cancelBtn = document.createElement("button");
      cancelBtn.className = "btn btn-danger btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.onclick = async () => {
        await api(`/api/jobs/${job.job_id}/cancel`, { method: "POST" });
        refreshJobs();
      };
      actions.appendChild(cancelBtn);
    } else if (job.status === "completed" && job.output_path) {
      const openBtn = document.createElement("button");
      openBtn.className = "btn btn-secondary btn-sm";
      openBtn.textContent = "Open";
      openBtn.onclick = () => api("/api/open-file", { method: "POST", body: JSON.stringify({ path: job.output_path }) });

      const folderBtn = document.createElement("button");
      folderBtn.className = "btn btn-secondary btn-sm";
      folderBtn.textContent = "Folder";
      folderBtn.onclick = () => api("/api/open-folder", { method: "POST", body: JSON.stringify({ path: job.output_path }) });

      actions.appendChild(openBtn);
      actions.appendChild(folderBtn);
    }

    row.appendChild(info);
    row.appendChild(actions);
    el.downloadsList.appendChild(row);
  }
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function readClipboardAny() {
  if (navigator.clipboard && navigator.clipboard.readText) {
    try {
      const text = await navigator.clipboard.readText();
      if (text) return text;
    } catch {
      // Fall back to OS clipboard endpoint
    }
  }
  const data = await api("/api/clipboard");
  return data.text || "";
}

async function checkClipboardForNewTwitterLink() {
  if (!state.settings?.clipboard_watch) return;
  try {
    const data = await api("/api/clipboard");
    const text = (data.text || "").trim();
    if (!text || text === state.lastClipboardSeen) return;
    if (TWITTER_URL_RE.test(text)) {
      state.lastClipboardSeen = text;
      el.urlInput.value = text;
      syncClearButton();
      await inspectUrl(text, { fromAutoPaste: true });
    }
  } catch {
    // Ignore clipboard check errors
  }
}

function configureClipboardWatcher() {
  if (state.clipboardTimer) {
    clearInterval(state.clipboardTimer);
    state.clipboardTimer = null;
  }
  if (state.settings?.clipboard_watch) {
    state.clipboardTimer = setInterval(checkClipboardForNewTwitterLink, 2000);
  }
}

function syncClearButton() {
  el.clearInputBtn.classList.toggle("hidden", !el.urlInput.value.trim());
}

// Event Listeners
el.urlInput.addEventListener("input", syncClearButton);

el.urlInput.addEventListener("paste", () => {
  setTimeout(() => {
    syncClearButton();
    const val = el.urlInput.value.trim();
    if (val) {
      state.lastClipboardSeen = val;
      inspectUrl(val, { fromAutoPaste: true });
    }
  }, 15);
});

el.clearInputBtn.addEventListener("click", () => {
  el.urlInput.value = "";
  syncClearButton();
  hideBanner();
  el.urlInput.focus();
});

el.pasteBtn.addEventListener("click", async () => {
  try {
    const text = (await readClipboardAny()).trim();
    if (!text) {
      showBanner("Your clipboard is currently empty.", "error");
      return;
    }
    el.urlInput.value = text;
    state.lastClipboardSeen = text;
    syncClearButton();
    await inspectUrl(text, { fromAutoPaste: true });
  } catch (err) {
    showBanner(err.message || "Could not read clipboard.", "error");
  }
});

el.inspectForm.addEventListener("submit", (e) => {
  e.preventDefault();
  inspectUrl(el.urlInput.value, { fromAutoPaste: false });
});

el.autoDownloadToggle.addEventListener("change", () => {
  saveQuickToggle({ auto_download_on_paste: el.autoDownloadToggle.checked });
});

el.clipboardWatchToggle.addEventListener("change", async () => {
  if (el.clipboardWatchToggle.checked) {
    try {
      const clip = await api("/api/clipboard");
      state.lastClipboardSeen = (clip.text || "").trim();
    } catch {
      // Ignore
    }
  }
  await saveQuickToggle({ clipboard_watch: el.clipboardWatchToggle.checked });
});

el.openFolderBtn.addEventListener("click", () => {
  api("/api/open-folder", { method: "POST", body: JSON.stringify({}) });
});

el.clearHistoryBtn.addEventListener("click", async () => {
  await api("/api/history/clear", { method: "POST" });
  await refreshJobs();
});

// Settings Modal
function showSettingsStatus(message, type = "error") {
  el.settingsStatus.textContent = message;
  el.settingsStatus.className = `status-banner ${type}`;
}

function hideSettingsStatus() {
  el.settingsStatus.textContent = "";
  el.settingsStatus.className = "status-banner hidden";
}

function openSettings() {
  if (!state.settings) {
    showBanner("Cannot open settings because the backend server is not connected.", "error");
    return;
  }
  hideSettingsStatus();
  el.settingDownloadDir.value = state.settings.download_dir || "";
  el.settingGifOutput.value = state.settings.default_gif_output || "mp4";
  el.settingCookiesBrowser.value = state.settings.cookies_browser || "";
  el.settingGifFps.value = String(state.settings.gif_fps || 15);
  el.settingGifWidth.value = String(state.settings.gif_width ?? 480);
  el.settingsModal.classList.remove("hidden");
}

function closeSettings() {
  hideSettingsStatus();
  el.settingsModal.classList.add("hidden");
}

el.settingsBtn.addEventListener("click", openSettings);
el.closeSettingsBtn.addEventListener("click", closeSettings);
el.cancelSettingsBtn.addEventListener("click", closeSettings);
el.settingsModal.addEventListener("click", (e) => {
  if (e.target === el.settingsModal) closeSettings();
});

el.browseFolderBtn.addEventListener("click", async () => {
  hideSettingsStatus();
  el.browseFolderBtn.disabled = true;
  el.browseFolderBtn.textContent = "Opening...";
  try {
    const res = await api("/api/settings/browse-folder", { method: "POST" });
    if (!res.cancelled && res.settings) {
      el.settingDownloadDir.value = res.settings.download_dir;
      applySettingsToUI(res.settings);
      showSettingsStatus("Download folder updated.", "success");
    }
  } catch (err) {
    showSettingsStatus(err.message || "Could not open folder picker. Is the backend running?", "error");
  } finally {
    el.browseFolderBtn.disabled = false;
    el.browseFolderBtn.textContent = "Browse...";
  }
});

el.saveSettingsBtn.addEventListener("click", async () => {
  hideSettingsStatus();
  el.saveSettingsBtn.disabled = true;
  el.saveSettingsBtn.textContent = "Saving...";
  try {
    const updated = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        download_dir: el.settingDownloadDir.value.trim(),
        default_gif_output: el.settingGifOutput.value,
        cookies_browser: el.settingCookiesBrowser.value,
        gif_fps: Number(el.settingGifFps.value),
        gif_width: Number(el.settingGifWidth.value),
      }),
    });
    applySettingsToUI(updated);
    closeSettings();
    showBanner("Settings saved.", "success");
  } catch (err) {
    showSettingsStatus(err.message || "Could not save settings.", "error");
  } finally {
    el.saveSettingsBtn.disabled = false;
    el.saveSettingsBtn.textContent = "Save Settings";
  }
});

window.addEventListener("focus", () => {
  checkClipboardForNewTwitterLink();
});

window.addEventListener("pagehide", () => {
  if (navigator.sendBeacon) {
    navigator.sendBeacon("/api/shutdown", "{}");
  }
});

// Initialize
(async function init() {
  try {
    await loadHealthAndSettings();
    await refreshJobs();
    state.pollTimer = setInterval(refreshJobs, 900);
  } catch {
    showBanner("Could not connect to local backend. Launch the app using Launch Twitter Downloader.bat.", "error");
  }
})();

import { Channel, invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { Command } from "@tauri-apps/plugin-shell";
import { open as _open, save, confirm as tauriConfirm, message as tauriMessage } from "@tauri-apps/plugin-dialog";
import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { join } from "@tauri-apps/api/path";
import { initPreview, loadKeepingTransport, previewSeekOnceLoaded, previewFile, previewDcp, previewTimeline, cancelTimelineRender, watchPreviewTimelinePosition, stopPreview, PREVIEW_SHORTCUTS, isPreviewVisible, setPreviewCrop, setPreviewSubtitleFile, watchPreviewShown } from "../../extern/guikit/src/preview.js";
import { previewTarget, previewButtonEnabled, previewButtonTitle, sourcePreviewTarget, PREVIEW_KIND_SOURCE } from "../../extern/guikit/src/preview-target.js";
import { initPlaylist, addToPlaylist } from "../../extern/guikit/src/playlist.js";
import { initPlayerControlsPanel } from "../../extern/guikit/src/player-controls-panel.js";
import { initJobsPanel, refreshJobs, startJobsPolling, stopJobsPolling } from "../../extern/guikit/src/jobs.js";
import * as buildsInFlight from "../../extern/guikit/src/builds-in-flight.js";
import { initTimeline, loadTimelineFromCpl } from "./timeline.js";
import { initTimelineEditor, playTimelineFromPlayhead, playsWholeTimeline, setTimeline as showTimelineInEditor, setPlayhead as setEditorPlayhead, baseClipsInOrder, clipAtFrame, followTimelinePosition } from "../../extern/guikit/src/timeline-editor.js";
import {
  DEFAULT_TIMELINE_FPS,
  TIMELINE_KIND_BY_ASSET_TYPE,
  clipIndexShowing as clipIndexShowingInTimeline,
  clipPreviewSubtitle,
  clipUnprobed,
  emptyTimeline,
  ffprobeVideoInfo,
  firstSoundAsset,
  parseFrameRate,
  timelineFrameAtSourceFrame,
  timelineWire,
  withFirstClipRate,
  withImportedAsset,
  withNoAudioStream,
  withoutAsset,
  withReelStartingClipsPlaced,
  withUnplacedAssetsFilled,
} from "../../extern/guikit/src/composition-timeline.js";
import {
  DURATION_SPEC,
  compositionsRequest,
  durationFrames,
  everySingleClipProbed,
  sharedClipStillLength,
  sharedClipTrimSpecs,
  timelinesSetClipLengths,
  waitsForClipLengths,
  withClipStillLength,
  withClipTrims,
  withProbedSource,
} from "./composition-request.js";
import { initShortcuts, setActionButtonTooltip } from "../../extern/guikit/src/shortcuts.js";
import { rememberFinishedBuild, finishedBuildRequest, forgetFinishedBuild } from "../../extern/guikit/src/finished-builds.js";
import { THEME_SHORTCUT, POST_BUILD_SHORTCUTS, sidebarViewShortcuts } from "../../extern/guikit/src/shared-shortcuts.js";
import { escapeHtml } from "../../extern/guikit/src/html.js";
import { initLoudnessPanel, initLoudnessToolPanel, optionalNumber } from "../../extern/guikit/src/loudness-panel.js";
import { runWithProgress } from "../../extern/guikit/src/sidecar-progress.js";
import { audioMapTable } from "../../extern/guikit/src/audio-map-matrix.js";
import { PROJECT_BUTTON_SHORTCUTS } from "./shortcut-bindings.js";
import { showHintsDialog } from "./hints-dialog.js";
import { askForText } from "../../extern/guikit/src/text-dialog.js";
import { progressStatsText, stageLabel, titleStatusForProgress } from "./build-progress.js";
import { notifyBuildComplete } from "./build-notification.js";
import { initProjects, saveProjectBesidePackage, existsInScope, packagePathBeside, projectPathBeside, moveProjectFile, addRecentProject, getRecentProjects, renderRecentProjects, setWindowTitleStatus } from "../../extern/guikit/src/project.js";
import { serializeForm, restoreFormState, audioMapCells, OUTPUT_FIELDS, TEXT_FIELDS, PROJECT_FILE_VERSION, PROJECT_FILE_MIGRATIONS } from "./project-form.js";
import { loadComponentVersions } from "../../extern/guikit/src/component-versions.js";
import { documentsOrHomeDir } from "../../extern/guikit/src/folders.js";
import { initGpuSettings, fillGpuSettings, gpuSettingsFromForm, uncheckGpu, applyGpuSetting } from "../../extern/guikit/src/gpu-settings.js";
import { initPreviewResize } from "../../extern/guikit/src/preview-resize.js";
import { initProjectPropertiesLayout, syncPreviewDock } from "../../extern/guikit/src/properties-layout.js";
import { setDragLabel } from "../../extern/guikit/src/drag-label.js";

initPreviewResize("imfwizard");
initProjectPropertiesLayout("imfwizard");

// === Browse wrapper ===
const LAST_BROWSE_DIR_KEY = "imfwizard-last-browse-dir";
let lastBrowseDir = localStorage.getItem(LAST_BROWSE_DIR_KEY);
async function open(opts = {}) {
  const result = await _open({ ...opts, defaultPath: opts.defaultPath || lastBrowseDir || undefined });
  if (result) {
    lastBrowseDir = opts.directory ? result : result.replace(/[/\\][^/\\]*$/, '');
    localStorage.setItem(LAST_BROWSE_DIR_KEY, lastBrowseDir);
  }
  return result;
}

// === Sidebar navigation ===
document.querySelectorAll(".sidebar-btn[data-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".sidebar-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    btn.classList.add("active");
    const view = document.getElementById(`view-${btn.dataset.view}`);
    if (view) view.classList.add("active");

    if (btn.dataset.view === "jobs") { refreshJobs(); startJobsPolling(); }
    else { stopJobsPolling(); }
  });
});

initGpuSettings();

// === Theme toggle ===
function applyTheme(theme) {
  const light = theme === "light";
  document.body.classList.toggle("light", light);
  const btn = document.getElementById("theme-toggle");
  if (btn) btn.textContent = light ? "☀️" : "🌙";
}

document.getElementById("theme-toggle")?.addEventListener("click", () => {
  const theme = document.body.classList.contains("light") ? "dark" : "light";
  applyTheme(theme);
  savePrefs({ ...getPrefs(), theme });
});

// === Keyboard shortcuts ===
function switchView(viewName) {
  document.querySelectorAll(".sidebar-btn").forEach((b) => b.classList.remove("active"));
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  const btn = document.querySelector(`.sidebar-btn[data-view="${viewName}"]`);
  if (btn) btn.classList.add("active");
  const view = document.getElementById(`view-${viewName}`);
  if (view) view.classList.add("active");
  if (viewName === "jobs") { refreshJobs(); startJobsPolling(); } else { stopJobsPolling(); }
  syncPreviewDock();
}

const SHORTCUTS_KEY = "imfwizard-shortcuts";

initShortcuts({
  storageKey: SHORTCUTS_KEY,
  actions: [...PROJECT_BUTTON_SHORTCUTS, ...sidebarViewShortcuts(switchView), ...PREVIEW_SHORTCUTS, ...POST_BUILD_SHORTCUTS, THEME_SHORTCUT],
});

// === Preferences ===
const PREFS_KEY = "imfwizard-preferences";
const AUTOMATIC_ENCODE_THREADS = 0;
const PREF_DEFAULTS = {
  outputDir: "",
  showHintsBeforeBuild: true, detectPictureFindings: false, verifyAfterBuild: true, gpu: false,
  gpuLicense: "", gpuRegistrationUrl: "", encodeThreads: AUTOMATIC_ENCODE_THREADS,
  theme: "dark",
};

let currentPreferences = { ...PREF_DEFAULTS };

function getPrefs() {
  return { ...currentPreferences };
}

async function savePrefs(prefs) {
  currentPreferences = { ...PREF_DEFAULTS, ...prefs };
  try {
    await invoke("save_preferences", { preferences: currentPreferences });
    return true;
  } catch (error) {
    setStatus(`Could not save settings: ${error}`);
    return false;
  }
}

async function initializePreferences() {
  try {
    const loaded = await invoke("load_preferences");
    let legacy = {};
    try {
      legacy = JSON.parse(localStorage.getItem(PREFS_KEY)) || {};
    } catch {
      localStorage.removeItem(PREFS_KEY);
    }
    if (Object.keys(legacy).length > 0) {
      const migrated = { ...PREF_DEFAULTS, ...loaded, ...legacy };
      delete migrated._version;
      currentPreferences = migrated;
      if (await savePrefs(migrated)) localStorage.removeItem(PREFS_KEY);
    } else {
      currentPreferences = { ...PREF_DEFAULTS, ...loaded };
    }
  } catch (error) {
    setStatus(`Could not load settings: ${error}`);
  }

  loadSettings();
  const preferences = getPrefs();
  applyTheme(preferences.theme);
  await applyGpuPreference(preferences);
  await loadComponentVersions(invoke);
}

function loadSettings() {
  const prefs = getPrefs();
  const map = {
    "set-output-dir": prefs.outputDir,
    "set-encode-threads": prefs.encodeThreads || "",
  };
  for (const [id, val] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (el) el.value = val;
  }
  const showHints = document.getElementById("set-show-hints");
  if (showHints) showHints.checked = prefs.showHintsBeforeBuild;
  const detectPictureFindings = document.getElementById("set-detect-picture-findings");
  if (detectPictureFindings) detectPictureFindings.checked = prefs.detectPictureFindings;
  const verifyAfterBuild = document.getElementById("set-verify-after-build");
  if (verifyAfterBuild) verifyAfterBuild.checked = prefs.verifyAfterBuild;
  fillGpuSettings(prefs);
}

async function applyGpuPreference(prefs) {
  const gpuFailure = await applyGpuSetting(prefs, prefs.encodeThreads);
  if (!gpuFailure) return true;
  setStatus(`GPU encoding unavailable: ${gpuFailure}`);
  uncheckGpu();
  await savePrefs({ ...getPrefs(), gpu: false });
  return false;
}

document.getElementById("settings-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const prefs = {
    ...getPrefs(),
    outputDir: document.getElementById("set-output-dir")?.value,
    showHintsBeforeBuild: !!document.getElementById("set-show-hints")?.checked,
    detectPictureFindings: !!document.getElementById("set-detect-picture-findings")?.checked,
    verifyAfterBuild: !!document.getElementById("set-verify-after-build")?.checked,
    ...gpuSettingsFromForm(),
    encodeThreads:
      parseInt(document.getElementById("set-encode-threads")?.value) || AUTOMATIC_ENCODE_THREADS,
  };
  if (!await applyGpuPreference(prefs)) return;
  if (!await savePrefs(prefs)) return;
  setStatus("Settings saved");
});

// Advisory findings the pre-build check made. Returns true to build anyway.
function askToBuildAnyway(hints) {
  return showHintsDialog(hints, {
    dialog: document.getElementById("hints-dialog"),
    list: document.getElementById("hints-list"),
    silence: document.getElementById("hints-silence"),
    buildButton: document.getElementById("hints-build"),
    backButton: document.getElementById("hints-back"),
    onSilence: () => savePrefs({ ...getPrefs(), showHintsBeforeBuild: false }),
    onClose: loadSettings,
  });
}

document.getElementById("set-reset")?.addEventListener("click", async () => {
  try {
    await invoke("reset_preferences");
    localStorage.removeItem(PREFS_KEY);
    location.reload();
  } catch (error) {
    setStatus(`Could not reset settings: ${error}`);
  }
});

const preferencesLoaded = initializePreferences();

// === Project State ===
const project = {
  title: "",
  assets: [],
  compositions: [
    { id: 1, name: "Main", contentKind: "feature", timeline: emptyTimeline(DEFAULT_TIMELINE_FPS) }
  ],
  activeComposition: 0,
};

// the timeline holds asset ids
function activeTimeline() {
  return project.compositions[project.activeComposition].timeline;
}

function storeActiveTimeline(timeline) {
  project.compositions[project.activeComposition].timeline = timeline;
}

function assetById(assetId) {
  return project.assets.find((asset) => asset.id === assetId);
}

function assetPath(assetId) {
  return assetById(assetId).path;
}

let nextAssetId = 1;

// === Drop overlay ===
const dropOverlay = document.getElementById("drop-overlay");
document.addEventListener("dragover", (e) => { e.preventDefault(); if (dropOverlay) dropOverlay.hidden = false; });
document.addEventListener("dragleave", (e) => { if (e.relatedTarget === null && dropOverlay) dropOverlay.hidden = true; });
document.addEventListener("drop", (e) => {
  e.preventDefault();
  if (dropOverlay) dropOverlay.hidden = true;
  const files = e.dataTransfer?.files;
  if (files) for (const f of files) importAssetFromPath(f.path || f.name, guessType(f.name));
});

function guessType(name) {
  const ext = name.split('.').pop().toLowerCase();
  if (['mp4','mkv','mov','avi','mxf','webm','j2c','tiff','tif','dpx','exr'].includes(ext)) return 'video';
  if (['wav','aiff','flac','mp3','pcm'].includes(ext)) return 'audio';
  if (['xml','ttml','srt','imsc'].includes(ext)) return 'subtitle';
  return 'video';
}

// === Asset import ===
document.getElementById("import-video")?.addEventListener("click", async () => {
  const path = await open({ directory: false, multiple: false,
    filters: [
      { name: 'Video', extensions: ['mp4','mkv','mov','avi','mxf','webm'] },
      { name: 'Image', extensions: ['png','jpg','jpeg','tif','tiff','bmp','dpx','exr'] },
      { name: 'All', extensions: ['*'] },
    ]
  });
  if (path) importAssetFromPath(path, 'video');
});

document.getElementById("import-image-sequence")?.addEventListener("click", async () => {
  const path = await open({ directory: true });
  if (path) importAssetFromPath(path, 'video');
});

document.getElementById("import-audio")?.addEventListener("click", async () => {
  const path = await open({ directory: false, multiple: false,
    filters: [{ name: 'Audio', extensions: ['wav','aiff','flac'] }, { name: 'All', extensions: ['*'] }]
  });
  if (path) importAssetFromPath(path, 'audio');
});

document.getElementById("import-subtitle")?.addEventListener("click", async () => {
  const path = await open({ directory: false, multiple: false,
    filters: [{ name: 'Subtitle', extensions: ['xml','ttml','imsc','srt','vtt','webvtt','ass','ssa','pac','stl','scc','fcpxml','mks','mkv'] }, { name: 'All', extensions: ['*'] }]
  });
  if (path) importAssetFromPath(path, 'subtitle');
});

function fillTimelineFromUnplacedAssets() {
  storeActiveTimeline(withUnplacedAssetsFilled(activeTimeline(), project.assets));
}

function importAssetFromPath(path, type) {
  const name = path.split(/[/\\]/).pop();
  const asset = { id: nextAssetId++, type, path, name, meta: '' };
  project.assets.push(asset);
  storeActiveTimeline(withImportedAsset(activeTimeline(), asset));

  renderAssets();
  showActiveTimeline();
  setStatus(`Imported: ${name}`);

  if (type === 'video') probeImportedPicture(asset);
}

// ffprobe reads 25 fps from a single image, which is no rate the still has
async function probeImportedPicture(asset) {
  let length, info;
  try {
    [length, info] = await Promise.all([probeSourceLength(asset), probeVideo(asset.path)]);
  } catch (error) {
    if (!project.assets.includes(asset)) return;
    takeAssetOut(asset);
    tauriMessage(error.message, { title: `${asset.name} was not added`, kind: "error" });
    return;
  }
  const counted = length.kind === "counted";
  if (info) asset.meta = counted ? `${info.width}×${info.height} ${info.fps}` : `${info.width}×${info.height}`;
  if (info && counted) {
    asset.fps = info.fps;
    const fpsEl = document.getElementById("prop-framerate");
    const probedRate = [...(fpsEl?.options ?? [])].find(opt => opt.value === info.fps);
    if (project.assets.filter(a => a.type === 'video').length === 1 && probedRate) {
      fpsEl.value = probedRate.value;
    }
  }
  takeProbedLength(asset, length);
  if (info && !info.hasAudio) takeNoAudioStream(asset);
  renderAssets();
  if (info || !counted) return;
  // ffprobe cannot open a folder, so an image sequence is measured from its first image
  const raster = await probeSourceRaster(asset);
  asset.meta = `${raster.width}×${raster.height} ${length.frames} frames`;
  renderAssets();
}

// a clip from an older project file holds 0 frames until its source is probed
async function probeUnprobedClips() {
  const clips = project.compositions.flatMap((composition) => composition.timeline.clips);
  const pictures = new Set(clips.filter(clipUnprobed).map((clip) => clip.picture));
  const probes = await Promise.allSettled([...pictures].map(async (assetId) => [assetById(assetId), await sourceLength(assetId)]));
  for (const probe of probes) {
    if (probe.status === "fulfilled") takeProbedLength(...probe.value);
  }
  project.compositions = project.compositions.map(withReelStartingClipsPlaced);
  showActiveTimeline();
  const failed = probes.find((probe) => probe.status === "rejected");
  if (failed) throw failed.reason;
}

// clips placed before their source was probed get its length and rate
function takeProbedLength(asset, length) {
  const waitingForClipLengths = new Set(project.compositions
    .filter((composition) => waitsForClipLengths(composition, asset.id))
    .map((composition) => composition.id));
  project.compositions = project.compositions.map((composition) => ({
    ...composition,
    timeline: withFirstClipRate(withProbedSource(composition.timeline, asset.id, length), assetById),
  }));
  const takesFields = (composition) => waitingForClipLengths.has(composition.id);
  if (length.kind === "still") takeStillLengthField(takesFields);
  else takeTrimFields(takesFields);
  showActiveTimeline();
}

function takeNoAudioStream(asset) {
  asset.noAudioStream = true;
  project.compositions = project.compositions.map((composition) => ({
    ...composition,
    timeline: withNoAudioStream(composition.timeline, asset.id),
  }));
  showActiveTimeline();
}

function renderAssets() {
  const list = document.getElementById("asset-list");
  if (!list) return;
  if (project.assets.length === 0) {
    list.innerHTML = '<div class="asset-empty"><p>Drag & drop video/audio files here<br>or use the buttons above</p></div>';
    return;
  }
  const icons = { video: '🎬', audio: '🔊', subtitle: '📝' };
  list.innerHTML = project.assets.map(a => `
    <div class="asset-item" data-asset-id="${a.id}" draggable="true">
      <span class="asset-icon">${icons[a.type]}</span>
      <span class="asset-name" title="${escapeHtml(a.path)}">${escapeHtml(a.name)}</span>
      <span class="asset-meta">${escapeHtml(a.meta || a.type)}</span>
      <button class="asset-remove" data-remove-id="${a.id}" title="Remove from project">✕</button>
    </div>
  `).join('');
  list.querySelectorAll('.asset-item').forEach(el => {
    el.addEventListener('dragstart', (e) => {
      e.dataTransfer.setData('text/plain', el.dataset.assetId);
      setDragLabel(e, el.querySelector('.asset-name').textContent);
    });
    el.addEventListener('contextmenu', (e) => { showContextMenu(e, parseInt(el.dataset.assetId)); });
    el.addEventListener('click', (event) => {
      if ((event.ctrlKey || event.metaKey) && el.classList.contains("selected")) {
        clearPreviewSelection();
        return;
      }
      const asset = project.assets.find(a => a.id === parseInt(el.dataset.assetId));
      if (asset) selectPreview("source", asset.path);
    });
  });
  list.querySelectorAll('.asset-remove').forEach(el => {
    el.addEventListener('click', (e) => { e.stopPropagation(); removeAsset(parseInt(el.dataset.removeId)); });
  });
  // Re-apply filter
  const q = document.getElementById("asset-filter")?.value?.toLowerCase() || "";
  if (q) {
    list.querySelectorAll('.asset-item').forEach(el => {
      const name = el.querySelector(".asset-name")?.textContent?.toLowerCase() || "";
      el.style.display = name.includes(q) ? "" : "none";
    });
  }

  applyPreviewSelection();
}

function assetName(assetId) {
  return assetById(assetId).name;
}

async function sourceLength(assetId) {
  const asset = assetById(assetId);
  if (asset.still) return { kind: "still" };
  if (asset.frames) return { kind: "counted", frames: asset.frames };
  return probeSourceLength(asset);
}

async function probeSourceLength(asset) {
  let length;
  try {
    length = await invoke("picture_source_length", { picture: asset.path });
  } catch (cause) {
    const error = new Error(`Could not read the length of ${asset.name}: ${cause}`);
    setStatus(error.message);
    throw error;
  }
  if (length.kind === "still") asset.still = true;
  else asset.frames = length.frames;
  return length;
}

async function probeSourceRaster(asset) {
  try {
    return await invoke("picture_source_raster", { picture: asset.path });
  } catch (error) {
    setStatus(`Could not read the size of ${asset.name}: ${error}`);
    throw error;
  }
}

function timelineEdited(timeline) {
  cancelTimelineRender();
  const rated = withFirstClipRate(timeline, assetById);
  storeActiveTimeline(rated);
  if (rated !== timeline) showTimelineInEditor(rated);
  afterTimelineChange();
}

// the preview fits and renders the layers with the build's settings
function playTimeline(timeline, { paused }) {
  let request;
  try {
    request = currentJobRequest();
  } catch (error) {
    setStatus(`Preview failed: ${error.message}`);
    return null;
  }
  const compositionName = project.compositions[project.activeComposition].name;
  return previewTimeline(timelineWire(timeline, assetById), request, compositionName, { paused });
}

function showActiveTimeline() {
  showTimelineInEditor(activeTimeline());
  afterTimelineChange();
}

function afterTimelineChange() {
  previewedClipIndex = clipIndexShowing(previewShownPath, previewedClipIndex);
  refreshClipLengthFields();
  refreshAudioMap();
  updateStatusStats();
}

// the job's trims and still length apply to every composition
const TRIM_START_FIELD_ID = "prop-trim-start";
const TRIM_END_FIELD_ID = "prop-trim-end";
const TRIM_START_LABEL = "Trim from start";
const TRIM_END_LABEL = "Trim from end";
const STILL_LENGTH_FIELD_ID = "prop-still-length";
const STILL_LENGTH_LABEL = "Still length";
const CLIP_LENGTH_FIELD_IDS = [TRIM_START_FIELD_ID, TRIM_END_FIELD_ID, STILL_LENGTH_FIELD_ID];

function refreshClipLengthFields() {
  const fromTimelines = timelinesSetClipLengths(project.compositions);
  for (const id of CLIP_LENGTH_FIELD_IDS) document.getElementById(id).disabled = fromTimelines;
  document.getElementById("prop-clip-length-hint").hidden = !fromTimelines;
  const sharedStillLength = sharedClipStillLength(project.compositions);
  if (sharedStillLength !== null) document.getElementById(STILL_LENGTH_FIELD_ID).value = sharedStillLength;
  const shared = sharedClipTrimSpecs(project.compositions);
  if (!shared) return;
  document.getElementById(TRIM_START_FIELD_ID).value = shared.trimStart;
  document.getElementById(TRIM_END_FIELD_ID).value = shared.trimEnd;
}

function typedDuration(id, label) {
  const value = document.getElementById(id)?.value?.trim();
  if (!value) return null;
  if (!DURATION_SPEC.test(value)) {
    throw new Error(`${label} "${value}" is not a duration: use frames like 48f or seconds like 2s`);
  }
  return value;
}

function jobFrameRate() {
  return parseFrameRate(document.getElementById("prop-framerate")?.value) ?? DEFAULT_TIMELINE_FPS;
}

function typedFrames(id, label) {
  const spec = typedDuration(id, label);
  return spec === null ? null : durationFrames(spec, jobFrameRate());
}

function typedTrimFrames(id, label) {
  return typedFrames(id, label) ?? 0;
}

// false when a clip cannot take the typed trims, which the status names
function takeTrimFields(takesTrims) {
  if (timelinesSetClipLengths(project.compositions)) return true;
  try {
    const trimStartFrames = typedTrimFrames(TRIM_START_FIELD_ID, TRIM_START_LABEL);
    const trimEndFrames = typedTrimFrames(TRIM_END_FIELD_ID, TRIM_END_LABEL);
    project.compositions = project.compositions.map((composition) =>
      takesTrims(composition) ? withClipTrims(composition, trimStartFrames, trimEndFrames) : composition);
  } catch (error) {
    setStatus(error.message);
    return false;
  }
  return true;
}

for (const id of [TRIM_START_FIELD_ID, TRIM_END_FIELD_ID]) {
  document.getElementById(id).addEventListener("change", () => {
    if (takeTrimFields(() => true)) showActiveTimeline();
  });
}

// false when a still cannot take the typed length, which the status names
function takeStillLengthField(takesStillLength) {
  if (timelinesSetClipLengths(project.compositions)) return true;
  try {
    const holdFrames = typedFrames(STILL_LENGTH_FIELD_ID, STILL_LENGTH_LABEL);
    project.compositions = project.compositions.map((composition) =>
      takesStillLength(composition) ? withClipStillLength(composition, holdFrames) : composition);
  } catch (error) {
    setStatus(error.message);
    return false;
  }
  return true;
}

document.getElementById(STILL_LENGTH_FIELD_ID).addEventListener("change", () => {
  if (takeStillLengthField(() => true)) showActiveTimeline();
});

// === Multi-CPL Management ===
let nextCplId = 2;

function renderCplTabs() {
  const container = document.getElementById("cpl-tabs");
  if (!container) return;
  container.innerHTML = "";
  project.compositions.forEach((cpl, idx) => {
    const tab = document.createElement("button");
    tab.className = "cpl-tab" + (idx === project.activeComposition ? " active" : "");
    tab.dataset.cpl = idx;
    tab.textContent = cpl.name;
    if (project.compositions.length > 1) {
      const rm = document.createElement("span");
      rm.className = "cpl-tab-remove";
      rm.textContent = "\u00d7";
      rm.addEventListener("click", (e) => {
        e.stopPropagation();
        removeCpl(idx);
      });
      tab.appendChild(rm);
    }
    tab.addEventListener("click", () => switchCpl(idx));
    container.appendChild(tab);
  });
}

function switchCpl(idx) {
  if (idx < 0 || idx >= project.compositions.length) return;
  project.activeComposition = idx;
  renderCplTabs();
  showActiveTimeline();
  const cpl = project.compositions[idx];
  const kindEl = document.getElementById("prop-content-kind");
  if (kindEl && cpl.contentKind) kindEl.value = cpl.contentKind;
}

function removeCpl(idx) {
  if (project.compositions.length <= 1) return;
  project.compositions.splice(idx, 1);
  if (project.activeComposition >= project.compositions.length) {
    project.activeComposition = project.compositions.length - 1;
  }
  renderCplTabs();
  showActiveTimeline();
}

document.getElementById("add-cpl")?.addEventListener("click", async () => {
  const name = await askForText({
    title: "New composition",
    label: "Composition name",
    value: `CPL ${nextCplId}`,
  });
  if (!name) return;
  project.compositions.push({
    id: nextCplId++,
    name: name,
    contentKind: "feature",
    timeline: emptyTimeline(DEFAULT_TIMELINE_FPS),
  });
  switchCpl(project.compositions.length - 1);
});

document.getElementById("prop-content-kind")?.addEventListener("change", (e) => {
  const cpl = project.compositions[project.activeComposition];
  if (cpl) cpl.contentKind = e.target.value;
});

renderCplTabs();

// === Delivery preset ===
const presetSelect = document.getElementById("prop-preset");
const presetBitrateHint = document.getElementById("prop-preset-bitrate");

presetSelect.addEventListener("change", async () => {
  presetBitrateHint.textContent = "";
  if (presetSelect.value === "custom") return;
  const presetLabel = presetSelect.selectedOptions[0].textContent;
  const mbps = await invoke("delivery_preset_bitrate", { name: presetSelect.value });
  if (mbps === null) {
    presetBitrateHint.textContent = `${presetLabel} states no bitrate, so Bitrate is unchanged.`;
    return;
  }
  document.getElementById("prop-bandwidth").value = mbps;
  presetBitrateHint.textContent = `${presetLabel} sets Bitrate to ${mbps} Mbps.`;
});

document.getElementById("prop-bandwidth").addEventListener("input", () => {
  presetSelect.value = "custom";
  presetBitrateHint.textContent = "";
});

// === Burn-in during the encode ===
document.getElementById("prop-browse-burn-subtitle")?.addEventListener("click", async () => {
  const path = await open({
    directory: false, multiple: false,
    filters: [
      { name: 'Subtitles', extensions: ['srt','vtt','webvtt','ass','ssa','pac','stl','scc','fcpxml','mks','mkv'] },
      { name: 'All', extensions: ['*'] }
    ]
  });
  if (path) document.getElementById("prop-burn-subtitle").value = path;
});

document.getElementById("prop-browse-burn-subtitle-font")?.addEventListener("click", async () => {
  const path = await open({
    directory: false, multiple: false,
    filters: [
      { name: 'Fonts', extensions: ['ttf','otf','ttc'] },
      { name: 'All', extensions: ['*'] }
    ]
  });
  if (path) document.getElementById("prop-burn-subtitle-font").value = path;
});

// === Output directory ===
async function defaultOutputFolder() {
  return getPrefs().outputDir || await documentsOrHomeDir();
}

function setOutputFolder(folder) {
  const outputEl = document.getElementById("prop-output");
  outputEl.value = folder;
  delete outputEl.dataset.autoFilled;
  refreshDiskSpace();
}

// guikit sets the title to the project file's name first, so the IMP goes beside that file
function placePackageInProjectFolder(folder) {
  const separator = folder.includes("\\") && !folder.includes("/") ? "\\" : "/";
  setOutputFolder(`${folder.replace(/[\\/]+$/, "")}${separator}${document.getElementById("prop-title").value}`);
}

document.getElementById("browse-output")?.addEventListener("click", async () => {
  const dir = await open({ directory: true });
  if (dir) setOutputFolder(dir);
});

document.getElementById("prop-output")?.addEventListener("input", (event) => {
  delete event.target.dataset.autoFilled;
});

// === Open existing IMP ===
async function openImp(dir) {
  const name = dir.split(/[/\\]/).pop();
  project.title = name;
  document.getElementById("prop-title").value = name;
  setStatus(`Opened: ${dir}`);
  openedPackage = dir;
  selectPreview("package", dir);
  if (isPreviewVisible()) previewBuiltPackage(dir);

  // Load timeline from the first CPL found
  try {
    const cpls = await invoke('list_cpls', { impDir: dir });
    if (cpls && cpls.length > 0) {
      const cplPath = dir + '/' + cpls[0].file_path;
      loadTimelineFromCpl(cplPath);
    }
  } catch (e) {
    console.warn('[main] Could not load timeline:', e);
  }
}

document.getElementById("btn-open-imp")?.addEventListener("click", async () => {
  const dir = await open({ directory: true, defaultPath: finishedBuild?.packagePath });
  if (dir) openImp(dir);
});

// === Preview ===
const CROP_SIDES = ["left", "right", "top", "bottom"];

// A preview opened while an earlier one's subtitle is still converting must not
// be given that track.
let previewGeneration = 0;
let previewShowsJobPicture = false;
// the package last opened, which the Preview button plays when no picture is imported
let openedPackage = null;

// the row picked in the asset list or the recent list
let selectedPreview = null;

// what the preview panel holds
let previewShownPath = null;
let previewPlaybackEnded = false;
// the timeline clip whose picture the preview plays, null for any other file
let previewedClipIndex = null;
// the package directory named like the open project file, when it exists
let packageBesideProject = null;

function selectPreview(kind, path) {
  selectedPreview = { kind, path };
  applyPreviewSelection();
  updateToolbarState();
}

function clearPreviewSelection() {
  selectedPreview = null;
  applyPreviewSelection();
  updateToolbarState();
}

// both lists rebuild their rows from innerHTML
function applyPreviewSelection() {
  const selectedAssetId = selectedPreview?.kind === "source"
    ? project.assets.find(a => a.path === selectedPreview.path)?.id
    : null;
  document.querySelectorAll("#asset-list .asset-item").forEach(el => {
    el.classList.toggle("selected", parseInt(el.dataset.assetId) === selectedAssetId);
  });
  document.querySelectorAll("#recent-list .recent-item").forEach(el => {
    const isSelected = selectedPreview?.kind === "package" && el.dataset.packagePath === selectedPreview.path;
    el.classList.toggle("selected", isSelected);
  });
}

// the package this project built, or the one named like the project file beside it
function projectPackage() {
  return finishedBuild?.packagePath ?? packageBesideProject;
}

function previewShowsProjectPackage() {
  return previewShownPath !== null && previewShownPath === projectPackage();
}

function previewTargetInput() {
  return { selectedPreview, builtPackage: projectPackage() };
}

function previewCurrentTarget() {
  const target = previewTarget(previewTargetInput());
  if (!target) return;
  if (target.kind === PREVIEW_KIND_SOURCE) previewSource(target.path);
  else previewBuiltPackage(target.path);
}

function previewSource(path) {
  const clipIndex = clipIndexShowing(path, null);
  const clip = clipIndex === null ? null : activeTimeline().clips[clipIndex];
  const target = sourcePreviewTarget(path, clip, playsWholeTimeline());
  if (target.kind === PREVIEW_KIND_SOURCE) {
    previewSourcePicture(path, clipIndex);
    return;
  }
  setEditorPlayhead(target.startFrame);
  playTimelineFromPlayhead();
}

document.getElementById("btn-preview")?.addEventListener("click", previewCurrentTarget);

// The preview shows what the build will do to the picture, so a file a clip
// takes as its picture carries the crop and that clip's timed text, and any
// other file plays plain.
function previewSourcePicture(path, clipIndex = clipIndexShowing(path, null), { paused = false } = {}) {
  previewGeneration += 1;
  const generation = previewGeneration;
  const loaded = previewFile(path, null, [], { paused });
  previewShowsJobPicture = clipIndex !== null;
  previewedClipIndex = clipIndex;
  setPreviewCrop(previewShowsJobPicture ? currentCrop() : null);
  const subtitle = previewShowsJobPicture ? clipPreviewSubtitle(activeTimeline(), clipIndex) : null;
  if (subtitle !== null) showPreviewSubtitle(assetPath(subtitle), loaded, generation);
  return loaded;
}

function clipIndexShowing(path, likelyIndex) {
  return clipIndexShowingInTimeline(activeTimeline(), path, likelyIndex, assetById);
}

function clipRate(clip) {
  return parseFrameRate(assetById(clip.picture).fps) ?? activeTimeline().fps;
}

// a frame in another clip loads that clip's picture first
async function previewClipSourceAt(frame, { paused }) {
  const timeline = activeTimeline();
  const place = clipAtFrame(timeline, frame);
  if (!place) return false;
  const clip = timeline.clips[place.index];
  const path = assetPath(clip.picture);
  if (path !== previewShownPath && !(await previewSourcePicture(path, place.index, { paused }))) return false;
  previewedClipIndex = place.index;
  const [numerator, denominator] = clipRate(clip);
  await previewSeekOnceLoaded(((clip.inFrame + place.frameInClip) * denominator) / numerator);
  return true;
}

const TIMELINE_PLAYHEAD_POLL_MILLISECONDS = 250;

// the project's package plays the timeline's frames at the job's frame rate
function seekProjectPackage(frame) {
  const [numerator, denominator] = jobFrameRate();
  return previewSeekOnceLoaded((frame * denominator) / numerator);
}

// a playhead before the clip's in point still sets the in point from the source frame under it
function previewTimelineFrame(positionSeconds) {
  if (previewedClipIndex !== null) {
    const timeline = activeTimeline();
    const [numerator, denominator] = clipRate(timeline.clips[previewedClipIndex]);
    const sourceFrame = Math.round((positionSeconds * numerator) / denominator);
    return timelineFrameAtSourceFrame(timeline, previewedClipIndex, sourceFrame);
  }
  if (!previewShowsProjectPackage()) return null;
  const [numerator, denominator] = jobFrameRate();
  return Math.round((positionSeconds * numerator) / denominator);
}

async function followPreviewOnTimeline() {
  if (!isPreviewVisible() || (previewedClipIndex === null && !previewShowsProjectPackage())) return;
  // the player is not running
  const positionSeconds = await invoke("preview_get_position").catch(() => null);
  if (positionSeconds === null) return;
  const frame = previewTimelineFrame(positionSeconds);
  if (frame !== null) setEditorPlayhead(frame);
}

setInterval(followPreviewOnTimeline, TIMELINE_PLAYHEAD_POLL_MILLISECONDS);

// The built IMP carries the crop in its pictures already, so only its packaged
// timed text is loaded on top.
function previewBuiltPackage(outputDir) {
  previewGeneration += 1;
  const generation = previewGeneration;
  previewShowsJobPicture = false;
  previewedClipIndex = null;
  const loaded = previewDcp(outputDir);
  setPreviewCrop(null);
  showPreviewSubtitle(outputDir, loaded, generation);
}

function currentCrop() {
  const crop = {};
  for (const side of CROP_SIDES) {
    crop[side] = parseInt(document.getElementById(`prop-crop-${side}`)?.value) || 0;
  }
  return CROP_SIDES.some(side => crop[side] > 0) ? crop : null;
}

for (const side of CROP_SIDES) {
  document.getElementById(`prop-crop-${side}`)?.addEventListener("input", () => {
    if (previewShowsJobPicture && isPreviewVisible()) setPreviewCrop(currentCrop());
  });
}

async function showPreviewSubtitle(subtitlePath, loaded, generation) {
  let playable;
  try {
    playable = await invoke("subtitle_file_for_preview", {
      subtitlePath,
      framerate: document.getElementById("prop-framerate")?.value || "24/1",
    });
  } catch (e) {
    console.error("[preview] subtitles not shown:", e);
    setStatus(`Preview subtitles: ${e}`);
    return;
  }
  if (!playable) return;
  if ((await loaded) && generation === previewGeneration) setPreviewSubtitleFile(playable);
}

// === Supplement ===
document.getElementById("btn-supplement")?.addEventListener("click", () => {
  switchView("timeline");
  // Scroll the supplement panel into view
  setTimeout(() => {
    const supOv = document.getElementById("sup-ov");
    if (supOv) supOv.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 100);
});

// === Source picture processing ===
document.getElementById("prop-auto-crop")?.addEventListener("click", async () => {
  const timeline = activeTimeline();
  const clip = previewedClipIndex === null ? baseClipsInOrder(timeline)[0]?.clip : timeline.clips[previewedClipIndex];
  const picture = clip ? assetById(clip.picture) : null;
  const plan = document.getElementById("prop-picture-plan");
  const button = document.getElementById("prop-auto-crop");
  if (!picture) { tauriMessage("Import a video asset first"); return; }
  const threshold = parseFloat(document.getElementById("prop-auto-crop-threshold")?.value);
  button.disabled = true;
  plan.textContent = "Measuring the black borders...";
  try {
    const crop = await invoke("detect_source_crop", {
      videoPath: picture.path,
      threshold: Number.isFinite(threshold) ? threshold : null,
    });
    for (const side of CROP_SIDES) {
      const field = document.getElementById(`prop-crop-${side}`);
      if (field) field.value = crop[side];
    }
    if (previewShowsJobPicture && isPreviewVisible()) setPreviewCrop(currentCrop());
    plan.textContent = crop.description;
  } catch (e) {
    plan.textContent = "";
    tauriMessage(String(e), { title: "Auto-crop failed", kind: "error" });
  } finally {
    button.disabled = false;
  }
});

// === Audio channel map ===
// The matrix is the CLI's --audio-map: one cell per (input channel, output lane)
// holding that route's gain in dB, empty where the route is left out.
let audioMapShape = null;
let audioMapDrawn = Promise.resolve();
// the sound path the matrix was last drawn for, so an edit that keeps the sound keeps the typed gains
let audioMapSoundPath;

function refreshAudioMap() {
  const soundPath = firstSoundAsset(activeTimeline(), assetById)?.path ?? null;
  if (soundPath === audioMapSoundPath) return;
  audioMapSoundPath = soundPath;
  audioMapDrawn = renderAudioMap(soundPath);
}

async function renderAudioMap(soundPath) {
  const container = document.getElementById("prop-audio-map");
  if (!container) return;
  if (soundPath === null) {
    audioMapShape = null;
    container.innerHTML = '<div class="audio-map-empty">Drop a WAV on the Sound track to map its channels.</div>';
    return;
  }
  try {
    audioMapShape = await invoke("audio_map_shape", { audioPath: soundPath });
  } catch (e) {
    audioMapShape = null;
    container.innerHTML = `<div class="audio-map-empty">${escapeHtml(e)}</div>`;
    return;
  }
  const channelNumbers = Array.from({ length: audioMapShape.input_channels }, (_, index) => index + 1);
  container.innerHTML = audioMapTable({
    lanes: audioMapShape.destination_names,
    channelNames: channelNumbers.map((channel) => `Channel ${channel}`),
    autoRoutes: channelNumbers.map(() => null),
    upmixLanes: [],
  });
  container.querySelectorAll("input[data-input]").forEach((cell) => {
    cell.addEventListener("click", () => { if (!cell.value) cell.value = "0"; });
  });
}

// the typed gains as they stand, a bad one included, for the project file
function audioMapSpec() {
  const entries = [...document.querySelectorAll("#prop-audio-map input[data-input]")]
    .filter((cell) => cell.value.trim())
    .map((cell) => `${cell.dataset.input}:${cell.dataset.lane}@${cell.value.trim()}`);
  return entries.length ? entries.join(",") : null;
}

// Serialise the matrix into the CLI's spec. A bad gain throws so the build stops
// here rather than at the mixer.
function readAudioMap() {
  const container = document.getElementById("prop-audio-map");
  if (!container || !audioMapShape) return null;
  const entries = [];
  container.querySelectorAll("input[data-input]").forEach((cell) => {
    const value = cell.value.trim();
    if (!value) return;
    const gain = Number(value);
    if (!Number.isFinite(gain)) {
      throw new Error(`Channel map gain "${value}" is not a number of decibels`);
    }
    const route = `${cell.dataset.input}:${cell.dataset.lane}`;
    entries.push(gain === 0 ? route : `${route}@${gain}`);
  });
  return entries.length ? entries.join(",") : null;
}

// === Build IMP ===
let currentJobId = null;

// Read the Properties panel's source treatment. A bad duration throws here so a
// build fails before the encode rather than partway through it.
function readSourceSettings(clipLengths) {
  return {
    audioDelayMs: parseInt(document.getElementById("prop-audio-delay")?.value) || 0,
    sourceColourspace: document.getElementById("prop-source-colourspace")?.value || "rec709",
    hdr: document.getElementById("prop-hdr")?.value || null,
    ...clipLengths,
    burnSubtitle: document.getElementById("prop-burn-subtitle")?.value || null,
    burnSubtitleFont: document.getElementById("prop-burn-subtitle-font")?.value || null,
    burnFontSize: burnPercent("prop-burn-font-size", "Burn-in font size"),
    burnColour: document.getElementById("prop-burn-colour")?.value?.trim() || null,
    burnEffect: document.getElementById("prop-burn-effect")?.value || null,
    burnEffectColour: document.getElementById("prop-burn-effect-colour")?.value?.trim() || null,
    burnOutlineWidth: burnPercent("prop-burn-outline-width", "Burn-in outline width"),
    burnLineHeight: burnMultiple("prop-burn-line-height", "Burn-in line height"),
    burnMargin: burnPercent("prop-burn-margin", "Burn-in margin"),
    burnFadeUp: burnMilliseconds("prop-burn-fade-up", "Burn-in fade up"),
    burnFadeDown: burnMilliseconds("prop-burn-fade-down", "Burn-in fade down"),
    cropLeft: cropPixels("prop-crop-left", "Crop left"),
    cropRight: cropPixels("prop-crop-right", "Crop right"),
    cropTop: cropPixels("prop-crop-top", "Crop top"),
    cropBottom: cropPixels("prop-crop-bottom", "Crop bottom"),
    fillCrop: document.getElementById("prop-fill-crop")?.checked || false,
    deinterlace: document.getElementById("prop-deinterlace")?.checked || false,
    denoise: document.getElementById("prop-denoise")?.checked || false,
    rotate: document.getElementById("prop-rotate")?.value || null,
    flip: document.getElementById("prop-flip")?.value || null,
    raster: document.getElementById("prop-raster")?.value || null,
    audioMap: readAudioMap(),
    audioGainDb: optionalNumber(document.getElementById("prop-audio-gain")?.value),
    audioFadeInSeconds: optionalNumber(document.getElementById("prop-audio-fade-in")?.value),
    audioFadeOutSeconds: optionalNumber(document.getElementById("prop-audio-fade-out")?.value),
    loudnessTarget: document.getElementById("prop-loudness")?.value?.trim() || null,
    truePeakCeiling: optionalNumber(document.getElementById("prop-true-peak")?.value),
  };
}

// Blank means the burn keeps the rasteriser's own default, so only a filled
// field is read. The range itself is checked in the build, not here.
function burnPercent(id, label) {
  return burnNonNegativeNumber(id, label, "a percent");
}

function burnMultiple(id, label) {
  return burnNonNegativeNumber(id, label, "a multiple");
}

function burnNonNegativeNumber(id, label, unit) {
  const value = document.getElementById(id)?.value?.trim();
  if (!value) return null;
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) {
    throw new Error(`${label} "${value}" is not ${unit}`);
  }
  return number;
}

function burnMilliseconds(id, label) {
  const value = document.getElementById(id)?.value?.trim();
  if (!value) return null;
  const milliseconds = Number(value);
  if (!Number.isInteger(milliseconds) || milliseconds < 0) {
    throw new Error(`${label} "${value}" is not a whole number of milliseconds`);
  }
  return milliseconds;
}

// A crop is whole pixels off one side, so anything else is a typo, not a crop.
function cropPixels(id, label) {
  const value = document.getElementById(id)?.value?.trim();
  if (!value) return 0;
  const pixels = Number(value);
  if (!Number.isInteger(pixels) || pixels < 0) {
    throw new Error(`${label} "${value}" is not a whole number of pixels`);
  }
  return pixels;
}

// one composition per CPL tab, each becomes a separate CPL in the IMP
function currentJobRequest() {
  const title = document.getElementById("prop-title")?.value?.trim() || "";
  const { compositions, clipTrims, stillLength } = compositionsRequest(project.compositions, title, assetById);
  const lengthsFromClips = timelinesSetClipLengths(project.compositions) || everySingleClipProbed(project.compositions);
  return {
    title,
    outputDir: document.getElementById("prop-output")?.value || "",
    compositions,
    sourceSettings: readSourceSettings(lengthsFromClips ? { ...clipTrims, stillLength } : typedClipLengths()),
    framerate: document.getElementById("prop-framerate")?.value || "24/1",
    bandwidth: parseInt(document.getElementById("prop-bandwidth")?.value) || 250,
    qualityPsnr: parseFloat(document.getElementById("prop-quality-psnr")?.value) || null,
  };
}

// the fields stand in for the clips' in and out points until every single clip is probed
function typedClipLengths() {
  return {
    trimStart: typedDuration(TRIM_START_FIELD_ID, TRIM_START_LABEL),
    trimEnd: typedDuration(TRIM_END_FIELD_ID, TRIM_END_LABEL),
    stillLength: typedDuration(STILL_LENGTH_FIELD_ID, STILL_LENGTH_LABEL),
  };
}

function hasPicture() {
  return project.compositions.some((composition) => composition.timeline.clips.length > 0);
}

initLoudnessPanel({
  measureSound: (onProgress) => invoke("measure_sound", { request: currentJobRequest(), progress: new Channel(onProgress) }),
  soundMissing: () => (hasPicture() || firstSoundAsset(activeTimeline(), assetById) ? null : "Import a video or sound asset first"),
});

document.getElementById("btn-build")?.addEventListener("click", async () => {
  let title = document.getElementById("prop-title")?.value?.trim();
  if (!title) { tauriMessage("Enter a content title in Properties"); return; }
  // builds are tracked by the Properties title, result.title can differ
  const buildTitle = title;
  if (buildsInFlight.buildInFlight(buildTitle)) {
    tauriMessage(`A build titled "${buildTitle}" is already queued or running. A different title queues another build.`);
    return;
  }
  const anotherBuildInFlight = buildsInFlight.anyBuildInFlight();

  if (!hasPicture()) { tauriMessage("Import a video asset first"); return; }
  if (project.compositions.some(({ timeline }) => timeline.clips.some(clipUnprobed))) {
    try {
      await probeUnprobedClips();
    } catch (error) {
      tauriMessage(error.message, { title: "Build failed", kind: "error" });
      return;
    }
  }

  // re-derive an auto-filled output folder so it follows the current title
  const outputEl = document.getElementById("prop-output");
  let output = outputEl?.value;
  if (!output || outputEl?.dataset.autoFilled) {
    output = await join(await defaultOutputFolder(), title);
    if (outputEl) {
      outputEl.value = output;
      outputEl.dataset.autoFilled = "1";
    }
  }

  let request;
  try {
    request = currentJobRequest();
  } catch (e) {
    tauriMessage(e.message, { title: "Build failed", kind: "error" });
    return;
  }
  const requestText = JSON.stringify(request);

  const progressSection = document.getElementById("progress-section");
  const progressBar = document.getElementById("progress-bar");
  const stageEl = document.getElementById("progress-stage");
  const statsEl = document.getElementById("progress-stats");
  if (!anotherBuildInFlight) {
    progressSection.style.display = "flex";
    progressBar.value = 0;
    stageEl.textContent = "Queued...";
    statsEl.textContent = "";
    setStatus("");
  }

  let projectRecordPath = null;
  let jobId = null;
  const unlisten = await listen("pipeline-progress", (event) => {
    const p = event.payload;
    if (p.job_id !== jobId) return;
    currentJobId = p.job_id;
    progressBar.value = p.percent;
    stageEl.textContent = stageLabel(p.stage);
    setTitleProgress(p.percent, p.stage);
    statsEl.textContent = progressStatsText(p);
    if (p.stage === "done") {
      setStatus("Build complete");
      setTitleProgress(-1);
      notifyBuildComplete(true, title);
      if (projectRecordPath) addRecentProject(projectRecordPath, title);
      showPostBuildActions(output);
      finishedBuild = { requestText, packagePath: output };
      rememberFinishedBuild(FINISHED_BUILDS_KEY, output, requestText);
      endBuild(buildTitle);
      unlisten();
    } else if (p.stage === "cancelled") {
      setStatus("Cancelled");
      stageEl.textContent = "Cancelled";
      setTitleProgress(-1);
      endBuild(buildTitle);
      unlisten();
    } else if (p.stage === "error") {
      setStatus("Build failed: " + p.message);
      setTitleProgress(-1);
      notifyBuildComplete(false, title);
      tauriMessage(p.message, { title: "Build failed", kind: "error" });
      endBuild(buildTitle);
      unlisten();
    }
  });

  try {
    beginBuild(buildTitle);
    const submit = (hintsAccepted) => invoke("submit_job", { ...request, hintsAccepted });
    let result = await submit(!getPrefs().showHintsBeforeBuild);
    if (result.jobId === null) {
      if (!await askToBuildAnyway(result.hints)) {
        if (!anotherBuildInFlight) {
          progressSection.style.display = "none";
          setStatus("Build cancelled");
        }
        endBuild(buildTitle);
        unlisten();
        return;
      }
      result = await submit(true);
    }
    title = result.title;
    output = result.outputDir;
    jobId = result.jobId;
    if (anotherBuildInFlight) {
      setStatus(`Queued "${buildTitle}" behind the running build`);
    } else {
      currentJobId = jobId;
      setStatus("Building IMP...");
    }
    projectRecordPath = await saveProjectBesidePackage(output);
  } catch (e) {
    if (!anotherBuildInFlight) {
      stageEl.textContent = "Failed";
      setStatus("Error: " + e);
    }
    tauriMessage(String(e), { title: "Build failed", kind: "error" });
    endBuild(buildTitle);
    unlisten();
  }
});

document.getElementById("progress-cancel")?.addEventListener("click", async () => {
  if (currentJobId) { await invoke("cancel_job", { jobId: currentJobId }); setStatus("Cancelled"); }
});

// === Post-build actions ===
function finishedOutputDir() {
  return document.getElementById("post-build-actions")?.dataset.output;
}

function recentTitleFor(packagePath) {
  const projectPath = projectPathBeside(packagePath);
  return getRecentProjects().find((r) => r.path === projectPath)?.title;
}

function showPostBuildActions(outputDir) {
  const row = document.getElementById("post-build-actions");
  if (!row) return;
  row.dataset.output = outputDir;
  row.hidden = false;
}

function hidePostBuildActions() {
  const row = document.getElementById("post-build-actions");
  if (row) row.hidden = true;
}

document.getElementById("post-build-play")?.addEventListener("click", () => {
  const output = finishedOutputDir();
  if (output) previewBuiltPackage(output);
});

document.getElementById("post-build-queue")?.addEventListener("click", () => {
  const output = finishedOutputDir();
  if (output) addToPlaylist(output, recentTitleFor(output));
});

document.getElementById("post-build-inspect")?.addEventListener("click", () => {
  const output = finishedOutputDir();
  if (!output) return;
  switchView("validate");
  document.getElementById("val-path").textContent = output;
  document.getElementById("val-run").disabled = false;
  runValidation();
});

document.getElementById("post-build-reveal")?.addEventListener("click", () => {
  const output = finishedOutputDir();
  if (output) revealItemInDir(output);
});

// === Validate ===
document.getElementById("val-browse")?.addEventListener("click", async () => {
  const dir = await open({ directory: true });
  if (!dir) return;
  document.getElementById("val-path").textContent = dir;
  document.getElementById("val-run").disabled = false;
  const box = document.getElementById("val-results");
  box.textContent = "";
  box.classList.remove("visible");
});

async function runValidation() {
  const dir = document.getElementById("val-path").textContent;
  if (!dir || dir.startsWith("No ")) return;
  const box = document.getElementById("val-results");
  box.classList.add("visible");
  box.textContent = "Validating...";
  const result = await invoke("validate_imp", { path: dir });
  const findings = [
    ...result.errors.map(error => `error: ${error}`),
    ...result.warnings.map(warning => `warning: ${warning}`),
    ...result.infos,
  ];
  const verdict = result.valid ? "✓ IMP validation PASSED" : "✗ Validation failed";
  box.textContent = [verdict, "", ...findings].join("\n");
  setStatus(result.valid ? "Validation passed" : "Validation failed");
}

document.getElementById("val-run")?.addEventListener("click", runValidation);

// === Tools: Transcode ===
document.getElementById("tc-browse-input")?.addEventListener("click", async () => {
  const f = await open({ directory: false }); if (f) { document.getElementById("tc-input").value = f; checkToolsReady(); }
});
document.getElementById("tc-browse-output")?.addEventListener("click", async () => {
  const f = await save(); if (f) { document.getElementById("tc-output").value = f; checkToolsReady(); }
});

document.getElementById("tc-start")?.addEventListener("click", async () => {
  const input = document.getElementById("tc-input").value;
  const output = document.getElementById("tc-output").value;
  const codec = document.getElementById("tc-codec").value;
  const box = document.getElementById("tc-results");
  box.classList.add("visible"); box.textContent = "Transcoding...";
  const args = ["transcode", "-i", input, "-o", output, "--codec", codec, "--progress"];
  const result = await runWithProgress(Command.sidecar("imfwizard", args), ({ text }) => { box.textContent = text; });
  box.textContent = result.code === 0 ? "✓ Done\n\n" + result.stdout : "✗ Failed\n\n" + (result.stderr || result.stdout);
});

// === Tools: Loudness ===
document.getElementById("loud-browse")?.addEventListener("click", async () => {
  const f = await open({ directory: false }); if (f) { document.getElementById("loud-input").value = f; checkToolsReady(); }
});

initLoudnessToolPanel({
  measureSoundFile: (sound, onPercent) => invoke("measure_sound_file", { sound, progress: new Channel(onPercent) }),
});

// === Tools: Burn-In ===
document.getElementById("bi-browse-video")?.addEventListener("click", async () => {
  const f = await open({ directory: false }); if (f) { document.getElementById("bi-video").value = f; checkToolsReady(); }
});
document.getElementById("bi-browse-subs")?.addEventListener("click", async () => {
  const f = await open({ directory: false }); if (f) { document.getElementById("bi-subs").value = f; checkToolsReady(); }
});
document.getElementById("bi-browse-output")?.addEventListener("click", async () => {
  const f = await save(); if (f) { document.getElementById("bi-output").value = f; checkToolsReady(); }
});

document.getElementById("bi-start")?.addEventListener("click", async () => {
  const video = document.getElementById("bi-video").value;
  const subs = document.getElementById("bi-subs").value;
  const output = document.getElementById("bi-output").value;
  const box = document.getElementById("bi-results");
  box.classList.add("visible");
  box.textContent = "Burning subtitles...";
  const args = ["burn-in", "-i", video, "-s", subs, "-o", output, "--progress"];
  const result = await runWithProgress(Command.sidecar("imfwizard", args), ({ text }) => { box.textContent = text; });
  box.textContent = result.code === 0 ? "✓ Done\n\n" + result.stdout : "✗ Failed\n\n" + (result.stderr || result.stdout);
});

// === Tools: Analytics ===
document.getElementById("an-browse")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("an-input").value = d; checkToolsReady(); }
});

document.getElementById("an-analyze")?.addEventListener("click", async () => {
  const input = document.getElementById("an-input").value;
  const box = document.getElementById("an-results");
  box.classList.add("visible"); box.textContent = "Analyzing...";
  const cmd = Command.sidecar("imfwizard", ["analytics", "--dir", input, "--json"]);
  const result = await cmd.execute();
  box.textContent = result.code === 0 ? result.stdout : "✗ Failed\n\n" + (result.stderr || result.stdout);
});

function checkToolsReady() {
  const tcBtn = document.getElementById("tc-start");
  if (tcBtn) tcBtn.disabled = !(document.getElementById("tc-input")?.value && document.getElementById("tc-output")?.value);
  const loudBtn = document.getElementById("loud-measure");
  if (loudBtn) loudBtn.disabled = !document.getElementById("loud-input")?.value;
  const biBtn = document.getElementById("bi-start");
  if (biBtn) biBtn.disabled = !(document.getElementById("bi-video")?.value && document.getElementById("bi-subs")?.value && document.getElementById("bi-output")?.value);
  const anBtn = document.getElementById("an-analyze");
  if (anBtn) anBtn.disabled = !document.getElementById("an-input")?.value;
}

// === Deliver: Batch ===
document.getElementById("del-browse-video")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("del-video").value = d; checkDeliverReady(); }
});
document.getElementById("del-browse-audio")?.addEventListener("click", async () => {
  const f = await open({ directory: false }); if (f) { document.getElementById("del-audio").value = f; checkDeliverReady(); }
});
document.getElementById("del-browse-output")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("del-output").value = d; checkDeliverReady(); }
});

function checkDeliverReady() {
  const btn = document.getElementById("del-start");
  if (btn) btn.disabled = !(document.getElementById("del-video")?.value && document.getElementById("del-output")?.value);
  const dcpBtn = document.getElementById("dcp-convert");
  if (dcpBtn) dcpBtn.disabled = !(document.getElementById("dcp-imp")?.value && document.getElementById("dcp-output")?.value);
}

// === Deliver: To DCP ===
document.getElementById("dcp-browse-imp")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("dcp-imp").value = d; checkDeliverReady(); }
});
document.getElementById("dcp-browse-output")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("dcp-output").value = d; checkDeliverReady(); }
});

document.getElementById("dcp-convert")?.addEventListener("click", async () => {
  const imp = document.getElementById("dcp-imp").value;
  const output = document.getElementById("dcp-output").value;
  const title = document.getElementById("dcp-title").value;
  const kind = document.getElementById("dcp-kind").value;
  const box = document.getElementById("dcp-results");
  box.classList.add("visible");
  box.textContent = "Converting IMP to DCP...";
  const args = ["to-dcp", "-i", imp, "-o", output, "-k", kind];
  if (title) args.push("-t", title);
  const cmd = Command.sidecar("imfwizard", args);
  const result = await cmd.execute();
  box.textContent = result.code === 0 ? "✓ DCP created\n\n" + result.stdout : "✗ Failed\n\n" + (result.stderr || result.stdout);
});

// === Supplement ===
document.getElementById("sup-browse-ov")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("sup-ov").value = d; checkSupReady(); }
});
document.getElementById("sup-browse-video")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("sup-video").value = d; checkSupReady(); }
});
document.getElementById("sup-browse-audio")?.addEventListener("click", async () => {
  const f = await open({ filters: [{ name: "WAV", extensions: ["wav"] }] }); if (f) { document.getElementById("sup-audio").value = f; checkSupReady(); }
});
document.getElementById("sup-browse-output")?.addEventListener("click", async () => {
  const d = await open({ directory: true }); if (d) { document.getElementById("sup-output").value = d; checkSupReady(); }
});

function checkSupReady() {
  const btn = document.getElementById("sup-create");
  const hasChange = document.getElementById("sup-video")?.value || document.getElementById("sup-audio")?.value;
  if (btn) btn.disabled = !(document.getElementById("sup-ov")?.value && document.getElementById("sup-title")?.value && document.getElementById("sup-output")?.value && hasChange);
}
document.getElementById("sup-title")?.addEventListener("input", checkSupReady);

document.getElementById("sup-create")?.addEventListener("click", async () => {
  const ov = document.getElementById("sup-ov").value;
  const title = document.getElementById("sup-title").value;
  const video = document.getElementById("sup-video").value;
  const audio = document.getElementById("sup-audio").value;
  const output = document.getElementById("sup-output").value;
  const box = document.getElementById("sup-results");
  box.classList.add("visible");
  box.textContent = "Creating supplemental IMP...";
  const args = ["supplement", "--ov", ov, "-t", title, "-o", output];
  if (video) args.push("--replace", video + "@video");
  if (audio) args.push("--replace", audio + "@audio");
  const cmd = Command.sidecar("imfwizard", args);
  const result = await cmd.execute();
  box.textContent = result.code === 0 ? "✓ Supplemental IMP created\n\n" + result.stdout : "✗ Failed\n\n" + (result.stderr || result.stdout);
});

// === Metadata ===
let metaImpDir = null;
let loadedMetadata = null;

function typedMetadata() {
  return {
    title: document.getElementById("meta-title").value,
    annotation: document.getElementById("meta-annotation").value,
    issuer: document.getElementById("meta-issuer").value,
  };
}

document.getElementById("meta-browse")?.addEventListener("click", async () => {
  const d = await open({ directory: true });
  if (!d) return;
  metaImpDir = d;
  document.getElementById("meta-fields").style.display = "block";
  setStatus("Loading metadata...");
  const result = await Command.sidecar("imfwizard", ["info", d]).execute();
  if (result.code !== 0) {
    setStatus("✗ Could not load metadata: " + (result.stderr || result.stdout));
    return;
  }
  const info = JSON.parse(result.stdout);
  document.getElementById("meta-title").value = info.title;
  document.getElementById("meta-annotation").value = info.annotation;
  document.getElementById("meta-issuer").value = info.issuer;
  loadedMetadata = typedMetadata();
  document.getElementById("meta-save").disabled = false;
  setStatus("Metadata loaded");
});

document.getElementById("meta-save")?.addEventListener("click", async () => {
  const typed = typedMetadata();
  const runs = [];
  if (typed.title !== loadedMetadata.title) runs.push(["retitle", "-i", metaImpDir, "-t", typed.title]);
  const annotationArgs = [];
  if (typed.annotation !== loadedMetadata.annotation) annotationArgs.push("-a", typed.annotation);
  if (typed.issuer !== loadedMetadata.issuer) annotationArgs.push("--issuer", typed.issuer);
  if (annotationArgs.length) runs.push(["metadata-edit", "-i", metaImpDir, ...annotationArgs]);
  if (!runs.length) {
    setStatus("Nothing changed");
    return;
  }
  setStatus("Saving metadata...");
  for (const args of runs) {
    const result = await Command.sidecar("imfwizard", args).execute();
    if (result.code !== 0) {
      setStatus("✗ Failed: " + (result.stderr || result.stdout));
      return;
    }
  }
  loadedMetadata = typed;
  setStatus("✓ Metadata saved");
});

// === Batch Delivery ===
document.getElementById("del-start")?.addEventListener("click", async () => {
  const video = document.getElementById("del-video").value;
  const audio = document.getElementById("del-audio").value;
  const title = document.getElementById("del-title").value || "Untitled";
  const output = document.getElementById("del-output").value;
  const box = document.getElementById("del-results");
  box.classList.add("visible");

  const targets = [...document.getElementById("del-start")
    .closest("section")
    .querySelectorAll(".checkbox-group input:checked")]
    .map(cb => cb.value);

  if (!targets.length) {
    box.textContent = "Please select at least one delivery target.";
    return;
  }

  box.textContent = `Submitting ${targets.length} delivery job(s)...`;
  const propertiesBitrate = parseInt(document.getElementById("prop-bandwidth")?.value) || 250;
  const jobIds = [];
  const lines = [];
  for (const target of targets) {
    try {
      const bandwidth = await invoke("delivery_preset_bitrate", { name: target }) ?? propertiesBitrate;
      // no dialog here: the panel picks its own source and queues a run per target
      const result = await invoke("submit_job", {
        videoPath: video,
        title: `${title} [${target}]`,
        outputDir: `${output}/${target}`,
        audioPath: audio || null,
        hintsAccepted: true,
        framerate: document.getElementById("prop-framerate")?.value || "24/1",
        contentKind: document.getElementById("prop-content-kind")?.value || "feature",
        bandwidth,
        qualityPsnr: parseFloat(document.getElementById("prop-quality-psnr")?.value) || null,
      });
      jobIds.push(result.jobId);
      lines.push(`✓ Queued ${target} at ${bandwidth} Mbps`);
    } catch (e) {
      lines.push(`✗ Failed to queue ${target}: ${e}`);
    }
  }
  box.textContent = lines.join("\n");
  setStatus(`${jobIds.length} delivery jobs queued`);
});

// === Utilities ===
function setStatus(text) {
  const el = document.getElementById("status-text");
  if (el) {
    el.textContent = text;
    el.title = text;
  }
}

// === Free disk ===
const DISK_REFRESH_MS = 30000;
const DISK_LOW_PERCENT = 10;

function formatBytes(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) { value /= 1000; unit++; }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

async function refreshDiskSpace() {
  const el = document.getElementById("status-disk");
  if (!el) return;
  const path = document.getElementById("prop-output")?.value || await documentsOrHomeDir();
  let space;
  try {
    space = await invoke("disk_space", { path });
  } catch {
    el.textContent = "";
    el.title = "";
    return;
  }
  const percent = Math.round(space.percent_free);
  el.textContent = `💾 ${percent}%`;
  el.title = `${formatBytes(space.free_bytes)} free of ${formatBytes(space.total_bytes)} on ${path}`;
  el.style.color = percent <= DISK_LOW_PERCENT ? "#ff6b6b" : "";
}

refreshDiskSpace();
setInterval(refreshDiskSpace, DISK_REFRESH_MS);

// === Title sync ===
function setProjectTitle(title) {
  const titleElement = document.getElementById("prop-title");
  titleElement.value = title;
  titleElement.dispatchEvent(new Event("input"));
}

document.getElementById("prop-title")?.addEventListener("input", (e) => {
  const title = e.target.value.trim();
  project.title = title;
});

// === Projects ===
function buildPanel() {
  return { elementById: (id) => document.getElementById(id), project };
}

function serializeBuildPanel() {
  return serializeForm({ ...buildPanel(), audioMap: audioMapSpec() });
}

async function restoreBuildPanel(saved, projectPath) {
  const { form, notRestored } = restoreFormState(saved, buildPanelDefaults, buildPanel());
  nextAssetId = Math.max(0, ...project.assets.map((asset) => asset.id)) + 1;
  nextCplId = Math.max(0, ...project.compositions.map((composition) => composition.id)) + 1;
  delete document.getElementById("prop-output").dataset.autoFilled;

  renderCplTabs();
  // undefined matches no sound path, not even none, so the matrix is drawn again
  audioMapSoundPath = undefined;
  previewedClipIndex = null;
  showActiveTimeline();
  probeUnprobedClips();
  renderAssets();
  const packagePath = projectPath ? packagePathBeside(projectPath) : null;
  packageBesideProject = packagePath && (await existsInScope(packagePath)) ? packagePath : null;
  const builtRequestText = packageBesideProject && finishedBuildRequest(FINISHED_BUILDS_KEY, packageBesideProject);
  finishedBuild = builtRequestText ? { requestText: builtRequestText, packagePath: packageBesideProject } : null;
  clearPreviewSelection();
  // the last project's film would otherwise stay loaded
  const previewWasShowing = isPreviewVisible();
  stopPreview();
  if (previewWasShowing) previewCurrentTarget();
  refreshDiskSpace();

  await audioMapDrawn;
  let unroutedCells = 0;
  for (const { input, output, gain } of audioMapCells(form.audioMap)) {
    const cell = document.querySelector(`#prop-audio-map input[data-input="${input}"][data-lane="${output}"]`);
    if (cell) cell.value = gain;
    else unroutedCells += 1;
  }
  if (unroutedCells) notRestored.push(`${unroutedCells} audio map routes`);
  updateBuildButton();
  return notRestored;
}

async function retitleRecentPackage(packagePath, projectPath) {
  const title = await askForText({
    title: "Retitle IMP",
    label: "New content title",
    value: packagePath.split(/[/\\]/).pop(),
  });
  if (!title?.trim()) return;
  const ok = await tauriConfirm(
    `Retitle to ${title}? The CPL gets a new composition id, so any KDM, supplemental IMP or delivery made from the old one no longer matches. A signed package loses its signature.`,
    { title: "Retitle IMP", kind: "warning" },
  );
  if (!ok) return;
  let newPath;
  try {
    newPath = await invoke("retitle_imp", { path: packagePath, title });
  } catch (e) {
    tauriMessage(String(e), { title: "Retitle failed", kind: "error" });
    return;
  }
  setStatus(`Retitled to ${title.trim()}`);
  // keeps the project file beside a renamed package folder
  if (newPath === packagePath) addRecentProject(projectPath, title.trim());
  else await moveProjectFile(projectPath, projectPathBeside(newPath), title.trim());
}

async function deleteRecentPackage(packagePath) {
  const ok = await tauriConfirm(`Delete ${packagePath} and everything in it?`, {
    title: "Delete IMP",
    kind: "warning",
  });
  if (!ok) return;
  try {
    await invoke("delete_imp", { path: packagePath });
  } catch (e) {
    tauriMessage(String(e), { title: "Delete failed", kind: "error" });
    renderRecentProjects();
    return;
  }
  setStatus(`Deleted ${packagePath}`);
  renderRecentProjects();
  refreshDiskSpace();
}

// === Desktop Notifications ===
if ("Notification" in window && Notification.permission === "default") {
  Notification.requestPermission();
}

// === Status Bar Stats ===
function updateStatusStats() {
  const el = document.getElementById("status-stats");
  if (!el) return;
  const n = project.assets.length;
  const v = project.assets.filter(a => a.type === 'video').length;
  const a = project.assets.filter(a => a.type === 'audio').length;
  if (n === 0) { el.textContent = ""; } else {
    const parts = [];
    if (v) parts.push(`${v} video`);
    if (a) parts.push(`${a} audio`);
    const s = project.assets.filter(a => a.type === 'subtitle').length;
    if (s) parts.push(`${s} sub`);
    el.textContent = `${n} assets (${parts.join(', ')})`;
  }
  updateToolbarState();
}

// === Toolbar Button State ===
function beginBuild(title) {
  buildsInFlight.beginBuild(title);
  hidePostBuildActions();
  updateToolbarState();
}

function endBuild(title) {
  buildsInFlight.endBuild(title);
  updateToolbarState();
  refreshDiskSpace();
}

const BUILD_BUTTON_TEXT = "Build IMP";
const BUILT_BUTTON_TEXT = "IMP Built";
const FINISHED_BUILD_CHECK_MILLISECONDS = 1000;
const FINISHED_BUILDS_KEY = "imfwizard-finished-builds";
let finishedBuild = null;

function matchesFinishedBuild() {
  if (!finishedBuild) return false;
  try {
    return JSON.stringify(currentJobRequest()) === finishedBuild.requestText;
  } catch {
    // a field the build would refuse cannot match the build that ran
    return false;
  }
}

function updateBuildButton() {
  const buildBtn = document.getElementById("btn-build");
  if (!buildBtn) return;
  const title = document.getElementById("prop-title")?.value?.trim();
  const alreadyBuilt = matchesFinishedBuild();
  buildBtn.disabled = !(hasPicture() && title) || buildsInFlight.buildInFlight(title) || alreadyBuilt;
  buildBtn.textContent = alreadyBuilt ? BUILT_BUTTON_TEXT : BUILD_BUTTON_TEXT;
}

// polled, since the form changes through many paths
async function refreshFinishedBuild() {
  if (finishedBuild && !(await existsInScope(finishedBuild.packagePath))) {
    forgetFinishedBuild(FINISHED_BUILDS_KEY, finishedBuild.packagePath);
    finishedBuild = null;
  }
  if (packageBesideProject && !(await existsInScope(packageBesideProject))) packageBesideProject = null;
  updateToolbarState();
}

setInterval(refreshFinishedBuild, FINISHED_BUILD_CHECK_MILLISECONDS);

function updateToolbarState() {
  updateBuildButton();
  const title = document.getElementById("prop-title")?.value?.trim();
  const hasTitle = !!title;
  const previewBtn = document.getElementById("btn-preview");
  const supBtn = document.getElementById("btn-supplement");
  const target = previewTarget(previewTargetInput());
  if (previewBtn) previewBtn.disabled = !previewButtonEnabled(target, previewShownPath, previewPlaybackEnded);
  setActionButtonTooltip("preview", previewButtonTitle(target, "IMP"));
  if (supBtn) supBtn.disabled = !hasTitle;
}

// Keep title in sync and update toolbar state
document.getElementById("prop-title")?.addEventListener("input", () => { updateToolbarState(); });

// === Context Menu ===
const ctxMenu = document.getElementById("context-menu");
let ctxAssetId = null;

function showContextMenu(e, assetId) {
  e.preventDefault();
  ctxAssetId = assetId;
  ctxMenu.style.left = e.clientX + "px";
  ctxMenu.style.top = e.clientY + "px";
  ctxMenu.hidden = false;
}

document.addEventListener("click", () => { if (ctxMenu) ctxMenu.hidden = true; });

function takeAssetOut(asset) {
  project.assets = project.assets.filter(a => a !== asset);
  for (const composition of project.compositions) composition.timeline = withoutAsset(composition.timeline, asset.id);
  if (selectedPreview?.kind === "source" && selectedPreview.path === asset.path) clearPreviewSelection();
  fillTimelineFromUnplacedAssets();
  renderAssets();
  showActiveTimeline();
}

async function removeAsset(assetId) {
  const asset = project.assets.find(a => a.id === assetId);
  if (!asset) return;
  if (!(await tauriConfirm(`Remove "${asset.name}" from project?`))) return;
  takeAssetOut(asset);
}

ctxMenu?.querySelectorAll("button").forEach(btn => {
  btn.addEventListener("click", () => {
    const action = btn.dataset.action;
    const asset = project.assets.find(a => a.id === ctxAssetId);
    if (!asset) return;
    if (action === "preview") {
      previewSource(asset.path);
    } else if (action === "remove") {
      removeAsset(ctxAssetId);
    } else if (action === "reveal") {
      // reveals the file in the OS file manager (shell open only accepts URLs)
      revealItemInDir(asset.path);
    }
    ctxMenu.hidden = true;
  });
});

// === Progress in Title Bar ===
function setTitleProgress(percent, stage) {
  setWindowTitleStatus(titleStatusForProgress(percent, stage));
}

// === Asset Filter ===
document.getElementById("asset-filter")?.addEventListener("input", (e) => {
  const q = e.target.value.toLowerCase();
  document.querySelectorAll("#asset-list .asset-item").forEach(el => {
    const name = el.querySelector(".asset-name")?.textContent?.toLowerCase() || "";
    el.style.display = name.includes(q) ? "" : "none";
  });
});

// === Auto-detect Video Properties (ffprobe) ===
async function probeVideo(path) {
  try {
    const cmd = Command.create("ffprobe", [
      "-v", "quiet", "-print_format", "json",
      "-show_streams", "-show_format", path
    ]);
    const result = await cmd.execute();
    if (result.code !== 0) return null;
    return ffprobeVideoInfo(JSON.parse(result.stdout));
  } catch { return null; }
}

// === Init ===
initTimelineEditor(document.getElementById("timeline-editor"), {
  fps: DEFAULT_TIMELINE_FPS,
  reelWord: "segment",
  assetName,
  assetKind: (assetId) => TIMELINE_KIND_BY_ASSET_TYPE[assetById(assetId).type],
  sourceLength,
  noAudioStream: (assetId) => assetById(assetId).noAudioStream,
  onChange: timelineEdited,
  previewShowsClipSource: () => previewedClipIndex !== null,
  previewClipSource: previewClipSourceAt,
  pickClipSource: (assetId) => selectPreview("source", assetPath(assetId)),
  unpickClipSource: (assetId) => {
    if (selectedPreview?.path === assetPath(assetId)) clearPreviewSelection();
  },
  playTimeline,
  seekTimeline: previewSeekOnceLoaded,
  previewShowsBuiltPackage: previewShowsProjectPackage,
  seekBuiltPackage: seekProjectPackage,
  loadKeepingTransport,
});
renderAssets();
showActiveTimeline();
const buildPanelDefaults = serializeBuildPanel();
initProjects({
  wizard: "imfwizard",
  projectFileVersion: PROJECT_FILE_VERSION,
  projectFileMigrations: PROJECT_FILE_MIGRATIONS,
  applicationName: "IMF Wizard",
  packageNoun: "IMP",
  outputFields: OUTPUT_FIELDS,
  textFields: TEXT_FIELDS,
  defaults: buildPanelDefaults,
  defaultProjectFolder: defaultOutputFolder,
  setProjectTitle,
  setOutputFolder: placePackageInProjectFolder,
  serialize: serializeBuildPanel,
  restore: restoreBuildPanel,
  projectTitle: (form) => form.title?.trim(),
  onQueue: addToPlaylist,
  onRetitle: retitleRecentPackage,
  onDelete: deleteRecentPackage,
  afterRecentRender: applyPreviewSelection,
  setStatus,
});
updateStatusStats();
initPreview();
preferencesLoaded.then(() => initPlayerControlsPanel({ preferences: getPrefs(), save: (controls) => savePrefs({ ...getPrefs(), ...controls }) }));
// wry leaves a macOS WKWebView white until its page paints, whatever the window background
preferencesLoaded.finally(() => getCurrentWindow().show());
watchPreviewShown((path, ended) => {
  previewShownPath = path;
  previewPlaybackEnded = ended;
  previewedClipIndex = path === null ? null : clipIndexShowing(path, previewedClipIndex);
  updateToolbarState();
});
watchPreviewTimelinePosition(followTimelinePosition);
initTimeline();
initPlaylist(document.getElementById("playlist"), { loadPackage: previewBuiltPackage });
initJobsPanel({
  tableBody: document.getElementById("jobs-tbody"),
  statusBadge: document.getElementById("jobs-status"),
  refreshButton: document.getElementById("jobs-refresh"),
});
setStatus("Ready");

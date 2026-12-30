const { app, BrowserWindow, ipcMain, dialog, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const crypto = require("crypto");
const { spawn, execSync } = require("child_process");

const BACKEND_DIR = path.join(__dirname, "..", "..", "backend");
const PYTHON_BIN =
  process.platform === "win32"
    ? path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
    : path.join(BACKEND_DIR, ".venv", "bin", "python");

const SESSION_DIR = path.join(app.getPath("temp"), `auto-cut-session-${process.pid}`);
const THUMB_DIR = path.join(SESSION_DIR, "thumbs");
const LUT_CACHE_DIR = path.join(SESSION_DIR, "luts");

const AUTOSAVE_PATH = () => path.join(app.getPath("userData"), "autosave-project.json");

let mainWindow;
let cachedFfmpeg = null;

// Dev runs the venv's python.exe against service.py directly; a packaged
// build ships a PyInstaller-frozen exe instead (see electron-builder.yml)
// so end users need neither Python nor pip installs.
function getBackendCommand() {
  if (app.isPackaged) {
    return { cmd: path.join(process.resourcesPath, "backend", "auto_cut_service.exe"), baseArgs: [] };
  }
  return { cmd: PYTHON_BIN, baseArgs: [path.join(BACKEND_DIR, "service.py")] };
}

function findFileRecursive(dir, filename) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      const found = findFileRecursive(full, filename);
      if (found) return found;
    } else if (entry.name === filename) {
      return full;
    }
  }
  return null;
}

// A packaged build ships its own ffmpeg.exe (see electron-builder.yml's
// extraResources) so end users never need FFmpeg installed. Dev machines
// fall back through PATH, then a winget-cache scan (PATH often isn't
// refreshed in this already-running process right after `winget install`).
function resolveFfmpeg() {
  if (cachedFfmpeg) return cachedFfmpeg;
  if (app.isPackaged) {
    const bundled = path.join(process.resourcesPath, "ffmpeg", "ffmpeg.exe");
    if (fs.existsSync(bundled)) return (cachedFfmpeg = bundled);
  }
  if (process.env.FFMPEG_PATH) return (cachedFfmpeg = process.env.FFMPEG_PATH);
  try {
    const out = execSync("where ffmpeg", { encoding: "utf-8" });
    const first = out.split(/\r?\n/).find(Boolean);
    if (first) return (cachedFfmpeg = first.trim());
  } catch {
    /* not on PATH in this process; fall through */
  }
  const wingetDir = path.join(process.env.LOCALAPPDATA || "", "Microsoft", "WinGet", "Packages");
  if (fs.existsSync(wingetDir)) {
    for (const entry of fs.readdirSync(wingetDir)) {
      if (entry.startsWith("Gyan.FFmpeg")) {
        const found = findFileRecursive(path.join(wingetDir, entry), "ffmpeg.exe");
        if (found) return (cachedFfmpeg = found);
      }
    }
  }
  return (cachedFfmpeg = "ffmpeg");
}

const FINAL_EVENTS = new Set(["analyze_done", "render_done", "preview_done", "lut_done"]);

function runService(args, onEvent = () => {}) {
  return new Promise((resolve, reject) => {
    const { cmd, baseArgs } = getBackendCommand();
    const proc = spawn(cmd, [...baseArgs, ...args], { cwd: BACKEND_DIR });

    let buffer = "";
    let finalEvent = null;
    let errorEvent = null;
    let stderrBuf = "";

    proc.stdout.on("data", (chunk) => {
      buffer += chunk.toString();
      let idx;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 1);
        if (!line) continue;
        let evt;
        try {
          evt = JSON.parse(line);
        } catch {
          continue;
        }
        onEvent(evt);
        if (FINAL_EVENTS.has(evt.event)) finalEvent = evt;
        if (evt.event === "error") errorEvent = evt;
      }
    });

    proc.stderr.on("data", (chunk) => {
      stderrBuf += chunk.toString();
    });

    proc.on("close", (code) => {
      if (errorEvent) return reject(new Error(errorEvent.message));
      if (code !== 0) return reject(new Error(stderrBuf.slice(-2000) || `backend exited with code ${code}`));
      if (!finalEvent) return reject(new Error("backend process ended without a final event"));
      resolve(finalEvent);
    });

    proc.on("error", reject);
  });
}

// Cached by rounded intensity so repeated slider tweaks at the same value
// (e.g. snapping back to a prior position) don't regenerate the LUT.
async function getLutPath(intensity) {
  const rounded = Math.round(Math.max(0, Math.min(1, intensity)) * 100) / 100;
  const dest = path.join(LUT_CACHE_DIR, `lut_${rounded}.cube`);
  if (fs.existsSync(dest)) return dest;
  await runService(["make-lut", "--out", dest, "--intensity", String(rounded)]);
  return dest;
}

// Mirrors assemble.py's _grade_and_mix mapping (grain_strength -> noise
// alls, vignette_strength -> angle) so thumbnail previews match what the
// final render will actually look like. Keep these two in sync.
function buildGradingFilter(lutPath, grain, vignette) {
  const grainAlls = Math.max(0, grain) * 8;
  const vignetteAngle = Math.PI / 2 - Math.max(0, Math.min(1, vignette)) * (Math.PI / 4);
  const filters = [`lut3d=file='${escapeFilterPath(lutPath)}'`];
  if (grainAlls > 0) filters.push(`noise=alls=${grainAlls.toFixed(2)}:allf=t+u`);
  if (vignette > 0) filters.push(`vignette=${vignetteAngle.toFixed(4)}`);
  return filters.join(",");
}

function escapeFilterPath(p) {
  return p.replace(/\\/g, "/").replace(/:/g, "\\:");
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1080,
    minHeight: 680,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const devServerUrl = process.env.VITE_DEV_SERVER_URL;
  if (devServerUrl) {
    mainWindow.loadURL(devServerUrl);
  } else {
    mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }
}

app.whenReady().then(() => {
  fs.mkdirSync(SESSION_DIR, { recursive: true });
  fs.mkdirSync(THUMB_DIR, { recursive: true });
  fs.mkdirSync(LUT_CACHE_DIR, { recursive: true });
  createWindow();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

ipcMain.handle("dialog:selectClips", async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "選擇影片素材",
    properties: ["openFile", "multiSelections"],
    filters: [{ name: "Video", extensions: ["mp4", "mov", "mkv", "avi"] }],
  });
  return result.canceled ? [] : result.filePaths;
});

ipcMain.handle("dialog:selectMusic", async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "選擇背景音樂",
    properties: ["openFile"],
    filters: [{ name: "Audio", extensions: ["mp3", "wav", "m4a", "flac", "aac"] }],
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("pipeline:analyze", async (_event, { clips, music, mode, shotSeconds }) => {
  const projectPath = AUTOSAVE_PATH();
  const finalEvent = await runService(
    ["analyze", "--clips", ...clips, "--music", music, "--project", projectPath,
     "--mode", mode || "mainstone", "--shot-seconds", String(shotSeconds || 4.5)],
    (evt) => mainWindow.webContents.send("pipeline:progress", evt)
  );
  return finalEvent;
});

async function runRender(project, { preview }) {
  const projectPath = path.join(SESSION_DIR, preview ? "project_preview.json" : "project_render.json");
  fs.writeFileSync(projectPath, JSON.stringify(project));
  const outPath = path.join(SESSION_DIR, preview ? "preview.mp4" : "output.mp4");
  const args = [
    "render",
    "--project", projectPath,
    "--out", outPath,
    "--work-dir", path.join(SESSION_DIR, preview ? "preview_work" : "render_work"),
    "--ffmpeg", resolveFfmpeg(),
  ];
  if (preview) args.push("--preview");
  return runService(args, (evt) => mainWindow.webContents.send("pipeline:progress", evt));
}

ipcMain.handle("pipeline:render", async (_event, { project }) => runRender(project, { preview: false }));
ipcMain.handle("pipeline:preview", async (_event, { project }) => runRender(project, { preview: true }));

// Autosave: the whole project (slots, choices, settings, subtitles) is one
// JSON in userData, rewritten on every edit so a crash/close loses nothing.
ipcMain.handle("project:save", async (_event, { project }) => {
  fs.writeFileSync(AUTOSAVE_PATH(), JSON.stringify(project));
  return AUTOSAVE_PATH();
});
ipcMain.handle("project:load", async () => {
  try {
    return JSON.parse(fs.readFileSync(AUTOSAVE_PATH(), "utf-8"));
  } catch {
    return null;
  }
});
ipcMain.handle("project:clear", async () => {
  try { fs.unlinkSync(AUTOSAVE_PATH()); } catch { /* already gone */ }
  return true;
});

ipcMain.handle("dialog:saveOutput", async (_event, { fromPath }) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    title: "儲存成品影片",
    defaultPath: "autocut-output.mp4",
    filters: [{ name: "Video", extensions: ["mp4"] }],
  });
  if (result.canceled || !result.filePath) return null;
  fs.copyFileSync(fromPath, result.filePath);
  return result.filePath;
});

ipcMain.handle("thumbnail:get", async (_event, { clipPath, time }) => {
  // Plain frame grab, cached forever per (clip,time): style is previewed
  // with CSS filters in the renderer, so sliders never re-run ffmpeg.
  const key = crypto.createHash("md5").update(`${clipPath}@${time}`).digest("hex");
  const dest = path.join(THUMB_DIR, `${key}.jpg`);
  if (fs.existsSync(dest)) return dest;
  const vf = "scale=320:-2";

  await new Promise((resolve, reject) => {
    const proc = spawn(resolveFfmpeg(), [
      "-y",
      "-ss", String(time),
      "-i", clipPath,
      "-frames:v", "1",
      "-vf", vf,
      "-q:v", "4",
      dest,
    ]);
    let stderrBuf = "";
    proc.stderr.on("data", (c) => { stderrBuf += c.toString(); });
    proc.on("close", (code) => (code === 0 ? resolve() : reject(new Error(stderrBuf.slice(-1000)))));
    proc.on("error", reject);
  });
  return dest;
});

ipcMain.handle("shell:showItemInFolder", (_event, { path: itemPath }) => {
  shell.showItemInFolder(itemPath);
});

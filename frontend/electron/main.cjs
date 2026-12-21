const { app, BrowserWindow, dialog, session, shell, systemPreferences } = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

let mainWindow = null;
let backendProcess = null;
let backendOrigin = "";

function pathExists(filePath) {
  try {
    fs.accessSync(filePath);
    return true;
  } catch {
    return false;
  }
}

function getProjectRoot() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, "backend");
  }
  return path.resolve(__dirname, "..", "..");
}

function getBackendExecutable() {
  if (!app.isPackaged) {
    return "";
  }

  const executableName =
    process.platform === "win32" ? "analytics-agent-backend.exe" : "analytics-agent-backend";
  const candidate = path.join(process.resourcesPath, "backend-bin", executableName);
  return pathExists(candidate) ? candidate : "";
}

function getPythonCommand(projectRoot) {
  if (process.env.SENTIA_PYTHON) {
    return process.env.SENTIA_PYTHON;
  }

  const venvPython =
    process.platform === "win32"
      ? path.join(projectRoot, ".venv", "Scripts", "python.exe")
      : path.join(projectRoot, ".venv", "bin", "python");

  return pathExists(venvPython) ? venvPython : "python3";
}

function getAppDataDir() {
  return app.isPackaged
    ? path.join(app.getPath("userData"), "runtime")
    : getProjectRoot();
}

function copyResourceItem(sourceRoot, targetRoot, itemName) {
  const sourcePath = path.join(sourceRoot, itemName);
  const targetPath = path.join(targetRoot, itemName);

  if (!pathExists(sourcePath)) {
    return;
  }

  fs.rmSync(targetPath, { recursive: true, force: true });
  fs.cpSync(sourcePath, targetPath, { recursive: true });
}

function mergeIntoDir(fromPath, toPath) {
  if (!pathExists(fromPath)) {
    return;
  }
  fs.mkdirSync(toPath, { recursive: true });
  fs.cpSync(fromPath, toPath, { recursive: true });
}

function getResourceDir(projectRoot, appDataDir) {
  if (!app.isPackaged) {
    return projectRoot;
  }

  const targetRoot = path.join(appDataDir, "backend-resources");
  fs.mkdirSync(targetRoot, { recursive: true });

  for (const itemName of [
    "analytics_app.py",
    "requirements.txt",
    "sentia_agents",
    "frontend",
  ]) {
    copyResourceItem(projectRoot, targetRoot, itemName);
  }

  // analytic_ready_tables: merge without wiping so user-added files survive restarts.
  // Bundled tables are applied first; then user-contributed tables from Documents
  // overlay on top (user files win on name collision).
  const targetAnalyticDir = path.join(targetRoot, "analytic_ready_tables");
  mergeIntoDir(path.join(projectRoot, "analytic_ready_tables"), targetAnalyticDir);
  mergeIntoDir(
    path.join(app.getPath("documents"), "Analytics Agent", "analytic_ready_tables"),
    targetAnalyticDir
  );

  return targetRoot;
}

function findOpenPort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();

    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 8000;
      server.close(() => resolve(port));
    });
  });
}

async function waitForBackend(url, timeoutMs = 90000) {
  const startedAt = Date.now();

  while (Date.now() - startedAt < timeoutMs) {
    try {
      const response = await fetch(`${url}/api/health`);
      if (response.ok) {
        return;
      }
    } catch {
      // The backend is still starting.
    }

    await new Promise((resolve) => setTimeout(resolve, 300));
  }

  throw new Error("Timed out while waiting for the Analytics Agent backend to start.");
}

async function startSandboxWarmup(url) {
  try {
    await fetch(`${url}/api/sandbox/warmup`, { method: "POST" });
  } catch (error) {
    console.error("[backend] sandbox warm-up request failed:", error.message);
  }
}

function getDockerCommandCandidates() {
  const candidates = ["docker"];

  if (process.platform === "darwin") {
    candidates.push(
      "/usr/local/bin/docker",
      "/opt/homebrew/bin/docker",
      "/Applications/Docker.app/Contents/Resources/bin/docker"
    );
  }

  return [...new Set(candidates)];
}

function getExecutableSearchPath() {
  const currentPath = process.env.PATH || "";

  if (process.platform !== "darwin") {
    return currentPath;
  }

  // Apps opened from Finder inherit a minimal PATH. Docker's Python SDK reads
  // ~/.docker/config.json and launches the configured credential helper (usually
  // `docker-credential-desktop`) by name, so the Docker Desktop resource directory
  // must also be visible to the packaged backend process.
  const macExecutableDirs = [
    "/Applications/Docker.app/Contents/Resources/bin",
    path.join(os.homedir(), ".docker", "bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
  ];
  const existingEntries = currentPath.split(path.delimiter).filter(Boolean);
  return [...new Set([...macExecutableDirs, ...existingEntries])].join(path.delimiter);
}

function checkDockerAvailable() {
  const executableSearchPath = getExecutableSearchPath();

  for (const dockerCommand of getDockerCommandCandidates()) {
    if (path.isAbsolute(dockerCommand) && !pathExists(dockerCommand)) {
      continue;
    }

    try {
      const result = spawnSync(dockerCommand, ["info"], {
        env: { ...process.env, PATH: executableSearchPath },
        stdio: "ignore",
        timeout: 5000,
        windowsHide: true,
      });
      if (result.status === 0 && !result.error) {
        return true;
      }
    } catch {
      // Try the next Docker CLI location.
    }
  }

  return false;
}

function getSettingsPath() {
  return path.join(app.getPath("userData"), "app-settings.json");
}

function readSettings() {
  try {
    return JSON.parse(fs.readFileSync(getSettingsPath(), "utf-8"));
  } catch {
    return {};
  }
}

function writeSettings(updates) {
  const settingsPath = getSettingsPath();
  fs.mkdirSync(path.dirname(settingsPath), { recursive: true });
  const current = readSettings();
  fs.writeFileSync(settingsPath, JSON.stringify({ ...current, ...updates }, null, 2), "utf-8");
}

function getSetupScriptPath() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, "setup.ps1");
  }
  return path.join(getProjectRoot(), "scripts", "setup.ps1");
}

async function warnIfDockerUnavailable() {
  if (process.env.SENTIA_AGENTS_USE_DOCKER === "0" || checkDockerAvailable()) {
    return;
  }

  const setupScript = getSetupScriptPath();
  const hasSetup = process.platform === "win32" && pathExists(setupScript);

  const buttons = hasSetup
    ? ["Set Up Docker (Recommended)", "Continue Anyway"]
    : ["Continue Anyway"];

  const result = await dialog.showMessageBox(mainWindow, {
    type: "warning",
    title: "Docker Desktop not detected",
    message: "Docker Desktop is not running",
    detail: hasSetup
      ? "Analytics Agent needs Docker Desktop for sandboxed analysis.\n\nClick \"Set Up Docker\" to install Docker Desktop and build the required image automatically. A system restart may be required during setup."
      : "Analytics Agent uses Docker for sandboxed code execution. Agent analysis runs may fail until Docker Desktop is running.",
    buttons,
    defaultId: 0,
  });

  if (hasSetup && result.response === 0) {
    spawn("powershell", ["-ExecutionPolicy", "Bypass", "-File", setupScript], {
      detached: true,
      stdio: "ignore",
    }).unref();
    app.quit();
  }
}

function openLoadingWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 940,
    minWidth: 1024,
    minHeight: 700,
    title: "Analytics Agent",
    backgroundColor: "#f7f8fb",
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.loadFile(path.join(__dirname, "loading.html"));
  mainWindow.once("ready-to-show", () => mainWindow?.show());

  mainWindow.webContents.setWindowOpenHandler(({ url: targetUrl }) => {
    shell.openExternal(targetUrl);
    return { action: "deny" };
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function isTrustedMediaOrigin(urlString) {
  try {
    const parsed = new URL(urlString);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    if (backendOrigin && parsed.origin === backendOrigin) {
      return true;
    }
    return parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
  } catch {
    return false;
  }
}

function configureMediaPermissions() {
  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
    if (permission !== "media") {
      callback(false);
      return;
    }

    const mediaTypes = Array.isArray(details?.mediaTypes) ? details.mediaTypes : [];
    const requestsAudio = mediaTypes.length === 0 || mediaTypes.includes("audio");
    callback(requestsAudio && isTrustedMediaOrigin(webContents.getURL()));
  });

  session.defaultSession.setPermissionCheckHandler((webContents, permission, requestingOrigin) => {
    if (permission !== "media") {
      return false;
    }
    return isTrustedMediaOrigin(requestingOrigin || webContents.getURL());
  });
}

async function requestMacMicrophoneAccess() {
  if (process.platform !== "darwin" || !app.isPackaged) {
    return;
  }

  try {
    const status = systemPreferences.getMediaAccessStatus("microphone");
    if (status === "not-determined") {
      await systemPreferences.askForMediaAccess("microphone");
    }
  } catch (error) {
    console.error("[media] microphone permission request failed:", error.message);
  }
}

async function startBackend() {
  const projectRoot = getProjectRoot();
  const backendExecutable = getBackendExecutable();
  const pythonCommand = getPythonCommand(projectRoot);
  const port = await findOpenPort();
  const baseUrl = `http://127.0.0.1:${port}`;
  backendOrigin = baseUrl;
  const command = backendExecutable || pythonCommand;
  const args = backendExecutable
    ? ["--host", "127.0.0.1", "--port", String(port)]
    : ["-m", "uvicorn", "analytics_app:app", "--host", "127.0.0.1", "--port", String(port)];
  const appDataDir = getAppDataDir();
  const resourceDir = getResourceDir(projectRoot, appDataDir);
  const executableSearchPath = getExecutableSearchPath();

  fs.mkdirSync(appDataDir, { recursive: true });

  backendProcess = spawn(
    command,
    args,
    {
      cwd: projectRoot,
      env: {
        ...process.env,
        PATH: executableSearchPath,
        PYTHONUNBUFFERED: "1",
        SENTIA_APP_DATA_DIR: appDataDir,
        SENTIA_RESOURCE_DIR: resourceDir,
      },
      stdio: ["ignore", "pipe", "pipe"],
    }
  );

  backendProcess.stdout.on("data", (data) => {
    console.log(`[backend] ${data.toString().trim()}`);
  });

  backendProcess.stderr.on("data", (data) => {
    console.error(`[backend] ${data.toString().trim()}`);
  });

  backendProcess.on("exit", (code, signal) => {
    if (code !== 0 && signal !== "SIGTERM" && mainWindow) {
      dialog.showErrorBox(
        "Backend stopped",
        `The Analytics Agent backend exited unexpectedly with code ${code ?? "unknown"}.`
      );
    }
  });

  await waitForBackend(baseUrl);
  void startSandboxWarmup(baseUrl);
  return baseUrl;
}

function stopBackend() {
  if (!backendProcess || backendProcess.killed) {
    return;
  }

  if (process.platform === "win32") {
    spawn("taskkill", ["/pid", String(backendProcess.pid), "/f", "/t"]);
  } else {
    backendProcess.kill("SIGTERM");
  }

  backendProcess = null;
}

app.whenReady().then(async () => {
  configureMediaPermissions();
  openLoadingWindow();

  try {
    await warnIfDockerUnavailable();
    const backendUrl = await startBackend();
    mainWindow?.loadURL(backendUrl);
    await requestMacMicrophoneAccess();
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    dialog.showErrorBox("Could not start Analytics Agent", message);
    app.quit();
  }

  if (app.isPackaged && pathExists(path.join(process.resourcesPath, "app-update.yml"))) {
    try {
      const { autoUpdater } = require("electron-updater");
      autoUpdater.on("error", (err) => {
        console.error("[updater]", err.message);
      });
      autoUpdater.checkForUpdatesAndNotify();
    } catch (err) {
      console.error("[updater] not available:", err.message);
    }
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0 && mainWindow) {
    mainWindow.show();
  }
});

app.on("before-quit", stopBackend);

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

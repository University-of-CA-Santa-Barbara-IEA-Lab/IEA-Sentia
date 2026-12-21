const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const projectRoot = path.resolve(__dirname, "..", "..");
const pythonPath = process.platform === "win32"
  ? path.join(projectRoot, ".venv", "Scripts", "python.exe")
  : path.join(projectRoot, ".venv", "bin", "python");
const python = fs.existsSync(pythonPath) ? pythonPath : (process.platform === "win32" ? "python" : "python3");

const result = spawnSync(
  python,
  ["-m", "PyInstaller", "analytics_app.spec", "--noconfirm"],
  {
    cwd: projectRoot,
    env: {
      ...process.env,
      PYINSTALLER_CONFIG_DIR: path.join(projectRoot, "build", "pyinstaller-cache"),
    },
    stdio: "inherit",
  }
);

process.exit(result.status ?? 1);

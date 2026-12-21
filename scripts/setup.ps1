#Requires -Version 5.1
<#
.SYNOPSIS
    Analytics Agent one-click setup for Windows.
.DESCRIPTION
    Installs Docker Desktop, enables the required Windows features, builds the
    Analytics Agent sandbox image, and continues automatically after the restart
    that Docker's first-time install requires.

    Run this script once before launching Analytics Agent for the first time.
    If a system restart is needed it registers a scheduled task that continues
    setup automatically at next login (admin level).

    NOTE: Docker Desktop is free for personal use and small businesses
    (fewer than 250 employees AND under $10M revenue). Larger organisations
    need a paid Docker subscription — see https://www.docker.com/pricing/
#>
[CmdletBinding()]
param(
    [switch]$Phase2  # internal: set by the post-restart scheduled task
)

$ErrorActionPreference = "Stop"

# ── Constants ──────────────────────────────────────────────────────────────────

$AppName         = "Analytics Agent"
$SandboxImage    = "sentia-agents-sandbox:latest"
$TaskName        = "${AppName}SetupContinue"
$Phase2FlagDir   = "$env:LOCALAPPDATA\$AppName"
$Phase2Flag      = "$Phase2FlagDir\setup_phase2.flag"
$DockerDesktopExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
$DockerInstallerUrl = "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe"
$DockerInstallerPath = "$env:TEMP\DockerDesktopInstaller.exe"

# ── Helpers ────────────────────────────────────────────────────────────────────

function Write-Step  { param([string]$Msg) Write-Host "`n==> $Msg" -ForegroundColor Cyan }
function Write-OK    { param([string]$Msg) Write-Host "    OK  $Msg" -ForegroundColor Green }
function Write-Warn  { param([string]$Msg) Write-Host "    !!  $Msg" -ForegroundColor Yellow }
function Write-Rule  { Write-Host ("─" * 54) -ForegroundColor DarkGray }

function Test-IsAdmin {
    ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-DockerInstalled {
    (Test-Path $DockerDesktopExe) -and ($null -ne (Get-Command docker -ErrorAction SilentlyContinue))
}

function Test-DockerRunning {
    try {
        $null = docker info 2>&1
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Test-ImageBuilt {
    try {
        $id = (docker images -q $SandboxImage 2>&1)
        return ($LASTEXITCODE -eq 0) -and ($id -ne "")
    } catch {
        return $false
    }
}

function Find-Dockerfile {
    # 1. Running from inside the packaged app's resources folder
    $candidates = @(
        (Join-Path $PSScriptRoot "backend\sentia_agents\Dockerfile.sandbox"),
        # 2. Running from the source tree  (scripts\setup.ps1 → ..\sentia_agents\)
        (Join-Path $PSScriptRoot "..\sentia_agents\Dockerfile.sandbox")
    )
    foreach ($c in $candidates) {
        $resolved = [IO.Path]::GetFullPath($c)
        if (Test-Path $resolved) { return $resolved }
    }

    # 3. Fallback: look up the NSIS install location from the uninstall registry key
    $uninstallBase = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall"
    $appId = "com.sentia.analytics-agent"
    try {
        $reg = Get-ItemProperty "$uninstallBase\$appId" -ErrorAction SilentlyContinue
        if ($reg -and $reg.InstallLocation) {
            $p = Join-Path $reg.InstallLocation "resources\backend\sentia_agents\Dockerfile.sandbox"
            if (Test-Path $p) { return $p }
        }
    } catch {}

    return $null
}

function Wait-DockerDaemon {
    param([int]$TimeoutSecs = 180)
    Write-Step "Waiting for Docker daemon to be ready..."
    $deadline = (Get-Date).AddSeconds($TimeoutSecs)
    $dots = 0
    while ((Get-Date) -lt $deadline) {
        if (Test-DockerRunning) {
            Write-Host ""
            Write-OK "Docker daemon is ready."
            return $true
        }
        if ($dots % 5 -eq 0) { Write-Host -NoNewline "." }
        $dots++
        Start-Sleep -Seconds 3
    }
    Write-Host ""
    return $false
}

function Invoke-BuildImage {
    $dockerfile = Find-Dockerfile
    if (-not $dockerfile) {
        Write-Warn "Dockerfile.sandbox not found. Run this command manually once Docker is running:"
        Write-Host ""
        Write-Host "    docker build -f <path>\sentia_agents\Dockerfile.sandbox -t $SandboxImage ." -ForegroundColor Gray
        Write-Host ""
        return
    }

    $buildContext = [IO.Path]::GetDirectoryName($dockerfile)  # directory containing the Dockerfile
    Write-Step "Building sandbox Docker image (downloading Python + packages, ~1–3 min)..."
    Write-Host "    Dockerfile : $dockerfile" -ForegroundColor DarkGray

    docker build -f $dockerfile -t $SandboxImage $buildContext
    if ($LASTEXITCODE -ne 0) {
        throw "docker build failed with exit code $LASTEXITCODE. See output above."
    }
    Write-OK "Sandbox image built: $SandboxImage"
}

function Register-ContinuationTask {
    $null = New-Item -Force -Path $Phase2FlagDir -ItemType Directory
    Set-Content -Path $Phase2Flag -Value "1" -Encoding UTF8

    $action    = New-ScheduledTaskAction `
        -Execute "powershell.exe" `
        -Argument "-WindowStyle Normal -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Phase2"
    $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
    $task      = New-ScheduledTask -Action $action -Trigger $trigger -Principal $principal -Description "Completes Analytics Agent Docker setup after restart"
    Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null
    Write-OK "Continuation task registered (runs at next login)."
}

function Remove-ContinuationTask {
    try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue } catch {}
    if (Test-Path $Phase2Flag) { Remove-Item $Phase2Flag -Force }
}

# ── Self-elevation ─────────────────────────────────────────────────────────────

if (-not (Test-IsAdmin)) {
    Write-Host "`n$AppName Setup — requesting administrator rights..." -ForegroundColor Yellow
    $extraArgs = if ($Phase2) { "-Phase2" } else { "" }
    Start-Process powershell -Verb RunAs `
        -ArgumentList "-ExecutionPolicy Bypass -File `"$PSCommandPath`" $extraArgs"
    exit
}

# ──────────────────────────────────────────────────────────────────────────────
# PHASE 2  (post-restart continuation)
# ──────────────────────────────────────────────────────────────────────────────

if ($Phase2 -or (Test-Path $Phase2Flag)) {
    Write-Host ""
    Write-Rule
    Write-Host "  $AppName Setup — continuing after restart" -ForegroundColor Cyan
    Write-Rule

    Remove-ContinuationTask

    # Start Docker Desktop if it is not already running
    if (-not (Test-DockerRunning)) {
        if (Test-Path $DockerDesktopExe) {
            Write-Step "Starting Docker Desktop..."
            Start-Process $DockerDesktopExe
        }
        if (-not (Wait-DockerDaemon -TimeoutSecs 180)) {
            Write-Warn "Docker daemon did not start within 3 minutes."
            Write-Host "    Open Docker Desktop manually, wait for it to show 'Engine running',"
            Write-Host "    then run this script again."
            Read-Host "`nPress Enter to exit"
            exit 1
        }
    } else {
        Write-OK "Docker daemon is already running."
    }

    Invoke-BuildImage

    Write-Host ""
    Write-Rule
    Write-Host "  Setup complete!  Launch Analytics Agent from your desktop shortcut." -ForegroundColor Green
    Write-Rule
    Write-Host ""
    Read-Host "Press Enter to close this window"
    exit 0
}

# ──────────────────────────────────────────────────────────────────────────────
# PHASE 1  (initial run)
# ──────────────────────────────────────────────────────────────────────────────

Write-Host ""
Write-Rule
Write-Host "  $AppName — One-Click Setup" -ForegroundColor Cyan
Write-Host "  Installs Docker Desktop and prepares the analysis sandbox." -ForegroundColor DarkGray
Write-Rule
Write-Host ""

# ── Case: Docker is already running ──────────────────────────────────────────

if (Test-DockerRunning) {
    Write-OK "Docker is already running."
    if (Test-ImageBuilt) {
        Write-OK "Sandbox image '$SandboxImage' already exists."
        Write-Host ""
        Write-Rule
        Write-Host "  Nothing to do — setup is already complete!" -ForegroundColor Green
        Write-Rule
    } else {
        Invoke-BuildImage
        Write-Host ""
        Write-Rule
        Write-Host "  Setup complete!" -ForegroundColor Green
        Write-Rule
    }
    Write-Host ""
    Read-Host "Press Enter to close this window"
    exit 0
}

# ── Case: Docker is installed but not running ─────────────────────────────────

if (Test-DockerInstalled) {
    Write-Step "Docker Desktop is installed but not running. Starting it..."
    Start-Process $DockerDesktopExe
    if (Wait-DockerDaemon -TimeoutSecs 120) {
        if (-not (Test-ImageBuilt)) { Invoke-BuildImage }
        else { Write-OK "Sandbox image already exists." }
        Write-Host ""
        Write-Rule
        Write-Host "  Setup complete!" -ForegroundColor Green
        Write-Rule
        Write-Host ""
        Read-Host "Press Enter to close this window"
        exit 0
    }
    Write-Warn "Docker Desktop did not start in time."
    Write-Host "    Open Docker Desktop, wait for 'Engine running', then run this script again."
    Read-Host "`nPress Enter to exit"
    exit 1
}

# ── Case: Docker is not installed — download and install ─────────────────────

Write-Step "Downloading Docker Desktop (~600 MB)..."
Write-Host "    URL: $DockerInstallerUrl" -ForegroundColor DarkGray
Write-Host "    This may take several minutes depending on your connection speed." -ForegroundColor DarkGray

$ProgressPreference = "SilentlyContinue"
try {
    Invoke-WebRequest -Uri $DockerInstallerUrl -OutFile $DockerInstallerPath -UseBasicParsing
} finally {
    $ProgressPreference = "Continue"
}
Write-OK "Download complete: $DockerInstallerPath"

Write-Step "Installing Docker Desktop silently (this takes a few minutes)..."
Write-Host "    Accepting the Docker Subscription Service Agreement on your behalf." -ForegroundColor DarkGray
Write-Host "    Commercial use may require a paid Docker subscription (see docker.com/pricing)." -ForegroundColor DarkGray

$proc = Start-Process -FilePath $DockerInstallerPath `
    -ArgumentList "install --quiet --accept-license" `
    -Wait -PassThru

Remove-Item $DockerInstallerPath -Force -ErrorAction SilentlyContinue

# Exit codes: 0 = success, 1641 = success + restart pending, 3010 = success + restart pending
if ($proc.ExitCode -notin @(0, 1641, 3010)) {
    throw "Docker Desktop installer exited with code $($proc.ExitCode). Setup failed."
}
Write-OK "Docker Desktop installed."

# ── Schedule Phase 2 and request a restart ────────────────────────────────────

Register-ContinuationTask

Write-Host ""
Write-Rule
Write-Host ""
Write-Host "  A system restart is required to finish Docker setup." -ForegroundColor Yellow
Write-Host "  After restarting, setup will continue automatically at login" -ForegroundColor Yellow
Write-Host "  and build the analysis sandbox — no action needed from you." -ForegroundColor Yellow
Write-Host ""
Write-Rule
Write-Host ""

$answer = Read-Host "Restart now? [Y / N]"
if ($answer -match "^[Yy]") {
    Restart-Computer -Force
} else {
    Write-Host ""
    Write-Host "Please restart your computer when convenient." -ForegroundColor Gray
    Write-Host "Setup will complete automatically after you log back in." -ForegroundColor Gray
    Read-Host "`nPress Enter to close this window"
}

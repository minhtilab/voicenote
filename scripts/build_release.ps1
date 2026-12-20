param(
    [string]$Version = "2.2.0",
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

$cleanVer = ($Version -replace "^[vV]", "").Trim()
if ($cleanVer -notmatch "^\d+\.\d+\.\d+$") {
    throw "Version must match X.Y.Z (got '$Version')"
}
$winVer = "$cleanVer.0"

Write-Host "=== [1/6] Cleaning previous build artifacts ==="
foreach ($dir in @("dist", "build")) {
    if (Test-Path $dir) {
        Remove-Item -Recurse -Force $dir
    }
}
New-Item -ItemType Directory -Path "dist\release" -Force | Out-Null

Write-Host "=== [2/6] Compiling VoiceNote.exe with Nuitka (--standalone + tk-inter) ==="
$srPkgDir = (& $PythonExe -c "import os, speech_recognition as sr; print(os.path.dirname(os.path.abspath(sr.__file__)))").Trim()
$srFlacPath = Join-Path $srPkgDir "flac-win32.exe"
$srVersionPath = Join-Path $srPkgDir "version.txt"
if (-not (Test-Path $srFlacPath)) {
    throw "Missing speech_recognition flac-win32.exe at '$srFlacPath'"
}
if (-not (Test-Path $srVersionPath)) {
    throw "Missing speech_recognition version.txt at '$srVersionPath'"
}

$nuitkaArgs = @(
    "-m", "nuitka",
    "--standalone",
    "--msvc=latest",
    "--assume-yes-for-downloads",
    "--enable-plugin=tk-inter",
    "--windows-console-mode=disable",
    "--windows-icon-from-ico=voicenote.ico",
    "--output-filename=VoiceNote.exe",
    "--output-dir=dist",
    "--company-name=MinhtiLab",
    "--product-name=VoiceNote",
    "--file-version=$winVer",
    "--product-version=$winVer",
    "--file-description=VoiceNote - Ultra-Lightweight Bilingual Voice Sticky Notes",
    "--copyright=Copyright (c) 2026 MinhtiLab (minhtilab.com)",
    "--include-data-dir=assets=assets",
    "--include-data-files=quotes.json=quotes.json",
    "--include-data-files=voicenote.ico=voicenote.ico",
    "--include-data-files=$srVersionPath=speech_recognition/version.txt",
    "--nofollow-import-to=unittest,pytest,test_voicenote",
    "voicenote.py"
)
& $PythonExe @nuitkaArgs
if ($LASTEXITCODE -ne 0) {
    throw "Nuitka compilation failed with exit code $LASTEXITCODE"
}

$distFolderObj = Get-ChildItem -Path (Join-Path $repoRoot "dist") -Directory -Filter "*.dist" | Select-Object -First 1
if (-not $distFolderObj) {
    throw "No *.dist directory found under '$repoRoot\dist'"
}
$distDir = $distFolderObj.FullName
if (-not (Test-Path (Join-Path $distDir "VoiceNote.exe"))) {
    throw "Expected binary not found at '$distDir\VoiceNote.exe'"
}

# Remove dead-weight speech_recognition extras if copied, and guarantee flac-win32.exe is present
foreach ($bloat in @("pocketsphinx-data", "flac-linux-x86", "flac-linux-x86_64", "flac-mac")) {
    $bloatPath = Join-Path $distDir (Join-Path "speech_recognition" $bloat)
    if (Test-Path $bloatPath) {
        Remove-Item -Recurse -Force $bloatPath
    }
}
$targetSrDir = Join-Path $distDir "speech_recognition"
New-Item -ItemType Directory -Path $targetSrDir -Force | Out-Null
$targetFlac = Join-Path $targetSrDir "flac-win32.exe"
if (-not (Test-Path $targetFlac)) {
    Copy-Item -Path $srFlacPath -Destination $targetFlac -Force
}
$targetSrVer = Join-Path $targetSrDir "version.txt"
if (-not (Test-Path $targetSrVer)) {
    Copy-Item -Path $srVersionPath -Destination $targetSrVer -Force
}
Copy-Item -Path (Join-Path $repoRoot "LICENSE") -Destination (Join-Path $distDir "LICENSE.txt") -Force
Copy-Item -Path (Join-Path $repoRoot "README.md") -Destination (Join-Path $distDir "README.md") -Force

Write-Host "=== [3/6] Gate 1: Self-testing compiled standalone VoiceNote.exe ==="
$testTmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("vn_ci_gate_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $testTmpRoot -Force | Out-Null
try {
    $env:VOICENOTE_DATA_DIR = Join-Path $testTmpRoot "standalone_data"
    $standaloneReport = Join-Path $testTmpRoot "standalone_selftest.json"
    $proc1 = Start-Process -FilePath (Join-Path $distDir "VoiceNote.exe") -WorkingDirectory $distDir -ArgumentList @("--self-test", "--self-test-out", "`"$standaloneReport`"") -Wait -PassThru
    if (Test-Path $standaloneReport) {
        Write-Host ("Standalone Self-Test Report: " + (Get-Content $standaloneReport -Raw -Encoding UTF8))
    }
    if ($proc1.ExitCode -ne 0 -or -not (Test-Path $standaloneReport)) {
        $log1 = Join-Path $env:VOICENOTE_DATA_DIR "voicenote.log"
        if (Test-Path $log1) {
            Write-Host "=== Standalone voicenote.log ==="
            Write-Host (Get-Content $log1 -Raw -Encoding UTF8)
        }
        throw "Standalone VoiceNote.exe --self-test failed (exit=$($proc1.ExitCode))"
    }
    $rep1 = Get-Content $standaloneReport -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $rep1.ok -or -not $rep1.compiled -or $rep1.flac_magic -ne "fLaC" -or $rep1.assets_loaded -ne 9) {
        throw "Standalone Self-Test assertions failed!"
    }

    Write-Host "=== [4/6] Packaging Portable ZIP & Inno Setup Installer ==="
    $releaseDir = Join-Path $repoRoot "dist\release"
    $portableStage = Join-Path $repoRoot "dist\portable_stage\VoiceNote"
    New-Item -ItemType Directory -Path $portableStage -Force | Out-Null
    Copy-Item -Path (Join-Path $distDir "*") -Destination $portableStage -Recurse -Force
    Set-Content -Path (Join-Path $portableStage "portable.flag") -Value "portable=1" -Encoding UTF8

    $portableZipName = "VoiceNote_Portable_v${cleanVer}_win64.zip"
    $portableZipPath = Join-Path $releaseDir $portableZipName
    Compress-Archive -Path $portableStage -DestinationPath $portableZipPath -CompressionLevel Optimal -Force

    $isccCandidates = @()
    $cmdIscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
    if ($cmdIscc) { $isccCandidates += $cmdIscc.Source }
    $isccCandidates += @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    $isccExe = $isccCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $isccExe) {
        throw "Inno Setup compiler (ISCC.exe) not found!"
    }
    Write-Host "Using Inno Setup compiler: $isccExe"
    & $isccExe "/DMyAppVersion=$cleanVer" "/DSourceDistDir=$distDir" "/DOutputInstallerDir=$releaseDir" (Join-Path $repoRoot "installer\voicenote.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "ISCC.exe failed with exit code $LASTEXITCODE"
    }

    $setupExeName = "VoiceNote_Setup_v${cleanVer}_win64.exe"
    $setupExePath = Join-Path $releaseDir $setupExeName
    if (-not (Test-Path $setupExePath)) {
        throw "Expected installer not found at '$setupExePath'"
    }

    Write-Host "=== [5/6] Gate 2: Silent install + installed binary --self-test + silent uninstall ==="
    $installTarget = Join-Path $testTmpRoot "installed_target"
    $instProc = Start-Process -FilePath $setupExePath -ArgumentList @(
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/SP-",
        "/NOICONS",
        "/MERGETASKS=!desktopicon,!autostart",
        "/DIR=`"$installTarget`""
    ) -Wait -PassThru
    if ($instProc.ExitCode -ne 0 -or -not (Test-Path (Join-Path $installTarget "VoiceNote.exe"))) {
        throw "Silent installation test failed (exit=$($instProc.ExitCode))"
    }

    $env:VOICENOTE_DATA_DIR = Join-Path $testTmpRoot "installed_data"
    $installedReport = Join-Path $testTmpRoot "installed_selftest.json"
    $proc2 = Start-Process -FilePath (Join-Path $installTarget "VoiceNote.exe") -WorkingDirectory $installTarget -ArgumentList @("--self-test", "--self-test-out", "`"$installedReport`"") -Wait -PassThru
    if (Test-Path $installedReport) {
        Write-Host ("Installed Self-Test Report: " + (Get-Content $installedReport -Raw -Encoding UTF8))
    }
    if ($proc2.ExitCode -ne 0 -or -not (Test-Path $installedReport)) {
        $log2 = Join-Path $env:VOICENOTE_DATA_DIR "voicenote.log"
        if (Test-Path $log2) {
            Write-Host "=== Installed voicenote.log ==="
            Write-Host (Get-Content $log2 -Raw -Encoding UTF8)
        }
        throw "Installed VoiceNote.exe --self-test failed (exit=$($proc2.ExitCode))"
    }
    $rep2 = Get-Content $installedReport -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $rep2.ok -or -not $rep2.compiled -or $rep2.flac_magic -ne "fLaC") {
        throw "Installed Self-Test assertions failed!"
    }

    $uninsExe = Join-Path $installTarget "unins000.exe"
    if (Test-Path $uninsExe) {
        $uninsProc = Start-Process -FilePath $uninsExe -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") -Wait -PassThru
        if ($uninsProc.ExitCode -ne 0) {
            throw "Silent uninstall failed (exit=$($uninsProc.ExitCode))"
        }
        Start-Sleep -Seconds 2
    }

    Write-Host "=== [6/6] Computing SHA-256 checksums, evergreen aliases & build metrics ==="
    $evergreenSetupName = "VoiceNote_Setup_win64.exe"
    $evergreenSetupPath = Join-Path $releaseDir $evergreenSetupName
    Copy-Item -Path $setupExePath -Destination $evergreenSetupPath -Force

    $evergreenZipName = "VoiceNote_Portable_win64.zip"
    $evergreenZipPath = Join-Path $releaseDir $evergreenZipName
    Copy-Item -Path $portableZipPath -Destination $evergreenZipPath -Force

    $setupHash = (Get-FileHash -Path $setupExePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $zipHash = (Get-FileHash -Path $portableZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $shaLines = @(
        "$setupHash  $setupExeName",
        "$setupHash  $evergreenSetupName",
        "$zipHash  $portableZipName",
        "$zipHash  $evergreenZipName"
    )
    $shaFile = Join-Path $releaseDir "SHA256SUMS.txt"
    [System.IO.File]::WriteAllLines($shaFile, $shaLines, (New-Object System.Text.UTF8Encoding($false)))

    $unpackedBytes = (Get-ChildItem -Path $distDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
    $setupBytes = (Get-Item $setupExePath).Length
    $zipBytes = (Get-Item $portableZipPath).Length

    $metrics = [ordered]@{
        version             = $cleanVer
        setup_exe_name      = $setupExeName
        setup_exe_bytes     = $setupBytes
        setup_exe_mb        = [math]::Round($setupBytes / 1MB, 2)
        setup_exe_sha256    = $setupHash
        portable_zip_name   = $portableZipName
        portable_zip_bytes  = $zipBytes
        portable_zip_mb     = [math]::Round($zipBytes / 1MB, 2)
        portable_zip_sha256 = $zipHash
        unpacked_dist_bytes = $unpackedBytes
        unpacked_dist_mb    = [math]::Round($unpackedBytes / 1MB, 2)
    }
    $metricsPath = Join-Path $releaseDir "BUILD_METRICS.json"
    [System.IO.File]::WriteAllText($metricsPath, ($metrics | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))

    $notesTemplate = @'
## VoiceNote v{{VER}} — Ultra-Lightweight Windows Voice Sticky Notes (`~26 MB` RAM)

Native C++ compiled Windows release (**Nuitka** + **Inno Setup 6**) — **no Python installation required**.

### Downloads (Windows 10 / 11 x64)

| Package | Size | Best For | SHA-256 |
| :--- | :--- | :--- | :--- |
| **`{{SETUP_NAME}}`** | **`{{SETUP_MB}} MB`** | **Recommended Windows Installer** (Desktop & Start Menu shortcuts, optional Startup launch, clean Uninstall; notes saved safely in `%LOCALAPPDATA%\VoiceNote`) | `{{SETUP_SHA}}` |
| **`{{ZIP_NAME}}`** | **`{{ZIP_MB}} MB`** | **Zero-Install Portable ZIP** (Unzip anywhere or USB stick; notes stay inside `./data`) | `{{ZIP_SHA}}` |

---

### First-Time Install Note — Windows SmartScreen (EN / VI)

> **English:** Because VoiceNote is a free, open-source indie utility distributed without a $400/year commercial EV Code-Signing Certificate, Windows Defender SmartScreen may display a blue **"Windows protected your PC"** prompt when launching a brand-new `.exe` for the first time.
> Simply click **`More info`** → **`Run anyway`** to install normally. Every release binary is compiled transparently on GitHub Actions directly from public source code — verify integrity anytime with:
> ```powershell
> Get-FileHash .\{{SETUP_NAME}} -Algorithm SHA256
> ```
>
> **Tiếng Việt:** Vì VoiceNote là tiện ích mã nguồn mở miễn phí (không gắn chứng chỉ ký số thương mại đắt tiền hàng năm), lần đầu tải file `.exe` mới tinh về máy lạ Windows có thể hiện bảng xanh **"Windows protected your PC"**.
> Bạn chỉ cần bấm **`More info`** → **`Run anyway`** là cài đặt bình thường 100%. Toàn bộ file cài đặt đều do máy chủ GitHub tự động biên dịch công khai từ mã nguồn mở và kèm mã kiểm chứng `SHA-256` trong `SHA256SUMS.txt`.

---

### What's New in v{{VER}}
- **1-Click "Start with Windows" (`Khởi động cùng Windows`) Toggle:** Toggle automatic Windows startup directly from the System Tray menu or Header right-click menu (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, zero Admin prompt, stale-path self-healing, and clean uninstall).
- **1-Click `VI | EN` Bilingual Switch (`Ctrl+L` or Tray Menu):** Instant live switching between **Vietnamese (`vi-VN`)** and **English (`en-US`)** across the entire UI, calendar dialog, 40 Eastern & Stoic wisdom quotes, and Google Speech Recognition.
- **Smart Bilingual Spoken Reminders:** Natural-language voice date/time extraction in both English (*"tomorrow at 2:30 p.m. call London client"*) and Vietnamese (*"chiều mai 3 giờ gửi báo giá"*).
- **Native Nuitka + Inno Setup Packaging:** Per-user non-admin installation, automatic graceful tray shutdown & note saving during updates, and isolated `%LOCALAPPDATA%\VoiceNote` storage.
'@
    $releaseNotes = $notesTemplate.
        Replace("{{VER}}", $cleanVer).
        Replace("{{SETUP_NAME}}", $setupExeName).
        Replace("{{SETUP_MB}}", [string]$metrics.setup_exe_mb).
        Replace("{{SETUP_SHA}}", $setupHash).
        Replace("{{ZIP_NAME}}", $portableZipName).
        Replace("{{ZIP_MB}}", [string]$metrics.portable_zip_mb).
        Replace("{{ZIP_SHA}}", $zipHash)
    $notesPath = Join-Path $releaseDir "RELEASE_NOTES.md"
    [System.IO.File]::WriteAllText($notesPath, $releaseNotes, (New-Object System.Text.UTF8Encoding($false)))

    Write-Host "=== BUILD METRICS ==="
    Write-Host ($metrics | ConvertTo-Json -Depth 4)
}
finally {
    Remove-Item Env:VOICENOTE_DATA_DIR -ErrorAction SilentlyContinue
    if (Test-Path $testTmpRoot) {
        Remove-Item -Recurse -Force $testTmpRoot -ErrorAction SilentlyContinue
    }
}

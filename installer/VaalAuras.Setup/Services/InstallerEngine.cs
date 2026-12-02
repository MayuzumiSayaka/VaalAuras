using System.Diagnostics;
using System.Formats.Tar;
using System.Globalization;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace VaalAuras.Setup.Services;

public sealed record InstallOptions(
    string InstallDir,
    GpuBackendChoice Backend,
    bool CreateDesktopShortcut,
    bool CreateStartMenuShortcut,
    bool IncludeAudioAlerts,
    bool PreDownloadOcrModels,
    bool PreserveSettings,
    string? LocalRepoOverride = null,
    bool RegisterInWindowsApps = true,
    bool FetchRemoteDeltaUpdate = false);

public sealed record InstallProgress(
    int StageIndex,
    int StageCount,
    string StageTitle,
    string Detail,
    double Percent,
    string? LogLine = null,
    string? CurrentActivity = null,
    string? ActivityKind = null,
    bool IsDownloading = false);

public sealed record InstallResult(
    string InstallDir,
    GpuBackendChoice Backend,
    long InstalledBytes,
    bool DesktopShortcutCreated,
    bool StartMenuShortcutCreated,
    bool WasIncrementalUpdate = false);

/// <summary>
/// Orchestrates installing or incrementally updating VaalAuras:
/// - Deploys stripped native Cython .pyd binaries + VAALPAK1 binary assets (zero .py / .pyc files)
/// - Reuses existing portable Python 3.12 runtime, PyTorch/DirectML stack, EasyOCR models, and
///   unchanged vaalauras.pak during updates so users only download what actually changed.
/// - Streams live per-package & per-model download progress to the WinUI 3 UI.
/// </summary>
public sealed class InstallerEngine
{
    public const string DefaultUpdateApiUrl = "https://vaalauras.com/api/releases/latest";
    public const string UvArchiveUrl = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";
    public const string PythonVersion = "3.12";
    public const string PyTorchCudaIndex = "https://download.pytorch.org/whl/cu128";
    public const string PyTorchCpuIndex = "https://download.pytorch.org/whl/cpu";
    public const string DepsFingerprint = "py312-torch-easyocr-cv-dml-audio-v3";
    public const string ManifestSignatureAlg = "ecdsa-p256-sha256";
    public const string ManifestPublicKeySpkiB64 = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAETQU2OBSWO6bJBfVggg1XwJ4A2wsJBFYarLAr3h7pfNrwWWNwwZLSr3kZIJFicfDB1TkxKveHMtUY5KHklV/GNQ==";

    private static readonly HttpClient Http = CreateHttpClient();

    private static readonly Regex UvGetRequestRegex = new(
        @"Sending fresh GET request for:\s+(https?://\S+)",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex UvDownloadingRegex = new(
        @"^Downloading\s+(.+?)(?:\s+\(([^()]+)\))?\s*$",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex UvResolvedRegex = new(
        @"^Resolved\s+(\d+)\s+package",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex UvPreparedRegex = new(
        @"^Prepared\s+(\d+)\s+package",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex UvInstalledSummaryRegex = new(
        @"^Installed\s+(\d+)\s+package",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private static readonly Regex UvInstalledPkgRegex = new(
        @"^\+\s+([A-Za-z0-9_.-]+)==([^\s]+)",
        RegexOptions.Compiled);

    private static readonly Regex CpythonArtifactRegex = new(
        @"cpython-(\d+\.\d+\.\d+)",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);

    private const string ProbeVenvScript = """
        import importlib.util, json, sys
        want_cuda = sys.argv[1] == "1"
        required_map = json.loads(sys.argv[2])
        py_ok = sys.version_info[:2] == (3, 12)
        torch_ok = False
        if py_ok and importlib.util.find_spec("torch") and importlib.util.find_spec("torchvision"):
            try:
                import torch
                has_cuda_build = getattr(torch.version, "cuda", None) is not None
                torch_ok = has_cuda_build if want_cuda else (not has_cuda_build)
            except Exception:
                torch_ok = False
        missing = []
        for pip_name, mod_name in required_map.items():
            if importlib.util.find_spec(mod_name) is None:
                missing.append(pip_name)
        print("PROBE_JSON|" + json.dumps({"py_ok": py_ok, "torch_ok": torch_ok, "missing": missing}), flush=True)
        """;

    private const string DownloadOcrModelsScript = """
        import os, urllib.request, zipfile
        import easyocr, easyocr.utils, easyocr.easyocr as eo

        def _dl(url, filename, model_dir, verbose=True):
            print(f"DL_ITEM|EasyOCR model: {filename}", flush=True)
            zip_path = os.path.join(model_dir, "temp.zip")
            last = [-1]
            def hook(blocks, bsize, total):
                dl = blocks * bsize
                if total > 0:
                    pct = min(100, int(dl * 100 / total))
                    if pct != last[0] and (pct % 2 == 0 or pct == 100):
                        last[0] = pct
                        print(f"DL_PROG|{filename}|{dl / 1048576:.1f}|{total / 1048576:.1f}|{pct}", flush=True)
                elif dl - last[0] >= 524288:
                    last[0] = dl
                    print(f"DL_PROG|{filename}|{dl / 1048576:.1f}|0|0", flush=True)
            urllib.request.urlretrieve(url, zip_path, reporthook=hook)
            print(f"DL_EXTRACT|{filename}", flush=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extract(filename, model_dir)
            os.remove(zip_path)

        easyocr.utils.download_and_unzip = _dl
        eo.download_and_unzip = _dl
        easyocr.Reader(["en"], gpu=False, verbose=False)
        print("DL_DONE|EasyOCR English models ready.", flush=True)
        """;

    private static HttpClient CreateHttpClient()
    {
        var handler = new SocketsHttpHandler
        {
            AutomaticDecompression = System.Net.DecompressionMethods.All,
            PooledConnectionLifetime = TimeSpan.FromMinutes(5),
        };
        var client = new HttpClient(handler)
        {
            Timeout = TimeSpan.FromMinutes(15),
        };
        client.DefaultRequestHeaders.UserAgent.ParseAdd($"VaalAurasSetup/{WindowsIntegration.AppVersion}");
        return client;
    }

    public async Task<InstallResult> InstallAsync(
        InstallOptions options,
        GpuDetectionResult gpuInfo,
        IProgress<InstallProgress> progress,
        CancellationToken ct)
    {
        const int totalStages = 5;
        string installDir = Path.GetFullPath(options.InstallDir.Trim());
        string appDir = Path.Combine(installDir, "app");
        string appStageTmp = Path.Combine(installDir, ".app-stage-tmp");
        string toolsDir = Path.Combine(installDir, "tools");
        string pythonDir = Path.Combine(installDir, "python");
        string venvDir = Path.Combine(installDir, "venv");
        string uvCacheDir = Path.Combine(installDir, ".uv-cache");
        string uvExe = Path.Combine(toolsDir, "uv.exe");
        string venvPython = Path.Combine(venvDir, "Scripts", "python.exe");
        string venvPythonw = Path.Combine(venvDir, "Scripts", "pythonw.exe");
        string existingPak = Path.Combine(appDir, "vaalauras.pak");

        Directory.CreateDirectory(installDir);
        Directory.CreateDirectory(toolsDir);

        string settingsPath = Path.Combine(appDir, "poe_bars_settings.json");
        string? savedSettingsBackup = null;
        if (options.PreserveSettings && File.Exists(settingsPath))
        {
            savedSettingsBackup = await File.ReadAllTextAsync(settingsPath, ct);
        }
        else if (options.PreserveSettings && File.Exists(Path.Combine(installDir, "poe_bars_settings.json")))
        {
            savedSettingsBackup = await File.ReadAllTextAsync(Path.Combine(installDir, "poe_bars_settings.json"), ct);
        }

        string existingAssetsSha = ReadLocalAssetsSha(installDir, existingPak);
        string? installedVersion = WindowsIntegration.AppVersion;

        try
        {
            // ==================== STAGE 1: Stage native binaries & assets ====================
            string bundledAppTar = Path.Combine(AppContext.BaseDirectory, "Assets", "vaalauras-app.tar");
            string stagedAssetsSha = "";

            progress.Report(new InstallProgress(
                0, totalStages,
                "Preparing VaalAuras binaries",
                "Preparing compiled VaalAuras application package...",
                4,
                "Preparing compiled VaalAuras binaries...",
                "Preparing compiled VaalAuras package",
                "PREPARING",
                IsDownloading: false));

            if (options.FetchRemoteDeltaUpdate)
            {
                (installedVersion, stagedAssetsSha) = await DownloadRemoteDeltaPayloadAsync(
                    appStageTmp, existingAssetsSha, progress, ct);
            }
            else if (File.Exists(bundledAppTar))
            {
                await Task.Run(() => ExtractBundledAppTar(bundledAppTar, appStageTmp, ct), ct);
                (installedVersion, stagedAssetsSha) = ReadStagedManifest(appStageTmp);
                progress.Report(new InstallProgress(
                    0, totalStages,
                    "Preparing VaalAuras binaries",
                    "Staged compiled VaalAuras native binaries.",
                    18,
                    "Staged bundled native VaalAuras binaries & asset archive.",
                    "Compiled binaries ready",
                    "PREPARING",
                    IsDownloading: false));
            }
            else
            {
                (installedVersion, stagedAssetsSha) = await DownloadRemoteDeltaPayloadAsync(
                    appStageTmp, existingAssetsSha, progress, ct);
            }

            bool reuseExistingPak = !string.IsNullOrWhiteSpace(existingAssetsSha)
                && !string.IsNullOrWhiteSpace(stagedAssetsSha)
                && string.Equals(existingAssetsSha, stagedAssetsSha, StringComparison.OrdinalIgnoreCase)
                && File.Exists(existingPak);

            // ==================== STAGE 2: Check or bootstrap portable Python 3.12 ====================
            var corePackageMap = BuildRequiredCorePackages(options);
            var probe = await ProbeExistingVenvAsync(venvPython, options.Backend == GpuBackendChoice.Cuda, corePackageMap, ct);
            bool reusedPython = probe.PyOk;
            bool reusedDeps = probe.PyOk && probe.TorchOk && probe.Missing.Count == 0;

            var uvEnv = new Dictionary<string, string>
            {
                ["UV_PYTHON_INSTALL_DIR"] = pythonDir,
                ["UV_PYTHON_PREFERENCE"] = "only-managed",
                ["UV_CACHE_DIR"] = uvCacheDir,
                ["UV_NO_PROGRESS"] = "1",
            };

            if (reusedPython)
            {
                progress.Report(new InstallProgress(
                    1, totalStages,
                    "Checking portable Python runtime",
                    "Existing Python 3.12 runtime is healthy — skipping download.",
                    40,
                    "Reusing existing isolated Python 3.12 virtual environment (skipped download).",
                    "Reusing existing Python 3.12 runtime",
                    "SKIPPED",
                    IsDownloading: false));
            }
            else
            {
                await EnsureUvAsync(uvExe, toolsDir, progress, ct);

                progress.Report(new InstallProgress(
                    1, totalStages,
                    "Setting up portable Python runtime",
                    $"Downloading isolated Python {PythonVersion}...",
                    28,
                    $"Running: uv python install {PythonVersion}",
                    $"Python {PythonVersion} runtime",
                    "DOWNLOADING",
                    IsDownloading: true));

                await RunCommandAsync(uvExe, $"python install -v {PythonVersion}", installDir, uvEnv, line =>
                {
                    string trimmed = line.Trim();
                    if (TryParsePythonDownload(trimmed, out string pyActivity, out bool isDl, out string? cleanLog))
                    {
                        progress.Report(new InstallProgress(
                            1, totalStages,
                            "Setting up portable Python runtime",
                            isDl ? $"Downloading {pyActivity}..." : pyActivity,
                            isDl ? 32 : 36,
                            cleanLog,
                            pyActivity,
                            isDl ? "DOWNLOADING" : "INSTALLING",
                            isDl));
                    }
                    else if (!trimmed.StartsWith("DEBUG ", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrEmpty(trimmed))
                    {
                        progress.Report(new InstallProgress(
                            1, totalStages,
                            "Setting up portable Python runtime",
                            TrimDetail(trimmed, "Installing Python 3.12..."),
                            35,
                            trimmed,
                            TrimDetail(trimmed, "Python 3.12 runtime"),
                            "INSTALLING",
                            IsDownloading: false));
                    }
                }, ct);

                progress.Report(new InstallProgress(
                    1, totalStages,
                    "Setting up portable Python runtime",
                    "Creating isolated virtual environment...",
                    38,
                    "Creating isolated venv...",
                    "Creating Python 3.12 virtual environment",
                    "PREPARING",
                    IsDownloading: false));

                await RunCommandAsync(uvExe, $"venv \"{venvDir}\" --python {PythonVersion} --clear", installDir, uvEnv, line =>
                    progress.Report(new InstallProgress(
                        1, totalStages,
                        "Setting up portable Python runtime",
                        TrimDetail(line, "Creating virtual environment..."),
                        40,
                        line,
                        "Creating Python 3.12 virtual environment",
                        "PREPARING",
                        IsDownloading: false)), ct);
            }

            // ==================== STAGE 3: Check or install GPU-matched PyTorch & libraries ====================
            string backendName = options.Backend switch
            {
                GpuBackendChoice.Cuda => "NVIDIA CUDA",
                GpuBackendChoice.DirectMl => "DirectML GPU",
                _ => "CPU",
            };
            string torchIndex = options.Backend == GpuBackendChoice.Cuda ? PyTorchCudaIndex : PyTorchCpuIndex;
            string stage3Title = $"Installing OCR & {backendName} engine";

            if (reusedDeps)
            {
                progress.Report(new InstallProgress(
                    2, totalStages,
                    $"Checking OCR & {backendName} engine",
                    $"All {backendName} & OCR packages already installed — skipping download.",
                    75,
                    $"Reusing existing {backendName} PyTorch & OCR packages (skipped download).",
                    $"Reusing existing {backendName} & OCR libraries",
                    "SKIPPED",
                    IsDownloading: false));
            }
            else
            {
                await EnsureUvAsync(uvExe, toolsDir, progress, ct);

                if (probe.PyOk && probe.TorchOk)
                {
                    progress.Report(new InstallProgress(
                        2, totalStages,
                        stage3Title,
                        $"PyTorch ({backendName}) already installed — checking remaining libraries...",
                        60,
                        $"Reusing existing PyTorch ({backendName}) installation.",
                        $"Reusing existing PyTorch ({backendName})",
                        "SKIPPED",
                        IsDownloading: false));
                }
                else
                {
                    progress.Report(new InstallProgress(
                        2, totalStages,
                        stage3Title,
                        options.Backend == GpuBackendChoice.Cuda
                            ? "Resolving PyTorch CUDA + TorchVision (~2.5 GB)..."
                            : "Resolving PyTorch + TorchVision (~160 MB)...",
                        42,
                        $"Installing torch & torchvision from {torchIndex}...",
                        options.Backend == GpuBackendChoice.Cuda ? "PyTorch CUDA + TorchVision" : "PyTorch + TorchVision",
                        "DOWNLOADING",
                        IsDownloading: true));

                    var torchTracker = new UvPackageTracker(42, 60);
                    await RunCommandAsync(
                        uvExe,
                        $"pip install -v --python \"{venvPython}\" --index-url {torchIndex} --reinstall-package torch --reinstall-package torchvision torch torchvision",
                        installDir,
                        uvEnv,
                        line =>
                        {
                            if (torchTracker.TryHandle(line, out var update))
                            {
                                progress.Report(new InstallProgress(
                                    2, totalStages,
                                    stage3Title,
                                    update.Detail,
                                    update.Percent,
                                    update.LogLine,
                                    update.Activity,
                                    update.Kind,
                                    update.IsDownloading));
                            }
                        },
                        ct);
                }

                List<string> packagesToInstall = probe.PyOk && probe.Missing.Count > 0
                    ? probe.Missing
                    : corePackageMap.Keys.ToList();

                if (packagesToInstall.Count > 0)
                {
                    string pkgArgs = string.Join(' ', packagesToInstall);
                    progress.Report(new InstallProgress(
                        2, totalStages,
                        stage3Title,
                        $"Resolving {packagesToInstall.Count} libraries...",
                        61,
                        $"Installing packages: {pkgArgs}",
                        $"Resolving {packagesToInstall.Count} libraries",
                        "DOWNLOADING",
                        IsDownloading: true));

                    var coreTracker = new UvPackageTracker(61, 75);
                    await RunCommandAsync(
                        uvExe,
                        $"pip install -v --python \"{venvPython}\" --extra-index-url {torchIndex} {pkgArgs}",
                        installDir,
                        uvEnv,
                        line =>
                        {
                            if (coreTracker.TryHandle(line, out var update))
                            {
                                progress.Report(new InstallProgress(
                                    2, totalStages,
                                    stage3Title,
                                    update.Detail,
                                    update.Percent,
                                    update.LogLine,
                                    update.Activity,
                                    update.Kind,
                                    update.IsDownloading));
                            }
                        },
                        ct);
                }

                TryDeleteDir(uvCacheDir);
            }

            // ==================== STAGE 4: Check or download EasyOCR English models ====================
            if (options.PreDownloadOcrModels)
            {
                if (AreEasyOcrModelsCached())
                {
                    progress.Report(new InstallProgress(
                        3, totalStages,
                        "Checking OCR models",
                        "EasyOCR English models already cached — skipping 98 MB download.",
                        88,
                        "Reusing cached EasyOCR English weights (craft_mlt_25k.pth, english_g2.pth).",
                        "EasyOCR English models already installed",
                        "SKIPPED",
                        IsDownloading: false));
                }
                else
                {
                    progress.Report(new InstallProgress(
                        3, totalStages,
                        "Downloading OCR models",
                        "Checking EasyOCR English weights (~98 MB)...",
                        76,
                        "Downloading EasyOCR English detector & recognizer weights...",
                        "Checking EasyOCR English models",
                        "DOWNLOADING",
                        IsDownloading: true));

                    int modelIndex = 0;
                    await RunCommandAsync(
                        venvPython,
                        BuildPythonInlineArgs(DownloadOcrModelsScript),
                        installDir,
                        null,
                        line =>
                        {
                            string trimmed = line.Trim();
                            if (trimmed.StartsWith("DL_ITEM|", StringComparison.Ordinal))
                            {
                                modelIndex++;
                                string item = trimmed["DL_ITEM|".Length..];
                                double pct = modelIndex <= 1 ? 77 : 84;
                                progress.Report(new InstallProgress(
                                    3, totalStages,
                                    "Downloading OCR models",
                                    $"Downloading {item}...",
                                    pct,
                                    $"Downloading {item}...",
                                    item,
                                    "DOWNLOADING",
                                    IsDownloading: true));
                            }
                            else if (trimmed.StartsWith("DL_PROG|", StringComparison.Ordinal))
                            {
                                string[] parts = trimmed.Split('|');
                                if (parts.Length >= 5)
                                {
                                    string file = parts[1];
                                    string dlMb = parts[2];
                                    string totMb = parts[3];
                                    int.TryParse(parts[4], NumberStyles.Integer, CultureInfo.InvariantCulture, out int filePct);
                                    string activity = totMb != "0"
                                        ? $"{file} ({dlMb} / {totMb} MB · {filePct}%)"
                                        : $"{file} ({dlMb} MB)";
                                    double basePct = modelIndex <= 1 ? 77 : 84;
                                    double span = modelIndex <= 1 ? 6.5 : 3.5;
                                    double overallPct = basePct + (Math.Clamp(filePct, 0, 100) / 100.0) * span;
                                    progress.Report(new InstallProgress(
                                        3, totalStages,
                                        "Downloading OCR models",
                                        $"Downloading EasyOCR model {file}...",
                                        overallPct,
                                        null,
                                        activity,
                                        "DOWNLOADING",
                                        IsDownloading: true));
                                }
                            }
                            else if (trimmed.StartsWith("DL_EXTRACT|", StringComparison.Ordinal))
                            {
                                string file = trimmed["DL_EXTRACT|".Length..];
                                progress.Report(new InstallProgress(
                                    3, totalStages,
                                    "Downloading OCR models",
                                    $"Extracting {file}...",
                                    modelIndex <= 1 ? 83.5 : 87.5,
                                    $"Extracting {file}...",
                                    $"Extracting {file}",
                                    "EXTRACTING",
                                    IsDownloading: false));
                            }
                            else if (trimmed.StartsWith("DL_DONE|", StringComparison.Ordinal))
                            {
                                string msg = trimmed["DL_DONE|".Length..];
                                progress.Report(new InstallProgress(
                                    3, totalStages,
                                    "Downloading OCR models",
                                    msg,
                                    88,
                                    msg,
                                    "EasyOCR English models ready",
                                    "PREPARING",
                                    IsDownloading: false));
                            }
                            else if (!string.IsNullOrEmpty(trimmed))
                            {
                                progress.Report(new InstallProgress(
                                    3, totalStages,
                                    "Downloading OCR models",
                                    TrimDetail(trimmed, "Preparing OCR models..."),
                                    86,
                                    trimmed));
                            }
                        },
                        ct);
                }
            }
            else
            {
                progress.Report(new InstallProgress(
                    3, totalStages,
                    "Checking OCR models",
                    "Skipped (will download on first run).",
                    88,
                    "Skipped OCR pre-download per launch flag.",
                    "OCR model pre-download skipped",
                    "SKIPPED",
                    IsDownloading: false));
            }

            // ==================== STAGE 5: Deploy native binaries, clean legacy files, verify & register ====================
            progress.Report(new InstallProgress(
                4, totalStages,
                "Deploying & finalizing installation",
                reuseExistingPak
                    ? "Deploying updated native binaries (reusing unchanged vaalauras.pak)..."
                    : "Deploying compiled native binaries & asset archive...",
                90,
                reuseExistingPak
                    ? "Deploying native .pyd binaries (reusing existing vaalauras.pak)."
                    : "Deploying native .pyd binaries and vaalauras.pak.",
                "Deploying native VaalAuras binaries",
                "INSTALLING",
                IsDownloading: false));

            string finalAssetsSha = await Task.Run(() =>
                DeployNativeAppDirectory(appStageTmp, appDir, reuseExistingPak, stagedAssetsSha, ct), ct);

            if (savedSettingsBackup is not null)
            {
                await File.WriteAllTextAsync(settingsPath, savedSettingsBackup, ct);
                progress.Report(new InstallProgress(
                    4, totalStages,
                    "Deploying & finalizing installation",
                    "Restored saved settings and layouts.",
                    92,
                    "Preserved existing poe_bars_settings.json.",
                    "Restored poe_bars_settings.json",
                    "PREPARING",
                    IsDownloading: false));
            }
            else if (!File.Exists(settingsPath))
            {
                if (options.Backend == GpuBackendChoice.DirectMl)
                {
                    var seed = new Dictionary<string, object> { ["detection_system"] = "DirectML" };
                    await File.WriteAllTextAsync(settingsPath, JsonSerializer.Serialize(seed, new JsonSerializerOptions { WriteIndented = true }), ct);
                }
            }

            // Verify native .pyd imports + VAALPAK1 assets + ZERO .py/.pyc/.pyz files in appDir.
            progress.Report(new InstallProgress(
                4, totalStages,
                "Deploying & finalizing installation",
                "Verifying native binaries and creating shortcuts...",
                94,
                "Verifying native .pyd modules + VAALPAK1 assets...",
                "Verifying native binaries & dependencies",
                "VERIFYING",
                IsDownloading: false));

            string audioImport = options.IncludeAudioAlerts ? ", pygame" : "";
            string verifyScript =
                $"import pathlib, sys; sys.path.insert(0, sys.argv[1]); " +
                $"import tkinter, cv2, PIL, torch, easyocr, mss, dxcam{audioImport}, vaal_bars, vaal_assets; " +
                $"assert str(getattr(vaal_bars, '__file__', '')).lower().endswith('.pyd'), getattr(vaal_bars, '__file__', ''); " +
                $"assert vaal_assets.has_packed_assets(), 'VAALPAK1 assets did not load'; " +
                $"bad = [str(p) for p in pathlib.Path(sys.argv[1]).rglob('*') if p.is_file() and p.suffix.lower() in ('.py', '.pyc', '.pyo', '.pyz')]; " +
                $"assert not bad, f'Unexpected Python source/bytecode files in app dir: {{bad}}'; " +
                $"print('VERIFY_NATIVE_OK')";

            await RunCommandAsync(
                venvPython,
                BuildPythonInlineArgs(verifyScript, appDir),
                appDir,
                null,
                line => progress.Report(new InstallProgress(
                    4, totalStages,
                    "Deploying & finalizing installation",
                    TrimDetail(line, "Verifying runtime..."),
                    96,
                    line,
                    "Verifying native binaries & dependencies",
                    "VERIFYING",
                    IsDownloading: false)),
                ct);

            foreach (string file in new[] { "LICENSE", "THIRD_PARTY_NOTICES" })
            {
                File.Copy(Path.Combine(AppContext.BaseDirectory, "Assets", file),
                    Path.Combine(installDir, file), overwrite: true);
            }

            string iconDest = Path.Combine(installDir, "vaalauras.ico");
            string bundledIcon = Path.Combine(AppContext.BaseDirectory, "Assets", "vaalauras.ico");
            if (File.Exists(bundledIcon))
            {
                File.Copy(bundledIcon, iconDest, overwrite: true);
            }

            string setupExeSource = Environment.GetEnvironmentVariable("VAALAURAS_SETUP_EXE") ?? Environment.ProcessPath ?? "";
            string installedSetupExe = Path.Combine(installDir, "VaalAurasSetup.exe");
            if (!string.IsNullOrWhiteSpace(setupExeSource)
                && File.Exists(setupExeSource)
                && !string.Equals(Path.GetFullPath(setupExeSource), Path.GetFullPath(installedSetupExe), StringComparison.OrdinalIgnoreCase))
            {
                try
                {
                    File.Copy(setupExeSource, installedSetupExe, overwrite: true);
                }
                catch
                {
                    installedSetupExe = setupExeSource;
                }
            }

            // Create shortcuts without stamping AppUserModelID so Windows Taskbar uses VaalAuras's dynamic theme icon.
            string targetExe = File.Exists(venvPythonw) ? venvPythonw : venvPython;
            string launchArgs = WindowsIntegration.NativeLaunchArgs;

            WindowsIntegration.CreateShortcut(
                Path.Combine(installDir, "VaalAuras.lnk"),
                targetExe,
                launchArgs,
                appDir,
                iconDest,
                "Launch VaalAuras Path of Exile 2 Overlay",
                appUserModelId: null);

            bool startMenuCreated = false;
            if (options.CreateStartMenuShortcut)
            {
                WindowsIntegration.CreateShortcut(
                    WindowsIntegration.StartMenuShortcutPath,
                    targetExe,
                    launchArgs,
                    appDir,
                    iconDest,
                    "VaalAuras Path of Exile 2 Overlay",
                    appUserModelId: null);
                startMenuCreated = true;
            }

            bool desktopCreated = false;
            if (options.CreateDesktopShortcut)
            {
                WindowsIntegration.CreateShortcut(
                    WindowsIntegration.DesktopShortcutPath,
                    targetExe,
                    launchArgs,
                    appDir,
                    iconDest,
                    "VaalAuras Path of Exile 2 Overlay",
                    appUserModelId: null);
                desktopCreated = true;
            }

            long installedBytes = await Task.Run(() => ComputeDirectoryBytes(installDir), ct);

            string stagedDepsFp = ReadStagedDepsFingerprint(appStageTmp);
            string resolvedVersion = installedVersion ?? WindowsIntegration.AppVersion;
            var manifest = new
            {
                version = resolvedVersion,
                installedUtc = DateTimeOffset.UtcNow.ToString("O"),
                backend = options.Backend.ToString(),
                gpu = gpuInfo.PrimaryGpu?.Name ?? "CPU",
                python = PythonVersion,
                nativeCompiled = true,
                depsFingerprint = stagedDepsFp,
                assetsSha256 = finalAssetsSha,
                desktopShortcut = desktopCreated,
                startMenuShortcut = startMenuCreated,
            };
            await File.WriteAllTextAsync(
                Path.Combine(installDir, "install_manifest.json"),
                JsonSerializer.Serialize(manifest, new JsonSerializerOptions { WriteIndented = true }),
                ct);

            if (options.RegisterInWindowsApps)
            {
                WindowsIntegration.RegisterUninstaller(installDir, installedSetupExe, iconDest, installedBytes, resolvedVersion);
            }

            bool wasIncremental = reusedPython && reusedDeps;
            progress.Report(new InstallProgress(
                4, totalStages,
                wasIncremental ? "Update complete" : "Installation complete",
                wasIncremental
                    ? "VaalAuras updated cleanly (reused existing Python & GPU runtime)."
                    : "VaalAuras is ready to launch.",
                100,
                wasIncremental ? "Incremental update completed successfully." : "Installation completed successfully.",
                wasIncremental ? "VaalAuras updated" : "VaalAuras installed and verified",
                "COMPLETE",
                IsDownloading: false));

            return new InstallResult(installDir, options.Backend, installedBytes, desktopCreated, startMenuCreated, wasIncremental);
        }
        finally
        {
            TryDeleteDir(appStageTmp);
        }
    }

    public async Task UninstallAsync(
        string installDir,
        bool keepSettings,
        IProgress<InstallProgress> progress,
        CancellationToken ct,
        bool removeShellEntries = true,
        bool? removeShortcuts = null,
        bool? removeRegistry = null)
    {
        string fullDir = Path.GetFullPath(installDir.Trim());
        string appDir = Path.Combine(fullDir, "app");
        string settingsSrc = Path.Combine(appDir, "poe_bars_settings.json");
        string? savedSettings = null;
        if (keepSettings && File.Exists(settingsSrc))
        {
            savedSettings = await File.ReadAllTextAsync(settingsSrc, ct);
        }

        bool doShortcuts = removeShortcuts ?? removeShellEntries;
        bool doRegistry = removeRegistry ?? removeShellEntries;

        progress.Report(new InstallProgress(
            0, 3, "Removing shortcuts", "Deleting Start Menu and Desktop shortcuts...", 25,
            "Removing shortcuts and Apps & Features entry...",
            "Removing shortcuts & registry entry", "CLEANING", IsDownloading: false));
        if (doShortcuts)
        {
            WindowsIntegration.RemoveShortcuts();
        }
        if (doRegistry)
        {
            WindowsIntegration.UnregisterUninstaller();
        }

        progress.Report(new InstallProgress(
            1, 3, "Removing VaalAuras files", "Cleaning up application and portable Python runtime...", 60,
            $"Cleaning {fullDir}...",
            "Removing isolated runtime & native binaries", "CLEANING", IsDownloading: false));
        await Task.Run(() =>
        {
            foreach (string sub in new[] { "venv", "python", "tools", ".uv-cache", ".app-stage-tmp", ".app-build-tmp", ".update-staging", "app" })
            {
                ct.ThrowIfCancellationRequested();
                TryDeleteDir(Path.Combine(fullDir, sub));
            }
            foreach (string file in new[] { "VaalAuras.lnk", "vaalauras.ico", "install_manifest.json", "LICENSE", "THIRD_PARTY_NOTICES" })
            {
                TryDeleteFile(Path.Combine(fullDir, file));
            }
            if (!keepSettings)
            {
                TryDeleteFile(Path.Combine(fullDir, "poe_bars_settings.json"));
            }
        }, ct);

        if (savedSettings is not null)
        {
            Directory.CreateDirectory(fullDir);
            await File.WriteAllTextAsync(Path.Combine(fullDir, "poe_bars_settings.json"), savedSettings, ct);
            progress.Report(new InstallProgress(
                2, 3, "Uninstall complete", $"Kept your saved settings in {fullDir}.", 100,
                "Preserved poe_bars_settings.json.",
                "Saved settings preserved", "COMPLETE", IsDownloading: false));
        }
        else
        {
            string installedSetup = Path.Combine(fullDir, "VaalAurasSetup.exe");
            TryDeleteFile(installedSetup);
            if (Directory.Exists(fullDir))
            {
                // Never recursively delete fullDir in case the user picked a shared folder.
                if (File.Exists(installedSetup))
                {
                    WindowsIntegration.ScheduleDelayedFolderDelete(fullDir);
                }
                else
                {
                    for (int attempt = 0; attempt < 5 && Directory.Exists(fullDir); attempt++)
                    {
                        try
                        {
                            Directory.Delete(fullDir, recursive: false);
                            break;
                        }
                        catch
                        {
                            // Leave non-empty folder intact so unrelated user files are never deleted.
                            if (attempt < 4) Thread.Sleep(150);
                        }
                    }
                }
            }
            progress.Report(new InstallProgress(
                2, 3, "Uninstall complete", "VaalAuras has been completely removed.", 100,
                "Uninstall finished.",
                "VaalAuras removed", "COMPLETE", IsDownloading: false));
        }
    }

    private static Dictionary<string, string> BuildRequiredCorePackages(InstallOptions options)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["easyocr"] = "easyocr",
            ["opencv-python-headless"] = "cv2",
            ["pillow"] = "PIL",
            ["numpy"] = "numpy",
            ["scipy"] = "scipy",
            ["scikit-image"] = "skimage",
            ["mss"] = "mss",
            ["dxcam"] = "dxcam",
        };
        if (options.Backend is GpuBackendChoice.Cuda or GpuBackendChoice.DirectMl)
        {
            map["onnx"] = "onnx";
            map["onnxruntime-directml"] = "onnxruntime";
        }
        if (options.IncludeAudioAlerts)
        {
            map["pygame-ce"] = "pygame";
        }
        return map;
    }

    private sealed record VenvProbeResult(bool PyOk, bool TorchOk, List<string> Missing);

    private static async Task<VenvProbeResult> ProbeExistingVenvAsync(
        string venvPython,
        bool wantCuda,
        Dictionary<string, string> requiredCoreMap,
        CancellationToken ct)
    {
        if (!File.Exists(venvPython))
        {
            return new VenvProbeResult(false, false, requiredCoreMap.Keys.ToList());
        }

        VenvProbeResult? parsed = null;
        try
        {
            string reqJson = JsonSerializer.Serialize(requiredCoreMap);
            await RunCommandAsync(
                venvPython,
                BuildPythonInlineArgs(ProbeVenvScript, wantCuda ? "1" : "0", reqJson),
                Path.GetDirectoryName(venvPython)!,
                null,
                line =>
                {
                    if (!line.StartsWith("PROBE_JSON|", StringComparison.Ordinal)) return;
                    using var doc = JsonDocument.Parse(line["PROBE_JSON|".Length..]);
                    bool pyOk = doc.RootElement.TryGetProperty("py_ok", out var p) && p.GetBoolean();
                    bool torchOk = doc.RootElement.TryGetProperty("torch_ok", out var t) && t.GetBoolean();
                    var missing = new List<string>();
                    if (doc.RootElement.TryGetProperty("missing", out var m) && m.ValueKind == JsonValueKind.Array)
                    {
                        foreach (var el in m.EnumerateArray())
                        {
                            string? s = el.GetString();
                            if (!string.IsNullOrWhiteSpace(s)) missing.Add(s);
                        }
                    }
                    parsed = new VenvProbeResult(pyOk, torchOk, missing);
                },
                ct);
        }
        catch
        {
            return new VenvProbeResult(false, false, requiredCoreMap.Keys.ToList());
        }
        return parsed ?? new VenvProbeResult(false, false, requiredCoreMap.Keys.ToList());
    }

    private static bool AreEasyOcrModelsCached()
    {
        try
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (string.IsNullOrWhiteSpace(home)) return false;
            string modelDir = Path.Combine(home, ".EasyOCR", "model");
            string det = Path.Combine(modelDir, "craft_mlt_25k.pth");
            string rec = Path.Combine(modelDir, "english_g2.pth");
            return File.Exists(det) && new FileInfo(det).Length > 1_000_000
                && File.Exists(rec) && new FileInfo(rec).Length > 1_000_000;
        }
        catch
        {
            return false;
        }
    }

    private static async Task EnsureUvAsync(
        string uvExe,
        string toolsDir,
        IProgress<InstallProgress> progress,
        CancellationToken ct)
    {
        if (File.Exists(uvExe))
        {
            return;
        }
        string uvZip = Path.Combine(toolsDir, "uv.tmp.zip");
        try
        {
            await DownloadFileAsync(UvArchiveUrl, uvZip, (dl, total) =>
            {
                double frac = total > 0 ? Math.Clamp((double)dl / total, 0, 1) : 0.5;
                string mb = total > 0
                    ? $"{dl / 1_048_576.0:0.1} / {total / 1_048_576.0:0.1} MB"
                    : $"{dl / 1_048_576.0:0.1} MB";
                progress.Report(new InstallProgress(
                    1, 5,
                    "Setting up portable Python runtime",
                    $"Downloading uv runtime manager ({mb})...",
                    20 + frac * 6,
                    CurrentActivity: $"uv runtime manager ({mb})",
                    ActivityKind: "DOWNLOADING",
                    IsDownloading: true));
            }, ct);

            progress.Report(new InstallProgress(
                1, 5,
                "Setting up portable Python runtime",
                "Extracting uv.exe...",
                27,
                "Extracted uv.exe.",
                "Extracting uv.exe",
                "EXTRACTING",
                IsDownloading: false));
            await Task.Run(() => ExtractUvBinary(uvZip, uvExe), ct);
        }
        finally
        {
            TryDeleteFile(uvZip);
        }
    }

    private static async Task<(string Version, string AssetsSha)> DownloadRemoteDeltaPayloadAsync(
        string stageDir,
        string existingAssetsSha,
        IProgress<InstallProgress> progress,
        CancellationToken ct)
    {
        string? apiUrl = Environment.GetEnvironmentVariable("VAALAURAS_UPDATE_URL");
        if (string.IsNullOrWhiteSpace(apiUrl)) apiUrl = DefaultUpdateApiUrl;

        progress.Report(new InstallProgress(
            0, 5,
            "Checking latest release",
            "Contacting VaalAuras release server...",
            4,
            $"Querying latest release from {apiUrl}...",
            "Checking latest release",
            "DOWNLOADING",
            IsDownloading: true));

        using var relResp = await Http.GetAsync(apiUrl, ct);
        relResp.EnsureSuccessStatusCode();
        using var relDoc = JsonDocument.Parse(await relResp.Content.ReadAsStringAsync(ct));
        var root = relDoc.RootElement;
        string version = root.TryGetProperty("version", out var vp) && !string.IsNullOrWhiteSpace(vp.GetString())
            ? vp.GetString()!.Trim()
            : (root.TryGetProperty("tag_name", out var tp) && !string.IsNullOrWhiteSpace(tp.GetString())
                ? tp.GetString()!.Trim().TrimStart('v', 'V')
                : WindowsIntegration.AppVersion);

        string? codeUrl = null;
        string? pakUrl = null;
        string? manifestUrl = null;
        if (root.TryGetProperty("assets", out var assetsEl) && assetsEl.ValueKind == JsonValueKind.Array)
        {
            foreach (var a in assetsEl.EnumerateArray())
            {
                string name = a.TryGetProperty("name", out var np) ? (np.GetString() ?? "") : "";
                string dl = a.TryGetProperty("downloadUrl", out var up)
                    ? (up.GetString() ?? "")
                    : (a.TryGetProperty("browser_download_url", out var bp) ? (bp.GetString() ?? "") : "");
                if (!IsSafeDownloadUrl(dl)) continue;
                if (name.Equals("vaalauras-code-win-x64.tar.gz", StringComparison.OrdinalIgnoreCase)) codeUrl = dl;
                else if (name.Equals("vaalauras-assets.pak", StringComparison.OrdinalIgnoreCase)) pakUrl = dl;
                else if (name.Equals("vaalauras-update-manifest.json", StringComparison.OrdinalIgnoreCase)) manifestUrl = dl;
            }
        }
        if (string.IsNullOrWhiteSpace(codeUrl))
        {
            throw new InvalidOperationException("Latest release does not contain vaalauras-code-win-x64.tar.gz.");
        }

        TryDeleteDir(stageDir);
        Directory.CreateDirectory(stageDir);

        if (string.IsNullOrWhiteSpace(manifestUrl))
        {
            throw new InvalidDataException("Latest release is missing signed vaalauras-update-manifest.json.");
        }

        string manifestDest = Path.Combine(stageDir, "vaalauras-update-manifest.json");
        await DownloadFileAsync(manifestUrl, manifestDest, (_, _) => { }, ct);
        using var mDoc = JsonDocument.Parse(await File.ReadAllTextAsync(manifestDest, ct));
        VerifySignedManifest(mDoc.RootElement, version);

        string expectedCodeSha = mDoc.RootElement.TryGetProperty("code_win_x64", out var cm) && cm.TryGetProperty("sha256", out var cs)
            ? (cs.GetString() ?? "").Trim().ToLowerInvariant()
            : "";
        string expectedPakSha = mDoc.RootElement.TryGetProperty("assets_pak", out var pm) && pm.TryGetProperty("sha256", out var ps)
            ? (ps.GetString() ?? "").Trim().ToLowerInvariant()
            : "";

        if (!IsValidSha256Hex(expectedCodeSha))
        {
            throw new InvalidDataException("Signed update manifest is missing a valid SHA-256 for vaalauras-code-win-x64.tar.gz.");
        }
        if (!string.IsNullOrWhiteSpace(pakUrl) && !IsValidSha256Hex(expectedPakSha))
        {
            throw new InvalidDataException("Signed update manifest is missing a valid SHA-256 for vaalauras-assets.pak.");
        }

        string codeTarGz = Path.Combine(stageDir, "vaalauras-code-win-x64.tar.gz");
        await DownloadFileAsync(codeUrl, codeTarGz, (dl, total) =>
        {
            double frac = total > 0 ? Math.Clamp((double)dl / total, 0, 1) : 0.5;
            string mb = total > 0 ? $"{dl / 1_048_576.0:0.1} / {total / 1_048_576.0:0.1} MB" : $"{dl / 1_048_576.0:0.1} MB";
            progress.Report(new InstallProgress(
                0, 5,
                $"Downloading VaalAuras v{version}",
                $"Downloading compiled binaries ({mb})...",
                6 + frac * 6,
                CurrentActivity: $"vaalauras-code-win-x64.tar.gz ({mb})",
                ActivityKind: "DOWNLOADING",
                IsDownloading: true));
        }, ct);

        VerifyFileSha256Required(codeTarGz, expectedCodeSha);
        await Task.Run(() => ExtractGzipTar(codeTarGz, stageDir, ct), ct);
        TryDeleteFile(codeTarGz);

        bool needPak = !string.IsNullOrWhiteSpace(pakUrl)
            && (string.IsNullOrWhiteSpace(existingAssetsSha)
                || !string.Equals(existingAssetsSha, expectedPakSha, StringComparison.OrdinalIgnoreCase));

        if (needPak)
        {
            string pakDest = Path.Combine(stageDir, "vaalauras.pak");
            await DownloadFileAsync(pakUrl!, pakDest, (dl, total) =>
            {
                double frac = total > 0 ? Math.Clamp((double)dl / total, 0, 1) : 0.5;
                string mb = total > 0 ? $"{dl / 1_048_576.0:0.1} / {total / 1_048_576.0:0.1} MB" : $"{dl / 1_048_576.0:0.1} MB";
                progress.Report(new InstallProgress(
                    0, 5,
                    $"Downloading VaalAuras v{version}",
                    $"Downloading updated asset archive ({mb})...",
                    12 + frac * 6,
                    CurrentActivity: $"vaalauras.pak ({mb})",
                    ActivityKind: "DOWNLOADING",
                    IsDownloading: true));
            }, ct);
            VerifyFileSha256Required(pakDest, expectedPakSha);
        }
        else if (!string.IsNullOrWhiteSpace(existingAssetsSha))
        {
            progress.Report(new InstallProgress(
                0, 5,
                $"Updating VaalAuras v{version}",
                "Asset archive unchanged — skipped downloading vaalauras.pak.",
                18,
                "Asset archive SHA-256 matched existing vaalauras.pak (skipped 32 MB download).",
                "Reusing unchanged vaalauras.pak",
                "SKIPPED",
                IsDownloading: false));
            expectedPakSha = existingAssetsSha;
        }

        return (version, expectedPakSha);
    }

    private static string DeployNativeAppDirectory(
        string stageDir,
        string appDir,
        bool reuseExistingPak,
        string stagedAssetsSha,
        CancellationToken ct)
    {
        Directory.CreateDirectory(appDir);
        string destPak = Path.Combine(appDir, "vaalauras.pak");
        string? tempKeptPak = null;
        if (reuseExistingPak && File.Exists(destPak))
        {
            tempKeptPak = Path.Combine(Path.GetDirectoryName(appDir)!, ".vaalauras.pak.keep");
            File.Move(destPak, tempKeptPak, overwrite: true);
        }

        // Remove all old code/assets/stray folders in appDir while preserving poe_bars_settings.json.
        foreach (string subDir in Directory.EnumerateDirectories(appDir))
        {
            ct.ThrowIfCancellationRequested();
            TryDeleteDir(subDir);
        }
        foreach (string file in Directory.EnumerateFiles(appDir))
        {
            ct.ThrowIfCancellationRequested();
            string name = Path.GetFileName(file);
            if (name.Equals("poe_bars_settings.json", StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }
            TryDeleteFile(file);
        }

        int pydCount = 0;
        foreach (string file in Directory.EnumerateFiles(stageDir, "*.pyd", SearchOption.TopDirectoryOnly))
        {
            ct.ThrowIfCancellationRequested();
            string name = Path.GetFileName(file);
            if (!name.StartsWith("vaal_", StringComparison.OrdinalIgnoreCase)) continue;
            File.Copy(file, Path.Combine(appDir, name), overwrite: true);
            pydCount++;
        }
        if (pydCount == 0)
        {
            throw new InvalidOperationException("No compiled native .pyd VaalAuras binaries found in staged package.");
        }

        if (tempKeptPak is not null && File.Exists(tempKeptPak))
        {
            File.Move(tempKeptPak, destPak, overwrite: true);
        }
        else
        {
            string stagedPak = Path.Combine(stageDir, "vaalauras.pak");
            if (File.Exists(stagedPak))
            {
                File.Copy(stagedPak, destPak, overwrite: true);
            }
        }

        if (!string.IsNullOrWhiteSpace(stagedAssetsSha))
        {
            return stagedAssetsSha;
        }
        return File.Exists(destPak) ? ComputeSha256Hex(destPak) : "";
    }

    private static (string Version, string AssetsSha) ReadStagedManifest(string stageDir)
    {
        string version = WindowsIntegration.AppVersion;
        string assetsSha = "";
        string manifestPath = Path.Combine(stageDir, "vaalauras-update-manifest.json");
        if (File.Exists(manifestPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(manifestPath));
                if (doc.RootElement.TryGetProperty("version", out var v) && !string.IsNullOrWhiteSpace(v.GetString()))
                    version = v.GetString()!;
                if (doc.RootElement.TryGetProperty("assets_pak", out var pak) && pak.TryGetProperty("sha256", out var s))
                    assetsSha = s.GetString() ?? "";
            }
            catch
            {
            }
        }
        if (string.IsNullOrWhiteSpace(assetsSha))
        {
            string pakFile = Path.Combine(stageDir, "vaalauras.pak");
            if (File.Exists(pakFile)) assetsSha = ComputeSha256Hex(pakFile);
        }
        return (version, assetsSha);
    }

    private static string ReadStagedDepsFingerprint(string stageDir)
    {
        string manifestPath = Path.Combine(stageDir, "vaalauras-update-manifest.json");
        if (File.Exists(manifestPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(manifestPath));
                if (doc.RootElement.TryGetProperty("deps_fingerprint", out var dp))
                {
                    string val = (dp.GetString() ?? "").Trim();
                    if (!string.IsNullOrEmpty(val)) return val;
                }
            }
            catch
            {
            }
        }
        return DepsFingerprint;
    }

    private static bool IsSafeDownloadUrl(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw) || !Uri.TryCreate(raw.Trim(), UriKind.Absolute, out var uri))
            return false;
        if (uri.Scheme.Equals(Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
            return true;
        return uri.Scheme.Equals(Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase) && uri.IsLoopback;
    }

    private static string ReadLocalAssetsSha(string installDir, string pakPath)
    {
        if (!File.Exists(pakPath)) return "";
        string manifestPath = Path.Combine(installDir, "install_manifest.json");
        if (File.Exists(manifestPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(manifestPath));
                if (doc.RootElement.TryGetProperty("assetsSha256", out var s))
                {
                    string val = s.GetString() ?? "";
                    if (val.Length == 64) return val;
                }
            }
            catch
            {
            }
        }
        try
        {
            return ComputeSha256Hex(pakPath);
        }
        catch
        {
            return "";
        }
    }

    private static string ComputeSha256Hex(string path)
    {
        using var stream = File.OpenRead(path);
        byte[] hash = SHA256.HashData(stream);
        return Convert.ToHexString(hash).ToLowerInvariant();
    }

    public static bool IsValidSha256Hex(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return false;
        string trimmed = value.Trim();
        if (trimmed.Length != 64) return false;
        foreach (char c in trimmed)
        {
            bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
            if (!hex) return false;
        }
        return true;
    }

    public static byte[] BuildCanonicalManifestPayload(JsonElement root)
    {
        static string FormatEntry(JsonElement parent, string key)
        {
            if (!parent.TryGetProperty(key, out var obj) || obj.ValueKind != JsonValueKind.Object)
                return "";
            string file = obj.TryGetProperty("file", out var fp) && fp.ValueKind == JsonValueKind.String
                ? (fp.GetString() ?? "").Trim()
                : "";
            long size = obj.TryGetProperty("size", out var sp) && sp.ValueKind == JsonValueKind.Number
                ? sp.GetInt64()
                : 0;
            string sha = obj.TryGetProperty("sha256", out var hp) && hp.ValueKind == JsonValueKind.String
                ? (hp.GetString() ?? "").Trim().ToLowerInvariant()
                : "";
            return $"{file}|{size.ToString(CultureInfo.InvariantCulture)}|{sha}";
        }

        static string ReadStr(JsonElement parent, string key) =>
            parent.TryGetProperty(key, out var el) && el.ValueKind == JsonValueKind.String
                ? (el.GetString() ?? "").Trim()
                : "";

        string canonical = string.Join(
            "\n",
            "vaalauras-manifest-v1",
            $"version={ReadStr(root, "version")}",
            $"deps_fingerprint={ReadStr(root, "deps_fingerprint")}",
            $"python_abi={ReadStr(root, "python_abi")}",
            $"assets_pak={FormatEntry(root, "assets_pak")}",
            $"code_win_x64={FormatEntry(root, "code_win_x64")}",
            $"code_linux_x64={FormatEntry(root, "code_linux_x64")}") + "\n";
        return Encoding.UTF8.GetBytes(canonical);
    }

    public static void VerifySignedManifest(
        JsonElement manifestRoot,
        string? expectedVersion,
        string? publicKeySpkiB64 = null)
    {
        if (manifestRoot.ValueKind != JsonValueKind.Object)
        {
            throw new InvalidDataException("Update manifest must be a JSON object.");
        }
        string alg = manifestRoot.TryGetProperty("signature_alg", out var algEl) && algEl.ValueKind == JsonValueKind.String
            ? (algEl.GetString() ?? "").Trim()
            : "";
        if (!string.Equals(alg, ManifestSignatureAlg, StringComparison.Ordinal))
        {
            throw new InvalidDataException($"Unsupported or missing manifest signature algorithm: '{alg}'.");
        }
        string sigB64 = manifestRoot.TryGetProperty("signature", out var sigEl) && sigEl.ValueKind == JsonValueKind.String
            ? (sigEl.GetString() ?? "").Trim()
            : "";
        if (string.IsNullOrEmpty(sigB64))
        {
            throw new InvalidDataException("Update manifest is missing its cryptographic signature.");
        }

        byte[] sigBytes;
        try
        {
            sigBytes = Convert.FromBase64String(sigB64);
        }
        catch (FormatException ex)
        {
            throw new InvalidDataException("Update manifest signature is not valid base64.", ex);
        }
        if (sigBytes.Length != 64)
        {
            throw new InvalidDataException("Update manifest signature has an invalid length.");
        }

        byte[] pubDer = Convert.FromBase64String((publicKeySpkiB64 ?? ManifestPublicKeySpkiB64).Trim());
        byte[] payload = BuildCanonicalManifestPayload(manifestRoot);
        using var ecdsa = ECDsa.Create();
        ecdsa.ImportSubjectPublicKeyInfo(pubDer, out _);
        bool valid = ecdsa.VerifyData(
            payload,
            sigBytes,
            HashAlgorithmName.SHA256,
            DSASignatureFormat.IeeeP1363FixedFieldConcatenation);
        if (!valid)
        {
            throw new InvalidDataException("Update manifest cryptographic signature verification failed.");
        }

        if (!string.IsNullOrWhiteSpace(expectedVersion))
        {
            string gotVer = manifestRoot.TryGetProperty("version", out var vEl) && vEl.ValueKind == JsonValueKind.String
                ? (vEl.GetString() ?? "").Trim().TrimStart('v', 'V')
                : "";
            string expVer = expectedVersion.Trim().TrimStart('v', 'V');
            if (string.IsNullOrEmpty(gotVer) || !string.Equals(gotVer, expVer, StringComparison.Ordinal))
            {
                throw new InvalidDataException($"Signed manifest version '{gotVer}' does not match release version '{expVer}'.");
            }
        }
    }

    public static void VerifyFileSha256Required(string path, string? expectedSha)
    {
        if (!IsValidSha256Hex(expectedSha))
        {
            throw new InvalidDataException($"Missing or invalid expected SHA-256 checksum for {Path.GetFileName(path)}.");
        }
        string actual = ComputeSha256Hex(path);
        if (!actual.Equals(expectedSha!.Trim(), StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidDataException($"SHA-256 verification failed for {Path.GetFileName(path)}.");
        }
    }

    private sealed record UvStepUpdate(
        string Detail,
        double Percent,
        string? LogLine,
        string Activity,
        string Kind,
        bool IsDownloading);

    private sealed class UvPackageTracker
    {
        private readonly double _minPercent;
        private readonly double _maxPercent;
        private int _resolvedTotal;
        private int _downloadedCount;
        private int _installedCount;
        private double _currentPercent;

        public UvPackageTracker(double minPercent, double maxPercent)
        {
            _minPercent = minPercent;
            _maxPercent = maxPercent;
            _currentPercent = minPercent;
        }

        private double AdvancePercent(double fraction)
        {
            double target = _minPercent + Math.Clamp(fraction, 0.0, 1.0) * (_maxPercent - _minPercent);
            if (target > _currentPercent)
            {
                _currentPercent = target;
            }
            return _currentPercent;
        }

        public bool TryHandle(string rawLine, out UvStepUpdate update)
        {
            string line = rawLine.Trim();
            update = default!;
            if (string.IsNullOrEmpty(line))
            {
                return false;
            }

            var getMatch = UvGetRequestRegex.Match(line);
            if (getMatch.Success)
            {
                string url = getMatch.Groups[1].Value;
                if (TryFormatPackageFromUrl(url, out string pkgLabel))
                {
                    _downloadedCount++;
                    double frac = _resolvedTotal > 0
                        ? 0.08 + 0.62 * Math.Min(1.0, (double)_downloadedCount / _resolvedTotal)
                        : 0.25;
                    update = new UvStepUpdate(
                        $"Downloading {pkgLabel}...",
                        AdvancePercent(frac),
                        $"Downloading {pkgLabel}...",
                        pkgLabel,
                        "DOWNLOADING",
                        IsDownloading: true);
                    return true;
                }
                return false;
            }

            var dlMatch = UvDownloadingRegex.Match(line);
            if (dlMatch.Success)
            {
                string name = dlMatch.Groups[1].Value.Trim();
                string size = dlMatch.Groups[2].Success ? dlMatch.Groups[2].Value.Trim() : "";
                string label = string.IsNullOrEmpty(size) ? name : $"{name} ({size})";
                update = new UvStepUpdate(
                    $"Downloading {label}...",
                    AdvancePercent(Math.Min(0.74, (_currentPercent - _minPercent) / Math.Max(0.1, _maxPercent - _minPercent) + 0.04)),
                    line,
                    label,
                    "DOWNLOADING",
                    IsDownloading: true);
                return true;
            }

            var resMatch = UvResolvedRegex.Match(line);
            if (resMatch.Success && int.TryParse(resMatch.Groups[1].Value, out int resCount))
            {
                _resolvedTotal = Math.Max(1, resCount);
                update = new UvStepUpdate(
                    $"Resolved {resCount} packages, starting downloads...",
                    AdvancePercent(0.10),
                    line,
                    $"Resolved {resCount} packages",
                    "PREPARING",
                    IsDownloading: false);
                return true;
            }

            var prepMatch = UvPreparedRegex.Match(line);
            if (prepMatch.Success)
            {
                update = new UvStepUpdate(
                    $"Unpacking {prepMatch.Groups[1].Value} downloaded packages...",
                    AdvancePercent(0.76),
                    line,
                    $"Unpacking {prepMatch.Groups[1].Value} packages",
                    "INSTALLING",
                    IsDownloading: false);
                return true;
            }

            var plusMatch = UvInstalledPkgRegex.Match(line);
            if (plusMatch.Success)
            {
                _installedCount++;
                string label = $"{plusMatch.Groups[1].Value} {plusMatch.Groups[2].Value}";
                double frac = _resolvedTotal > 0
                    ? 0.78 + 0.20 * Math.Min(1.0, (double)_installedCount / _resolvedTotal)
                    : 0.90;
                update = new UvStepUpdate(
                    $"Installed {label}",
                    AdvancePercent(frac),
                    line,
                    label,
                    "INSTALLING",
                    IsDownloading: false);
                return true;
            }

            var instMatch = UvInstalledSummaryRegex.Match(line);
            if (instMatch.Success)
            {
                update = new UvStepUpdate(
                    line,
                    AdvancePercent(0.98),
                    line,
                    $"Installed {instMatch.Groups[1].Value} packages",
                    "INSTALLING",
                    IsDownloading: false);
                return true;
            }

            if (line.StartsWith("DEBUG ", StringComparison.OrdinalIgnoreCase)
                || line.StartsWith("TRACE ", StringComparison.OrdinalIgnoreCase))
            {
                return false;
            }

            update = new UvStepUpdate(
                TrimDetail(line, "Installing libraries..."),
                _currentPercent,
                line,
                TrimDetail(line, "Installing libraries..."),
                "INSTALLING",
                IsDownloading: false);
            return true;
        }
    }

    private static bool TryParsePythonDownload(string trimmed, out string activity, out bool isDownloading, out string? logLine)
    {
        activity = "";
        isDownloading = false;
        logLine = null;

        var getMatch = UvGetRequestRegex.Match(trimmed);
        if (getMatch.Success)
        {
            string url = getMatch.Groups[1].Value;
            var pyMatch = CpythonArtifactRegex.Match(url);
            if (pyMatch.Success)
            {
                activity = $"Python {pyMatch.Groups[1].Value} runtime";
                isDownloading = true;
                logLine = $"Downloading {activity}...";
                return true;
            }
            return false;
        }

        var dlMatch = UvDownloadingRegex.Match(trimmed);
        if (dlMatch.Success)
        {
            string rawName = dlMatch.Groups[1].Value.Trim();
            string size = dlMatch.Groups[2].Success ? dlMatch.Groups[2].Value.Trim() : "";
            var pyMatch = CpythonArtifactRegex.Match(rawName);
            string friendly = pyMatch.Success ? $"Python {pyMatch.Groups[1].Value} runtime" : rawName;
            activity = string.IsNullOrEmpty(size) ? friendly : $"{friendly} ({size})";
            isDownloading = true;
            logLine = trimmed;
            return true;
        }

        if (trimmed.StartsWith("Installed Python", StringComparison.OrdinalIgnoreCase))
        {
            activity = TrimDetail(trimmed, $"Python {PythonVersion} runtime installed");
            isDownloading = false;
            logLine = trimmed;
            return true;
        }

        return false;
    }

    private static bool TryFormatPackageFromUrl(string url, out string packageLabel)
    {
        packageLabel = "";
        if (!Uri.TryCreate(url, UriKind.Absolute, out Uri? uri))
        {
            return false;
        }
        string fileName = Uri.UnescapeDataString(Path.GetFileName(uri.AbsolutePath));
        if (string.IsNullOrWhiteSpace(fileName)
            || fileName.EndsWith(".metadata", StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }

        string stem;
        if (fileName.EndsWith(".whl", StringComparison.OrdinalIgnoreCase))
            stem = fileName[..^4];
        else if (fileName.EndsWith(".tar.gz", StringComparison.OrdinalIgnoreCase))
            stem = fileName[..^7];
        else if (fileName.EndsWith(".zip", StringComparison.OrdinalIgnoreCase))
            stem = fileName[..^4];
        else
            return false;

        string[] parts = stem.Split('-', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length >= 2)
        {
            packageLabel = $"{parts[0].Replace('_', '-')} {parts[1]}";
            return true;
        }
        packageLabel = stem.Replace('_', '-');
        return true;
    }

    private static string BuildPythonInlineArgs(string script, params string[] scriptArgs)
    {
        string b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(script.Replace("\r\n", "\n")));
        var sb = new StringBuilder();
        sb.Append("-u -c \"import base64; exec(compile(base64.b64decode('");
        sb.Append(b64);
        sb.Append("').decode('utf-8'), '<installer>', 'exec'), {'__name__': '__main__'})\"");
        foreach (string arg in scriptArgs)
        {
            sb.Append(" \"");
            sb.Append(arg.Replace("\"", "\\\""));
            sb.Append('"');
        }
        return sb.ToString();
    }

    private static async Task DownloadFileAsync(string url, string destPath, Action<long, long> onBytes, CancellationToken ct)
    {
        using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, ct);
        response.EnsureSuccessStatusCode();
        long total = response.Content.Headers.ContentLength ?? -1;

        await using var src = await response.Content.ReadAsStreamAsync(ct);
        await using var dst = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None, 81920, useAsync: true);

        byte[] buffer = new byte[81920];
        long downloaded = 0;
        long lastReport = 0;
        int read;
        while ((read = await src.ReadAsync(buffer, ct)) > 0)
        {
            await dst.WriteAsync(buffer.AsMemory(0, read), ct);
            downloaded += read;
            if (downloaded - lastReport >= 262_144 || (total > 0 && downloaded >= total))
            {
                lastReport = downloaded;
                onBytes(downloaded, total);
            }
        }
        onBytes(downloaded, total);
    }

    private static void ExtractBundledAppTar(string tarPath, string targetDir, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        string stagingDir = targetDir + ".extract";
        TryDeleteDir(stagingDir);
        Directory.CreateDirectory(stagingDir);
        TarFile.ExtractToDirectory(tarPath, stagingDir, overwriteFiles: true);
        TryDeleteDir(targetDir);
        Directory.Move(stagingDir, targetDir);
    }

    private static void ExtractGzipTar(string tarGzPath, string targetDir, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        using var fs = File.OpenRead(tarGzPath);
        using var gz = new GZipStream(fs, CompressionMode.Decompress);
        TarFile.ExtractToDirectory(gz, targetDir, overwriteFiles: true);
    }

    private static void ExtractUvBinary(string zipPath, string uvExePath)
    {
        using var archive = ZipFile.OpenRead(zipPath);
        var entry = archive.Entries.FirstOrDefault(e => e.Name.Equals("uv.exe", StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidDataException("uv.exe not found inside downloaded archive.");
        Directory.CreateDirectory(Path.GetDirectoryName(uvExePath)!);
        entry.ExtractToFile(uvExePath, overwrite: true);
    }

    private static async Task RunCommandAsync(
        string fileName,
        string arguments,
        string workingDirectory,
        Dictionary<string, string>? extraEnv,
        Action<string> onLine,
        CancellationToken ct)
    {
        var psi = new ProcessStartInfo
        {
            FileName = fileName,
            Arguments = arguments,
            WorkingDirectory = workingDirectory,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        if (extraEnv is not null)
        {
            foreach (var kv in extraEnv)
            {
                psi.Environment[kv.Key] = kv.Value;
            }
        }

        using var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
        var stderrTail = new Queue<string>();
        var stdoutDone = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var stderrDone = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        proc.OutputDataReceived += (_, e) =>
        {
            if (e.Data is null)
            {
                stdoutDone.TrySetResult(true);
                return;
            }
            if (!string.IsNullOrWhiteSpace(e.Data)) onLine(e.Data);
        };
        proc.ErrorDataReceived += (_, e) =>
        {
            if (e.Data is null)
            {
                stderrDone.TrySetResult(true);
                return;
            }
            if (string.IsNullOrWhiteSpace(e.Data)) return;
            lock (stderrTail)
            {
                stderrTail.Enqueue(e.Data);
                if (stderrTail.Count > 12) stderrTail.Dequeue();
            }
            onLine(e.Data);
        };

        if (!proc.Start())
        {
            throw new InvalidOperationException($"Failed to start process: {fileName}");
        }
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();

        using var reg = ct.Register(() =>
        {
            try
            {
                if (!proc.HasExited) proc.Kill(entireProcessTree: true);
            }
            catch
            {
            }
            stdoutDone.TrySetCanceled(ct);
            stderrDone.TrySetCanceled(ct);
        });

        await proc.WaitForExitAsync(ct);
        await Task.WhenAll(stdoutDone.Task, stderrDone.Task).WaitAsync(TimeSpan.FromSeconds(5), ct);
        if (proc.ExitCode != 0)
        {
            string details;
            lock (stderrTail) details = string.Join(Environment.NewLine, stderrTail);
            throw new InvalidOperationException(
                $"Step failed (exit {proc.ExitCode}): {Path.GetFileName(fileName)} {arguments}\n{details}");
        }
    }

    private static string TrimDetail(string line, string fallback)
    {
        string trimmed = line.Trim();
        if (string.IsNullOrEmpty(trimmed)) return fallback;
        return trimmed.Length > 92 ? trimmed[..89] + "..." : trimmed;
    }

    private static long ComputeDirectoryBytes(string path)
    {
        long total = 0;
        try
        {
            foreach (string file in Directory.EnumerateFiles(path, "*", SearchOption.AllDirectories))
            {
                try { total += new FileInfo(file).Length; } catch { }
            }
        }
        catch
        {
        }
        return total;
    }

    private static void TryDeleteFile(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); } catch { }
    }

    private static void TryDeleteDir(string path)
    {
        for (int attempt = 0; attempt < 5; attempt++)
        {
            if (!Directory.Exists(path)) return;
            try
            {
                Directory.Delete(path, recursive: true);
                return;
            }
            catch
            {
                if (attempt < 4) Thread.Sleep(150);
            }
        }
    }
}

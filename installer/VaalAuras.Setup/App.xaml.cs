using Microsoft.UI.Xaml;
using VaalAuras.Setup.Services;

namespace VaalAuras.Setup;

public sealed record SetupLaunchOptions(
    bool UninstallMode,
    bool QuietMode,
    bool UnattendedInstall,
    bool UpdateMode,
    string? InstallDirOverride,
    GpuBackendChoice? BackendOverride,
    string? LocalRepoOverride,
    string? SmokeTestReportPath,
    bool SkipOcrModels,
    bool NoShortcuts,
    bool NoRegistry,
    bool PurgeSettings = false,
    bool? KeepSettingsOverride = null);

public partial class App : Application
{
    private Window? _window;

    public App()
    {
        InitializeComponent();
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        var launchOptions = ParseArgs(Environment.GetCommandLineArgs().Skip(1).ToArray());
        _window = new MainWindow(launchOptions);
        _window.Activate();
    }

    private static SetupLaunchOptions ParseArgs(string[] args)
    {
        bool uninstall = false;
        bool quiet = false;
        bool unattended = false;
        bool updateMode = false;
        bool skipOcr = false;
        bool noShortcuts = false;
        bool noRegistry = false;
        bool purgeSettings = false;
        bool? keepSettingsOverride = null;
        string? installDir = null;
        string? localRepo = null;
        string? smokeTest = null;
        GpuBackendChoice? backend = null;

        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            if (a.Equals("--uninstall", StringComparison.OrdinalIgnoreCase))
            {
                uninstall = true;
            }
            else if (a.Equals("--quiet", StringComparison.OrdinalIgnoreCase))
            {
                quiet = true;
            }
            else if (a.Equals("--unattended", StringComparison.OrdinalIgnoreCase))
            {
                unattended = true;
            }
            else if (a.Equals("--update", StringComparison.OrdinalIgnoreCase))
            {
                updateMode = true;
                unattended = true;
            }
            else if (a.Equals("--skip-ocr-models", StringComparison.OrdinalIgnoreCase))
            {
                skipOcr = true;
            }
            else if (a.Equals("--no-shortcuts", StringComparison.OrdinalIgnoreCase))
            {
                noShortcuts = true;
            }
            else if (a.Equals("--no-registry", StringComparison.OrdinalIgnoreCase))
            {
                noRegistry = true;
            }
            else if (a.Equals("--purge-settings", StringComparison.OrdinalIgnoreCase))
            {
                purgeSettings = true;
            }
            else if (a.Equals("--keep-settings", StringComparison.OrdinalIgnoreCase))
            {
                keepSettingsOverride = true;
            }
            else if (a.Equals("--install-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
            {
                installDir = args[++i];
            }
            else if (a.StartsWith("--install-dir=", StringComparison.OrdinalIgnoreCase))
            {
                installDir = a["--install-dir=".Length..];
            }
            else if (a.Equals("--local-repo", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
            {
                localRepo = args[++i];
            }
            else if (a.StartsWith("--local-repo=", StringComparison.OrdinalIgnoreCase))
            {
                localRepo = a["--local-repo=".Length..];
            }
            else if (a.Equals("--smoke-test", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
            {
                smokeTest = args[++i];
            }
            else if (a.StartsWith("--smoke-test=", StringComparison.OrdinalIgnoreCase))
            {
                smokeTest = a["--smoke-test=".Length..];
            }
            else if (a.Equals("--backend", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
            {
                backend = ParseBackend(args[++i]);
            }
            else if (a.StartsWith("--backend=", StringComparison.OrdinalIgnoreCase))
            {
                backend = ParseBackend(a["--backend=".Length..]);
            }
        }

        return new SetupLaunchOptions(
            uninstall,
            quiet,
            unattended,
            updateMode,
            installDir,
            backend,
            localRepo,
            smokeTest,
            skipOcr,
            noShortcuts,
            noRegistry,
            purgeSettings,
            keepSettingsOverride);
    }

    private static GpuBackendChoice? ParseBackend(string value) =>
        value.Trim().ToLowerInvariant() switch
        {
            "cuda" => GpuBackendChoice.Cuda,
            "directml" or "dml" => GpuBackendChoice.DirectMl,
            "cpu" => GpuBackendChoice.Cpu,
            _ => null,
        };
}

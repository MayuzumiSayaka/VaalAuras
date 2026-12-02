using System.Diagnostics;
using System.Text;
using System.Text.Json;
using Microsoft.UI;
using Microsoft.UI.Composition.SystemBackdrops;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using VaalAuras.Setup.Services;
using Windows.Graphics;
using WinRT.Interop;

namespace VaalAuras.Setup;

public sealed partial class MainWindow : Window
{
    private enum ActiveScreen
    {
        Setup,
        Installing,
        Uninstalling,
        Complete,
        UninstallComplete,
        Error,
        UninstallPrompt,
    }

    private static readonly string[] InstallStageLabels =
    [
        "Prepare compiled VaalAuras binaries & assets",
        "Check or set up portable Python 3.12 runtime",
        "Check or install OCR & GPU engine",
        "Check or download EasyOCR English models",
        "Deploy native binaries, verify & register shortcuts",
    ];

    private static readonly string[] UninstallStageLabels =
    [
        "Remove shortcuts & Apps entry",
        "Remove VaalAuras app & isolated runtime",
        "Finalize cleanup",
    ];

    private readonly SetupLaunchOptions _launch;
    private readonly InstallerEngine _engine = new();
    private readonly GpuDetectionResult _gpuInfo;
    private readonly ExistingInstallInfo? _existingInstall;
    private readonly StringBuilder _logBuffer = new();
    private readonly List<(FontIcon Icon, ProgressRing Ring, TextBlock Label)> _stageRows = [];

    private GpuBackendChoice _selectedBackend;
    private ActiveScreen _screen = ActiveScreen.Setup;
    private CancellationTokenSource? _cts;
    private string _completedInstallDir = "";
    private EyeAnimator? _eyeAnimator;
    private readonly PointerEventHandler _pointerMovedHandler;
    private readonly PointerEventHandler _pointerExitedHandler;

    public MainWindow(SetupLaunchOptions launch)
    {
        _launch = launch;
        _pointerMovedHandler = OnRootPointerMoved;
        _pointerExitedHandler = OnRootPointerExited;
        InitializeComponent();

        ConfigureWindowChrome();
        LoadBrandAssets();
        WireEyePointerTracking();

        Closed += (_, _) => _eyeAnimator?.Dispose();
        Activated += (_, e) =>
        {
            if (e.WindowActivationState == WindowActivationState.Deactivated)
            {
                _eyeAnimator?.SetPointerGaze(0, 0);
            }
        };

        _gpuInfo = GpuDetector.Detect();
        _selectedBackend = launch.BackendOverride ?? _gpuInfo.RecommendedBackend;
        _existingInstall = WindowsIntegration.DetectExistingInstall(launch.InstallDirOverride);

        PopulateInitialState();

        if (!string.IsNullOrWhiteSpace(launch.SmokeTestReportPath))
        {
            Activated += OnFirstActivateSmokeTest;
        }
        else if (launch.UninstallMode)
        {
            if (launch.QuietMode)
            {
                Activated += OnFirstActivateQuietUninstall;
            }
            else
            {
                ShowUninstallPrompt();
            }
        }
        else if (launch.UnattendedInstall)
        {
            Activated += OnFirstActivateUnattendedInstall;
        }
    }

    private void ConfigureWindowChrome()
    {
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(AppTitleBar);

        try
        {
            if (MicaController.IsSupported())
            {
                SystemBackdrop = new MicaBackdrop { Kind = MicaKind.BaseAlt };
            }
        }
        catch
        {
            // Keep solid obsidian backdrop when Mica/visual effects are unavailable.
        }

        IntPtr hwnd = WindowNative.GetWindowHandle(this);
        WindowId windowId = Win32Interop.GetWindowIdFromWindow(hwnd);
        AppWindow appWindow = AppWindow.GetFromWindowId(windowId);

        int width = 790;
        int height = 640;
        appWindow.Resize(new SizeInt32(width, height));

        if (appWindow.Presenter is OverlappedPresenter presenter)
        {
            presenter.IsResizable = false;
            presenter.IsMaximizable = false;
        }

        var displayArea = DisplayArea.GetFromWindowId(windowId, DisplayAreaFallback.Primary);
        if (displayArea is not null)
        {
            int x = displayArea.WorkArea.X + (displayArea.WorkArea.Width - width) / 2;
            int y = displayArea.WorkArea.Y + (displayArea.WorkArea.Height - height) / 2;
            appWindow.Move(new PointInt32(Math.Max(0, x), Math.Max(0, y)));
        }

        string iconPath = Path.Combine(AppContext.BaseDirectory, "Assets", "vaalauras.ico");
        if (File.Exists(iconPath))
        {
            appWindow.SetIcon(iconPath);
        }

        if (AppWindowTitleBar.IsCustomizationSupported())
        {
            var tb = appWindow.TitleBar;
            tb.ButtonBackgroundColor = Colors.Transparent;
            tb.ButtonInactiveBackgroundColor = Colors.Transparent;
            tb.ButtonForegroundColor = Windows.UI.Color.FromArgb(255, 224, 206, 190);
            tb.ButtonHoverBackgroundColor = Windows.UI.Color.FromArgb(40, 212, 154, 94);
            tb.ButtonHoverForegroundColor = Colors.White;
            tb.ButtonPressedBackgroundColor = Windows.UI.Color.FromArgb(70, 168, 58, 48);
        }
    }

    private void LoadBrandAssets()
    {
        string logoPath = Path.Combine(AppContext.BaseDirectory, "Assets", "vaalauras_logo.png");
        if (File.Exists(logoPath))
        {
            var uri = new Uri(logoPath);
            TitleBarLogo.Source = new BitmapImage(uri);
            HeaderLogo.Source = new BitmapImage(uri);
            _ = InitAnimatedEyeAsync(logoPath);
        }

        string wmPath = Path.Combine(AppContext.BaseDirectory, "Assets", "vaalauras_wordmark.png");
        if (File.Exists(wmPath))
        {
            HeaderWordmark.Source = new BitmapImage(new Uri(wmPath));
        }
    }

    private async Task InitAnimatedEyeAsync(string logoPath)
    {
        try
        {
            var animator = await EyeAnimator.CreateAsync(DispatcherQueue, logoPath);
            if (animator is null) return;
            _eyeAnimator?.Dispose();
            _eyeAnimator = animator;
            HeaderLogo.Source = animator.Bitmap;
            TitleBarLogo.Source = animator.Bitmap;
        }
        catch
        {
            // Keep static logo bitmap if WriteableBitmap initialization fails.
        }
    }

    private void WireEyePointerTracking()
    {
        RootGrid.AddHandler(UIElement.PointerMovedEvent, _pointerMovedHandler, handledEventsToo: true);
        RootGrid.AddHandler(UIElement.PointerExitedEvent, _pointerExitedHandler, handledEventsToo: true);
    }

    private void OnRootPointerMoved(object sender, PointerRoutedEventArgs e)
    {
        if (_eyeAnimator is null || HeaderLogo.ActualWidth < 4 || HeaderLogo.ActualHeight < 4) return;
        try
        {
            var pt = e.GetCurrentPoint(HeaderLogo).Position;
            double eyeX = HeaderLogo.ActualWidth * (EyeAnimator.EyeCenterX / (double)EyeAnimator.BaseSize);
            double eyeY = HeaderLogo.ActualHeight * (EyeAnimator.EyeCenterY / (double)EyeAnimator.BaseSize);
            double dx = pt.X - eyeX;
            double dy = pt.Y - eyeY;
            double size = Math.Max(HeaderLogo.ActualWidth, HeaderLogo.ActualHeight);
            double dist = Math.Max(size, Math.Sqrt(dx * dx + dy * dy));
            _eyeAnimator.SetPointerGaze(9.0 * dx / dist, 9.0 * dy / dist);
        }
        catch
        {
        }
    }

    private void OnRootPointerExited(object sender, PointerRoutedEventArgs e)
    {
        _eyeAnimator?.SetPointerGaze(0, 0);
    }

    private void PopulateInitialState()
    {
        HeaderBadgeText.Text = $"v{WindowsIntegration.AppVersion} · WIN-X64";

        if (_gpuInfo.PrimaryGpu is not null)
        {
            DetectedGpuTitle.Text = $"Detected GPU: {_gpuInfo.PrimaryGpu.DisplaySummary}";
            DetectedGpuBadge.Text = _gpuInfo.RecommendedBackend switch
            {
                GpuBackendChoice.Cuda => "CUDA RECOMMENDED",
                GpuBackendChoice.DirectMl => "DIRECTML RECOMMENDED",
                _ => "CPU FALLBACK",
            };
        }
        else
        {
            DetectedGpuTitle.Text = "No dedicated GPU detected";
            DetectedGpuBadge.Text = "CPU MODE";
        }
        DetectedGpuReason.Text = _gpuInfo.RecommendationReason;

        CudaRecTag.Visibility = _gpuInfo.RecommendedBackend == GpuBackendChoice.Cuda ? Visibility.Visible : Visibility.Collapsed;
        DmlRecTag.Visibility = _gpuInfo.RecommendedBackend == GpuBackendChoice.DirectMl ? Visibility.Visible : Visibility.Collapsed;
        CpuRecTag.Visibility = _gpuInfo.RecommendedBackend == GpuBackendChoice.Cpu ? Visibility.Visible : Visibility.Collapsed;

        string initialDir = _launch.InstallDirOverride
            ?? _existingInstall?.InstallDir
            ?? WindowsIntegration.DefaultInstallDir;
        InstallDirBox.Text = initialDir;

        if (_launch.NoShortcuts)
        {
            DesktopShortcutCheck.IsChecked = false;
            StartMenuShortcutCheck.IsChecked = false;
        }

        if (_existingInstall is not null)
        {
            ExistingInstallBanner.Visibility = Visibility.Visible;
            string verTag = string.IsNullOrWhiteSpace(_existingInstall.InstalledVersion)
                ? ""
                : $" (v{_existingInstall.InstalledVersion})";
            ExistingInstallText.Text = _existingInstall.HasSettings
                ? $"Existing VaalAuras{verTag} detected in {_existingInstall.InstallDir}. Updating preserves your settings and skips re-downloading Python, GPU libraries, and unchanged assets."
                : $"Existing VaalAuras{verTag} detected in {_existingInstall.InstallDir}. Updating reuses your Python & GPU runtime and only updates changed files.";
        }

        UpdateBackendCardStyles();
        ShowSetupView();
    }

    private void UpdateBackendCardStyles()
    {
        StyleBackendCard(BackendCudaCard, _selectedBackend == GpuBackendChoice.Cuda);
        StyleBackendCard(BackendDirectMlCard, _selectedBackend == GpuBackendChoice.DirectMl);
        StyleBackendCard(BackendCpuCard, _selectedBackend == GpuBackendChoice.Cpu);
    }

    private static void StyleBackendCard(Button card, bool selected)
    {
        if (selected)
        {
            card.Background = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 38, 23, 25));
            card.BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 212, 154, 94));
            card.BorderThickness = new Thickness(1.5);
        }
        else
        {
            card.Background = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 22, 17, 20));
            card.BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 68, 46, 40));
            card.BorderThickness = new Thickness(1);
        }
    }

    private void ShowSetupView()
    {
        _screen = ActiveScreen.Setup;
        SetupView.Visibility = Visibility.Visible;
        ProgressView.Visibility = Visibility.Collapsed;
        ResultView.Visibility = Visibility.Collapsed;
        UninstallView.Visibility = Visibility.Collapsed;

        LeftSecondaryButton.Content = "Uninstall...";
        LeftSecondaryButton.Visibility = _existingInstall is not null ? Visibility.Visible : Visibility.Collapsed;
        SecondaryActionButton.Content = "Cancel";
        SecondaryActionButton.Visibility = Visibility.Visible;
        PrimaryActionButton.Content = _existingInstall is not null ? "Update VaalAuras" : "Install VaalAuras";
        PrimaryActionButton.Visibility = Visibility.Visible;
        PrimaryActionButton.IsEnabled = true;
    }

    private void ShowUninstallPrompt()
    {
        _screen = ActiveScreen.UninstallPrompt;
        SetupView.Visibility = Visibility.Collapsed;
        ProgressView.Visibility = Visibility.Collapsed;
        ResultView.Visibility = Visibility.Collapsed;
        UninstallView.Visibility = Visibility.Visible;

        string targetDir = _launch.InstallDirOverride
            ?? _existingInstall?.InstallDir
            ?? WindowsIntegration.DefaultInstallDir;
        UninstallPathText.Text = $"Installation folder: {targetDir}";

        LeftSecondaryButton.Visibility = Visibility.Collapsed;
        SecondaryActionButton.Content = _launch.UninstallMode ? "Cancel" : "Back";
        SecondaryActionButton.Visibility = Visibility.Visible;
        PrimaryActionButton.Content = "Uninstall VaalAuras";
        PrimaryActionButton.Visibility = Visibility.Visible;
        PrimaryActionButton.IsEnabled = true;
    }

    private void ShowProgressView(string[] stageLabels, ActiveScreen screen)
    {
        _screen = screen;
        SetupView.Visibility = Visibility.Collapsed;
        ProgressView.Visibility = Visibility.Visible;
        ResultView.Visibility = Visibility.Collapsed;
        UninstallView.Visibility = Visibility.Collapsed;

        _logBuffer.Clear();
        LogTextBlock.Text = "";
        InstallProgressBar.Value = 0;
        ProgressPercentText.Text = "0%";
        UpdateActivityBanner("PREPARING", "Initializing...", isDownloading: false);

        BuildStageChecklist(stageLabels);

        LeftSecondaryButton.Visibility = Visibility.Collapsed;
        SecondaryActionButton.Content = "Cancel";
        SecondaryActionButton.Visibility = Visibility.Visible;
        SecondaryActionButton.IsEnabled = true;
        PrimaryActionButton.Visibility = Visibility.Collapsed;
    }

    private void BuildStageChecklist(string[] labels)
    {
        StageChecklistPanel.Children.Clear();
        _stageRows.Clear();

        foreach (string label in labels)
        {
            var row = new Grid { ColumnSpacing = 10 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(20) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var icon = new FontIcon
            {
                Glyph = "\uEA3A", // small circle dot
                FontSize = 12,
                Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 130, 114, 108)),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            };
            var ring = new ProgressRing
            {
                Width = 15,
                Height = 15,
                IsActive = false,
                Visibility = Visibility.Collapsed,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            };
            var text = new TextBlock
            {
                Text = label,
                FontSize = 12.5,
                Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 168, 150, 142)),
                VerticalAlignment = VerticalAlignment.Center,
            };

            Grid.SetColumn(icon, 0);
            Grid.SetColumn(ring, 0);
            Grid.SetColumn(text, 1);
            row.Children.Add(icon);
            row.Children.Add(ring);
            row.Children.Add(text);

            StageChecklistPanel.Children.Add(row);
            _stageRows.Add((icon, ring, text));
        }
    }

    private void UpdateStageChecklist(int activeIndex, bool allDone = false)
    {
        var doneColor = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 89, 193, 123));
        var activeColor = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 244, 233, 220));
        var pendingColor = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 130, 114, 108));

        for (int i = 0; i < _stageRows.Count; i++)
        {
            var (icon, ring, label) = _stageRows[i];
            if (allDone || i < activeIndex)
            {
                ring.IsActive = false;
                ring.Visibility = Visibility.Collapsed;
                icon.Visibility = Visibility.Visible;
                icon.Glyph = "\uE73E";
                icon.Foreground = doneColor;
                label.Foreground = activeColor;
            }
            else if (i == activeIndex)
            {
                icon.Visibility = Visibility.Collapsed;
                ring.Visibility = Visibility.Visible;
                ring.IsActive = true;
                label.Foreground = activeColor;
            }
            else
            {
                ring.IsActive = false;
                ring.Visibility = Visibility.Collapsed;
                icon.Visibility = Visibility.Visible;
                icon.Glyph = "\uEA3A";
                icon.Foreground = pendingColor;
                label.Foreground = pendingColor;
            }
        }
    }

    private void UpdateActivityBanner(string? kind, string? text, bool isDownloading)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return;
        }
        CurrentActivityKind.Text = string.IsNullOrWhiteSpace(kind)
            ? (isDownloading ? "DOWNLOADING" : "WORKING")
            : kind.ToUpperInvariant();
        CurrentActivityText.Text = text;
        CurrentActivityIcon.Glyph = isDownloading ? "\uE896" : "\uE90F";
        var accent = isDownloading
            ? Windows.UI.Color.FromArgb(255, 212, 154, 94)
            : Windows.UI.Color.FromArgb(255, 168, 150, 142);
        CurrentActivityIcon.Foreground = new SolidColorBrush(accent);
        CurrentActivityKind.Foreground = new SolidColorBrush(accent);
        CurrentActivityBanner.BorderBrush = new SolidColorBrush(
            isDownloading
                ? Windows.UI.Color.FromArgb(110, 212, 154, 94)
                : Windows.UI.Color.FromArgb(90, 96, 70, 62));
    }

    private void AppendLog(string? line)
    {
        if (string.IsNullOrWhiteSpace(line)) return;
        if (_logBuffer.Length > 24_000)
        {
            _logBuffer.Remove(0, 6_000);
        }
        _logBuffer.AppendLine(line);
        LogTextBlock.Text = _logBuffer.ToString();
        LogScrollViewer.ChangeView(null, LogScrollViewer.ScrollableHeight, null, disableAnimation: true);
    }

    private void ShowResultView(ActiveScreen screen, bool success, string heading, string summary, string details, bool showLaunchCheck)
    {
        _screen = screen;
        SetupView.Visibility = Visibility.Collapsed;
        ProgressView.Visibility = Visibility.Collapsed;
        ResultView.Visibility = Visibility.Visible;
        UninstallView.Visibility = Visibility.Collapsed;

        ResultHeading.Text = heading;
        ResultSummary.Text = summary;
        ResultDetailsText.Text = details;
        ResultDetailsCard.Visibility = string.IsNullOrWhiteSpace(details) ? Visibility.Collapsed : Visibility.Visible;
        LaunchAfterFinishCheck.Visibility = showLaunchCheck ? Visibility.Visible : Visibility.Collapsed;

        if (success)
        {
            ResultIconGlyph.Glyph = "\uE73E";
            ResultIconGlyph.Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 89, 193, 123));
            ResultIconBadge.Background = new SolidColorBrush(Windows.UI.Color.FromArgb(36, 89, 193, 123));
            ResultIconBadge.BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(120, 89, 193, 123));
        }
        else
        {
            ResultIconGlyph.Glyph = "\uE783";
            ResultIconGlyph.Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 229, 100, 92));
            ResultIconBadge.Background = new SolidColorBrush(Windows.UI.Color.FromArgb(40, 229, 100, 92));
            ResultIconBadge.BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(140, 229, 100, 92));
        }

        if (screen == ActiveScreen.Complete)
        {
            LeftSecondaryButton.Content = "Open folder";
            LeftSecondaryButton.Visibility = Visibility.Visible;
            SecondaryActionButton.Visibility = Visibility.Collapsed;
            PrimaryActionButton.Content = "Finish";
            PrimaryActionButton.Visibility = Visibility.Visible;
            PrimaryActionButton.IsEnabled = true;
        }
        else if (screen == ActiveScreen.Error)
        {
            LeftSecondaryButton.Visibility = Visibility.Collapsed;
            SecondaryActionButton.Content = "Back";
            SecondaryActionButton.Visibility = Visibility.Visible;
            PrimaryActionButton.Content = "Close";
            PrimaryActionButton.Visibility = Visibility.Visible;
            PrimaryActionButton.IsEnabled = true;
        }
        else
        {
            LeftSecondaryButton.Visibility = Visibility.Collapsed;
            SecondaryActionButton.Visibility = Visibility.Collapsed;
            PrimaryActionButton.Content = "Close";
            PrimaryActionButton.Visibility = Visibility.Visible;
            PrimaryActionButton.IsEnabled = true;
        }
    }

    private void OnSelectCuda(object sender, RoutedEventArgs e)
    {
        _selectedBackend = GpuBackendChoice.Cuda;
        UpdateBackendCardStyles();
    }

    private void OnSelectDirectMl(object sender, RoutedEventArgs e)
    {
        _selectedBackend = GpuBackendChoice.DirectMl;
        UpdateBackendCardStyles();
    }

    private void OnSelectCpu(object sender, RoutedEventArgs e)
    {
        _selectedBackend = GpuBackendChoice.Cpu;
        UpdateBackendCardStyles();
    }

    private void OnBrowseFolder(object sender, RoutedEventArgs e)
    {
        IntPtr hwnd = WindowNative.GetWindowHandle(this);
        string? picked = WindowsIntegration.PickFolder(hwnd, InstallDirBox.Text);
        if (!string.IsNullOrWhiteSpace(picked))
        {
            string normalized = picked.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string leaf = Path.GetFileName(normalized);
            bool isExistingVaalInstall = File.Exists(Path.Combine(normalized, "install_manifest.json"))
                || Directory.Exists(Path.Combine(normalized, "app"));
            if (!leaf.Equals(WindowsIntegration.AppName, StringComparison.OrdinalIgnoreCase)
                && !isExistingVaalInstall
                && Directory.Exists(normalized)
                && Directory.EnumerateFileSystemEntries(normalized).Any())
            {
                picked = Path.Combine(normalized, WindowsIntegration.AppName);
            }
            InstallDirBox.Text = picked;
        }
    }

    private void OnToggleLog(object sender, RoutedEventArgs e)
    {
        bool show = ToggleLogButton.IsChecked == true;
        LogBoxContainer.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        ToggleLogButton.Content = show ? "Hide installer log" : "Show installer log";
    }

    private void OnLeftSecondaryClick(object sender, RoutedEventArgs e)
    {
        if (_screen == ActiveScreen.Setup)
        {
            ShowUninstallPrompt();
        }
        else if (_screen == ActiveScreen.Complete && Directory.Exists(_completedInstallDir))
        {
            try
            {
                Process.Start(new ProcessStartInfo { FileName = _completedInstallDir, UseShellExecute = true });
            }
            catch
            {
            }
        }
    }

    private void OnSecondaryActionClick(object sender, RoutedEventArgs e)
    {
        switch (_screen)
        {
            case ActiveScreen.Setup:
                Close();
                break;
            case ActiveScreen.UninstallPrompt:
                if (_launch.UninstallMode) Close();
                else ShowSetupView();
                break;
            case ActiveScreen.Installing:
            case ActiveScreen.Uninstalling:
                SecondaryActionButton.IsEnabled = false;
                ProgressStageDetail.Text = "Cancelling...";
                _cts?.Cancel();
                break;
            case ActiveScreen.Error:
                ShowSetupView();
                break;
        }
    }

    private async void OnPrimaryActionClick(object sender, RoutedEventArgs e)
    {
        switch (_screen)
        {
            case ActiveScreen.Setup:
                await RunInstallAsync();
                break;
            case ActiveScreen.UninstallPrompt:
                await RunUninstallAsync();
                break;
            case ActiveScreen.Complete:
                if (LaunchAfterFinishCheck.IsChecked == true && !string.IsNullOrWhiteSpace(_completedInstallDir))
                {
                    try
                    {
                        WindowsIntegration.LaunchInstalledApp(_completedInstallDir);
                    }
                    catch
                    {
                    }
                }
                Close();
                break;
            case ActiveScreen.UninstallComplete:
            case ActiveScreen.Error:
                Close();
                break;
        }
    }

    private async Task RunInstallAsync()
    {
        string installDir = InstallDirBox.Text.Trim();
        if (string.IsNullOrWhiteSpace(installDir))
        {
            installDir = WindowsIntegration.DefaultInstallDir;
            InstallDirBox.Text = installDir;
        }

        var options = new InstallOptions(
            InstallDir: installDir,
            Backend: _selectedBackend,
            CreateDesktopShortcut: DesktopShortcutCheck.IsChecked == true,
            CreateStartMenuShortcut: StartMenuShortcutCheck.IsChecked == true,
            IncludeAudioAlerts: true,
            PreDownloadOcrModels: !_launch.SkipOcrModels,
            PreserveSettings: true,
            LocalRepoOverride: _launch.LocalRepoOverride,
            RegisterInWindowsApps: !_launch.NoRegistry,
            FetchRemoteDeltaUpdate: _launch.UpdateMode);

        ShowProgressView(InstallStageLabels, ActiveScreen.Installing);
        _cts = new CancellationTokenSource();

        var progress = new Progress<InstallProgress>(p =>
        {
            ProgressStageTitle.Text = p.StageTitle;
            ProgressStageDetail.Text = p.Detail;
            InstallProgressBar.Value = Math.Clamp(p.Percent, 0, 100);
            ProgressPercentText.Text = $"{Math.Round(p.Percent):0}%";
            UpdateActivityBanner(p.ActivityKind, p.CurrentActivity ?? p.Detail, p.IsDownloading);
            UpdateStageChecklist(p.StageIndex, allDone: p.Percent >= 100);
            AppendLog(p.LogLine);
        });

        try
        {
            var result = await _engine.InstallAsync(options, _gpuInfo, progress, _cts.Token);
            _completedInstallDir = result.InstallDir;
            double mb = result.InstalledBytes / (1024.0 * 1024.0);
            string backendLabel = result.Backend switch
            {
                GpuBackendChoice.Cuda => "NVIDIA CUDA + DirectML",
                GpuBackendChoice.DirectMl => "DirectML GPU",
                _ => "CPU",
            };
            string summary = $"VaalAuras is installed and ready to track Path of Exile 2.";
            string details =
                $"Install Folder : {result.InstallDir}\n" +
                $"GPU Engine     : {backendLabel}\n" +
                $"Footprint      : {mb:0.0} MB (isolated Python 3.12 runtime)\n" +
                $"Shortcuts      : Start Menu ({(result.StartMenuShortcutCreated ? "Yes" : "No")}), Desktop ({(result.DesktopShortcutCreated ? "Yes" : "No")})";

            ShowResultView(ActiveScreen.Complete, true, "VaalAuras Installed", summary, details, showLaunchCheck: true);

            if (_launch.UnattendedInstall)
            {
                Close();
            }
        }
        catch (OperationCanceledException)
        {
            ShowResultView(ActiveScreen.Error, false, "Installation Cancelled", "The installation was cancelled before completion.", _logBuffer.ToString(), showLaunchCheck: false);
        }
        catch (Exception ex)
        {
            try
            {
                Directory.CreateDirectory(installDir);
                File.WriteAllText(Path.Combine(installDir, "install_error.log"), $"{ex}\n\n{_logBuffer}");
            }
            catch
            {
            }
            ShowResultView(ActiveScreen.Error, false, "Installation Failed", ex.Message, _logBuffer.ToString(), showLaunchCheck: false);
            if (_launch.UnattendedInstall)
            {
                Environment.ExitCode = 1;
                Close();
            }
        }
        finally
        {
            _cts?.Dispose();
            _cts = null;
        }
    }

    private async Task RunUninstallAsync()
    {
        string targetDir = _launch.InstallDirOverride
            ?? _existingInstall?.InstallDir
            ?? WindowsIntegration.DefaultInstallDir;
        bool keepSettings = _launch.PurgeSettings
            ? false
            : (_launch.KeepSettingsOverride ?? (!_launch.QuietMode && KeepSettingsCheck.IsChecked == true));

        ShowProgressView(UninstallStageLabels, ActiveScreen.Uninstalling);
        _cts = new CancellationTokenSource();

        var progress = new Progress<InstallProgress>(p =>
        {
            ProgressStageTitle.Text = p.StageTitle;
            ProgressStageDetail.Text = p.Detail;
            InstallProgressBar.Value = Math.Clamp(p.Percent, 0, 100);
            ProgressPercentText.Text = $"{Math.Round(p.Percent):0}%";
            UpdateActivityBanner(p.ActivityKind, p.CurrentActivity ?? p.Detail, p.IsDownloading);
            UpdateStageChecklist(p.StageIndex, allDone: p.Percent >= 100);
            AppendLog(p.LogLine);
        });

        try
        {
            await _engine.UninstallAsync(
                targetDir,
                keepSettings,
                progress,
                _cts.Token,
                removeShortcuts: !_launch.NoShortcuts,
                removeRegistry: !_launch.NoRegistry);
            ShowResultView(
                ActiveScreen.UninstallComplete,
                true,
                "VaalAuras Uninstalled",
                keepSettings
                    ? $"VaalAuras was removed and your saved settings were preserved in {targetDir}."
                    : "VaalAuras and its isolated runtime have been completely removed.",
                "",
                showLaunchCheck: false);

            if (_launch.QuietMode)
            {
                Close();
            }
        }
        catch (Exception ex)
        {
            ShowResultView(ActiveScreen.Error, false, "Uninstall Failed", ex.Message, _logBuffer.ToString(), showLaunchCheck: false);
            if (_launch.QuietMode)
            {
                Environment.ExitCode = 1;
                Close();
            }
        }
        finally
        {
            _cts?.Dispose();
            _cts = null;
        }
    }

    private async void OnFirstActivateUnattendedInstall(object sender, WindowActivatedEventArgs args)
    {
        Activated -= OnFirstActivateUnattendedInstall;
        await Task.Delay(150);
        await RunInstallAsync();
    }

    private async void OnFirstActivateQuietUninstall(object sender, WindowActivatedEventArgs args)
    {
        Activated -= OnFirstActivateQuietUninstall;
        await Task.Delay(150);
        await RunUninstallAsync();
    }

    private async void OnFirstActivateSmokeTest(object sender, WindowActivatedEventArgs args)
    {
        Activated -= OnFirstActivateSmokeTest;
        await Task.Delay(250);
        try
        {
            // Exercise the live moving eye animation during smoke testing.
            _eyeAnimator?.SetPointerGaze(7.5, 4.5);
            _eyeAnimator?.TriggerBlink();
            var payload = new
            {
                ok = true,
                title = Title,
                version = WindowsIntegration.AppVersion,
                subtitle = HeaderSubtitle.Text,
                winUiLoaded = SetupView.Visibility == Visibility.Visible,
                eyeAnimatorReady = _eyeAnimator is not null,
                eyeGazeX = _eyeAnimator?.CurrentDx ?? 0.0,
                eyeGazeY = _eyeAnimator?.CurrentDy ?? 0.0,
                primaryGpu = _gpuInfo.PrimaryGpu?.Name,
                primaryGpuVramGb = _gpuInfo.PrimaryGpu is not null ? Math.Round(_gpuInfo.PrimaryGpu.VramGb, 2) : 0.0,
                recommendedBackend = _gpuInfo.RecommendedBackend.ToString(),
                selectedBackend = _selectedBackend.ToString(),
                defaultInstallDir = InstallDirBox.Text,
                logoLoaded = HeaderLogo.Source is not null,
                wordmarkLoaded = HeaderWordmark.Source is not null,
                hasActivityBanner = CurrentActivityBanner is not null && CurrentActivityText is not null,
                setupExeEnv = Environment.GetEnvironmentVariable("VAALAURAS_SETUP_EXE") ?? "",
            };
            string outPath = _launch.SmokeTestReportPath!;
            string? dir = Path.GetDirectoryName(outPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            await File.WriteAllTextAsync(outPath, JsonSerializer.Serialize(payload, new JsonSerializerOptions { WriteIndented = true }));
        }
        catch (Exception ex)
        {
            Environment.ExitCode = 1;
            try
            {
                await File.WriteAllTextAsync(_launch.SmokeTestReportPath!, JsonSerializer.Serialize(new { ok = false, error = ex.ToString() }));
            }
            catch
            {
            }
        }
        finally
        {
            Close();
        }
    }
}

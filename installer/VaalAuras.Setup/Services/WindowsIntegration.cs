using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32;

namespace VaalAuras.Setup.Services;

public sealed record ExistingInstallInfo(
    string InstallDir,
    bool HasSettings,
    string? InstalledBackend,
    string? InstalledVersion);

/// <summary>
/// Windows shell integration: COM shortcuts (.lnk with AppUserModelID), native folder picker,
/// Add/Remove Programs registration, and existing-install detection.
/// </summary>
public static class WindowsIntegration
{
    public const string AppName = "VaalAuras";
    public const string AppVersion = "1.0.6-beta.2";
    public const string AppPublisher = "VaalAuras";
    public const string AppUserModelId = "VaalAuras.Poe2Overlay";
    public const string UninstallRegistrySubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\VaalAuras";
    public const string ProjectUrl = "https://vaalauras.com";
    public const string NativeLaunchArgs = "-c \"import vaal_bars; vaal_bars.main()\"";

    public static string DefaultInstallDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), AppName);

    public static string StartMenuFolder =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), AppName);

    public static string StartMenuShortcutPath => Path.Combine(StartMenuFolder, $"{AppName}.lnk");

    public static string DesktopShortcutPath =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), $"{AppName}.lnk");

    public static ExistingInstallInfo? DetectExistingInstall(string? preferredDir = null)
    {
        string? candidate = null;
        string? regVersion = null;
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(UninstallRegistrySubKey);
            if (key is not null)
            {
                candidate = key.GetValue("InstallLocation") as string;
                regVersion = key.GetValue("DisplayVersion") as string;
            }
        }
        catch
        {
        }

        if (string.IsNullOrWhiteSpace(candidate) || !Directory.Exists(candidate))
        {
            candidate = !string.IsNullOrWhiteSpace(preferredDir) ? preferredDir : DefaultInstallDir;
        }

        string nativeEntry = Path.Combine(candidate, "app", "vaal_bars.cp312-win_amd64.pyd");
        string packedAssets = Path.Combine(candidate, "app", "vaalauras.pak");
        string compiledEntry = Path.Combine(candidate, "app", "vaalauras.pyz");
        string legacyEntry = Path.Combine(candidate, "app", "vaal_bars.py");
        if (!File.Exists(nativeEntry) && !File.Exists(packedAssets) && !File.Exists(compiledEntry) && !File.Exists(legacyEntry))
        {
            return null;
        }

        bool hasSettings =
            File.Exists(Path.Combine(candidate, "app", "poe_bars_settings.json"))
            || File.Exists(Path.Combine(candidate, "poe_bars_settings.json"));

        string? backend = null;
        string manifestPath = Path.Combine(candidate, "install_manifest.json");
        if (File.Exists(manifestPath))
        {
            try
            {
                using var doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(manifestPath));
                if (doc.RootElement.TryGetProperty("backend", out var bProp))
                {
                    backend = bProp.GetString();
                }
                if (regVersion is null && doc.RootElement.TryGetProperty("version", out var vProp))
                {
                    regVersion = vProp.GetString();
                }
            }
            catch
            {
            }
        }

        return new ExistingInstallInfo(candidate, hasSettings, backend, regVersion);
    }

    public static void CreateShortcut(
        string shortcutPath,
        string targetPath,
        string arguments,
        string workingDirectory,
        string iconPath,
        string description,
        string? appUserModelId = null)
    {
        string? parent = Path.GetDirectoryName(shortcutPath);
        if (!string.IsNullOrEmpty(parent))
        {
            Directory.CreateDirectory(parent);
        }

        var shellLink = (IShellLinkW)new ShellLinkCoClass();
        try
        {
            shellLink.SetPath(targetPath);
            shellLink.SetArguments(arguments);
            shellLink.SetWorkingDirectory(workingDirectory);
            shellLink.SetDescription(description);
            if (!string.IsNullOrWhiteSpace(iconPath) && File.Exists(iconPath))
            {
                shellLink.SetIconLocation(iconPath, 0);
            }

            if (!string.IsNullOrWhiteSpace(appUserModelId) && shellLink is IPropertyStore propStore)
            {
                var key = new PropertyKey(new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5);
                var prop = PropVariant.FromString(appUserModelId);
                try
                {
                    propStore.SetValue(in key, in prop);
                    propStore.Commit();
                }
                finally
                {
                    prop.Dispose();
                }
            }

            var persistFile = (IPersistFile)shellLink;
            persistFile.Save(shortcutPath, true);
        }
        finally
        {
            Marshal.FinalReleaseComObject(shellLink);
        }
    }

    public static void RegisterUninstaller(
        string installDir,
        string setupExePath,
        string iconPath,
        long installedBytes,
        string? displayVersion = null)
    {
        using var key = Registry.CurrentUser.CreateSubKey(UninstallRegistrySubKey);
        if (key is null) return;

        key.SetValue("DisplayName", AppName, RegistryValueKind.String);
        key.SetValue("DisplayVersion", string.IsNullOrWhiteSpace(displayVersion) ? AppVersion : displayVersion.Trim(), RegistryValueKind.String);
        key.SetValue("Publisher", AppPublisher, RegistryValueKind.String);
        key.SetValue("InstallLocation", installDir, RegistryValueKind.String);
        key.SetValue("DisplayIcon", iconPath, RegistryValueKind.String);
        key.SetValue("UninstallString", $"\"{setupExePath}\" --uninstall --install-dir \"{installDir}\"", RegistryValueKind.String);
        key.SetValue("QuietUninstallString", $"\"{setupExePath}\" --uninstall --quiet --install-dir \"{installDir}\"", RegistryValueKind.String);
        key.SetValue("URLInfoAbout", ProjectUrl, RegistryValueKind.String);
        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        int kb = (int)Math.Clamp(installedBytes / 1024L, 1L, int.MaxValue);
        key.SetValue("EstimatedSize", kb, RegistryValueKind.DWord);
    }

    public static void UnregisterUninstaller()
    {
        try
        {
            Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistrySubKey, throwOnMissingSubKey: false);
        }
        catch
        {
        }
    }

    public static void RemoveShortcuts()
    {
        try
        {
            if (File.Exists(DesktopShortcutPath)) File.Delete(DesktopShortcutPath);
        }
        catch
        {
        }
        try
        {
            if (Directory.Exists(StartMenuFolder)) Directory.Delete(StartMenuFolder, recursive: true);
        }
        catch
        {
        }
    }

    public static void LaunchInstalledApp(string installDir)
    {
        string pythonw = Path.Combine(installDir, "venv", "Scripts", "pythonw.exe");
        string appDir = Path.Combine(installDir, "app");
        string nativeEntry = Path.Combine(appDir, "vaal_bars.cp312-win_amd64.pyd");
        string compiledEntry = Path.Combine(appDir, "vaalauras.pyz");
        string legacyEntry = Path.Combine(appDir, "vaal_bars.py");
        if (!File.Exists(pythonw))
        {
            throw new FileNotFoundError($"Installed launcher not found at {pythonw}");
        }

        string args;
        if (File.Exists(nativeEntry))
        {
            args = NativeLaunchArgs;
        }
        else if (File.Exists(compiledEntry))
        {
            args = $"\"{compiledEntry}\"";
        }
        else if (File.Exists(legacyEntry))
        {
            args = $"\"{legacyEntry}\"";
        }
        else
        {
            throw new FileNotFoundError($"VaalAuras application binaries not found in {appDir}");
        }

        Process.Start(new ProcessStartInfo
        {
            FileName = pythonw,
            Arguments = args,
            WorkingDirectory = appDir,
            UseShellExecute = true,
        });
    }

    public static void ScheduleDelayedFolderDelete(string directoryPath)
    {
        try
        {
            // Pass the path via environment variable to avoid cmd.exe quoting/expansion bugs,
            // and remove only VaalAurasSetup.exe + the directory itself if empty (never /s).
            var psi = new ProcessStartInfo
            {
                FileName = "cmd.exe",
                Arguments = "/d /c ping -n 3 127.0.0.1 >nul & del /f /q \"%VA_DEL_DIR%\\VaalAurasSetup.exe\" >nul 2>&1 & rmdir \"%VA_DEL_DIR%\" >nul 2>&1",
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                UseShellExecute = false,
            };
            psi.Environment["VA_DEL_DIR"] = directoryPath;
            Process.Start(psi);
        }
        catch
        {
        }
    }

    /// <summary>
    /// Opens a native Win32 folder picker dialog bound to the given WinUI 3 window HWND.
    /// </summary>
    public static string? PickFolder(IntPtr ownerHwnd, string? initialDir)
    {
        var dialog = (IFileOpenDialog)new FileOpenDialogCoClass();
        try
        {
            dialog.GetOptions(out uint options);
            dialog.SetOptions(options | FosPickFolders | FosForceFileSystem | FosPathMustExist);
            dialog.SetTitle("Choose VaalAuras installation folder");

            if (!string.IsNullOrWhiteSpace(initialDir) && Directory.Exists(initialDir))
            {
                if (SHCreateItemFromParsingName(initialDir, IntPtr.Zero, typeof(IShellItem).GUID, out IShellItem item) == 0)
                {
                    dialog.SetFolder(item);
                    Marshal.ReleaseComObject(item);
                }
            }

            int hr = dialog.Show(ownerHwnd);
            if (hr != 0)
            {
                return null;
            }

            dialog.GetResult(out IShellItem resultItem);
            try
            {
                resultItem.GetDisplayName(SigdnFileSysPath, out IntPtr pszPath);
                try
                {
                    return Marshal.PtrToStringUni(pszPath);
                }
                finally
                {
                    Marshal.FreeCoTaskMem(pszPath);
                }
            }
            finally
            {
                Marshal.ReleaseComObject(resultItem);
            }
        }
        catch
        {
            return null;
        }
        finally
        {
            Marshal.FinalReleaseComObject(dialog);
        }
    }

    #region COM Interop

    private const uint FosPickFolders = 0x00000020;
    private const uint FosForceFileSystem = 0x00000040;
    private const uint FosPathMustExist = 0x00000800;
    private const uint SigdnFileSysPath = 0x80058000;

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int SHCreateItemFromParsingName(
        string pszPath,
        IntPtr pbc,
        in Guid riid,
        [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(ref PropVariant pvar);

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    private class ShellLinkCoClass { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    private interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile, int cchMaxPath, IntPtr pfd, int fFlags);
        void GetIDList(out IntPtr ppidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName, int cchMaxName);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cchMaxPath);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs, int cchMaxPath);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
        void GetHotkey(out short pwHotkey);
        void SetHotkey(short wHotkey);
        void GetShowCmd(out int piShowCmd);
        void SetShowCmd(int iShowCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath, int cchIconPath, out int piIcon);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath, int iIcon);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel, int dwReserved);
        void Resolve(IntPtr hwnd, int fFlags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("0000010b-0000-0000-C000-000000000046")]
    private interface IPersistFile
    {
        void GetClassID(out Guid pClassID);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, uint dwMode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, [MarshalAs(UnmanagedType.Bool)] bool fRemember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string pszFileName);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string ppszFileName);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private readonly struct PropertyKey
    {
        public readonly Guid FmtId;
        public readonly uint Pid;

        public PropertyKey(Guid fmtId, uint pid)
        {
            FmtId = fmtId;
            Pid = pid;
        }
    }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    private struct PropVariant : IDisposable
    {
        [FieldOffset(0)] private ushort vt;
        [FieldOffset(8)] private IntPtr ptr;

        private const ushort VtLpwstr = 31;

        public static PropVariant FromString(string value) =>
            new() { vt = VtLpwstr, ptr = Marshal.StringToCoTaskMemUni(value) };

        public void Dispose()
        {
            PropVariantClear(ref this);
        }
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    private interface IPropertyStore
    {
        void GetCount(out uint cProps);
        void GetAt(uint iProp, out PropertyKey pkey);
        void GetValue(in PropertyKey key, out PropVariant pv);
        void SetValue(in PropertyKey key, in PropVariant propvar);
        void Commit();
    }

    [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
    private class FileOpenDialogCoClass { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("42f85136-db7e-439c-85f1-e4075d135fc8")]
    private interface IFileOpenDialog
    {
        [PreserveSig] int Show(IntPtr parent);
        void SetFileTypes(uint cFileTypes, IntPtr rgFilterSpec);
        void SetFileTypeIndex(uint iFileType);
        void GetFileTypeIndex(out uint piFileType);
        void Advise(IntPtr pfde, out uint pdwCookie);
        void Unadvise(uint dwCookie);
        void SetOptions(uint fos);
        void GetOptions(out uint pfos);
        void SetDefaultFolder(IShellItem psi);
        void SetFolder(IShellItem psi);
        void GetFolder(out IShellItem ppsi);
        void GetCurrentSelection(out IShellItem ppsi);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string pszText);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
        void GetResult(out IShellItem ppsi);
        void AddPlace(IShellItem psi, int fdap);
        void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string pszDefaultExtension);
        void Close(int hr);
        void SetClientGuid(in Guid guid);
        void ClearClientData();
        void SetFilter(IntPtr pFilter);
        void GetResults(out IntPtr ppenum);
        void GetSelectedItems(out IntPtr ppsai);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
    private interface IShellItem
    {
        void BindToHandler(IntPtr pbc, in Guid bhid, in Guid riid, out IntPtr ppv);
        void GetParent(out IShellItem ppsi);
        void GetDisplayName(uint sigdnName, out IntPtr ppszName);
        void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        void Compare(IShellItem psi, uint hint, out int piOrder);
    }

    private sealed class FileNotFoundError(string message) : FileNotFoundException(message) { }

    #endregion
}

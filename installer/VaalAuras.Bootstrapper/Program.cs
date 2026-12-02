using System.Diagnostics;
using System.Formats.Tar;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace VaalAuras.Bootstrapper;

internal static class Program
{
    private const string PayloadResourceName = "VaalAuras.WinUiPayload.tar.br";

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            var assembly = Assembly.GetExecutingAssembly();
            using Stream? payloadStream = assembly.GetManifestResourceStream(PayloadResourceName);
            if (payloadStream is null)
            {
                ShowError("Embedded WinUI 3 installer payload is missing. Rebuild with build_installer.py.");
                return 1;
            }

            string payloadHash = ComputeShortHash(payloadStream);
            payloadStream.Position = 0;

            string cacheRoot = Path.Combine(Path.GetTempPath(), "VaalAurasSetup", payloadHash);
            string markerPath = Path.Combine(cacheRoot, ".ready");
            string setupExe = Path.Combine(cacheRoot, "VaalAuras.Setup.exe");

            if (!File.Exists(markerPath) || !File.Exists(setupExe))
            {
                ExtractPayloadAtomically(payloadStream, cacheRoot, markerPath);
            }

            var psi = new ProcessStartInfo
            {
                FileName = setupExe,
                WorkingDirectory = cacheRoot,
                UseShellExecute = false,
            };
            foreach (string arg in args)
            {
                psi.ArgumentList.Add(arg);
            }
            string selfExe = Environment.ProcessPath ?? "";
            if (!string.IsNullOrEmpty(selfExe))
            {
                psi.Environment["VAALAURAS_SETUP_EXE"] = selfExe;
            }

            using var proc = Process.Start(psi);
            if (proc is null)
            {
                ShowError("Could not launch VaalAuras Setup.");
                return 1;
            }
            proc.WaitForExit();
            return proc.ExitCode;
        }
        catch (Exception ex)
        {
            ShowError($"VaalAuras Setup failed to start:\n\n{ex.Message}");
            return 1;
        }
    }

    private static string ComputeShortHash(Stream stream)
    {
        byte[] hash = SHA256.HashData(stream);
        return Convert.ToHexString(hash)[..16].ToLowerInvariant();
    }

    private static void ExtractPayloadAtomically(Stream brotliStream, string targetDir, string markerPath)
    {
        string stagingDir = targetDir + ".tmp." + Environment.ProcessId;
        try
        {
            if (Directory.Exists(stagingDir)) Directory.Delete(stagingDir, recursive: true);
            Directory.CreateDirectory(stagingDir);

            using (var brotli = new BrotliStream(brotliStream, CompressionMode.Decompress, leaveOpen: true))
            {
                TarFile.ExtractToDirectory(brotli, stagingDir, overwriteFiles: true);
            }

            File.WriteAllText(Path.Combine(stagingDir, ".ready"), "ok");

            try
            {
                if (Directory.Exists(targetDir)) Directory.Delete(targetDir, recursive: true);
                Directory.Move(stagingDir, targetDir);
            }
            catch
            {
                if (!File.Exists(markerPath))
                {
                    throw;
                }
                try { Directory.Delete(stagingDir, recursive: true); } catch { }
            }
        }
        catch
        {
            try { if (Directory.Exists(stagingDir)) Directory.Delete(stagingDir, recursive: true); } catch { }
            throw;
        }
    }

    private static void ShowError(string message)
    {
        bool headless = Environment.GetCommandLineArgs().Any(a =>
            a.Equals("--unattended", StringComparison.OrdinalIgnoreCase)
            || a.Equals("--quiet", StringComparison.OrdinalIgnoreCase)
            || a.StartsWith("--smoke-test", StringComparison.OrdinalIgnoreCase));
        if (headless)
        {
            Console.Error.WriteLine(message);
            return;
        }
        const uint mbIconError = 0x10;
        MessageBoxW(IntPtr.Zero, message, "VaalAuras Setup", mbIconError);
    }
}

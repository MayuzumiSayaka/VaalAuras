using System.Runtime.InteropServices;

namespace VaalAuras.Setup.Services;

public enum GpuBackendChoice
{
    Cuda,
    DirectMl,
    Cpu,
}

public sealed record DetectedGpu(
    string Name,
    uint VendorId,
    ulong DedicatedVramBytes,
    string VendorLabel,
    bool IsSoftware)
{
    public double VramGb => DedicatedVramBytes / (1024.0 * 1024.0 * 1024.0);
    public string DisplaySummary =>
        DedicatedVramBytes >= 256UL * 1024 * 1024
            ? $"{Name} ({VramGb:0.0} GB VRAM)"
            : Name;
}

public sealed record GpuDetectionResult(
    IReadOnlyList<DetectedGpu> Gpus,
    DetectedGpu? PrimaryGpu,
    GpuBackendChoice RecommendedBackend,
    string RecommendationReason);

/// <summary>
/// Enumerates hardware GPUs directly via dxgi.dll without spawning WMI/PowerShell.
/// </summary>
public static class GpuDetector
{
    private const uint VendorNvidia = 0x10DE;
    private const uint VendorAmd = 0x1002;
    private const uint VendorIntel = 0x8086;
    private const uint DxgiAdapterFlagSoftware = 2;
    private const int DxgiErrorNotFound = unchecked((int)0x887A0002);

    private static readonly Guid IidIDxgiFactory1 = new("770aae78-f26f-4dba-a829-253c83d1b387");

    [DllImport("dxgi.dll", ExactSpelling = true)]
    private static extern int CreateDXGIFactory1(in Guid riid, out IntPtr ppFactory);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DxgiAdapterDesc1
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string Description;
        public uint VendorId;
        public uint DeviceId;
        public uint SubSysId;
        public uint Revision;
        public nuint DedicatedVideoMemory;
        public nuint DedicatedSystemMemory;
        public nuint SharedSystemMemory;
        public long AdapterLuid;
        public uint Flags;
    }

    public static GpuDetectionResult Detect()
    {
        var gpus = EnumerateHardwareAdapters();
        if (gpus.Count == 0)
        {
            return new GpuDetectionResult(
                gpus,
                null,
                GpuBackendChoice.Cpu,
                "No DirectX hardware GPU detected — CPU mode selected.");
        }

        // Prefer discrete NVIDIA (CUDA) first, then highest-VRAM AMD/Intel (DirectML).
        var bestNvidia = gpus
            .Where(g => g.VendorId == VendorNvidia)
            .OrderByDescending(g => g.DedicatedVramBytes)
            .FirstOrDefault();

        if (bestNvidia is not null)
        {
            return new GpuDetectionResult(
                gpus,
                bestNvidia,
                GpuBackendChoice.Cuda,
                "NVIDIA GPU detected — CUDA provides the fastest OCR and cooldown tracking (DirectML also included).");
        }

        var bestOther = gpus
            .OrderByDescending(g => g.DedicatedVramBytes)
            .First();

        return new GpuDetectionResult(
            gpus,
            bestOther,
            GpuBackendChoice.DirectMl,
            $"{bestOther.VendorLabel} GPU detected — lightweight DirectML GPU acceleration selected (~380 MB download).");
    }

    private static unsafe List<DetectedGpu> EnumerateHardwareAdapters()
    {
        var result = new List<DetectedGpu>();
        IntPtr factoryPtr = IntPtr.Zero;
        try
        {
            int hr = CreateDXGIFactory1(in IidIDxgiFactory1, out factoryPtr);
            if (hr < 0 || factoryPtr == IntPtr.Zero)
            {
                return result;
            }

            // IDXGIFactory1 vtable:
            // 0: QI, 1: AddRef, 2: Release, 3..6: IDXGIObject, 7..11: IDXGIFactory, 12: EnumAdapters1
            IntPtr* factoryVtbl = *(IntPtr**)factoryPtr;
            var enumAdapters1 = (delegate* unmanaged[Stdcall]<IntPtr, uint, out IntPtr, int>)factoryVtbl[12];

            for (uint index = 0; index < 16; index++)
            {
                int enumHr = enumAdapters1(factoryPtr, index, out IntPtr adapterPtr);
                if (enumHr == DxgiErrorNotFound || enumHr < 0 || adapterPtr == IntPtr.Zero)
                {
                    break;
                }

                try
                {
                    // IDXGIAdapter1 vtable:
                    // 0..2: IUnknown, 3..6: IDXGIObject, 7: EnumOutputs, 8: GetDesc, 9: CheckInterfaceSupport, 10: GetDesc1
                    IntPtr* adapterVtbl = *(IntPtr**)adapterPtr;
                    var getDesc1 = (delegate* unmanaged[Stdcall]<IntPtr, IntPtr, int>)adapterVtbl[10];

                    IntPtr descMem = Marshal.AllocHGlobal(Marshal.SizeOf<DxgiAdapterDesc1>());
                    try
                    {
                        if (getDesc1(adapterPtr, descMem) >= 0)
                        {
                            var desc = Marshal.PtrToStructure<DxgiAdapterDesc1>(descMem);
                            bool isSoftware = (desc.Flags & DxgiAdapterFlagSoftware) != 0;
                            if (!isSoftware && !string.IsNullOrWhiteSpace(desc.Description))
                            {
                                string vendor = desc.VendorId switch
                                {
                                    VendorNvidia => "NVIDIA",
                                    VendorAmd => "AMD",
                                    VendorIntel => "Intel",
                                    _ => "DirectX",
                                };
                                result.Add(new DetectedGpu(
                                    desc.Description.Trim(),
                                    desc.VendorId,
                                    desc.DedicatedVideoMemory,
                                    vendor,
                                    false));
                            }
                        }
                    }
                    finally
                    {
                        Marshal.FreeHGlobal(descMem);
                    }
                }
                finally
                {
                    Marshal.Release(adapterPtr);
                }
            }
        }
        catch
        {
            // Fall back cleanly if DXGI is unavailable.
        }
        finally
        {
            if (factoryPtr != IntPtr.Zero)
            {
                Marshal.Release(factoryPtr);
            }
        }
        return result;
    }
}

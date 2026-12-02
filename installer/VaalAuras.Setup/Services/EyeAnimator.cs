using System.Runtime.InteropServices.WindowsRuntime;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;

namespace VaalAuras.Setup.Services;

/// <summary>
/// Real-time 3D spherical eyeball rotation and natural eyelid blinking for the VaalAuras emblem,
/// ported directly from vaal_brand.py onto a WinUI 3 WriteableBitmap (256x256 premultiplied BGRA).
/// </summary>
public sealed class EyeAnimator : IDisposable
{
    public const int BaseSize = 256;
    public const int EyeCenterX = 128;
    public const int EyeCenterY = 121;
    private const int EyeRadius = 28;
    private const int BlinkRadius = 28;
    private const int Pad = EyeRadius + 4; // 32 -> 64x64 patch
    private const int PatchSize = Pad * 2; // 64
    private const int PatchX0 = EyeCenterX - Pad; // 96
    private const int PatchY0 = EyeCenterY - Pad; // 89
    private const int BlinkHalf = BlinkRadius + 2; // 30 -> 60x60 inner patch
    private const int BlinkSize = BlinkHalf * 2; // 60
    private const int BlinkInset = Pad - BlinkHalf; // 2

    private const double BlinkDurationSec = 0.20;
    private const double BlinkIntervalMinSec = 7.5;
    private const double BlinkIntervalMaxSec = 16.5;
    private const double PhiLim = 0.9972832291368661; // asin(0.84)

    // Precomputed grids (shared across instances, zero per-frame allocations).
    private static readonly float[] GazeU;
    private static readonly float[] GazeV;
    private static readonly float[] GazeZ;
    private static readonly float[] GazeAlpha;
    private static readonly float[] GazeRimShade;

    private static readonly float[] BlinkV;
    private static readonly float[] BlinkU2;
    private static readonly float[] BlinkSocketAlpha;
    private static readonly int[] BlinkRimIndices;

    static EyeAnimator()
    {
        int gCount = PatchSize * PatchSize;
        GazeU = new float[gCount];
        GazeV = new float[gCount];
        GazeZ = new float[gCount];
        GazeAlpha = new float[gCount];
        GazeRimShade = new float[gCount];

        float rPx = EyeRadius;
        int idx = 0;
        for (int y = 0; y < PatchSize; y++)
        {
            float vy = (y - Pad) / rPx;
            for (int x = 0; x < PatchSize; x++, idx++)
            {
                float ux = (x - Pad) / rPx;
                float r2 = ux * ux + vy * vy;
                float r = MathF.Sqrt(r2);
                GazeU[idx] = ux;
                GazeV[idx] = vy;
                GazeZ[idx] = r2 < 1f ? MathF.Sqrt(1f - r2) : 0f;
                GazeAlpha[idx] = Math.Clamp((1f - r) * (rPx / 2.2f) + 0.5f, 0f, 1f);
                GazeRimShade[idx] = 1f - 0.22f * Math.Clamp((r - 0.80f) / 0.20f, 0f, 1f);
            }
        }

        int bCount = BlinkSize * BlinkSize;
        BlinkV = new float[bCount];
        BlinkU2 = new float[bCount];
        BlinkSocketAlpha = new float[bCount];
        var rimList = new List<int>(256);

        idx = 0;
        for (int y = -BlinkHalf; y < BlinkHalf; y++)
        {
            float vy = y / (float)BlinkRadius;
            for (int x = -BlinkHalf; x < BlinkHalf; x++, idx++)
            {
                float ux = x / (float)BlinkRadius;
                float dist = MathF.Sqrt(x * x + y * y);
                BlinkV[idx] = vy;
                BlinkU2[idx] = ux * ux;
                BlinkSocketAlpha[idx] = Math.Clamp((BlinkRadius + 0.5f - dist) / 2.5f, 0f, 1f);
                if (dist >= BlinkRadius - 2.0f && dist <= BlinkRadius + 2.0f)
                {
                    rimList.Add(idx);
                }
            }
        }
        BlinkRimIndices = rimList.ToArray();
    }

    private readonly DispatcherQueue _dispatcher;
    private readonly WriteableBitmap _bitmap;
    private readonly byte[] _basePremulBgra; // 256*256*4
    private readonly byte[] _srcPatchRgba;   // 64*64*4 straight RGBA
    private readonly float[] _scratchRgba = new float[PatchSize * PatchSize * 4];
    private readonly byte[] _rowPremulBgra = new byte[PatchSize * 4];
    private readonly (float R, float G, float B) _baseLid;
    private readonly (float R, float G, float B) _highlightLid;
    private readonly DispatcherQueueTimer _blinkScheduleTimer;
    private readonly DispatcherQueueTimer _animTimer;

    private double _pointerDx;
    private double _pointerDy;
    private bool _blinking;
    private long _blinkStartTicks;
    private string _lastRenderKey = "";
    private bool _disposed;

    public WriteableBitmap Bitmap => _bitmap;
    public double CurrentDx { get; private set; }
    public double CurrentDy { get; private set; }

    private EyeAnimator(
        DispatcherQueue dispatcher,
        WriteableBitmap bitmap,
        byte[] basePremulBgra,
        byte[] srcPatchRgba,
        (float R, float G, float B) baseLid,
        (float R, float G, float B) highlightLid)
    {
        _dispatcher = dispatcher;
        _bitmap = bitmap;
        _basePremulBgra = basePremulBgra;
        _srcPatchRgba = srcPatchRgba;
        _baseLid = baseLid;
        _highlightLid = highlightLid;

        using (var dst = _bitmap.PixelBuffer.AsStream())
        {
            dst.Position = 0;
            dst.Write(_basePremulBgra, 0, _basePremulBgra.Length);
        }
        _bitmap.Invalidate();

        _blinkScheduleTimer = _dispatcher.CreateTimer();
        _blinkScheduleTimer.IsRepeating = false;
        _blinkScheduleTimer.Tick += OnBlinkScheduleTick;

        _animTimer = _dispatcher.CreateTimer();
        _animTimer.Interval = TimeSpan.FromMilliseconds(16);
        _animTimer.IsRepeating = true;
        _animTimer.Tick += OnAnimTick;

        ScheduleNextBlink();
    }

    public static async Task<EyeAnimator?> CreateAsync(DispatcherQueue dispatcher, string logoPath)
    {
        if (!File.Exists(logoPath)) return null;

        byte[] straightBgra;
        await using (var fs = File.OpenRead(logoPath))
        {
            using var ras = fs.AsRandomAccessStream();
            var decoder = await BitmapDecoder.CreateAsync(ras);
            var transform = new BitmapTransform
            {
                ScaledWidth = BaseSize,
                ScaledHeight = BaseSize,
                InterpolationMode = BitmapInterpolationMode.Fant,
            };
            var pixelProvider = await decoder.GetPixelDataAsync(
                BitmapPixelFormat.Bgra8,
                BitmapAlphaMode.Straight,
                transform,
                ExifOrientationMode.IgnoreExifOrientation,
                ColorManagementMode.DoNotColorManage);
            straightBgra = pixelProvider.DetachPixelData();
        }

        if (straightBgra.Length != BaseSize * BaseSize * 4) return null;

        byte[] basePremul = new byte[straightBgra.Length];
        for (int i = 0; i < straightBgra.Length; i += 4)
        {
            byte b = straightBgra[i];
            byte g = straightBgra[i + 1];
            byte r = straightBgra[i + 2];
            byte a = straightBgra[i + 3];
            basePremul[i] = (byte)((b * a + 127) / 255);
            basePremul[i + 1] = (byte)((g * a + 127) / 255);
            basePremul[i + 2] = (byte)((r * a + 127) / 255);
            basePremul[i + 3] = a;
        }

        // Extract 64x64 straight RGBA patch centered on EYE_CENTER.
        byte[] patchRgba = new byte[PatchSize * PatchSize * 4];
        for (int py = 0; py < PatchSize; py++)
        {
            int srcRow = (PatchY0 + py) * BaseSize + PatchX0;
            int dstRow = py * PatchSize;
            for (int px = 0; px < PatchSize; px++)
            {
                int sOff = (srcRow + px) * 4;
                int dOff = (dstRow + px) * 4;
                patchRgba[dOff] = straightBgra[sOff + 2];     // R
                patchRgba[dOff + 1] = straightBgra[sOff + 1]; // G
                patchRgba[dOff + 2] = straightBgra[sOff];     // B
                patchRgba[dOff + 3] = straightBgra[sOff + 3]; // A
            }
        }

        var (baseLid, highlightLid) = SampleLidColors(patchRgba);
        var bitmap = new WriteableBitmap(BaseSize, BaseSize);
        return new EyeAnimator(dispatcher, bitmap, basePremul, patchRgba, baseLid, highlightLid);
    }

    public void SetPointerGaze(double dx, double dy)
    {
        if (_disposed) return;
        _pointerDx = dx;
        _pointerDy = dy;
        if (_blinking)
        {
            double elapsed = (System.Diagnostics.Stopwatch.GetTimestamp() - _blinkStartTicks) / (double)System.Diagnostics.Stopwatch.Frequency;
            double amount = elapsed < BlinkDurationSec ? BlinkAmount(elapsed / BlinkDurationSec) : 0.0;
            Render(_pointerDx, _pointerDy, amount);
        }
        else
        {
            Render(_pointerDx, _pointerDy, 0.0);
        }
    }

    public void TriggerBlink()
    {
        if (_disposed || _blinking) return;
        _blinking = true;
        _blinkStartTicks = System.Diagnostics.Stopwatch.GetTimestamp();
        if (!_animTimer.IsRunning) _animTimer.Start();
        Render(_pointerDx, _pointerDy, 0.01);
    }

    private void ScheduleNextBlink()
    {
        if (_disposed) return;
        double sec = BlinkIntervalMinSec + Random.Shared.NextDouble() * (BlinkIntervalMaxSec - BlinkIntervalMinSec);
        _blinkScheduleTimer.Interval = TimeSpan.FromMilliseconds(Math.Max(250, Math.Round(sec * 1000)));
        _blinkScheduleTimer.Start();
    }

    private void OnBlinkScheduleTick(DispatcherQueueTimer sender, object args)
    {
        if (_disposed) return;
        TriggerBlink();
        ScheduleNextBlink();
    }

    private void OnAnimTick(DispatcherQueueTimer sender, object args)
    {
        if (_disposed)
        {
            _animTimer.Stop();
            return;
        }
        if (!_blinking)
        {
            _animTimer.Stop();
            return;
        }
        double elapsed = (System.Diagnostics.Stopwatch.GetTimestamp() - _blinkStartTicks) / (double)System.Diagnostics.Stopwatch.Frequency;
        if (elapsed >= BlinkDurationSec)
        {
            _blinking = false;
            _animTimer.Stop();
            Render(_pointerDx, _pointerDy, 0.0);
            return;
        }
        Render(_pointerDx, _pointerDy, BlinkAmount(elapsed / BlinkDurationSec));
    }

    private static double BlinkAmount(double progress)
    {
        if (progress <= 0.0 || progress >= 1.0) return 0.0;
        if (progress < 0.32)
        {
            double t = progress / 0.32;
            double inv = 1.0 - t;
            return 1.0 - inv * inv * inv;
        }
        if (progress <= 0.50) return 1.0;
        double t2 = (progress - 0.50) / 0.50;
        return 1.0 - t2 * t2 * (3.0 - 2.0 * t2);
    }

    private static ((float R, float G, float B) Base, (float R, float G, float B) Highlight) SampleLidColors(byte[] patchRgba)
    {
        if (BlinkRimIndices.Length == 0)
        {
            return ((24f, 20f, 20f), (56f, 48f, 48f));
        }

        float[] rs = new float[BlinkRimIndices.Length];
        float[] gs = new float[BlinkRimIndices.Length];
        float[] bs = new float[BlinkRimIndices.Length];

        for (int i = 0; i < BlinkRimIndices.Length; i++)
        {
            int bIdx = BlinkRimIndices[i];
            int by = (bIdx / BlinkSize) + BlinkInset;
            int bx = (bIdx % BlinkSize) + BlinkInset;
            int pOff = (by * PatchSize + bx) * 4;
            rs[i] = patchRgba[pOff];
            gs[i] = patchRgba[pOff + 1];
            bs[i] = patchRgba[pOff + 2];
        }

        Array.Sort(rs);
        Array.Sort(gs);
        Array.Sort(bs);

        var baseLid = (
            Math.Clamp(Percentile(rs, 35) * 0.62f, 10f, 62f),
            Math.Clamp(Percentile(gs, 35) * 0.62f, 10f, 62f),
            Math.Clamp(Percentile(bs, 35) * 0.62f, 10f, 62f));
        var hiLid = (
            Math.Clamp(Percentile(rs, 70) * 0.85f, 22f, 118f),
            Math.Clamp(Percentile(gs, 70) * 0.85f, 22f, 118f),
            Math.Clamp(Percentile(bs, 70) * 0.85f, 22f, 118f));
        return (baseLid, hiLid);
    }

    private static float Percentile(float[] sorted, double p)
    {
        double pos = (p / 100.0) * (sorted.Length - 1);
        int lo = (int)Math.Floor(pos);
        int hi = Math.Min(sorted.Length - 1, lo + 1);
        float frac = (float)(pos - lo);
        return sorted[lo] + (sorted[hi] - sorted[lo]) * frac;
    }

    private void Render(double dx, double dy, double blink)
    {
        double qx = Math.Round(dx * 8.0) / 8.0;
        double qy = Math.Round(dy * 8.0) / 8.0;
        double qb = Math.Round(Math.Clamp(blink, 0.0, 1.0) * 100.0) / 100.0;
        string key = $"{qx:0.###},{qy:0.###},{qb:0.##}";
        if (key == _lastRenderKey) return;
        _lastRenderKey = key;
        CurrentDx = qx;
        CurrentDy = qy;

        bool hasGaze = Math.Abs(qx) > 1e-4 || Math.Abs(qy) > 1e-4;
        float amount = (float)qb;

        if (!hasGaze && amount <= 0.005f)
        {
            for (int k = 0; k < _scratchRgba.Length; k++)
            {
                _scratchRgba[k] = _srcPatchRgba[k];
            }
        }
        else
        {
            if (hasGaze)
            {
                ApplyGaze((float)qx, (float)qy);
            }
            else
            {
                for (int k = 0; k < _scratchRgba.Length; k++)
                {
                    _scratchRgba[k] = _srcPatchRgba[k];
                }
            }

            if (amount > 0.005f)
            {
                ApplyBlink(amount);
            }
        }

        BlitPatchToBitmap();
    }

    private void ApplyGaze(float dx, float dy)
    {
        float rPx = EyeRadius;
        float mag = MathF.Sqrt(dx * dx + dy * dy);
        float maxMag = rPx * 0.80f;
        float gx = dx;
        float gy = dy;
        if (mag > maxMag)
        {
            float scale = maxMag / mag;
            gx *= scale;
            gy *= scale;
            mag = maxMag;
        }
        float nx = gx / MathF.Max(1e-6f, mag);
        float ny = gy / MathF.Max(1e-6f, mag);
        float sinT = MathF.Min(0.84f, mag / rPx);
        float theta = MathF.Asin(sinT);
        float cosT = MathF.Cos(theta);
        float oneMC = 1f - cosT;
        const float lim = 0.84f;
        const int maxCoord = PatchSize - 1;
        const float phiLim = (float)PhiLim;

        for (int i = 0, pOff = 0; i < PatchSize * PatchSize; i++, pOff += 4)
        {
            float a = GazeAlpha[i];
            if (a <= 0f)
            {
                _scratchRgba[pOff] = _srcPatchRgba[pOff];
                _scratchRgba[pOff + 1] = _srcPatchRgba[pOff + 1];
                _scratchRgba[pOff + 2] = _srcPatchRgba[pOff + 2];
                _scratchRgba[pOff + 3] = _srcPatchRgba[pOff + 3];
                continue;
            }

            float u = GazeU[i];
            float v = GazeV[i];
            float z = GazeZ[i];
            float aDotP = -ny * u + nx * v;
            float ux = u * cosT - (nx * z) * sinT - ny * aDotP * oneMC;
            float vy = v * cosT - (ny * z) * sinT + nx * aDotP * oneMC;
            float zp = z * cosT + (ny * v + nx * u) * sinT;

            float sr = MathF.Sqrt(ux * ux + vy * vy);
            float phi = MathF.Atan2(sr, zp);
            float safeR = sr;
            if (phi > phiLim)
            {
                float excess = phi - phiLim;
                float angleFold = MathF.Min(MathF.PI, excess * 2.2f);
                safeR = lim - 0.16f * (1f - MathF.Cos(angleFold)) * 0.5f;
            }

            float rScale = sr > 1e-5f ? safeR / sr : 0f;
            float mx = Math.Clamp(ux * rScale * rPx + Pad, 0f, maxCoord);
            float my = Math.Clamp(vy * rScale * rPx + Pad, 0f, maxCoord);

            int x0 = (int)MathF.Floor(mx);
            int y0 = (int)MathF.Floor(my);
            int x1 = x0 < maxCoord ? x0 + 1 : maxCoord;
            int y1 = y0 < maxCoord ? y0 + 1 : maxCoord;
            float fx = mx - x0;
            float fy = my - y0;
            float w00 = (1f - fx) * (1f - fy);
            float w10 = fx * (1f - fy);
            float w01 = (1f - fx) * fy;
            float w11 = fx * fy;

            int o00 = (y0 * PatchSize + x0) * 4;
            int o10 = (y0 * PatchSize + x1) * 4;
            int o01 = (y1 * PatchSize + x0) * 4;
            int o11 = (y1 * PatchSize + x1) * 4;

            float wr = _srcPatchRgba[o00] * w00 + _srcPatchRgba[o10] * w10 + _srcPatchRgba[o01] * w01 + _srcPatchRgba[o11] * w11;
            float wg = _srcPatchRgba[o00 + 1] * w00 + _srcPatchRgba[o10 + 1] * w10 + _srcPatchRgba[o01 + 1] * w01 + _srcPatchRgba[o11 + 1] * w11;
            float wb = _srcPatchRgba[o00 + 2] * w00 + _srcPatchRgba[o10 + 2] * w10 + _srcPatchRgba[o01 + 2] * w01 + _srcPatchRgba[o11 + 2] * w11;
            float wa = _srcPatchRgba[o00 + 3] * w00 + _srcPatchRgba[o10 + 3] * w10 + _srcPatchRgba[o01 + 3] * w01 + _srcPatchRgba[o11 + 3] * w11;

            float backShade = phi > phiLim
                ? Math.Clamp(1f - 0.30f * Math.Clamp((phi - phiLim) / 0.85f, 0f, 1f), 0.68f, 1f)
                : 1f;
            float shade = GazeRimShade[i] * backShade;
            wr *= shade;
            wg *= shade;
            wb *= shade;

            float invA = 1f - a;
            _scratchRgba[pOff] = _srcPatchRgba[pOff] * invA + wr * a;
            _scratchRgba[pOff + 1] = _srcPatchRgba[pOff + 1] * invA + wg * a;
            _scratchRgba[pOff + 2] = _srcPatchRgba[pOff + 2] * invA + wb * a;
            _scratchRgba[pOff + 3] = _srcPatchRgba[pOff + 3] * invA + wa * a;
        }
    }

    private void ApplyBlink(float amount)
    {
        float bR = _baseLid.R;
        float bG = _baseLid.G;
        float bB = _baseLid.B;
        float dR = _highlightLid.R - bR;
        float dG = _highlightLid.G - bG;
        float dB = _highlightLid.B - bB;
        const float edgeSoft = 0.085f;
        float seamStrength = amount > 0.85f ? (amount - 0.85f) / 0.15f : 0f;

        for (int by = 0, bIdx = 0; by < BlinkSize; by++)
        {
            int rowOff = (by + BlinkInset) * PatchSize + BlinkInset;
            for (int bx = 0; bx < BlinkSize; bx++, bIdx++)
            {
                float sAlpha = BlinkSocketAlpha[bIdx];
                if (sAlpha <= 0f) continue;

                float u2 = BlinkU2[bIdx];
                float bv = BlinkV[bIdx];
                float meetV = 0.14f + 0.14f * u2;
                float topStart = -1.06f + 0.18f * u2;
                float botStart = 1.06f - 0.14f * u2;
                float upperV = topStart + (meetV - topStart) * amount;
                float lowerV = botStart + (meetV - botStart) * amount;

                int pOff = (rowOff + bx) * 4;
                float pr = _scratchRgba[pOff];
                float pg = _scratchRgba[pOff + 1];
                float pb = _scratchRgba[pOff + 2];

                float belowUpper = bv - upperV;
                if (belowUpper > 0f && bv < lowerV)
                {
                    float castShadow = Math.Clamp(1f - belowUpper / 0.34f, 0f, 1f);
                    float shadowMul = 1f - 0.58f * amount * castShadow * sAlpha;
                    pr *= shadowMul;
                    pg *= shadowMul;
                    pb *= shadowMul;
                }

                float upperCov = Math.Clamp((upperV - bv) / edgeSoft + 0.5f, 0f, 1f);
                float lowerCov = Math.Clamp((bv - lowerV) / edgeSoft + 0.5f, 0f, 1f);
                float lidCov = MathF.Max(upperCov, lowerCov) * sAlpha;

                if (lidCov > 0f)
                {
                    float sphere = Math.Clamp(1f - 0.45f * u2 - 0.35f * (bv * bv), 0.18f, 1f);
                    float uEdgeD = (bv - (upperV - 0.04f)) / 0.075f;
                    float lEdgeD = (bv - (lowerV + 0.04f)) / 0.075f;
                    float upperEdge = MathF.Exp(-(uEdgeD * uEdgeD));
                    float lowerEdge = MathF.Exp(-(lEdgeD * lEdgeD));
                    float glintD = (bv - (upperV - 0.13f)) / 0.10f;
                    float rimGlint = MathF.Exp(-(glintD * glintD)) * (1f - 0.5f * u2);

                    float baseMul = 0.55f + 0.55f * sphere;
                    float glintMul = 0.48f * rimGlint;
                    float creaseDark = Math.Clamp(1f - 0.72f * MathF.Max(upperEdge, lowerEdge), 0.18f, 1f);

                    float lr = (bR * baseMul + dR * glintMul) * creaseDark;
                    float lg = (bG * baseMul + dG * glintMul) * creaseDark;
                    float lb = (bB * baseMul + dB * glintMul) * creaseDark;

                    if (seamStrength > 0f)
                    {
                        float seamD = (bv - meetV) / 0.055f;
                        float seam = MathF.Exp(-(seamD * seamD)) * (1f - 0.35f * u2);
                        float seamMul = 1f - 0.78f * seamStrength * seam;
                        lr *= seamMul;
                        lg *= seamMul;
                        lb *= seamMul;
                    }

                    float invCov = 1f - lidCov;
                    pr = pr * invCov + lr * lidCov;
                    pg = pg * invCov + lg * lidCov;
                    pb = pb * invCov + lb * lidCov;
                }

                _scratchRgba[pOff] = pr;
                _scratchRgba[pOff + 1] = pg;
                _scratchRgba[pOff + 2] = pb;
            }
        }
    }

    private void BlitPatchToBitmap()
    {
        using var dst = _bitmap.PixelBuffer.AsStream();
        for (int py = 0; py < PatchSize; py++)
        {
            int srcRow = py * PatchSize * 4;
            for (int px = 0; px < PatchSize; px++)
            {
                int sOff = srcRow + px * 4;
                int dOff = px * 4;
                int r = Math.Clamp((int)MathF.Round(_scratchRgba[sOff]), 0, 255);
                int g = Math.Clamp((int)MathF.Round(_scratchRgba[sOff + 1]), 0, 255);
                int b = Math.Clamp((int)MathF.Round(_scratchRgba[sOff + 2]), 0, 255);
                int a = Math.Clamp((int)MathF.Round(_scratchRgba[sOff + 3]), 0, 255);
                _rowPremulBgra[dOff] = (byte)((b * a + 127) / 255);
                _rowPremulBgra[dOff + 1] = (byte)((g * a + 127) / 255);
                _rowPremulBgra[dOff + 2] = (byte)((r * a + 127) / 255);
                _rowPremulBgra[dOff + 3] = (byte)a;
            }
            dst.Position = ((PatchY0 + py) * BaseSize + PatchX0) * 4;
            dst.Write(_rowPremulBgra, 0, _rowPremulBgra.Length);
        }
        _bitmap.Invalidate();
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _blinkScheduleTimer.Stop();
        _animTimer.Stop();
    }
}

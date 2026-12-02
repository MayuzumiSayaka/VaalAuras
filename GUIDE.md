# Build a VaalAuras release on Windows

Start on a 64-bit Windows PC. The build produces both the Windows and Linux installers and four files for automatic updates. You can build and test everything locally. GitHub publishing is a separate, optional step at the end.

Open **Windows PowerShell** from the Start menu. Run the commands in order, one block at a time, and keep the same window open so it remembers variables such as `$version`. If a command fails, fix that error before moving on. The first build needs internet access for Python, compiler packages, Linux headers, and NuGet packages.

## 1. Install the tools once

Check what you already have.

```powershell
git --version
python --version
python -c "import platform; print(platform.machine())"
dotnet --list-sdks
uv --version
gh --version
```

Run the matching installation command for each missing tool. Git for Windows also supplies Git Bash for the Linux installer check. GitHub CLI (`gh`) handles GitHub login and the optional upload. Check that Python reports **3.12.x** and **AMD64**. For .NET, look for a **10.0.x** entry under the SDKs.

```powershell
winget install --id Git.Git --exact --source winget
winget install --id Python.Python.3.12 --exact --source winget
winget install --id Microsoft.DotNet.SDK.10 --exact --source winget
winget install --id astral-sh.uv --exact --source winget
winget install --id GitHub.cli --exact --source winget
```

Close PowerShell and reopen it after installing, then rerun the version checks. If Python opens the Microsoft Store, disable the Store Python aliases in Windows Settings under **App execution aliases** and make sure the Python installer added Python to PATH. If `winget` is missing, install or update Microsoft App Installer, or use the tools' installers. The build installs Cython and Zig on its own and restores the Windows build packages through NuGet. [Git for Windows](https://git-scm.com/install/windows), [Python for Windows](https://www.python.org/downloads/windows/), [.NET SDK](https://learn.microsoft.com/dotnet/core/install/windows), [uv](https://docs.astral.sh/uv/getting-started/installation/), [GitHub CLI](https://github.com/cli/cli#installation).

### If PowerShell says an installed tool is not recognized

An open terminal can still have the old PATH, the list of folders Windows searches for commands. If you're using VS Code, fully exit and reopen VS Code before opening a new terminal. You can also refresh PATH immediately in your current PowerShell window. This keeps all the existing entries and picks up the ones the installers registered for Windows.

```powershell
$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$env:Path = "$machinePath;$userPath;$env:Path"
git --version
dotnet --list-sdks
gh --version
```

Once Git and GitHub CLI print their versions and .NET lists a `10.0.x` SDK, continue below. If a command is still missing, check its default install folder in File Explorer. Git is usually in `C:\Program Files\Git\cmd`, .NET in `C:\Program Files\dotnet`, and GitHub CLI in `C:\Program Files\GitHub CLI`. If the executable is there, add its folder to your user **Path** under **Edit environment variables for your account** in the Start menu, then reopen the terminal.

The build scripts run in the regular Python you just checked, and the native compiler uses a separate, uv-managed CPython 3.12. VaalAuras may already have installed the managed copy. Check for it and install it in the directory the compiler searches if needed.

```powershell
$managedRoot = Join-Path $env:LOCALAPPDATA 'VaalAuras\python'
$managedPython = Get-ChildItem -LiteralPath $managedRoot -Directory -ErrorAction SilentlyContinue |
    Where-Object {
        (Test-Path (Join-Path $_.FullName 'include\Python.h')) -and
        (Test-Path (Join-Path $_.FullName 'python312.dll'))
    }
if (-not $managedPython) {
    $env:UV_PYTHON_INSTALL_DIR = $managedRoot
    uv python install 3.12
    Remove-Item Env:UV_PYTHON_INSTALL_DIR
}
```

Run the block again if the install failed. An existing installation with both files skips the download. [uv managed Python](https://docs.astral.sh/uv/reference/storage/#python-versions).

## 2. Pick the source and version

Open the existing checkout and check GitHub access. For a private repo, log in with the account that has access to it. When `gh auth login` asks, select **GitHub.com**, **HTTPS**, and **Login with a web browser**. Set up Git authentication with the same account.

```powershell
Set-Location "$env:USERPROFILE\Desktop\VaalAuras"
git status --short --branch
git remote -v
gh auth status
```

If GitHub CLI reports that you need to sign in, run:

```powershell
gh auth login
gh auth setup-git
```

Check that `origin` points to `MayuzumiSayaka/VaalAuras`. For a release, start from a clean copy of the intended source on GitHub. Review and land any source changes you want included first. A Git worktree gives you another folder from which to build and keeps your existing checkout and local settings in place.

```powershell
git fetch origin
git log -1 --oneline origin/main
$version = Read-Host 'Enter the release version without v, for example 1.0.5'
if ($version -notmatch '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') { throw 'Use a version such as 1.0.5 or 1.0.5-beta.' }
$tag = "v$version"
git tag --list $tag
git ls-remote --tags origin "refs/tags/$tag"
```

If either tag command prints a match, pick a new version for a new release. For a local rebuild of an existing release, you can instead use its tag as the worktree starting point and skip the version edits and publishing section.

```powershell
$releaseDir = Join-Path (Split-Path -Parent (Get-Location).Path) "vaalauras-release-$tag"
git worktree add -b "release/$tag" $releaseDir origin/main
Set-Location $releaseDir
git status --short --branch
```

The status should show the new branch with an empty list of changed files. Open this **new folder** in your editor. Change the version in these five places, then save each file.

| File | What to edit |
| --- | --- |
| `vaal_config.py` | `APP_VERSION = "1.0.5"` |
| `installer/VaalAuras.Setup/Services/WindowsIntegration.cs` | `AppVersion = "1.0.5"` |
| `installer/VaalAuras.Setup/MainWindow.xaml` | The `Text` under `HeaderBadgeText`, for example `v1.0.5 · WIN-X64` |
| `installer/VaalAuras.Setup/VaalAuras.Setup.csproj` | `<Version>1.0.5</Version>` |
| `installer/VaalAuras.Bootstrapper/VaalAuras.Bootstrapper.csproj` | `<Version>1.0.5</Version>` |

Use your chosen version in place of `1.0.5`. If this release changes Python runtime dependencies, update the dependency fingerprint in **both** `vaal_updater.py` and `InstallerEngine.cs`. Ordinary version bumps reuse the existing fingerprint.

## 3. Check the manifest signing key

Use the existing VaalAuras release signing key. Its default location is `%USERPROFILE%\.vaalauras-signing\manifest-p256.key`, outside all repository folders. If you keep it elsewhere, set the path in PowerShell first. Replace the example with the actual path.

```powershell
$env:VAALAURAS_SIGNING_KEY_PATH = 'C:\path\outside\the\repo\manifest-p256.key'
```

The build also accepts `VAALAURAS_SIGNING_KEY` from the environment and gives it precedence over the file. Run this check from the worktree. It signs a sample in memory and verifies it against the public key already trusted by the app, without printing the private key.

```powershell
python -c "from vaal_manifest_sig import load_signing_key, sign_bytes_p256, verify_bytes_p256; data = b'VaalAuras release key check'; assert verify_bytes_p256(data, sign_bytes_p256(data, load_signing_key())), 'Wrong release signing key'; print('Release signing key matches')"
```

If the check fails, restore the original key from its secure backup or get it from the release maintainer. A newly generated key will fail verification on existing installations. Keep the key out of Git, release assets, and installer payloads.

## 4. Run the tests and build both installers

If VaalAuras is already installed with its Python packages, you can run the tests using its Python environment. The default install location is shown here. Adjust the path for a custom installation.

```powershell
$testPython = Join-Path $env:LOCALAPPDATA 'VaalAuras\venv\Scripts\python.exe'
& $testPython -m unittest discover -s tests
```

If you lack an installed environment, make a local one under the ignored `build` directory and install the test dependencies there.

```powershell
python -m venv .\build\.test-venv
$testPython = '.\build\.test-venv\Scripts\python.exe'
& $testPython -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
& $testPython -m pip install pillow numpy scipy scikit-image opencv-python-headless easyocr mss dxcam onnx onnxruntime-directml pygame-ce
& $testPython -m unittest discover -s tests
```

Run tests on their own and wait for `OK` before building. The performance tests can be sensitive to other builds running at the same time.

Install Pillow for the regular Python because the installer build uses it to create the Windows icon. Then run the full build from the worktree.

```powershell
python -m pip install Pillow
python -u build_installer.py --all --verify
if ($LASTEXITCODE -ne 0) { throw 'Build or installer smoke test failed.' }
```

Expect compiler output, a Windows publish step, a Brotli packing step that can spend several minutes without printing anything, a Linux installer line, and a Windows smoke report with `"ok": true`. The first run can take longer while tools download. Use this full command after source or version changes. The `--skip-native` option reuses old compiled output and is for repacking a completed build.

## 5. Verify the six generated files

Run this from the same PowerShell window. The list is reused for the optional upload.

```powershell
$assets = @(
    'dist/VaalAurasSetup.exe'
    'dist/VaalAurasSetup-linux-x86_64.sh'
    'dist/release/vaalauras-code-win-x64.tar.gz'
    'dist/release/vaalauras-code-linux-x64.tar.gz'
    'dist/release/vaalauras-assets.pak'
    'dist/release/vaalauras-update-manifest.json'
)
Get-Item -LiteralPath $assets -ErrorAction Stop | Select-Object Name, Length, LastWriteTime

$releaseOutput = 'dist/release'
$manifest = Get-Content "$releaseOutput/vaalauras-update-manifest.json" -Raw | ConvertFrom-Json
python -c "import json, sys; from pathlib import Path; from vaal_manifest_sig import verify_manifest_signature; verify_manifest_signature(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')), expected_version=sys.argv[2]); print('Signed manifest verified')" "$releaseOutput/vaalauras-update-manifest.json" $version
if ($LASTEXITCODE -ne 0) { throw 'Manifest signature or version check failed.' }
foreach ($entry in @($manifest.code_win_x64, $manifest.code_linux_x64, $manifest.assets_pak)) {
    if (-not $entry.file) { throw 'Manifest is missing a release asset.' }
    $file = Get-Item -LiteralPath (Join-Path $releaseOutput $entry.file) -ErrorAction Stop
    if (($file.Length -ne $entry.size) -or ((Get-FileHash $file.FullName).Hash -ne $entry.sha256)) {
        throw "Size or SHA-256 mismatch for $($entry.file)"
    }
}
```

### Windows installation test

Use a fresh temporary folder so the test has its own Python, dependencies and settings. The installer may download the runtime and OCR models on the first pass. The `--quiet` flag lets the installer close at the end. Close any running VaalAuras overlay before testing.

```powershell
$testDir = Join-Path $env:TEMP ("VaalAuras_E2E_" + [guid]::NewGuid().ToString('N'))
$setup = (Resolve-Path '.\dist\VaalAurasSetup.exe').Path
$setupArgs = @('--unattended', '--quiet', ('--install-dir="' + $testDir + '"'), '--backend=directml', '--no-shortcuts', '--no-registry')
$run = Start-Process -FilePath $setup -ArgumentList $setupArgs -Wait -PassThru
if ($run.ExitCode -ne 0) { throw "Test install failed with exit code $($run.ExitCode)." }
$appDir = Join-Path $testDir 'app'
Get-ChildItem -LiteralPath $appDir -Force | Select-Object Name
```

Expect only `vaal_*.pyd`, `vaalauras.pak`, and `poe_bars_settings.json` if settings have been saved. Check that the compiled overlay runs from that folder.

```powershell
Push-Location $appDir
try {
    & '..\venv\Scripts\python.exe' -c "import vaal_bars; vaal_bars.main()" --smoke-test=-
    if ($LASTEXITCODE -ne 0) { throw 'Compiled app smoke test failed.' }
} finally {
    Pop-Location
}
```

Look for `"ok": true`, `"compiled_native": true`, and `"packed_assets": true`. To check that reinstalling reuses Python and the unchanged asset pack, compare their timestamps before and after running the same installer again.

```powershell
$reuseFiles = @((Join-Path $testDir 'venv\Scripts\python.exe'), (Join-Path $appDir 'vaalauras.pak'))
$before = Get-Item -LiteralPath $reuseFiles | Select-Object FullName, LastWriteTimeUtc
$run = Start-Process -FilePath $setup -ArgumentList $setupArgs -Wait -PassThru
if ($run.ExitCode -ne 0) { throw "Reinstall failed with exit code $($run.ExitCode)." }
$after = Get-Item -LiteralPath $reuseFiles | Select-Object FullName, LastWriteTimeUtc
Compare-Object $before $after -Property FullName, LastWriteTimeUtc
```

The comparison should print nothing. When finished, uninstall from the same temporary folder.

```powershell
$uninstallArgs = @('--uninstall', '--quiet', ('--install-dir="' + $testDir + '"'), '--no-shortcuts', '--no-registry')
$run = Start-Process -FilePath $setup -ArgumentList $uninstallArgs -Wait -PassThru
if ($run.ExitCode -ne 0) { throw "Test uninstall failed with exit code $($run.ExitCode)." }
```

### Linux installer check from Windows

Use Git Bash to check the shell header and Python to check the embedded archive. If you installed Git in a custom location, change the `bash.exe` path in the block.

```powershell
@'
import io
from pathlib import Path
import subprocess
import tarfile

installer = Path("dist/VaalAurasSetup-linux-x86_64.sh")
header, marker, payload = installer.read_bytes().partition(
    b"\n__VAALAURAS_TAR_GZ_PAYLOAD_BELOW__\n"
)
assert marker and b"\r" not in header, "Missing payload marker or non-LF shell header"
subprocess.run([r"C:\Program Files\Git\bin\bash.exe", "-n"], input=header + b"\n", check=True)

with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
    names = archive.getnames()
    assert "vaalauras.pak" in names and "vaalauras-update-manifest.json" in names
    assert any(name.startswith("vaal_bars.") and name.endswith(".so") for name in names)
    for member in archive:
        name = member.name
        assert member.isfile() and "/" not in name, name
        if name.startswith("vaal_") and name.endswith(".so"):
            with archive.extractfile(member) as binary:
                assert binary.read(4) == b"\x7fELF", name
        else:
            assert name in {"vaalauras.pak", "vaalauras-update-manifest.json", "vaalauras.png"}, name
print("Linux installer shell syntax and payload verified")
'@ | python -
if ($LASTEXITCODE -ne 0) { throw 'Linux installer check failed.' }
```

This checks the package on Windows. A live Linux installation test requires a supported Linux x86-64 machine or VM.

## 6. Publish on GitHub only when you intend to ship

For a local build, you can stop with the six files in `dist`. For a release, commit the exact source you built, push it, and tag that commit. In the clean version-bump worktree, stage the five version files by name. If you updated the dependency fingerprint, stage those two files by name as well. Keep local `poe_bars_settings.json` out of the commit.

```powershell
git status --short
git add -- vaal_config.py installer/VaalAuras.Setup/Services/WindowsIntegration.cs installer/VaalAuras.Setup/MainWindow.xaml installer/VaalAuras.Setup/VaalAuras.Setup.csproj installer/VaalAuras.Bootstrapper/VaalAuras.Bootstrapper.csproj
git diff --cached
```

Once the staged diff matches what you built, commit and push the release branch.

```powershell
git commit -m "Prepare VaalAuras $tag"
git status --short
git push -u origin "release/$tag"
git rev-parse HEAD
git ls-remote origin "refs/heads/release/$tag"
```

Compare the two commit hashes. Bring the version bump back to `main` through your normal merge process so the next release starts with the right version. For the release itself, tag the exact commit that produced your six files. If you make further changes to the source you want to ship, rebuild and verify from that source before tagging.

```powershell
git tag -a $tag -m "VaalAuras $tag"
git push origin "refs/tags/$tag"
git rev-parse HEAD
git ls-remote origin "refs/tags/$tag^{}"
```

The dereferenced tag hash (the line ending in `^{}`) must match `HEAD`. Write your notes in `dist\release-notes.txt` with a text editor, then create a draft with the six verified assets. Use the same PowerShell window with `$assets` and `$tag` set.

```powershell
$repo = 'dopa999/VaalAurasReleases'
gh release create $tag @assets --repo $repo --draft --title "VaalAuras $tag" --notes-file 'dist/release-notes.txt'
gh release view $tag --repo $repo --json tagName,isDraft,assets,url
```

Check that the tag matches, the notes are ready, and all six expected files are present. When you're ready for the build to reach users, publish it as latest. [GitHub CLI release creation](https://cli.github.com/manual/gh_release_create), [GitHub CLI release editing](https://cli.github.com/manual/gh_release_edit).

```powershell
gh release edit $tag --repo $repo --draft=false --latest
gh release view $tag --repo $repo --json tagName,isDraft,assets,url
(Invoke-RestMethod 'https://vaalauras.com/api/releases/latest').tag_name
```

Check that GitHub shows `isDraft: false` and the relay returns your tag. If the relay still shows the old tag, check the **Refresh Cloudflare Release Relay** workflow in GitHub Actions and try the relay again after it completes. The updater uses that relay, so GitHub credentials stay on your machine and out of the client and installers.

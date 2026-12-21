#requires -Version 5.1
# skillsync installer for native Windows (Windows PowerShell 5.1 and PowerShell 7); the counterpart of install.sh.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/BATUSystems/skillsync/v2.10.0/install.ps1 | iex; exit (Get-Variable LASTEXITCODE -ValueOnly)"
#
# With `skillsync setup` options (download first, read it, then run it with arguments):
#
#   $s = irm https://raw.githubusercontent.com/BATUSystems/skillsync/v2.10.0/install.ps1
#   & ([scriptblock]::Create($s)) --org <id> --org-source <url>
#
# or from a file: powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 --org <id> --org-source <url>
# Read the script before you run it; it is served from an immutable release tag.
#
# What it does (no administrator rights, safe to run again):
#   1. checks that this is Windows (on Linux, WSL2 and macOS use install.sh);
#   2. checks git (it does not install it: winget install --id Git.Git -e);
#   3. installs uv with the official installer when uv is missing (downloaded to a temp file, run in a child
#      PowerShell with -ExecutionPolicy Bypass for that one file; the installer is never piped to iex);
#   4. refuses a `skillsync` on PATH that is not a uv tool (unless SKILLSYNC_INSTALL_FORCE=1);
#   4b. refuses to replace skillsync while skillsync servers are running (they lock files in the tool directory);
#   5. installs skillsync as a uv tool from the tag baked into this script and checks `skillsync --version`;
#   5b. installs shell completion with `skillsync completion install --auto` (a failure only prints a warning);
#   6. runs `skillsync setup` with the arguments you passed (e.g. --org <id> --org-source <url>).
#
# Environment (mostly for tests and CI):
#   SKILLSYNC_TAG            release tag to install (default: the tag baked into this script)
#   SKILLSYNC_INSTALL_SPEC   full requirement for `uv tool install` (default: git+https://github.com/BATUSystems/skillsync@<tag>)
#   SKILLSYNC_NO_SETUP=1     install the tool only; do not run `skillsync setup`
#   SKILLSYNC_NO_COMPLETION=1  do not install shell completion (read by skillsync itself, not by this script)
#   SKILLSYNC_INSTALL_FORCE=1  replace a `skillsync` on PATH that is not a uv tool
#   SKILLSYNC_INSTALL_STOP_SERVERS=1  stop running skillsync servers (`skillsync servers stop --all`) before the update
#   SKILLSYNC_INSTALL_UPDATE_SHELL=1  run `uv tool update-shell` (adds the tool directory to your user PATH) when it is missing there
# Exit codes: 0 ok, 2 environment problem (not Windows, missing git, foreign skillsync, running servers), 3 install failed;
# after a successful install the exit code of `skillsync setup` is passed through (0 PASS, 1 FAIL, 2 BLOCKED;
# the messages say which step failed). Run with `irm | iex` the script never calls `exit` (it would close your
# window): the code is left in $LASTEXITCODE; run with -File it is the process exit code.
# Limits: the tag (SKILLSYNC_TAG) must look like v1.2.3 or v1.2.3-rc1; Windows PowerShell 5.1 passes arguments to native programs
# without escaping embedded double quotes, so do not put a double quote in the arguments for `skillsync setup`.
# SKILLSYNC_UV_INSTALLER_URL replaces the uv installer address (https only; file:// only with SKILLSYNC_INSTALL_TESTING=1): for tests.
# Docs: https://github.com/BATUSystems/skillsync/blob/main/docs/installation.md (English) and README.pl.md (Polish).
#
# All work is in Invoke-SkillsyncInstall, called on the last line: a truncated download then runs nothing.

$SkillsyncDefaultTag = 'v2.10.0'
$script:UvInstallerUrl = 'https://astral.sh/uv/install.ps1'
$script:SkillsyncRc = 0

function Write-Say([string]$Message) {
    Write-Host "install.ps1: $Message"
}

function Write-Err([string]$Message) {
    [Console]::Error.WriteLine("install.ps1: $Message")
}

function Stop-Install([int]$Code, [string]$Message) {
    Write-Err "error: $Message"
    $script:SkillsyncRc = $Code
    throw 'skillsync-install-stop'
}

function Test-Command([string]$Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Add-ToPath([string]$Dir, [switch]$Append) {
    if (-not $Dir -or -not (Test-Path -LiteralPath $Dir)) { return }
    $sep = [IO.Path]::PathSeparator
    $parts = @($env:PATH -split [regex]::Escape([string]$sep) | Where-Object { $_ })
    foreach ($p in $parts) {
        if ($p.TrimEnd('\') -ieq $Dir.TrimEnd('\')) { return }
    }
    if ($Append) { $env:PATH = $env:PATH + $sep + $Dir } else { $env:PATH = $Dir + $sep + $env:PATH }
}

function Add-UvDirsToPath {
    $home_ = $env:USERPROFILE
    if (-not $home_) { $home_ = [Environment]::GetFolderPath('UserProfile') }
    foreach ($d in @($env:UV_INSTALL_DIR, $env:XDG_BIN_HOME, (Join-Path $home_ '.cargo\bin'), (Join-Path $home_ '.local\bin'))) {
        Add-ToPath $d -Append
    }
}

function Test-Windows {
    return ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT)
}

function Test-System {
    if (-not (Test-Windows)) {
        Stop-Install 2 "this installer is for native Windows. On Linux, WSL2 and macOS use install.sh: curl --proto '=https' --tlsv1.2 -LsSf https://raw.githubusercontent.com/BATUSystems/skillsync/$script:Tag/install.sh | sh"
    }
}

function Test-Tag {
    if ($script:Tag -notmatch '^v\d+\.\d+\.\d+([-.][0-9A-Za-z.+-]+)?$') {
        Stop-Install 2 "SKILLSYNC_TAG '$($script:Tag)' is not a release tag like v1.2.3 (or v1.2.3-rc1)."
    }
}

function Resolve-UvInstallerUrl {
    $custom = $env:SKILLSYNC_UV_INSTALLER_URL
    if (-not $custom) { return }
    if ($custom -match '^https://') {
        $script:UvInstallerUrl = $custom
    } elseif ($custom -match '^file://' -and $env:SKILLSYNC_INSTALL_TESTING -eq '1') {
        $script:UvInstallerUrl = $custom
    } else {
        Stop-Install 2 'SKILLSYNC_UV_INSTALLER_URL must be an https:// address (file:// only with SKILLSYNC_INSTALL_TESTING=1).'
    }
}

function Test-Tools {
    if (-not (Test-Command 'git')) {
        Stop-Install 2 "missing: git. Install Git for Windows (for example: winget install --id Git.Git -e), open a new terminal and run this installer again. It never installs git itself and needs no administrator rights."
    }
}

function Get-FinalScheme($Response) {
    # The scheme of the address the file really came from after redirects: Windows PowerShell 5.1 and PowerShell 7 expose it differently.
    try {
        $b = $Response.BaseResponse
        if ($b.ResponseUri) { return [string]$b.ResponseUri.Scheme }
        if ($b.RequestMessage -and $b.RequestMessage.RequestUri) { return [string]$b.RequestMessage.RequestUri.Scheme }
    } catch {
        $null = $_
    }
    return $null
}

function Install-Uv {
    if (Test-Command 'uv') {
        Write-Say ("uv found: " + (Get-Command uv).Source)
        return
    }
    Write-Say "uv not found: installing it with the official installer ($script:UvInstallerUrl)"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('skillsync-install-' + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    } catch {
        Stop-Install 3 'cannot create a temporary directory'
    }
    try {
        $file = Join-Path $tmp 'uv-install.ps1'
        $oldProgress = $ProgressPreference
        $ProgressPreference = 'SilentlyContinue'
        $scheme = $null
        try {
            if ($script:UvInstallerUrl -match '^file://') {
                Copy-Item -LiteralPath ([Uri]$script:UvInstallerUrl).LocalPath -Destination $file -ErrorAction Stop
                $scheme = 'file'
            } else {
                $resp = Invoke-WebRequest -UseBasicParsing -Uri $script:UvInstallerUrl -OutFile $file -PassThru -ErrorAction Stop
                $scheme = Get-FinalScheme $resp
            }
        } catch {
            Stop-Install 3 "could not download the uv installer from $($script:UvInstallerUrl) (network or proxy?). Install uv yourself (https://docs.astral.sh/uv/) and run this installer again."
        } finally {
            $ProgressPreference = $oldProgress
        }
        if ($scheme -ne 'https' -and $scheme -ne 'file') {
            Stop-Install 3 "the uv installer download did not come from https (final scheme: '$scheme'); refusing to run it. Install uv yourself (https://docs.astral.sh/uv/) and run this installer again."
        }
        $ps = Get-Command powershell.exe -ErrorAction SilentlyContinue
        if (-not $ps) { $ps = Get-Command pwsh -ErrorAction SilentlyContinue }
        if (-not $ps) {
            Stop-Install 3 'no PowerShell executable found to run the uv installer. Install uv yourself (https://docs.astral.sh/uv/) and run this installer again.'
        }
        & $ps.Source -NoProfile -ExecutionPolicy Bypass -File $file
        if ($LASTEXITCODE -ne 0) {
            Stop-Install 3 'the uv installer failed. Install uv yourself (https://docs.astral.sh/uv/) and run this installer again.'
        }
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    Add-UvDirsToPath
    if (-not (Test-Command 'uv')) {
        Stop-Install 3 "uv was installed but is not on PATH. Open a new terminal (or run 'uv tool update-shell') and run this installer again."
    }
}

function Add-ToolBinToPath {
    $out = @(& uv tool dir --bin 2>$null)
    if ($LASTEXITCODE -ne 0) {
        Stop-Install 3 "'uv tool dir --bin' failed (exit code $LASTEXITCODE): uv does not work. Run 'uv --version' to see why and run this installer again."
    }
    $bindir = [string]($out | Select-Object -First 1)
    if ($bindir.Trim()) { Add-ToPath $bindir.Trim() }
    Add-UvDirsToPath
}

function Test-ForeignSkillsync {
    $cmd = Get-Command skillsync -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { return }
    $list = @(& uv tool list 2>$null)
    if ($LASTEXITCODE -ne 0) {
        Stop-Install 3 "'uv tool list' failed (exit code $LASTEXITCODE): uv does not work. Run 'uv tool list' to see why and run this installer again."
    }
    foreach ($line in $list) {
        if ([string]$line -match '^skillsync\s') { return }
    }
    if ($env:SKILLSYNC_INSTALL_FORCE -eq '1') {
        Write-Say ("a skillsync that is not a uv tool is on PATH ($($cmd.Source)); SKILLSYNC_INSTALL_FORCE=1, continuing")
        return
    }
    Stop-Install 2 "'skillsync' on PATH ($($cmd.Source)) was not installed by uv (a checkout, a shim or pip). Installing over it could break that setup. Remove it, or run again with SKILLSYNC_INSTALL_FORCE=1 to let uv install its own copy."
}

function Test-RunningServers {
    # Running servers (dashboard serve, prototype serve) lock files in the uv tool directory on Windows: `uv tool install --force`
    # then fails half way and leaves skillsync without its module. Nothing is changed before this check.
    $cmd = Get-Command skillsync -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { return }
    $raw = @(& skillsync servers list --json 2>$null)
    if ($LASTEXITCODE -ne 0) {
        Write-Err "warning: 'skillsync servers list --json' failed (exit code $LASTEXITCODE; an older skillsync has no such command), so running servers were not checked. Make sure no skillsync server runs before the update."
        return
    }
    $alive = 0
    try {
        $data = ($raw -join "`n") | ConvertFrom-Json
        foreach ($s in @($data.servers)) { if ($s.alive) { $alive++ } }
    } catch {
        Write-Err "warning: could not read the output of 'skillsync servers list --json', so running servers were not checked. Make sure no skillsync server runs before the update."
        return
    }
    if ($alive -eq 0) { return }
    if ($env:SKILLSYNC_INSTALL_STOP_SERVERS -eq '1') {
        Write-Say "SKILLSYNC_INSTALL_STOP_SERVERS=1: stopping $alive running skillsync server(s) (a pending GO/CP/READY approval is lost)"
        & skillsync servers stop --all
        if ($LASTEXITCODE -ne 0) {
            Stop-Install 2 "'skillsync servers stop --all' did not stop every server (exit code $LASTEXITCODE). Stop them yourself (see 'skillsync servers list') and run this installer again."
        }
        return
    }
    Stop-Install 2 "$alive skillsync server(s) are running (see 'skillsync servers list'). On Windows they lock files that the update must replace. Stop them with 'skillsync servers stop --all' (a pending GO/CP/READY approval is lost) or run again with SKILLSYNC_INSTALL_STOP_SERVERS=1. Other skillsync processes (for example 'skillsync watch') must be closed by you."
}

function Install-Tool {
    Write-Say "installing skillsync $script:Tag as a uv tool"
    & uv tool install --force $script:Spec
    if ($LASTEXITCODE -ne 0) {
        Stop-Install 3 "'uv tool install' failed for $script:Spec. Check that the tag exists (https://github.com/BATUSystems/skillsync/tags), that you can reach github.com and that no skillsync process is running (it locks files; close it and run this installer again)."
    }
    Add-ToolBinToPath
    if (-not (Test-Command 'skillsync')) {
        Stop-Install 3 "skillsync was installed but is not on PATH. Run 'uv tool update-shell', open a new terminal and run 'skillsync setup'."
    }
    if (-not $env:SKILLSYNC_INSTALL_SPEC) {
        $out = [string](& skillsync --version 2>$null | Select-Object -First 1)
        $installed = ''
        $parts = $out.Trim() -split '\s+'
        if ($parts.Count -ge 2) { $installed = $parts[1] }
        if ("v$installed" -ne $script:Tag) {
            Stop-Install 3 "installed version 'skillsync $installed' does not match the tag $script:Tag."
        }
    }
    Write-Say ("installed: " + [string](& skillsync --version 2>$null | Select-Object -First 1))
}

function Install-Completion {
    # Read by skillsync (SKILLSYNC_NO_COMPLETION); a failure (e.g. a version without the command) never fails the installer.
    # `powershell -ExecutionPolicy Bypass` (the documented one-liner) sets PSExecutionPolicyPreference for this process and its children.
    # skillsync asks a child PowerShell for the execution policy to decide whether a profile may load our script: it must see the real
    # policy, not the Bypass of this installer, so the variable is removed for this one step.
    $savedPolicy = $env:PSExecutionPolicyPreference
    Remove-Item Env:\PSExecutionPolicyPreference -ErrorAction SilentlyContinue
    try {
        & skillsync completion install --auto
        $rc = $LASTEXITCODE
    } finally {
        if ($null -ne $savedPolicy) { $env:PSExecutionPolicyPreference = $savedPolicy }
    }
    if ($rc -ne 0) {
        Write-Err "warning: 'skillsync completion install --auto' failed; run 'skillsync completion install' later to get shell completion."
    }
}

function Test-UserPath {
    # True when the tool directory is in the persisted user or machine PATH (a new terminal will find skillsync).
    $out = @(& uv tool dir --bin 2>$null)
    if ($LASTEXITCODE -ne 0) { return $true }   # already reported by Add-ToolBinToPath; nothing to say here
    $bindir = [string]($out | Select-Object -First 1)
    if (-not $bindir.Trim()) { return $true }
    $bindir = $bindir.Trim().TrimEnd('\')
    foreach ($scope in @('User', 'Machine')) {
        $value = [Environment]::GetEnvironmentVariable('Path', $scope)
        if (-not $value) { continue }
        foreach ($p in ($value -split ';')) {
            if ($p.Trim().TrimEnd('\') -ieq $bindir) { return $true }
        }
    }
    return $false
}

function Update-ShellPath {
    if (Test-UserPath) { return }
    if ($env:SKILLSYNC_INSTALL_UPDATE_SHELL -eq '1') {
        Write-Say "SKILLSYNC_INSTALL_UPDATE_SHELL=1: running 'uv tool update-shell' (adds the tool directory to your user PATH)"
        & uv tool update-shell
        if ($LASTEXITCODE -ne 0) {
            Write-Err "warning: 'uv tool update-shell' failed; add the output of 'uv tool dir --bin' to your user PATH yourself."
        }
        return
    }
    Write-Say "the uv tool directory is not in your user PATH: run 'uv tool update-shell' (or run this installer with SKILLSYNC_INSTALL_UPDATE_SHELL=1) and open a new terminal to get 'skillsync' there."
}

function Invoke-Setup([string[]]$SetupArgs) {
    if ($env:SKILLSYNC_NO_SETUP -eq '1') {
        Write-Say "SKILLSYNC_NO_SETUP=1: skipping 'skillsync setup'. Run it when you are ready."
        return
    }
    # `setup` installs completion too: it must see the real execution policy (see Install-Completion).
    $savedPolicy = $env:PSExecutionPolicyPreference
    Remove-Item Env:\PSExecutionPolicyPreference -ErrorAction SilentlyContinue
    try {
        & skillsync setup @SetupArgs
        $script:SkillsyncRc = $LASTEXITCODE
    } finally {
        if ($null -ne $savedPolicy) { $env:PSExecutionPolicyPreference = $savedPolicy }
    }
    if ($script:SkillsyncRc -ne 0) { throw 'skillsync-install-stop' }
}

function Invoke-SkillsyncInstall([string[]]$SetupArgs) {
    $script:SkillsyncRc = 0
    if ($null -eq $SetupArgs) { $SetupArgs = @() }
    $script:Tag = $env:SKILLSYNC_TAG
    if (-not $script:Tag) { $script:Tag = $SkillsyncDefaultTag }
    $script:Spec = $env:SKILLSYNC_INSTALL_SPEC
    if (-not $script:Spec) { $script:Spec = "git+https://github.com/BATUSystems/skillsync@$($script:Tag)" }
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        } catch {
            # PowerShell 7 on a platform without ServicePointManager: TLS 1.2+ is the default there.
            $null = $_
        }
        Test-System
        Test-Tag
        Resolve-UvInstallerUrl
        Test-Tools
        # A uv installed by an earlier run lives in ~\.local\bin, which a fresh terminal may not have on PATH yet.
        Add-UvDirsToPath
        Install-Uv
        Add-ToolBinToPath
        Test-ForeignSkillsync
        Test-RunningServers
        Install-Tool
        Install-Completion
        Update-ShellPath
        Invoke-Setup $SetupArgs
        Write-Say "done. If 'skillsync' is not found in a new terminal, run 'uv tool update-shell'."
    } catch {
        if ($_.Exception.Message -ne 'skillsync-install-stop') {
            Write-Err "error: unexpected failure: $($_.Exception.Message)"
            $script:SkillsyncRc = 3
        }
    } finally {
        $ErrorActionPreference = $oldEap
    }
}

Invoke-SkillsyncInstall -SetupArgs $args
if ($MyInvocation.MyCommand.CommandType -eq 'ExternalScript') { exit $script:SkillsyncRc } else { $global:LASTEXITCODE = $script:SkillsyncRc }

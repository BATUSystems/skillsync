"""install.ps1 (native Windows installer): static checks, a parse check and the flow against fakes.

The static checks run everywhere. The parse check needs `pwsh`. The flow tests run the script under `pwsh` on a POSIX host with the
Windows check replaced and fake `git`, `uv` and `skillsync` (sh scripts) on PATH; the real Windows run is the `install-smoke` job on
windows-latest (PowerShell 7 and Windows PowerShell 5.1).
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.ps1"
PWSH = shutil.which("pwsh")
ENV_NAMES = ("SKILLSYNC_TAG", "SKILLSYNC_INSTALL_SPEC", "SKILLSYNC_NO_SETUP", "SKILLSYNC_NO_COMPLETION", "SKILLSYNC_INSTALL_FORCE",
             "SKILLSYNC_INSTALL_STOP_SERVERS", "SKILLSYNC_INSTALL_UPDATE_SHELL")


def code_lines(text):
    return [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.text = INSTALL.read_text(encoding="utf-8")

    def test_default_tag_matches_version(self):
        tag = re.search(r"^\$SkillsyncDefaultTag = 'v([^']+)'", self.text, re.M)
        ver = re.search(r'^__version__\s*=\s*"([^"]+)"', (ROOT / "skillsync_workflow/__init__.py").read_text(), re.M)
        self.assertTrue(tag and ver)
        self.assertEqual(tag.group(1), ver.group(1))

    def test_requires_5_1_first_line_and_ascii_only(self):
        self.assertEqual(self.text.splitlines()[0], "#requires -Version 5.1")
        self.text.encode("ascii")  # Windows PowerShell 5.1 reads a BOM-less file as ANSI

    def test_no_powershell_7_only_syntax(self):
        for n, line in enumerate(code_lines(self.text), 1):
            for pattern, what in ((r"\?\?", "null coalescing"), (r"\?\.", "null conditional"), (r"&&", "pipeline chain &&"),
                                  (r"\|\|", "pipeline chain ||"), (r"\s\?\s.+\s:\s", "ternary")):
                self.assertIsNone(re.search(pattern, line), f"{what} (PowerShell 7 only) in: {line}")

    def test_all_work_is_in_functions_and_main_is_called_last(self):
        top = [l for l in code_lines(self.text) if not l.startswith((" ", "\t", "}"))]
        for line in top:
            ok = (re.match(r"^\$(script:)?\w+ = ", line) or re.match(r"^function [\w-]+", line)
                  or line.startswith("Invoke-SkillsyncInstall -SetupArgs $args") or line.startswith("if ($MyInvocation.MyCommand.CommandType"))
            self.assertTrue(ok, f"top-level statement outside the function: {line}")
        code = code_lines(self.text)
        self.assertTrue(code[-2].startswith("Invoke-SkillsyncInstall -SetupArgs $args"), code[-2])
        self.assertIn("exit $script:SkillsyncRc", code[-1])
        self.assertIn("$global:LASTEXITCODE", code[-1], "under `irm | iex` the script must not call exit")

    def test_environment_variables_are_documented_in_the_header(self):
        header = self.text.split("$SkillsyncDefaultTag", 1)[0]
        for name in ENV_NAMES:
            self.assertIn(name, header)
            if name != "SKILLSYNC_NO_COMPLETION":  # read by skillsync itself
                self.assertIn(name, self.text.replace(header, ""), f"{name} is documented but never read")

    def test_header_documents_usage_and_exit_codes(self):
        header = self.text.split("$SkillsyncDefaultTag", 1)[0]
        for needle in ("irm https://raw.githubusercontent.com/BATUSystems/skillsync/", "[scriptblock]::Create", "-ExecutionPolicy Bypass",
                       "Exit codes: 0 ok, 2 environment problem", "3 install failed"):
            self.assertIn(needle, header)

    def test_uv_installer_is_downloaded_and_not_piped_to_iex(self):
        code = "\n".join(code_lines(self.text))
        self.assertIn("-OutFile", code)
        self.assertRegex(code, r"-ExecutionPolicy Bypass -File \$file")
        self.assertNotRegex(code, r"\|\s*(iex|Invoke-Expression)\b")
        self.assertNotRegex(code, r"\b(iex|Invoke-Expression)\b")
        self.assertIn("Tls12", code)
        self.assertIn("winget install --id Git.Git -e", code)

    def test_messages_are_prefixed_and_errors_go_to_stderr(self):
        self.assertIn('"install.ps1: $Message"', self.text)
        self.assertIn("[Console]::Error.WriteLine", self.text)
        self.assertNotIn("Write-Error", self.text)
        self.assertNotIn("Set-ExecutionPolicy", "\n".join(code_lines(self.text)), "the script must not change the execution policy")

    def test_policy_variable_is_removed_around_completion_and_setup_and_restored(self):
        # M1: the Bypass of `powershell -ExecutionPolicy Bypass` must not reach the child that asks for the real policy
        self.assertEqual(self.text.count("Remove-Item Env:\\PSExecutionPolicyPreference"), 2)
        self.assertEqual(self.text.count("$env:PSExecutionPolicyPreference = $savedPolicy"), 2)

    def test_documented_one_liner_passes_the_exit_code(self):
        self.assertIn("| iex; exit (Get-Variable LASTEXITCODE -ValueOnly)", self.text)

    def test_check_release_reads_the_ps1_tag(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import check_release
        finally:
            sys.path.pop(0)
        ver = check_release.read_version(ROOT / "skillsync_workflow" / "__init__.py")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "skillsync_workflow").mkdir()
            (root / "skillsync_workflow" / "__init__.py").write_text('__version__ = "1.0.1"\n', encoding="utf-8")
            (root / "CHANGELOG.md").write_text("## [1.0.1] - 2026-11-30\n", encoding="utf-8")
            (root / "install.ps1").write_text("$SkillsyncDefaultTag = 'v1.0.1'\n", encoding="utf-8")
            self.assertEqual(check_release.main(["--root", str(root)]), 0)
            for bad in ("$SkillsyncDefaultTag = 'v1.0.0'\n", "$SkillsyncDefaultTag = '1.0.1'\n", "# none\n"):
                with self.subTest(text=bad):
                    (root / "install.ps1").write_text(bad, encoding="utf-8")
                    self.assertEqual(check_release.main(["--root", str(root)]), 1)
        self.assertTrue(ver)


@unittest.skipUnless(PWSH, "no pwsh on PATH: pwsh is not installed")
class TestParse(unittest.TestCase):
    def test_parses_without_errors(self):
        cmd = ("$e = $null; $t = $null; [void][System.Management.Automation.Language.Parser]::ParseFile($env:SCRIPT_PATH, [ref]$t, [ref]$e); "
               "if ($e.Count -gt 0) { $e | ForEach-Object { [Console]::Error.WriteLine($_.ToString()) }; exit 1 }")
        r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "SCRIPT_PATH": str(INSTALL)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


FAKE_UV = """#!/bin/sh
echo "uv $*" >> "$FAKE_LOG"
case "$1 $2" in
  "tool list") [ -n "$UV_LIST_FAIL" ] && exit 5; [ -f "$FAKE_STATE/tool" ] && echo "skillsync v9.9.9"; exit 0;;
  "tool dir") [ -n "$UV_DIR_FAIL" ] && exit 6; echo "$FAKE_BIN"; exit 0;;
  "tool install") [ -n "$UVTOOL_FAIL" ] && exit 1; cp "$FAKE_STATE/skillsync.tpl" "$FAKE_BIN/skillsync"; chmod +x "$FAKE_BIN/skillsync"; : > "$FAKE_STATE/tool"; exit 0;;
  "tool update-shell") exit ${UV_UPDATE_SHELL_RC:-0};;
esac
exit 0
"""
FAKE_SKILLSYNC = """#!/bin/sh
echo "skillsync $*" >> "$FAKE_LOG"
case "$1" in
  --version) echo "skillsync ${SS_VERSION:-9.9.9}"; exit 0;;
  completion) echo "policy-at-completion=<${PSExecutionPolicyPreference}>" >> "$FAKE_LOG"; exit ${SS_COMPLETION_RC:-0};;
  servers) [ "$2" = list ] && [ -n "$SS_SERVERS_FAIL" ] && exit 2; [ "$2" = list ] && [ -n "$SS_SERVERS_GARBAGE" ] && { echo "not json"; exit 0; }
    if [ "$2" = list ]; then echo "{\\"servers\\":[{\\"alive\\":${SS_SERVER_ALIVE:-false}}]}"; exit 0; fi; exit ${SS_STOP_RC:-0};;
  setup) echo "policy-at-setup=<${PSExecutionPolicyPreference}>" >> "$FAKE_LOG"; exit ${SS_SETUP_RC:-0};;
esac
exit 0
"""


@unittest.skipUnless(PWSH, "no pwsh on PATH: pwsh is not installed")
class PosixFlow(unittest.TestCase):
    """The script under `pwsh` on a POSIX host; the Windows check is replaced by `return $true`."""

    @classmethod
    def setUpClass(cls):
        if sys.platform == "win32":
            raise unittest.SkipTest("needs a POSIX host: the fakes are sh scripts (the real Windows run is the install-smoke job)")

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="inst-ps1-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.fakes, self.bin, self.state, self.home, self.realbin = (self.root / n for n in ("fakes", "bin", "state", "home", "realbin"))
        for d in (self.fakes, self.bin, self.state, self.home, self.realbin):
            d.mkdir()
        for tool in ("sh", "cp", "chmod", "cat", "touch", "env", "uname", "dirname", "mkdir", "rm", "echo", "pwsh"):  # no real git or uv on PATH
            real = shutil.which(tool)
            if real:
                os.symlink(real, self.realbin / tool)
        self.log = self.root / "log"
        self.log.write_text("")
        self.write(self.fakes / "git", "#!/bin/sh\nexit 0\n")
        self.write(self.fakes / "uv", FAKE_UV)
        self.write(self.state / "skillsync.tpl", FAKE_SKILLSYNC)
        text = INSTALL.read_text(encoding="utf-8")
        patched = text.replace("return ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT)", "return $true")
        self.assertNotEqual(text, patched, "Test-Windows changed: update this test")
        self.patched = self.root / "install-patched.ps1"
        self.patched.write_text(patched, encoding="utf-8")

    @staticmethod
    def write(path, text):
        Path(path).write_text(text)
        os.chmod(path, 0o755)

    def env(self):
        return {"PATH": f"{self.fakes}:{self.realbin}", "HOME": str(self.home), "USERPROFILE": str(self.home),
                "FAKE_LOG": str(self.log), "FAKE_STATE": str(self.state), "FAKE_BIN": str(self.bin), "SKILLSYNC_TAG": "v9.9.9",
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "TMPDIR": str(self.root)}

    def run_script(self, args=(), script=None, patched=True, extra=None):
        env = self.env()
        env.update(extra or {})
        target = script or (self.patched if patched else INSTALL)
        return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(target), *args], env=env, capture_output=True, text=True,
                              timeout=120, stdin=subprocess.DEVNULL)

    def calls(self, prefix=""):
        return [c for c in self.log.read_text().splitlines() if c.startswith(prefix)]

    def test_refuses_non_windows_with_the_install_sh_hint(self):
        r = self.run_script(patched=False)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("install.ps1: error:", r.stderr)
        self.assertIn("install.sh", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_missing_git_exit_2_with_the_winget_hint(self):
        (self.fakes / "git").unlink()
        r = self.run_script()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("winget install --id Git.Git -e", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_full_flow_forwards_arguments_and_installs_completion(self):
        r = self.run_script(["--yes", "--org", "acme", "--match", "a b/**"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("uv tool install"), ["uv tool install --force git+https://github.com/BATUSystems/skillsync@v9.9.9"])
        sk = self.calls("skillsync")
        self.assertEqual(sk[-2:], ["skillsync completion install --auto", "skillsync setup --yes --org acme --match a b/**"])
        self.assertIn("install.ps1: done.", r.stdout)

    def test_rerun_is_safe(self):
        for _ in range(2):
            r = self.run_script()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.calls("uv tool install")), 2)

    def test_custom_spec_skips_the_version_check(self):
        r = self.run_script(extra={"SKILLSYNC_INSTALL_SPEC": "/x/skillsync.whl", "SS_VERSION": "0.0.1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("uv tool install"), ["uv tool install --force /x/skillsync.whl"])

    def test_version_mismatch_and_install_failure_exit_3(self):
        r = self.run_script(extra={"SS_VERSION": "1.2.3"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("does not match", r.stderr)
        self.assertEqual(self.calls("skillsync setup"), [])
        r = self.run_script(extra={"UVTOOL_FAIL": "1"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("uv tool install", r.stderr)

    def test_setup_exit_code_is_passed_through(self):
        for rc in (1, 2):
            with self.subTest(rc=rc):
                r = self.run_script(extra={"SS_SETUP_RC": str(rc)})
                self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
                self.assertNotIn("install.ps1: done.", r.stdout)

    def test_no_setup(self):
        r = self.run_script(["--yes"], extra={"SKILLSYNC_NO_SETUP": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("skillsync setup"), [])
        self.assertEqual(len(self.calls("uv tool install")), 1)

    def test_completion_failure_is_only_a_warning(self):
        r = self.run_script(extra={"SS_COMPLETION_RC": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("install.ps1: warning:", r.stderr)

    def test_foreign_skillsync_is_refused_unless_forced(self):
        self.write(self.fakes / "skillsync", FAKE_SKILLSYNC)
        r = self.run_script()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("was not installed by uv", r.stderr)
        self.assertEqual(self.calls("uv tool install"), [])
        r = self.run_script(extra={"SKILLSYNC_INSTALL_FORCE": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_uv_tool_skillsync_is_updated(self):
        self.write(self.fakes / "skillsync", FAKE_SKILLSYNC)
        (self.state / "tool").write_text("")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.calls("uv tool install")), 1)

    def test_running_servers_block_the_update_unless_stopped(self):
        self.write(self.fakes / "skillsync", FAKE_SKILLSYNC)
        (self.state / "tool").write_text("")
        r = self.run_script(extra={"SS_SERVER_ALIVE": "true"})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("servers stop --all", r.stderr)
        self.assertEqual(self.calls("uv tool install"), [])
        self.assertEqual(self.calls("skillsync servers stop"), [])
        r = self.run_script(extra={"SS_SERVER_ALIVE": "true", "SKILLSYNC_INSTALL_STOP_SERVERS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("skillsync servers stop"), ["skillsync servers stop --all"])
        r = self.run_script(extra={"SS_SERVER_ALIVE": "true", "SKILLSYNC_INSTALL_STOP_SERVERS": "1", "SS_STOP_RC": "1"})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_the_policy_variable_never_reaches_completion_or_setup_and_is_restored(self):
        r = self.run_script(["--yes"], extra={"PSExecutionPolicyPreference": "Bypass"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("policy-at-completion=<>", self.calls())
        self.assertIn("policy-at-setup=<>", self.calls())
        # restored for the rest of the process: a later `uv tool update-shell` sees nothing to check here, so prove it with the script block form
        r = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command",
             "$s = Get-Content -Raw -LiteralPath $env:PATCHED_SCRIPT; & ([scriptblock]::Create($s)) --yes; 'policy:' + $env:PSExecutionPolicyPreference"],
            env={**self.env(), "PSExecutionPolicyPreference": "Bypass", "PATCHED_SCRIPT": str(self.patched)},
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertIn("policy:Bypass", r.stdout, r.stdout + r.stderr)

    def test_tag_is_validated(self):
        for bad in ("9.9.9", "latest", "v1.2", "v1.2.3 --force", "v1.2.3-a b", "v1.2.3;x", "v1.2.3-$(x)", ""):
            if not bad:
                continue
            with self.subTest(tag=bad):
                r = self.run_script(extra={"SKILLSYNC_TAG": bad})
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("not a release tag", r.stderr)
                self.assertEqual(self.calls(), [])
        r = self.run_script(extra={"SKILLSYNC_TAG": "v9.9.9-rc1", "SKILLSYNC_INSTALL_SPEC": "/x.whl"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_servers_check_problems_are_warnings(self):
        self.write(self.fakes / "skillsync", FAKE_SKILLSYNC)
        (self.state / "tool").write_text("")
        for var in ("SS_SERVERS_FAIL", "SS_SERVERS_GARBAGE"):
            with self.subTest(var=var):
                r = self.run_script(extra={var: "1"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("warning:", r.stderr)
                self.assertIn("were not checked", r.stderr)

    def test_uv_failures_have_clear_messages(self):
        self.write(self.fakes / "skillsync", FAKE_SKILLSYNC)
        r = self.run_script(extra={"UV_DIR_FAIL": "1"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("'uv tool dir --bin' failed (exit code 6)", r.stderr)
        r = self.run_script(extra={"UV_LIST_FAIL": "1"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("'uv tool list' failed (exit code 5)", r.stderr)

    def test_update_shell_is_opt_in(self):
        # on a POSIX host there is no persisted user PATH, so Test-UserPath reports the directory as missing
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("not in your user PATH", r.stdout)
        self.assertEqual(self.calls("uv tool update-shell"), [])
        r = self.run_script(extra={"SKILLSYNC_INSTALL_UPDATE_SHELL": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("uv tool update-shell"), ["uv tool update-shell"])
        self.assertNotIn("not in your user PATH", r.stdout)
        r = self.run_script(extra={"SKILLSYNC_INSTALL_UPDATE_SHELL": "1", "UV_UPDATE_SHELL_RC": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("'uv tool update-shell' failed", r.stderr)

    # M2: the branch "uv is missing" with a fake installer served from a file (SKILLSYNC_UV_INSTALLER_URL, tests only)
    def uv_missing(self, installer=None):
        (self.fakes / "uv").unlink(missing_ok=True)
        shutil.rmtree(self.home / ".local", ignore_errors=True)
        self.write(self.state / "uv.tpl", FAKE_UV)
        script = self.root / "uv-install.ps1"
        script.write_text(installer if installer is not None else (
            "$d = Join-Path $env:HOME '.local/bin'\n"
            "New-Item -ItemType Directory -Force $d | Out-Null\n"
            "Copy-Item $env:UV_TEMPLATE (Join-Path $d 'uv')\n"
            "& chmod +x (Join-Path $d 'uv')\n"
            "Add-Content -Path $env:FAKE_LOG -Value 'uv-installer-ran'\n"
            "exit ([int]$env:UVINSTALL_RC)\n"), encoding="utf-8")
        return {"SKILLSYNC_UV_INSTALLER_URL": script.as_uri(), "SKILLSYNC_INSTALL_TESTING": "1", "UV_TEMPLATE": str(self.state / "uv.tpl")}

    def leftovers(self):
        return [p for p in self.root.iterdir() if p.name.startswith("skillsync-install-")]

    def test_uv_missing_is_installed_from_a_downloaded_file_in_a_child_process(self):
        extra = self.uv_missing()
        r = self.run_script(["--yes"], extra=extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("uv not found", r.stdout)
        self.assertEqual(self.calls("uv-installer-ran"), ["uv-installer-ran"])
        self.assertTrue((self.home / ".local/bin/uv").exists())
        self.assertEqual(len(self.calls("uv tool install")), 1)
        self.assertEqual(self.leftovers(), [], "the temporary directory must be removed")
        r = self.run_script(extra=extra)  # second run: uv is on PATH now only through ~/.local/bin; it is found again, not installed again
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls("uv-installer-ran"), ["uv-installer-ran"], "uv must not be installed twice")

    def test_uv_installer_failures_exit_3_and_clean_up(self):
        extra = self.uv_missing()
        r = self.run_script(extra={**extra, "UVINSTALL_RC": "1"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("the uv installer failed", r.stderr)
        self.assertEqual(self.leftovers(), [])
        shutil.rmtree(self.home / ".local", ignore_errors=True)
        r = self.run_script(extra={**extra, "SKILLSYNC_UV_INSTALLER_URL": (self.root / "missing.ps1").as_uri()})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("could not download the uv installer", r.stderr)
        self.assertEqual(self.leftovers(), [])
        extra = self.uv_missing("exit 0\n")  # the installer succeeds but leaves no uv
        r = self.run_script(extra=extra)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("not on PATH", r.stderr)
        self.assertEqual(self.calls("uv tool install"), [])

    def test_uv_installer_url_override_is_restricted(self):
        (self.fakes / "uv").unlink()
        for url, extra in (("http://example.invalid/install.ps1", {}), ("file:///tmp/x.ps1", {}), ("ftp://example.invalid/x", {"SKILLSYNC_INSTALL_TESTING": "1"})):
            with self.subTest(url=url):
                r = self.run_script(extra={"SKILLSYNC_UV_INSTALLER_URL": url, **extra})
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("must be an https://", r.stderr)
                self.assertEqual(self.calls(), [])

    def test_download_is_refused_unless_the_final_scheme_is_https(self):
        # fail-closed: an http final address and an unknown one both end with exit 3 and run nothing
        fake = ("function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, [switch]$PassThru, $ErrorAction)\n"
                "  Set-Content -LiteralPath $OutFile -Value 'Add-Content -Path $env:FAKE_LOG -Value uv-installer-ran'\n"
                "  [pscustomobject]@{ BaseResponse = $env:FAKE_BASE_RESPONSE_KIND } }\n")
        text = self.patched.read_text(encoding="utf-8")
        marker = "Invoke-SkillsyncInstall -SetupArgs $args\n"
        self.assertIn(marker, text)
        self.patched.write_text(text.replace(marker, fake.replace("BaseResponse = $env:FAKE_BASE_RESPONSE_KIND",
                                "BaseResponse = $(switch ($env:FAKE_KIND) { 'http' { [pscustomobject]@{ ResponseUri = [uri]'http://example.invalid/x' } } "
                                "'https' { [pscustomobject]@{ ResponseUri = [uri]'https://example.invalid/x' } } default { [pscustomobject]@{} } })") + marker, 1),
                                encoding="utf-8")
        (self.fakes / "uv").unlink()
        url = {"SKILLSYNC_UV_INSTALLER_URL": "https://example.invalid/install.ps1"}
        for kind in ("http", "unknown"):
            with self.subTest(kind=kind):
                r = self.run_script(extra={**url, "FAKE_KIND": kind})
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("did not come from https", r.stderr)
                self.assertEqual(self.calls("uv-installer-ran"), [])
                self.assertEqual(self.leftovers(), [])

    def test_the_documented_one_liner_returns_the_exit_code(self):
        # the exact form of the header (with the local file instead of irm), run through `pwsh -Command`: the outer PowerShell must not expand it
        line = [l for l in INSTALL.read_text(encoding="utf-8").splitlines() if "| iex; exit" in l][0]
        command = re.search(r'-c "(.*)"', line).group(1)
        command = re.sub(r"irm \S+install\.ps1", "Get-Content -Raw -LiteralPath $env:PATCHED_SCRIPT", command)
        self.assertIn("exit (Get-Variable LASTEXITCODE -ValueOnly)", command)
        r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
                           env={**self.env(), "PATCHED_SCRIPT": str(self.patched), "SKILLSYNC_TAG": "v9.9.9", "SS_SETUP_RC": "2"},
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_uv_dirs_are_appended_to_path_not_prepended(self):
        text = INSTALL.read_text(encoding="utf-8")
        self.assertIn("Add-ToPath $d -Append", text)

    def test_scriptblock_form_leaves_the_code_in_lastexitcode_without_exit(self):
        r = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command",
             "$s = Get-Content -Raw -LiteralPath $env:PATCHED_SCRIPT; & ([scriptblock]::Create($s)) --yes; 'after:' + $LASTEXITCODE"],
            env={"PATH": f"{self.fakes}:{self.realbin}", "HOME": str(self.home), "USERPROFILE": str(self.home),
                 "FAKE_LOG": str(self.log), "FAKE_STATE": str(self.state), "FAKE_BIN": str(self.bin), "SKILLSYNC_TAG": "v9.9.9",
                 "SS_SETUP_RC": "2", "PATCHED_SCRIPT": str(self.patched)},
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertIn("after:2", r.stdout, r.stdout + r.stderr)
        self.assertEqual(self.calls("skillsync setup"), ["skillsync setup --yes"])


if __name__ == "__main__":
    unittest.main()

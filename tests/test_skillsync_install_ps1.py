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
  "tool list") [ -f "$FAKE_STATE/tool" ] && echo "skillsync v9.9.9"; exit 0;;
  "tool dir") echo "$FAKE_BIN"; exit 0;;
  "tool install") [ -n "$UVTOOL_FAIL" ] && exit 1; cp "$FAKE_STATE/skillsync.tpl" "$FAKE_BIN/skillsync"; chmod +x "$FAKE_BIN/skillsync"; : > "$FAKE_STATE/tool"; exit 0;;
  "tool update-shell") exit 0;;
esac
exit 0
"""
FAKE_SKILLSYNC = """#!/bin/sh
echo "skillsync $*" >> "$FAKE_LOG"
case "$1" in
  --version) echo "skillsync ${SS_VERSION:-9.9.9}"; exit 0;;
  servers) if [ "$2" = list ]; then echo "{\\"servers\\":[{\\"alive\\":${SS_SERVER_ALIVE:-false}}]}"; exit 0; fi; exit ${SS_STOP_RC:-0};;
  completion) exit ${SS_COMPLETION_RC:-0};;
  setup) exit ${SS_SETUP_RC:-0};;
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
        for tool in ("sh", "cp", "chmod", "cat", "touch", "env", "uname", "dirname", "mkdir", "rm", "echo"):  # no real git or uv on PATH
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

    def run_script(self, args=(), script=None, patched=True, extra=None):
        env = {"PATH": f"{self.fakes}:{self.realbin}", "HOME": str(self.home), "USERPROFILE": str(self.home),
               "FAKE_LOG": str(self.log), "FAKE_STATE": str(self.state), "FAKE_BIN": str(self.bin), "SKILLSYNC_TAG": "v9.9.9",
               "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "TMPDIR": str(self.root)}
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

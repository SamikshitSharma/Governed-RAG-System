"""Windows launcher contract: Hosted rejection before side effects, a working Status/Stop lifecycle,
and loopback proxy bypass that never leaks into the hosting PowerShell process."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "local-workspace.ps1"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
# Every PowerShell edition present: Windows PowerShell 5.1 and, where installed, PowerShell 7.
SHELLS = [shell for shell in (shutil.which("powershell"), shutil.which("pwsh")) if shell]
RETIRED = "Hosted inference is retired for this launcher."


class LauncherSandbox(unittest.TestCase):
    def setUp(self):
        # Run a copy so any statement after the guard could only touch this sandbox.
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        scripts = self.root / "repo" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(SCRIPT, scripts / SCRIPT.name)
        self.script = scripts / SCRIPT.name
        self.runtime = self.root / ".operation-05-runtime"

    def listen(self, *ports):
        process = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-I", "-c", STUB,
                                    *map(str, ports)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        line = process.stdout.readline().split()
        if not line:
            self.skipTest("Loopback port unavailable: " + process.stderr.read().strip()[-120:])
        return process, int(line[0]), [int(port) for port in line[1:]]

    def launch(self, *arguments):
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-File", str(self.script), *arguments],
                              capture_output=True, text=True, timeout=60, cwd=self.root)


@unittest.skipUnless(SHELL, "PowerShell is required for the Windows launcher contract.")
class LauncherHostedGuard(LauncherSandbox):
    def test_hosted_switch_is_rejected_before_any_action(self):
        for action in ("Start", "Stop", "Status", "Renew", "Build"):
            for profile in ("Demo", "Original"):
                with self.subTest(action=action, profile=profile):
                    result = self.launch("-Action", action, "-Profile", profile, "-Hosted")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(RETIRED, result.stderr + result.stdout)
                    self.assertFalse(self.runtime.exists(), "The launcher created runtime state.")
                    self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["repo"])

    def test_sandbox_detects_execution_past_the_guard(self):
        # Negative control: without the switch, Renew reaches profile creation and then
        # fails on the sandbox's missing interpreter, so the assertions above are meaningful.
        result = self.launch("-Action", "Renew", "-Profile", "Demo")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(RETIRED, result.stderr + result.stdout)
        self.assertTrue((self.runtime / "demo").is_dir())


# Stdlib loopback stub: the listening PID is this interpreter, not a venv redirector.
STUB = """
import http.server, json, os, sys, threading
class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok"}).encode()
        self.send_response(self.server.code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
servers = []
for spec in sys.argv[1:]:
    port, _, code = spec.partition(":")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", int(port)), Health)
    server.code = int(code or 200)
    servers.append(server)
for server in servers:
    threading.Thread(target=server.serve_forever, daemon=True).start()
print(os.getpid(), *[server.server_address[1] for server in servers], flush=True)
threading.Event().wait()
"""


@unittest.skipUnless(SHELL, "PowerShell is required for the Windows launcher contract.")
class LauncherLifecycleOnThisShell(LauncherSandbox):
    """Status and Stop must work on the shell the operator actually has (Windows PowerShell 5.1)."""

    def started(self, pid):
        result = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command",
                                 f"(Get-Process -Id {pid}).StartTime.ToUniversalTime().Ticks"],
                                capture_output=True, text=True, timeout=30)
        return result.stdout.strip()

    def record(self, entries):
        profile = self.runtime / "demo"
        profile.mkdir(parents=True)
        (profile / "listeners.json").write_text(json.dumps(entries), encoding="utf-8")

    def test_stop_terminates_only_the_recorded_owned_listener(self):
        owned, owned_pid, (owned_port,) = self.listen(0)
        decoy, decoy_pid, (decoy_port,) = self.listen(0)
        self.record([{"port": owned_port, "id": owned_pid, "started": self.started(owned_pid)},
                     # Same PID and port, wrong start time: a recycled PID must survive.
                     {"port": decoy_port, "id": decoy_pid, "started": "1"}])
        result = self.launch("-Action", "Stop", "-Profile", "Demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(owned.wait(timeout=15), owned.returncode)
        self.assertIsNone(decoy.poll(), "Stop terminated a listener whose start time did not match.")

    def test_stop_accepts_a_single_recorded_listener(self):
        owned, owned_pid, (owned_port,) = self.listen(0)
        self.record([{"port": owned_port, "id": owned_pid, "started": self.started(owned_pid)}])
        result = self.launch("-Action", "Stop", "-Profile", "Demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        owned.wait(timeout=15)

    def test_status_health_checks_succeed_against_healthy_listeners(self):
        self.listen(8002, 3002)
        result = self.launch("-Action", "Status", "-Profile", "Demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("127.0.0.1:8002 reports ok", result.stdout)
        self.assertIn("127.0.0.1:3002 reports ok", result.stdout)
        self.assertFalse(self.runtime.exists(), "Status created runtime state.")


# Runs the launcher inside one long-lived host, as an operator's interactive session would, with a
# sentinel default proxy that never bypasses anything (loopback included) and points at a dead port.
PROXY_PROBE = r"""
param([string]$Script, [string]$Action, [switch]$Hosted, [switch]$Control)
Add-Type -TypeDefinition @'
using System;
using System.Net;
public sealed class SentinelProxy : IWebProxy {
    public int Uses;
    public ICredentials Credentials { get; set; }
    public Uri GetProxy(Uri destination) { Uses++; return new Uri("http://127.0.0.1:9"); }
    public bool IsBypassed(Uri host) { return false; }
}
'@
$sentinel = New-Object SentinelProxy
[System.Net.WebRequest]::DefaultWebProxy = $sentinel
$location = (Get-Location).Path
$arguments = @{ Action = $Action; Profile = 'Demo' }
if ($Hosted) { $arguments.Hosted = $true }
$failure = $null
$output = try { & $Script @arguments 2>&1 | Out-String } catch { $failure = $_.Exception.Message }
$controlResult = $null
if ($Control) {
    # Positive control: a non-loopback request is handed to the sentinel, which sends it to the dead
    # local port. The reserved .invalid name is never resolved because the proxy receives it.
    try { Invoke-RestMethod "http://proxy-control.invalid/" -TimeoutSec 5 | Out-Null; $controlResult = 'reached' }
    catch { $controlResult = 'blocked' }
}
[pscustomobject]@{
    output = "$output"; failure = $failure; control = $controlResult; uses = $sentinel.Uses
    restored = [object]::ReferenceEquals([System.Net.WebRequest]::DefaultWebProxy, $sentinel)
    nativeNoProxy = (Get-Command Invoke-RestMethod).Parameters.ContainsKey('NoProxy')
} | ConvertTo-Json -Compress
"""


@unittest.skipUnless(SHELLS, "PowerShell is required for the Windows launcher contract.")
class LauncherProxyIsolation(LauncherSandbox):
    """The loopback proxy bypass applies to the health request only, on every exit path."""

    def probe(self, shell, action, *, hosted=False, control=False):
        probe = self.root / "proxy-probe.ps1"
        probe.write_text(PROXY_PROBE, encoding="utf-8")
        command = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(probe),
                   "-Script", str(self.script), "-Action", action]
        if hosted:
            command.append("-Hosted")
        if control:
            command.append("-Control")
        result = subprocess.run(command, capture_output=True, text=True, timeout=90, cwd=self.root)
        lines = result.stdout.strip().splitlines()
        self.assertTrue(lines, result.stderr)
        return json.loads(lines[-1])

    def test_successful_health_checks_avoid_and_preserve_the_session_proxy(self):
        self.listen(8002, 3002)
        for shell in SHELLS:
            with self.subTest(shell=Path(shell).name):
                native = self.probe(shell, "Stop")["nativeNoProxy"]
                # The control only runs where the default proxy governs Invoke-RestMethod (5.1), so
                # PowerShell 7 never attempts name resolution for the reserved control host.
                report = self.probe(shell, "Status", control=not native)
                self.assertIsNone(report["failure"])
                self.assertIn("127.0.0.1:8002 reports ok", report["output"])
                self.assertIn("127.0.0.1:3002 reports ok", report["output"])
                self.assertTrue(report["restored"], "The launcher replaced the session's default proxy.")
                if not native:
                    # The installed sentinel is live (the control reached it and was refused), yet the
                    # launcher's loopback health requests succeeded without ever consulting it.
                    self.assertEqual(report["control"], "blocked")
                    self.assertEqual(report["uses"], 1, "Only the control request may use the sentinel.")

    def test_failed_health_checks_still_restore_the_session_proxy(self):
        self.listen(8002, "3002:500")
        for shell in SHELLS:
            with self.subTest(shell=Path(shell).name):
                report = self.probe(shell, "Status")
                self.assertIn("127.0.0.1:8002 reports ok", report["output"])
                self.assertIn("127.0.0.1:3002 is listening but the health check failed", report["output"])
                self.assertTrue(report["restored"], "A failed health check left the bypass in place.")

    def test_actions_without_health_checks_leave_the_session_proxy_untouched(self):
        for shell in SHELLS:
            for action, hosted in (("Stop", False), ("Renew", False), ("Build", True), ("Start", True)):
                with self.subTest(shell=Path(shell).name, action=action, hosted=hosted):
                    report = self.probe(shell, action, hosted=hosted)
                    self.assertTrue(report["restored"], f"{action} replaced the session's default proxy.")
                    self.assertEqual(report["uses"], 0)
                    if hosted:
                        self.assertIn(RETIRED, report["failure"] or "")


if __name__ == "__main__":
    unittest.main()

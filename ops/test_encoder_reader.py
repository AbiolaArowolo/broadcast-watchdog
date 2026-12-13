# File:         test_encoder_reader.py
# Purpose:      Tests of the encoder reader both studio PC senders carry (the unpublished design notes part 8): the region is identical in both scripts, both put the report in the
#               heartbeat safely, the PowerShell tests pass, and the REAL read (Digest login over HTTP) works against a stand-in encoder: the numbers survive the masking and mean the same
#               to the listener as the unmasked reply, a wrong login or a dead, broken, huge or not-a-status answer is an honest failure, only one path is ever asked, the password never
#               travels in the clear, and the reading runs in the background and never holds the heartbeat up.
# Inputs:       The two sender scripts, PowerShell (skipped, loudly, where it is not available), a stand-in encoder on the loopback address, the masked real replies. Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: edge/main/insta_heartbeat_sender.ps1, edge/backup-server/admax_heartbeat_sender.ps1, edge/tests/Test-EncoderReader.ps1; core-listener/app/encoder_feed.py; ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_reader.py"""
import importlib
import json
import re
import shutil
import socket
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402

feed = importlib.import_module("app.encoder_feed")
REPO = Path(__file__).resolve().parent.parent
MAIN = REPO / "edge" / "main" / "insta_heartbeat_sender.ps1"
BACKUP = REPO / "edge" / "backup-server" / "admax_heartbeat_sender.ps1"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
SENDERS = (MAIN, BACKUP)
needs_powershell = unittest.skipUnless(POWERSHELL, "PowerShell is not available here, so the encoder reader cannot be run (this is a skip, and CI runs it on Windows)")


def region(path: Path) -> str:
    found = re.search(r"#region encoder-reader.*?#endregion encoder-reader", path.read_text(encoding="utf-8"), re.S)
    assert found, f"{path.name} has no encoder-reader region"
    return found.group(0)


def powershell(script: str, timeout: int = 90) -> str:
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True, timeout=timeout, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError(f"PowerShell failed: {done.stderr[-600:]}{done.stdout[-300:]}")
    return done.stdout


def read(port, user="admin", password="admin", ip="127.0.0.1", timeout_ms=3000, sender=MAIN) -> dict:
    out = powershell(f'. "{sender}"; $r = Read-EncoderStatus -Ip "{ip}" -User "{user}" -Password "{password}" -Port {port} -TimeoutMs {timeout_ms}; $r | ConvertTo-Json -Compress')
    return json.loads(out)


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---- 1. What is in the scripts ----------------------------------------------------------------------------------------------------------------------
class ScriptTests(unittest.TestCase):
    def test_both_senders_carry_identical_encoder_reader_code(self):
        self.assertEqual(region(MAIN), region(BACKUP))

    def test_both_senders_have_the_settings_and_they_are_on_by_default_but_do_nothing_without_a_login_file(self):
        for path in SENDERS:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path.name):
                self.assertIn("[bool]$EncoderMonitor = $true", text)
                self.assertIn('[string]$EncoderLoginFile = "C:\\ClarixWatchdog\\edge\\encoder.login"', text)
                self.assertIn("[int]$EncoderPollSeconds = 5", text)
                self.assertIn("Read-EncoderLogin -Path $EncoderLoginFile", text)

    def test_the_report_goes_into_the_heartbeat_inside_its_own_error_handler_before_the_body_is_made(self):
        for path in SENDERS:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path.name):
                block = re.search(r"if \(\$EncoderMonitor -and \$null -ne \$EncoderLogin\) \{.*?\n            \}", text, re.S)
                self.assertIsNotNone(block, "the encoder block in the heartbeat loop")
                self.assertIn("try {", block.group(0))
                self.assertIn("catch {", block.group(0))
                self.assertIn("$fields.encoder_status = ", block.group(0))
                self.assertLess(text.index("$fields.encoder_status = "), text.index("$payload = $fields | ConvertTo-Json"))

    def test_it_only_ever_asks_the_four_fixed_encoders_and_only_the_one_path(self):
        code = region(MAIN)
        for address in ("192.168.7.166", "192.168.7.167", "192.168.7.168", "192.168.7.169"):
            self.assertIn(address, code)
        self.assertEqual(sorted(set(re.findall(r"/(?:get|set|reboot)_?\w*", code))), ["/get_status"])
        self.assertNotIn("/reboot", code)
        self.assertNotIn("set_", code.replace("Set-", ""))

    def test_the_password_is_never_written_to_the_log(self):
        code = region(MAIN)
        self.assertEqual(re.findall(r"Write-Log[^\n]*\$\w*[Pp]ass", code), [])


# ---- 2. The PowerShell tests ----------------------------------------------------------------------------------------------------------------------
@needs_powershell
class PowerShellTests(unittest.TestCase):
    def test_the_digest_login_the_masking_the_login_file_and_the_report_rules_all_pass(self):
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO / "edge" / "tests" / "Test-EncoderReader.ps1")], capture_output=True, text=True, timeout=300, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-500:])
        self.assertIn("ALL PASSED", done.stdout)
        self.assertNotIn("FAIL:", done.stdout)


# ---- 3. The real read, against a stand-in encoder ----------------------------------------------------------------------------------------------------
@needs_powershell
class RealReadTests(unittest.TestCase):
    def setUp(self):
        self.encoder = fx.StandInEncoder(status_xml=fx.status_xml("site_c"))
        self.addCleanup(self.encoder.close)

    def test_a_good_login_gives_a_reading_the_listener_understands_exactly_like_the_unmasked_one(self):
        for sender in SENDERS:
            with self.subTest(sender.name):
                result = read(self.encoder.port, sender=sender)
                self.assertEqual((result["ok"], result["reason"]), (True, ""))
                theirs = feed.analyse("site_c", feed.parse_status(result["xml"]))
                ours = feed.analyse("site_c", feed.parse_status(fx.status_xml("site_c")))
                for field in ("streams", "inputs", "problems", "zixi", "headline", "device", "hidden_streams", "level"):
                    self.assertEqual(theirs[field], ours[field], field)
                self.assertLess(len(result["xml"]), 12000)

    def test_only_the_status_path_is_asked_first_without_a_login_then_with_it_for_the_very_same_address(self):
        read(self.encoder.port)
        paths = [path for path, _ in self.encoder.requests]
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertRegex(path, r"^/get_status\?_=\d{13}$")
        self.assertEqual(paths[0], paths[1])
        self.assertNotIn("Authorization", self.encoder.requests[0][1])
        self.assertTrue(self.encoder.requests[1][1]["Authorization"].startswith("Digest "))
        self.assertEqual(self.encoder.restarts, [])

    def test_the_password_never_travels_in_the_clear(self):
        odd_word = "an-unusual-login-word"
        encoder = fx.StandInEncoder(password=odd_word, status_xml=fx.status_xml("usa_roku"))
        self.addCleanup(encoder.close)
        self.assertTrue(read(encoder.port, password=odd_word)["ok"])
        for path, headers in encoder.requests:
            self.assertNotIn(odd_word, path + " ".join(headers.values()))

    def test_a_wrong_login_is_said_as_such_and_asked_once(self):
        result = read(self.encoder.port, password="wrong")
        self.assertEqual((result["ok"], result["reason"], result["xml"]), (False, "login refused", ""))
        self.assertEqual(self.encoder.logins_refused, 1)

    def test_an_encoder_that_is_not_there_is_unreachable_and_quickly(self):
        result = read(closed_port())
        self.assertEqual((result["ok"], result["reason"]), (False, "unreachable"))

    def test_an_error_a_huge_reply_and_a_reply_that_is_not_a_status_page_are_honest_failures(self):
        self.encoder.status_code = 500
        self.assertEqual(read(self.encoder.port)["reason"], "HTTP 500")
        self.encoder.status_code, self.encoder.status_xml = 200, "<status>" + "<x>1</x>" * 80000 + "</status>"
        self.assertEqual(read(self.encoder.port)["reason"], "reply too large")
        self.encoder.status_xml = "<html>please log in</html>"
        self.assertEqual(read(self.encoder.port)["reason"], "not a status page")

    def test_a_stream_key_in_the_reply_never_comes_back(self):
        made_up = "abcd1234efgh5678ijkl"                                   # a stand-in for a stream key, made up for this test
        self.encoder.status_xml = fx.status_xml("site_c").replace("KEY-MASKED", made_up)
        result = read(self.encoder.port)
        self.assertTrue(result["ok"])
        self.assertNotIn(made_up, result["xml"])


# ---- 4. It never holds the heartbeat up -------------------------------------------------------------------------------------------------------------
@needs_powershell
class NeverBlocksTests(unittest.TestCase):
    def test_a_slow_encoder_is_read_in_the_background_and_the_first_report_call_returns_at_once(self):
        encoder = fx.StandInEncoder(status_xml=fx.status_xml("usa_roku"), delay=2.0)
        self.addCleanup(encoder.close)
        script = f'''. "{MAIN}"
$script:EncoderUnits = [ordered]@{{ usa_roku = "127.0.0.1" }}
$login = @{{ user = "admin"; password = "admin" }}
$watch = [Diagnostics.Stopwatch]::StartNew()
$first = Get-EncoderStatusReport -Login $login -MonoSeconds (Get-MonotonicSeconds) -PollSeconds 5 -Port {encoder.port} -TimeoutMs 6000
$firstMs = $watch.ElapsedMilliseconds
$found = $null
for ($i = 0; $i -lt 60 -and $null -eq $found; $i++) {{ Start-Sleep -Milliseconds 250; $found = Get-EncoderStatusReport -Login $login -MonoSeconds (Get-MonotonicSeconds) -PollSeconds 5 -Port {encoder.port} -TimeoutMs 6000 }}
@{{ first_ms = $firstMs; first_is_null = ($null -eq $first); waited_ms = $watch.ElapsedMilliseconds; ok = $found.units.usa_roku.ok; n = $found.units.usa_roku.n; xml_has_status = $found.units.usa_roku.xml.Contains("<status") }} | ConvertTo-Json -Compress'''
        result = json.loads(powershell(script, timeout=120))
        self.assertLess(result["first_ms"], 1500, "the first call must not wait for the encoder")
        self.assertTrue(result["first_is_null"])
        self.assertGreaterEqual(result["waited_ms"], 1800)                                   # the encoder really was slow
        self.assertEqual((result["ok"], result["n"], result["xml_has_status"]), (True, 1, True))

    def test_a_dead_encoder_costs_the_heartbeat_nothing_and_is_reported_as_a_failure_when_it_is_known(self):
        dead = closed_port()
        script = f'''. "{MAIN}"
$script:EncoderUnits = [ordered]@{{ site_c = "127.0.0.1" }}
$login = @{{ user = "admin"; password = "admin" }}
$watch = [Diagnostics.Stopwatch]::StartNew()
$first = Get-EncoderStatusReport -Login $login -MonoSeconds (Get-MonotonicSeconds) -PollSeconds 5 -Port {dead} -TimeoutMs 2000
$ms = $watch.ElapsedMilliseconds
$found = $null
for ($i = 0; $i -lt 40 -and $null -eq $found; $i++) {{ Start-Sleep -Milliseconds 250; $found = Get-EncoderStatusReport -Login $login -MonoSeconds (Get-MonotonicSeconds) -PollSeconds 5 -Port {dead} -TimeoutMs 2000 }}
@{{ first_ms = $ms; ok = $found.units.site_c.ok; reason = $found.units.site_c.reason }} | ConvertTo-Json -Compress'''
        result = json.loads(powershell(script, timeout=120))
        self.assertLess(result["first_ms"], 1500)
        self.assertEqual((result["ok"], result["reason"]), (False, "unreachable"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

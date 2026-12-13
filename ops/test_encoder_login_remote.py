# File:         test_encoder_login_remote.py
# Purpose:      Tests of ops/encoder_login_remote.py, the helper that runs ON CORE and puts the encoder login file on one studio PC (MAIN or BACKUP-SERVER), so the encoder reader of the
#               sender (the unpublished design notes part 8) can switch on there. The two things that must never happen are tested hardest: the login must never appear in anything that
#               is printed or logged (not even in an error), and the file must be readable by exactly the people who can read the sender's own token file. The format is proven against the
#               sender's own reader in real PowerShell, and the written file is proven in real PowerShell with a copied ACL.
# Inputs:       The helper module, PowerShell (skipped, loudly, where it is not available), a fake WinRM session. Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: ops/encoder_login_remote.py, edge/main/insta_heartbeat_sender.ps1 (its Read-EncoderLogin).
"""Run: python ops/test_encoder_login_remote.py"""
import base64
import contextlib
import importlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures  # noqa: E402,F401 -- puts the listener's app folder on the path
remote = importlib.import_module("encoder_login_remote")

REPO = Path(__file__).resolve().parent.parent
MAIN_SENDER = REPO / "edge" / "main" / "insta_heartbeat_sender.ps1"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
needs_powershell = unittest.skipUnless(POWERSHELL, "PowerShell is not available here, so the real PowerShell checks are skipped (CI runs them on Windows)")
USER, PASSWORD = "operator7", "pa:ss-w0rd-Z9"           # made up for these tests
ENV_TEXT = f"OTHER=1\nWATCHDOG_ENCODER_USER={USER}\nWATCHDOG_ENCODER_PASSWORD={PASSWORD}\n"


def powershell(script: str, timeout: int = 90) -> str:
    # The CI runner starts this from a PowerShell 7 shell whose PSModulePath names PowerShell 7's own modules; Windows PowerShell 5.1 then cannot load Get-Acl ("the module could not be
    # loaded"). Starting it without that variable gives it its own default module folders, which is also what the studio PCs have.
    clean = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True, timeout=timeout, encoding="utf-8", env=clean)
    if done.returncode != 0:
        raise AssertionError(f"PowerShell failed: {done.stderr[-500:]}{done.stdout[-300:]}")
    return done.stdout


# ---- 1. Taking the login out of Core's settings ------------------------------------------------------------------------------------------------------------------
class LoginFromSettingsTests(unittest.TestCase):
    def test_both_values_are_read_from_the_settings_text(self):
        self.assertEqual(remote.login_from_settings(ENV_TEXT), (USER, PASSWORD))

    def test_a_missing_or_empty_value_is_refused_without_repeating_anything(self):
        for text in ("", "WATCHDOG_ENCODER_USER=a\n", "WATCHDOG_ENCODER_PASSWORD=b\n", "WATCHDOG_ENCODER_USER=\nWATCHDOG_ENCODER_PASSWORD=\n"):
            with self.subTest(text=text), self.assertRaises(remote.LoginProblem):
                remote.login_from_settings(text)

    def test_a_user_with_a_colon_is_refused_because_the_sender_splits_at_the_first_colon(self):
        with self.assertRaises(remote.LoginProblem):
            remote.login_from_settings("WATCHDOG_ENCODER_USER=a:b\nWATCHDOG_ENCODER_PASSWORD=" + PASSWORD + "\n")

    def test_a_password_with_a_colon_is_fine(self):
        self.assertEqual(remote.login_from_settings(ENV_TEXT)[1], PASSWORD)

    def test_an_oversized_value_is_refused_and_the_sentence_never_holds_a_value(self):
        long_user = "u" * 200
        with self.assertRaises(remote.LoginProblem) as caught:
            remote.login_from_settings(f"WATCHDOG_ENCODER_USER={long_user}\nWATCHDOG_ENCODER_PASSWORD={PASSWORD}\n")
        self.assertNotIn(long_user, str(caught.exception))
        self.assertNotIn(PASSWORD, str(caught.exception))


# ---- 2. The file and the PowerShell that writes it ----------------------------------------------------------------------------------------------------------------
class FileTests(unittest.TestCase):
    def test_the_file_is_one_line_user_colon_password(self):
        self.assertEqual(remote.login_file_bytes(USER, PASSWORD), f"{USER}:{PASSWORD}\r\n".encode("utf-8"))

    @needs_powershell
    def test_the_senders_own_reader_reads_it_back_exactly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "encoder.login"
            path.write_bytes(remote.login_file_bytes(USER, PASSWORD))
            out = powershell(f'. "{MAIN_SENDER}"; $l = Read-EncoderLogin -Path "{path}"; $l.user; $l.password')
            self.assertEqual(out.split(), [USER, PASSWORD])

    def test_the_write_script_carries_the_login_only_as_base64_and_never_in_clear(self):
        script = remote.ps_write_script(remote.login_file_bytes(USER, PASSWORD))
        self.assertNotIn(PASSWORD, script)
        self.assertNotIn(USER + ":", script)
        self.assertIn(base64.b64encode(remote.login_file_bytes(USER, PASSWORD)).decode("ascii"), script)

    @needs_powershell
    def test_the_written_file_has_the_bytes_and_exactly_the_access_of_the_token_file(self):
        with tempfile.TemporaryDirectory() as folder:
            token, login = Path(folder) / "watchdog.token", Path(folder) / "encoder.login"
            token.write_text("made-up-token", encoding="ascii")
            script = remote.ps_write_script(remote.login_file_bytes(USER, PASSWORD), login_path=str(login), token_path=str(token))
            powershell(script)
            self.assertEqual(login.read_bytes(), remote.login_file_bytes(USER, PASSWORD))
            self.assertFalse(Path(str(login) + ".tmp").exists())                                      # the temporary file is gone
            # The permission entries must be the same ones; only the "inherited from the folder" marker in front of them may differ, and that is the folder's, not the token file's.
            same = powershell(f'$a = (Get-Acl -LiteralPath "{token}").GetSecurityDescriptorSddlForm("Access"); $b = (Get-Acl -LiteralPath "{login}").GetSecurityDescriptorSddlForm("Access"); '
                              '$a.Substring($a.IndexOf("(")) -eq $b.Substring($b.IndexOf("("))').strip()
            self.assertEqual(same, "True")

    def test_the_remove_script_names_only_the_login_file(self):
        script = remote.ps_remove_script()
        self.assertIn(remote.LOGIN_PATH, script)
        self.assertNotIn("Recurse", script)
        self.assertEqual(script.count("Remove-Item"), 1)


# ---- 3. The login never appears in anything printed ---------------------------------------------------------------------------------------------------------------
class NothingLeaksTests(unittest.TestCase):
    def test_scrub_removes_the_login_in_every_form_it_could_take(self):
        text = f"error near {PASSWORD} and {USER}:{PASSWORD} and {base64.b64encode(remote.login_file_bytes(USER, PASSWORD)).decode()} and {base64.b64encode(PASSWORD.encode()).decode()}"
        clean = remote.scrub(text, [(USER, PASSWORD)])
        for secret in (PASSWORD, base64.b64encode(remote.login_file_bytes(USER, PASSWORD)).decode(), base64.b64encode(PASSWORD.encode()).decode()):
            self.assertNotIn(secret, clean)

    def test_a_full_install_with_a_failing_session_prints_nothing_with_the_login_in_it(self):
        class Result:
            def __init__(self, ok):
                self.status_code, self.std_out, self.std_err = (0 if ok else 1), b"SenderHasReader=True\n", ("boom while writing " + PASSWORD + " " + base64.b64encode(remote.login_file_bytes(USER, PASSWORD)).decode()).encode()

        class FailingSession:
            def __init__(self):
                self.scripts = []

            def run_ps(self, script):
                self.scripts.append(script)
                return Result("Remove-Item" in script or "SenderHasReader" in script)

        session = FailingSession()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = remote.run_action("install", "BACKUP-SERVER", env_text=ENV_TEXT, make_session=lambda target: session, listener_row=lambda source: None)
        self.assertNotEqual(code, 0)                                                       # a failed write is a failure
        for printed in (out.getvalue(), err.getvalue()):
            self.assertNotIn(PASSWORD, printed)
            self.assertNotIn(base64.b64encode(remote.login_file_bytes(USER, PASSWORD)).decode(), printed)

    def test_install_is_refused_while_the_sender_on_the_pc_has_no_encoder_reader(self):
        class NoReader:
            def __init__(self):
                self.scripts = []

            def run_ps(self, script):
                self.scripts.append(script)
                return type("R", (), {"status_code": 0, "std_out": b"SenderHasReader=False\n", "std_err": b""})()

        session = NoReader()
        with contextlib.redirect_stdout(io.StringIO()):
            code = remote.run_action("install", "MAIN", env_text=ENV_TEXT, make_session=lambda target: session, listener_row=lambda source: None)
        self.assertNotEqual(code, 0)
        self.assertFalse(any("WriteAllBytes" in script for script in session.scripts), "nothing was written")


# ---- 4. Only the two studio PCs, and the read-only action touches nothing -----------------------------------------------------------------------------------------
class TargetTests(unittest.TestCase):
    def test_only_main_and_backup_server_are_known(self):
        self.assertEqual(sorted(remote.TARGETS), ["BACKUP-SERVER", "MAIN"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(remote.run_action("install", "SOMETHING-ELSE", env_text=ENV_TEXT, make_session=lambda target: None, listener_row=lambda source: None), 0)

    def test_an_unknown_action_is_refused(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(remote.run_action("format-the-disk", "MAIN", env_text=ENV_TEXT, make_session=lambda target: None, listener_row=lambda source: None), 0)

    def test_check_runs_only_read_only_powershell(self):
        class Recorder:
            def __init__(self):
                self.scripts = []

            def run_ps(self, script):
                self.scripts.append(script)
                return type("R", (), {"status_code": 0, "std_out": b"PS=5.1\n", "std_err": b""})()

        session = Recorder()
        with contextlib.redirect_stdout(io.StringIO()):
            remote.run_action("check", "BACKUP-SERVER", env_text=ENV_TEXT, make_session=lambda target: session, listener_row=lambda source: None)
        self.assertTrue(session.scripts)
        for script in session.scripts:
            for forbidden in ("Remove-Item", "Set-Content", "Add-Content", "WriteAllBytes", "Set-Acl", "Stop-ScheduledTask", "Start-ScheduledTask", "Move-Item", "Out-File"):
                self.assertNotIn(forbidden, script, forbidden)

    def test_the_four_encoder_addresses_are_the_ones_the_listener_knows(self):
        listener_encoders = importlib.import_module("app.encoders")
        self.assertEqual(sorted(remote.ENCODER_IPS), sorted(item.ip for item in listener_encoders.ENCODERS))


if __name__ == "__main__":
    unittest.main(verbosity=1)

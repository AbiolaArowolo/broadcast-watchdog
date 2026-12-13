# File:         encoder_login_remote.py
# Purpose:      Runs ON CORE (uploaded and started by ops/run_on_core.py). Puts the encoders' login on ONE studio PC (MAIN or BACKUP-SERVER) as the one-line file the sender's encoder
#               reader reads (the unpublished design notes part 8), so the PC starts reading the encoders and reports them inside its heartbeat to both servers. The login is taken from
#               Core's own listener settings (the one the live Encoders card already proves works), so it never passes through the PC that starts this. It is written from base64 with the
#               access copied from the sender's own token file, and it is never printed, not even inside an error. The kill switch is `remove` then `restart`: no login file, no reader.
# Inputs:       One action and one target on the command line: check | install | remove | restart | soak  MAIN | BACKUP-SERVER  [seconds for soak]. Core's ~/clarix-watchdog-listener/.env and
#               ~/.playout-self-heal/admin-credentials.env (the WinRM logins of the PCs), both read here and never printed.
# Outputs:      PASS / FAIL style lines about the PC (versions, task, access, whether each encoder's web port answers, whether the sender is heard). Exit code 0 only when the action was proven.
# Dependencies: Python 3 standard library, pywinrm (Core's normalizer venv), Docker on Core (to read the listener's own record of the last heartbeat).
"""Run (through ops/run_on_core.py):  python3 encoder_login_remote.py check BACKUP-SERVER

check     read-only: PowerShell version, the heartbeat task and the account it runs as, who can read the sender's token file, whether the sender has the encoder reader, whether a login
          file is there, whether each of the four encoders' web ports answers from the PC, and when the listener last heard the PC. Changes nothing.
install   refuses unless the sender on the PC already has the encoder reader; then writes the login file (access copied from the token file). Does NOT restart the sender.
restart   restarts the heartbeat task the right way (Stop then Start, never the sender's own -Stop) and proves a heartbeat arrives after it, then shows what the sender says about the reader.
soak      watches the listener's last-heard time of the PC for N seconds (default 150) and fails if it ever goes stale: a heartbeat the listener refuses would show here first.
remove    the kill switch: deletes the login file. Then `restart` to switch the reader off.
"""
import base64
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EDGE = r"C:\ClarixWatchdog\edge"
LOGIN_PATH = EDGE + r"\encoder.login"
TOKEN_PATH = EDGE + r"\watchdog.token"
TASK_NAME = "ClarixWatchdogHeartbeat"
# The four stream encoders on the studio network (a test compares this with the listener's own list).
ENCODER_IPS = ("192.168.7.166", "192.168.7.168", "192.168.7.167", "192.168.7.169")
TARGETS = {
    "MAIN": {"hosts": ("MAIN_HOST",), "users": ("MAIN_ADMIN_USER",), "passwords": ("MAIN_ADMIN_PASS",), "sender": "insta_heartbeat_sender.ps1", "source_id": "MAIN"},
    "BACKUP-SERVER": {"hosts": ("BACKUPSERVER_HOST", "BACKUP_HOST"), "users": ("BACKUPSERVER_ADMIN_USER", "BACKUP_ADMIN_USER"),
                      "passwords": ("BACKUPSERVER_ADMIN_PASS", "BACKUP_ADMIN_PASS"), "sender": "admax_heartbeat_sender.ps1", "source_id": "BACKUP-SERVER"},
}
ACTIONS = ("check", "install", "remove", "restart", "soak")
USER_VAR, PASSWORD_VAR = "WATCHDOG_ENCODER_USER", "WATCHDOG_ENCODER_PASSWORD"
MAX_LOGIN_CHARS = 64
SOAK_SAMPLE_SECONDS = 15
SOAK_MAX_AGE_SECONDS = 30                 # the sender beats every 10 seconds; this is three beats and a bit
HEARD_AFTER_RESTART_SECONDS = 90
LISTENER_ENV = Path.home() / "clarix-watchdog-listener" / ".env"
CREDENTIALS_ENV = Path.home() / ".playout-self-heal" / "admin-credentials.env"


class LoginProblem(ValueError):
    """The login in Core's settings cannot be used. The sentence never holds a value."""


# ---- Pure parts (the tests run these on their own) ---------------------------------------------------------------------------------------------------------------
def parse_env(text: str) -> dict:
    found = {}
    for line in str(text).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        found[key.strip()] = value.strip()
    return found


def login_from_settings(env_text: str) -> tuple:
    """(user, password) from Core's settings text, or LoginProblem. The sender reads "user:password" and splits at the FIRST colon, so a user name with a colon cannot be carried."""
    env = parse_env(env_text)
    user, password = env.get(USER_VAR, ""), env.get(PASSWORD_VAR, "")
    if not user or not password:
        raise LoginProblem("the encoder login is not set in Core's settings (both the user and the password must be)")
    for name, value in (("user name", user), ("password", password)):
        if len(value) > MAX_LOGIN_CHARS or any(char in value for char in "\r\n\0"):
            raise LoginProblem(f"the encoder {name} in Core's settings is longer than {MAX_LOGIN_CHARS} characters or holds a line break")
    if ":" in user:
        raise LoginProblem("the encoder user name holds a colon, which the one-line login file cannot carry")
    return user, password


def login_file_bytes(user: str, password: str) -> bytes:
    return f"{user}:{password}\r\n".encode("utf-8")


def scrub(text, secrets) -> str:
    """The text with every login value, and the base64 of the file or of the password, replaced. Used on everything that is printed from a failed command."""
    clean = str(text)
    forms = []
    for user, password in secrets:
        for value in (password, f"{user}:{password}", base64.b64encode(password.encode("utf-8")).decode("ascii"), base64.b64encode(login_file_bytes(user, password)).decode("ascii"),
                      base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")):
            if value:
                forms.append(value)
    for value in sorted(set(forms), key=len, reverse=True):
        clean = clean.replace(value, "***")
    return clean


def ps_write_script(login_bytes: bytes, login_path: str = LOGIN_PATH, token_path: str = TOKEN_PATH) -> str:
    """PowerShell that writes the file from base64 (the login is never in the script in clear) to a temporary name, gives it exactly the access the token file has, and moves it into place.
    If anything fails between the write and the move the temporary file is deleted again, so no copy with default access is left behind."""
    b64 = base64.b64encode(login_bytes).decode("ascii")
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$path = '{login_path}'\n"
        "$tmp = $path + '.tmp'\n"
        "try {\n"
        f"    $bytes = [Convert]::FromBase64String('{b64}')\n"
        "    [IO.File]::WriteAllBytes($tmp, $bytes)\n"
        f"    $sddl = (Get-Acl -LiteralPath '{token_path}').GetSecurityDescriptorSddlForm('Access')\n"
        "    $acl = New-Object System.Security.AccessControl.FileSecurity\n"
        "    $acl.SetSecurityDescriptorSddlForm($sddl)\n"
        "    Set-Acl -LiteralPath $tmp -AclObject $acl\n"
        "    Move-Item -LiteralPath $tmp -Destination $path -Force\n"
        "} catch {\n"
        "    if (Test-Path -LiteralPath $tmp) { [IO.File]::Delete($tmp) }\n"
        "    throw\n"
        "}\n"
        "'written ' + (Get-Item -LiteralPath $path).Length + ' bytes, access copied from the token file'\n"
    )


def ps_remove_script(login_path: str = LOGIN_PATH) -> str:
    return (f"$path = '{login_path}'\n"
            "if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force; 'login file removed' } else { 'there was no login file' }\n")


def ps_sender_has_reader_script(sender: str) -> str:
    return f"'SenderHasReader=' + ((Get-Content -LiteralPath '{EDGE}\\{sender}' -Raw) -match '#region encoder-reader')\n"


def ps_check_script(sender: str, ips=ENCODER_IPS) -> str:
    """Read-only: facts about the PC. Nothing in it writes, deletes or starts anything."""
    ip_list = ",".join(f"'{ip}'" for ip in ips)
    return (
        "$ErrorActionPreference = 'Continue'\n"
        "'PowerShell=' + $PSVersionTable.PSVersion\n"
        f"$task = Get-ScheduledTask -TaskName '{TASK_NAME}'\n"
        "'TaskState=' + $task.State + ' RunAs=' + $task.Principal.UserId + ' Logon=' + $task.Principal.LogonType + ' RunLevel=' + $task.Principal.RunLevel\n"
        f"$sender = '{EDGE}\\{sender}'\n"
        "'SenderSha256=' + (Get-FileHash -LiteralPath $sender -Algorithm SHA256).Hash\n"
        "'SenderHasReader=' + ((Get-Content -LiteralPath $sender -Raw) -match '#region encoder-reader')\n"
        f"$acl = Get-Acl -LiteralPath '{TOKEN_PATH}'\n"
        "'TokenOwner=' + $acl.Owner\n"
        "foreach ($rule in $acl.Access) { 'TokenAccess=' + $rule.IdentityReference + ' ' + $rule.FileSystemRights + ' ' + $rule.AccessControlType }\n"
        f"'LoginFileExists=' + (Test-Path -LiteralPath '{LOGIN_PATH}')\n"
        f"foreach ($ip in @({ip_list})) {{\n"
        "    $reach = $false\n"
        "    try { $client = New-Object System.Net.Sockets.TcpClient; $pending = $client.BeginConnect($ip, 80, $null, $null); $reach = ($pending.AsyncWaitHandle.WaitOne(2500) -and $client.Connected); $client.Close() } catch { $reach = $false }\n"
        "    'Encoder ' + $ip + ' web port answers=' + $reach\n"
        "}\n"
    )


def ps_restart_script() -> str:
    return f"Stop-ScheduledTask -TaskName '{TASK_NAME}'; Start-Sleep -Seconds 2; Start-ScheduledTask -TaskName '{TASK_NAME}'; 'restart issued'\n"


def ps_log_script() -> str:
    return ("$log = '" + EDGE + "\\logs\\heartbeat-' + (Get-Date -Format yyyy-MM-dd) + '.log'\n"
            "if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 600 | Where-Object { $_ -match 'ncoder reader' } | Select-Object -Last 3 } else { 'no log file for today yet' }\n"
            "'TaskState=' + (Get-ScheduledTask -TaskName '" + TASK_NAME + "').State\n")


# ---- Running an action ------------------------------------------------------------------------------------------------------------------------------------------
def _out(result) -> str:
    return result.std_out.decode("utf-8", "replace").strip() if getattr(result, "std_out", None) else ""


def _err(result) -> str:
    return result.std_err.decode("utf-8", "replace").strip() if getattr(result, "std_err", None) else ""


def _as_utc(text):
    when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def run_action(action, target, env_text, make_session, listener_row, seconds=150, sleep=time.sleep, clock=lambda: datetime.now(timezone.utc)) -> int:
    """One action on one PC. `make_session(target)` gives an object with run_ps(script); `listener_row(source_id)` gives (last_seen_utc, state) or None. Returns 0 only when proven."""
    if target not in TARGETS:
        print("REFUSED: the target must be exactly one of " + ", ".join(sorted(TARGETS)))
        return 2
    if action not in ACTIONS:
        print("REFUSED: the action must be exactly one of " + ", ".join(ACTIONS))
        return 2
    spec = TARGETS[target]
    secrets = []
    try:
        login = login_from_settings(env_text) if action in ("check", "install") else None
    except LoginProblem as problem:
        login = None
        login_problem = str(problem)
    else:
        login_problem = ""
    if login:
        secrets.append(login)

    def say(line):
        print(scrub(line, secrets))

    def ps(session, script, label):
        result = session.run_ps(script)
        out = _out(result)
        if out:
            say(f"[{label}] {out}")
        if result.status_code != 0:
            say(f"[{label}] FAILED (status {result.status_code}) {_err(result)[:300]}")
        return result

    def heard():
        row = listener_row(spec["source_id"])
        if not row or not row[0]:
            return None
        return _as_utc(row[0])

    if action == "check":
        say("--- " + target + " (read-only) ---")
        say("login in Core's settings: " + ("usable" if login else "NOT usable: " + login_problem))
        session = make_session(target)
        result = ps(session, ps_check_script(spec["sender"]), "pc")
        when = heard()
        say("the listener last heard " + target + ": " + (str(when) + f" ({(clock() - when).total_seconds():.0f} s ago)" if when else "never"))
        return 0 if result.status_code == 0 else 1

    session = make_session(target)
    if action == "install":
        if not login:
            say("FAIL  " + login_problem)
            return 1
        reader = ps(session, ps_sender_has_reader_script(spec["sender"]), "sender")
        if "SenderHasReader=True" not in _out(reader):
            say("REFUSED  the sender on " + target + " has no encoder reader yet, so a login file would do nothing; deploy the sender first")
            return 1
        written = ps(session, ps_write_script(login_file_bytes(*login)), "write")
        if written.status_code != 0:
            return 1
        say("PASS  the login file is on " + target + " (the sender reads it when it starts; run `restart` to start the reader)")
        return 0

    if action == "remove":
        removed = ps(session, ps_remove_script(), "remove")
        if removed.status_code == 0:
            say("PASS  no login file on " + target + " (run `restart` to switch the reader off)")
        return 0 if removed.status_code == 0 else 1

    if action == "restart":
        issued = ps(session, ps_restart_script(), "restart")
        if issued.status_code != 0:
            return 1
        restarted_at = clock()
        proven = False
        for _ in range(HEARD_AFTER_RESTART_SECONDS // 5):
            when = heard()
            if when and when > restarted_at:
                proven = True
                break
            sleep(5)
        ps(session, ps_log_script(), "sender")
        say(("PASS" if proven else "FAIL") + "  the listener " + ("has heard " + target + " since the restart" if proven else "has NOT heard " + target + f" in {HEARD_AFTER_RESTART_SECONDS} s"))
        return 0 if proven else 1

    # soak
    started, worst, samples = clock(), 0.0, 0
    say(f"--- soak {target}: the listener's last-heard age, every {SOAK_SAMPLE_SECONDS} s for {seconds} s (it must stay under {SOAK_MAX_AGE_SECONDS} s) ---")
    while (clock() - started).total_seconds() < seconds:
        when = heard()
        age = (clock() - when).total_seconds() if when else 9999.0
        worst, samples = max(worst, age), samples + 1
        say(f"  +{(clock() - started).total_seconds():.0f}s  age {age:.0f} s")
        sleep(SOAK_SAMPLE_SECONDS)
    ok = samples > 0 and worst <= SOAK_MAX_AGE_SECONDS
    say(("PASS" if ok else "FAIL") + f"  {samples} samples, the worst age was {worst:.0f} s")
    return 0 if ok else 1


# ---- What only exists on Core ---------------------------------------------------------------------------------------------------------------------------------
def make_session_for(target):
    import winrm  # only on Core, in the normalizer venv
    creds = parse_env(CREDENTIALS_ENV.read_text(encoding="utf-8"))
    spec = TARGETS[target]

    def first(names):
        return next((creds[name] for name in names if creds.get(name)), "")

    host, user, password = first(spec["hosts"]), first(spec["users"]), first(spec["passwords"])
    missing = [names[0] for names, value in ((spec["hosts"], host), (spec["users"], user), (spec["passwords"], password)) if not value]
    if missing:
        raise RuntimeError("missing WinRM credential keys for " + target + ": " + ", ".join(missing))
    return winrm.Session(host, auth=(user, password), transport="ntlm", read_timeout_sec=120, operation_timeout_sec=90)


def listener_row_from_docker(source_id):
    code = ("import sqlite3, json; c = sqlite3.connect('file:/data/watchdog.db?mode=ro', uri=True); "
            "r = c.execute('SELECT last_seen_utc, state FROM sources WHERE source_id = ?', (" + repr(source_id) + ",)).fetchone(); print(json.dumps(r))")
    out = subprocess.run(["docker", "exec", "clarix-watchdog-listener", "python", "-c", code], capture_output=True, text=True, timeout=30)
    return json.loads(out.stdout.strip()) if out.stdout.strip() else None


def main(argv) -> int:
    if len(argv) < 2:
        print("usage: encoder_login_remote.py " + " | ".join(ACTIONS) + " MAIN | BACKUP-SERVER [seconds]")
        return 2
    action, target = argv[0], argv[1]
    seconds = int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else 150
    env_text = LISTENER_ENV.read_text(encoding="utf-8") if LISTENER_ENV.exists() else ""
    try:
        return run_action(action, target, env_text, make_session_for, listener_row_from_docker, seconds=seconds)
    except Exception as error:  # noqa: BLE001 -- whatever happens, the message must not carry the login
        login = []
        try:
            login.append(login_from_settings(env_text))
        except LoginProblem:
            pass
        print("FAIL  " + scrub(type(error).__name__ + ": " + str(error), login)[:400])
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

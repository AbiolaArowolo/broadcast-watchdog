<#
.SYNOPSIS
    Deletes Insta Playout 5.2's DeckLink audio diagnostic log on MAIN once every 7 days. Approved by the owner on 2026-12-08 ("4 yes").

.DESCRIPTION
    A PowerShell copy of SITE-B's insta_audio_log_cleanup.py (reference: Insta52-AudioLog-LastFrame-Reference-2026-12-08.md, section 5.4).
    MAIN has no real Python (only the Windows Store stub), so it is rebuilt here with the same rules, in the same order:
      1. Refuse (exit 2) any target that is not exactly ...\Insta Playout\Diagnostics\decklink-audio.log, any link, junction or other
         reparse point on the file or its two parent folders, and anything that is not a regular file. It never deletes a folder.
      2. Do nothing (exit 0) unless 7 days (less half a day of slack) have passed since ITS OWN last delete, as recorded in the state file. The file's dates are
         useless for this: Windows "file tunnelling" gives a file re-created under the same name within 15 s the OLD creation date.
      3. Delete permanently (never the Recycle Bin). If Insta is appending at that instant, retry every 50 ms for about 2 s. If it still
         fails: exit 1, no record, and the next daily run tries again.
      4. If Insta is running, wait up to 10 s to see it start a new log, and record whether it did.
      5. Write one JSON line per run to the log. Nothing is written anywhere else.

    Why a delete cannot hurt playout (proven on SITE-B against the same Insta 5.2.0): Insta never keeps the file open; its only writer
    appends with File.AppendAllText inside a try/catch that drops every error, and simply creates a new file on its next write. The worst
    case of a delete racing a write is one lost diagnostic line. Audio samples reach the card through a different call.

    Exit codes: 0 deleted, not due or nothing there; 1 the delete failed after its retries; 2 the target was refused.
#>
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [string]$State = "C:\ProgramData\ClarixWatchdog\audio_log_cleanup_state.json",
    [string]$Log = "C:\ProgramData\ClarixWatchdog\logs\audio_log_cleanup.jsonl",
    [int]$EveryDays = 7,
    [switch]$Force,
    [string]$InstaProcessName = "InstaPlayout",      # the tests point this at a stand-in process
    [int]$NewLogWaitSeconds = 10,
    [int]$RetryAttempts = 40,                         # 40 x 50 ms = about 2 s, as on SITE_B; the tests widen or narrow the window
    [int]$RetryDelayMs = 50
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$WANTED_LEAF = "decklink-audio.log"
$WANTED_PARENT = "Diagnostics"
$WANTED_GRANDPARENT = "Insta Playout"

function Test-IsReparsePoint {
    # LEARN: a junction or symbolic link is a "reparse point". Deleting through one could remove a file somewhere else entirely,
    # so any reparse point on the path is refused rather than followed.
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $attributes = (Get-Item -LiteralPath $Path -Force).Attributes
    return [bool]($attributes -band [System.IO.FileAttributes]::ReparsePoint)
}

function Get-RefusalReason {
    # $null when the target is exactly the audio log; otherwise the reason it is refused. Names are compared ignoring case, as Windows does.
    param([string]$FullPath)
    $diagnostics = Split-Path -Parent $FullPath
    $instaFolder = Split-Path -Parent $diagnostics
    $same = [System.StringComparison]::OrdinalIgnoreCase
    if (-not [string]::Equals((Split-Path -Leaf $FullPath), $WANTED_LEAF, $same)) { return "the file is not named $WANTED_LEAF" }
    if (-not $diagnostics -or -not [string]::Equals((Split-Path -Leaf $diagnostics), $WANTED_PARENT, $same)) { return "its folder is not named $WANTED_PARENT" }
    if (-not $instaFolder -or -not [string]::Equals((Split-Path -Leaf $instaFolder), $WANTED_GRANDPARENT, $same)) { return "its folder is not inside a folder named $WANTED_GRANDPARENT" }
    foreach ($path in @($FullPath, $diagnostics, $instaFolder)) {
        if (Test-IsReparsePoint $path) { return "$path is a link, junction or other reparse point" }
    }
    if ((Test-Path -LiteralPath $FullPath) -and -not (Test-Path -LiteralPath $FullPath -PathType Leaf)) { return "the target is not a regular file" }
    return $null
}

function Read-LastDelete {
    # The time of this program's own last delete, or $null when there is no usable record (first run, or a record that cannot be read).
    # No record means "due": deleting a diagnostic log early is harmless, letting it grow for ever is not.
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try {
        $record = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
        return [datetimeoffset]::Parse([string]$record.last_delete_utc, [System.Globalization.CultureInfo]::InvariantCulture)
    }
    catch { return $null }
}

function Write-TextFileAtomically {
    # Write beside the target, then swap it in, so a crash mid-write never leaves a half-written state file.
    param([string]$Path, [string]$Text)
    $folder = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Path $folder -Force | Out-Null }
    $temp = "$Path.tmp"
    [System.IO.File]::WriteAllText($temp, $Text, (New-Object System.Text.UTF8Encoding($false)))
    # LEARN: PowerShell turns $null into "" when it passes a string to a .NET method, and Replace refuses "" as a backup path.
    # [NullString]::Value is how PowerShell passes a real null ("no backup file").
    if (Test-Path -LiteralPath $Path) { [System.IO.File]::Replace($temp, $Path, [NullString]::Value) } else { [System.IO.File]::Move($temp, $Path) }
}

function Write-RunLine {
    # One JSON line per run: the whole history of what this program did, in one place.
    param($Fields)
    $folder = Split-Path -Parent $Log
    if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Path $folder -Force | Out-Null }
    [System.IO.File]::AppendAllText($Log, (($Fields | ConvertTo-Json -Compress) + "`n"), (New-Object System.Text.UTF8Encoding($false)))
}

function Get-InstaVersion {
    # Recorded only, never acted on: the safety proof above was made against Insta 5.2.0, so a different version in the log is worth a look.
    param($Processes)
    try { return [string](Get-Item -LiteralPath (@($Processes)[0].Path)).VersionInfo.FileVersion } catch { return $null }
}

function Remove-WithRetries {
    # Returns the number of attempts used, or -1 when every attempt failed (the file stayed in use).
    param([string]$Path)
    for ($attempt = 1; $attempt -le $RetryAttempts; $attempt++) {
        try {
            [System.IO.File]::Delete($Path)              # permanent: .NET never sends a file to the Recycle Bin
            return $attempt
        }
        catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            Start-Sleep -Milliseconds $RetryDelayMs    # Insta appending at this very instant: wait for its append to close the file
        }
    }
    return -1
}

function Wait-ForNewLog {
    # $true when Insta writes a fresh log within the wait, $false when it does not. Polled 4 times a second.
    param([string]$Path, [int]$Seconds)
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        if (Test-Path -LiteralPath $Path -PathType Leaf) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return (Test-Path -LiteralPath $Path -PathType Leaf)
}

$now = [datetimeoffset]::UtcNow
$fullPath = [System.IO.Path]::GetFullPath($Target)
$line = [ordered]@{ time_utc = $now.ToString("o"); outcome = $null; target = $fullPath; forced = [bool]$Force; bytes_deleted = 0; attempts = 0
                    insta_running = $null; insta_version = $null; new_log_seen = $null; last_delete_utc = $null; next_due_utc = $null; reason = $null }

$refusal = Get-RefusalReason $fullPath
if ($refusal) {
    $line.outcome = "refused"; $line.reason = $refusal
    Write-RunLine $line
    exit 2
}

$lastDelete = Read-LastDelete $State
if ($lastDelete) { $line.last_delete_utc = $lastDelete.ToString("o"); $line.next_due_utc = $lastDelete.AddDays($EveryDays).ToString("o") }
# The task starts at one time each day, so the run on day 7 can come a few seconds early (an hour when the clocks change). Without
# slack it then waits for day 8. Half a day makes that run count, and the day-6 run is still a full day short.
$dueSlackDays = 0.5
$isDue = $Force -or (-not $lastDelete) -or (($now - $lastDelete).TotalDays -ge ($EveryDays - $dueSlackDays))
if (-not $isDue) {
    $line.outcome = "not_due"
    Write-RunLine $line
    exit 0
}

if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
    $line.outcome = "absent"                             # nothing to delete; no record, so the next run checks again
    Write-RunLine $line
    exit 0
}

$bytes = (Get-Item -LiteralPath $fullPath -Force).Length
$attempts = Remove-WithRetries $fullPath
$insta = @(Get-Process -Name $InstaProcessName -ErrorAction SilentlyContinue)
$line.insta_running = ($insta.Count -gt 0)
if ($line.insta_running) { $line.insta_version = Get-InstaVersion $insta }

if ($attempts -lt 0) {
    $line.outcome = "failed"; $line.attempts = $RetryAttempts; $line.reason = "the file stayed in use through every retry"
    Write-RunLine $line
    exit 1
}

$line.outcome = "deleted"; $line.bytes_deleted = $bytes; $line.attempts = $attempts
$line.last_delete_utc = $now.ToString("o"); $line.next_due_utc = $now.AddDays($EveryDays).ToString("o")
if ($line.insta_running) { $line.new_log_seen = Wait-ForNewLog $fullPath $NewLogWaitSeconds }
try {
    Write-TextFileAtomically $State ((([ordered]@{ last_delete_utc = $now.ToString("o"); bytes_deleted = $bytes }) | ConvertTo-Json -Compress) + "`n")
}
catch {
    # The delete already happened; only the record is missing, so the next daily run deletes again (harmless). Logged and reported as a failure.
    $line.reason = "deleted, but the record could not be saved: " + $_.Exception.Message
    Write-RunLine $line
    exit 1
}
Write-RunLine $line
exit 0

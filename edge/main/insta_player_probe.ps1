<#
.SYNOPSIS
  READ-ONLY helper for MAIN: says which clip each Insta engine's player is decoding right now, and when it started decoding it. Writes one small JSON file.

.DESCRIPTION
  Why it exists (owner, 2026-11-19: "use SITE-B's approach, they are both using the same playout"). In FileBlock hours Insta stops rewriting Mainplaylist.xml and logs no row per
  clip, so nothing in its files says what MAIN-USA is playing; the sender could only count the clock through the day's nominal schedule, which is an estimate and can be wrong.
  What does say it: the player process that is decoding holds the clip file OPEN. SITE-B's detector reads exactly that with a small elevated helper (insta_player_probe.py).
  MAIN has no Python, so this is the same helper in PowerShell, with the one native call it needs written in a few lines of C#.

  What it does, every 2 seconds:
    1. Looks at MAIN's MServer.exe processes (Insta's media players). Each one's parent is the Insta engine that owns it (its command line ends with that pid too), so each
       player belongs to a channel. For each it reads the CPU time and the bytes read from disk (native calls, no WMI per cycle).
    2. The player that is decoding is the one using CPU (0.05 cores or more) or reading disk (0.2 MB/s or more). Measured live: a decoding player used about 0.35 cores and 0.9 MB/s,
       an idle preloaded one under 0.003 and 0. Idle leftovers from earlier days pile up on MAIN; they never decode.
    3. Only when a NEW player starts decoding, it reads that process's open files once (the handle table) and takes the media file it holds. The answer is cached per process.
    4. Writes C:\ProgramData\ClarixWatchdog\player_state.json (atomically): per engine, the clip name, the player's pid and creation time, and the moment it was SEEN to start
       decoding. A start is witnessed, never guessed: a player already decoding when this helper started has NO start until the next change.

  What it never does: write to Insta's folders, signal, suspend or touch a player, open a network connection, or keep a log file. Its whole output is the one JSON file, replaced in
  place, so it cannot fill a disk. If it stops, the file goes stale and the sender behaves exactly as it did before this helper existed.

  Safety: the open-file read runs on a worker thread with a timeout (reading handles can hang on rare Windows handles); on a timeout this process exits and its scheduled task starts a
  fresh one. A watchdog thread also ends the process if no cycle completes for 90 s. It refuses to run as a 32-bit process (the handle table layout differs).

  Needs administrator rights (SYSTEM) to read another process's handles. Register it with an unpublished operations script; remove it with that script's uninstall.
#>

param(
    [string]$StatePath = "C:\ProgramData\ClarixWatchdog\player_state.json",
    [double]$IntervalSeconds = 2.0,
    [int]$StallSeconds = 90,
    [int]$LookupTimeoutMs = 5000,
    # 0 = run until stopped (the scheduled task). A number stops after that many cycles: used by the tests and by a one-off trial run.
    [int]$Cycles = 0
)

$ErrorActionPreference = "Stop"

# ---- the numbers (measured on MAIN 2026-11-09 by the SITE-B team and again here: a decoding player vs an idle one) -----------------------------------------------------------
$CpuActiveRate = 0.05          # CPU seconds per second above which a player counts as decoding
$ReadActiveMBps = 0.2          # MB read per second above which a player counts as decoding
$StableSamples = 2             # a clip is named only after this many samples in a row (a preloading player is not on air)
$HoldSeconds = 6.0             # the name is kept this long after the player stops being the busiest (a gap between clips)
$NegativeRetrySeconds = 10.0   # a player whose clip could not be read is looked at again no sooner than this (each look reads the whole handle table)
$MediaExtensions = @(".mp4", ".mov", ".mxf", ".mpg", ".mpeg", ".avi", ".mkv", ".ts", ".wmv", ".m4v", ".mp3", ".wav")
$StateVersion = 1

#region native
# C# 5 only (Windows PowerShell compiles with the .NET Framework 4 compiler): no string interpolation, no ?. and no "out var".
$NativeSource = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class ClarixProbe
{
    [StructLayout(LayoutKind.Sequential)]
    struct IO_COUNTERS { public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes; }

    [DllImport("ntdll.dll")] static extern int NtQuerySystemInformation(int cls, IntPtr buf, int len, out int ret);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool DuplicateHandle(IntPtr src, IntPtr srcHandle, IntPtr dst, out IntPtr dup, uint access, bool inherit, uint options);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll")] static extern uint GetFileType(IntPtr h);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern uint GetFinalPathNameByHandle(IntPtr h, StringBuilder s, uint len, uint flags);
    [DllImport("kernel32.dll")] static extern bool GetProcessIoCounters(IntPtr h, out IO_COUNTERS c);
    [DllImport("kernel32.dll")] static extern bool GetProcessTimes(IntPtr h, out long creation, out long exit, out long kernel, out long user);

    const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    const uint PROCESS_DUP_HANDLE = 0x0040;
    const uint DUPLICATE_SAME_ACCESS = 2;
    const int SystemExtendedHandleInformation = 64;
    const int STATUS_INFO_LENGTH_MISMATCH = unchecked((int)0xC0000004);

    // Zero in service. A test sets it so a read is slow on purpose and the timeout path can be proven on any machine (on a quiet runner a real read finishes in under a millisecond).
    public static int TestDelayMs = 0;

    // One player's totals so far: CPU seconds, bytes read from disk and its creation time (a Windows FILETIME). False when it cannot be read (it has just exited).
    public static bool Counters(int pid, out double cpuSeconds, out double readBytes, out long created)
    {
        cpuSeconds = 0; readBytes = 0; created = 0;
        IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (h == IntPtr.Zero) { return false; }
        try
        {
            long exit, kernel, user; IO_COUNTERS io;
            if (!GetProcessTimes(h, out created, out exit, out kernel, out user)) { return false; }
            if (!GetProcessIoCounters(h, out io)) { return false; }
            cpuSeconds = (kernel + user) / 10000000.0;
            readBytes = (double)io.ReadBytes;
            return true;
        }
        finally { CloseHandle(h); }
    }

    // The media files a process has open (full paths with a listed extension). Runs on a worker thread; timedOut is true when it did not finish in timeoutMs.
    public static string[] OpenMediaFiles(int pid, string[] extensions, int timeoutMs, out bool timedOut, out string error)
    {
        string[] found = new string[0];
        string failure = null;
        Thread worker = new Thread(delegate ()
        {
            try { found = Scan(pid, extensions); }
            catch (Exception ex) { failure = ex.GetType().Name + ": " + ex.Message; }
        });
        worker.IsBackground = true;
        worker.Start();
        bool finished = worker.Join(timeoutMs);
        timedOut = !finished;
        error = finished ? failure : "the open-file read did not finish in " + timeoutMs + " ms";
        return finished ? found : new string[0];
    }

    static string[] Scan(int targetPid, string[] extensions)
    {
        if (IntPtr.Size != 8) { throw new InvalidOperationException("a 64-bit process is needed"); }
        if (TestDelayMs > 0) { Thread.Sleep(TestDelayMs); }
        IntPtr buf = IntPtr.Zero;
        int size = 1 << 22;
        int status;
        for (;;)
        {
            buf = Marshal.AllocHGlobal(size);
            int ret;
            status = NtQuerySystemInformation(SystemExtendedHandleInformation, buf, size, out ret);
            if (status == STATUS_INFO_LENGTH_MISMATCH)
            {
                Marshal.FreeHGlobal(buf);
                buf = IntPtr.Zero;
                size = Math.Max(size * 2, ret + (1 << 20));
                if (size > (512 << 20)) { throw new InvalidOperationException("the handle table is too large"); }
                continue;
            }
            break;
        }
        try
        {
            if (status < 0) { throw new InvalidOperationException("NtQuerySystemInformation 0x" + status.ToString("X")); }
            long count = Marshal.ReadInt64(buf);
            // SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX (x64, 40 bytes) after a 16-byte header: Object 0, UniqueProcessId 8, HandleValue 16, GrantedAccess 24, BackTrace 28, ObjectTypeIndex 30.
            long self = Process.GetCurrentProcess().Id;
            int fileType = -1;
            string anyFile = Path.Combine(Environment.SystemDirectory, "kernel32.dll");
            using (FileStream own = new FileStream(anyFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                long ownHandle = own.SafeFileHandle.DangerousGetHandle().ToInt64();
                for (long i = 0; i < count; i++)
                {
                    IntPtr e = new IntPtr(buf.ToInt64() + 16 + i * 40);
                    if (Marshal.ReadInt64(e, 8) == self && Marshal.ReadInt64(e, 16) == ownHandle) { fileType = Marshal.ReadInt16(e, 30); break; }
                }
            }
            IntPtr proc = OpenProcess(PROCESS_DUP_HANDLE, false, targetPid);
            if (proc == IntPtr.Zero) { throw new InvalidOperationException("OpenProcess failed " + Marshal.GetLastWin32Error()); }
            List<string> result = new List<string>();
            try
            {
                StringBuilder sb = new StringBuilder(1024);
                for (long i = 0; i < count; i++)
                {
                    IntPtr e = new IntPtr(buf.ToInt64() + 16 + i * 40);
                    if (Marshal.ReadInt64(e, 8) != targetPid) { continue; }
                    if (fileType >= 0 && Marshal.ReadInt16(e, 30) != fileType) { continue; }
                    IntPtr dup;
                    if (!DuplicateHandle(proc, new IntPtr(Marshal.ReadInt64(e, 16)), GetCurrentProcess(), out dup, 0, false, DUPLICATE_SAME_ACCESS)) { continue; }
                    try
                    {
                        if (GetFileType(dup) != 1) { continue; }
                        sb.Length = 0;
                        uint n = GetFinalPathNameByHandle(dup, sb, 1024, 0);
                        if (n == 0 || n >= 1024) { continue; }
                        string path = sb.ToString();
                        if (path.StartsWith("\\\\?\\")) { path = path.Substring(4); }
                        string ext = Path.GetExtension(path).ToLowerInvariant();
                        if (Array.IndexOf(extensions, ext) >= 0 && !result.Contains(path)) { result.Add(path); }
                    }
                    finally { CloseHandle(dup); }
                }
            }
            finally { CloseHandle(proc); }
            return result.ToArray();
        }
        finally { if (buf != IntPtr.Zero) { Marshal.FreeHGlobal(buf); } }
    }

    // The length in seconds of an MP4 or MOV file from its own header (the "mvhd" box inside "moov"), or -1 when it cannot be read. READ ONLY: the file is opened for reading with every share mode,
    // boxes are hopped by their declared sizes (a handful of small reads, never the media), and it gives up after 64 boxes. Added 2026-11-19: MAIN-USA plays clips that are in no schedule, so
    // nothing else knows how long they are.
    public static double Mp4Seconds(string path)
    {
        try
        {
            using (FileStream f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                long length = f.Length;
                long pos = 0;
                for (int hop = 0; hop < 64 && pos + 8 <= length; hop++)
                {
                    f.Seek(pos, SeekOrigin.Begin);
                    byte[] head = new byte[16];
                    int got = f.Read(head, 0, 16);
                    if (got < 8) { return -1; }
                    long size = ((long)head[0] << 24) | ((long)head[1] << 16) | ((long)head[2] << 8) | (long)head[3];
                    string type = Encoding.ASCII.GetString(head, 4, 4);
                    long header = 8;
                    if (size == 1)
                    {
                        if (got < 16) { return -1; }
                        size = 0;
                        for (int i = 8; i < 16; i++) { size = (size << 8) | head[i]; }
                        header = 16;
                    }
                    else if (size == 0) { size = length - pos; }
                    if (size < header) { return -1; }
                    if (type == "moov") { return ReadMvhd(f, pos + header, Math.Min(pos + size, length)); }
                    pos += size;
                }
                return -1;
            }
        }
        catch (Exception) { return -1; }
    }

    static double ReadMvhd(FileStream f, long start, long end)
    {
        long pos = start;
        for (int hop = 0; hop < 32 && pos + 8 <= end; hop++)
        {
            f.Seek(pos, SeekOrigin.Begin);
            byte[] head = new byte[40];
            int got = f.Read(head, 0, 40);
            if (got < 8) { return -1; }
            long size = ((long)head[0] << 24) | ((long)head[1] << 16) | ((long)head[2] << 8) | (long)head[3];
            string type = Encoding.ASCII.GetString(head, 4, 4);
            if (size < 8) { return -1; }
            if (type == "mvhd")
            {
                long timescale;
                double duration;
                if (head[8] == 0)
                {
                    if (got < 28) { return -1; }
                    timescale = ((long)head[20] << 24) | ((long)head[21] << 16) | ((long)head[22] << 8) | (long)head[23];
                    duration = (double)(((long)head[24] << 24) | ((long)head[25] << 16) | ((long)head[26] << 8) | (long)head[27]);
                }
                else
                {
                    if (got < 40) { return -1; }
                    timescale = ((long)head[28] << 24) | ((long)head[29] << 16) | ((long)head[30] << 8) | (long)head[31];
                    long wide = 0;
                    for (int i = 32; i < 40; i++) { wide = (wide << 8) | head[i]; }
                    duration = (double)wide;
                }
                if (timescale <= 0) { return -1; }
                double seconds = duration / timescale;
                return (seconds > 0 && seconds <= 259200) ? seconds : -1;
            }
            pos += size;
        }
        return -1;
    }

    // The same, on a worker thread with a timeout (a media share can stall): -1 when it did not finish in time.
    public static double Mp4SecondsWithin(string path, int timeoutMs)
    {
        double result = -1;
        Thread worker = new Thread(delegate () { result = Mp4Seconds(path); });
        worker.IsBackground = true;
        worker.Start();
        return worker.Join(timeoutMs) ? result : -1;
    }

    // A watchdog: when Beat() has not been called for stallSeconds the process ends (its scheduled task then starts a fresh copy).
    static long lastBeat = DateTime.UtcNow.Ticks;
    static Thread watchdog;
    public static void Beat() { Interlocked.Exchange(ref lastBeat, DateTime.UtcNow.Ticks); }
    public static void StartWatchdog(int stallSeconds)
    {
        Beat();
        watchdog = new Thread(delegate ()
        {
            for (;;)
            {
                Thread.Sleep(5000);
                long quiet = DateTime.UtcNow.Ticks - Interlocked.Read(ref lastBeat);
                if (quiet > (long)stallSeconds * TimeSpan.TicksPerSecond) { Environment.Exit(4); }
            }
        });
        watchdog.IsBackground = true;
        watchdog.Start();
    }
}
'@

function Initialize-Native {
    if ($null -eq ('ClarixProbe' -as [type])) { Add-Type -TypeDefinition $NativeSource -Language CSharp }
}
#endregion native

function Get-EpochSeconds {
    return ([datetime]::UtcNow - [datetime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)).TotalSeconds
}

function ConvertTo-CreatedKey {
    # A player's identity: its pid AND its creation time, so a reused pid can never inherit the history of an earlier process.
    param([int]$ProcessId, [long]$CreatedFileTime)
    return ("{0}:{1}" -f $ProcessId, $CreatedFileTime)
}

function Get-MediaName {
    # The clip name the dashboard shows is the file name, as Insta names it in its schedule.
    param([string]$Path)
    try { return [IO.Path]::GetFileName($Path) } catch { return $null }
}

function Test-Decoding {
    param($Rate)
    if ($null -eq $Rate) { return $false }
    return ($Rate.cpu -ge $CpuActiveRate) -or ($Rate.mbps -ge $ReadActiveMBps)
}

function Update-ProbeState {
    <#
      The whole decision, pure: a sample in (the time, every player's cumulative counters), the new state out. No process, file or clock is touched here, so a test can feed it
      any story. $Children: objects with Pid, Created (FILETIME), Engine (pid or $null), Cpu (cumulative seconds), Read (cumulative bytes).
      $FindMedia: scriptblock { param($ProcessId) } -> @{ name = <file name or $null>; error = <text or $null> } (called once per new decoding player).
      Returns a hashtable of the per-engine answers, ready for the JSON file.
    #>
    param([hashtable]$State, [double]$Now, [object[]]$Children, [scriptblock]$FindMedia)

    if (-not $State.ContainsKey("startT")) {
        $State.startT = $Now
        $State.prev = @{}        # key -> @{ t; cpu; read; decoding; firstSeenT }
        $State.media = @{}       # key -> @{ name; error; at }
        if (-not $State.ContainsKey("witness")) { $State.witness = @{} }     # key -> @{ witnessed; t }  (the caller may preload what an earlier run of this helper witnessed)
        $State.engines = @{}     # engine pid -> candidate / stable bookkeeping
    }
    $currentKeys = @{}
    $decodingByEngine = @{}
    $enginesSeen = @{}        # every engine that owns at least one player right now, decoding or not: an idle engine is an answer too ("alive, nothing decoding")
    foreach ($c in @($Children)) {
        if ($null -eq $c.Engine) { continue }
        $key = ConvertTo-CreatedKey -ProcessId $c.Pid -CreatedFileTime $c.Created
        $currentKeys[$key] = $true
        $enginesSeen[$c.Engine] = $true
        $before = $State.prev[$key]
        $rate = $null
        if ($null -ne $before) {
            $dt = $Now - $before.t
            $dCpu = $c.Cpu - $before.cpu
            $dRead = $c.Read - $before.read
            if ($dt -gt 0 -and $dCpu -ge 0 -and $dRead -ge 0) { $rate = @{ cpu = $dCpu / $dt; mbps = $dRead / $dt / 1000000.0 } }
        }
        $isDecoding = Test-Decoding $rate
        if ($isDecoding -and -not $State.witness.ContainsKey($key)) {
            # It started decoding during the interval we just measured when we had already seen it NOT decoding (or it did not exist at the last sample, or it appeared after this
            # helper started). A player that was already decoding at the helper's first look gets no start: nobody saw the change.
            $sawBefore = ($before.firstSeenT -gt $State.startT) -or ($before.decoding -eq $false)
            $State.witness[$key] = @{ witnessed = [bool]$sawBefore; t = $(if ($sawBefore) { $Now - (($Now - $before.t) / 2.0) } else { $null }) }
        }
        $firstSeen = if ($null -ne $before) { $before.firstSeenT } else { $Now }
        $decodingFlag = if ($null -ne $rate) { $isDecoding } else { $null }
        $State.prev[$key] = @{ t = $Now; cpu = $c.Cpu; read = $c.Read; decoding = $decodingFlag; firstSeenT = $firstSeen }
        if ($isDecoding) {
            if (-not $decodingByEngine.ContainsKey($c.Engine)) { $decodingByEngine[$c.Engine] = @() }
            $decodingByEngine[$c.Engine] += [PSCustomObject]@{ Key = $key; Pid = $c.Pid; Created = $c.Created; Cpu = $rate.cpu; Mbps = $rate.mbps }
        }
    }
    foreach ($gone in @($State.prev.Keys | Where-Object { -not $currentKeys.ContainsKey($_) })) { $State.prev.Remove($gone) }
    foreach ($gone in @($State.media.Keys | Where-Object { -not $currentKeys.ContainsKey($_) })) { $State.media.Remove($gone) }
    foreach ($gone in @($State.witness.Keys | Where-Object { -not $currentKeys.ContainsKey($_) })) { $State.witness.Remove($gone) }

    $answers = @{}
    $engineIds = @($enginesSeen.Keys) + @($State.engines.Keys) | Sort-Object -Unique
    foreach ($engine in $engineIds) {
        $e = $State.engines[$engine]
        if ($null -eq $e) { $e = @{ candidate = $null; run = 0; stableKey = $null; stableName = $null; stablePid = $null; stableCreated = $null; stableSeenT = 0.0; lastDecodingT = $null }; $State.engines[$engine] = $e }
        $top = $null
        if ($decodingByEngine.ContainsKey($engine)) {
            $e.lastDecodingT = $Now
            $top = @($decodingByEngine[$engine] | Sort-Object -Property @{ Expression = "Cpu"; Descending = $true }, @{ Expression = "Mbps"; Descending = $true })[0]
        }
        $name = $null
        $lookupError = $null
        if ($null -ne $top) {
            $cached = $State.media[$top.Key]
            if ($null -ne $cached -and $null -ne $cached.name) { $name = $cached.name }
            elseif ($null -eq $cached -or (($Now - $cached.at) -ge $NegativeRetrySeconds)) {
                $found = & $FindMedia $top.Pid
                $State.media[$top.Key] = @{ name = $found.name; error = $found.error; at = $Now; all = $found.all; fileSeconds = $found.fileSeconds }      # NOT named length: a hashtable's .length is 1 when the key is missing
                $name = $found.name
                $lookupError = $found.error
            }
            else { $lookupError = $cached.error }
        }
        if ($null -eq $top -or $null -eq $name) { $e.candidate = $null; $e.run = 0 }
        else {
            $candidateKey = $top.Key + "|" + $name
            if ($e.candidate -eq $candidateKey) { $e.run++ } else { $e.run = 1 }
            $e.candidate = $candidateKey
            if ($candidateKey -eq ($e.stableKey + "|" + $e.stableName)) { $e.stableSeenT = $Now }
            elseif ($e.run -ge $StableSamples) {
                $e.stableKey = $top.Key; $e.stableName = $name; $e.stablePid = $top.Pid; $e.stableCreated = $top.Created; $e.stableSeenT = $Now
            }
        }
        if ($null -ne $e.stableName -and ($Now - $e.stableSeenT) -gt $HoldSeconds) {
            $e.stableKey = $null; $e.stableName = $null; $e.stablePid = $null; $e.stableCreated = $null
        }
        $w = if ($null -ne $e.stableKey) { $State.witness[$e.stableKey] } else { $null }
        $answers["$engine"] = [ordered]@{
            decoding        = ($null -ne $top)
            media           = $e.stableName
            player_pid      = $e.stablePid
            player_created  = $e.stableCreated
            witnessed       = [bool]($null -ne $w -and $w.witnessed)
            first_decoding_t = $(if ($null -ne $w -and $w.witnessed) { [math]::Round($w.t, 3) } else { $null })
            last_decoding_t = $(if ($null -ne $e.lastDecodingT) { [math]::Round($e.lastDecodingT, 3) } else { $null })
            error           = $lookupError
            # diagnostics (the sender ignores these): every media file the chosen player holds open, and every player of this engine that is decoding right now
            duration_s      = $(if ($null -ne $e.stableKey -and $null -ne $State.media[$e.stableKey]) { $State.media[$e.stableKey].fileSeconds } else { $null })      # the clip's own length from its file header (MP4/MOV), when it could be read
            open_files      = $(if ($null -ne $top -and $null -ne $State.media[$top.Key]) { @($State.media[$top.Key].all) } else { @() })
            decoders        = @($(if ($decodingByEngine.ContainsKey($engine)) { $decodingByEngine[$engine] | ForEach-Object { "{0}:{1:N2}c:{2:N2}MB/s" -f $_.Pid, $_.Cpu, $_.Mbps } }))
        }
    }
    return $answers
}

function Read-SavedWitnesses {
    # After a helper restart the starts it already witnessed are kept, keyed by player pid + creation time (a reused pid cannot inherit one) and the clip name.
    param([string]$Path)
    $saved = @{}
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return $saved }
        $doc = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($doc.v -ne $StateVersion) { return $saved }
        foreach ($p in $doc.engines.PSObject.Properties) {
            $v = $p.Value
            if ($v.witnessed -eq $true -and $null -ne $v.player_pid -and $null -ne $v.first_decoding_t) {
                $saved[(ConvertTo-CreatedKey -ProcessId ([int]$v.player_pid) -CreatedFileTime ([long]$v.player_created))] = @{ witnessed = $true; t = [double]$v.first_decoding_t }
            }
        }
    }
    catch { }
    return $saved
}

function Write-ProbeState {
    # Atomic: a reader sees the old file or the new one, never half of one.
    param([string]$Path, [double]$Now, [hashtable]$Engines, [string]$Problem)
    $dir = Split-Path -Path $Path -Parent
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $doc = [ordered]@{ v = $StateVersion; t = [math]::Round($Now, 3); interval_s = $IntervalSeconds; engines = $Engines; error = $Problem }
    $json = $doc | ConvertTo-Json -Depth 6 -Compress
    $tmp = $Path + ".tmp"
    [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Resolve-PlayerOwners {
    <#
      Fills in the owner engine of every player in $Rows (objects with Id and Created), using ONE query for all of them, and only when some player has no known owner yet. Found live on
      MAIN on 2026-11-19: it carries about 50 idle leftover players, and asking Windows about each one separately took longer than the 90 s watchdog, so the first cycle never finished and the
      helper wrote nothing. The owner is the player's PARENT process (the engine that started it; the same rule the sender's own pause detection uses). A pid that is gone is forgotten, a pid
      that comes back with another creation time is asked about again, and a player whose owner could not be read is asked about again no sooner than every 30 s.
      $ReadParents: scriptblock returning a hashtable of pid -> parent pid for every MServer.exe (one WMI query in service). $Now: seconds.
    #>
    param([hashtable]$OwnerCache, [object[]]$Rows, [scriptblock]$ReadParents, [double]$Now)
    $present = @{}
    foreach ($r in $Rows) { $present[[int]$r.Id] = $true }
    foreach ($id in @($OwnerCache.Keys)) { if (-not $present.ContainsKey($id)) { $OwnerCache.Remove($id) } }
    $needs = @($Rows | Where-Object {
            $c = $OwnerCache[[int]$_.Id]
            $null -eq $c -or $c.created -ne $_.Created -or ($null -eq $c.engine -and ($Now - $c.triedAt) -ge 30.0)
        })
    if ($needs.Count -gt 0) {
        $parents = @{}
        try { $parents = & $ReadParents } catch { $parents = @{} }
        foreach ($r in $needs) {
            $engine = $null
            if ($parents.ContainsKey([int]$r.Id)) { $engine = [int]$parents[[int]$r.Id] }
            $OwnerCache[[int]$r.Id] = @{ created = $r.Created; engine = $engine; triedAt = $Now }
        }
    }
}

function Get-PlayerChildren {
    # Every MServer.exe with its owner engine and its counters.
    param([hashtable]$OwnerCache)
    $rows = @()
    $procs = [Diagnostics.Process]::GetProcessesByName("MServer")
    try {
        foreach ($p in $procs) {
            $cpu = 0.0; $read = 0.0; $created = [long]0
            if (-not [ClarixProbe]::Counters($p.Id, [ref]$cpu, [ref]$read, [ref]$created)) { continue }
            $rows += [PSCustomObject]@{ Id = [int]$p.Id; Created = $created; Cpu = $cpu; Read = $read }
        }
    }
    finally { foreach ($p in $procs) { $p.Dispose() } }
    $readParents = {
        $map = @{}
        foreach ($cim in @(Get-CimInstance -ClassName Win32_Process -Filter "Name='MServer.exe'" -ErrorAction SilentlyContinue)) { $map[[int]$cim.ProcessId] = [int]$cim.ParentProcessId }
        return $map
    }
    Resolve-PlayerOwners -OwnerCache $OwnerCache -Rows $rows -ReadParents $readParents -Now (Get-EpochSeconds)
    $list = @()
    foreach ($r in $rows) {
        $owner = $OwnerCache[$r.Id]
        $list += [PSCustomObject]@{ Pid = $r.Id; Created = $r.Created; Engine = $(if ($owner) { $owner.engine } else { $null }); Cpu = $r.Cpu; Read = $r.Read }
    }
    return $list
}

function Start-ProbeLoop {
    Initialize-Native
    if (-not [Environment]::Is64BitProcess) { throw "insta_player_probe.ps1 needs a 64-bit PowerShell" }
    [ClarixProbe]::StartWatchdog($StallSeconds)
    try { [Diagnostics.Process]::GetCurrentProcess().PriorityClass = [Diagnostics.ProcessPriorityClass]::BelowNormal } catch { }    # never compete with the playout for the processor
    $state = @{}
    $owners = @{}
    $first = $true
    $done = 0
    $find = {
        param($ProcessId)
        $timedOut = $false; $err = $null
        $paths = [ClarixProbe]::OpenMediaFiles([int]$ProcessId, [string[]]$MediaExtensions, $LookupTimeoutMs, [ref]$timedOut, [ref]$err)
        if ($timedOut) {
            # a hung read cannot be cancelled: say so, then end this process so its task starts a clean one
            try { Write-ProbeState -Path $StatePath -Now (Get-EpochSeconds) -Engines @{} -Problem $err } catch { }
            exit 3
        }
        $name = if (@($paths).Count -gt 0) { Get-MediaName -Path @($paths)[0] } else { $null }
        $everyName = @(@($paths) | ForEach-Object { Get-MediaName -Path $_ } | Select-Object -First 6)
        $length = $null
        if ($name) { $seconds = [ClarixProbe]::Mp4SecondsWithin(@($paths)[0], 3000); if ($seconds -gt 0) { $length = [math]::Round($seconds, 1) } }
        return @{ name = $name; all = $everyName; fileSeconds = $length; error = $(if ($err) { $err } elseif (-not $name) { "no media file open" } else { $null }) }
    }
    while ($true) {
        $cycleStart = Get-EpochSeconds
        $problem = $null
        $answers = @{}
        try {
            $children = @(Get-PlayerChildren -OwnerCache $owners)
            if ($first) {
                $state.witness = Read-SavedWitnesses -Path $StatePath      # starts witnessed before a restart of this helper
                $first = $false
            }
            $answers = Update-ProbeState -State $state -Now $cycleStart -Children $children -FindMedia $find
        }
        catch { $problem = ($_.Exception.GetType().Name + ": " + $_.Exception.Message) }
        try { Write-ProbeState -Path $StatePath -Now (Get-EpochSeconds) -Engines $answers -Problem $problem } catch { }
        [ClarixProbe]::Beat()
        $done++
        if ($Cycles -gt 0 -and $done -ge $Cycles) { return }
        $sleep = $IntervalSeconds - ((Get-EpochSeconds) - $cycleStart)
        if ($sleep -gt 0.05) { Start-Sleep -Milliseconds ([int]($sleep * 1000)) }
    }
}

if ($MyInvocation.InvocationName -ne ".") { Start-ProbeLoop }

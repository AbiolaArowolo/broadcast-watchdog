<#
.SYNOPSIS
  Watches Insta Playout on this machine (main) and sends a heartbeat to the central Watchdog
  listener on Core. Detection only: reads process state, never touches Insta Playout's own
  files or configuration, never restarts anything. vmix and ZIXI are explicitly ignored by design.

.NOTES
  PLAYERS. Each Insta Playout "instance" is a pair of processes sharing one exe path: a small
  ~3-thread launcher and a large ~100-150-thread engine, started within seconds of each other.
  Nothing about a process says which feed it is (same exe, empty command line, no window title).

  Per the owner, "player2 is Caribbean": the pair that started first is "usa" and the second is
  "caribbean". That start-order rule is only used the FIRST time a pair is seen. After that the
  feed is remembered by process id (and saved to state\feed-bindings.json, so it survives a
  restart of this script). The old rule re-labelled by position every cycle, so when the USA
  player died the surviving Caribbean player was reported as USA and the wrong tile went red.
  Now a dead player is simply absent, and its tile reports "Player Down".
  If BOTH players die and one comes back, the start-order rule applies again; nothing on the
  machine can tell them apart.

  Only "Insta Playout" and "Insta Playout 2" are live. Folders 3 and 4 exist but are dormant,
  and their processes look identical. A third pair is counted (extra_instances_ignored) and never
  named or shown.

  MOTION. Measured on air (2026-10-10): Insta writes no file continuously (the playlist file
  changes at an item change, and playlist_position.txt / runningstatus.txt are written once at
  start or not at all), so file times say nothing about playback. What IS steady is the engine's
  own work: 1.0-1.6 cores per engine, every 10 s window. So each cycle this script measures how
  much CPU time each engine used since the last cycle and tracks "seconds since the engine last
  did real work". The listener turns that into yellow at 45 s and red at 60 s.
  This proves the player is WORKING, not that the picture is moving. Whether a paused player's
  CPU falls below the floor has not been measured (it needs a supervised pause), so see
  the unpublished design notes before relying on it for pauses specifically.

  NOW PLAYING. Each channel's own Settings\Mainplaylist.xml is the live playlist (the whole day,
  e.g. 65 items). Insta colours the rows: the item ON AIR is BackgroundColor "Olive" and the
  one cued next is "SteelBlue"; its SubItem_1 is the time it started and SubItem_5 its length.
  Checked 2026-10-10 against the shared daily log on both channels: the Olive item started at
  the exact second the previous item's log line ended (20:06:27 and 19:30:33). Until 2026-10-11
  this code took the LAST file named in the XML, which is just the last item of the day, and
  showed it as "now playing"; that was wrong. runningstatus.txt holds the index of the last
  FINISHED item, so it is not used. The shared daily log is written when an item ENDS, so it
  cannot name the current item either. If no row is Olive, nothing is reported (never a guess).

  ITEM CHANGES (2026-11-08). Measured live on 2026-11-07, each new item reached Core 8 to 16 s after it started, because the loop slept a flat 10 s. The wait
  now ends early when Insta rewrites a channel's Mainplaylist.xml or runningstatus.txt (their time and size are looked at once a second; the status file is
  only a trigger to look again sooner, never read for its content) and the change has held for a second look. See the item-change-wait region.
#>

param(
    # Tailscale first: WireGuard encrypts the key and the heartbeat end to end. The LAN is only the fallback below.
    [string]$ListenerUrl = "http://100.64.0.10:8420/heartbeat",
    # Used only when the first address fails, and left again on the next cycle. Cleartext but private: set "" to refuse any cleartext path.
    [string]$FallbackListenerUrl = "http://192.168.7.183:8420/heartbeat",
    # A second listener on another network (the standby) gets a best-effort copy of each heartbeat, so it can take over alerting if Core dies. "" switches the copy off.
    [string]$StandbyListenerUrl = "https://standby.corp.example/heartbeat",
    [int]$IntervalSeconds = 10,
    # The Site C feed (the unpublished design notes): the encoder's two multicast streams, counted on this PC and reported inside the heartbeat. $false switches it off here.
    [bool]$SiteCFeedMonitor = $true,
    [string]$SiteCFeedGroup = "224.1.1.1",
    [int[]]$SiteCFeedPorts = @(5004, 5005),
    [string]$SiteCFeedLanPrefix = "192.168.7.",
    # The encoder reader (the unpublished design notes part 8): this PC reads the four stream encoders on the studio network in the background and puts what it read in the heartbeat (field
    # `encoder_status`), so the standby has the encoders even while Core is down. $false switches it off here, and it is off by itself while the login file below does not exist.
    [bool]$EncoderMonitor = $true,
    [string]$EncoderLoginFile = "C:\ClarixWatchdog\edge\encoder.login",
    [int]$EncoderPollSeconds = 5,
    [int]$PairWindowSeconds = 10,  # processes starting within this many seconds of each other are one pair
    # The read-only player helper (edge/main/insta_player_probe.ps1, run as its own task) writes which clip each Insta engine's player is decoding. When the file is missing, old, odd or from the
    # future this sender behaves exactly as it did before the helper existed. "" switches the reading off.
    [string]$PlayerStatePath = "C:\ProgramData\ClarixWatchdog\player_state.json",
    # Insta Playout 5.2.0 (installed 2026-12-07) keeps each channel's live state under this folder, in Playout1, Playout2, ... (the unpublished design notes). It is the profile of the
    # account Insta runs as on MAIN, written out in full: the sender task runs as a different account, so its own profile would be the wrong place.
    [string]$Insta52Root = "C:\Users\station\AppData\Local\Insta Playout",
    # On MAIN the sender also tells Core when a channel stands still (paused, frozen, not advancing), in SITE-B's event form (the unpublished design notes section 10). $false switches the events off here.
    [bool]$StandstillEvents = $true,
    # Shared secret the listener requires in the X-Watchdog-Token header, kept in a locked-down file.
    [string]$TokenFile = "C:\ClarixWatchdog\edge\watchdog.token",
    [string]$StateDir = (Join-Path $PSScriptRoot "state")
)

$ErrorActionPreference = "Stop"

function Write-Log {
    param([string]$Message)
    $dir = Join-Path $PSScriptRoot "logs"
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $file = Join-Path $dir ("heartbeat-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    if (Test-LogFull -Path $file -MaxBytes $LogMaxBytes) { return }   # a day's log never grows past the cap
    Add-Content -Path $file -Value ("{0} {1}" -f (Get-Date -Format "o"), $Message)
}

#region log-hygiene
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py checks it).
# The senders write only a small daily log of start-up and failure lines, but nothing used to delete it. Now: a day's file is capped,
# files older than $LogKeepDays are removed once a day, and a repeating failure is noted at most once every 5 minutes.
$LogKeepDays = 14
$LogMaxBytes = 1048576        # 1 MB per day
$script:LogPruneDay = $null
$script:FailureLog = @{}

function Remove-OldLogs {
    # Deletes this sender's OWN daily files (heartbeat-*.log) older than $KeepDays days and nothing else. Returns how many were removed.
    param([string]$Dir, [int]$KeepDays, [datetime]$Now = (Get-Date))
    if (-not (Test-Path -LiteralPath $Dir)) { return 0 }
    $cutoff = $Now.AddDays(-$KeepDays)
    $removed = 0
    foreach ($file in @(Get-ChildItem -LiteralPath $Dir -File -Filter "heartbeat-*.log" -ErrorAction SilentlyContinue)) {
        if ($file.LastWriteTime -lt $cutoff) {
            try { Remove-Item -LiteralPath $file.FullName -Force -ErrorAction Stop; $removed++ } catch { }
        }
    }
    return $removed
}

function Test-LogFull {
    param([string]$Path, [long]$MaxBytes)
    return ((Test-Path -LiteralPath $Path) -and ((Get-Item -LiteralPath $Path).Length -gt $MaxBytes))
}

function Get-FailureLogDecision {
    # A send failure repeats every cycle during an outage. Say so the first time, then at most once per $EverySeconds with a count.
    param([hashtable]$State, [double]$MonoSeconds, [double]$EverySeconds = 300)
    $last = $State["last"]
    if ($null -eq $last -or ($MonoSeconds - $last) -ge $EverySeconds) {
        $suppressed = [int]$State["suppressed"]
        $State["last"] = $MonoSeconds
        $State["suppressed"] = 0
        return @{ log = $true; suppressed = $suppressed }
    }
    $State["suppressed"] = [int]$State["suppressed"] + 1
    return @{ log = $false; suppressed = 0 }
}
#endregion log-hygiene

#region send-with-fallback
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py checks it; edge/tests/Test-SendFallback.ps1 tests how it behaves).
# The key crosses a network on every heartbeat. Tailscale (WireGuard) is encrypted end to end; the LAN is not. So the sender tries the Tailscale address
# first and uses the LAN address only when that fails, and goes back to Tailscale on the very next cycle (it never sticks to the fallback).
# A 401 or 403 is the LISTENER answering "not this key / not for this machine": the other path would say the same, so it is not tried.
$script:FallbackLog = @{}       # rate-limits the "using the fallback address" note, like $script:FailureLog does for failures

function Get-ListenerUrls {
    param([string]$Primary, [string]$Fallback)
    $urls = @($Primary)
    if (-not [string]::IsNullOrWhiteSpace($Fallback) -and $Fallback.Trim() -ne $Primary) { $urls += $Fallback.Trim() }
    return $urls
}

function Send-Heartbeat {
    # Posts $BodyBytes to each address in turn until one accepts it. Returns @{ ok; url; index; refused; error }.
    # The token travels in a header, not the URL: URLs end up in proxy and access logs.
    param([string[]]$Urls, [byte[]]$BodyBytes, [string]$Token)
    $lastError = $null
    for ($i = 0; $i -lt $Urls.Count; $i++) {
        $timeout = if ($i -lt $Urls.Count - 1) { 3 } else { 8 }      # a dead first path costs 3 s, not the whole cycle
        try {
            Invoke-RestMethod -Uri $Urls[$i] -Method Post -Body $BodyBytes -ContentType "application/json; charset=utf-8" -Headers @{ "X-Watchdog-Token" = $Token } -TimeoutSec $timeout | Out-Null
            return @{ ok = $true; url = $Urls[$i]; index = $i; refused = $null; error = $null }
        }
        catch {
            $statusCode = $null
            if ($_.Exception.Response) { $statusCode = [int]$_.Exception.Response.StatusCode }
            if ($statusCode -eq 401 -or $statusCode -eq 403) {
                return @{ ok = $false; url = $Urls[$i]; index = $i; refused = $statusCode; error = $_.Exception.Message }
            }
            $lastError = $_.Exception.Message
        }
    }
    return @{ ok = $false; url = $null; index = -1; refused = $null; error = $lastError }
}
#endregion send-with-fallback

#region standby-copy
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py checks it; edge/tests/Test-StandbyCopy.ps1 tests how it behaves).
# A second, independent listener (the STANDBY, on another network) gets a copy of every heartbeat so it can take over alerting if Core dies. The copy is best effort
# and must never hurt the real post to Core, which has already been sent when this runs: it goes out in the BACKGROUND (this function does not wait for the answer),
# with a 3 second limit, once (no retry), and a failure is only a rate-limited note in the log. It carries the same key this machine already uses, in the header only,
# plus `primary_ok`: whether THIS machine's post to Core was accepted, which the standby weighs before it ever takes over. An empty address switches the copy off.
$script:StandbyLog = @{}          # rate-limits the "standby copy failed" note, like $script:FailureLog does for Core
$script:StandbyPending = $null    # the copy still in flight from the previous cycle (its result is read at the start of the next one)
$script:StandbyClient = $null

function Add-PrimaryFlag {
    # The heartbeat JSON with "primary_ok": true/false added at the end. Anything that is not a JSON object is returned unchanged.
    param([string]$Json, [bool]$Ok)
    $text = ([string]$Json).Trim()
    if (-not $text.StartsWith("{") -or -not $text.EndsWith("}")) { return $Json }
    $head = $text.Substring(0, $text.Length - 1).TrimEnd()
    $flag = if ($Ok) { "true" } else { "false" }
    if ($head.EndsWith("{")) { return $head + '"primary_ok":' + $flag + "}" }
    return $head + ',"primary_ok":' + $flag + "}"
}

function Get-StandbyClient {
    if ($null -eq $script:StandbyClient) {
        Add-Type -AssemblyName System.Net.Http
        try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
        $client = [System.Net.Http.HttpClient]::new()
        $client.Timeout = [TimeSpan]::FromSeconds(3)
        $script:StandbyClient = $client
    }
    return $script:StandbyClient
}

function Get-StandbyProblem {
    # What went wrong with the copy sent in the previous cycle, as a short sentence; $null if it went fine or is still in flight.
    param($Task)
    if ($null -eq $Task -or -not $Task.IsCompleted) { return $null }
    if ($Task.IsFaulted) { return $Task.Exception.GetBaseException().Message }
    if ($Task.IsCanceled) { return "no answer within 3 seconds" }
    $code = [int]$Task.Result.StatusCode
    $Task.Result.Dispose()
    if ($code -ge 400) {
        if ($code -eq 401 -or $code -eq 403) { return "HTTP $code, the standby refused this machine's key" }
        return "HTTP $code"
    }
    return $null
}

function Write-StandbyNote {
    param([string]$Problem)
    $decision = Get-FailureLogDecision -State $script:StandbyLog -MonoSeconds (Get-MonotonicSeconds)
    if ($decision.log) { Write-Log "NOTE: the copy to the standby listener failed ($Problem); Core was not affected ($($decision.suppressed) more since the last note)." }
}

function Send-StandbyCopy {
    param([string]$Url, [string]$Json, [bool]$PrimaryOk, [string]$Token)
    if ([string]::IsNullOrWhiteSpace($Url)) { return }
    try {
        $problem = Get-StandbyProblem -Task $script:StandbyPending
        $script:StandbyPending = $null
        if ($problem) { Write-StandbyNote -Problem $problem }
        $client = Get-StandbyClient          # loads the web library first: its types do not exist until then
        $request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Post, $Url.Trim())
        $request.Content = [System.Net.Http.StringContent]::new((Add-PrimaryFlag -Json $Json -Ok $PrimaryOk), [Text.Encoding]::UTF8, "application/json")
        [void]$request.Headers.TryAddWithoutValidation("X-Watchdog-Token", $Token)
        $script:StandbyPending = $client.SendAsync($request)
    }
    catch {
        $script:StandbyPending = $null
        try { Write-StandbyNote -Problem $_.Exception.Message } catch { }
    }
}
#endregion standby-copy

#region site_c-feed
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py checks it; edge/tests/Test-SiteCFeed.ps1 tests how it behaves).
# The Site C feed (the unpublished design notes): the encoder sends two multicast streams (UDP 5004 and 5005) that this PC can hear. This region listens to them all the time and
# puts what it heard since the last heartbeat into the heartbeat itself (field `site_c_feed`), so Core and the standby both learn about the streams from the one message that
# already goes to both. It only LISTENS: it sends nothing, and a fault in it can never stop the heartbeat (the caller reads a short report either way).
# Two details that matter: the sockets stay open between heartbeats with a big buffer and are drained every second while the sender sleeps (a reader that wakes up only once
# every ten seconds would lose packets and report a falsely low rate), and the rate is the average over the WHOLE window since the last report.
$script:SiteCFeed = $null          # the open listener, or $null
$script:SiteCLastError = ""        # the last reason it could not listen, so the log says it once instead of every ten seconds
# The per-second readings (the unpublished design notes, "The per-second readings"): every one-second drain closes a SAMPLE per stream, the rate over the time it really measured,
# and each heartbeat carries the new samples next to the ten-second figures. They are for the dashboard's chart only: the alarm rules still read the ten-second figures.
$script:SiteCMinSampleSeconds = 0.25   # a stretch shorter than this is not closed as a sample; its bytes go into the next one, none are lost
$script:SiteCKeepSamples = 60          # the most samples held per stream if no report is made for a while (a stuck cycle can never grow the list)
$script:SiteCReportSamples = 30        # the most one heartbeat carries per stream: the newest ones

function Test-MulticastAddress {
    param([string]$Address)
    $first = ([System.Net.IPAddress]::Parse($Address)).GetAddressBytes()[0]
    return ($first -ge 224 -and $first -le 239)
}

function Get-SiteCLanIp {
    param([string]$Prefix)
    try {
        $found = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -like "$Prefix*" } | Select-Object -First 1
        if ($found) { return [string]$found.IPAddress }
    } catch { }
    return $null
}

function Close-SiteCFeed {
    param($Feed)
    if ($null -eq $Feed) { return }
    foreach ($key in @($Feed.streams.Keys)) {
        $udp = $Feed.streams[$key].udp
        try { if ($Feed.multicast) { $udp.DropMulticastGroup([System.Net.IPAddress]::Parse($Feed.group)) } } catch { }
        try { $udp.Close() } catch { }
    }
}

function Open-SiteCFeed {
    param([string]$Group, [int[]]$Ports, [string]$InterfaceIp, [double]$MonoSeconds)
    $multicast = Test-MulticastAddress -Address $Group
    $feed = @{ ip = $InterfaceIp; group = $Group; multicast = $multicast; streams = [ordered]@{}; mark = $MonoSeconds; sampleMark = $MonoSeconds }
    try {
        foreach ($port in $Ports) {
            $udp = New-Object System.Net.Sockets.UdpClient
            $feed.streams["$port"] = @{ udp = $udp; packets = 0; bytes = 0; idle = 0.0; sPackets = 0; sBytes = 0; samples = (New-Object System.Collections.Generic.List[object]) }       # registered first, so a failure further down still closes it
            $udp.ExclusiveAddressUse = $false
            $udp.Client.SetSocketOption([System.Net.Sockets.SocketOptionLevel]::Socket, [System.Net.Sockets.SocketOptionName]::ReuseAddress, $true)
            try { $udp.Client.ReceiveBufferSize = 16 * 1024 * 1024 } catch { }
            $bindTo = if ($multicast) { [System.Net.IPAddress]::Any } else { [System.Net.IPAddress]::Parse($Group) }
            $udp.Client.Bind((New-Object System.Net.IPEndPoint($bindTo, $port)))
            if ($multicast) { $udp.JoinMulticastGroup([System.Net.IPAddress]::Parse($Group), [System.Net.IPAddress]::Parse($InterfaceIp)) }
        }
    }
    catch {
        Close-SiteCFeed -Feed $feed
        throw
    }
    return $feed
}

function Receive-SiteCFeed {
    param($Feed)
    $remote = New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Any, 0)
    foreach ($key in @($Feed.streams.Keys)) {
        $stream = $Feed.streams[$key]
        while ($stream.udp.Available -gt 0) {
            $data = $stream.udp.Receive([ref]$remote)
            $stream.packets++
            $stream.bytes += $data.Length
            $stream.sPackets++
            $stream.sBytes += $data.Length
        }
    }
}

# Closes the stretch since the last sample: for each stream the rate is bytes x 8 over the time MEASURED on the monotonic clock (a busy second is not pretended to be a full
# one). A stretch under a quarter of a second is left open, so the next call covers it and no byte goes missing.
function Add-SiteCSecond {
    param($Feed, [double]$MonoSeconds)
    $span = $MonoSeconds - $Feed.sampleMark
    if ($span -lt $script:SiteCMinSampleSeconds) { return }
    $Feed.sampleMark = $MonoSeconds
    foreach ($key in @($Feed.streams.Keys)) {
        $stream = $Feed.streams[$key]
        $stream.samples.Add(@{ end = $MonoSeconds; span = $span; mbit = [math]::Round($stream.sBytes * 8 / $span / 1000000, 3); packets = [int]$stream.sPackets })
        if ($stream.samples.Count -gt $script:SiteCKeepSamples) { $stream.samples.RemoveAt(0) }
        $stream.sBytes = 0
        $stream.sPackets = 0
    }
}

# The newest samples of one stream as [age, span, Mbit/s, packets] rows (age = seconds before this report), oldest first; the list is emptied, so a sample is sent once.
# The leading comma keeps PowerShell from flattening a single row into plain numbers.
function Get-SiteCSampleRows {
    param($Stream, [double]$MonoSeconds)
    $rows = New-Object System.Collections.Generic.List[object]
    $count = $Stream.samples.Count
    for ($i = [math]::Max(0, $count - $script:SiteCReportSamples); $i -lt $count; $i++) {
        $sample = $Stream.samples[$i]
        $rows.Add(@([math]::Round([math]::Max($MonoSeconds - $sample.end, 0), 1), [math]::Round($sample.span, 2), $sample.mbit, $sample.packets))
    }
    $Stream.samples.Clear()
    return ,$rows.ToArray()
}

function Read-SiteCFeed {
    param($Feed, [double]$MonoSeconds)
    Receive-SiteCFeed -Feed $Feed
    Add-SiteCSecond -Feed $Feed -MonoSeconds $MonoSeconds        # the newest sample ends at report time, so the chart is as fresh as this report
    $window = [math]::Max($MonoSeconds - $Feed.mark, 0.001)
    $Feed.mark = $MonoSeconds
    $streams = @{}
    $seconds = @{}
    foreach ($key in @($Feed.streams.Keys)) {
        $stream = $Feed.streams[$key]
        # How long there has been no packet at all: it grows by one window for each empty window and goes back to zero at the first packet.
        $stream.idle = if ($stream.packets -gt 0) { 0.0 } else { $stream.idle + $window }
        $streams[$key] = @{ mbit_per_s = [math]::Round($stream.bytes * 8 / $window / 1000000, 3); packets = [int]$stream.packets; idle_seconds = [math]::Round($stream.idle, 1) }
        $stream.packets = 0
        $stream.bytes = 0
        $seconds[$key] = Get-SiteCSampleRows -Stream $stream -MonoSeconds $MonoSeconds
    }
    return @{ listening = $true; window_seconds = [math]::Round($window, 1); error = ""; streams = $streams; seconds = $seconds }
}

function Get-SiteCFeedReport {
    param([string]$Group, [int[]]$Ports, [string]$LanPrefix, [double]$MonoSeconds, [string]$InterfaceIp = "")
    $ip = if ($InterfaceIp) { $InterfaceIp } else { Get-SiteCLanIp -Prefix $LanPrefix }
    if ($null -ne $script:SiteCFeed -and $script:SiteCFeed.ip -ne $ip) { Close-SiteCFeed -Feed $script:SiteCFeed; $script:SiteCFeed = $null }
    try {
        if ($null -eq $script:SiteCFeed) {
            if (-not $ip) { throw "no LAN address found on this PC" }
            $script:SiteCFeed = Open-SiteCFeed -Group $Group -Ports $Ports -InterfaceIp $ip -MonoSeconds $MonoSeconds
        }
        return (Read-SiteCFeed -Feed $script:SiteCFeed -MonoSeconds $MonoSeconds)
    }
    catch {
        Close-SiteCFeed -Feed $script:SiteCFeed
        $script:SiteCFeed = $null
        $reason = ([string]$_.Exception.Message) -replace "[^\x20-\x7e]", "?"
        if ($reason.Length -gt 80) { $reason = $reason.Substring(0, 80) }
        # "cannot listen" is its own answer, never "stream lost": the listener ignores this PC for the judgement until it can hear again.
        return @{ listening = $false; window_seconds = 1; error = $reason; streams = @{}; seconds = @{} }
    }
}

function Wait-WithSiteCDrain {
    param([int]$Seconds)
    for ($i = 0; $i -lt $Seconds; $i++) {
        Start-Sleep -Seconds 1
        if ($null -ne $script:SiteCFeed) {
            try {
                Receive-SiteCFeed -Feed $script:SiteCFeed
                Add-SiteCSecond -Feed $script:SiteCFeed -MonoSeconds (Get-MonotonicSeconds)       # one sample per stream for every second slept
            } catch { }
        }
    }
}

function Get-SiteCLogLine {
    param($Report)
    if ($Report.listening) { $script:SiteCLastError = ""; return $null }
    if ($Report.error -eq $script:SiteCLastError) { return $null }
    $script:SiteCLastError = $Report.error
    return "NOTE: the Site C feed monitor cannot listen ($($Report.error)). The heartbeat says so; nothing else is affected."
}
#endregion site_c-feed

#region encoder-reader
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py and ops/test_encoder_reader.py check it; edge/tests/Test-EncoderReader.ps1 tests how it behaves).
# The encoder reader (the unpublished design notes part 8). The four stream encoders answer only on the studio network, which this PC is on. This region reads each one's status page
# (GET /get_status, the page's own read-only request; nothing else is ever asked) every few seconds IN THE BACKGROUND and puts the newest FINISHED reading of each into the heartbeat
# (field `encoder_status`), so Core and the standby both learn about the encoders from the one message that already goes to both, even while Core is down.
# Safe by construction: it only READS; each read runs in its own runspace with a time limit on every request, so a slow or dead encoder can never hold a heartbeat up; every fault is a failed
# reading and never an exception into the loop; the encoder login comes from a locked-down file (missing means the reader is simply off) and is never logged or sent; and a stream key or a
# password in a reply is masked HERE, before anything leaves this PC.
$script:EncoderUnits = [ordered]@{ site_c = "192.168.7.166"; usa_roku = "192.168.7.168"; caribbean_roku = "192.168.7.167"; usa_backup = "192.168.7.169" }
$script:EncoderState = @{}              # per encoder: the newest finished reading and the read still in flight
$script:EncoderPool = $null             # the runspaces the reading runs in
$script:EncoderLog = @{}                # rate-limits the "encoder reader failed" note, like $script:FailureLog does for failures
$script:EncoderReaderOverride = $null   # tests only: a script block ($Ip) that answers in place of the network, in the foreground
$script:EncoderStuckSeconds = 30        # a read still not finished after this long is abandoned and counted as failed
$script:EncoderMaxChars = 60000         # a masked reply longer than this is not sent

function Get-EncoderMd5Hex {
    # The encoder speaks HTTP Digest, which is MD5: this is the protocol, not a way to keep a secret.
    param([string]$Text)
    $md5 = [System.Security.Cryptography.MD5]::Create()
    try { return (($md5.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)) | ForEach-Object { $_.ToString("x2") }) -join "") }
    finally { $md5.Dispose() }
}

function ConvertFrom-EncoderChallenge {
    # The parameters of a `WWW-Authenticate: Digest ...` header, or $null when it is not one this code can answer (another scheme, no realm or nonce, an algorithm other than MD5).
    param([string]$Header)
    $text = ([string]$Header).Trim()
    if ($text.Length -lt 7 -or $text.Substring(0, 6).ToLowerInvariant() -ne "digest") { return $null }
    $found = @{}
    foreach ($m in [regex]::Matches($text.Substring(6), '([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(?:"([^"\\]*)"|([^\s,"]+))')) {
        $found[$m.Groups[1].Value.ToLowerInvariant()] = if ($m.Groups[2].Success) { $m.Groups[2].Value } else { $m.Groups[3].Value }
    }
    if (-not $found.realm -or -not $found.nonce) { return $null }
    if ($found.algorithm -and $found.algorithm.ToUpperInvariant() -ne "MD5") { return $null }
    $qops = @(([string]$found.qop -split ",") | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ })
    if ($qops.Count -gt 0 -and $qops -notcontains "auth") { return $null }
    $found.qop = if ($qops.Count -gt 0) { "auth" } else { "" }
    return $found
}

function New-EncoderDigestHeader {
    # The `Authorization: Digest ...` header that answers $Challenge for one request. Proven against the three real requests captured from the owner's own browser (ops/encoder_fixtures.py).
    param([string]$User, [string]$Password, [hashtable]$Challenge, [string]$Method, [string]$Uri, [int]$Nc = 1, [string]$Cnonce = "")
    if (-not $Cnonce) {
        $bytes = New-Object byte[] 8
        $rng = [System.Security.Cryptography.RNGCryptoServiceProvider]::new()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $Cnonce = (($bytes | ForEach-Object { $_.ToString("x2") }) -join "")
    }
    $count = "{0:x8}" -f $Nc
    $qop = [string]$Challenge.qop
    $first = Get-EncoderMd5Hex -Text ($User + ":" + $Challenge.realm + ":" + $Password)
    $second = Get-EncoderMd5Hex -Text ($Method + ":" + $Uri)
    $response = if ($qop) { Get-EncoderMd5Hex -Text ($first + ":" + $Challenge.nonce + ":" + $count + ":" + $Cnonce + ":" + $qop + ":" + $second) } else { Get-EncoderMd5Hex -Text ($first + ":" + $Challenge.nonce + ":" + $second) }
    $parts = @(('username="' + $User + '"'), ('realm="' + $Challenge.realm + '"'), ('nonce="' + $Challenge.nonce + '"'), ('uri="' + $Uri + '"'), ('response="' + $response + '"'))
    if ($qop) { $parts += "qop=$qop"; $parts += "nc=$count"; $parts += ('cnonce="' + $Cnonce + '"') }
    return "Digest " + ($parts -join ", ")
}

function Hide-EncoderUrl {
    # An address that can carry a stream key keeps its scheme, its host and port and (for a push) the name of the application, and loses the key and any query. SRT and multicast
    # addresses keep scheme, host and port only.
    param([string]$Url)
    $m = [regex]::Match(([string]$Url).Trim(), '^([A-Za-z][A-Za-z0-9+.-]*)://([^/?#\s]*)([^?#\s]*)')
    if (-not $m.Success) { return $Url }
    $scheme = $m.Groups[1].Value.ToLowerInvariant()
    $server = $m.Groups[2].Value
    $path = $m.Groups[3].Value
    if (@("rtmp", "rtmps", "rtmpt", "http", "https", "rtsp") -contains $scheme) {
        $parts = @($path.Split("/") | Where-Object { $_ -ne "" })
        if ($parts.Count -ge 2) { return ($scheme + "://" + $server + "/" + $parts[0] + "/KEY-MASKED") }
        if ($parts.Count -eq 1) { return ($scheme + "://" + $server + "/KEY-MASKED") }
        return ($scheme + "://" + $server)
    }
    return ($scheme + "://" + $server + $path)
}

function ConvertTo-EncoderMaskedXml {
    # The status reply with what the dashboard never reads taken out (most of its size) and every key and password hidden. Masking twice changes nothing.
    param([string]$Xml)
    if ([string]::IsNullOrEmpty($Xml)) { return "" }
    $text = $Xml
    foreach ($name in @("hls_cache", "hls_mp4_cache", "hls_push_speeds", "trtc_status", "disk", "disk_list", "user", "g4", "wifi", "lan_dhcp")) {
        $text = [regex]::Replace($text, ('(?s)<' + $name + '\b[^>]*?(?:/>|>.*?</' + $name + '>)'), "")
    }
    $text = [regex]::Replace($text, '(?s)<(?<t>ts_url0|flv_url0|fmp4_url0)\b[^>]*>.*?</\k<t>>', "")
    $text = [regex]::Replace($text, '(?s)<(?<t>total_size|left_pics|packs)\b[^>]*>[^<]*</\k<t>>', "")
    $evaluator = [System.Text.RegularExpressions.MatchEvaluator]{ param($m) $m.Groups["open"].Value + (Hide-EncoderUrl -Url $m.Groups["v"].Value) + $m.Groups["close"].Value }
    $text = [regex]::Replace($text, '(?s)(?<open><(?<t>[A-Za-z_][A-Za-z0-9_]*url[A-Za-z0-9_]*)\b[^>]*>)(?<v>[^<]*)(?<close></\k<t>>)', $evaluator)
    $text = [regex]::Replace($text, '(?s)(?<open><(?<t>[A-Za-z_][A-Za-z0-9_]*(?:pass|pwd|token|secret|usersig)[A-Za-z0-9_]*)\b[^>]*>)(?<v>[^<]+)(?<close></\k<t>>)', '${open}MASKED${close}')
    $text = [regex]::Replace($text, '>\s+<', '><')
    return $text
}

function Read-EncoderLogin {
    # @{ user; password } from a one-line file "user:password" (the user is everything before the first colon), or $null: no file, an empty file or a line with no colon means the reader is off.
    param([string]$Path)
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return $null }
        $line = (([string](Get-Content -LiteralPath $Path -Raw -ErrorAction Stop)) -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
        if ([string]::IsNullOrWhiteSpace($line)) { return $null }
        $at = $line.IndexOf(":")
        if ($at -lt 1 -or $at -ge ($line.Length - 1)) { return $null }
        return @{ user = $line.Substring(0, $at).Trim(); password = $line.Substring($at + 1).TrimEnd("`r", "`n") }
    }
    catch { return $null }
}

function Invoke-EncoderGet {
    # One GET with a time limit and a size limit. Returns @{ status; header (WWW-Authenticate); body; tooBig }; throws only when nothing answered at all.
    param([string]$Url, [string]$Authorization = "", [int]$TimeoutMs = 4000, [int]$MaxBytes = 262144)
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.Method = "GET"
    $request.Timeout = $TimeoutMs
    $request.ReadWriteTimeout = $TimeoutMs
    $request.AllowAutoRedirect = $false
    $request.KeepAlive = $false
    $request.Proxy = $null
    $request.Accept = "application/xml, text/xml, */*"
    $request.Headers.Add("X-Requested-With", "XMLHttpRequest")
    if ($Authorization) { $request.Headers.Add("Authorization", $Authorization) }
    try { $response = $request.GetResponse() }
    catch [System.Net.WebException] {
        if ($null -eq $_.Exception.Response) { throw }
        $response = $_.Exception.Response
    }
    try {
        $status = [int]$response.StatusCode
        $header = [string]$response.Headers["WWW-Authenticate"]
        $memory = New-Object System.IO.MemoryStream
        $stream = $response.GetResponseStream()
        $buffer = New-Object byte[] 8192
        while ($memory.Length -le $MaxBytes) {
            $got = $stream.Read($buffer, 0, $buffer.Length)
            if ($got -le 0) { break }
            $memory.Write($buffer, 0, $got)
        }
        $big = $memory.Length -gt $MaxBytes
        return @{ status = $status; header = $header; body = [Text.Encoding]::UTF8.GetString($memory.ToArray()); tooBig = $big }
    }
    finally { $response.Close() }
}

function Read-EncoderStatus {
    # One encoder, one reading: @{ ok; xml (masked); reason }. The first request (no login) gets the challenge, the second answers it, and both name exactly the same address. Never throws.
    param([string]$Ip, [string]$User, [string]$Password, [int]$Port = 80, [int]$TimeoutMs = 4000)
    $uri = "/get_status?_=" + [int64]([DateTime]::UtcNow - (New-Object DateTime 1970, 1, 1)).TotalMilliseconds
    $url = "http://" + $Ip + ":" + $Port + $uri
    try {
        $reply = Invoke-EncoderGet -Url $url -TimeoutMs $TimeoutMs
        if ($reply.status -eq 401) {
            $challenge = ConvertFrom-EncoderChallenge -Header $reply.header
            if ($null -eq $challenge) { return @{ ok = $false; xml = ""; reason = "login challenge not understood" } }
            $reply = Invoke-EncoderGet -Url $url -Authorization (New-EncoderDigestHeader -User $User -Password $Password -Challenge $challenge -Method "GET" -Uri $uri) -TimeoutMs $TimeoutMs
            if ($reply.status -eq 401) { return @{ ok = $false; xml = ""; reason = "login refused" } }
        }
        if ($reply.status -ne 200) { return @{ ok = $false; xml = ""; reason = ("HTTP " + $reply.status) } }
        if ($reply.tooBig) { return @{ ok = $false; xml = ""; reason = "reply too large" } }
        if ($reply.body.IndexOf("<status") -lt 0) { return @{ ok = $false; xml = ""; reason = "not a status page" } }
        $masked = ConvertTo-EncoderMaskedXml -Xml $reply.body
        if ($masked.Length -gt $script:EncoderMaxChars) { return @{ ok = $false; xml = ""; reason = "reply too large" } }
        return @{ ok = $true; xml = $masked; reason = "" }
    }
    catch { return @{ ok = $false; xml = ""; reason = "unreachable" } }
}

function Get-EncoderRunspaceScript {
    # A runspace starts empty, so the script it runs carries the functions the read needs, then reads and stamps the moment it finished on the same stopwatch Get-MonotonicSeconds uses.
    $names = @("Get-EncoderMd5Hex", "ConvertFrom-EncoderChallenge", "New-EncoderDigestHeader", "Invoke-EncoderGet", "Hide-EncoderUrl", "ConvertTo-EncoderMaskedXml", "Read-EncoderStatus")
    $text = ($names | ForEach-Object { "function " + $_ + " {`n" + (Get-Command -Name $_ -CommandType Function).ScriptBlock.ToString() + "`n}" }) -join "`n"
    $text += "`n" + '$script:EncoderMaxChars = 60000' + "`n"
    $text += '$result = Read-EncoderStatus -Ip $args[0] -User $args[1] -Password $args[2] -Port $args[3] -TimeoutMs $args[4]' + "`n"
    $text += '$result.finished = [double][System.Diagnostics.Stopwatch]::GetTimestamp() / [double][System.Diagnostics.Stopwatch]::Frequency' + "`n"
    $text += '$result' + "`n"
    return $text
}

function Start-EncoderRead {
    param([string]$Ip, $Login, [int]$Port, [int]$TimeoutMs)
    if ($null -eq $script:EncoderPool) {
        $script:EncoderPool = [runspacefactory]::CreateRunspacePool(1, 4)
        $script:EncoderPool.Open()
    }
    $shell = [powershell]::Create()
    $shell.RunspacePool = $script:EncoderPool
    [void]$shell.AddScript((Get-EncoderRunspaceScript)).AddArgument($Ip).AddArgument([string]$Login.user).AddArgument([string]$Login.password).AddArgument($Port).AddArgument($TimeoutMs)
    return @{ shell = $shell; handle = $shell.BeginInvoke() }
}

function Complete-EncoderRead {
    # The finished result of a read in flight, or $null while it is still going. A read stuck longer than EncoderStuckSeconds is abandoned and answers as failed.
    param($Run, [double]$ElapsedSeconds)
    if (-not $Run.handle.IsCompleted) {
        if ($ElapsedSeconds -lt $script:EncoderStuckSeconds) { return $null }
        try { $Run.shell.Stop() } catch { }
        try { $Run.shell.Dispose() } catch { }
        return @{ ok = $false; xml = ""; reason = "reader stuck"; finished = (Get-MonotonicSeconds) }
    }
    try {
        $output = $Run.shell.EndInvoke($Run.handle)
        $item = if ($output.Count -gt 0) { $output[$output.Count - 1] } else { $null }
        # A hashtable is also a PSObject, and .BaseObject on a hashtable is a key lookup that finds nothing: only a wrapped value is unwrapped.
        if ($item -isnot [hashtable] -and $item -is [System.Management.Automation.PSObject]) { $item = $item.BaseObject }
        if ($item -isnot [hashtable]) { return @{ ok = $false; xml = ""; reason = "reader fault"; finished = (Get-MonotonicSeconds) } }
        return $item
    }
    catch { return @{ ok = $false; xml = ""; reason = "reader fault"; finished = (Get-MonotonicSeconds) } }
    finally { try { $Run.shell.Dispose() } catch { } }
}

function Get-EncoderStatusReport {
    # The `encoder_status` field of the heartbeat: the newest FINISHED reading of each encoder (a read still in flight is not in it), or $null when there is no login or nothing has finished yet.
    # Each call collects what has finished and starts the next read of an encoder once EncoderPollSeconds have passed since it started; it never waits for the network.
    param($Login, [double]$MonoSeconds, [int]$PollSeconds = 5, [int]$Port = 80, [int]$TimeoutMs = 4000)
    if ($null -eq $Login) { return $null }
    $units = @{}
    foreach ($key in @($script:EncoderUnits.Keys)) {
        if (-not $script:EncoderState.ContainsKey($key)) { $script:EncoderState[$key] = @{ n = 0; has = $false; ok = $false; reason = ""; xml = ""; finished = 0.0; started = -1000000.0; run = $null } }
        $state = $script:EncoderState[$key]
        if ($null -ne $state.run) {
            $done = Complete-EncoderRead -Run $state.run -ElapsedSeconds ($MonoSeconds - $state.started)
            if ($null -ne $done) {
                $state.run = $null
                $state.n = $state.n + 1
                $state.has = $true
                $state.ok = [bool]$done.ok
                $state.reason = [string]$done.reason
                $state.xml = [string]$done.xml
                $state.finished = if ($done.ContainsKey("finished")) { [double]$done.finished } else { $MonoSeconds }
            }
        }
        if ($null -eq $state.run -and ($MonoSeconds - $state.started) -ge $PollSeconds) {
            $state.started = $MonoSeconds
            if ($null -ne $script:EncoderReaderOverride) {
                try { $result = & $script:EncoderReaderOverride $script:EncoderUnits[$key] }
                catch { $result = @{ ok = $false; xml = ""; reason = "reader fault" } }
                $state.n = $state.n + 1
                $state.has = $true
                $state.ok = [bool]$result.ok
                $state.reason = [string]$result.reason
                $state.xml = [string]$result.xml
                $state.finished = $MonoSeconds
            }
            else {
                try { $state.run = Start-EncoderRead -Ip $script:EncoderUnits[$key] -Login $Login -Port $Port -TimeoutMs $TimeoutMs }
                catch { $state.run = $null; $state.n = $state.n + 1; $state.has = $true; $state.ok = $false; $state.reason = "reader fault"; $state.xml = ""; $state.finished = $MonoSeconds }
            }
        }
        if ($state.has) {
            $unit = @{ n = $state.n; ok = $state.ok; age_seconds = [math]::Round([math]::Max($MonoSeconds - $state.finished, 0), 1) }
            if ($state.ok) { $unit.xml = $state.xml } else { $unit.reason = $state.reason }
            $units[$key] = $unit
        }
    }
    if ($units.Count -eq 0) { return $null }
    return @{ version = 1; units = $units }
}
#endregion encoder-reader

#region engine-activity
# Measured on air 2026-10-10: Insta engines used 1.0-1.6 cores and AdMax engines 0.8-1.2 cores,
# steadily, in every 10 s window. 0.30 is far below that and far above an engine that has stopped.
# KEEP THIS REGION IDENTICAL IN BOTH SENDERS (ops/test_edge_senders.py checks it).
$BusyFloorCores = 0.30
$StartupGraceSeconds = 30

function Get-MonotonicSeconds {
    # Seconds on a stopwatch that only ever counts forward at a steady rate. Nobody can move it: not an NTP
    # correction, not daylight saving, not someone setting the clock by hand. Every "how long has it been"
    # in this region uses it, never the wall clock.
    # LEARN: a wall clock answers "what time is it" and may be corrected at any moment; a monotonic clock
    # answers "how much time has passed". Measuring a duration with the wrong one turns a clock correction
    # into a fake stall (MAIN's clock was found 222 s slow on 2026-10-11, and correcting it would have read
    # as 222 s of "no engine activity" and raised a false critical alarm).
    return [double][System.Diagnostics.Stopwatch]::GetTimestamp() / [double][System.Diagnostics.Stopwatch]::Frequency
}

function Update-EngineActivity {
    param(
        [hashtable]$State,        # per-feed memory, owned by the caller and kept between heartbeats
        [string]$Feed,
        [int]$ProcessId,
        [datetime]$ProcessStartUtc,
        $CpuSeconds,              # total processor seconds used by the engine so far, or $null if unreadable
        [datetime]$NowUtc,
        [double]$MonoSeconds = [double]::NaN   # the caller passes Get-MonotonicSeconds; left out (tests), it is derived from $NowUtc
    )
    $tick = if ([double]::IsNaN($MonoSeconds)) { $NowUtc.Ticks / 10000000.0 } else { $MonoSeconds }
    # Uptime still comes from the process start time on the wall clock; it only has to be roughly right
    # (the listener refuses to clear an alarm on an engine under 90 s old), so a clock step is harmless here.
    $uptime = [math]::Max(0, ($NowUtc - $ProcessStartUtc).TotalSeconds)
    $mem = $State[$Feed]
    if ($null -eq $mem) {
        $mem = @{ pid = $null; cpu = $null; wallTick = $null; lastBusyTick = $tick; steady = 0.0 }
        $State[$Feed] = $mem
    }

    $telemetry = [ordered]@{
        advance_monitoring_model = "engine_cpu_activity"
        advance_alarm_eligible   = $true
        engine_uptime_seconds    = [math]::Round($uptime, 0)
    }

    if ($null -eq $CpuSeconds) {
        # Unreadable this cycle: claim nothing either way, and start over, so a bad reading can
        # never look like a stall (and never look like activity).
        $mem.pid = $null; $mem.cpu = $null; $mem.wallTick = $null; $mem.steady = 0.0
        $telemetry["advance_alarm_confirmed"] = $false
        $telemetry["advancing"] = $null
        return $telemetry
    }

    $rate = $null
    $dt = 0.0
    $baseline = ($mem.pid -ne $ProcessId) -or ($null -eq $mem.cpu) -or ($null -eq $mem.wallTick)
    if (-not $baseline) {
        $dt = $tick - $mem.wallTick
        $delta = $CpuSeconds - $mem.cpu
        if ($dt -lt 1 -or $delta -lt 0) { $baseline = $true } else { $rate = $delta / $dt }
    }

    if ($baseline) {
        # A new process, or the first look: nothing to compare against yet. lastBusyTick is left
        # alone on purpose, so a restart cannot reset how long a stall has lasted.
        $mem.steady = 0.0
    }
    elseif ($rate -ge $BusyFloorCores) {
        $mem.lastBusyTick = $tick
        $mem.steady = $mem.steady + $dt
    }
    else {
        $mem.steady = 0.0
    }
    $mem.pid = $ProcessId; $mem.cpu = $CpuSeconds; $mem.wallTick = $tick

    $age = [math]::Max(0, $tick - $mem.lastBusyTick)
    $telemetry["advance_alarm_confirmed"] = $true
    $telemetry["advance_age_seconds"] = [math]::Round($age, 0)
    $telemetry["advance_last_write_utc"] = $NowUtc.AddSeconds(-$age).ToString("o")
    $telemetry["advance_source"] = "engine CPU activity (pid $ProcessId, working floor $BusyFloorCores cores)"
    $telemetry["engine_cpu_cores"] = if ($null -ne $rate) { [math]::Round($rate, 2) } else { $null }
    $telemetry["advancing"] = if ($null -ne $rate) { [bool]($rate -ge $BusyFloorCores) } else { $null }
    $telemetry["advance_confirmed_seconds"] = [math]::Round($mem.steady, 0)
    $telemetry["advance_status"] = if ($age -ge 60) { "stale" } elseif ($age -ge 45) { "warning" } else { "advancing" }
    return $telemetry
}
# --- Pause detection by media file reads (added 2026-10-11) -------------------------------------------------------------
# Measured in four supervised pauses: a paused player keeps its engine CPU ABOVE the 0.30-core floor (BACKUP 0.32-0.41), so the
# CPU test alone cannot see a pause. What does change is the media being read from disk: MAIN's MServer.exe children read exactly
# 0.00 MB/s for the whole pause (normal playback never below about 0.4 MB/s per channel), and AdMax engines fall from 0.3-5 MB/s to
# 0.08-0.26 MB/s with CPU down to 0.32-0.41 cores. Replayed over about 3 h of normal playback per engine, the rules used by the
# senders (BACKUP: under 0.45 cores AND under 0.20 MB/s; MAIN: under 0.15 cores AND under 0.05 MB/s, averaged over 15 s) raised no
# false alarm, and caught every real pause within 2-9 s of the press.
# LIMIT: an item that legitimately reads no file (a live input, a still frame) would look like a pause.
$PauseWindowSeconds = 15      # smoothing window for the quiet test
$PauseSettleSeconds = 6       # reads take a few seconds to drain after a press; counted so the 45/60 s ladder lines up with the press

function Get-MediaRates {
    # Two readings of cumulative counters become rates since the previous call for the same key: CPU cores and file-read MB/s.
    # The first look, a counter that went backwards (process restarted) and a zero-length interval are only baselines.
    param([hashtable]$Counters, [string]$Key, $CpuSecondsTotal, $ReadBytesTotal, [double]$MonoSeconds)
    if ($null -eq $CpuSecondsTotal -or $null -eq $ReadBytesTotal) { $Counters.Remove($Key); return $null }
    $previous = $Counters[$Key]
    $Counters[$Key] = @{ cpu = [double]$CpuSecondsTotal; read = [double]$ReadBytesTotal; tick = $MonoSeconds }
    if ($null -eq $previous) { return $null }
    $dt = $MonoSeconds - $previous.tick
    $cpuDelta = [double]$CpuSecondsTotal - $previous.cpu
    $readDelta = [double]$ReadBytesTotal - $previous.read
    if ($dt -lt 1 -or $cpuDelta -lt 0 -or $readDelta -lt 0) { return $null }
    return @{ cores = $cpuDelta / $dt; read_mbps = $readDelta / $dt / 1000000.0; dt = $dt }
}

function Update-MediaActivity {
    # Keeps the last $PauseWindowSeconds of one player's media readings and says whether it is QUIET: reading almost nothing and
    # using almost no CPU. quiet-since is where the quiet stretch began (not where it was noticed), so the age lines up with the press.
    # Returns $null when there is nothing trustworthy to say (not enough readings yet, or a reading could not be taken).
    param([hashtable]$State, [string]$Feed, $Cores, $ReadMBps, [double]$IntervalSeconds, [double]$MonoSeconds,
          [double]$QuietCores, [double]$QuietReadMBps)
    $mem = $State[$Feed]
    if ($null -eq $mem) {
        $mem = @{ samples = [System.Collections.ArrayList]::new(); quietSince = $null; activeSince = $null }
        $State[$Feed] = $mem
    }
    if ($null -eq $Cores -or $null -eq $ReadMBps -or $IntervalSeconds -le 0) {
        $mem.samples.Clear(); $mem.quietSince = $null; $mem.activeSince = $null
        return $null
    }
    $null = $mem.samples.Add(@{ tick = $MonoSeconds; dt = $IntervalSeconds; cores = [double]$Cores; read = [double]$ReadMBps })
    while ($mem.samples.Count -gt 0 -and ($MonoSeconds - $mem.samples[0].tick) -ge $PauseWindowSeconds) { $mem.samples.RemoveAt(0) }
    $covered = 0.0; $coresSum = 0.0; $readSum = 0.0
    foreach ($s in $mem.samples) { $covered += $s.dt; $coresSum += $s.cores * $s.dt; $readSum += $s.read * $s.dt }
    if ($covered -lt $PauseWindowSeconds * 0.8) { return $null }
    $meanCores = $coresSum / $covered
    $meanRead = $readSum / $covered
    $quiet = ($meanCores -lt $QuietCores) -and ($meanRead -lt $QuietReadMBps)
    if ($quiet) {
        if ($null -eq $mem.quietSince) { $mem.quietSince = $MonoSeconds - $covered - $PauseSettleSeconds }
        $mem.activeSince = $null
    }
    else {
        $mem.quietSince = $null
        if ($null -eq $mem.activeSince) { $mem.activeSince = $MonoSeconds - $covered }
    }
    $age = if ($quiet) { [math]::Max(0, $MonoSeconds - $mem.quietSince) } else { 0 }
    $active = if ($quiet) { 0 } else { [math]::Max(0, $MonoSeconds - $mem.activeSince) }
    return [ordered]@{
        pause_monitoring_model  = "media_read_activity"
        media_cpu_cores         = [math]::Round($meanCores, 2)
        media_reads_mb_per_s    = [math]::Round($meanRead, 2)
        pause_quiet             = [bool]$quiet
        pause_quiet_age_seconds = [math]::Round($age, 0)
        media_active_seconds    = [math]::Round($active, 0)
    }
}

function Merge-MediaActivity {
    # An engine can keep burning CPU while the picture is paused, so a player counts as advancing only when BOTH tests agree.
    # A quiet player's stall age is the longer of the two tests, and "steady activity" cannot be longer than the time it has been
    # reading media again (so a red alarm clears 30 s after the media resumes, never at the instant of a resume).
    param($Activity, $Media, [datetime]$NowUtc)
    if ($null -eq $Media -or $Activity["advance_alarm_confirmed"] -ne $true) { return }
    foreach ($key in $Media.Keys) { $Activity[$key] = $Media[$key] }
    $Activity["advance_confirmed_seconds"] = [math]::Round([math]::Min([double]$Activity["advance_confirmed_seconds"], [double]$Media["media_active_seconds"]), 0)
    if ($Media["pause_quiet"] -eq $true) {
        $age = [math]::Max([double]$Activity["advance_age_seconds"], [double]$Media["pause_quiet_age_seconds"])
        $Activity["advance_age_seconds"] = [math]::Round($age, 0)
        $Activity["advance_last_write_utc"] = $NowUtc.AddSeconds(-$age).ToString("o")
        $Activity["advancing"] = $false
        $Activity["advance_status"] = if ($age -ge 60) { "stale" } elseif ($age -ge 45) { "warning" } else { "advancing" }
        $Activity["advance_source"] = "engine CPU activity and media file reads"
    }
}
#endregion engine-activity

$FeedOrder = @("usa", "caribbean")
$script:ActivityState = @{}
# The channel folders: "Insta Playout" is USA and "Insta Playout 2" is Caribbean (the owner). This is
# by folder, so the playlist read for a feed is certain even though the process-to-feed binding
# (see Resolve-FeedBindings) starts from start order.
$InstaRoots = @{
    usa       = "C:\Program Files\Indytek\Insta Playout"
    caribbean = "C:\Program Files\Indytek\Insta Playout 2"
}
$script:NowPlayingCache = @{}

#region item-timing
# Shared by both senders (one copy per machine on purpose, see the engine-activity region): turning a playout log or playlist's wall-clock text
# into the two things the dashboard's progress bar needs, a UTC start and a length in seconds. Pure; never touches a file or the network.
function ConvertTo-IsoUtcFromLocal {
    # The playout PCs write local wall-clock times with no zone. This machine's own zone turns one into an ISO UTC instant, or $null if it cannot.
    param([datetime]$LocalTime)
    try { return [datetime]::SpecifyKind($LocalTime, [DateTimeKind]::Local).ToUniversalTime().ToString("o") } catch { return $null }
}

function ConvertTo-ClockSeconds {
    # "00:26:42" or "26:42" -> 1602. $null when the text is not a clock length or is zero (an unknown length must not draw a bar).
    param([string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return $null }
    $m = [regex]::Match($Text.Trim(), '^(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,]\d+)?$')
    if (-not $m.Success) { return $null }
    $hours = 0
    if ($m.Groups[1].Success) { $hours = [int]$m.Groups[1].Value }
    $total = ($hours * 3600) + ([int]$m.Groups[2].Value * 60) + [int]$m.Groups[3].Value
    if ($total -le 0 -or $total -gt 259200) { return $null }
    return $total
}
#endregion item-timing

function Get-InstaNowPlayingFromXml {
    # Pure: the playlist text in, the on-air item out (or $null). On air = BackgroundColor "Olive".
    # Also reports what the dashboard's progress bar needs: started_utc (the playlist's clock is this machine's wall clock, so it is read as today in
    # this machine's zone, or yesterday when that would be in the future, i.e. an item that began before midnight), duration_s, and the next row's name.
    param([string]$Xml, [datetime]$NowUtc = [datetime]::UtcNow)
    if ([string]::IsNullOrWhiteSpace($Xml)) { return $null }
    $rows = @()
    foreach ($m in [regex]::Matches($Xml, '(?s)<Item>(.*?)</Item>')) {
        $body = $m.Groups[1].Value
        $rows += [PSCustomObject]@{
            onAir  = ($body -match '<BackgroundColor>Olive</BackgroundColor>')
            name   = [System.Net.WebUtility]::HtmlDecode([regex]::Match($body, '<SubItem_2>(.*?)</SubItem_2>').Groups[1].Value).Trim()
            start  = [regex]::Match($body, '<SubItem_1>(.*?)</SubItem_1>').Groups[1].Value.Trim()
            length = [regex]::Match($body, '<SubItem_5>(.*?)</SubItem_5>').Groups[1].Value.Trim()
        }
    }
    $at = -1
    for ($i = 0; $i -lt $rows.Count; $i++) {
        if ($rows[$i].onAir -and -not [string]::IsNullOrWhiteSpace($rows[$i].name)) { $at = $i }   # if two rows were ever Olive, the later one wins
    }
    if ($at -lt 0) { return $null }
    $row = $rows[$at]
    $startedUtc = $null
    try {
        if ($row.start -match '^\d{1,2}:\d{2}:\d{2}$') {
            $clock = [TimeSpan]::Parse($row.start)
            if ($clock.TotalHours -lt 24) {
                $nowLocal = $NowUtc.ToLocalTime()
                $startLocal = $nowLocal.Date.Add($clock)
                if ($startLocal -gt $nowLocal.AddMinutes(2)) { $startLocal = $startLocal.AddDays(-1) }
                $startedUtc = ConvertTo-IsoUtcFromLocal -LocalTime $startLocal
            }
        }
    }
    catch { $startedUtc = $null }
    # Insta stops rewriting the playlist file while a FileBlock schedule is on (found 2026-10-15: MAIN's Caribbean channel from midnight), so its last
    # on-air row can be hours old. A row more than 15 minutes past its own end is not on air: report nothing rather than a finished item. The margin
    # covers a late playlist rewrite (seconds) and a pause (the item ends later than its length says).
    # (Only judged when the caller says what time it is: the sender always does; a caller that does not has no "now" to compare against.)
    $lengthSeconds = ConvertTo-ClockSeconds -Text $row.length
    if ($PSBoundParameters.ContainsKey('NowUtc') -and $startedUtc -and $lengthSeconds) {
        try {
            $endLocal = $startLocal.AddSeconds($lengthSeconds)
            if ($NowUtc.ToLocalTime() -gt $endLocal.AddSeconds(900)) { return $null }
        }
        catch { }
    }
    $next = $null
    for ($j = $at + 1; $j -lt $rows.Count; $j++) {
        if (-not [string]::IsNullOrWhiteSpace($rows[$j].name)) { $next = $rows[$j].name; break }
    }
    return [PSCustomObject]@{
        filename    = $row.name
        result      = "Started " + $row.start
        duration    = $row.length
        duration_s  = (ConvertTo-ClockSeconds -Text $row.length)
        started_utc = $startedUtc
        next        = $next
    }
}

#region fileblock-schedule
# FileBlock hours (found 2026-10-15). Insta can play a day schedule (FileBlock\<start>-<weekday>,<month><day>,<year>\Schedule.xml) instead of the
# playlist; MAIN's Caribbean channel did from midnight, and from then Mainplaylist.xml is no longer rewritten. The schedule lists every item with its
# length and Insta plays them back to back from the stated start (checked 2026-10-15: 77 items adding up to 23:59:55 against the 23:59:24 the schedule
# states). The sender therefore works out which item is on air from the clock. It is an ESTIMATE (it could not be compared with the screen) and is
# marked as one, so nothing downstream presents it as certain.
$script:FileBlockCache = @{}

function Read-TextAutoEncoding {
    # Insta writes these files as UTF-16; other versions may write UTF-8. Look at the first bytes rather than assume.
    param([string]$Path)
    $bytes = [IO.File]::ReadAllBytes($Path)
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFF -and $bytes[1] -eq 0xFE) { return [Text.Encoding]::Unicode.GetString($bytes, 2, $bytes.Length - 2) }
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFE -and $bytes[1] -eq 0xFF) { return [Text.Encoding]::BigEndianUnicode.GetString($bytes, 2, $bytes.Length - 2) }
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) { return [Text.Encoding]::UTF8.GetString($bytes, 3, $bytes.Length - 3) }
    if ($bytes.Length -ge 4 -and $bytes[1] -eq 0 -and $bytes[3] -eq 0) { return [Text.Encoding]::Unicode.GetString($bytes) }   # UTF-16 without a byte-order mark
    return [Text.Encoding]::UTF8.GetString($bytes)
}

function Get-FileBlockItems {
    # Pure: the schedule's text in, its items (file name and length in seconds) out, in order. A path that contains an apostrophe is written
    # with double quotes. Returns $null when anything is not understood (a trimmed item, an unreadable length), because a wrong schedule is worse than none.
    param([string]$Text)
    $items = @()
    foreach ($seg in ($Text -split "(?=<file in=')")) {
        if (-not $seg.StartsWith("<file in='")) { continue }
        $pathAt = $seg.IndexOf(" path=")
        if ($pathAt -lt 0) { continue }
        $quote = $seg.Substring($pathAt + 6, 1)
        $pathEnd = $seg.IndexOf($quote + " start_timecode=", $pathAt + 7)
        if ($pathEnd -lt 0) { return $null }
        $path = $seg.Substring($pathAt + 7, $pathEnd - $pathAt - 7)
        $inPoint = [regex]::Match($seg, "^<file in='([^']*)'").Groups[1].Value
        if ($inPoint -notmatch '^0(\.0+)?$') { return $null }   # a trimmed item plays for less than its length: not understood
        $lengthMatch = [regex]::Match($seg, "\sduration='([0-9.]+)'\sloop=")
        $length = 0.0
        if (-not $lengthMatch.Success) { return $null }
        if (-not [double]::TryParse($lengthMatch.Groups[1].Value, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$length) -or $length -le 0) { return $null }
        $name = $null
        try { $name = [IO.Path]::GetFileName($path) } catch { $name = $path }
        if ([string]::IsNullOrWhiteSpace($name)) { return $null }
        $items += [PSCustomObject]@{ name = $name; dur = $length }
    }
    return $items
}

function Get-FileBlockSchedule {
    # Today's FileBlock schedule for one channel, or $null: only when FileBlock is ON, exactly one schedule folder exists for today, and the items add up to the total the schedule
    # states (within 2 minutes). Moved out of Get-InstaFileBlockNowPlaying (2026-11-19) so the estimate and the player-based answer trust exactly the same items. Never throws.
    param([string]$RootPath, [datetime]$NowUtc)
    try {
        $fbDir = Join-Path $RootPath "FileBlock"
        $settings = Join-Path $fbDir "settings.txt"
        if (-not (Test-Path -LiteralPath $settings)) { return $null }
        if ((Get-Content -LiteralPath $settings -Raw).Trim() -ne "ON") { return $null }
        $nowLocal = $NowUtc.ToLocalTime()
        # Insta zero-pads the day in the folder name: "1200AM-Sunday,November08,2026" (read off MAIN on 2026-11-08; also October06, October09, November01). This used to be
        # "MMMMd", which drops the zero, so on days 1 to 9 of a month the schedule could never be found and MAIN USA showed "No file reported" for a whole FileBlock night.
        # The one 15 Oct check could not see it: with two digits padded and unpadded are the same.
        # LEARN: a test that builds its fixture with the code under test's own helper or format string can only agree with it; pin real, literal names from the real system.
        $dayTag = $nowLocal.ToString("dddd,MMMMdd,yyyy", [Globalization.CultureInfo]::InvariantCulture)
        $folders = @(Get-ChildItem -LiteralPath $fbDir -Directory -ErrorAction Stop | Where-Object { $_.Name -like "*-$dayTag" })
        if ($folders.Count -ne 1) { return $null }
        $dir = $folders[0].FullName
        $starts = @([regex]::Matches((Read-TextAutoEncoding (Join-Path $dir "Scheduledatetime.xml")), "<StartTime>\s*([^<]*?)\s*</StartTime>"))
        if ($starts.Count -ne 1) { return $null }
        $startAt = [datetime]::MinValue
        $parsed = $false
        foreach ($format in @("h:mm tt", "hh:mm tt", "h:mm:ss tt", "hh:mm:ss tt", "HH:mm", "HH:mm:ss")) {
            if ([datetime]::TryParseExact($starts[0].Groups[1].Value, $format, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$startAt)) { $parsed = $true; break }
        }
        if (-not $parsed) { return $null }
        $startOffset = $startAt.TimeOfDay.TotalSeconds
        $file = Get-Item -LiteralPath (Join-Path $dir "Schedule.xml") -ErrorAction Stop
        $cached = $script:FileBlockCache[$file.FullName]
        if (-not $cached -or $cached.stamp -ne $file.LastWriteTimeUtc.Ticks -or $cached.size -ne $file.Length) {
            $parsedItems = Get-FileBlockItems -Text (Read-TextAutoEncoding $file.FullName)   # about 600 KB: parsed once per change of the file, not every heartbeat
            $script:FileBlockCache = @{}
            $script:FileBlockCache[$file.FullName] = @{ stamp = $file.LastWriteTimeUtc.Ticks; size = $file.Length; items = $parsedItems }
            $cached = $script:FileBlockCache[$file.FullName]
        }
        $items = @($cached.items)
        if ($null -eq $cached.items -or $items.Count -eq 0) { return $null }
        $total = ($items | Measure-Object -Property dur -Sum).Sum
        # .NET writes a TimeSpan of a day or more as "d.hh:mm:ss": the real "Total duration: 1.00:11:37" is 1 day, 11 min 37 s (read off MAIN USA on 2026-11-08). Reading only "00:11:37" made a
        # schedule over 24 hours look 24 hours too short, so it was never trusted and the channel showed no item and no progress bar all day. The day part is optional: "02:35:55" has none.
        $totalText = [regex]::Match((Get-Content -LiteralPath (Join-Path $dir "Schedule.txt") -Raw), "(?:(\d+)\.)?(\d+):(\d{2}):(\d{2})")
        if (-not $totalText.Success) { return $null }
        $statedDays = 0
        if ($totalText.Groups[1].Success) { $statedDays = [int]$totalText.Groups[1].Value }
        $stated = ($statedDays * 86400) + ([int]$totalText.Groups[2].Value * 3600) + ([int]$totalText.Groups[3].Value * 60) + [int]$totalText.Groups[4].Value
        if ([math]::Abs($stated - $total) -gt 120) { return $null }
        return [PSCustomObject]@{ items = $items; startOffset = $startOffset; total = $total; nowLocal = $nowLocal }
    }
    catch { return $null }
}

function Get-InstaFileBlockNowPlaying {
    # The item the FileBlock schedule says is on air at NowUtc, or $null. Only when FileBlock is ON, exactly one schedule exists for today, the items add
    # up to the total the schedule states (within 2 minutes), and the clock is inside the block. Never throws.
    param([string]$RootPath, [datetime]$NowUtc)
    try {
        $sched = Get-FileBlockSchedule -RootPath $RootPath -NowUtc $NowUtc
        if ($null -eq $sched) { return $null }
        $items = @($sched.items)
        $total = $sched.total
        $startOffset = $sched.startOffset
        $nowLocal = $sched.nowLocal
        $position = ($nowLocal - $nowLocal.Date).TotalSeconds - $startOffset
        if ($position -lt 0 -or $position -ge $total) { return $null }
        $offset = 0.0
        for ($i = 0; $i -lt $items.Count; $i++) {
            if ($position -lt ($offset + $items[$i].dur)) {
                $next = $null
                if ($i + 1 -lt $items.Count) { $next = $items[$i + 1].name }
                return [PSCustomObject]@{
                    filename    = $items[$i].name
                    result      = "Block schedule (estimated)"
                    duration    = ""
                    duration_s  = [math]::Round($items[$i].dur, 1)
                    started_utc = (ConvertTo-IsoUtcFromLocal -LocalTime $nowLocal.Date.AddSeconds($startOffset + $offset))
                    next        = $next
                    estimated   = $true
                }
            }
            $offset += $items[$i].dur
        }
        return $null
    }
    catch { return $null }
}
#endregion fileblock-schedule

#region player-probe
# The clip each Insta engine's player is DECODING right now, from the helper's file (edge/main/insta_player_probe.ps1). Added 2026-11-19 at the owner's request ("use SITE-B's approach, they are both
# using the same playout"). In FileBlock hours Insta does not rewrite Mainplaylist.xml, so without this the item could only be COUNTED from the clock through the day's nominal schedule (an estimate that
# can be wrong). This is a port of SITE-B's PlayerTiming.apply (site_b-detector, insta_detector/player_timing.py):
#   * the clip NAME is the file the decoding player holds open;
#   * the LENGTH and the NEXT item come from the day's FileBlock schedule (a repeated filler, such as the 7-second ident, is placed by following the order from the clip before it);
#   * the START is the moment the helper SAW the player begin decoding. A player already decoding when the helper started has NO start until the next change: nothing here guesses one;
#   * when the playlist's own row names the same clip, that row (its start and length) stands; when it names another clip the player wins (Insta is not rewriting the file);
#   * anything doubtful (no file, old file, odd content, no clip) gives $null and the caller uses the old rules, so the output is then identical to what it was before.
# LIMIT: a pause is not added to the start (SITE-B adds pauses of 15 s or more); the bar is already marked paused by the pause detector.
$PlayerStateMaxAgeSeconds = 15      # the helper writes every 2 s; an older file is the helper being down, not a quiet player
$PlayerStateFutureToleranceSeconds = 5
$PlayerLookahead = 6                # how many items ahead of the previous clip a repeated name is looked for
$script:PlayerClips = @{}           # feed -> the clip being followed (key, index in the block, length, next item)

function Read-PlayerProbeState {
    # The helper's latest file as @{ engines = @{ "<engine pid>" = @{ media; player_pid; player_created; first_decoding_t } } }, or $null when there is no usable, recent one. Never throws.
    param([string]$Path, [datetime]$NowUtc)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    $doc = $null
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return $null }
        $doc = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    }
    catch { return $null }
    try {
        if ($null -eq $doc -or $doc.v -ne 1 -or $null -eq $doc.t) { return $null }
        $written = [double]$doc.t
        if ([double]::IsNaN($written) -or [double]::IsInfinity($written)) { return $null }
        $nowEpoch = ($NowUtc.ToUniversalTime() - [datetime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)).TotalSeconds
        $age = $nowEpoch - $written
        if ($age -gt $PlayerStateMaxAgeSeconds -or $age -lt (0 - $PlayerStateFutureToleranceSeconds)) { return $null }
        $engines = @{}
        if ($null -ne $doc.engines) {
            foreach ($prop in $doc.engines.PSObject.Properties) {
                $v = $prop.Value
                $media = $null
                if ($v.media -is [string] -and $v.media.Length -gt 0 -and $v.media.Length -lt 300 -and $v.media -notmatch '[\x00-\x1f]') { $media = [string]$v.media }
                $first = $null
                if ($v.witnessed -eq $true -and $null -ne $v.first_decoding_t) {
                    $candidate = [double]::NaN
                    try { $candidate = [double]$v.first_decoding_t } catch { }      # one odd field costs that field only, never the whole file
                    if (-not [double]::IsNaN($candidate) -and $candidate -le ($nowEpoch + $PlayerStateFutureToleranceSeconds) -and $candidate -ge ($nowEpoch - 259200)) { $first = $candidate }
                }
                $length = $null
                if ($null -ne $v.duration_s) {
                    $candidateLength = [double]::NaN
                    try { $candidateLength = [double]$v.duration_s } catch { }
                    if (-not [double]::IsNaN($candidateLength) -and $candidateLength -gt 0 -and $candidateLength -le 259200) { $length = $candidateLength }
                }
                $engines[[string]$prop.Name] = @{ media = $media; player_pid = $v.player_pid; player_created = $v.player_created; first_decoding_t = $first; duration_s = $length }
            }
        }
        return @{ engines = $engines; written = $written }
    }
    catch { return $null }
}

function Find-BlockItemIndex {
    # Where in the block a clip is: the first match after the previous clip (within the lookahead), else the only match, else $null (a repeated filler with no clip before it is not guessed).
    param([object[]]$Items, [string]$Name, $Previous)
    $hits = @()
    for ($i = 0; $i -lt $Items.Count; $i++) { if ($Items[$i].name -ieq $Name) { $hits += $i } }
    if ($hits.Count -eq 0) { return $null }
    if ($null -ne $Previous -and [int]$Previous -lt $Items.Count) {
        for ($step = 1; $step -le $PlayerLookahead; $step++) {
            $candidate = ([int]$Previous + $step) % $Items.Count
            if ($hits -contains $candidate) { return $candidate }
        }
    }
    if ($hits.Count -eq 1) { return $hits[0] }
    return $null
}

function Get-PlayerNowPlaying {
    # The answer built from the player's clip, or $null (use the old rules). $Entry is one engine's entry from Read-PlayerProbeState; $XmlAnswer is what the playlist's own row says (or $null).
    param([string]$Feed, [string]$RootPath, [datetime]$NowUtc, $Entry, $XmlAnswer)
    try {
        if ($null -eq $Entry -or [string]::IsNullOrWhiteSpace($Entry.media)) { return $null }
        $media = [string]$Entry.media
        if ($null -ne $XmlAnswer -and $XmlAnswer.filename -ieq $media) { return $XmlAnswer }      # the playlist row names the clip the player holds: its own start and length stand
        $clipKey = "{0}:{1}|{2}" -f $Entry.player_pid, $Entry.player_created, $media
        $mem = $script:PlayerClips[$Feed]
        if ($null -eq $mem -or $mem.key -ne $clipKey) {
            $sched = Get-FileBlockSchedule -RootPath $RootPath -NowUtc $NowUtc
            $items = @()
            if ($null -ne $sched) { $items = @($sched.items) }
            $previous = $null
            if ($null -ne $mem) { $previous = $mem.index }
            $index = Find-BlockItemIndex -Items $items -Name $media -Previous $previous
            $duration = $null
            if ($null -ne $index) { $duration = $items[$index].dur }
            else {
                $lengths = @($items | Where-Object { $_.name -ieq $media } | ForEach-Object { [math]::Round($_.dur, 1) } | Select-Object -Unique)
                if ($lengths.Count -eq 1) { $duration = $lengths[0] }
            }
            # a clip that is in no schedule (MAIN-USA plays some) has the length of its own file, read by the helper from the MP4 header
            if ($null -eq $duration -and $null -ne $Entry.duration_s) { $duration = $Entry.duration_s }
            $next = $null
            if ($null -ne $index -and ($index + 1) -lt $items.Count) { $next = $items[$index + 1].name }
            $mem = @{ key = $clipKey; index = $index; duration = $duration; next = $next }
            $script:PlayerClips[$Feed] = $mem
        }
        $answer = [ordered]@{ filename = $media; result = "Player (open file)"; duration = "" }
        if ($null -ne $mem.duration) { $answer["duration_s"] = [math]::Round([double]$mem.duration, 1) }
        if ($null -ne $Entry.first_decoding_t) {
            $answer["started_utc"] = [datetime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc).AddSeconds([double]$Entry.first_decoding_t).ToString("o")
        }
        if ($null -ne $mem.next) { $answer["next"] = $mem.next }
        $answer["estimated"] = $false
        return [PSCustomObject]$answer
    }
    catch { return $null }
}
#endregion player-probe

function Get-InstaNowPlaying {
    # Reads one channel's playlist (read-only). Insta rewrites the file at each item change, so a
    # failed read keeps the last good answer for up to a minute instead of blanking the tile. When the
    # playlist names no item that is still on air (Insta stopped rewriting it: FileBlock hours), the
    # day's FileBlock schedule is the fallback.
    param([string]$Feed, [string]$RootPath, [datetime]$NowUtc, $PlayerEntry = $null)
    $path = Join-Path $RootPath "Settings\Mainplaylist.xml"
    $found = $null
    try {
        $fromXml = $null
        if (Test-Path -LiteralPath $path) { $fromXml = Get-InstaNowPlayingFromXml -Xml (Get-Content -LiteralPath $path -Raw -ErrorAction Stop) -NowUtc $NowUtc }
        # The player's clip, when the helper names one, outranks the playlist row that disagrees with it (block hours) and the clock count; with no helper answer this is the old order.
        $found = Get-PlayerNowPlaying -Feed $Feed -RootPath $RootPath -NowUtc $NowUtc -Entry $PlayerEntry -XmlAnswer $fromXml
        if ($null -eq $found) { $found = $fromXml }
        if ($null -eq $found) { $found = Get-InstaFileBlockNowPlaying -RootPath $RootPath -NowUtc $NowUtc }
        $readOk = $true
    }
    catch { $readOk = $false }
    $cached = $script:NowPlayingCache[$Feed]
    if ($readOk) {
        $script:NowPlayingCache[$Feed] = @{ value = $found; atUtc = $NowUtc }
        return $found
    }
    if ($cached -and ($NowUtc - $cached.atUtc).TotalSeconds -le 60) { return $cached.value }
    return $null
}

function Get-InstaPairs {
    # Groups the "Insta Playout" processes into launcher+engine pairs by start time.
    param([object[]]$Procs)
    $pairs = @()
    $used = @{}
    foreach ($p in $Procs) {
        if ($used.ContainsKey($p.Id)) { continue }
        $partner = $Procs | Where-Object {
            -not $used.ContainsKey($_.Id) -and $_.Id -ne $p.Id -and
            [math]::Abs(($_.StartTime - $p.StartTime).TotalSeconds) -le $PairWindowSeconds
        } | Select-Object -First 1
        $used[$p.Id] = $true
        if ($partner) { $used[$partner.Id] = $true }

        # @(...) around the whole pipeline: a lone process would otherwise come back as a bare
        # object with no Count, and "unpaired" would read false.
        $members = @(@($p, $partner) | Where-Object { $_ -ne $null })
        $launcher = $members | Where-Object { $_.Threads -lt 20 } | Select-Object -First 1
        $engine = $members | Where-Object { $_.Threads -ge 20 } | Select-Object -First 1
        $pairs += [PSCustomObject]@{
            Key         = "{0}-{1}" -f $(if ($launcher) { $launcher.Id } else { 0 }), $(if ($engine) { $engine.Id } else { 0 })
            StartUtc    = $p.StartTime.ToUniversalTime()
            LauncherPid = if ($launcher) { [int]$launcher.Id } else { 0 }
            EnginePid   = if ($engine) { [int]$engine.Id } else { 0 }
            Engine      = $engine
            Unpaired    = ($members.Count -eq 1)
        }
    }
    # Callers wrap the call in @() so zero or one pair still arrives as an array. (A leading comma
    # here would nest the whole array as a single element, which is exactly the bug a test caught.)
    return $pairs
}

function Resolve-FeedBindings {
    # Decides which feed each pair is. A pair keeps the feed it already had (matched by process id);
    # only a pair never seen before takes the first free feed, in start order.
    param([object[]]$Pairs, [hashtable]$Bindings)
    $assigned = [ordered]@{}
    $used = @{}
    foreach ($feed in $FeedOrder) {
        $bound = $Bindings[$feed]
        if ($null -eq $bound) { continue }
        foreach ($pair in $Pairs) {
            if ($used.ContainsKey($pair.Key)) { continue }
            $sameEngine = ($bound.engine_pid -gt 0) -and ($pair.EnginePid -eq $bound.engine_pid)
            $sameLauncher = ($bound.launcher_pid -gt 0) -and ($pair.LauncherPid -eq $bound.launcher_pid)
            if ($sameEngine -or $sameLauncher) { $assigned[$feed] = $pair; $used[$pair.Key] = $true; break }
        }
    }
    $remaining = @($Pairs | Where-Object { -not $used.ContainsKey($_.Key) } | Sort-Object StartUtc)
    foreach ($feed in $FeedOrder) {
        if ($assigned.Contains($feed)) { continue }
        if ($remaining.Count -eq 0) { break }
        $assigned[$feed] = $remaining[0]
        $used[$remaining[0].Key] = $true
        $remaining = @($remaining | Select-Object -Skip 1)
    }
    $newBindings = @{}
    foreach ($feed in $assigned.Keys) {
        $newBindings[$feed] = @{ engine_pid = $assigned[$feed].EnginePid; launcher_pid = $assigned[$feed].LauncherPid }
    }
    return @{ assigned = $assigned; bindings = $newBindings; extra = $remaining.Count }
}

function Read-FeedBindings {
    param([string]$Path)
    $result = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $result }
    try {
        $saved = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
        foreach ($feed in $FeedOrder) {
            $b = $saved.$feed
            if ($b) { $result[$feed] = @{ engine_pid = [int]$b.engine_pid; launcher_pid = [int]$b.launcher_pid } }
        }
    }
    catch { Write-Log "NOTE: could not read $Path ($($_.Exception.Message)); starting from start order." }
    return $result
}

function Save-FeedBindings {
    param([string]$Path, [hashtable]$Bindings)
    try {
        $dir = Split-Path -Path $Path -Parent
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        ($Bindings | ConvertTo-Json -Depth 3 -Compress) | Set-Content -LiteralPath $Path -Encoding UTF8
    }
    catch { Write-Log "NOTE: could not save $Path ($($_.Exception.Message))." }
}

# Pause detection: MAIN measures the MServer.exe media-server children of each Insta engine (they read the media file; an Insta
# engine itself reads nothing). Thresholds from the supervised pauses of 2026-10-11, see the shared block above.
$MediaQuietCores = 0.15
$MediaQuietReadMBps = 0.05
$script:ChildCounters = @{}
$script:MediaState = @{}

function Get-MServerRates {
    # Per engine process id: summed CPU cores and media-read MB/s of its MServer.exe children since the last look. "ready" stays false
    # until one earlier look exists (and after a failed query), so nothing is claimed from a first look. An engine with no media-server
    # child at all, once ready, reads zero (and is judged quiet if that lasts).
    param([hashtable]$Counters, $Children, [double]$MonoSeconds)
    $result = @{ ready = $false; dt = 0.0; engines = @{} }
    if ($null -eq $Children) { $Counters.Clear(); return $result }
    $wasReady = $Counters.ContainsKey("__tick")
    $seen = @{}
    foreach ($child in $Children) {
        $id = [int]$child.ProcessId
        $seen["ms$id"] = $true
        $cpu = $null; $reads = $null
        try { $cpu = ([double]$child.KernelModeTime + [double]$child.UserModeTime) / 10000000.0; $reads = [double]$child.ReadTransferCount } catch { }
        $rates = Get-MediaRates -Counters $Counters -Key "ms$id" -CpuSecondsTotal $cpu -ReadBytesTotal $reads -MonoSeconds $MonoSeconds
        if ($null -eq $rates) { continue }
        $parent = [int]$child.ParentProcessId
        if (-not $result.engines.ContainsKey($parent)) { $result.engines[$parent] = @{ cores = 0.0; read_mbps = 0.0 } }
        $result.engines[$parent].cores += $rates.cores
        $result.engines[$parent].read_mbps += $rates.read_mbps
    }
    foreach ($key in @($Counters.Keys)) { if ($key -like "ms*" -and -not $seen.ContainsKey($key)) { $Counters.Remove($key) } }
    if ($wasReady) { $result.ready = $true; $result.dt = $MonoSeconds - $Counters["__tick"] }
    $Counters["__tick"] = $MonoSeconds
    return $result
}

function Get-InstaInstances {
    # Only ever reads process state -- never touches Insta's own files.
    param([hashtable]$Bindings, [datetime]$NowUtc)
    $procs = @(Get-Process -Name "Insta Playout" -ErrorAction SilentlyContinue |
        Select-Object Id, StartTime,
            @{N = "Threads"; E = { $_.Threads.Count } },
            @{N = "CpuSeconds"; E = { try { $_.TotalProcessorTime.TotalSeconds } catch { $null } } } |
        Sort-Object StartTime)
    $pairs = @(Get-InstaPairs -Procs $procs)
    $resolved = Resolve-FeedBindings -Pairs $pairs -Bindings $Bindings
    $mono = Get-MonotonicSeconds
    $children = $null
    try { $children = @(Get-CimInstance Win32_Process -Filter "Name='MServer.exe'" -ErrorAction Stop) } catch { $children = $null }
    $media = Get-MServerRates -Counters $script:ChildCounters -Children $children -MonoSeconds $mono

    # Judged against the REAL clock, not $NowUtc: $NowUtc is the start of this cycle, and by the time this line runs (after the process and WMI reads, several seconds on a busy MAIN) the helper's
    # file is newer than it, which looked like a file from the future and was rejected, so the player's clip was never used (found live 2026-11-19, read-only trace on MAIN).
    $playerState = Read-PlayerProbeState -Path $PlayerStatePath -NowUtc ([datetime]::UtcNow)

    $instances = @()
    for ($i = 0; $i -lt $FeedOrder.Count; $i++) {
        $feed = $FeedOrder[$i]
        if (-not $resolved.assigned.Contains($feed)) { continue }
        $pair = $resolved.assigned[$feed]
        $instance = [ordered]@{
            instance_index   = $i
            feed             = $feed
            start_time       = $pair.StartUtc.ToString("o")
            launcher_pid     = if ($pair.LauncherPid -gt 0) { $pair.LauncherPid } else { $null }
            engine_pid       = if ($pair.EnginePid -gt 0) { $pair.EnginePid } else { $null }
            launcher_present = ($pair.LauncherPid -gt 0)
            engine_present   = ($pair.EnginePid -gt 0)
            unpaired         = $pair.Unpaired
        }
        $playerEntry = $null
        if ($null -ne $playerState -and $pair.EnginePid -gt 0) { $playerEntry = $playerState.engines[[string]$pair.EnginePid] }
        $nowPlaying = Get-InstaNowPlaying -Feed $feed -RootPath $InstaRoots[$feed] -NowUtc $NowUtc -PlayerEntry $playerEntry
        if ($nowPlaying) { $instance["now_playing"] = $nowPlaying }
        if ($pair.Engine) {
            $activity = Update-EngineActivity -State $script:ActivityState -Feed $feed -ProcessId $pair.EnginePid `
                -ProcessStartUtc $pair.Engine.StartTime.ToUniversalTime() -CpuSeconds $pair.Engine.CpuSeconds -NowUtc $NowUtc -MonoSeconds $mono
            $engineMedia = $null
            if ($media.ready) {
                $reading = if ($media.engines.ContainsKey([int]$pair.EnginePid)) { $media.engines[[int]$pair.EnginePid] } else { @{ cores = 0.0; read_mbps = 0.0 } }
                $engineMedia = Update-MediaActivity -State $script:MediaState -Feed $feed -Cores $reading.cores -ReadMBps $reading.read_mbps `
                    -IntervalSeconds $media.dt -MonoSeconds $mono -QuietCores $MediaQuietCores -QuietReadMBps $MediaQuietReadMBps
            }
            else { $script:MediaState.Remove($feed) }
            Merge-MediaActivity -Activity $activity -Media $engineMedia -NowUtc $NowUtc
            foreach ($key in $activity.Keys) { $instance[$key] = $activity[$key] }
        }
        else {
            # No engine process: the listener already reports that as Player Down. Forget the old
            # baseline so a replacement engine starts a fresh measurement.
            $script:ActivityState.Remove($feed)
            $script:MediaState.Remove($feed)
        }
        $instances += [PSCustomObject]$instance
    }
    foreach ($feed in $FeedOrder) {
        if (-not $resolved.assigned.Contains($feed)) { $script:ActivityState.Remove($feed) }
    }
    return @{ instances = $instances; extra_count = $resolved.extra; bindings = $resolved.bindings }
}

#region item-change-wait
# Found 2026-11-07 (live sample of 8 item changes): MAIN told Core about each new item 8 to 16 s after it started, because the loop slept a flat $IntervalSeconds
# between looks at the playlist, and a 7 s ident was first seen after it had already ended. SITE-B's detector avoids this by posting an extra heartbeat the instant
# the item changes. This does the same for MAIN: while waiting out the interval it looks once a second at the modification time and size of each channel's
# Settings\Mainplaylist.xml (Insta repaints the on-air row there) and Settings\runningstatus.txt (Insta writes it as an item starts), and ends the wait early when
# either changed AND the new state held for a second look. That second look means a file Insta is still writing is never read half done, and a file that keeps changing
# cannot turn this into a flood: it simply falls back to the old cadence. The wait never lasts longer than $IntervalSeconds, which stays the ceiling that
# expected_interval_seconds promises Core.
# LEARN: a poll every N seconds is simple but its worst-case lateness is N plus the work done in each cycle; watching the cheap thing that changes (two file
# timestamps, a stat call) lets the expensive work run only when there is something new to report.
$WatchPollSeconds = 1.0

function Get-WatchedItemPaths {
    # The two files per channel whose rewrite means "the item on air may have changed", built from the same channel folders the playlist is read from.
    $paths = @()
    foreach ($feed in $FeedOrder) {
        $root = $InstaRoots[$feed]
        $paths += (Join-Path $root "Settings\Mainplaylist.xml")
        $paths += (Join-Path $root "Settings\runningstatus.txt")
    }
    return $paths
}

function Get-ItemChangeSignature {
    # One line of text that changes when any watched file is created, removed or rewritten: "time:size" per file, "missing" for no file, and "unreadable" when the
    # path cannot even be looked at (its own answer, never mistaken for "missing"). Never throws.
    param([string[]]$Paths)
    $parts = @()
    foreach ($path in $Paths) {
        try {
            $info = [System.IO.FileInfo]::new($path)
            if ($info.Exists) { $parts += ("{0}:{1}" -f $info.LastWriteTimeUtc.Ticks, $info.Length) } else { $parts += "missing" }
        }
        catch { $parts += "unreadable" }
    }
    return ($parts -join "|")
}

function Wait-ForItemChangeOrInterval {
    # Waits up to $IntervalSeconds and says why it stopped: "item-change" when the watched files differ from $Baseline and the changed state held for a second look,
    # otherwise "interval". No baseline ($null: the files could not be looked at before this cycle) means nothing to compare, so it is a plain wait.
    param(
        $Baseline,
        [double]$IntervalSeconds,
        [scriptblock]$GetSignature,
        [scriptblock]$Sleep = { param($seconds) Start-Sleep -Milliseconds ([int][math]::Round($seconds * 1000)) },
        [scriptblock]$Clock = { Get-MonotonicSeconds }
    )
    $started = & $Clock
    $pending = $null          # a changed state seen once, waiting for a second look to confirm it
    while ($true) {
        $remaining = $IntervalSeconds - ((& $Clock) - $started)
        if ($remaining -le 0) { return "interval" }
        & $Sleep ([math]::Min($WatchPollSeconds, $remaining))
        if ($null -eq $Baseline) { continue }
        $seen = $null
        try { $seen = & $GetSignature } catch { $seen = $null }          # a look that fails is "no change", never a crash
        if ($null -eq $seen -or $seen -eq $Baseline) { $pending = $null; continue }
        if ($seen -eq $pending) { return "item-change" }
        $pending = $seen
    }
}
#endregion item-change-wait

#region insta52
# Insta Playout 5.2.0, installed on MAIN 2026-12-07 (the unpublished design notes). It is a rewrite, and nothing the code above looks for exists any more: one process per channel named
# InstaPlayout.exe (no launcher/engine pair, no MServer.exe), and the old Indytek folders are frozen at the moment of the update. What it DOES keep, per channel, under
# $Insta52Root\PlayoutN: Recovery\SessionState.json (CurrentItemIndex, PositionTicks, TransportState, SavedUtc), saved every 5 s, and Recovery\MainPlaylistRecovery.bpl (the playlist,
# written in the same save). Measured read-only on MAIN 2026-12-07:
#   * PositionTicks is the position INSIDE the clip (100 ns ticks). Saved time minus position matched the previous item's PlayLog end within 1 s on both channels.
#   * the index and the position change in the same save at an item change, and the playlist and the state are written less than 5 ms apart.
#   * TransportState: 0 Stopped, 1 Playing, 2 Paused (read from InstaPlayout.dll's metadata, not by running it).
# NOT yet seen: what these files do while a channel is paused, stopped or hung. So this path never confirms a freeze alarm (advance_alarm_confirmed is always false) until the
# supervised pause test; a CLOSED Insta still gives Core's Player Down. Every file is opened so Insta can keep writing, renaming or deleting it; nothing here writes there.
# Only Playout1 (usa) and Playout2 (caribbean) are read. Insta 3 and 4 exist on MAIN but are not used, and by the owner's rule (2026-12-08) never give any reading.
# LEARN: when a vendor rewrites the software you monitor, read what the new version WRITES (its own state and logs) instead of re-guessing from the outside (CPU, process
# names); a file the program saves for its own crash recovery is about the most honest status report it can give.
$Insta52ProcessName = "InstaPlayout"
$Insta52Channels = [ordered]@{ usa = "Playout1"; caribbean = "Playout2" }   # confirmed by the owner 2026-12-08; Insta's own Channel Names (USA, Carribean) are only checked against it
$Insta52FreshSeconds = 15.0          # three missed 5 s saves
$Insta52FutureToleranceSeconds = 5.0
$Insta52SameSaveSeconds = 1.0        # the playlist and the state of one save are written within milliseconds of each other
$Insta52RelatchSeconds = 3.0         # a start that moves by more than this is a new start (seek, end of a pause), not jitter
$Insta52TicksPerSecond = 10000000.0
$script:Insta52Track = @{}           # feed -> what the previous save looked like, when it last moved, and the start latched for the item on air
$script:Insta52NameWarned = @{}
$script:Insta52Mode = $null

function Read-SharedText {
    # The whole file as text, opened so Insta can keep writing, renaming or deleting it while it is read. $null when there is no file; throws on any other failure.
    param([string]$Path)
    if (-not [IO.File]::Exists($Path)) { return $null }
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
    try { return (New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8, $true)).ReadToEnd() }
    finally { $stream.Dispose() }
}

function ConvertTo-Insta52Utc {
    # Insta writes times like "2026-12-07T14:57:31.7882068Z". Windows PowerShell 5.1 leaves them as text and PowerShell 7 turns them into dates, so both are taken. $null when unusable.
    param($Value)
    if ($Value -is [datetime]) {
        if ($Value.Kind -eq [DateTimeKind]::Local) { return $Value.ToUniversalTime() }
        return [datetime]::SpecifyKind($Value, [DateTimeKind]::Utc)
    }
    if ($Value -is [string] -and $Value) {
        $parsed = [datetimeoffset]::MinValue
        $styles = [Globalization.DateTimeStyles]::AssumeUniversal
        if ([datetimeoffset]::TryParse($Value, [Globalization.CultureInfo]::InvariantCulture, $styles, [ref]$parsed)) { return $parsed.UtcDateTime }
    }
    return $null
}

function Read-Insta52Channel {
    # One channel's state as Insta last saved it. status: "ok", "missing" (no state file: its own answer) or "unreadable" (a file that could not be read or made no sense).
    # The playlist items are offered only when the playlist came from the same save as the state; otherwise items is $null and nothing is named (never an index into another list).
    param([string]$Root, [string]$Channel, [datetime]$NowUtc)
    $answer = @{ channel = $Channel; status = "missing"; fresh = $false; saved_utc = $null; age_s = $null; index = $null; position_s = $null; transport = $null
                 loop = $false; items = $null; playlist_match = $false; channel_name = "" }
    $statePath = Join-Path $Root "$Channel\Recovery\SessionState.json"
    $listPath = Join-Path $Root "$Channel\Recovery\MainPlaylistRecovery.bpl"
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        $answer.items = $null
        $answer.playlist_match = $false
        try {
            $stateText = Read-SharedText -Path $statePath
            if ($null -eq $stateText) { $answer.status = "missing"; $answer.fresh = $false; break }
            $state = $stateText | ConvertFrom-Json
            $saved = ConvertTo-Insta52Utc $state.SavedUtc
            if ($null -eq $saved -or $null -eq $state.CurrentItemIndex -or $null -eq $state.PositionTicks) { throw "the state file lacks SavedUtc, CurrentItemIndex or PositionTicks" }
            $answer.status = "ok"
            $answer.saved_utc = $saved
            $answer.index = [int]$state.CurrentItemIndex
            $answer.position_s = [double]$state.PositionTicks / $Insta52TicksPerSecond
            $answer.transport = if ($null -ne $state.TransportState) { [int]$state.TransportState } else { $null }
            $answer.loop = ($state.LoopPlaylist -eq $true)
            $answer.age_s = ($NowUtc - $saved).TotalSeconds
            $answer.fresh = ($answer.age_s -le $Insta52FreshSeconds -and $answer.age_s -ge (0 - $Insta52FutureToleranceSeconds))
            $listText = Read-SharedText -Path $listPath
            if ($null -ne $listText) {
                $list = $listText | ConvertFrom-Json
                $listSaved = ConvertTo-Insta52Utc $list.savedUtc
                if ($null -ne $listSaved -and [math]::Abs(($listSaved - $saved).TotalSeconds) -le $Insta52SameSaveSeconds) {
                    $answer.items = @($list.items)
                    $answer.playlist_match = $true
                }
            }
            if ($answer.playlist_match) { break }       # otherwise a save may have landed between the two reads: look once more
        }
        catch {
            $answer.status = "unreadable"
            $answer.fresh = $false
        }
    }
    try {
        $settings = Read-SharedText -Path (Join-Path $Root "$Channel\Settings\GeneralSettings.json")
        if ($null -ne $settings) { $answer.channel_name = [string](($settings | ConvertFrom-Json).ChannelName) }
    }
    catch { $answer.channel_name = "" }           # the name is only a cross-check; an unreadable settings file costs that and nothing else
    return $answer
}

function Format-Insta52Clock {
    param([double]$Seconds)
    $whole = [math]::Floor($Seconds)
    return "{0:00}:{1:00}:{2:00}" -f [math]::Floor($whole / 3600), [math]::Floor(($whole % 3600) / 60), ($whole % 60)
}

function Get-Insta52NextName {
    # The next ENABLED item after $Index, wrapping to the top only when the playlist loops. $null at the end of a playlist that does not loop.
    param([object[]]$Items, [int]$Index, [bool]$Loop)
    $count = $Items.Count
    for ($step = 1; $step -le $count; $step++) {
        $j = $Index + $step
        if ($j -ge $count) {
            if (-not $Loop) { return $null }
            $j -= $count
        }
        $row = $Items[$j]
        if ($row.enabled -ne $false -and -not [string]::IsNullOrWhiteSpace([string]$row.name)) { return [string]$row.name }
    }
    return $null
}

function Get-Insta52Item {
    # The item on air: items[CurrentItemIndex]. "timed" says whether its start and length can be worked out. Only a plain media item with no in or out point is timed, because
    # those are the only items seen so far; a nested playlist, any other type or a trimmed clip is still NAMED, with no bar drawn on a guess. $null when nothing can be named.
    param($Channel)
    if ($null -eq $Channel -or $Channel.status -ne "ok" -or $null -eq $Channel.items) { return $null }
    $items = @($Channel.items)
    $i = [int]$Channel.index
    if ($i -lt 0 -or $i -ge $items.Count) { return $null }
    $row = $items[$i]
    $name = [string]$row.name
    if ([string]::IsNullOrWhiteSpace($name)) { return $null }
    $sourceTicks = 0.0
    if ($null -ne $row.sourceDurationTicks) { $sourceTicks = [double]$row.sourceDurationTicks }
    $inTicks = 0.0
    if ($null -ne $row.inPointTicks) { $inTicks = [double]$row.inPointTicks }
    $timed = ([string]$row.type -ieq "media") -and ($inTicks -eq 0) -and ($null -eq $row.outPointTicks) -and ($sourceTicks -gt 0)
    $duration = $null
    $clock = ""
    if ($timed) {
        $duration = [math]::Round($sourceTicks / $Insta52TicksPerSecond, 1)
        $clock = Format-Insta52Clock -Seconds $duration
    }
    return [ordered]@{ index = $i; filename = $name; duration_s = $duration; duration = $clock; timed = $timed; next = (Get-Insta52NextName -Items $items -Index $i -Loop $Channel.loop) }
}

function Update-Insta52Motion {
    # Per feed, from consecutive SAVES (not consecutive heartbeats): is the position moving, how long since it last moved, and the item's start.
    # THE START IS LATCHED. Core knows an item as "file name + start" and takes the time an item spent paused off that start itself (its _pause marks). If the start were worked
    # out afresh on every heartbeat it would drift with each save and, during a pause, Core would take the pause off twice. So it is worked out once per item and replaced only
    # when a save that MOVED shows it more than $Insta52RelatchSeconds away: a seek, or the end of a pause (the start then moves on by the pause, the item key changes and Core's
    # pause count restarts from zero, so the bar stays right).
    param([hashtable]$State, [string]$Feed, $Channel, $Item, [datetime]$NowUtc)
    $track = $State[$Feed]
    if ($null -eq $track) { $track = @{}; $State[$Feed] = $track }
    $usable = ($null -ne $Channel -and $Channel.status -eq "ok" -and $Channel.fresh)
    $moved = $false
    if ($null -ne $Channel -and $Channel.status -eq "ok" -and $null -ne $Channel.saved_utc -and $Channel.saved_utc -ne $track.saved) {
        if ($null -ne $track.saved) {
            $moved = ($Channel.index -ne $track.index) -or ([math]::Abs($Channel.position_s - $track.position) -gt 0.001)
            if ($moved) { $track.last_move = $Channel.saved_utc }
        }
        else { $track.first_seen = $Channel.saved_utc }
        $track.saved = $Channel.saved_utc
        $track.index = $Channel.index
        $track.position = $Channel.position_s
    }

    $word = "unknown"                                  # a stale or unreadable file says nothing about play or pause
    if ($usable) {
        switch ($Channel.transport) { 0 { $word = "stopped" } 1 { $word = "playing" } 2 { $word = "paused" } }
    }
    $anchor = if ($null -ne $track.last_move) { $track.last_move } else { $track.first_seen }
    $age = 0.0
    if ($null -ne $anchor) { $age = [math]::Max(0.0, ($NowUtc - $anchor).TotalSeconds) }
    $advancing = $false
    if ($null -ne $track.last_move -and $age -le $Insta52FreshSeconds -and $word -ne "paused" -and $word -ne "stopped") { $advancing = $true }
    elseif ($null -eq $track.last_move -and $age -le $Insta52FreshSeconds) { $advancing = $null }      # first look: no movement can have been seen yet, so no claim
    $ageOut = 0
    if ($advancing -eq $false) { $ageOut = [int][math]::Round($age, 0) }

    $started = $null
    if ($usable -and $null -ne $Item -and $Item.timed) {
        $raw = $Channel.saved_utc.AddSeconds(0 - $Channel.position_s)
        $computed = [datetime]::new([long]([math]::Round($raw.Ticks / $Insta52TicksPerSecond) * $Insta52TicksPerSecond), [DateTimeKind]::Utc)
        $key = "{0}|{1}" -f $Item.index, $Item.filename
        if ($track.latch_key -ne $key -or $null -eq $track.latch) { $track.latch = $computed; $track.latch_key = $key }
        elseif ($moved -and [math]::Abs(($computed - $track.latch).TotalSeconds) -gt $Insta52RelatchSeconds) { $track.latch = $computed }
        $started = $track.latch.ToString("o")
    }
    return [ordered]@{
        transport_state     = $word
        advancing           = $advancing
        advance_age_seconds = $ageOut
        started_utc         = $started
        pause_quiet         = ($usable -and $word -eq "paused")
    }
}

function Resolve-Insta52Presence {
    # Which feeds have a running Insta. MAIN runs two IDENTICAL InstaPlayout.exe processes and nothing in the process list says which channel each one is (owner's choice
    # 2026-12-08: this counting rule first). A process count of zero means every feed is down. Enough processes for every feed means every feed is up (a paused or hung
    # channel is not "down"). With fewer processes than feeds, a channel whose state file is still being saved is up; a stale one is down only when every process is
    # accounted for by a fresh channel. Otherwise a process is unaccounted for and nothing can say which stale channel it belongs to: $null ("unknown"), never a false "down".
    # Limit: a process of the unused Insta 3 or 4, if ever opened, counts like any other.
    param([int]$ProcessCount, $FreshByFeed)
    $feeds = @($FreshByFeed.Keys)
    $freshCount = @($feeds | Where-Object { $FreshByFeed[$_] -eq $true }).Count
    $answer = [ordered]@{}
    foreach ($feed in $feeds) {
        if ($ProcessCount -le 0) { $answer[$feed] = $false }
        elseif ($FreshByFeed[$feed] -eq $true -or $ProcessCount -ge $feeds.Count) { $answer[$feed] = $true }
        elseif ($ProcessCount -le $freshCount) { $answer[$feed] = $false }
        else { $answer[$feed] = $null }
    }
    return $answer
}

function Get-ActivityMonitorBlock {
    # The heartbeat's activity_monitor block. Core holds a red alarm only for a sender that sends this block, and releases it only when the sender itself confirms
    # steady playout (advance_alarm_confirmed). The old path measures engine CPU and confirms, so it sends the block. The 5.2 path never confirms until the supervised
    # pause test, so it sends $null: with the block, a red on MAIN could never clear (seen live 2026-12-07, both tiles held red for hours while both channels played).
    # Until then a red on MAIN clears as soon as the heartbeat shows the channel back, the same as any sender that cannot confirm.
    param([bool]$Use52)
    if ($Use52) { return $null }
    return @{ version = 1; model = "engine_cpu_activity"; floor_cores = $BusyFloorCores; startup_grace_seconds = $StartupGraceSeconds }
}

function Test-Insta52ChannelName {
    # Does the Channel Name typed into Insta look like this feed? Compared on the first three letters, so "Carribean" (as typed on MAIN) still agrees with caribbean.
    # $null for a blank name. Only ever a cross-check: the channel-to-feed setting above decides.
    param([string]$Feed, [string]$ChannelName)
    $name = ([string]$ChannelName -replace '[^A-Za-z]', '').ToLowerInvariant()
    if (-not $name) { return $null }
    $prefix = ([string]$Feed -replace '[^A-Za-z]', '').ToLowerInvariant()
    if ($prefix.Length -gt 3) { $prefix = $prefix.Substring(0, 3) }
    return $name.StartsWith($prefix)
}

function Test-Insta52Mode {
    # Which path this cycle takes. InstaPlayout.exe running: 5.2.0. Only the old Insta running: the old path (so going back to the old Insta still works). Neither running:
    # 5.2.0 when its folder exists (it then reports both feeds down), else the old path.
    param([int]$NewCount, [int]$OldCount, [bool]$RootExists)
    if ($NewCount -gt 0) { return $true }
    if ($OldCount -gt 0) { return $false }
    return $RootExists
}

function Get-Insta52IndexSignature {
    # One line that changes when a channel's item or play state changes: "usa:10/1|caribbean:12/1" (index/TransportState). Read once a second by the item-change wait so a new
    # item reaches Core within a couple of seconds; position and save time are left out on purpose, or the wait would end at every 5 s save. Never throws.
    param([string]$Root)
    $parts = @()
    foreach ($feed in $Insta52Channels.Keys) {
        $part = "missing"
        try {
            $text = Read-SharedText -Path (Join-Path $Root ($Insta52Channels[$feed] + "\Recovery\SessionState.json"))
            if ($null -ne $text) {
                $index = [regex]::Match($text, '"CurrentItemIndex"\s*:\s*(-?\d+)')
                $transport = [regex]::Match($text, '"TransportState"\s*:\s*(\d+)')
                if ($index.Success) { $part = "{0}/{1}" -f $index.Groups[1].Value, $(if ($transport.Success) { $transport.Groups[1].Value } else { "?" }) }
                else { $part = "unreadable" }
            }
        }
        catch { $part = "unreadable" }
        $parts += "${feed}:$part"
    }
    return ($parts -join "|")
}

# The DeckLink output each channel is set to drive (Settings\decklink-output.json, the unpublished design notes). The sender only REPORTS it; Core holds what each channel
# should be and shows a warning when it differs. Numbers become words only where their meaning is known; anything else is sent as its number so it shows as a difference.
# Insta stores the video mode as Blackmagic's four-letter mode code packed into a number (1214854704 = 0x48693630 = "Hi60" = 1080i60).
# LEARN: the table below is ORDINAL (case kept apart). Blackmagic uses "Hp59" for 1080p59.94 and "hp59" for 720p59.94; a normal PowerShell hashtable ignores case, would
# treat those as one key, and would silently report a 720p channel as 1080p. A lookup table is only as exact as the comparison it uses.
$Insta52ModeNames = New-Object 'System.Collections.Generic.Dictionary[string,string]' ([StringComparer]::Ordinal)
foreach ($pair in @(
        @("Hi50", "1080i50"), @("Hi59", "1080i59.94"), @("Hi60", "1080i60"),
        @("Hp25", "1080p25"), @("Hp29", "1080p29.97"), @("Hp30", "1080p30"), @("Hp50", "1080p50"), @("Hp59", "1080p59.94"), @("Hp60", "1080p60"),
        @("hp50", "720p50"), @("hp59", "720p59.94"), @("hp60", "720p60"))) { $Insta52ModeNames.Add($pair[0], $pair[1]) }
$Insta52ConnectionNames = @{ 1 = "SDI" }               # Insta's VideoOutputConnection, as set in its DeckLink Output dialog on MAIN 2026-12-08
$Insta52PixelFormatNames = @{ 1 = "8-bit YUV 4:2:2" }   # Insta's PixelFormat, same source

function ConvertFrom-Insta52FourCC {
    # Four ASCII letters packed big-endian into a number. $null for anything that is not a whole number holding four printable letters (never a guess).
    param($Value)
    if (-not ($Value -is [int] -or $Value -is [long])) { return $null }
    $n = [long]$Value
    if ($n -lt 0 -or $n -gt 4294967295) { return $null }
    $code = -join @(24, 16, 8, 0 | ForEach-Object { [char](($n -shr $_) -band 0xFF) })
    if ($code -cnotmatch '^[\x20-\x7E]{4}$') { return $null }
    return $code
}

function Read-Insta52Output {
    # One channel's DeckLink output settings as Insta saved them. status: "ok", "missing" (no settings file) or "unreadable"; with anything but "ok" only the status is sent.
    # Read the same way as the state files: shared, never written. Read whether or not Insta is running: this is its saved setup, not its live state.
    param([string]$Root, [string]$Channel)
    try {
        $deckText = Read-SharedText -Path (Join-Path $Root "$Channel\Settings\decklink-output.json")
        if ($null -eq $deckText) { return [PSCustomObject]@{ status = "missing" } }
        $deck = $deckText | ConvertFrom-Json
        # Enabled must be a real true/false: text like "true" is a file that makes no sense, and a switched-off output must never be read as on.
        if (-not ($deck.Enabled -is [bool])) { throw "Enabled is not true or false" }
        $modeCode = ConvertFrom-Insta52FourCC $deck.DisplayModeId
        $videoMode = $null
        if ($null -ne $modeCode) { $videoMode = $(if ($Insta52ModeNames.ContainsKey($modeCode)) { $Insta52ModeNames[$modeCode] } else { $modeCode }) }
        elseif ($null -ne $deck.DisplayModeId) { $videoMode = "mode $($deck.DisplayModeId)" }
        $connection = $null
        if ($null -ne $deck.VideoOutputConnection) {
            $c = [int]$deck.VideoOutputConnection     # [int] so the lookup matches: a hashtable keeps Int32 1 and Int64 1 apart
            $connection = $(if ($Insta52ConnectionNames.ContainsKey($c)) { $Insta52ConnectionNames[$c] } else { "connection $c" })
        }
        $pixelFormat = $null
        if ($null -ne $deck.PixelFormat) {
            $p = [int]$deck.PixelFormat
            $pixelFormat = $(if ($Insta52PixelFormatNames.ContainsKey($p)) { $Insta52PixelFormatNames[$p] } else { "format $p" })
        }
    }
    catch { return [PSCustomObject]@{ status = "unreadable" } }
    # The program preset is context only (what Insta renders before the card converts it). A missing or broken file leaves it null and never makes the output unreadable.
    $programFormat = $null
    try {
        $programText = Read-SharedText -Path (Join-Path $Root "$Channel\Settings\ProgramOutput.json")
        if ($null -ne $programText) {
            $preset = ($programText | ConvertFrom-Json).PresetId
            if ($preset -is [string] -and $preset) { $programFormat = $preset }
        }
    }
    catch { $programFormat = $null }
    return [PSCustomObject][ordered]@{
        status          = "ok"
        enabled         = $deck.Enabled
        device          = $(if ($deck.DeviceDisplayName -is [string]) { $deck.DeviceDisplayName } else { $null })
        connection      = $connection
        video_mode      = $videoMode
        video_mode_code = $modeCode
        pixel_format    = $pixelFormat
        embedded_audio  = $(if ($deck.EnableEmbeddedAudio -is [bool]) { $deck.EnableEmbeddedAudio } else { $null })
        audio_channels  = $(if ($deck.AudioChannelCount -is [int] -or $deck.AudioChannelCount -is [long]) { [int]$deck.AudioChannelCount } else { $null })
        program_format  = $programFormat
    }
}

function Get-Insta52Instances {
    # The heartbeat's instances for Insta 5.2.0, in the same shape the old path sends (feed, engine_present, now_playing, advancing, advance_age_seconds), so Core needs no change.
    # Launcher fields are left out: Core only reacts to launcher_present when it is false. $Bindings (the old path's remembered pairs) is passed back untouched.
    param([int]$ProcessCount, [string]$Root, [datetime]$NowUtc, $Bindings)
    $channels = @{}
    $freshBy = [ordered]@{}
    foreach ($feed in $Insta52Channels.Keys) {
        $channels[$feed] = Read-Insta52Channel -Root $Root -Channel $Insta52Channels[$feed] -NowUtc $NowUtc
        $freshBy[$feed] = ($channels[$feed].status -eq "ok" -and $channels[$feed].fresh)
    }
    $presence = Resolve-Insta52Presence -ProcessCount $ProcessCount -FreshByFeed $freshBy
    $instances = @()
    $verdicts = [ordered]@{}
    $i = 0
    foreach ($feed in $Insta52Channels.Keys) {
        $motion = $null
        $schedule = $null
        $ch = $channels[$feed]
        $present = $presence[$feed]
        $check = Test-Insta52ChannelName -Feed $feed -ChannelName $ch.channel_name
        $instance = [ordered]@{
            instance_index          = $i
            feed                    = $feed
            insta_version           = "5.2.0"
            state_source            = "session_state"
            insta_channel           = $ch.channel
            insta_channel_name      = $ch.channel_name
            binding_check           = $(if ($null -eq $check) { "no-name" } elseif ($check) { "agrees" } else { "disagrees" })
            engine_present          = $present
            player_state            = $(if ($null -eq $present) { "unknown" } elseif ($present) { "running" } else { "down" })
            state_status            = $ch.status
            state_saved_utc         = $(if ($null -ne $ch.saved_utc) { $ch.saved_utc.ToString("o") } else { $null })
            state_age_seconds       = $(if ($null -ne $ch.age_s) { [math]::Round($ch.age_s, 1) } else { $null })
            transport_state         = "unknown"
            advance_alarm_confirmed = $false
            output                  = Read-Insta52Output -Root $Root -Channel $Insta52Channels[$feed]
        }
        if ($present -is [bool] -and -not $present) {
            $script:Insta52Track.Remove($feed)            # a replacement Insta starts a fresh measurement
        }
        else {
            $item = Get-Insta52Item -Channel $ch
            $motion = Update-Insta52Motion -State $script:Insta52Track -Feed $feed -Channel $ch -Item $item -NowUtc $NowUtc
            $schedule = Get-Insta52ScheduleOnAir -Root $Root -Channel $Insta52Channels[$feed] -NowUtc $NowUtc
            if ($schedule.mode -eq "schedule") {
                # Forget the Main Playlist measurement while the schedule runs: that file does not move for hours, so at the handover its "last movement" would be hours old and
                # one momentary Stopped would be reported as a standstill that long (2026-12-21 00:01: 86467 s, a false red alarm).
                $script:Insta52Track.Remove($feed)
                # A program schedule is on air: the Main Playlist file's transport and position mean nothing (it says Stopped while its position counts), so no claim is made
                # about motion (advancing stays null, so Core makes no pause marks) and the item is named and timed from the schedule's own playlist and the PlayLog.
                $scheduled = $schedule.item
                $instance["transport_state"] = "unknown"
                $instance["advancing"] = $null
                $instance["advance_age_seconds"] = 0
                $instance["now_playing"] = [PSCustomObject][ordered]@{
                    filename    = $scheduled.filename
                    result      = "Insta schedule item " + ($scheduled.index + 1)
                    duration    = $(if ($null -ne $scheduled.duration_s) { Format-Insta52Clock -Seconds $scheduled.duration_s } else { "" })
                    duration_s  = $scheduled.duration_s
                    started_utc = $scheduled.started_utc.ToString("o")
                    next        = $scheduled.next
                }
            }
            else {
                $instance["transport_state"] = $motion.transport_state
                $instance["advancing"] = $motion.advancing
                $instance["advance_age_seconds"] = $motion.advance_age_seconds
                if ($motion.pause_quiet) {
                    $instance["pause_quiet"] = $true
                    $instance["pause_quiet_age_seconds"] = $motion.advance_age_seconds
                }
                if ($null -ne $item) {
                    $instance["now_playing"] = [PSCustomObject][ordered]@{
                        filename    = $item.filename
                        result      = "Insta playlist item " + ($item.index + 1)
                        duration    = $item.duration
                        duration_s  = $item.duration_s
                        started_utc = $(if ($item.timed) { $motion.started_utc } else { $null })
                        next        = $item.next
                    }
                }
            }
        }
        try { $verdicts[$feed] = Get-Insta52Verdict -Channel $ch -Motion $motion -Schedule $schedule -Present $present -NowUtc $NowUtc }
        catch { $verdicts[$feed] = New-Insta52Verdict -Verdict "unknown" -Reason "verdict_error" }
        if ($check -eq $false) {
            $warnKey = "{0}|{1}" -f $feed, $ch.channel_name
            if (-not $script:Insta52NameWarned.ContainsKey($warnKey)) {
                $script:Insta52NameWarned[$warnKey] = $true
                Write-Log ("WARNING: Insta's Channel Name on {0} is '{1}', which does not look like '{2}'. The sender still reports {0} as {2} (its setting); check which channel is which." -f $ch.channel, $ch.channel_name, $feed)
            }
        }
        $instances += [PSCustomObject]$instance
        $i++
    }
    return @{ instances = $instances; extra_count = [math]::Max(0, $ProcessCount - $Insta52Channels.Count); bindings = $Bindings; verdicts = $verdicts }
}
#endregion insta52

#region insta52-standstill
# This part is its own region on purpose: the insta52 region above only ever READS Insta's files (a test enforces that), while this one also keeps one small file of its own
# (the events it has told Core are open), in the sender's own state folder and nowhere near Insta's.
# ---- Standstill events and the schedule reader (the unpublished design notes section 10) ------------------------------------------------------------------------
# The same event contract SITE-B's detector uses (the unpublished design notes): POST /event, severity warning, detail {"phase":"ongoing","ongoing_s":N,"feed":"usa"}, the first post
# once the fault is 15 s old, repeated every 30 s, closed with {"phase":"end","duration_s":N}. Core turns that into the 45 s yellow and 60 s red ladder itself, matches the tile
# through detail.feed, and lets an unrefreshed marker fade to "Unconfirmed" after 120 s. This sender still sends NO activity_monitor block and never confirms an advance alarm, so a
# red here clears as soon as the fault ends (the 2026-12-07 lesson in Get-ActivityMonitorBlock stays true).
# LEARN: every question gets THREE answers, not two: fault, fine, or "cannot tell". Only a proven fault opens an event; "cannot tell" opens nothing and keeps what is already open.
# A detector that turns doubt into an alarm teaches the operators to ignore it.
# Event names must contain a word Core's _event_status knows (paused, frozen, not_advancing ...); an unknown name is silently no alarm at all.
$Insta52EventFirstSeconds = 15.0         # a fault younger than this is not posted (the same 15 s as SITE-B's pause rule)
$Insta52EventRepeatSeconds = 30.0        # the refresh that keeps Core's marker from fading to Unconfirmed
$Insta52HungSeconds = 30.0               # Insta has not saved its state for this long while its process is running
$Insta52OverrunToleranceSeconds = 75.0   # measured on MAIN 2026-12-08: of 98 schedule items, one played 71.2 s and one 14.2 s longer than its listed length, with no pause or event logged
$Insta52OpenExpirySeconds = 1800.0       # Core ignores a marker nobody refreshed for 30 minutes, so a close that could not be sent for that long is dropped
$Insta52OperatorEventPattern = 'Play Now|Stop|Pause|Skip|Jump|Next|Prev|Seek|Resume|Playback|Schedule (End|Cancel|Abort)'
$script:Insta52Open = @{}                # feed -> the event Core has been told is open: type, cause, fault_start_utc, last_post_utc, force_end
$script:Insta52OpenPath = $null
$script:Insta52FileCache = @{}           # path -> what the file held when it last changed (size and write time), so a 100-line log is not parsed every 10 s
$script:Insta52VerdictNoted = @{}

function Read-Insta52JsonLines {
    # The lines of a JSON-lines file as objects. A line that does not parse (Insta is appending to it right now) is skipped; the next read sees the whole line.
    param([string]$Path)
    $info = [IO.FileInfo]::new($Path)
    $key = "{0}|{1}" -f $info.Length, $info.LastWriteTimeUtc.Ticks
    $cached = $script:Insta52FileCache[$Path]
    if ($null -ne $cached -and $cached.key -eq $key) { return $cached.rows }
    $text = Read-SharedText -Path $Path
    $rows = New-Object System.Collections.ArrayList
    if ($null -ne $text) {
        foreach ($line in ($text -split "`r?`n")) {
            if ([string]::IsNullOrWhiteSpace($line)) { continue }
            try { [void]$rows.Add(($line | ConvertFrom-Json)) } catch { }
        }
    }
    $script:Insta52FileCache[$Path] = @{ key = $key; rows = $rows.ToArray() }
    return $script:Insta52FileCache[$Path].rows
}

function Get-Insta52NewestFiles {
    # The newest $Count files of a log folder (they are named by date, so the name order is the time order). Empty when the folder does not exist.
    param([string]$Dir, [int]$Count)
    if (-not [IO.Directory]::Exists($Dir)) { return @() }
    return @([IO.Directory]::GetFiles($Dir, "*.jsonl") | Sort-Object | Select-Object -Last $Count)
}

function Read-Insta52PlayLogRows {
    # What Insta has FINISHED playing on one channel, oldest first: from the two newest PlayLog files (a row is filed under the day it STARTED, and a schedule runs across
    # midnight). A row is written when its item ends, never while it plays. Times are converted to UTC from the offset each row carries.
    param([string]$Root, [string]$Channel)
    $rows = New-Object System.Collections.ArrayList
    foreach ($file in (Get-Insta52NewestFiles -Dir (Join-Path $Root "$Channel\Logs\PlayLog") -Count 2)) {
        foreach ($raw in @(Read-Insta52JsonLines -Path $file)) {
            $start = ConvertTo-Insta52Utc $raw.StartTime
            $end = ConvertTo-Insta52Utc $raw.EndTime
            if ($null -eq $start -or $null -eq $end) { continue }
            $startText = if ($raw.StartTime -is [string]) { $raw.StartTime } else { $raw.StartTime.ToString("o") }
            [void]$rows.Add([PSCustomObject]@{ start_utc = $start; end_utc = $end; local_date = $startText.Substring(0, 10); source = [string]$raw.Source
                                               parent = [string]$raw.ParentPlaylist; name = [string]$raw.ItemName; status = [string]$raw.Status })
        }
    }
    return @($rows | Sort-Object end_utc)
}

function Test-Insta52OperatorActed {
    # Did an operator do something that moves what is on air (Play Now, stop, skip ...) between $SinceUtc and $UntilUtc? Then the schedule's own order no longer says what is playing.
    param([string]$Root, [string]$Channel, [datetime]$SinceUtc, [datetime]$UntilUtc)
    foreach ($file in (Get-Insta52NewestFiles -Dir (Join-Path $Root "$Channel\Logs\EventLog") -Count 2)) {
        foreach ($raw in @(Read-Insta52JsonLines -Path $file)) {
            $at = ConvertTo-Insta52Utc $raw.Timestamp
            if ($null -ne $at -and $at -gt $SinceUtc -and $at -le $UntilUtc -and ([string]$raw.Event) -match $Insta52OperatorEventPattern) { return $true }
        }
    }
    return $false
}

function Get-Insta52ParentItems {
    # The ENABLED items of the playlist that the day's custom schedule plays, found from the schedule file (its item's source path). items is $null, with a reason, when the files
    # do not say. Only the CustomBlock kind seen on MAIN is understood; any other kind is "cannot tell", never a guess.
    param([string]$Root, [string]$Channel, [string]$Date, [string]$ParentLeaf)
    $dir = Join-Path $Root "$Channel\Schedule"
    $kind = Read-SharedText -Path (Join-Path $dir "${Date}_ActiveProgramScheduleType.txt")
    if ($null -eq $kind -or $kind.Trim() -ne "CustomBlock") { return @{ items = $null; reason = "schedule_type" } }
    $bpsText = Read-SharedText -Path (Join-Path $dir "${Date}_CustomProgramSchedule.bps")
    if ($null -eq $bpsText) { return @{ items = $null; reason = "schedule_file_missing" } }
    $bps = $bpsText | ConvertFrom-Json
    if ($bps.enabled -ne $true) { return @{ items = $null; reason = "schedule_disabled" } }
    foreach ($block in @($bps.blocks)) {
        if ($block.enabled -ne $true) { continue }
        foreach ($entry in @($block.items)) {
            if ($entry.enabled -eq $false -or [IO.Path]::GetFileName([string]$entry.source) -ine $ParentLeaf) { continue }
            $path = [string]$entry.source
            $info = [IO.FileInfo]::new($path)
            if (-not $info.Exists) { return @{ items = $null; reason = "playlist_missing" } }
            $key = "{0}|{1}" -f $info.Length, $info.LastWriteTimeUtc.Ticks
            $cached = $script:Insta52FileCache[$path]
            if ($null -eq $cached -or $cached.key -ne $key) {
                $parsed = (Read-SharedText -Path $path) | ConvertFrom-Json
                $script:Insta52FileCache[$path] = @{ key = $key; rows = @($parsed.items | Where-Object { $_.enabled -ne $false }) }
            }
            return @{ items = @($script:Insta52FileCache[$path].rows); reason = "ok" }
        }
    }
    return @{ items = $null; reason = "schedule_file_unmatched" }
}

function Get-Insta52ScheduleOnAir {
    # Is a program schedule on air on this channel, and which item? While one is, the Main Playlist's own file is NOT the truth: it says Stopped while its position keeps
    # counting (seen on MAIN 2026-12-08). Insta's ScheduleOccurrenceHistory is no help either: it still showed 12-08's block "running" on 12-10. What can be trusted is
    # the PlayLog (what has finished) plus the schedule's own playlist: the item on air is the next one in that playlist after the rows already logged, and it started when
    # the last row ended. mode: "schedule" (item says which), "main" (no schedule on air), "unknown" (reason says why; nothing downstream may alarm on it).
    param([string]$Root, [string]$Channel, [datetime]$NowUtc)
    $answer = [ordered]@{ mode = "unknown"; reason = "unreadable"; item = $null }
    try {
        $rows = @(Read-Insta52PlayLogRows -Root $Root -Channel $Channel)
        if ($rows.Count -eq 0) { $answer.mode = "main"; $answer.reason = "no_rows"; return $answer }
        $last = $rows[$rows.Count - 1]
        if (-not $last.source.StartsWith("Program Schedule", [StringComparison]::OrdinalIgnoreCase)) { $answer.mode = "main"; $answer.reason = "last_row_main_playlist"; return $answer }
        $first = $rows.Count - 1
        while ($first -gt 0 -and $rows[$first - 1].source -eq $last.source -and $rows[$first - 1].parent -eq $last.parent) { $first-- }
        $plan = Get-Insta52ParentItems -Root $Root -Channel $Channel -Date $rows[$first].local_date -ParentLeaf $last.parent
        if ($null -eq $plan.items) { $answer.reason = $plan.reason; return $answer }
        $items = @($plan.items)
        $done = $rows.Count - $first
        for ($i = 0; $i -lt $done; $i++) {
            # Every logged row must be the schedule's item in the same place. One that is not (a skipped item, a different playlist) means the order cannot be trusted.
            if ($i -ge $items.Count -or $rows[$first + $i].name -ne [string]$items[$i].name) { $answer.reason = "order_mismatch"; return $answer }
        }
        if ($done -ge $items.Count) { $answer.mode = "main"; $answer.reason = "schedule_finished"; return $answer }     # (the last item is logged "Stopped" when the schedule ends: that is the normal end)
        if ($last.status -ne "Completed") { $answer.reason = "last_item_not_completed"; return $answer }
        if (Test-Insta52OperatorActed -Root $Root -Channel $Channel -SinceUtc $last.end_utc.AddSeconds(-1) -UntilUtc $NowUtc) { $answer.reason = "operator_action"; return $answer }
        $row = $items[$done]
        $duration = $null
        if (([string]$row.type) -ieq "media" -and $null -ne $row.sourceDurationTicks) {
            $outTicks = if ($null -ne $row.outPointTicks) { [double]$row.outPointTicks } else { [double]$row.sourceDurationTicks }
            $inTicks = if ($null -ne $row.inPointTicks) { [double]$row.inPointTicks } else { 0.0 }
            if ($outTicks - $inTicks -gt 0) { $duration = [math]::Round(($outTicks - $inTicks) / $Insta52TicksPerSecond, 1) }
        }
        $next = if ($done + 1 -lt $items.Count) { [string]$items[$done + 1].name } else { $null }
        $answer.mode = "schedule"
        $answer.reason = "block_running"
        $answer.item = [ordered]@{ index = $done; filename = [string]$row.name; duration_s = $duration; started_utc = $last.end_utc; next = $next }
    }
    catch { $answer.mode = "unknown"; $answer.reason = "unreadable"; $answer.item = $null }
    return $answer
}

function New-Insta52Verdict {
    param([string]$Verdict, [string]$Type = "", [string]$Cause = "", [double]$Age = 0.0, [string]$Reason = "")
    return [ordered]@{ verdict = $Verdict; type = $Type; cause = $Cause; age_s = [math]::Round($Age, 1); reason = $Reason }
}

function Get-Insta52Verdict {
    # One channel, one answer: "fault" (type, cause and how long), "ok", or "unknown". Pure: everything it needs is passed in.
    #   $Channel  Read-Insta52Channel's answer      $Motion  Update-Insta52Motion's answer ($null when the process is not running)
    #   $Schedule Get-Insta52ScheduleOnAir's answer $Present Resolve-Insta52Presence's answer for this feed ($true, $false or $null)
    param($Channel, $Motion, $Schedule, $Present, [datetime]$NowUtc)
    if ($Present -is [bool] -and -not $Present) { return New-Insta52Verdict -Verdict "ok" -Reason "player_not_running" }      # that is Core's Player Down, not a standstill
    if ($null -eq $Present) { return New-Insta52Verdict -Verdict "unknown" -Reason "presence_unknown" }
    if ($null -eq $Channel -or $Channel.status -ne "ok") { return New-Insta52Verdict -Verdict "unknown" -Reason "state_file_$($Channel.status)" }
    if (-not $Channel.fresh) {
        # Insta is running but has stopped saving its state: hung, or about to be.
        if ($Channel.age_s -ge $Insta52HungSeconds) { return New-Insta52Verdict -Verdict "fault" -Type "playout_frozen" -Cause "state_not_saved" -Age $Channel.age_s }
        return New-Insta52Verdict -Verdict "unknown" -Reason "state_save_late"
    }
    if ($null -eq $Motion) { return New-Insta52Verdict -Verdict "unknown" -Reason "no_motion" }
    if ($Schedule.mode -eq "unknown") { return New-Insta52Verdict -Verdict "unknown" -Reason ("schedule_" + $Schedule.reason) }
    if ($Schedule.mode -eq "schedule") {
        # The Main Playlist file means nothing now. The only thing left to check is whether the item on air has run far past its length.
        $item = $Schedule.item
        if ($null -eq $item.duration_s) { return New-Insta52Verdict -Verdict "unknown" -Reason "untimed_item" }
        $over = ($NowUtc - $item.started_utc).TotalSeconds - $item.duration_s - $Insta52OverrunToleranceSeconds
        if ($over -gt 0) { return New-Insta52Verdict -Verdict "fault" -Type "playout_not_advancing" -Cause "overrun" -Age $over }
        return New-Insta52Verdict -Verdict "ok" -Reason "within_length"
    }
    $age = [double]$Motion.advance_age_seconds
    switch ($Motion.transport_state) {
        "paused" { return New-Insta52Verdict -Verdict "fault" -Type "playout_paused" -Cause "paused" -Age $age }
        "stopped" {
            # A stopped channel's position does not move. If it moved within the last 15 s the file is contradicting itself: say nothing.
            if ($Motion.advancing -eq $true) { return New-Insta52Verdict -Verdict "unknown" -Reason "stopped_but_moving" }
            return New-Insta52Verdict -Verdict "fault" -Type "playout_not_advancing" -Cause "stopped" -Age $age
        }
        "playing" {
            if ($Motion.advancing -eq $false) { return New-Insta52Verdict -Verdict "fault" -Type "playout_frozen" -Cause "position_still" -Age $age }
            return New-Insta52Verdict -Verdict "ok" -Reason "advancing"
        }
    }
    return New-Insta52Verdict -Verdict "unknown" -Reason "transport_unknown"
}

function Get-Insta52EventPlan {
    # What to tell Core this cycle, given what Core has been told so far ($Open) and the verdicts. Pure: it changes nothing; Set-Insta52EventResult records each post
    # that really went out. Order matters: a close for the old event comes before the open of a different one.
    # LEARN: PowerShell variable names ignore case, so a local $open silently overwrote the parameter $Open here. Keep a local and a parameter apart by more than their capitals.
    param([hashtable]$Open, $Verdicts, [datetime]$NowUtc)
    $plan = @()
    $feeds = @($Open.Keys) + @($Verdicts.Keys | Where-Object { -not $Open.ContainsKey($_) })
    foreach ($feed in $feeds) {
        $current = $Open[$feed]
        $verdict = $Verdicts[$feed]
        $lasted = $(if ($null -ne $current) { [int][math]::Round(($NowUtc - $current.fault_start_utc).TotalSeconds) } else { 0 })
        if ($null -ne $current -and $current.force_end) {
            $plan += [PSCustomObject]@{ feed = $feed; kind = "end"; type = $current.type; detail = [ordered]@{ phase = "end"; duration_s = $lasted; feed = $feed; cause = $current.cause } }
            continue
        }
        if ($null -eq $verdict -or $verdict.verdict -eq "unknown") { continue }
        if ($verdict.verdict -eq "ok") {
            if ($null -ne $current) { $plan += [PSCustomObject]@{ feed = $feed; kind = "end"; type = $current.type; detail = [ordered]@{ phase = "end"; duration_s = $lasted; feed = $feed; cause = $current.cause } } }
            continue
        }
        if ($null -ne $current -and $current.type -ne $verdict.type) {
            $plan += [PSCustomObject]@{ feed = $feed; kind = "end"; type = $current.type; detail = [ordered]@{ phase = "end"; duration_s = $lasted; feed = $feed; cause = $current.cause } }
            $current = $null
        }
        if ($null -eq $current) {
            if ($verdict.age_s -lt $Insta52EventFirstSeconds) { continue }
            $start = $NowUtc.AddSeconds(0 - $verdict.age_s)
            $plan += [PSCustomObject]@{ feed = $feed; kind = "open"; type = $verdict.type; cause = $verdict.cause; fault_start_utc = $start
                                        detail = [ordered]@{ phase = "ongoing"; ongoing_s = [int][math]::Round($verdict.age_s); feed = $feed; cause = $verdict.cause } }
        }
        elseif ($null -eq $current.last_post_utc -or ($NowUtc - $current.last_post_utc).TotalSeconds -ge $Insta52EventRepeatSeconds) {
            $plan += [PSCustomObject]@{ feed = $feed; kind = "refresh"; type = $current.type; detail = [ordered]@{ phase = "ongoing"; ongoing_s = $lasted; feed = $feed; cause = $current.cause } }
        }
    }
    return $plan
}

function Set-Insta52EventResult {
    # Records one post. A post that failed changes nothing, so the same one is planned again next cycle.
    param([hashtable]$Open, $Post, [bool]$Ok, [datetime]$NowUtc)
    if (-not $Ok) { return }
    switch ($Post.kind) {
        "open" { $Open[$Post.feed] = @{ type = $Post.type; cause = $Post.cause; fault_start_utc = $Post.fault_start_utc; last_post_utc = $NowUtc; force_end = $false } }
        "refresh" { $Open[$Post.feed].last_post_utc = $NowUtc }
        "end" { $Open.Remove($Post.feed) }
    }
}

function Save-Insta52OpenState {
    # What Core has been told is open, kept on disk so a restart of this sender can close it (otherwise it would sit on the tile until it faded to Unconfirmed).
    param([hashtable]$Open, [string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    try {
        $rows = @($Open.Keys | ForEach-Object { [ordered]@{ feed = $_; type = $Open[$_].type; cause = $Open[$_].cause; fault_start_utc = $Open[$_].fault_start_utc.ToString("o")
                                                            last_post_utc = $(if ($null -ne $Open[$_].last_post_utc) { $Open[$_].last_post_utc.ToString("o") } else { $null }) } })
        $dir = Split-Path -Parent $Path
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        [IO.File]::WriteAllText($Path, (ConvertTo-Json -InputObject $rows -Depth 4), (New-Object System.Text.UTF8Encoding $false))
    }
    catch { Write-Log "NOTE: could not save the open standstill events ($($_.Exception.Message))." }
}

function Initialize-Insta52Events {
    # At start: every event the previous run left open is marked for closing (the close is sent on the first good cycle). If the fault is still there it simply opens again.
    param([string]$Path)
    $script:Insta52Open = @{}
    $script:Insta52OpenPath = $Path
    try {
        $text = Read-SharedText -Path $Path
        if ($null -eq $text -or [string]::IsNullOrWhiteSpace($text)) { return }
        $parsed = $text | ConvertFrom-Json          # assigned first: Windows PowerShell 5.1 hands a JSON array down the pipeline as ONE object
        foreach ($row in @($parsed)) {
            $start = ConvertTo-Insta52Utc $row.fault_start_utc
            if ([string]::IsNullOrWhiteSpace([string]$row.feed) -or $null -eq $start) { continue }
            $script:Insta52Open[[string]$row.feed] = @{ type = [string]$row.type; cause = [string]$row.cause; fault_start_utc = $start; last_post_utc = (ConvertTo-Insta52Utc $row.last_post_utc); force_end = $true }
        }
    }
    catch { Write-Log "NOTE: the open standstill events from the last run could not be read ($($_.Exception.Message)); they fade on Core by themselves." }
}

function Get-Insta52EventUrls {
    # The /event addresses next to the heartbeat ones: the same host, the same fallback, the same key.
    param([string[]]$HeartbeatUrls)
    return @($HeartbeatUrls | ForEach-Object { $_ -replace '/heartbeat/?$', '/event' })
}

function Send-Insta52Event {
    param([string[]]$Urls, [string]$Type, $Detail, [string]$Token)
    $body = [ordered]@{ hostname = $env:COMPUTERNAME; event_type = $Type; severity = "warning"; timestamp = [DateTime]::UtcNow.ToString("o"); detail = $Detail }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 5 -Compress))
    $sent = Send-Heartbeat -Urls $Urls -BodyBytes $bytes -Token $Token       # the same posting code as the heartbeat; only the address differs
    return [bool]$sent.ok
}

function Write-Insta52VerdictNote {
    # One log line when a channel's verdict CHANGES, never one per cycle.
    param($Verdicts)
    foreach ($feed in $Verdicts.Keys) {
        $v = $Verdicts[$feed]
        $key = "{0}|{1}|{2}" -f $v.verdict, $v.type, $(if ($v.verdict -eq "unknown") { $v.reason } else { $v.cause })
        if ($script:Insta52VerdictNoted[$feed] -eq $key) { continue }
        $script:Insta52VerdictNoted[$feed] = $key
        if ($v.verdict -eq "fault") { Write-Log ("STANDSTILL {0}: {1} ({2}) for {3} s." -f $feed, $v.type, $v.cause, [int]$v.age_s) }
        elseif ($v.verdict -eq "unknown") { Write-Log ("NOTE: {0} cannot be judged for standstill right now ({1}); no event is opened or changed on that." -f $feed, $v.reason) }
        else { Write-Log ("{0}: no standstill ({1})." -f $feed, $v.reason) }
    }
}

function Invoke-Insta52Events {
    # Runs one cycle of events, called only right after a heartbeat Core accepted. At most two posts per cycle and none after a failed one, so a sick network costs one
    # timeout, not a pile of them. Never throws into the loop. $Poster takes (type, detail) and returns whether Core accepted it.
    param($Verdicts, [datetime]$NowUtc, [scriptblock]$Poster)
    try {
        Write-Insta52VerdictNote -Verdicts $Verdicts
        foreach ($feed in @($script:Insta52Open.Keys)) {
            $posted = $script:Insta52Open[$feed].last_post_utc
            if ($null -ne $posted -and ($NowUtc - $posted).TotalSeconds -gt $Insta52OpenExpirySeconds) { $script:Insta52Open.Remove($feed) }
        }
        $changed = $false
        $sentCount = 0
        foreach ($post in @(Get-Insta52EventPlan -Open $script:Insta52Open -Verdicts $Verdicts -NowUtc $NowUtc)) {
            if ($sentCount -ge 2) { break }
            $ok = $false
            try { $ok = [bool](& $Poster $post.type $post.detail) } catch { $ok = $false }
            $sentCount++
            if ($ok) {
                Set-Insta52EventResult -Open $script:Insta52Open -Post $post -Ok $true -NowUtc $NowUtc
                if ($post.kind -ne "refresh") { $changed = $true }
                Write-Log ("EVENT sent: {0} {1} {2} ({3})." -f $post.feed, $post.kind, $post.type, $post.detail.phase)
            }
            else { Write-Log ("NOTE: the {0} event for {1} was not accepted; it is tried again next cycle." -f $post.kind, $post.feed); break }
        }
        if ($changed) { Save-Insta52OpenState -Open $script:Insta52Open -Path $script:Insta52OpenPath }
    }
    catch { Write-Log "NOTE: the standstill events failed this cycle ($($_.Exception.Message)); the heartbeat is not affected." }
}
#endregion insta52-standstill

function Start-HeartbeatLoop {
    Write-Log "Heartbeat sender starting. Listener=$ListenerUrl Fallback=$FallbackListenerUrl Standby=$StandbyListenerUrl Interval=${IntervalSeconds}s Floor=${BusyFloorCores}cores"

    # Fail fast if the token is missing. Retrying with no token would only produce 401s forever,
    # and the scheduled task's restart policy cannot create a missing file.
    if (-not (Test-Path -LiteralPath $TokenFile)) {
        Write-Log "FATAL: token file not found at $TokenFile. Cannot authenticate to the listener. Exiting."
        exit 2
    }
    $WatchdogToken = (Get-Content -LiteralPath $TokenFile -Raw).Trim()
    if ([string]::IsNullOrWhiteSpace($WatchdogToken)) {
        Write-Log "FATAL: token file $TokenFile is empty. Exiting."
        exit 2
    }
    Write-Log "Token file loaded from $TokenFile (value not logged)."

    # The encoder login (a one-line file "user:password", locked down like the token file). Without it the encoder reader is simply off; the heartbeat is not affected either way.
    $EncoderLogin = $null
    if ($EncoderMonitor) {
        $EncoderLogin = Read-EncoderLogin -Path $EncoderLoginFile
        if ($null -eq $EncoderLogin) { Write-Log "NOTE: the encoder reader is off: no usable login in $EncoderLoginFile (the heartbeat is not affected)." }
        else { Write-Log "Encoder reader on: the four encoders are read every ${EncoderPollSeconds}s with the login from $EncoderLoginFile (value not logged)." }
    }

    $bindingsPath = Join-Path $StateDir "feed-bindings.json"
    $bindings = Read-FeedBindings -Path $bindingsPath
    $lastSaved = ($bindings | ConvertTo-Json -Depth 3 -Compress)
    $watchedPaths = Get-WatchedItemPaths
    if ($StandstillEvents) { Initialize-Insta52Events -Path (Join-Path $StateDir "insta52-open-events.json") }

    while ($true) {
        $signature = $null          # what the watched files looked like just before this cycle reads the playlist; stays $null if that failed
        try {
            if ((Get-Date).Date -ne $script:LogPruneDay) {
                $null = Remove-OldLogs -Dir (Join-Path $PSScriptRoot "logs") -KeepDays $LogKeepDays
                $script:LogPruneDay = (Get-Date).Date
            }
            # Which Insta is this? 5.2.0 (InstaPlayout.exe, since 2026-12-07) or the old one, decided every cycle so a return to the old Insta needs no change here.
            $insta52Count = @(Get-Process -Name $Insta52ProcessName -ErrorAction SilentlyContinue).Count
            $oldInstaCount = 0
            if ($insta52Count -eq 0) { $oldInstaCount = @(Get-Process -Name "Insta Playout" -ErrorAction SilentlyContinue).Count }
            $use52 = Test-Insta52Mode -NewCount $insta52Count -OldCount $oldInstaCount -RootExists (Test-Path -LiteralPath $Insta52Root)
            if ($use52 -ne $script:Insta52Mode) {
                if ($use52) { Write-Log "Insta 5.2.0 path: reading each channel's saved state under $Insta52Root (Playout1 = usa, Playout2 = caribbean; Insta 3 and 4 are never read)." }
                else { Write-Log "Old Insta path: reading the Indytek folders and the Insta Playout process pairs." }
                $script:Insta52Mode = $use52
            }
            # BEFORE the playlist is read, so a change that lands during this cycle still ends the wait
            if ($use52) { $signature = Get-Insta52IndexSignature -Root $Insta52Root }
            else { $signature = Get-ItemChangeSignature -Paths $watchedPaths }
            $nowUtc = [DateTime]::UtcNow
            if ($use52) { $found = Get-Insta52Instances -ProcessCount $insta52Count -Root $Insta52Root -NowUtc $nowUtc -Bindings $bindings }
            else { $found = Get-InstaInstances -Bindings $bindings -NowUtc $nowUtc }
            $bindings = $found.bindings
            $serialized = ($bindings | ConvertTo-Json -Depth 3 -Compress)
            if ($serialized -ne $lastSaved) { Save-FeedBindings -Path $bindingsPath -Bindings $bindings; $lastSaved = $serialized }
            $instances = @($found.instances)
            if ($found.extra_count -gt 0) {
                # Informational only. Channels 3 and 4 are confirmed dormant, so this firing at all is worth a human glance.
                $one = ($found.extra_count -eq 1)
                $extraWhat = if ($use52) { if ($one) { "InstaPlayout.exe process" } else { "InstaPlayout.exe processes" } } else { if ($one) { "Insta Playout pair" } else { "Insta Playout pairs" } }
                Write-Log "NOTE: $($found.extra_count) extra $extraWhat beyond the two live players detected and excluded."
            }
            # Sent only on the old path, which can confirm playout and so can release a held alarm (see Get-ActivityMonitorBlock).
            $activityMonitor = Get-ActivityMonitorBlock -Use52 $use52
            $fields = @{
                hostname                  = $env:COMPUTERNAME
                timestamp                 = $nowUtc.ToString("o")
                expected_interval_seconds = $IntervalSeconds
                instance_count            = $instances.Count
                instances                 = $instances
                extra_instances_ignored   = $found.extra_count
                activity_monitor          = $activityMonitor
            }
            if ($SiteCFeedMonitor) {
                $site_c = Get-SiteCFeedReport -Group $SiteCFeedGroup -Ports $SiteCFeedPorts -LanPrefix $SiteCFeedLanPrefix -MonoSeconds (Get-MonotonicSeconds)
                $fields.site_c_feed = $site_c
                $site_cLine = Get-SiteCLogLine -Report $site_c
                if ($site_cLine) { Write-Log $site_cLine }
            }
            if ($EncoderMonitor -and $null -ne $EncoderLogin) {
                try {
                    $encoderReport = Get-EncoderStatusReport -Login $EncoderLogin -MonoSeconds (Get-MonotonicSeconds) -PollSeconds $EncoderPollSeconds
                    if ($null -ne $encoderReport) { $fields.encoder_status = $encoderReport }
                }
                catch {
                    $decision = Get-FailureLogDecision -State $script:EncoderLog -MonoSeconds (Get-MonotonicSeconds)
                    if ($decision.log) { Write-Log "NOTE: the encoder reader failed ($($_.Exception.Message)); the heartbeat goes without it ($($decision.suppressed) more since the last note)." }
                }
            }
            $payload = $fields | ConvertTo-Json -Depth 5 -Compress

            $bodyBytes = [Text.Encoding]::UTF8.GetBytes($payload)
            $sent = Send-Heartbeat -Urls (Get-ListenerUrls -Primary $ListenerUrl -Fallback $FallbackListenerUrl) -BodyBytes $bodyBytes -Token $WatchdogToken
            # Core has been posted to. Now the standby gets its copy: in the background, once, never able to delay or fail anything above.
            Send-StandbyCopy -Url $StandbyListenerUrl -Json $payload -PrimaryOk ([bool]$sent.ok) -Token $WatchdogToken
            if ($sent.ok) {
                if ($sent.index -gt 0) {
                    # The encrypted address failed and the fallback carried this heartbeat. Rate-limited: it repeats every cycle during an outage.
                    $decision = Get-FailureLogDecision -State $script:FallbackLog -MonoSeconds (Get-MonotonicSeconds)
                    if ($decision.log) { Write-Log "NOTE: the first listener address failed; sending over the fallback address instead ($($decision.suppressed) more since the last note)." }
                }
            }
            elseif ($sent.refused -eq 401) {
                # The listener is reachable but rejects our token (a configuration problem), unlike a connectivity failure.
                Write-Log "SEND REJECTED (HTTP 401): listener refused the key. Check that $TokenFile holds the key issued for this machine on Core."
            }
            elseif ($sent.refused -eq 403) {
                Write-Log "SEND REJECTED (HTTP 403): the listener refused this key for this machine's name. The key in $TokenFile belongs to a different machine."
            }
            else {
                # A send failure is a connectivity problem, not a fault: log and retry next cycle.
                $decision = Get-FailureLogDecision -State $script:FailureLog -MonoSeconds (Get-MonotonicSeconds)
                if ($decision.log) {
                    $more = if ($decision.suppressed -gt 0) { " (and $($decision.suppressed) more since the last note)" } else { "" }
                    Write-Log ("SEND FAILED: $($sent.error)" + $more)
                }
            }
            # Standstill events go out only right after a heartbeat Core accepted (so a dead network never costs a second set of timeouts), and never able to fail the loop.
            if ($sent.ok -and $use52 -and $StandstillEvents -and $null -ne $found.verdicts) {
                $eventUrls = Get-Insta52EventUrls -HeartbeatUrls (Get-ListenerUrls -Primary $ListenerUrl -Fallback $FallbackListenerUrl)
                Invoke-Insta52Events -Verdicts $found.verdicts -NowUtc ([DateTime]::UtcNow) -Poster ({ param($type, $detail) Send-Insta52Event -Urls $eventUrls -Type $type -Detail $detail -Token $WatchdogToken }.GetNewClosure())
            }
        }
        catch {
            Write-Log "LOOP ERROR (non-fatal, continuing): $($_.Exception.Message)"
        }
        # Up to $IntervalSeconds, but an item change (Insta rewriting the playlist or status file) ends it within a couple of seconds. Every one-second step goes through
        # Wait-WithSiteCDrain, so the Site C sockets are emptied once a second exactly as before; with no baseline it is that plain wait for the whole interval.
        if ($null -eq $signature) { Wait-WithSiteCDrain -Seconds $IntervalSeconds }
        else { $null = Wait-ForItemChangeOrInterval -Baseline $signature -IntervalSeconds $IntervalSeconds -GetSignature { if ($use52) { Get-Insta52IndexSignature -Root $Insta52Root } else { Get-ItemChangeSignature -Paths $watchedPaths } } -Sleep { param($seconds) Wait-WithSiteCDrain -Seconds ([math]::Max(1, [int][math]::Round($seconds))) } }
    }
}

# Dot-sourcing (". script.ps1", as the tests do) loads the functions without starting the loop.
if ($MyInvocation.InvocationName -ne ".") { Start-HeartbeatLoop }

# File:         Test-PlayerProbe.ps1
# Purpose:      Tests edge/main/insta_player_probe.ps1, the read-only helper that says which clip each Insta engine's player is decoding: its decision logic with made-up
#               players (pure), the real open-file read against real processes holding a real file, the owner-engine parsing of real MAIN command lines, and the whole helper run
#               end to end against a stand-in player (a copy of powershell.exe named MServer.exe that burns CPU while holding a media file). Touches no Insta file or process.
# Inputs:       none. Run: powershell -NoProfile -ExecutionPolicy Bypass -File edge\tests\Test-PlayerProbe.ps1
# Outputs:      PASS/FAIL lines; exit code 0 when everything passed, 1 otherwise.
# Dependencies: the helper script, dot-sourced (its loop does not start when dot-sourced).
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$work = Join-Path ([IO.Path]::GetTempPath()) ("wd-probe-test-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$helper = Join-Path $repo "edge\main\insta_player_probe.ps1"
. $helper -StatePath (Join-Path $work "unused.json")
Initialize-Native

$script:failures = 0
function Assert-Equal($actual, $expected, $label) {
    if ($actual -ne $expected) { Write-Host "FAIL: $label (got '$actual', expected '$expected')"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function Assert-Null($actual, $label) {
    if ($null -ne $actual) { Write-Host "FAIL: $label (got '$actual', expected null)"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function New-Child($ProcessId, $Created, $Engine, $Cpu, $Read) { [PSCustomObject]@{ Pid = $ProcessId; Created = $Created; Engine = $Engine; Cpu = $Cpu; Read = $Read } }

try {
    # --- 1. the clip name is the file name
    Assert-Equal (Get-MediaName "C:\Media\R_Vunu Sube'g & Gopi.mp4") "R_Vunu Sube'g & Gopi.mp4" "the clip name is the file name, apostrophe and ampersand kept"

    # --- 2. a player that starts decoding while the helper watches gets a witnessed start; the name is given after two steady samples
    $found = { param($ProcessId) @{ name = "R_Sube Nev.mp4"; error = $null } }
    $state = @{}
    $t = 1000.0
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 100.0 1000000.0), (New-Child 12 6 214840 5.0 500.0)) -FindMedia $found
    Assert-Equal $a["214840"].decoding $false "the first look has no rates, so nothing is decoding yet"
    $t += 2
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 100.7 2800000.0), (New-Child 12 6 214840 5.0 500.0)) -FindMedia $found
    Assert-Equal $a["214840"].decoding $true "0.35 cores and 0.9 MB/s is decoding"
    Assert-Null $a["214840"].media "one sample does not name a clip yet"
    Assert-Equal $a["214840"].witnessed $false "a player already decoding when the helper started has NO witnessed start"
    $t += 2
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 101.4 4600000.0), (New-Child 12 6 214840 5.0 500.0)) -FindMedia $found
    Assert-Equal $a["214840"].media "R_Sube Nev.mp4" "named after two steady samples"
    Assert-Equal $a["214840"].witnessed $false "still no start: nobody saw it begin"
    Assert-Null $a["214840"].first_decoding_t "so no first_decoding_t is reported"
    # the next clip: a NEW player appears (idle), then starts decoding while the old one goes quiet
    $found2 = { param($ProcessId) @{ name = "R_Sube Mej.mp4"; error = $null } }
    $t += 2
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 101.4 4600000.0), (New-Child 12 6 214840 5.0 500.0), (New-Child 13 7 214840 0.1 100.0)) -FindMedia $found2
    $t += 2
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 101.4 4600000.0), (New-Child 12 6 214840 5.0 500.0), (New-Child 13 7 214840 0.8 1800000.0)) -FindMedia $found2
    Assert-Equal $a["214840"].decoding $true "the new player is decoding"
    $t += 2
    $a = Update-ProbeState -State $state -Now $t -Children @((New-Child 11 5 214840 101.4 4600000.0), (New-Child 12 6 214840 5.0 500.0), (New-Child 13 7 214840 1.5 3600000.0)) -FindMedia $found2
    Assert-Equal $a["214840"].media "R_Sube Mej.mp4" "the next clip is named"
    Assert-Equal $a["214840"].witnessed $true "a player seen to start decoding gets a witnessed start"
    Assert-Equal $a["214840"].player_pid 13 "and its pid is reported"
    Assert-Equal $a["214840"].first_decoding_t ([math]::Round($t - 3.0, 3)) "the start is the middle of the interval in which it began (the 2 s before the first sample that showed it)"

    # --- 3. a decoding player on ANOTHER engine is that engine's own answer, and never mixes in
    $state = @{}
    $t = 5000.0
    $two = { param($ProcessId) if ($ProcessId -eq 21) { @{ name = "USA clip.mp4"; error = $null } } else { @{ name = "CAR clip.mp4"; error = $null } } }
    foreach ($i in 0..3) {
        $a = Update-ProbeState -State $state -Now ($t + 2 * $i) -Children @((New-Child 21 1 9056 (10.0 + 0.4 * $i) (1000.0 + 1900000.0 * $i)), (New-Child 22 2 214840 (20.0 + 0.4 * $i) (1000.0 + 1900000.0 * $i))) -FindMedia $two
    }
    Assert-Equal $a["9056"].media "USA clip.mp4" "engine 9056 reports its own player's clip"
    Assert-Equal $a["214840"].media "CAR clip.mp4" "engine 214840 reports its own player's clip"

    # --- 4. idle leftovers never decode: many old idle players give no answer
    $state = @{}
    foreach ($i in 0..3) {
        $kids = 1..40 | ForEach-Object { New-Child (100 + $_) $_ 9056 (5.0 + 0.001 * $i) (500.0 + 10.0 * $i) }
        $a = Update-ProbeState -State $state -Now (7000.0 + 2 * $i) -Children $kids -FindMedia $found
    }
    Assert-Equal $a["9056"].decoding $false "forty idle leftovers are not a clip"
    Assert-Null $a["9056"].media "and give no name"

    # --- 5. a clip that cannot be read is retried no sooner than every 10 s, and says why
    $state = @{}
    $script:calls = 0
    $fail = { param($ProcessId) $script:calls++; @{ name = $null; error = "no media file open" } }
    foreach ($i in 0..5) { $a = Update-ProbeState -State $state -Now (9000.0 + 2 * $i) -Children @((New-Child 31 1 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $fail }
    Assert-Equal $script:calls 1 "an unreadable clip is looked up once in the first 10 s, not every sample"
    Assert-Null $a["9056"].media "no name is invented"
    Assert-Equal $a["9056"].error "no media file open" "the reason is reported"

    # --- 6. the name is held through a short gap, then dropped
    $state = @{}
    foreach ($i in 0..3) { $a = Update-ProbeState -State $state -Now (11000.0 + 2 * $i) -Children @((New-Child 41 1 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $found }
    Assert-Equal $a["9056"].media "R_Sube Nev.mp4" "named while decoding"
    $a = Update-ProbeState -State $state -Now 11008.0 -Children @((New-Child 41 1 9056 2.2 7700100.0)) -FindMedia $found
    Assert-Equal $a["9056"].media "R_Sube Nev.mp4" "kept 2 s into a gap (a gap between clips)"
    $a = Update-ProbeState -State $state -Now 11016.0 -Children @((New-Child 41 1 9056 2.2 7700100.0)) -FindMedia $found
    Assert-Null $a["9056"].media "dropped after the 6 s hold"

    # --- 7. a reused pid cannot inherit an earlier process's start (identity is pid AND creation time)
    $state = @{ witness = @{ (ConvertTo-CreatedKey -ProcessId 51 -CreatedFileTime 777) = @{ witnessed = $true; t = 123.0 } } }
    foreach ($i in 0..3) { $a = Update-ProbeState -State $state -Now (13000.0 + 2 * $i) -Children @((New-Child 51 888 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $found }
    Assert-Equal $a["9056"].witnessed $false "same pid, another creation time: the saved start is not used"
    $state = @{ witness = @{ (ConvertTo-CreatedKey -ProcessId 51 -CreatedFileTime 777) = @{ witnessed = $true; t = 123.0 } } }
    foreach ($i in 0..3) { $a = Update-ProbeState -State $state -Now (13000.0 + 2 * $i) -Children @((New-Child 51 777 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $found }
    Assert-Equal $a["9056"].witnessed $true "same pid and creation time: a start witnessed before a helper restart is kept"
    Assert-Equal $a["9056"].first_decoding_t 123.0 "and it is the saved moment"

    # --- 7b. the owner of every player comes from ONE query (found live 2026-11-19: MAIN has about 50 idle leftover players; one query each outran the watchdog and nothing was ever written)
    $script:parentCalls = 0
    $readParents = { $script:parentCalls++; $m = @{}; foreach ($i in 1..50) { $m[1000 + $i] = 214840 }; $m[2001] = 9056; return $m }
    $rows = @(1..50 | ForEach-Object { [PSCustomObject]@{ Id = 1000 + $_; Created = [long]$_ } }) + @([PSCustomObject]@{ Id = 2001; Created = [long]99 })
    $cache = @{}
    Resolve-PlayerOwners -OwnerCache $cache -Rows $rows -ReadParents $readParents -Now 100.0
    Assert-Equal $script:parentCalls 1 "fifty-one players cost ONE query, not fifty-one"
    Assert-Equal $cache[1007].engine 214840 "a leftover player's owner is its parent"
    Assert-Equal $cache[2001].engine 9056 "and the other engine's player belongs to that engine"
    Resolve-PlayerOwners -OwnerCache $cache -Rows $rows -ReadParents $readParents -Now 102.0
    Assert-Equal $script:parentCalls 1 "known players are not asked about again"
    $rows2 = $rows + @([PSCustomObject]@{ Id = 3001; Created = [long]7 })
    Resolve-PlayerOwners -OwnerCache $cache -Rows $rows2 -ReadParents { $script:parentCalls++; @{ 3001 = 214840 } } -Now 104.0
    Assert-Equal $script:parentCalls 2 "a new player costs one more query"
    Assert-Equal $cache[3001].engine 214840 "and is placed"
    Resolve-PlayerOwners -OwnerCache $cache -Rows $rows -ReadParents $readParents -Now 106.0
    Assert-Equal $cache.ContainsKey(3001) $false "a player that has gone is forgotten"
    $reused = @([PSCustomObject]@{ Id = 1007; Created = [long]12345 })
    Resolve-PlayerOwners -OwnerCache $cache -Rows $reused -ReadParents { $script:parentCalls++; @{ 1007 = 9056 } } -Now 108.0
    Assert-Equal $cache[1007].engine 9056 "a reused pid (another creation time) is asked about again and not given the old owner"
    $cache = @{}
    $script:parentCalls = 0
    $none = { $script:parentCalls++; return @{} }
    Resolve-PlayerOwners -OwnerCache $cache -Rows @([PSCustomObject]@{ Id = 5; Created = [long]1 }) -ReadParents $none -Now 200.0
    Assert-Null $cache[5].engine "a player the query did not return has no owner (no engine is invented)"
    Resolve-PlayerOwners -OwnerCache $cache -Rows @([PSCustomObject]@{ Id = 5; Created = [long]1 }) -ReadParents $none -Now 210.0
    Assert-Equal $script:parentCalls 1 "and is not asked about again for 30 s"
    Resolve-PlayerOwners -OwnerCache $cache -Rows @([PSCustomObject]@{ Id = 5; Created = [long]1 }) -ReadParents $none -Now 231.0
    Assert-Equal $script:parentCalls 2 "but is asked again after that"
    Resolve-PlayerOwners -OwnerCache @{} -Rows @([PSCustomObject]@{ Id = 6; Created = [long]1 }) -ReadParents { throw "wmi is down" } -Now 300.0
    Assert-Equal $true $true "a failing query does not throw out of the helper"

    # --- 7c. a clip's own length from its MP4 header (MAIN-USA plays clips that are in no schedule, so nothing else knows how long they are)
    function ConvertTo-Be([long]$Value, [int]$Bytes) { $b = New-Object byte[] $Bytes; for ($i = $Bytes - 1; $i -ge 0; $i--) { $b[$i] = [byte]($Value -band 0xFF); $Value = $Value -shr 8 }; return $b }
    function New-Box([string]$Type, [byte[]]$Payload, [switch]$Wide) {
        $head = if ($Wide) { (ConvertTo-Be 1 4) + [Text.Encoding]::ASCII.GetBytes($Type) + (ConvertTo-Be (16 + $Payload.Length) 8) } else { (ConvertTo-Be (8 + $Payload.Length) 4) + [Text.Encoding]::ASCII.GetBytes($Type) }
        return [byte[]]($head + $Payload)
    }
    function New-Mvhd([int]$Version, [long]$Timescale, [long]$Duration) {
        if ($Version -eq 0) { $p = (ConvertTo-Be 0 4) + (ConvertTo-Be 0 4) + (ConvertTo-Be 0 4) + (ConvertTo-Be $Timescale 4) + (ConvertTo-Be $Duration 4) }
        else { $p = (ConvertTo-Be 0x01000000 4) + (ConvertTo-Be 0 8) + (ConvertTo-Be 0 8) + (ConvertTo-Be $Timescale 4) + (ConvertTo-Be $Duration 8) }
        return New-Box "mvhd" ([byte[]]($p + (New-Object byte[] 80)))
    }
    function New-Mp4([string]$Path, [int]$Version, [long]$Timescale, [long]$Duration, [switch]$MoovLast, [switch]$WideMdat) {
        $ftyp = New-Box "ftyp" ([Text.Encoding]::ASCII.GetBytes("isom") + (ConvertTo-Be 512 4))
        $mdat = New-Box "mdat" (New-Object byte[] 5000) -Wide:$WideMdat
        $trak = New-Box "free" (New-Object byte[] 40)
        $moov = New-Box "moov" ([byte[]]((New-Mvhd $Version $Timescale $Duration) + $trak))
        $bytes = if ($MoovLast) { [byte[]]($ftyp + $mdat + $moov) } else { [byte[]]($ftyp + $moov + $mdat) }
        [IO.File]::WriteAllBytes($Path, $bytes)
    }
    $mp = Join-Path $work "mp4"; New-Item -ItemType Directory -Path $mp | Out-Null
    New-Mp4 (Join-Path $mp "v0.mp4") 0 1000 1937100
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "v0.mp4"))) 1937.1 "a version 0 header: 1937100 at timescale 1000 is 1937.1 s"
    New-Mp4 (Join-Path $mp "v1.mp4") 1 90000 324000000
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "v1.mp4"))) 3600 "a version 1 header: 64-bit duration at timescale 90000 is 3600 s"
    New-Mp4 (Join-Path $mp "last.mp4") 0 600 36000 -MoovLast
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "last.mp4"))) 60 "the header written AFTER the media (a camera file) is found by hopping over it"
    New-Mp4 (Join-Path $mp "wide.mp4") 0 1000 2500 -MoovLast -WideMdat
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "wide.mp4"))) 2.5 "a media box with a 64-bit size is hopped over too"
    [IO.File]::WriteAllBytes((Join-Path $mp "zeros.mp4"), (New-Object byte[] 4096))
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "zeros.mp4"))) -1 "a file that is not an MP4 gives no length"
    [IO.File]::WriteAllBytes((Join-Path $mp "empty.mp4"), (New-Object byte[] 0))
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "empty.mp4"))) -1 "an empty file gives no length"
    $whole = [IO.File]::ReadAllBytes((Join-Path $mp "v0.mp4"))
    [IO.File]::WriteAllBytes((Join-Path $mp "cut.mp4"), $whole[0..40])
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "cut.mp4"))) -1 "a file cut off inside its header gives no length"
    New-Mp4 (Join-Path $mp "scale0.mp4") 0 0 1000
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "scale0.mp4"))) -1 "a timescale of zero gives no length (and no division by zero)"
    New-Mp4 (Join-Path $mp "unknown.mp4") 0 1000 4294967295
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "unknown.mp4"))) -1 "an unknown duration (all ones) is not a 49-day clip"
    New-Mp4 (Join-Path $mp "zero.mp4") 0 1000 0
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "zero.mp4"))) -1 "a zero duration gives no length"
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "no-such-file.mp4"))) -1 "a missing file gives no length, no error"
    $held = [IO.File]::Open((Join-Path $mp "v0.mp4"), "Open", "ReadWrite", "ReadWrite")
    Assert-Equal ([ClarixProbe]::Mp4Seconds((Join-Path $mp "v0.mp4"))) 1937.1 "a file that a player holds open for playing can still be read"
    $held.Dispose()
    Assert-Equal ([ClarixProbe]::Mp4SecondsWithin((Join-Path $mp "v0.mp4"), 5000)) 1937.1 "the version with a timeout gives the same answer"
    # the length travels with the clip into the helper's answer, and is not invented when it could not be read
    $withLength = { param($ProcessId) @{ name = "R_Bijo.mp4"; all = @("R_Bijo.mp4"); fileSeconds = 1937.1; error = $null } }
    $state = @{}
    foreach ($i in 0..3) { $a = Update-ProbeState -State $state -Now (15000.0 + 2 * $i) -Children @((New-Child 61 1 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $withLength }
    Assert-Equal $a["9056"].duration_s 1937.1 "the clip's own length is reported beside its name"
    $state = @{}
    foreach ($i in 0..3) { $a = Update-ProbeState -State $state -Now (15000.0 + 2 * $i) -Children @((New-Child 62 1 9056 (1.0 + 0.4 * $i) (100.0 + 1900000.0 * $i))) -FindMedia $found }
    Assert-Null $a["9056"].duration_s "no length is reported when the file's header could not be read"

    # --- 8. the real open-file read, against real processes
    $mp4 = Join-Path $work "R_Vunu Sube'g & Gopi.mp4"; [IO.File]::WriteAllBytes($mp4, (New-Object byte[] 4096))
    $txt = Join-Path $work "notes.txt"; [IO.File]::WriteAllText($txt, "x")
    $env:WD_MP4 = $mp4; $env:WD_TXT = $txt
    $holder = Start-Process powershell -ArgumentList "-NoProfile", "-Command", "`$a=[IO.File]::Open(`$env:WD_MP4,'Open','Read','ReadWrite');`$b=[IO.File]::Open(`$env:WD_TXT,'Open','Read','ReadWrite');Start-Sleep 60" -PassThru -WindowStyle Hidden
    $empty = Start-Process powershell -ArgumentList "-NoProfile", "-Command", "Start-Sleep 60" -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 3
    $to = $false; $err = $null
    $r = @([ClarixProbe]::OpenMediaFiles([int]$holder.Id, [string[]]$MediaExtensions, 8000, [ref]$to, [ref]$err))
    Assert-Equal $r.Count 1 "a process holding one media file and one text file yields exactly the media file"
    Assert-Equal $r[0] $mp4 "and it is the full path, the apostrophe and the ampersand intact"
    Assert-Equal $to $false "no timeout"
    $r = @([ClarixProbe]::OpenMediaFiles([int]$empty.Id, [string[]]$MediaExtensions, 8000, [ref]$to, [ref]$err))
    Assert-Equal $r.Count 0 "a process holding no media file yields nothing"
    $r = @([ClarixProbe]::OpenMediaFiles(999999, [string[]]$MediaExtensions, 8000, [ref]$to, [ref]$err))
    Assert-Equal $r.Count 0 "a process that does not exist yields nothing"
    Assert-Equal ([bool]$err) $true "and says why"
    [ClarixProbe]::TestDelayMs = 600           # a read made slow on purpose: a real one can finish in under a millisecond on a quiet machine
    $r = @([ClarixProbe]::OpenMediaFiles([int]$holder.Id, [string[]]$MediaExtensions, 50, [ref]$to, [ref]$err))
    Assert-Equal $to $true "a read that does not finish in time says it timed out"
    Assert-Equal $r.Count 0 "and returns nothing rather than a half answer"
    Assert-Equal ($err -like "*did not finish*") $true "and says why"
    [ClarixProbe]::TestDelayMs = 0
    $cpu = 0.0; $read = 0.0; $created = [long]0
    Assert-Equal ([ClarixProbe]::Counters($PID, [ref]$cpu, [ref]$read, [ref]$created)) $true "counters can be read for a live process"
    Assert-Equal ($cpu -gt 0 -and $read -gt 0 -and $created -gt 0) $true "CPU seconds, bytes read and creation time are all positive"
    Assert-Equal ([ClarixProbe]::Counters(999999, [ref]$cpu, [ref]$read, [ref]$created)) $false "counters of a missing process are refused, not zero"
    Stop-Process -Id $holder.Id, $empty.Id -Force -ErrorAction SilentlyContinue

    # --- 9. the whole helper, end to end, against a stand-in player named MServer.exe that burns CPU while holding a media file
    $fakeDir = Join-Path $work "fake"; New-Item -ItemType Directory -Path $fakeDir | Out-Null
    $fakeExe = Join-Path $fakeDir "MServer.exe"
    Copy-Item -LiteralPath (Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe") -Destination $fakeExe
    $clip = Join-Path $fakeDir "R_Bab Ri Bab.mp4"; New-Mp4 $clip 0 1000 123400
    $env:WD_CLIP = $clip
    $fakeScript = Join-Path $fakeDir "fake_player.ps1"
    Set-Content -LiteralPath $fakeScript -Value '$f=[IO.File]::Open($env:WD_CLIP,"Open","Read","ReadWrite"); $end=(Get-Date).AddSeconds(40); while((Get-Date) -lt $end){ $x=0; 1..20000 | ForEach-Object { $x+=$_ } }'
    # the stand-in is started by THIS process, so this process plays the part of its engine (the owner of a player is its parent)
    $fake = Start-Process -FilePath $fakeExe -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $fakeScript -PassThru -WindowStyle Hidden
    # a MAIN-sized crowd: forty idle leftover players (a cheap program renamed MServer.exe) beside the one that decodes
    $idleExe = Join-Path $fakeDir "idle"; New-Item -ItemType Directory -Path $idleExe | Out-Null
    Copy-Item -LiteralPath (Join-Path $env:SystemRoot "System32\ping.exe") -Destination (Join-Path $idleExe "MServer.exe")
    $crowd = 1..40 | ForEach-Object { Start-Process -FilePath (Join-Path $idleExe "MServer.exe") -ArgumentList "-n", "90", "127.0.0.1" -PassThru -WindowStyle Hidden }
    $statePath = Join-Path $work "player_state.json"
    $started = Get-Date
    $run = Start-Process powershell -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $helper, "-StatePath", $statePath, "-Cycles", "7", "-IntervalSeconds", "1.5" -PassThru -WindowStyle Hidden -Wait
    Assert-Equal $run.ExitCode 0 "the helper ends cleanly after its cycles"
    Assert-Equal ((((Get-Date) - $started).TotalSeconds) -lt 45) $true "seven cycles beside forty-one players take well under the 90 s watchdog"
    Stop-Process -Id ($crowd | ForEach-Object { $_.Id }) -Force -ErrorAction SilentlyContinue
    Assert-Equal (Test-Path -LiteralPath $statePath) $true "it wrote its state file"
    Assert-Equal (Test-Path -LiteralPath ($statePath + ".tmp")) $false "and left no temporary file behind"
    $doc = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    Assert-Equal $doc.v 1 "state version 1"
    $eng = $doc.engines."$PID"
    Assert-Equal $eng.decoding $true "the stand-in player's engine is decoding"
    Assert-Equal $eng.media "R_Bab Ri Bab.mp4" "its clip is named from the file the stand-in holds open"
    Assert-Equal $eng.player_pid $fake.Id "with the stand-in's pid"
    Assert-Equal $eng.duration_s 123.4 "and its length, read from the header of the file the stand-in holds open"
    Assert-Equal $eng.witnessed $false "it was already running when the helper started, so no start is claimed"
    Stop-Process -Id $fake.Id -Force -ErrorAction SilentlyContinue
}
finally {
    Get-Process -Name MServer -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$work*" } | Stop-Process -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
if ($script:failures -gt 0) { Write-Host "$($script:failures) FAILED"; exit 1 }
Write-Host "ALL PASSED"
exit 0

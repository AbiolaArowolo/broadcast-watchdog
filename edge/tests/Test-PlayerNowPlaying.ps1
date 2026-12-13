# File:         Test-PlayerNowPlaying.ps1
# Purpose:      Tests the part of edge/main/insta_heartbeat_sender.ps1 that uses the player helper's file (Read-PlayerProbeState, Find-BlockItemIndex, Get-PlayerNowPlaying and how
#               Get-InstaNowPlaying ranks it): the clip the player decodes, its length and next item from the day's FileBlock schedule, a start only when it was witnessed. The rule that matters
#               most is pinned first: with the helper's file missing, empty, garbage, half-written, old, from the future or of another version, the answer is IDENTICAL to what the sender
#               said before the helper existed. This sender is the alarm path; a bad helper file must never change what it reports.
# Inputs:       none. Run: powershell -NoProfile -ExecutionPolicy Bypass -File edge\tests\Test-PlayerNowPlaying.ps1
# Outputs:      PASS/FAIL lines; exit code 0 when everything passed, 1 otherwise.
# Dependencies: the sender script, dot-sourced (its loop does not start when dot-sourced).
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stateDir = Join-Path ([IO.Path]::GetTempPath()) ("wd-test-" + [Guid]::NewGuid().ToString("N"))
. (Join-Path $repo "edge\main\insta_heartbeat_sender.ps1") -StateDir $stateDir
function Write-Log { param([string]$Message) }

$script:failures = 0
function Assert-Equal($actual, $expected, $label) {
    if ($actual -ne $expected) { Write-Host "FAIL: $label (got '$actual', expected '$expected')"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function Assert-Null($actual, $label) {
    if ($null -ne $actual) { Write-Host "FAIL: $label (got '$actual', expected null)"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function Assert-Same($a, $b, $label) {
    $ja = ($a | ConvertTo-Json -Depth 5 -Compress); $jb = ($b | ConvertTo-Json -Depth 5 -Compress)
    if ($ja -ne $jb) { Write-Host "FAIL: $label (got $ja, expected $jb)"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function New-LocalNow($text) { [datetime]::SpecifyKind([datetime]::ParseExact($text, "dd.MM.yyyy HH:mm:ss", [Globalization.CultureInfo]::InvariantCulture), [DateTimeKind]::Local).ToUniversalTime() }
function ConvertTo-Epoch([datetime]$Utc) { ($Utc.ToUniversalTime() - [datetime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)).TotalSeconds }
function New-PlaylistItem($no, $start, $name, $dur, $colour) {
    "<Item><Text>$no</Text><SubItem_0>$no</SubItem_0><SubItem_1>$start</SubItem_1><SubItem_2>$name</SubItem_2><SubItem_5>$dur</SubItem_5><SubItem_11>D:\media\$name</SubItem_11><BackgroundColor>$colour</BackgroundColor></Item>"
}
function New-FileBlockChannel($root, $dayDate, $items) {
    $dayTag = $dayDate.ToString("dddd,MMMM", [Globalization.CultureInfo]::InvariantCulture) + $dayDate.ToString("dd", [Globalization.CultureInfo]::InvariantCulture) + "," + $dayDate.ToString("yyyy", [Globalization.CultureInfo]::InvariantCulture)
    $fbDir = Join-Path $root "FileBlock"
    $folder = Join-Path $fbDir ("1200AM-" + $dayTag)
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $fbDir "settings.txt") -Value "ON"
    $xml = "<m_config path='MPlaylist'>"
    $sum = 0.0
    foreach ($it in $items) {
        $q = "'"
        if ($it.name.Contains("'")) { $q = '"' }
        $xml += "<file in='0.0' path=" + $q + "D:\media\" + $it.name + $q + " start_timecode='' img.default_duration='3600.0' output.10bit='false' duration='" + $it.dur.ToString([Globalization.CultureInfo]::InvariantCulture) + "' loop='false' ref_id='0x1'><info streams='2' duration='1.5' size='1'/><mitem_props><file/></mitem_props></file>"
        $sum += $it.dur
    }
    $xml += "</m_config>"
    [IO.File]::WriteAllText((Join-Path $folder "Schedule.xml"), $xml, [Text.Encoding]::Unicode)
    Set-Content -LiteralPath (Join-Path $folder "Schedule.txt") -Value ("Total duration: " + [TimeSpan]::FromSeconds([int][math]::Round($sum)).ToString("hh\:mm\:ss"))
    Set-Content -LiteralPath (Join-Path $folder "Scheduledatetime.xml") -Value ("<?xml version=`"1.0`" encoding=`"utf-8`"?><FileSchedule><Entry><StartTime>12:00 AM</StartTime><EndTime>11:59:24 PM</EndTime></Entry></FileSchedule>")
}

$now = New-LocalNow "15.10.2026 10:35:00"
$nowEpoch = ConvertTo-Epoch $now
$goodDoc = { param($engines, $t) (@{ v = 1; t = $t; interval_s = 2; engines = $engines; error = $null } | ConvertTo-Json -Depth 6 -Compress) }
$engineEntry = @{ decoding = $true; media = "Clip A.mp4"; player_pid = 4242; player_created = 134395170000000000; witnessed = $true; first_decoding_t = $nowEpoch - 100.0; last_decoding_t = $nowEpoch }
$statePath = Join-Path $stateDir "player_state.json"
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null

# --- 1. the helper's file: only a fresh, well-formed one is used
Assert-Null (Read-PlayerProbeState -Path (Join-Path $stateDir "no-such.json") -NowUtc $now) "no file: nothing"
Assert-Null (Read-PlayerProbeState -Path "" -NowUtc $now) "reading switched off with an empty path: nothing"
[IO.File]::WriteAllText($statePath, "", (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "an empty file: nothing"
[IO.File]::WriteAllText($statePath, "this is not json {", (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "garbage: nothing"
[IO.File]::WriteAllText($statePath, '{"v":1,"t":' + $nowEpoch + ',"engines":{"4242":{"media":"Clip', (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "a half-written file: nothing"
[IO.File]::WriteAllText($statePath, '{"v":2,"t":' + $nowEpoch + ',"engines":{}}', (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "another version: nothing"
[IO.File]::WriteAllText($statePath, '{"v":1,"engines":{}}', (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "no time stamp: nothing"
[IO.File]::WriteAllText($statePath, '{"v":1,"t":"soon","engines":{}}', (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "a time stamp that is not a number: nothing"
[IO.File]::WriteAllText($statePath, (& $goodDoc @{ "4242" = $engineEntry } ($nowEpoch - 16.0)), (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "16 s old is the helper being down: nothing"
[IO.File]::WriteAllText($statePath, (& $goodDoc @{ "4242" = $engineEntry } ($nowEpoch + 60.0)), (New-Object Text.UTF8Encoding $false))
Assert-Null (Read-PlayerProbeState -Path $statePath -NowUtc $now) "stamped a minute in the future (a wrong clock behind it): nothing"
[IO.File]::WriteAllText($statePath, (& $goodDoc @{ "4242" = $engineEntry } ($nowEpoch - 14.0)), (New-Object Text.UTF8Encoding $false))
$ok = Read-PlayerProbeState -Path $statePath -NowUtc $now
Assert-Equal $ok.engines["4242"].media "Clip A.mp4" "14 s old is still fresh: the clip is read"
Assert-Equal $ok.engines["4242"].player_pid 4242 "with its player pid"
[IO.File]::WriteAllText($statePath, (& $goodDoc @{ "4242" = $engineEntry } ($nowEpoch + 3.0)), (New-Object Text.UTF8Encoding $false))
Assert-Equal ($null -ne (Read-PlayerProbeState -Path $statePath -NowUtc $now)) $true "3 s ahead is within the clock tolerance"
$odd = @{ "1" = @{ decoding = $true; media = ("x" * 300); witnessed = $true; first_decoding_t = $nowEpoch - 5 }
          "2" = @{ decoding = $true; media = ("bad" + [char]7 + "name.mp4"); witnessed = $true; first_decoding_t = $nowEpoch - 5 }
          "3" = @{ decoding = $true; media = "Future.mp4"; witnessed = $true; first_decoding_t = $nowEpoch + 600 }
          "4" = @{ decoding = $true; media = "Old.mp4"; witnessed = $true; first_decoding_t = $nowEpoch - 4 * 86400 }
          "5" = @{ decoding = $true; media = "Unwitnessed.mp4"; witnessed = $false; first_decoding_t = $nowEpoch - 30 }
          "6" = @{ decoding = $true; media = 12345; witnessed = $false } }
[IO.File]::WriteAllText($statePath, (& $goodDoc $odd ($nowEpoch - 1.0)), (New-Object Text.UTF8Encoding $false))
$o = Read-PlayerProbeState -Path $statePath -NowUtc $now
Assert-Null $o.engines["1"].media "a clip name of 300 characters is refused"
Assert-Null $o.engines["2"].media "a clip name with a control character is refused"
Assert-Null $o.engines["3"].first_decoding_t "a start in the future is refused"
Assert-Null $o.engines["4"].first_decoding_t "a start four days old is refused"
Assert-Equal $o.engines["5"].media "Unwitnessed.mp4" "an unwitnessed clip still has its name"
Assert-Null $o.engines["5"].first_decoding_t "but no start"
Assert-Null $o.engines["6"].media "a clip name that is not text is refused"

# --- 2. where a clip is in the block
$items = @(
    [PSCustomObject]@{ name = "Station.mp4"; dur = 7.0 }, [PSCustomObject]@{ name = "Show A.mp4"; dur = 3600.0 }, [PSCustomObject]@{ name = "Station.mp4"; dur = 7.0 },
    [PSCustomObject]@{ name = "Show B.mp4"; dur = 1800.5 }, [PSCustomObject]@{ name = "Station.mp4"; dur = 7.0 }, [PSCustomObject]@{ name = "Show C.mp4"; dur = 900.0 }
)
Assert-Equal (Find-BlockItemIndex -Items $items -Name "Show B.mp4" -Previous $null) 3 "a clip that appears once is found"
Assert-Equal (Find-BlockItemIndex -Items $items -Name "show b.MP4" -Previous $null) 3 "case does not matter"
Assert-Null (Find-BlockItemIndex -Items $items -Name "Missing.mp4" -Previous $null) "a clip not in the block: nothing"
Assert-Null (Find-BlockItemIndex -Items $items -Name "Station.mp4" -Previous $null) "a repeated filler with no clip before it is NOT guessed"
Assert-Equal (Find-BlockItemIndex -Items $items -Name "Station.mp4" -Previous 1) 2 "a repeated filler after Show A is the one right after it"
Assert-Equal (Find-BlockItemIndex -Items $items -Name "Station.mp4" -Previous 3) 4 "and after Show B the next one"
Assert-Equal (Find-BlockItemIndex -Items $items -Name "Show A.mp4" -Previous 5) 1 "the order wraps round the end of the block"
Assert-Equal (Find-BlockItemIndex -Items $items -Name "Station.mp4" -Previous 5) 0 "after the last item the filler is the first item of the block again"

# --- 3. the answer built from the player's clip, with a real FileBlock schedule on disk
$day = [datetime]::ParseExact("15.10.2026", "dd.MM.yyyy", [Globalization.CultureInfo]::InvariantCulture)
$blockItems = @(
    @{ name = "Station.mp4"; dur = 7.0 }, @{ name = "Show A.mp4"; dur = 3600.0 }, @{ name = "Station.mp4"; dur = 7.0 },
    @{ name = "DJ'G DUWO KAHUK.mp4"; dur = 1800.5 }, @{ name = "Station.mp4"; dur = 7.0 }, @{ name = "Last.mp4"; dur = 900.0 }
)
$root = Join-Path $stateDir "Insta Playout"
New-Item -ItemType Directory -Path (Join-Path $root "Settings") -Force | Out-Null
New-FileBlockChannel $root $day $blockItems
$script:FileBlockCache = @{}
$script:PlayerClips = @{}
$startEpoch = $nowEpoch - 125.0
$entryA = @{ media = "DJ'G DUWO KAHUK.mp4"; player_pid = 900; player_created = 111; first_decoding_t = $startEpoch }
$ans = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry $entryA -XmlAnswer $null
Assert-Equal $ans.filename "DJ'G DUWO KAHUK.mp4" "the clip is the one the player holds"
Assert-Equal $ans.duration_s 1800.5 "its length comes from the day's schedule"
Assert-Equal $ans.next "Station.mp4" "the next item is the one after it in the block"
Assert-Equal ([datetime]$ans.started_utc).ToUniversalTime().ToString("o") ($now.AddSeconds(-125).ToString("o")) "the start is the witnessed moment, in UTC"
Assert-Equal $ans.estimated $false "and it is not marked an estimate"
Assert-Equal $ans.result "Player (open file)" "the result says where it came from"
$noStart = Get-PlayerNowPlaying -Feed "caribbean" -RootPath $root -NowUtc $now -Entry @{ media = "Show A.mp4"; player_pid = 901; player_created = 222; first_decoding_t = $null } -XmlAnswer $null
Assert-Equal $noStart.filename "Show A.mp4" "a clip with no witnessed start still has its name"
Assert-Equal $noStart.duration_s 3600 "and its length"
Assert-Equal ($noStart.PSObject.Properties.Name -contains "started_utc") $false "but NO start key at all (nothing is guessed)"
# a repeated filler: placed from the clip before it, else its own length alone
$script:PlayerClips = @{}
$null = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "Show A.mp4"; player_pid = 1; player_created = 1; first_decoding_t = $null } -XmlAnswer $null
$filler = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "Station.mp4"; player_pid = 2; player_created = 2; first_decoding_t = $nowEpoch - 3 } -XmlAnswer $null
Assert-Equal $filler.duration_s 7 "the 7-second ident after Show A has its length"
Assert-Equal $filler.next "DJ'G DUWO KAHUK.mp4" "and the item after THAT ident is the next one (placed by the clip before it)"
$script:PlayerClips = @{}
$lonely = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "Station.mp4"; player_pid = 3; player_created = 3; first_decoding_t = $nowEpoch - 3 } -XmlAnswer $null
Assert-Equal $lonely.duration_s 7 "an ident with no clip before it still has its length (all three are 7 s)"
Assert-Equal ($lonely.PSObject.Properties.Name -contains "next") $false "but no next item: it is not guessed"
# the playlist row and the player
$xmlRow = [PSCustomObject]@{ filename = "Show A.mp4"; result = "Started 09:00:00"; duration = "01:00:00"; duration_s = 3600; started_utc = "2026-10-15T14:00:00.0000000Z"; next = "Station.mp4" }
$same = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "show a.mp4"; player_pid = 5; player_created = 5; first_decoding_t = $nowEpoch - 10 } -XmlAnswer $xmlRow
Assert-Equal ([object]::ReferenceEquals($same, $xmlRow)) $true "when the playlist row names the same clip the row stands as it is (its own start and length)"
$script:PlayerClips = @{}
$differs = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry $entryA -XmlAnswer $xmlRow
Assert-Equal $differs.filename "DJ'G DUWO KAHUK.mp4" "when the playlist row names another clip the player wins (Insta is not rewriting the file)"
Assert-Null (Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry $null -XmlAnswer $xmlRow) "no helper entry: nothing, so the caller uses the old rules"
Assert-Null (Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = $null; player_pid = 1; player_created = 1; first_decoding_t = $null } -XmlAnswer $xmlRow) "a helper entry with no clip: nothing"
# FileBlock off or unreadable: the clip is still named, with no length or next item
$bare = Join-Path $stateDir "Insta Playout 2"
New-Item -ItemType Directory -Path (Join-Path $bare "Settings") -Force | Out-Null
$script:PlayerClips = @{}
$noBlock = Get-PlayerNowPlaying -Feed "caribbean" -RootPath $bare -NowUtc $now -Entry @{ media = "Any.mp4"; player_pid = 7; player_created = 7; first_decoding_t = $nowEpoch - 20 } -XmlAnswer $null
Assert-Equal $noBlock.filename "Any.mp4" "no schedule: the clip is still named"
Assert-Equal ($noBlock.PSObject.Properties.Name -contains "duration_s") $false "with no length claimed"
Assert-Equal ($noBlock.PSObject.Properties.Name -contains "next") $false "and no next item claimed"

# --- 3b. a clip in no schedule (MAIN-USA plays some) has the length of its own file, read by the helper from the MP4 header
$script:PlayerClips = @{}
$offSchedule = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "R_Mucowi'g Loro CAB 1.mp4"; player_pid = 11; player_created = 11; first_decoding_t = $nowEpoch - 90; duration_s = 1937.1 } -XmlAnswer $null
Assert-Equal $offSchedule.duration_s 1937.1 "a clip that is in no schedule takes the helper's file length"
Assert-Equal ($offSchedule.PSObject.Properties.Name -contains "next") $false "and still claims no next item"
$script:PlayerClips = @{}
$both = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "Show A.mp4"; player_pid = 12; player_created = 12; first_decoding_t = $null; duration_s = 111.0 } -XmlAnswer $null
Assert-Equal $both.duration_s 3600 "when the schedule knows the clip its length wins over the file's"
$script:PlayerClips = @{}
$neither = Get-PlayerNowPlaying -Feed "usa" -RootPath $root -NowUtc $now -Entry @{ media = "R_Wowifih.mp4"; player_pid = 13; player_created = 13; first_decoding_t = $null; duration_s = $null } -XmlAnswer $null
Assert-Equal ($neither.PSObject.Properties.Name -contains "duration_s") $false "no length anywhere: none is claimed"
$lengths = @{ "1" = @{ media = "A.mp4"; duration_s = 1937.1 }; "2" = @{ media = "B.mp4"; duration_s = 0 }; "3" = @{ media = "C.mp4"; duration_s = -5 }; "4" = @{ media = "D.mp4"; duration_s = 999999 }
              "5" = @{ media = "E.mp4"; duration_s = "abc" }; "6" = @{ media = "F.mp4" } }
[IO.File]::WriteAllText($statePath, (& $goodDoc $lengths ($nowEpoch - 1.0)), (New-Object Text.UTF8Encoding $false))
$l = Read-PlayerProbeState -Path $statePath -NowUtc $now
Assert-Equal $l.engines["1"].duration_s 1937.1 "a sensible file length is read"
Assert-Null $l.engines["2"].duration_s "a zero length is refused"
Assert-Null $l.engines["3"].duration_s "a negative length is refused"
Assert-Null $l.engines["4"].duration_s "a length of eleven days is refused"
Assert-Null $l.engines["5"].duration_s "a length that is not a number is refused"
Assert-Equal $l.engines["5"].media "E.mp4" "and costs only that field, not the clip's name"
Assert-Null $l.engines["6"].duration_s "no length given: none"

# --- 4. the rule that matters most: with the helper's file unusable, Get-InstaNowPlaying says EXACTLY what it said before the helper existed
$playlistPath = Join-Path $root "Settings\Mainplaylist.xml"
$live = "<Items>" + (New-PlaylistItem 38 "19:47:39" "VUJALOK.mp4" "00:18:18" "BurlyWood") + (New-PlaylistItem 39 "20:06:27" "DUWEW NIV WUT. 4.mp4" "00:26:42" "Olive") + (New-PlaylistItem 40 "20:33:09" "NEXT.mp4" "00:04:25" "SteelBlue") + "</Items>"
Set-Content -LiteralPath $playlistPath -Value $live -Encoding UTF8
$fixtureNow = New-LocalNow "15.10.2026 20:10:00"
$script:NowPlayingCache = @{}; $script:PlayerClips = @{}
$before = Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $fixtureNow
Assert-Equal $before.filename "DUWEW NIV WUT. 4.mp4" "baseline: the playlist's Olive row"
$script:NowPlayingCache = @{}
Assert-Same (Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $fixtureNow -PlayerEntry $null) $before "an explicit empty helper entry changes nothing"
$fixtureEpoch = ConvertTo-Epoch $fixtureNow
foreach ($case in @(
        @{ label = "missing";     write = $null },
        @{ label = "empty";       write = "" },
        @{ label = "garbage";     write = "garbage {{" },
        @{ label = "half written"; write = ('{"v":1,"t":' + $fixtureEpoch + ',"engines":{"4242":{"media":"Wr') },
        @{ label = "old";         write = (& $goodDoc @{ "4242" = $engineEntry } ($fixtureEpoch - 60)) },
        @{ label = "future";      write = (& $goodDoc @{ "4242" = $engineEntry } ($fixtureEpoch + 3600)) },
        @{ label = "other version"; write = ('{"v":9,"t":' + $fixtureEpoch + ',"engines":{"4242":{"media":"Clip A.mp4"}}}') })) {
    if ($null -eq $case.write) { Remove-Item -LiteralPath $statePath -ErrorAction SilentlyContinue } else { [IO.File]::WriteAllText($statePath, $case.write, (New-Object Text.UTF8Encoding $false)) }
    $state = Read-PlayerProbeState -Path $statePath -NowUtc $fixtureNow
    $entry = $null
    if ($null -ne $state) { $entry = $state.engines["4242"] }
    $script:NowPlayingCache = @{}
    Assert-Same (Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $fixtureNow -PlayerEntry $entry) $before "helper file $($case.label): the answer is identical to the one without a helper"
}
# the FileBlock estimate (no playlist row on air) is also unchanged when the helper has nothing to say
Remove-Item -LiteralPath $playlistPath -Force
$script:NowPlayingCache = @{}; $script:FileBlockCache = @{}
$estimateNow = New-LocalNow "15.10.2026 00:30:00"
$estimateBefore = Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $estimateNow
Assert-Equal $estimateBefore.estimated $true "baseline: with no playlist row the clock-count estimate is reported, marked as an estimate"
$script:NowPlayingCache = @{}
Assert-Same (Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $estimateNow -PlayerEntry $null) $estimateBefore "no helper entry: the estimate is unchanged"

# --- 5. with a good helper entry, the player outranks both the stale playlist row and the clock count
Set-Content -LiteralPath $playlistPath -Value $live -Encoding UTF8
$script:NowPlayingCache = @{}; $script:PlayerClips = @{}
$ranked = Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $fixtureNow -PlayerEntry @{ media = "Show A.mp4"; player_pid = 9; player_created = 9; first_decoding_t = $fixtureEpoch - 600 }
Assert-Equal $ranked.filename "Show A.mp4" "a playlist row that disagrees with the decoding player loses to the player"
Assert-Equal $ranked.estimated $false "and the answer is not an estimate"
Remove-Item -LiteralPath $playlistPath -Force
$script:NowPlayingCache = @{}; $script:PlayerClips = @{}
$noRow = Get-InstaNowPlaying -Feed "usa" -RootPath $root -NowUtc $estimateNow -PlayerEntry @{ media = "Last.mp4"; player_pid = 10; player_created = 10; first_decoding_t = $null }
Assert-Equal $noRow.filename "Last.mp4" "with no playlist row, the player's clip beats the clock count (which said something else)"
Assert-Equal ($noRow.filename -ne $estimateBefore.filename) $true "proving the two disagreed"

Remove-Item -LiteralPath $stateDir -Recurse -Force -ErrorAction SilentlyContinue
if ($script:failures -gt 0) { Write-Host "$($script:failures) FAILED"; exit 1 }
Write-Host "ALL PASSED"
exit 0

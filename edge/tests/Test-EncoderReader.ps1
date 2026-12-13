# File:         Test-EncoderReader.ps1
# Purpose:      Tests the encoder reader both senders carry (the unpublished design notes part 8): the Digest login reproduces the three REAL requests captured from the owner's encoders
#               byte for byte, the login challenge is read strictly, a stream key or password never survives the masking while the numbers the dashboard needs do, the report is built
#               only from readings that have FINISHED, the encoders are asked no more often than the poll time, and a missing login switches the whole thing off quietly.
# Inputs:       none. Run: powershell -NoProfile -ExecutionPolicy Bypass -File edge\tests\Test-EncoderReader.ps1  (the real HTTP and the never-blocks tests are in ops\test_encoder_reader.py)
# Outputs:      PASS/FAIL lines; "ALL PASSED" and exit code 0 when everything passed, 1 otherwise.
# Dependencies: both sender scripts, dot-sourced one after the other (their loops do not start when dot-sourced); ops\encoder_status_fixtures\status_site_c.xml (a masked real reply).
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

$script:failures = 0
function Assert-Equal($actual, $expected, $label) {
    if ($actual -ne $expected) { Write-Host "FAIL: $label (got '$actual', expected '$expected')"; $script:failures++ }
    else { Write-Host "PASS: $label" }
}
function Assert-True($condition, $label) { Assert-Equal ([bool]$condition) $true $label }

# The three real requests captured from the owner's own browser when he pressed Reboot (the unpublished design notes): login admin / admin, realm pbox, nonce "tick".
$captured = @(
    @{ uri = "/reboot?_=1794821735522"; nc = 0x5f; cnonce = "e62b899028700f5f"; response = "3d038927c19d409d0aa2cf007578f3e0" },
    @{ uri = "/reboot?_=1794821991186"; nc = 0x6c; cnonce = "11c8c39bfe3240a3"; response = "1710da08ac45f2093e118ae1292f4bd5" },
    @{ uri = "/reboot?_=1794822144175"; nc = 0x40; cnonce = "d810302f9eaf1fda"; response = "c0f67c9b14d957d2f876f482ce9a790c" }
)
$fixture = Get-Content -LiteralPath (Join-Path $repo "ops\encoder_status_fixtures\status_site_c.xml") -Raw -Encoding UTF8

foreach ($sender in @("edge\main\insta_heartbeat_sender.ps1", "edge\backup-server\admax_heartbeat_sender.ps1")) {
    Write-Host "--- $sender"
    . (Join-Path $repo $sender)
    $script:EncoderState = @{}
    $script:EncoderReaderOverride = $null

    # --- the Digest login is the encoder's own algorithm: it reproduces what the owner's browser sent
    $challenge = ConvertFrom-EncoderChallenge -Header 'Digest realm="pbox", nonce="tick", qop="auth"'
    Assert-True ($null -ne $challenge) "the real challenge is understood"
    Assert-Equal $challenge.realm "pbox" "its realm"
    Assert-Equal $challenge.qop "auth" "its quality of protection"
    foreach ($item in $captured) {
        $header = New-EncoderDigestHeader -User "admin" -Password "admin" -Challenge $challenge -Method "GET" -Uri $item.uri -Nc $item.nc -Cnonce $item.cnonce
        $expected = 'Digest username="admin", realm="pbox", nonce="tick", uri="' + $item.uri + '", response="' + $item.response + '", qop=auth, nc=' + ("{0:x8}" -f $item.nc) + ', cnonce="' + $item.cnonce + '"'
        Assert-Equal $header $expected "a real request is reproduced byte for byte ($($item.uri))"
    }
    $random = New-EncoderDigestHeader -User "admin" -Password "admin" -Challenge $challenge -Method "GET" -Uri "/x"
    Assert-True ($random -match 'cnonce="[0-9a-f]{16}"') "without a supplied value the client nonce is 16 random hex digits"
    Assert-True ($random -notmatch "admin`"[^,]*admin") "the password is never written into the header"

    # --- the challenge is read strictly
    Assert-True ($null -eq (ConvertFrom-EncoderChallenge -Header 'Basic realm="x"')) "another scheme is refused"
    Assert-True ($null -eq (ConvertFrom-EncoderChallenge -Header 'Digest realm="pbox", qop="auth"')) "no nonce is refused"
    Assert-True ($null -eq (ConvertFrom-EncoderChallenge -Header 'Digest realm="p", nonce="n", algorithm=SHA-256, qop="auth"')) "an algorithm other than MD5 is refused"
    Assert-True ($null -eq (ConvertFrom-EncoderChallenge -Header 'Digest realm="p", nonce="n", qop="auth-int"')) "a quality of protection it cannot answer is refused"
    Assert-True ($null -eq (ConvertFrom-EncoderChallenge -Header "")) "an empty header is refused"
    Assert-Equal (ConvertFrom-EncoderChallenge -Header 'Digest realm="p", nonce="n"').qop "" "no quality of protection means the old form of the answer"

    # --- masking: no key, no password, no query survives; the numbers and the hosts the card shows do
    $madeUp = "abcd1234efgh5678ijkl"          # a stand-in for a stream key, made up for this test
    $raw = $fixture.Replace("KEY-MASKED", $madeUp).Replace("</status>", "<html_password>hunter2</html_password><frp_token>tok123456</frp_token><srt_publish_url0>srt://203.0.113.9:9000?passphrase=sekrit99</srt_publish_url0></status>")
    $raw = $raw.Replace("<rtmp_publish_url_0>rtmp://us-east.castr.io/static/abcd1234efgh5678ijkl</rtmp_publish_url_0>", "<rtmp_publish_url_0>rtmp://us-east.castr.io/static/abcd1234efgh5678ijkl?password=pw99</rtmp_publish_url_0>")
    $masked = ConvertTo-EncoderMaskedXml -Xml $raw
    foreach ($secret in @("abcd1234efgh5678ijkl", "hunter2", "tok123456", "sekrit99", "pw99", "passphrase", "password=")) {
        Assert-True (-not $masked.Contains($secret)) "the masked text holds no '$secret'"
    }
    $parsed = $null
    try { $parsed = [xml]$masked } catch { }
    Assert-True ($null -ne $parsed) "the masked text is still valid XML"
    Assert-True ($masked.Contains("rtmp://us-east.castr.io/static/KEY-MASKED")) "a push keeps its service host and loses its key"
    Assert-True ($masked.Contains("srt://203.0.113.9:9000")) "an SRT caller keeps its host and port and loses its query"
    Assert-True ($masked.Contains("udp://@224.1.1.1:5004")) "a multicast group is kept"
    Assert-True ($masked.Contains("<stream_speeds>")) "the bitrates are kept"
    Assert-True ($masked.Contains("<cpuusage>")) "the CPU figure is kept"
    foreach ($gone in @("<hls_cache>", "<hls_mp4_cache>", "<trtc_status>", "<disk>", "<disk_list>", "<ts_url0>", "<flv_url0>", "<fmp4_url0>", "<user>", "<total_size>", "<left_pics>", "<packs>")) {
        Assert-True (-not $masked.Contains($gone)) "the part nobody reads ($gone) is left out"
    }
    Assert-True ($masked.Length -lt 12000) "what is sent is small ($($masked.Length) of $($raw.Length) characters)"
    Assert-Equal (ConvertTo-EncoderMaskedXml -Xml $masked) $masked "masking twice changes nothing"
    Assert-Equal (ConvertTo-EncoderMaskedXml -Xml "") "" "an empty reply stays empty"
    Assert-Equal (Hide-EncoderUrl -Url "rtmp://live.twitch.tv/onlykey") "rtmp://live.twitch.tv/KEY-MASKED" "a key that is the only path segment is hidden too"

    # --- the login file: none means the whole thing is off, quietly
    $temp = Join-Path ([IO.Path]::GetTempPath()) ("enclogin-" + [guid]::NewGuid().ToString("N") + ".txt")
    Assert-True ($null -eq (Read-EncoderLogin -Path $temp)) "no login file means no reader"
    Set-Content -LiteralPath $temp -Value "" -Encoding ASCII
    Assert-True ($null -eq (Read-EncoderLogin -Path $temp)) "an empty login file means no reader"
    Set-Content -LiteralPath $temp -Value "admin:pa:ss word" -Encoding ASCII
    $login = Read-EncoderLogin -Path $temp
    Assert-Equal $login.user "admin" "the user is everything before the first colon"
    Assert-Equal $login.password "pa:ss word" "the password is everything after it, colons and all"
    Set-Content -LiteralPath $temp -Value "nocolonhere" -Encoding ASCII
    Assert-True ($null -eq (Read-EncoderLogin -Path $temp)) "a line without a colon is refused"
    Remove-Item -LiteralPath $temp -Force

    # --- the report: only FINISHED readings, no more often than the poll time (the reading is faked in place of the network)
    $script:EncoderUnits = [ordered]@{ site_c = "10.0.0.1"; usa_roku = "10.0.0.2" }
    $script:EncoderCalls = @()
    $script:EncoderReaderOverride = { param($Ip) $script:EncoderCalls += $Ip; if ($Ip -eq "10.0.0.2") { @{ ok = $false; xml = ""; reason = "login refused" } } else { @{ ok = $true; xml = "<status><cpuusage>5</cpuusage></status>"; reason = "" } } }
    $loginObject = @{ user = "admin"; password = "x" }
    Assert-True ($null -eq (Get-EncoderStatusReport -Login $null -MonoSeconds 100.0)) "with no login there is no report at all"
    $report = Get-EncoderStatusReport -Login $loginObject -MonoSeconds 100.0 -PollSeconds 5
    Assert-Equal $report.version 1 "the report says which version it is"
    Assert-Equal $report.units.site_c.ok $true "a good reading is ok"
    Assert-True ($report.units.site_c.xml.Contains("<cpuusage>5</cpuusage>")) "and carries its text"
    Assert-Equal $report.units.usa_roku.ok $false "a refused login is not ok"
    Assert-Equal $report.units.usa_roku.reason "login refused" "and says why, in a few plain words"
    Assert-True (-not $report.units.usa_roku.ContainsKey("xml")) "and carries no text"
    Assert-Equal $report.units.site_c.n 1 "the first reading is number 1"
    Assert-Equal $script:EncoderCalls.Count 2 "each encoder was asked once"
    $report = Get-EncoderStatusReport -Login $loginObject -MonoSeconds 102.0 -PollSeconds 5
    Assert-Equal $script:EncoderCalls.Count 2 "two seconds later nobody is asked again"
    Assert-Equal $report.units.site_c.n 1 "so the number does not change"
    Assert-Equal $report.units.site_c.age_seconds 2.0 "and the age grows"
    $report = Get-EncoderStatusReport -Login $loginObject -MonoSeconds 105.5 -PollSeconds 5
    Assert-Equal $script:EncoderCalls.Count 4 "after the poll time they are asked again"
    Assert-Equal $report.units.site_c.n 2 "and it is reading number 2"
    Assert-True ($report.units.site_c.age_seconds -lt 1) "which is fresh"
    $script:EncoderReaderOverride = { param($Ip) throw "the reader fell over" }
    $report = Get-EncoderStatusReport -Login $loginObject -MonoSeconds 120.0 -PollSeconds 5
    Assert-Equal $report.units.site_c.ok $false "a reader that throws is a failed reading, never an exception"
    Assert-Equal $report.units.site_c.reason "reader fault" "with a plain reason"
    $json = $report | ConvertTo-Json -Depth 5 -Compress
    Assert-True ($json.Length -gt 10) "and the report turns into JSON"
    $script:EncoderReaderOverride = $null
    $script:EncoderState = @{}
}

if ($script:failures -gt 0) { Write-Host "$($script:failures) FAILED"; exit 1 }
Write-Host "ALL PASSED"
exit 0

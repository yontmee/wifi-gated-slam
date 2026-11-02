# Local Windows capture: D455 color + aligned depth + WiFi RSSI, ended manually with Q + Y.
# No place events. See README.md. Every run creates a new unique session directory.
#
#   powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -ListScenes
#   powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene office_glass_ring -Kind test
#   powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene office_glass_ring -Kind formal
#   ... -CsiPort COM7 -CsiAnchorNote "anchor on the cabinet in office 5xx"     (also record CSI, two-board setup)
#
# A scene is a JSON file in .\scenes\ (copy scenes\_template.json to add one): marker names, route
# instructions, twin markers, route image. Sessions are stored in <BaseDir>\<scene_id>\rgbd_...
#
# The stop console shows live status and raises an ALERT (red + beep) if a stream stalls.
# -MaxSeconds is only a safety timeout (a session that hits it is reported as FAIL).

[CmdletBinding()]
param(
    [ValidateSet("formal", "stress_test", "test")]
    [string]$Kind = "test",

    [ValidateRange(60, 7200)]
    [int]$MaxSeconds = 2400,

    # used only for the free-disk-space check
    [ValidateRange(30, 7200)]
    [int]$ExpectedSeconds = 900,

    [ValidateRange(1, 30)]
    [int]$WifiIntervalSeconds = 1,

    [ValidateSet(6, 15, 30)]
    [int]$CameraFps = 30,

    # record color only (no depth)
    [switch]$NoDepth,

    [string]$BaseDir = "G:\FYP_CAREMA",
    [string]$Python = "E:\miniconda3\python.exe",
    [string]$CameraSerial = "327622300512",
    # scene id = file name (without .json) in .\scenes\
    [string]$Scene = "office_glass_ring",

    # number of route markers for a NEW scene (no scenes\<Scene>.json yet): the scene file is created
    # automatically with markers M1..MN whose names are "to be annotated" after capture
    [ValidateRange(0, 9)]
    [int]$Markers = 0,

    # CSI (ESP32-C6 two-board setup, fyp_csi\README.md): COM port of the csi_rx receiver; empty = no CSI.
    # The csi_tx anchor must be powered and must not move during (and between) sessions of one scene.
    [string]$CsiPort = "",
    [string]$CsiAnchorMac = "e8:f6:0a:fc:bb:94",
    # where the anchor is (room, furniture, height, orientation); asked for if empty
    [string]$CsiAnchorNote = "",

    # list the available scenes and exit
    [switch]$ListScenes
)

$ErrorActionPreference = "Stop"
$ToolDir = $PSScriptRoot
$CameraScript = Join-Path $ToolDir "d455_rgbd_logger.py"
$WifiScript = Join-Path $ToolDir "wifi_logger.py"
$Console = Join-Path $ToolDir "stop_console.py"
$Summarizer = Join-Path $ToolDir "summarize_capture.py"
$CsiScript = Join-Path $ToolDir "csi_logger.py"
$Required = @($Python, $CameraScript, $WifiScript, $Console, $Summarizer)
if ($CsiPort) { $Required += $CsiScript }
foreach ($File in $Required) {
    if (!(Test-Path -LiteralPath $File -PathType Leaf)) { throw "Required file missing: $File" }
}

# ---------------------------------------------------------------- scene configuration
$SceneDir = Join-Path $ToolDir "scenes"
$AvailableScenes = @(Get-ChildItem -LiteralPath $SceneDir -Filter "*.json" -ErrorAction SilentlyContinue |
    Where-Object { $_.BaseName -notlike "_*" } | ForEach-Object { $_.BaseName })
if ($ListScenes) {
    Write-Host "Available scenes in ${SceneDir}:"
    foreach ($s in $AvailableScenes) {
        $j = Get-Content -LiteralPath (Join-Path $SceneDir "$s.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        Write-Host ("  {0,-24} {1}  ({2} markers)" -f $s, $j.display_name, @($j.markers).Count)
    }
    Write-Host "Add a scene: copy scenes\_template.json to scenes\<scene_id>.json and edit it."
    return
}
if ($Scene -notmatch '^[A-Za-z0-9_]+$') { throw "Scene id '$Scene' may only contain letters, digits and underscore." }
$SceneFile = Join-Path $SceneDir "$Scene.json"
if (!(Test-Path -LiteralPath $SceneFile -PathType Leaf)) {
    if ($Markers -lt 1) {
        throw ("Scene '{0}' not found. Available: {1}. For a NEW scene add -Markers N (1-9) and the scene file is created automatically; or copy scenes\_template.json." -f $Scene, ($AvailableScenes -join ", "))
    }
    # new scene: create a minimal scene file now; marker names are annotated after capture
    $Pending = -join [char[]](0x5F85, 0x6807, 0x6CE8)   # "to be annotated" in Chinese; script stays ASCII
    $NewMarkers = @(for ($i = 1; $i -le $Markers; $i++) { [ordered]@{ id = "M$i"; name = $Pending; hint = "" } })
    $NewScene = [ordered]@{
        scene_id = $Scene
        display_name = $Scene
        description = "Auto-created at capture time; marker names and features to be annotated from the images afterwards."
        names_pending = $true
        planned_loops = 4
        direction = "same direction every loop, no U-turns"
        start = "stand at the start facing the walking direction, keep still 3 s; no turning in the first 10 s"
        loop_rule = "press 1..$Markers at the same physical spots, in the same order, every loop"
        finish = "end where you started, facing the same way as at the start, keep still 3 s, then Q and Y"
        markers = $NewMarkers
        twins = @()
        twins_note = ""
        route_image = ""
        to_confirm_on_site = @()
        source = "auto-created by start_capture_rgbd.ps1 on $((Get-Date).ToString('yyyy-MM-dd HH:mm'))"
    }
    New-Item -ItemType Directory -Path $SceneDir -Force | Out-Null
    $json = $NewScene | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText($SceneFile, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "NEW SCENE '$Scene' created with markers M1-M$Markers (names to be annotated): $SceneFile" -ForegroundColor Yellow
} elseif ($Markers -ge 1) {
    Write-Host "Scene '$Scene' already exists; -Markers $Markers is ignored (the scene file defines the markers)." -ForegroundColor Yellow
}
$SceneCfg = Get-Content -LiteralPath $SceneFile -Raw -Encoding UTF8 | ConvertFrom-Json
if ($SceneCfg.scene_id -ne $Scene) { throw "scene_id in $SceneFile ('$($SceneCfg.scene_id)') must equal the file name '$Scene'." }
$MarkerList = @($SceneCfg.markers)
$Markers = $MarkerList.Count
if ($Markers -lt 1 -or $Markers -gt 9) { throw "Scene '$Scene' must define 1..9 markers (has $Markers)." }
for ($i = 0; $i -lt $Markers; $i++) {
    if ($MarkerList[$i].id -ne "M$($i + 1)") { throw "Scene '$Scene': markers must be listed in order M1..M$Markers (found '$($MarkerList[$i].id)' at position $($i + 1))." }
}
$PlannedLoops = [int]$SceneCfg.planned_loops

function Get-PowerState {
    Add-Type -AssemblyName System.Windows.Forms
    $p = [System.Windows.Forms.SystemInformation]::PowerStatus
    $src = if ($p.PowerLineStatus -eq "Offline") { "battery" } elseif ($p.PowerLineStatus -eq "Online") { "AC" } else { "unknown" }
    return ("{0} ({1:P0} charge)" -f $src, $p.BatteryLifePercent)
}

# ---------------------------------------------------------------- pre-flight checks
$Power = Get-PowerState
$Drive = Split-Path -Qualifier $BaseDir
$Disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$Drive'"
if ($null -eq $Disk) { throw "Cannot query free space of $Drive" }
$FreeGiB = [double]$Disk.FreeSpace / 1GB
# color PNG ~0.56 MB/frame, aligned 16-bit depth PNG ~0.35 MB/frame (estimate; check after the first test)
$PerFrameMB = if ($NoDepth) { 0.56 } else { 0.95 }
$MBps = $PerFrameMB * $CameraFps
$RequiredGiB = 5.0 + 1.5 * ($MBps * $ExpectedSeconds / 1024.0)
$MaxGiB = $MBps * $MaxSeconds / 1024.0
if ($FreeGiB -lt $RequiredGiB) {
    throw ("Insufficient space on {0}: {1:N1} GiB free, {2:N1} GiB needed for {3} s. Free space or use -ExpectedSeconds." -f $Drive, $FreeGiB, $RequiredGiB, $ExpectedSeconds)
}
if ($CsiPort) {
    $CsiPort = $CsiPort.ToUpper()
    if ([System.IO.Ports.SerialPort]::GetPortNames() -notcontains $CsiPort) {
        throw ("CSI receiver port {0} not found (present: {1}). Plug the csi_rx board into its USB port (not UART) and check Device Manager." -f $CsiPort, ([System.IO.Ports.SerialPort]::GetPortNames() -join ", "))
    }
    if ($CsiAnchorMac -notmatch '^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$') { throw "-CsiAnchorMac must look like e8:f6:0a:fc:bb:94" }
    $CsiAnchorMac = $CsiAnchorMac.ToLower()
    if (-not $CsiAnchorNote) {
        $CsiAnchorNote = Read-Host "Where is the CSI anchor (room, furniture, height, orientation)?"
        if (-not $CsiAnchorNote) { throw "Describe the anchor position (-CsiAnchorNote); it must stay identical across sessions." }
    }
}

$SessionId = "rgbd_" + (Get-Date -Format "yyyyMMdd_HHmmss_fff") + "_" + ([guid]::NewGuid().ToString("N").Substring(0, 8))
$RunRoot = Join-Path (Join-Path $BaseDir $Scene) $SessionId
$CameraDir = Join-Path $RunRoot "camera"
$WifiCsv = Join-Path $RunRoot "wifi_scans.csv"
$StopFile = Join-Path $RunRoot "STOP_REQUESTED"
$MetaPath = Join-Path $RunRoot "capture_metadata.json"
$RecMinutes = [Math]::Max(0.0, ($FreeGiB - 5.0) / $MBps * 1024.0 / 60.0)
$DepthText = if ($NoDepth) { "color only" } else { "color + depth aligned to color" }
$CsiText = if ($CsiPort) { " + CSI" } else { "" }

Write-Host "====================================================" -ForegroundColor Cyan
Write-Host "RGB-D CAPTURE ($Kind): D455 $DepthText + WiFi$CsiText" -ForegroundColor Cyan
Write-Host "===================================================="
Write-Host "Scene:       $Scene  -  $($SceneCfg.display_name)  ($Markers markers, $PlannedLoops loops planned)"
Write-Host "Session:     $SessionId"
Write-Host "Output:      $RunRoot"
Write-Host "Power:       $Power"
Write-Host ("D455:        640x480 @ {0} fps, lossless PNG (~{1:N0} MB/s)" -f $CameraFps, $MBps)
Write-Host ("Free space:  {0:N1} GiB  (about {1:N0} min of recording)" -f $FreeGiB, $RecMinutes)
Write-Host "WiFi:        back-to-back scans until stopped"
if ($CsiPort) {
    Write-Host "CSI:         receiver $CsiPort, anchor $CsiAnchorMac (must be powered, ~100 packets/s)"
    Write-Host "             anchor position: $CsiAnchorNote"
}
Write-Host ""
Write-Host "In the stop console:  1-$Markers = arrived at route marker M1-M$Markers (stand facing the walking direction, ~2 s)"
Write-Host "                      U = undo last marker  |  M = marker without ID  |  Q then Y = END THE SESSION"
Write-Host ""
Write-Host "ROUTE ($($SceneCfg.direction))" -ForegroundColor Yellow
Write-Host "  Start : $($SceneCfg.start)"
Write-Host "  Loop  : $($SceneCfg.loop_rule)"
Write-Host "  Finish: $($SceneCfg.finish)"
Write-Host "MARKERS (press the digit when you stand at the marker, facing the walking direction):" -ForegroundColor Yellow
for ($i = 0; $i -lt $Markers; $i++) { Write-Host ("  [{0}] {1}  {2}  -  {3}" -f ($i + 1), $MarkerList[$i].id, $MarkerList[$i].name, $MarkerList[$i].hint) }
if ($SceneCfg.route_image) { Write-Host "  Route image: $(Join-Path $SceneDir $SceneCfg.route_image)" }
Write-Host ""
if ($Kind -eq "formal" -and $Power -notlike "battery*") {
    Write-Warning "Formal capture must run on BATTERY, but power source is: $Power. Unplug the charger."
    $Power = Get-PowerState
    if ($Power -notlike "battery*") { throw "Still not on battery ($Power). No session created." }
}
if ($MaxGiB -gt $FreeGiB - 2) {
    Write-Warning ("Disk would fill before the {0} s safety timeout; the camera stops cleanly at 2 GiB free (reported as FAIL)." -f $MaxSeconds)
}
$Confirm = Read-Host "Type YES to start recording (anything else cancels)"
if ($Confirm -cne "YES") { Write-Host "Cancelled. No session created."; return }

New-Item -ItemType Directory -Path $RunRoot | Out-Null
# freeze the scene definition used for this session (copied, never edited afterwards)
Copy-Item -LiteralPath $SceneFile -Destination (Join-Path $RunRoot "scene.json")
if ($SceneCfg.route_image -and (Test-Path -LiteralPath (Join-Path $SceneDir $SceneCfg.route_image))) {
    Copy-Item -LiteralPath (Join-Path $SceneDir $SceneCfg.route_image) -Destination (Join-Path $RunRoot ("scene_route" + [IO.Path]::GetExtension($SceneCfg.route_image)))
}
$Os = Get-CimInstance Win32_OperatingSystem
$Meta = [ordered]@{
    session_id = $SessionId
    acquisition_kind = $Kind
    scene = $Scene
    scene_display_name = $SceneCfg.display_name
    scene_file_sha256 = (Get-FileHash -LiteralPath $SceneFile -Algorithm SHA256).Hash.ToLower()
    planned_loops = $PlannedLoops
    computer = $env:COMPUTERNAME
    os = "$($Os.Caption) $($Os.Version)"
    cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
    power_at_start = $Power
    camera = "D455 640x480 ${CameraFps}fps, $DepthText, lossless PNG"
    camera_fps = $CameraFps
    depth_recorded = (-not $NoDepth)
    camera_serial = $CameraSerial
    wifi_interval_seconds = $WifiIntervalSeconds
    safety_timeout_seconds = $MaxSeconds
    place_events = "route markers M1..M$Markers via digit keys in session_events.csv (operator observations, not GT)"
    route_markers = $Markers
    stop_design = "stop console Q+Y writes STOP_REQUESTED; camera and WiFi stop on it and flush"
    clock = "host UTC via Python time.time_ns(); host_monotonic_ns via perf_counter_ns (this PC only)"
    local_start_time = (Get-Date).ToString("o")
    csi_recorded = [bool]$CsiPort
}
if ($CsiPort) {
    $Meta.csi_port = $CsiPort
    $Meta.csi_anchor_mac = $CsiAnchorMac
    $Meta.csi_anchor_note = $CsiAnchorNote
    $Meta.csi_setup = "ESP32-C6 csi_tx anchor (ESP-NOW broadcast, HT20 MCS0, ch 11, 100/s) -> csi_rx receiver in link mode on this PC"
}
$Meta | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $MetaPath -Encoding UTF8

$CameraOut = Join-Path $RunRoot "camera_stdout.txt"; $CameraErr = Join-Path $RunRoot "camera_stderr.txt"
$WifiOut = Join-Path $RunRoot "wifi_stdout.txt"; $WifiErr = Join-Path $RunRoot "wifi_stderr.txt"
$CsiOut = Join-Path $RunRoot "csi_stdout.txt"; $CsiErr = Join-Path $RunRoot "csi_stderr.txt"
$CameraProc = $null; $WifiProc = $null; $CsiProc = $null; $ConsoleExit = $null; $StopMethod = $null

function Request-Stop([string]$Reason) {
    if (!(Test-Path -LiteralPath $StopFile)) {
        $ns = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() * 1000000
        ('{{"reason": "{0}", "host_utc_ns": {1}}}' -f $Reason, $ns) | Set-Content -LiteralPath $StopFile -Encoding ASCII
    }
}

try {
    Write-Host "`nStarting D455..."
    $CamArgs = @("-B", "`"$CameraScript`"", "--output-dir", "`"$CameraDir`"", "--serial", $CameraSerial,
                 "--fps", "$CameraFps", "--max-seconds", "$MaxSeconds", "--stop-file", "`"$StopFile`"")
    if ($NoDepth) { $CamArgs += "--no-depth" }
    $CameraProc = Start-Process -FilePath $Python -NoNewWindow -PassThru -ArgumentList $CamArgs `
        -RedirectStandardOutput $CameraOut -RedirectStandardError $CameraErr
    $null = $CameraProc.Handle
    Write-Host "Starting WiFi..."
    $WifiProc = Start-Process -FilePath $Python -NoNewWindow -PassThru `
        -ArgumentList @("-B", "`"$WifiScript`"", "--output", "`"$WifiCsv`"", "--session-id", $SessionId,
                        "--interval", "$WifiIntervalSeconds", "--max-seconds", "$MaxSeconds",
                        "--stop-file", "`"$StopFile`"") `
        -RedirectStandardOutput $WifiOut -RedirectStandardError $WifiErr
    $null = $WifiProc.Handle
    if ($CsiPort) {
        Write-Host "Starting CSI receiver on $CsiPort..."
        $CsiProc = Start-Process -FilePath $Python -NoNewWindow -PassThru `
            -ArgumentList @("-B", "`"$CsiScript`"", "--port", $CsiPort, "--output", "`"$(Join-Path $RunRoot 'csi.csv')`"",
                            "--anchor-mac", $CsiAnchorMac, "--max-seconds", "$MaxSeconds", "--stop-file", "`"$StopFile`"") `
            -RedirectStandardOutput $CsiOut -RedirectStandardError $CsiErr
        $null = $CsiProc.Handle
    }

    $FramesCsv = Join-Path $CameraDir "frames.csv"
    $ScanLog = Join-Path $RunRoot "wifi_scan_log.csv"
    $CsiStatus = Join-Path $RunRoot "csi_status.json"
    $ok = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if ($CameraProc.HasExited -or ($CsiProc -and $CsiProc.HasExited)) { break }
        $camRows = if (Test-Path $FramesCsv) { (Get-Content $FramesCsv -TotalCount 3).Count } else { 0 }
        $wifiRows = if (Test-Path $ScanLog) { (Get-Content $ScanLog -TotalCount 2).Count } else { 0 }
        $csiOk = $true
        if ($CsiPort) {
            $cs = $null
            try { $cs = Get-Content $CsiStatus -Raw -ErrorAction Stop | ConvertFrom-Json } catch {}
            $csiOk = ($null -ne $cs) -and ($cs.anchor_records -ge 10)
        }
        if ($camRows -ge 2 -and $wifiRows -ge 2 -and $csiOk) { $ok = $true; break }
    }
    if (-not $ok) {
        Request-Stop "startup_check_failed"
        Write-Host "CAMERA:"; Get-Content $CameraOut -ErrorAction SilentlyContinue; Get-Content $CameraErr -Tail 15 -ErrorAction SilentlyContinue
        Write-Host "WIFI:"; Get-Content $WifiOut -ErrorAction SilentlyContinue; Get-Content $WifiErr -Tail 15 -ErrorAction SilentlyContinue
        if ($CsiPort) {
            $cs = $null
            try { $cs = Get-Content $CsiStatus -Raw -ErrorAction Stop | ConvertFrom-Json } catch {}
            if ($null -eq $cs -or -not $cs.receiver_status_lines) {
                Write-Host "CSI: the RECEIVER on $CsiPort sent nothing. Unplug and replug the receiver board (USB port), close any other program using $CsiPort (idf.py monitor), then try again." -ForegroundColor Red
            } elseif (-not $cs.anchor_records) {
                Write-Host "CSI: the receiver works (it hears other Wi-Fi frames) but NOT the anchor $CsiAnchorMac. Check that the anchor has power (power banks may switch off at low current) and that you start within its range." -ForegroundColor Red
            } else {
                Write-Host "CSI: only $($cs.anchor_records) anchor packets in 20 s: anchor at the edge of its range? Start closer to the anchor." -ForegroundColor Red
            }
            Get-Content $CsiStatus -ErrorAction SilentlyContinue; Get-Content $CsiErr -Tail 15 -ErrorAction SilentlyContinue
        }
        throw "A stream did not start (no camera frames, WiFi scans or CSI anchor packets within 20 s). Session kept: $RunRoot"
    }
    Write-Host "ALL STREAMS RUNNING." -ForegroundColor Green
    $ConsoleArgs = @("-B", $Console, "--session-dir", $RunRoot, "--stop-file", $StopFile, "--camera-pid", $CameraProc.Id,
                     "--wifi-pid", $WifiProc.Id, "--markers", $Markers, "--scene-file", (Join-Path $RunRoot "scene.json"))
    if ($CsiProc) { $ConsoleArgs += @("--csi-pid", $CsiProc.Id) }
    & $Python @ConsoleArgs
    $ConsoleExit = $LASTEXITCODE
    if (Test-Path -LiteralPath $StopFile) {
        $StopMethod = "operator_Q"
    } else {
        Write-Warning "The stop console ended WITHOUT Q + Y (exit code $ConsoleExit). D455 and WiFi are STILL RECORDING."
        do { $ans = Read-Host "Type STOP to end the recording" } while ($ans -cne "STOP")
        Request-Stop "operator_console_after_console_exit"
        $StopMethod = "operator_console_after_console_exit"
    }
}
finally {
    if ($null -eq $StopMethod -and (Test-Path -LiteralPath $RunRoot)) {
        Request-Stop "launcher_interrupted"; $StopMethod = "launcher_interrupted"
    }
    if ($null -ne $CameraProc) { Write-Host "Waiting for D455 to write all queued images and close files..."; $CameraProc.WaitForExit() }
    if ($null -ne $WifiProc) { Write-Host "Waiting for WiFi to finish its last scan..."; $WifiProc.WaitForExit() }
    if ($null -ne $CsiProc) { Write-Host "Waiting for CSI logger to close..."; $CsiProc.WaitForExit() }
}
$CameraExit = $CameraProc.ExitCode
$WifiExit = $WifiProc.ExitCode
$CsiExit = if ($CsiProc) { $CsiProc.ExitCode } else { $null }
Write-Host "Process exit codes: camera=$CameraExit wifi=$WifiExit csi=$CsiExit console=$ConsoleExit"

$Loops = Read-Host "How many complete loops did you walk? (number)"
$Meta2 = Get-Content -LiteralPath $MetaPath -Raw | ConvertFrom-Json
$Meta2 | Add-Member -NotePropertyName local_end_time -NotePropertyValue (Get-Date).ToString("o")
$Meta2 | Add-Member -NotePropertyName power_at_end -NotePropertyValue (Get-PowerState)
$Meta2 | Add-Member -NotePropertyName stop_method -NotePropertyValue $StopMethod
$Meta2 | Add-Member -NotePropertyName loops_completed_reported -NotePropertyValue $Loops
$Meta2 | Add-Member -NotePropertyName exit_codes -NotePropertyValue ([ordered]@{ camera = $CameraExit; wifi = $WifiExit; csi = $CsiExit; stop_console = $ConsoleExit })
$Meta2 | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $MetaPath -Encoding UTF8

$SumArgs = @("-B", $Summarizer, "--session-dir", $RunRoot, "--camera-exit", "$CameraExit", "--wifi-exit", "$WifiExit")
if ($null -ne $ConsoleExit) { $SumArgs += @("--console-exit", "$ConsoleExit") }
if ($null -ne $CsiExit) { $SumArgs += @("--csi-exit", "$CsiExit") }
& $Python @SumArgs
Write-Host "`nSESSION DIRECTORY: $RunRoot"
Write-Host "Do not rename, edit or delete raw files."

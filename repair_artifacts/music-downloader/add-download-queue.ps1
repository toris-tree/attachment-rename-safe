param(
  [Parameter(Mandatory=$true)][string]$Artist,
  [Parameter(Mandatory=$true)][string]$Title,
  [string]$Year = "",
  [string]$Request = "",
  [int]$Priority = 50,
  [bool]$WantMp4 = $true,
  [bool]$WantMp3 = $true,
  [string]$Mp4Query = "",
  [string]$Mp3Query = ""
)

$Root = "Z:\music"
$Queue = "$Root\manifests\download_queue.csv"

New-Item -ItemType Directory -Force "$Root\manifests" | Out-Null

function Clean-Text($s) {
  $s = $s -replace '[\\/:*?"<>|]', ''
  $s = $s -replace '\s+', ' '
  return $s.Trim()
}

$Artist = Clean-Text $Artist
$Title = Clean-Text $Title
$Request = $Request.Trim()
$Mp4Query = $Mp4Query.Trim()
$Mp3Query = $Mp3Query.Trim()

if (-not $WantMp4 -and -not $WantMp3) {
  Write-Error "At least one of WantMp4 or WantMp3 must be true."
  exit 2
}

if (-not (Test-Path $Queue)) {
  "queue_id,created_at,request,artist,title,year,priority,want_mp4,want_mp3,mp4_query,mp3_query,mp4_status,mp3_status,mp4_path,mp3_path,error" |
    Set-Content -Path $Queue -Encoding UTF8
}

$rows = Import-Csv $Queue

$exists = $rows | Where-Object {
  $_.artist -eq $Artist -and $_.title -eq $Title
}

if ($exists) {
  Write-Host "SKIP existing: $Artist - $Title"
  exit 0
}

$QueueId = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$Created = Get-Date -Format "s"

if (-not $Mp4Query) {
  $Mp4Query = "$Artist $Title official music video"
}
if (-not $Mp3Query) {
  $Mp3Query = "$Artist $Title lyrics audio"
}

$row = [PSCustomObject]@{
  queue_id   = $QueueId
  created_at = $Created
  request    = $Request
  artist     = $Artist
  title      = $Title
  year       = $Year
  priority   = $Priority
  want_mp4   = $WantMp4.ToString().ToLowerInvariant()
  want_mp3   = $WantMp3.ToString().ToLowerInvariant()
  mp4_query  = $Mp4Query
  mp3_query  = $Mp3Query
  mp4_status = if ($WantMp4) { "pending" } else { "skipped" }
  mp3_status = if ($WantMp3) { "pending" } else { "skipped" }
  mp4_path   = ""
  mp3_path   = ""
  error      = ""
}

$row | Export-Csv -Path $Queue -NoTypeInformation -Append -Encoding UTF8

Write-Host "ADDED: $Artist - $Title"

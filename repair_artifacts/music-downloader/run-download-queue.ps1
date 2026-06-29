$Root = "Z:\music"
$Queue = "$Root\manifests\download_queue.csv"

$Mp4Dir = "$Root\source-downloads\korean-90s-2000s\mp4"
$Mp3Dir = "$Root\source-downloads\korean-90s-2000s\mp3"
$ArchiveMp4 = "$Root\logs\yt-dlp-mp4-archive.txt"
$ArchiveMp3 = "$Root\logs\yt-dlp-mp3-archive.txt"

New-Item -ItemType Directory -Force `
  $Mp4Dir, $Mp3Dir, "$Root\logs", "$Root\manifests" | Out-Null

function Clean-Name($s) {
  $s = $s -replace '[\\/:*?"<>|]', ''
  $s = $s -replace '\s+', ' '
  return $s.Trim()
}

function Resolve-YtdlpTarget($query) {
  $q = "$query".Trim()
  if ($q -match '^https?://') {
    return $q
  }
  return "ytsearch1:$q"
}

function Save-Queue($rows) {
  $rows | Export-Csv -Path $Queue -NoTypeInformation -Encoding UTF8
}

$rows = Import-Csv $Queue

foreach ($row in $rows) {
  $artist = Clean-Name $row.artist
  $title  = Clean-Name $row.title
  $base   = "$artist - $title"

  if ($row.want_mp4 -eq "true" -and $row.mp4_status -eq "pending") {
    $row.mp4_status = "running"
    Save-Queue $rows

    $out = Join-Path $Mp4Dir "$base.%(ext)s"

    try {
      yt-dlp (Resolve-YtdlpTarget $row.mp4_query) `
        --download-archive $ArchiveMp4 `
        --match-filter "!is_live & duration >= 120 & duration <= 600" `
        --reject-title "live|stage|concert|fancam|remix|reaction|cover|dance practice|performance" `
        -f "bv*+ba/b" `
        --merge-output-format mp4 `
        -o $out

      $final = Join-Path $Mp4Dir "$base.mp4"
      if (Test-Path $final) {
        $row.mp4_status = "done"
        $row.mp4_path = $final
      } else {
        $row.mp4_status = "skipped"
      }
    } catch {
      $row.mp4_status = "failed"
      $row.error = $_.Exception.Message
    }

    Save-Queue $rows
  }

  if ($row.want_mp3 -eq "true" -and $row.mp3_status -eq "pending") {
    $row.mp3_status = "running"
    Save-Queue $rows

    $out = Join-Path $Mp3Dir "$base.%(ext)s"

    try {
      yt-dlp (Resolve-YtdlpTarget $row.mp3_query) `
        --download-archive $ArchiveMp3 `
        --match-filter "!is_live & duration >= 180 & duration <= 330" `
        --reject-title "live|stage|concert|fancam|remix|reaction|cover|dance practice|performance|mv|music video" `
        -x --audio-format mp3 --audio-quality 0 `
        -o $out

      $final = Join-Path $Mp3Dir "$base.mp3"
      if (Test-Path $final) {
        $row.mp3_status = "done"
        $row.mp3_path = $final
      } else {
        $row.mp3_status = "skipped"
      }
    } catch {
      $row.mp3_status = "failed"
      $row.error = $_.Exception.Message
    }

    Save-Queue $rows
  }
}

# music_downloader_queue

Trigger: music download, YouTube music, kpop, mp3, mp4, MV, song download.

Do:
- Convert user request into exact Artist + Title rows.
- For broad requests, choose known/popular songs, but queue only exact rows.
- Add rows by calling:
  powershell.exe -ExecutionPolicy Bypass -File Z:\music\tools\add-download-queue.ps1 -Artist "<artist>" -Title "<title>" -Year "<year>" -Request "<user request>"

Do not:
- Run yt-dlp.
- Download directly.
- Use YouTube titles as filenames.
- Queue vague rows.

Fixed setup:
- Zephyrus owns downloads.
- Root: Z:\music
- Queue: Z:\music\manifests\download_queue.csv
- Executor downloads pending rows only.

Rules:
- MP4 query = artist title official music video
- MP3 query = artist title lyrics audio
- Reject live/stage/concert/fancam/remix/reaction/cover/dance practice/performance
- MP3 duration = 180-330 seconds
- Filename = Artist - Title

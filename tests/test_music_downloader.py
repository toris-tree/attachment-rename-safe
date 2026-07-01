import tempfile
import unittest
from unittest import mock
from pathlib import Path
import json

import sys

sys.path.insert(0, "/home/tori/.openclaw/workspace/tools")

import music_downloader as music  # noqa: E402
import tori_dm_router  # noqa: E402


class FakeMusicClient(music.ZephyMusicClient):
    def __init__(self):
        self.ssh_host = "zephyrus"
        self.run_calls = 0

    def metadata(self, url: str) -> dict:
        if "mix" in url:
            return {"title": "Top 100 Kpop Hits Nonstop Mix", "uploader": "Fan Mix", "duration": 7200}
        return {"title": "Artist - Linked Song", "uploader": "Artist"}

    def search(self, query: str, limit: int = 5) -> list[dict]:
        if "some title" in query.lower():
            return [
                {"title": "Some Artist - Some Title", "uploader": "Some Artist", "webpage_url": "https://youtu.be/abc"},
                {"title": "Other Artist - Some Title live", "uploader": "Other Artist", "webpage_url": "https://youtu.be/def"},
            ]
        items = [
            {
                "title": f"Kpop Artist {i} - Clean Song {i} (Official Audio)",
                "uploader": f"Kpop Artist {i} - Topic",
                "webpage_url": f"https://youtu.be/clean{i}",
                "duration": 200,
            }
            for i in range(1, 36)
        ]
        items.extend([
            {"title": "Kpop Top Hits 2026 Nonstop Mix", "uploader": "Fan Mixes", "webpage_url": "https://youtu.be/mix", "duration": 3600},
            {"title": "Kpop Artist X - Short Preview #Shorts", "uploader": "Fan Clips", "webpage_url": "https://youtu.be/short", "duration": 45},
            {"title": "Kpop Artist Y - Stage Song (Music Bank Live)", "uploader": "KBS WORLD TV", "webpage_url": "https://youtu.be/live", "duration": 220},
            {"title": "Kpop Artist Z - MV Song (Official MV)", "uploader": "Kpop Artist Z", "webpage_url": "https://youtu.be/mv", "duration": 230},
        ])
        return items[:limit]

    def playlist_entries(self, url: str, limit: int = 100) -> list[dict]:
        return [
            {"title": "Playlist Artist - Clean Playlist Song (Official Audio)", "uploader": "Playlist Artist - Topic", "webpage_url": "https://youtu.be/pl1", "duration": 205},
            {"title": "Playlist Top Hits Nonstop Mix", "uploader": "Mix Channel", "webpage_url": "https://youtu.be/plmix", "duration": 2400},
        ][:limit]

    def enqueue(self, c: music.MusicCandidate, *, priority: int = 50) -> dict:
        return {"returncode": 0, "stdout": f"ADDED: {c.artist} - {c.title}", "stderr": ""}

    def latest_rows(self, candidates: list[music.MusicCandidate], *, request: str = "") -> list[dict]:
        return [
            {
                "queue_id": f"fake-{i}",
                "created_at": "2026-06-30T16:00:00",
                "request": request,
                "artist": c.artist,
                "title": c.title,
                "want_mp4": str(c.want_mp4).lower(),
                "want_mp3": str(c.want_mp3).lower(),
                "mp4_status": "pending" if c.want_mp4 else "skipped",
                "mp3_status": "pending" if c.want_mp3 else "skipped",
                "mp4_path": "",
                "mp3_path": "",
                "error": "",
            }
            for i, c in enumerate(candidates, 1)
        ]

    def status(self) -> dict:
        return {
            "exists": True,
            "total": 229,
            "pending": 0,
            "failed": 0,
            "running": 0,
            "lock": False,
            "counts": {"done/done": 188, "done/skipped": 28, "skipped/done": 11, "skipped/skipped": 2},
        }

    def rows(self, mode: str, limit: int = 10) -> list[dict]:
        return [{"artist": "IU", "title": "Good Day", "mp4_status": "done", "mp3_status": "done", "error": ""}]

    def run_safe(self) -> dict:
        self.run_calls += 1
        return {"returncode": 0, "stdout": "OK", "stderr": ""}

    def rows_by_queue_ids(self, queue_ids: list[str]) -> list[dict]:
        return []

    def copy_remote_file(self, remote_path: str, dest: Path) -> dict:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"audio")
        return {"returncode": 0, "stderr": ""}

    def remote_file_size(self, remote_path: str) -> int:
        return 5


class MusicDownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old_pending = music.PENDING
        self.old_audit = music.AUDIT
        self.old_last_batch = music.LAST_BATCH
        self.old_active_run_target = music.ACTIVE_RUN_TARGET
        self.old_last_terminal_result = music.LAST_TERMINAL_RESULT
        self.old_last_failed_reply = music.LAST_FAILED_REPLY
        self.old_batch_dir = music.BATCH_DIR
        music.PENDING = self.base / "pending.json"
        music.AUDIT = self.base / "audit.jsonl"
        music.LAST_BATCH = self.base / "last_batch.json"
        music.ACTIVE_RUN_TARGET = self.base / "active_run_target.json"
        music.LAST_TERMINAL_RESULT = self.base / "last_terminal_result.json"
        music.LAST_FAILED_REPLY = self.base / "last_failed_reply.json"
        music.BATCH_DIR = self.base / "batches"
        self.client = FakeMusicClient()

    def tearDown(self):
        music.PENDING = self.old_pending
        music.AUDIT = self.old_audit
        music.LAST_BATCH = self.old_last_batch
        music.ACTIVE_RUN_TARGET = self.old_active_run_target
        music.LAST_TERMINAL_RESULT = self.old_last_terminal_result
        music.LAST_FAILED_REPLY = self.old_last_failed_reply
        music.BATCH_DIR = self.old_batch_dir
        self.tmp.cleanup()

    def test_known_artist_enqueue(self):
        result = music.handle_text("get IU good day", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "queued")
        self.assertIn("IU - good day", result["answer_text"])
        row = json.loads(music.AUDIT.read_text(encoding="utf-8").splitlines()[-1])
        self.assertNotIn("request", row["details"])
        self.assertTrue(result["queue_ids"])
        batch = music.load_active_batch()
        self.assertEqual(batch["state"], "queued")

    def test_known_title_variant_uses_custom_query(self):
        result = music.handle_text("download cannon d piano version", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "queued_dry_run")
        self.assertEqual(result["candidate"]["artist"], "Pachelbel")
        self.assertIn("piano", result["candidate"]["mp3_query"].lower())

    def test_title_only_creates_pending_choices(self):
        result = music.handle_text("music add some title", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "clarification_needed")
        self.assertTrue(music.PENDING.exists())
        self.assertIn("music pick", result["answer_text"])

    def test_dry_run_ambiguous_does_not_write_pending(self):
        result = music.handle_text("music add some title", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "clarification_needed")
        self.assertFalse(music.PENDING.exists())

    def test_pick_enqueues_candidate_and_clears_pending(self):
        music.handle_text("music add some title", signal=True, client=self.client)
        result = music.handle_text("music pick 1", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "queued")
        self.assertFalse(music.PENDING.exists())

    def test_skip_existing_selection_sets_active_run_target(self):
        class ExistingClient(FakeMusicClient):
            def enqueue(self, c: music.MusicCandidate, *, priority: int = 50) -> dict:
                return {"returncode": 0, "stdout": f"SKIP existing: {c.artist} - {c.title}", "stderr": ""}

            def latest_rows(self, candidates, *, request=""):
                return [{
                    "queue_id": "illit-1",
                    "created_at": "2026-06-30T16:54:00",
                    "request": "older request",
                    "artist": candidates[0].artist,
                    "title": "ILLIT (???) `It's Me' Official MV",
                    "want_mp4": "false",
                    "want_mp3": "true",
                    "mp4_status": "skipped",
                    "mp3_status": "pending",
                    "mp4_path": "",
                    "mp3_path": "",
                    "mp3_query": candidates[0].mp3_query,
                    "error": "",
                }] if request == "" else []

        candidate = music.MusicCandidate(
            artist="ILLIT",
            title="Its Me",
            request="download illit it's me",
            mp3_query="ILLIT Its Me",
        )
        result = music.enqueue_candidate(candidate, text="music pick 1", client=ExistingClient())
        self.assertEqual(result["route_result"], "already_in_queue")
        self.assertEqual(result["queue_ids"], ["illit-1"])
        batch = music.load_active_batch()
        self.assertEqual(batch["queue_ids"], ["illit-1"])
        self.assertIn("Not downloaded/exported yet", result["answer_text"])

    def test_bare_number_selects_pending_choice(self):
        music.handle_text("music add some title", signal=True, client=self.client)
        result = music.handle_text("1", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "queued_dry_run")
        self.assertIn("Would queue", result["answer_text"])
        self.assertIn("Not downloaded/exported yet", result["answer_text"])
        self.assertFalse(music.PENDING.exists())

    def test_status_summary(self):
        result = music.handle_text("music status", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "deterministic_answered")
        self.assertIn("229 rows", result["answer_text"])

    def test_run_ssh_pwsh_uses_tolerant_decoding(self):
        completed = music.subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr="")
        with mock.patch.object(music.subprocess, "run", return_value=completed) as run:
            result = music.run_ssh_pwsh("Write-Output ok", ssh_host="zephyrus")
        self.assertEqual(result.stdout, "ok")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["errors"], "replace")

    def test_broad_kpop_hits_request_returns_clarification(self):
        result = music.handle_text(
            "can you download this week's top kpop hits?",
            signal=True,
            client=self.client,
        )
        self.assertEqual(result["status"], "clarification_needed")
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertNotEqual(result["route_result"], "not_music")
        self.assertEqual(result["preview"]["default_limit"], 30)
        self.assertGreaterEqual(result["accepted_count"], 30)
        self.assertIn("reply `10`, `30`, `all`, `confirm`", result["answer_text"].lower())

    def test_top_10_preview_default_limit(self):
        result = music.handle_text("download top 10 kpop hits", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["preview"]["default_limit"], 10)

    def test_reply_10_30_all_selects_preview_size(self):
        music.handle_text("download top kpop hits", signal=True, client=self.client)
        ten = music.handle_text("10", signal=True, client=self.client, dry_run=True)
        self.assertEqual(ten["route_result"], "queued_dry_run")
        self.assertEqual(ten["queued_count"], 10)

        music.handle_text("download top kpop hits", signal=True, client=self.client)
        thirty = music.handle_text("30", signal=True, client=self.client, dry_run=True)
        self.assertEqual(thirty["queued_count"], 30)

        music.handle_text("download top kpop hits", signal=True, client=self.client)
        all_result = music.handle_text("all", signal=True, client=self.client, dry_run=True)
        self.assertEqual(all_result["queued_count"], 35)
        self.assertIn("not downloaded/exported yet", all_result["answer_text"].lower())
        self.assertNotIn("exported", all_result["route_result"])

    def test_clean_audio_beats_mv_even_when_mv_allowed(self):
        items = [
            {"title": "Kpop Same Artist - Same Song (Official MV)", "uploader": "Kpop Same Artist", "webpage_url": "https://youtu.be/mv1", "duration": 210},
            {"title": "Kpop Same Artist - Same Song (Official Audio)", "uploader": "Kpop Same Artist - Topic", "webpage_url": "https://youtu.be/audio1", "duration": 210},
        ]
        preview = music.build_preview_from_items("download top kpop hits MV ok", items, source="broad_search", default_limit=30)
        accepted = [music.MusicCandidate(**c) for c in preview["accepted"]]
        self.assertEqual(accepted[0].source_class, "topic_track")
        self.assertTrue(any(s["source_class"] == "official_mv" for s in preview["skipped"]))

    def test_bad_sources_rejected_by_default(self):
        items = [
            {"title": "Kpop Top Hits Nonstop Mix", "uploader": "Fan Mixes", "webpage_url": "https://youtu.be/mix", "duration": 3600},
            {"title": "Kpop Artist - Song Preview #Shorts", "uploader": "Clips", "webpage_url": "https://youtu.be/short", "duration": 40},
            {"title": "Kpop Artist - Song (Music Bank Live)", "uploader": "KBS WORLD TV", "webpage_url": "https://youtu.be/live", "duration": 220},
        ]
        preview = music.build_preview_from_items("download top kpop hits", items, source="broad_search", default_limit=30)
        self.assertEqual(len(preview["accepted"]), 0)
        classes = {s["source_class"] for s in preview["skipped"]}
        self.assertIn("compilation_or_mix", classes)
        self.assertIn("short_or_clip", classes)
        self.assertIn("broadcast_live", classes)

    def test_playlist_request_inspects_entries(self):
        result = music.handle_text("download playlist https://youtube.com/playlist?list=abc", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["accepted_count"], 1)
        self.assertEqual(result["skipped_count"], 1)

    def test_direct_long_compilation_link_rejected(self):
        result = music.handle_text("download https://youtube.com/watch?v=mix", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "source_rejected")
        self.assertIn("won't queue", result["answer_text"])

    def test_dropoff_export_path_generation_and_copy_verification(self):
        candidate = music.MusicCandidate(
            artist="IU",
            title="Good Day",
            request="download IU Good Day",
            mp3_query="https://youtu.be/iu",
        )
        music.save_last_batch([candidate], text="download IU Good Day", slug="iu-good-day", queue_rows=[{"queue_id": "fake-1", "artist": "IU", "title": "Good Day"}])

        class ExportClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "IU",
                    "title": "Good Day",
                    "mp3_status": "done",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\IU - Good Day.mp3",
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

        old_load_config = music.load_config
        export_root = self.base / "dropoff-music"

        try:
            music.load_config = lambda: {**old_load_config(), "dropoff_music_dir": str(export_root)}
            result = music.export_completed_batch(ExportClient())
        finally:
            music.load_config = old_load_config

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["exported"][0]["path"].endswith("IU - Good Day.mp3"))
        self.assertTrue(Path(result["exported"][0]["path"]).exists())
        batch = music.load_historical_last_batch()
        states = [t["state"] for t in batch["transitions"]]
        self.assertIn("file_found", states)
        self.assertIn("export_copied", states)
        self.assertIn("export_verified", states)

    def test_already_exported_same_size_is_not_reported_as_new(self):
        candidate = music.MusicCandidate(
            artist="ILLIT",
            title="Its Me",
            request="download illit it's me",
            mp3_query="https://youtu.be/illit",
        )
        music.save_last_batch([candidate], text="download illit it's me", slug="illit-its-me", queue_rows=[{"queue_id": "illit-1", "artist": "ILLIT", "title": "Its Me"}])

        class ExportClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "ILLIT",
                    "title": "Its Me",
                    "mp3_status": "done",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT - Its Me.mp3",
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

        old_load_config = music.load_config
        export_root = self.base / "dropoff-music"
        existing = export_root / "illit-its-me" / "ILLIT - Its Me.mp3"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(b"audio")

        try:
            music.load_config = lambda: {**old_load_config(), "dropoff_music_dir": str(export_root)}
            result = music.export_completed_batch(ExportClient())
        finally:
            music.load_config = old_load_config

        self.assertEqual(result["status"], "already_exported")
        self.assertEqual(result["exported"], [])
        self.assertEqual(result["already_exported"][0]["queue_id"], "illit-1")
        self.assertEqual(result["already_exported"][0]["bytes"], 5)
        self.assertEqual(result["already_exported"][0]["export_status"], "already_exported")

    def test_export_rejects_zero_byte_files(self):
        candidate = music.MusicCandidate(
            artist="IU",
            title="Good Day",
            request="download IU Good Day",
            mp3_query="https://youtu.be/iu",
        )
        music.save_last_batch([candidate], text="download IU Good Day", slug="iu-good-day", queue_rows=[{"queue_id": "fake-1", "artist": "IU", "title": "Good Day"}])

        class ExportClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "IU",
                    "title": "Good Day",
                    "mp3_status": "done",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\IU - Good Day.mp3",
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

        old_load_config = music.load_config
        export_root = self.base / "dropoff-music"

        def zero_copy(self, remote_path, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"")
            return {"returncode": 0, "stderr": ""}

        try:
            ExportClient.copy_remote_file = zero_copy
            music.load_config = lambda: {**old_load_config(), "dropoff_music_dir": str(export_root)}
            result = music.export_completed_batch(ExportClient())
        finally:
            music.load_config = old_load_config

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exported"], [])
        self.assertIn("reason", result["failed"][0])

    def test_music_run_no_completed_rows_does_not_claim_export(self):
        candidate = music.MusicCandidate(
            artist="IU",
            title="Good Day",
            request="download IU Good Day",
            mp3_query="https://youtu.be/iu",
        )
        music.save_last_batch([candidate], text="download IU Good Day", slug="iu-good-day", queue_rows=[{"queue_id": "fake-1", "artist": "IU", "title": "Good Day"}])

        class PendingClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "IU",
                    "title": "Good Day",
                    "mp3_status": "pending",
                    "mp3_path": "",
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

        result = music.handle_text("music run", signal=True, client=PendingClient())
        self.assertEqual(result["route_result"], "no_completed_files")
        self.assertIn("no completed rows", result["answer_text"].lower())
        self.assertIn("queue_id=fake-1", result["answer_text"])
        self.assertNotIn("exported 1", result["answer_text"].lower())
        last = json.loads(music.LAST_TERMINAL_RESULT.read_text(encoding="utf-8"))
        self.assertEqual(last["terminal_status"], "no_completed_files")
        batch = music.load_active_batch()
        states = [t["state"] for t in batch["transitions"]]
        self.assertIn("runner_started", states)
        self.assertIn("runner_done", states)

    def test_music_run_unicode_decode_error_persists_terminal_result(self):
        candidate = music.MusicCandidate(
            artist="HYBE LABELS and ILLIT",
            title="ILLIT () 'It's Me' Official MV (Performance ver.)",
            request="download illit performance",
            mp3_query="https://youtu.be/illit-performance",
        )
        music.save_last_batch([candidate], text="download illit performance", slug="illit-performance", queue_rows=[{"queue_id": "illit-2", "artist": candidate.artist, "title": candidate.title}])

        class DecodeErrorClient(FakeMusicClient):
            def run_safe(self):
                raise UnicodeDecodeError("utf-8", b"\xed\xa0\x80", 0, 1, "invalid continuation byte")

        result = music.handle_text("music run", signal=True, client=DecodeErrorClient())
        self.assertEqual(result["route_result"], "runner_decode_warning")
        self.assertIn("did not rerun", result["answer_text"])
        last = json.loads(music.LAST_TERMINAL_RESULT.read_text(encoding="utf-8"))
        self.assertEqual(last["terminal_status"], "runner_decode_warning")
        batch = music.load_active_batch()
        states = [t["state"] for t in batch["transitions"]]
        self.assertIn("runner_decode_warning", states)
        self.assertIn("runner_failed", states)

    def test_music_last_returns_terminal_result(self):
        terminal = music.response("answered", "no_completed_files", "Music safe runner completed, but nothing was exported yet.", terminal_status="no_completed_files")
        music.persist_terminal_result(terminal, text="music run", terminal_status="no_completed_files")
        result = music.handle_text("music last", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "deterministic_answered")
        self.assertIn("Last music result", result["answer_text"])
        self.assertIn("no_completed_files", result["answer_text"])

    def test_music_run_refuses_stale_exported_last_batch_without_active_target(self):
        old_batch = {
            "batch_id": "old-huntrix",
            "created_at": "2026-06-30T16:00:00Z",
            "updated_at": "2026-06-30T16:01:00Z",
            "state": "exported",
            "queue_ids": ["huntrix-1"],
            "export": {
                "status": "ok",
                "export_dir": "/mnt/dropoff/music/kpop-hits-2026-06-30",
                "exported": [{
                    "filename": "Huntrix - Takedown KPop Demon Hunters.mp3",
                    "path": "/mnt/dropoff/music/kpop-hits-2026-06-30/Huntrix - Takedown KPop Demon Hunters.mp3",
                    "bytes": 123,
                    "queue_id": "huntrix-1",
                    "export_status": "new",
                }],
                "failed": [],
            },
        }
        music.BATCH_DIR.mkdir(parents=True, exist_ok=True)
        music.write_json(music.batch_path("old-huntrix"), old_batch)
        music.write_json(music.LAST_BATCH, {"active_batch_id": "old-huntrix", **old_batch})

        result = music.handle_text("music run", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "old_batch_already_exported")
        self.assertEqual(self.client.run_calls, 0)
        self.assertIn("historical last batch is already exported", result["answer_text"])
        self.assertNotIn("Exported 1 file", result["answer_text"])

    def test_router_music_dry_run(self):
        event = tori_dm_router.sample_event("personal", "add BigBang Lies")
        event["music_dry_run"] = True
        result = tori_dm_router.apply_route(event, tori_dm_router.args_for_event(event))
        self.assertEqual(result["route_attempted"], "music_downloader")
        self.assertEqual(result["route_result"], "queued_dry_run")
        self.assertIn("not downloaded/exported yet", result["answer_text"].lower())

    def test_router_broad_kpop_hits_reaches_music_route(self):
        event = tori_dm_router.sample_event("personal", "can you download this week's top kpop hits?")
        event["music_dry_run"] = True
        result = tori_dm_router.apply_route(event, tori_dm_router.args_for_event(event))
        self.assertEqual(result["event_class"], "music_downloader")
        self.assertEqual(result["route_attempted"], "music_downloader")
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertNotEqual(result["route_attempted"], "lane_guard")
        self.assertIn("clean-audio", result["answer_text"].lower())


if __name__ == "__main__":
    unittest.main()

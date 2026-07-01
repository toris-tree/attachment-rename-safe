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
                {"title": "Some Artist - Some Title", "uploader": "Some Artist - Topic", "webpage_url": "https://youtu.be/abc", "duration": 200},
                {"title": "Other Artist - Some Title live", "uploader": "Other Artist", "webpage_url": "https://youtu.be/def", "duration": 210},
            ]
        if "illit" in query.lower() and "official audio" not in query.lower() and "topic" not in query.lower() and "lyrics audio" not in query.lower():
            return [
                {"title": "ILLIT (아일릿) ‘It’s Me’ Official MV", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/mv", "duration": 147},
                {"title": "ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/performance", "duration": 143},
                {"title": "ILLIT (아일릿) 'It's Me' Dance Practice", "uploader": "ILLIT", "webpage_url": "https://youtu.be/dance", "duration": 144},
                {"title": "ILLIT(\uc544\uc77c\ub9bf) 'It’s Me' STUDIO CHOOM ORIGINAL", "uploader": "STUDIO CHOOM", "webpage_url": "https://youtu.be/choom", "duration": 144},
            ][:limit]
        if "illit" in query.lower():
            return [
                {"title": "ILLIT 'It's Me' Official Audio", "uploader": "ILLIT", "webpage_url": "https://youtu.be/audio", "duration": 139},
                {"title": "ILLIT (아일릿) ‘It’s Me’ Official MV", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/mv", "duration": 147},
            ][:limit]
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

    def retry_queue_id(self, queue_id: str) -> dict:
        return {"ok": False, "reason": "row_not_found", "row": None}

    def diagnose_download_query(self, kind: str, query: str, **kwargs) -> dict:
        return {"returncode": 0, "reason": "yt-dlp produced no diagnostic output", "output": ""}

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
        self.assertIn("live", result["answer_text"].lower())

    def test_live_word_alone_is_not_title_blocked(self):
        item = {"title": "Some Artist - Some Title live", "uploader": "Some Artist", "webpage_url": "https://youtu.be/live", "duration": 210}
        source_class, _reason, _score = music.source_class_for_item(item)
        self.assertEqual(source_class, "album_or_single_track")
        preview = music.build_preview_from_items("download some artist some title", [item], source="ytsearch", default_limit=1)
        self.assertEqual(preview["accepted"][0]["source_class"], "album_or_single_track")

    def test_audio_picker_filters_blocked_illit_video_sources(self):
        result = music.handle_text("download illit it's me", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "clarification_needed")
        self.assertIn("audio-safe", result["answer_text"])
        self.assertIn("Official Audio", result["answer_text"])
        self.assertNotIn("Official MV", result["answer_text"])
        self.assertNotIn("Dance Practice", result["answer_text"])
        self.assertTrue(result["candidates"])
        self.assertTrue(all(c["source_class"] != "performance_or_dance" for c in result["candidates"]))

    def test_no_audio_safe_candidates_reports_policy_block(self):
        class BlockedClient(FakeMusicClient):
            def search(self, query: str, limit: int = 5) -> list[dict]:
                return [
                    {"title": "ILLIT (아일릿) ‘It’s Me’ Official MV", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/mv", "duration": 147},
                    {"title": "ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/performance", "duration": 143},
                    {"title": "ILLIT (아일릿) 'It's Me' Dance Practice", "uploader": "ILLIT", "webpage_url": "https://youtu.be/dance", "duration": 144},
                    {"title": "ILLIT 'It's Me' STUDIO CHOOM ORIGINAL", "uploader": "STUDIO CHOOM", "webpage_url": "https://youtu.be/choom", "duration": 144},
                ][:limit]

        result = music.handle_text("download illit it's me", signal=True, client=BlockedClient(), dry_run=True)
        self.assertEqual(result["route_result"], "no_audio_safe_candidates")
        self.assertIn("could not find an audio-safe MP3 source", result["answer_text"])
        self.assertIn("MV ok", result["answer_text"])

    def test_no_audio_safe_candidates_creates_pending_authorization(self):
        class BlockedClient(FakeMusicClient):
            def search(self, query: str, limit: int = 5) -> list[dict]:
                return [
                    {"title": "ILLIT (아일릿) ‘It’s Me’ Official MV", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/mv", "duration": 147},
                    {"title": "ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)", "uploader": "HYBE LABELS and ILLIT", "webpage_url": "https://youtu.be/performance", "duration": 143},
                    {"title": "ILLIT (아일릿) 'It's Me' Dance Practice", "uploader": "ILLIT", "webpage_url": "https://youtu.be/dance", "duration": 144},
                ][:limit]

        result = music.handle_text("download illit it's me", signal=True, client=BlockedClient())
        self.assertEqual(result["route_result"], "no_audio_safe_candidates")
        pending = json.loads(music.PENDING.read_text(encoding="utf-8"))
        self.assertEqual(pending["type"], "preview")
        self.assertEqual(pending["request"], "illit it's me")
        self.assertEqual(len(pending["accepted"]), 0)
        self.assertGreaterEqual(len(pending["skipped"]), 2)

    def test_broadcast_ok_resumes_pending_authorization(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 방송 [1080P]",
                "uploader": "K-EVER KPOP LIVE [VOD]",
                "source_class": "broadcast_live",
                "reason": "Broadcast/live/stage source requires `broadcast ok`.",
                "url": "https://youtu.be/sbs",
                "duration": 139,
            }
        ])
        music.save_preview(pending)
        result = music.handle_text("broadcast ok", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["accepted_count"], 1)
        self.assertIn("broadcast live", result["answer_text"].lower())
        self.assertIn("last-resort", result["answer_text"])
        self.assertNotIn("System status", result["answer_text"])

    def test_default_audio_blocks_trusted_broadcast_until_authorized(self):
        item = {
            "title": "260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 방송 [1080P]",
            "uploader": "K-EVER KPOP LIVE [VOD]",
            "webpage_url": "https://youtu.be/sbs",
            "duration": 139,
        }
        preview = music.build_preview_from_items("download illit it's me", [item], source="ytsearch", default_limit=1)
        self.assertFalse(preview["accepted"])
        self.assertEqual(preview["skipped"][0]["source_class"], "broadcast_live")

    def test_performance_ver_is_broadcast_authorization_not_hard_blocked(self):
        item = {
            "title": "ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)",
            "uploader": "HYBE LABELS and ILLIT",
            "webpage_url": "https://youtu.be/performance",
            "duration": 143,
        }
        source_class, reason, _score = music.source_class_for_item(item)
        self.assertEqual(source_class, "broadcast_live")
        self.assertIn("broadcast", reason)
        preview = music.build_preview_from_items("download illit it's me", [item], source="ytsearch", default_limit=1)
        self.assertFalse(preview["accepted"])
        self.assertEqual(preview["skipped"][0]["source_class"], "broadcast_live")
        self.assertNotIn("dance/concert/fancam", preview["skipped"][0]["reason"])

    def test_broadcast_ok_allows_trusted_broadcast_attempt(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 방송 [1080P]",
                "uploader": "K-EVER KPOP LIVE [VOD]",
                "source_class": "broadcast_live",
                "reason": "Broadcast/live/stage source requires `broadcast ok`.",
                "url": "https://youtu.be/sbs",
                "duration": 139,
            }
        ])
        music.save_preview(pending)
        music.handle_text("broadcast ok", signal=True, client=self.client)
        result = music.handle_text("1", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "queued")
        batch = music.load_active_batch()
        self.assertEqual(batch["candidates"][0]["source_class"], "broadcast_live")
        self.assertEqual(batch["queue_rows"][0]["broadcast_audio_authorized"], "true")

    def test_mbc_musiccore_source_is_trusted_after_broadcast_ok(self):
        item = {
            "title": "ILLIT (아일릿) - It's Me Show! MusicCore MBC260530방송",
            "uploader": "MBCkpop",
            "webpage_url": "https://youtu.be/mbc",
            "duration": 146,
        }
        source_class, _reason, _score = music.source_class_for_item(item)
        self.assertEqual(source_class, "broadcast_live")
        preview = music.build_preview_from_items("download illit it's me broadcast ok", [item], source="ytsearch", default_limit=1)
        self.assertEqual(preview["accepted"][0]["source_class"], "broadcast_live")

    def test_broadcast_ok_allows_official_performance_variant(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)",
                "uploader": "HYBE LABELS and ILLIT",
                "source_class": "broadcast_live",
                "reason": "Broadcast/stage/performance source requires `broadcast ok`.",
                "url": "https://youtu.be/performance",
                "duration": 143,
            }
        ])
        music.save_preview(pending)
        result = music.handle_text("broadcast ok", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["accepted_count"], 1)
        self.assertIn("Performance ver", result["answer_text"])

    def test_broadcast_ok_does_not_allow_dance_fancam_cover_or_reaction(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "ILLIT It's Me Dance Practice",
                "uploader": "ILLIT",
                "source_class": "blocked_visual_performance",
                "reason": "Rejected dance/concert/fancam/cover/reaction source.",
                "url": "https://youtu.be/dance",
                "duration": 144,
            },
            {
                "title": "ILLIT It's Me Fancam Cover Reaction",
                "uploader": "Fan Channel",
                "source_class": "blocked_visual_performance",
                "reason": "Rejected dance/concert/fancam/cover/reaction source.",
                "url": "https://youtu.be/fan",
                "duration": 144,
            },
        ])
        music.save_preview(pending)
        result = music.handle_text("broadcast ok", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["accepted_count"], 0)
        self.assertNotIn("Dance Practice (", result["answer_text"])

    def test_mv_ok_resumes_pending_authorization(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "ILLIT (아일릿) ‘It’s Me’ Official MV",
                "uploader": "HYBE LABELS and ILLIT",
                "source_class": "official_mv",
                "reason": "MV source requires `MV ok`.",
                "url": "https://youtu.be/mv",
                "duration": 147,
            }
        ])
        music.save_preview(pending)
        result = music.handle_text("MV ok", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "preview_ready")
        self.assertEqual(result["accepted_count"], 1)
        self.assertIn("official mv", result["answer_text"].lower())
        self.assertIn("MP3 extraction from MV is blocked", result["answer_text"])

    def test_mv_ok_pick_blocks_audio_extraction_before_queue(self):
        pending = music.preview_from_skipped("illit it's me", [
            {
                "title": "ILLIT (아일릿) ‘It’s Me’ Official MV",
                "uploader": "HYBE LABELS and ILLIT",
                "source_class": "official_mv",
                "reason": "MV source requires `MV ok`.",
                "url": "https://youtu.be/mv",
                "duration": 147,
            }
        ])
        music.save_preview(pending)
        result = music.handle_text("MV ok", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "preview_ready")
        result = music.handle_text("1", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "mv_audio_blocked")
        self.assertIn("MP3 extraction from MV is blocked", result["answer_text"])
        self.assertFalse(music.ACTIVE_RUN_TARGET.exists())

    def test_authorization_without_pending_returns_music_neutral_response(self):
        result = music.handle_text("broadcast ok", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "no_pending_music_authorization")
        self.assertIn("No pending music authorization", result["answer_text"])
        self.assertNotIn("System status", result["answer_text"])

    def test_music_alternatives_uses_audio_safe_picker(self):
        result = music.handle_text("music alternatives illit it's me", signal=True, client=self.client, dry_run=True)
        self.assertEqual(result["route_result"], "audio_alternatives_ready")
        self.assertIn("Official Audio", result["answer_text"])
        self.assertNotIn("Official MV", result["answer_text"])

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

    def test_skip_existing_exported_selection_returns_existing_file(self):
        exported = self.base / "dropoff" / "ILLIT - Its Me.mp3"
        exported.parent.mkdir(parents=True, exist_ok=True)
        exported.write_bytes(b"audio")
        music.write_json(music.batch_path("exported-illit"), {
            "batch_id": "exported-illit",
            "queue_ids": ["illit-1"],
            "export": {
                "status": "ok",
                "exported": [{
                    "filename": exported.name,
                    "path": str(exported),
                    "bytes": 5,
                    "queue_id": "illit-1",
                    "export_status": "new",
                }],
                "failed": [],
            },
        })

        class ExistingClient(FakeMusicClient):
            def enqueue(self, c: music.MusicCandidate, *, priority: int = 50) -> dict:
                return {"returncode": 0, "stdout": f"SKIP existing: {c.artist} - {c.title}", "stderr": ""}

            def latest_rows(self, candidates, *, request=""):
                return [{
                    "queue_id": "illit-1",
                    "created_at": "2026-06-30T16:54:00",
                    "request": "illit it's me",
                    "artist": candidates[0].artist,
                    "title": "Its Me",
                    "want_mp4": "false",
                    "want_mp3": "true",
                    "mp4_status": "skipped",
                    "mp3_status": "done",
                    "mp4_path": "",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT - Its Me.mp3",
                    "mp3_query": candidates[0].mp3_query,
                    "source_class": "broadcast_live",
                    "broadcast_audio_authorized": "true",
                    "error": "",
                }] if request == "" else []

        candidate = music.MusicCandidate(
            artist="ILLIT",
            title="Its Me",
            request="download illit it's me",
            mp3_query="https://youtu.be/sbs",
            url="https://youtu.be/sbs",
            source_class="broadcast_live",
        )
        result = music.enqueue_candidate(candidate, text="music pick 1", client=ExistingClient())
        self.assertEqual(result["route_result"], "already_exported")
        self.assertIn(str(exported), result["answer_text"])
        self.assertFalse(music.ACTIVE_RUN_TARGET.exists())

    def test_repeat_request_surfaces_existing_export_without_broadcast_ok(self):
        exported = self.base / "dropoff" / "ILLIT - Its Me.mp3"
        exported.parent.mkdir(parents=True, exist_ok=True)
        exported.write_bytes(b"audio")
        music.write_json(music.batch_path("exported-illit"), {
            "batch_id": "exported-illit",
            "queue_ids": ["illit-1"],
            "export": {
                "status": "ok",
                "exported": [{
                    "filename": exported.name,
                    "path": str(exported),
                    "bytes": 5,
                    "queue_id": "illit-1",
                    "export_status": "new",
                }],
                "failed": [],
            },
        })

        class ExistingExportClient(FakeMusicClient):
            def search(self, query: str, limit: int = 5) -> list[dict]:
                return [{
                    "title": "260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 방송 [1080P]",
                    "uploader": "K-EVER KPOP LIVE [VOD]",
                    "webpage_url": "https://youtu.be/sbs",
                    "duration": 139,
                }]

            def latest_rows(self, candidates, *, request=""):
                return [{
                    "queue_id": "illit-1",
                    "created_at": "2026-06-30T16:54:00",
                    "request": "illit it's me",
                    "artist": "260531 ILLIT",
                    "title": "It's Me SBS INKIGAYO",
                    "want_mp4": "false",
                    "want_mp3": "true",
                    "mp4_status": "skipped",
                    "mp3_status": "done",
                    "mp4_path": "",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT - Its Me.mp3",
                    "mp3_query": "https://youtu.be/sbs",
                    "source_class": "broadcast_live",
                    "broadcast_audio_authorized": "true",
                    "error": "",
                }] if request == "" else []

        result = music.handle_text("download illit it's me", signal=True, client=ExistingExportClient())
        self.assertEqual(result["route_result"], "already_exported")
        self.assertIn(str(exported), result["answer_text"])
        self.assertIn("queue_id=illit-1", result["answer_text"])
        self.assertFalse(music.PENDING.exists())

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
        self.assertEqual(Path(result["exported"][0]["path"]).parent, export_root)
        self.assertTrue(Path(result["exported"][0]["path"]).exists())
        batch = music.load_historical_last_batch()
        states = [t["state"] for t in batch["transitions"]]
        self.assertIn("file_found", states)
        self.assertIn("export_copied", states)
        self.assertIn("export_verified", states)

    def test_dropoff_export_can_copy_by_queue_id_when_path_roundtrip_fails(self):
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
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT ???.mp3",
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

            def remote_file_size(self, remote_path):
                return -1

            def remote_queue_file_size(self, queue_id, kind):
                return 5

            def copy_remote_file(self, remote_path, dest):
                return {"returncode": 3, "stderr": "missing_remote_file"}

            def copy_remote_queue_file(self, queue_id, kind, dest):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"audio")
                return {"returncode": 0, "stderr": ""}

        old_load_config = music.load_config
        export_root = self.base / "dropoff-music"

        try:
            music.load_config = lambda: {**old_load_config(), "dropoff_music_dir": str(export_root)}
            result = music.export_completed_batch(ExportClient())
        finally:
            music.load_config = old_load_config

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["exported"][0]["queue_id"], "illit-1")
        self.assertEqual(result["exported"][0]["bytes"], 5)
        self.assertEqual(Path(result["exported"][0]["path"]).parent, export_root)

    def test_korean_messy_broadcast_export_filename_normalizes(self):
        candidate = music.MusicCandidate(
            artist="ILLIT",
            title="It's Me",
            request="download illit it's me",
            mp3_query="https://youtu.be/sbs",
            source_class="broadcast_live",
        )
        music.save_last_batch([candidate], text="download illit it's me", slug="illit-its-me", queue_rows=[{"queue_id": "illit-1", "artist": "ILLIT", "title": "It's Me"}])

        class ExportClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "ILLIT",
                    "title": "It's Me",
                    "mp3_status": "done",
                    "mp3_path": r"Z:\music\mp3\260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 인기가요 방송 [1080P].mp3",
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
        self.assertEqual(result["exported"][0]["filename"], "ILLIT - It's Me.mp3")
        self.assertEqual(Path(result["exported"][0]["path"]).parent, export_root)

    def test_broadcast_channel_artist_is_replaced_by_title_artist(self):
        filename = music.normalized_export_filename(
            {
                "queue_id": "jelly-1",
                "artist": "eeley",
                "title": "ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025",
                "request": "download illit jellyous",
            },
            "mp3",
            r"Z:\music\mp3\eeley - ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025.mp3",
        )
        self.assertEqual(filename, "ILLIT - Jellyous.mp3")
        self.assertNotIn("()", filename)
        self.assertNotIn("eeley", filename)

    def test_musiccore_broadcast_export_filename_strips_source_tail(self):
        filename = music.normalized_export_filename(
            {
                "queue_id": "jelly-2",
                "artist": "ILLIT",
                "title": "jellyous",
                "request": "download illit jellyous",
            },
            "mp3",
            r"Z:\music\mp3\ILLIT (아일릿) - jellyous Show! MusicCore MBC250712방송.mp3",
        )
        self.assertEqual(filename, "ILLIT - jellyous.mp3")

    def test_single_track_jellyous_export_remains_flat_after_normalization(self):
        candidate = music.MusicCandidate(
            artist="eeley",
            title="ILLIT (아일릿) Jellyous Performance at SBS Gayo Daejeon 2025",
            request="download illit jellyous",
            mp3_query="https://youtu.be/jellyous",
            source_class="broadcast_live",
        )
        music.save_last_batch([candidate], text="download illit jellyous", slug="illit-jellyous", queue_rows=[{
            "queue_id": "jelly-1",
            "artist": "eeley",
            "title": "ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025",
            "request": "download illit jellyous",
        }])

        class ExportClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "eeley",
                    "title": "ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025",
                    "request": "download illit jellyous",
                    "mp3_status": "done",
                    "mp3_path": r"Z:\music\mp3\eeley - ILLIT () Jellyous Performance at SBS Gayo Daejeon 2025.mp3",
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
        self.assertEqual(result["exported"][0]["filename"], "ILLIT - Jellyous.mp3")
        self.assertEqual(Path(result["exported"][0]["path"]).parent, export_root)

    def test_mandarin_messy_title_preserves_chinese_title(self):
        filename = music.normalized_export_filename(
            {"queue_id": "jay-1", "artist": "Jay Chou", "title": "晴天"},
            "mp3",
            r"Z:\music\mp3\[Official Audio] 周杰倫 Jay Chou - 晴天 Lyrics HD.mp3",
        )
        self.assertEqual(filename, "Jay Chou - 晴天.mp3")

    def test_export_filename_unicode_round_trip_has_no_question_placeholders(self):
        filename = music.normalized_export_filename(
            {"queue_id": "illit-1", "artist": "ILLIT", "title": "It's Me"},
            "mp3",
            r"Z:\music\mp3\260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 인기가요 방송 [1080P].mp3",
        )
        self.assertNotIn("???", filename)
        self.assertIn("ILLIT", filename)

    def test_export_filename_collision_gets_queue_suffix(self):
        export_root = self.base / "dropoff-music"
        export_root.mkdir(parents=True, exist_ok=True)
        existing = export_root / "ILLIT - It's Me.mp3"
        existing.write_bytes(b"different")
        dest, already = music.collision_safe_export_dest(export_root, "ILLIT - It's Me.mp3", remote_size=5, queue_id="20260630-233722-933")
        self.assertFalse(already)
        self.assertEqual(dest.name, "ILLIT - It's Me - 933.mp3")

    def test_export_uses_original_remote_path_without_mutating_source(self):
        remote = r"Z:\music\mp3\260531 ILLIT (아일릿) - It's Me (OT5) SBS INKIGAYO 인기가요 방송 [1080P].mp3"
        candidate = music.MusicCandidate(artist="ILLIT", title="It's Me", request="download illit it's me", mp3_query="https://youtu.be/sbs")
        music.save_last_batch([candidate], text="download illit it's me", slug="illit-its-me", queue_rows=[{"queue_id": "illit-1", "artist": "ILLIT", "title": "It's Me"}])

        class ExportClient(FakeMusicClient):
            copied_paths = []

            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "ILLIT",
                    "title": "It's Me",
                    "mp3_status": "done",
                    "mp3_path": remote,
                    "mp4_status": "skipped",
                    "mp4_path": "",
                }]

            def copy_remote_file(self, remote_path, dest):
                self.copied_paths.append(remote_path)
                return super().copy_remote_file(remote_path, dest)

        old_load_config = music.load_config
        export_root = self.base / "dropoff-music"
        client = ExportClient()
        try:
            music.load_config = lambda: {**old_load_config(), "dropoff_music_dir": str(export_root)}
            result = music.export_completed_batch(client)
        finally:
            music.load_config = old_load_config

        self.assertEqual(result["status"], "ok")
        self.assertEqual(client.copied_paths, [remote])
        self.assertEqual(result["exported"][0]["filename"], "ILLIT - It's Me.mp3")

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
        existing = export_root / "ILLIT - Its Me.mp3"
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

    def test_short_ytdlp_reason_prefers_filter_message(self):
        output = """
WARNING: Your yt-dlp version is old
[youtube] Extracting URL: https://www.youtube.com/watch?v=x
[download] ILLIT - It's Me does not pass filter (!is_live & duration >= 180 & duration <= 330), skipping ..
"""
        reason = music.short_ytdlp_reason(output)
        self.assertIn("does not pass filter", reason)
        self.assertIn("duration >= 180", reason)

    def test_short_ytdlp_reason_ignores_format_progress(self):
        output = """
[youtube] Extracting URL: https://www.youtube.com/watch?v=-uQmO9dijRk
[youtube] -uQmO9dijRk: Downloading webpage
[info] -uQmO9dijRk: Downloading 1 format(s): 399+251
"""
        reason = music.short_ytdlp_reason(output)
        self.assertEqual(reason, "yt-dlp produced no final file")

    def test_trusted_broadcast_diagnostic_uses_135_second_floor(self):
        captured = {}

        def fake_run_ssh_pwsh(script, **kwargs):
            captured["script"] = script

            class Proc:
                returncode = 0
                stdout = json.dumps({
                    "returncode": 1,
                    "output": "[download] ILLIT does not pass filter (!is_live & duration >= 135 & duration <= 330), skipping ..",
                })
                stderr = ""

            return Proc()

        with mock.patch.object(music, "run_ssh_pwsh", side_effect=fake_run_ssh_pwsh):
            result = music.ZephyMusicClient("zephyrus").diagnose_download_query("mp3", "https://youtu.be/sbs", trusted_broadcast=True)
        self.assertIn("duration >= 135", captured["script"])
        self.assertNotIn("duration >= 180", captured["script"])
        self.assertIn("duration >= 135", result["reason"])

    def test_diagnostic_title_reject_patterns_do_not_include_live(self):
        captured = {}

        def fake_run_ssh_pwsh(script, **kwargs):
            captured["script"] = script

            class Proc:
                returncode = 0
                stdout = json.dumps({"returncode": 0, "output": ""})
                stderr = ""

            return Proc()

        with mock.patch.object(music, "run_ssh_pwsh", side_effect=fake_run_ssh_pwsh):
            music.ZephyMusicClient("zephyrus").diagnose_download_query("mp3", "Some Artist live")
        self.assertIn("stage|concert", captured["script"])
        self.assertNotIn("live|stage", captured["script"])

    def test_no_completed_row_includes_yt_dlp_diagnostic(self):
        class DiagnosticClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "260531 ILLIT",
                    "title": "It's Me SBS INKIGAYO",
                    "request": "download illit it's me",
                    "want_mp3": "true",
                    "want_mp4": "false",
                    "mp3_status": "skipped",
                    "mp4_status": "skipped",
                    "mp3_query": "https://youtu.be/H84ODFwFKpo",
                    "mp4_query": "",
                    "mp3_path": "",
                    "mp4_path": "",
                    "error": "",
                }]

            def diagnose_download_query(self, kind, query, **kwargs):
                return {
                    "returncode": 0,
                    "reason": "[download] 260531 ILLIT - It's Me does not pass filter (!is_live & duration >= 180 & duration <= 330), skipping ..",
                    "output": "",
                }

        music.write_json(music.ACTIVE_RUN_TARGET, {
            "active_batch_id": "illit-broadcast",
            "batch_id": "illit-broadcast",
            "queue_ids": ["20260630-233722-933"],
            "export_slug": "illit-its-me",
        })
        result = music.handle_text("music run", signal=True, client=DiagnosticClient())
        self.assertEqual(result["route_result"], "no_completed_files")
        self.assertIn("does not pass filter", result["answer_text"])
        self.assertIn("queue_id=20260630-233722-933", result["answer_text"])

    def test_skipped_performance_row_reports_policy_reason(self):
        row = {
            "queue_id": "illit-2",
            "artist": "HYBE LABELS and ILLIT",
            "title": "ILLIT () 'It's Me' Official MV (Performance ver.)",
            "request": "download illit performance",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "skipped",
            "mp4_status": "skipped",
            "mp3_query": "https://youtu.be/illit-performance",
            "mp4_query": "",
            "mp3_path": "",
            "mp4_path": "",
            "error": "",
        }
        reason = music.row_skip_reason(row)
        self.assertIn("runner policy rejects", reason)
        self.assertIn("performance", reason)
        status_text = music.format_queue_row_statuses([row])
        self.assertIn("reason=", status_text)

    def test_music_run_blocks_active_official_mv_audio_without_runner(self):
        row = {
            "queue_id": "mv-1",
            "artist": "HYBE LABELS and ILLIT",
            "title": "ILLIT (아일릿) ‘It’s Me’ Official MV",
            "request": "download illit it's me",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "pending",
            "mp4_status": "skipped",
            "mp3_query": "https://youtu.be/mv",
            "mp4_query": "",
            "mp3_path": "",
            "mp4_path": "",
            "error": "",
        }
        batch = {
            "batch_id": "mv-batch",
            "created_at": "2026-07-01T00:00:00Z",
            "updated_at": "2026-07-01T00:00:00Z",
            "state": "queued",
            "queue_ids": ["mv-1"],
            "export_slug": "illit-its-me",
            "queue_rows": [row],
            "transitions": [],
        }
        music.BATCH_DIR.mkdir(parents=True, exist_ok=True)
        music.write_json(music.batch_path("mv-batch"), batch)
        music.write_json(music.ACTIVE_RUN_TARGET, {"active_batch_id": "mv-batch", "queue_ids": ["mv-1"]})

        class MVClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [row]

        client = MVClient()
        result = music.handle_text("music run", signal=True, client=client)
        self.assertEqual(result["route_result"], "mv_audio_blocked")
        self.assertEqual(client.run_calls, 0)
        self.assertIn("No file exported", result["answer_text"])
        self.assertIn("queue_id=mv-1", result["answer_text"])

    def test_broadcast_authorized_live_stage_row_is_not_preblocked(self):
        row = {
            "queue_id": "sbs-1",
            "artist": "260531 ILLIT",
            "title": "It's Me SBS INKIGAYO live stage",
            "request": "download illit it's me",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "skipped",
            "mp4_status": "skipped",
            "mp3_query": "https://youtu.be/sbs",
            "mp4_query": "",
            "mp3_path": "",
            "mp4_path": "",
            "error": "",
        }
        batch = {
            "batch_id": "sbs-batch",
            "created_at": "2026-07-01T00:00:00Z",
            "updated_at": "2026-07-01T00:00:00Z",
            "state": "queued",
            "queue_ids": ["sbs-1"],
            "export_slug": "illit-its-me",
            "candidates": [{
                "artist": "260531 ILLIT",
                "title": "It's Me SBS INKIGAYO live stage",
                "request": "download illit it's me",
                "want_mp3": True,
                "want_mp4": False,
                "mp3_query": "https://youtu.be/sbs",
                "mp4_query": "",
                "source_class": "broadcast_live",
            }],
            "queue_rows": [row],
            "transitions": [],
        }
        music.BATCH_DIR.mkdir(parents=True, exist_ok=True)
        music.write_json(music.batch_path("sbs-batch"), batch)
        music.write_json(music.ACTIVE_RUN_TARGET, {"active_batch_id": "sbs-batch", "queue_ids": ["sbs-1"]})

        class BroadcastClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [row]

            def diagnose_download_query(self, kind, query, **kwargs):
                return {"returncode": 0, "reason": "yt-dlp produced no final file", "output": ""}

        result = music.handle_text("music run", signal=True, client=BroadcastClient())
        self.assertEqual(result["route_result"], "no_completed_files")
        self.assertNotIn("runner policy rejects", result["answer_text"])
        self.assertIn("yt-dlp produced no final file", result["answer_text"])

    def test_no_completed_row_prefers_runner_error_over_progress_reason(self):
        row = {
            "queue_id": "almond-1",
            "artist": "Almond Chocolate (Korean Ver.)",
            "title": "ILLIT KBS WORLD TV 250314",
            "request": "illit chocolate",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "pending",
            "mp4_status": "skipped",
            "mp3_query": "https://www.youtube.com/watch?v=-uQmO9dijRk",
            "mp4_query": "",
            "mp3_path": "",
            "mp4_path": "",
            "error": "",
        }
        candidate = music.MusicCandidate(
            artist=row["artist"],
            title=row["title"],
            request=row["request"],
            mp3_query=row["mp3_query"],
            source_class="broadcast_live",
        )
        music.save_last_batch([candidate], text="illit chocolate", slug="illit-chocolate", queue_rows=[row])

        class RunnerErrorClient(FakeMusicClient):
            def __init__(self):
                super().__init__()
                self.row_calls = 0

            def rows_by_queue_ids(self, queue_ids):
                self.row_calls += 1
                if self.row_calls == 1:
                    return [dict(row)]
                skipped = dict(row)
                skipped["mp3_status"] = "skipped"
                return [skipped]

            def run_safe(self):
                self.run_calls += 1
                return {
                    "returncode": 0,
                    "stdout_tail": "[info] -uQmO9dijRk: Downloading 1 format(s): 399+251",
                    "stderr_tail": "ERROR: unable to download video data: HTTP Error 403: Forbidden",
                    "stderr_full": "ERROR: unable to download video data: HTTP Error 403: Forbidden",
                    "decode_warning": False,
                }

            def diagnose_download_query(self, kind, query, **kwargs):
                return {
                    "returncode": 0,
                    "reason": "[info] -uQmO9dijRk: Downloading 1 format(s): 399+251",
                    "output": "",
                }

        result = music.handle_text("music run", signal=True, client=RunnerErrorClient())
        self.assertEqual(result["route_result"], "no_completed_files")
        self.assertIn("HTTP Error 403", result["answer_text"])
        self.assertNotIn("Downloading 1 format", result["answer_text"])

    def test_legacy_trusted_broadcast_row_without_source_class_is_retryable(self):
        row = {
            "queue_id": "sbs-old",
            "artist": "260531 ILLIT",
            "title": "It's Me SBS INKIGAYO live stage",
            "request": "download illit it's me",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "skipped",
            "mp4_status": "skipped",
            "mp3_query": "https://youtu.be/sbs",
            "mp4_query": "",
            "mp3_path": "",
            "mp4_path": "",
            "error": "",
        }
        self.assertNotIn("runner policy rejects", music.row_skip_reason(row))
        self.assertEqual(music.row_retry_block_reason(row), "")

    def test_retry_policy_skipped_row_is_blocked_with_reason(self):
        class PolicyClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "HYBE LABELS and ILLIT",
                    "title": "ILLIT () 'It's Me' Official MV (Performance ver.)",
                    "request": "download illit performance",
                    "want_mp3": "true",
                    "want_mp4": "false",
                    "mp3_status": "skipped",
                    "mp4_status": "skipped",
                    "mp3_query": "https://youtu.be/illit-performance",
                    "mp4_query": "",
                    "mp3_path": "",
                    "mp4_path": "",
                    "error": "",
                }]

            def retry_queue_id(self, queue_id):
                raise AssertionError("policy-skipped rows should not be reset")

        result = music.handle_text("music retry illit-2", signal=True, client=PolicyClient())
        self.assertEqual(result["route_result"], "retry_blocked")
        self.assertIn("runner policy rejects", result["answer_text"])

    def test_retry_skipped_unknown_row_resets_active_target(self):
        class RetryClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": queue_ids[0],
                    "artist": "Artist",
                    "title": "Clean Audio",
                    "request": "download clean audio",
                    "want_mp3": "true",
                    "want_mp4": "false",
                    "mp3_status": "skipped",
                    "mp4_status": "skipped",
                    "mp3_query": "Artist Clean Audio official audio",
                    "mp4_query": "",
                    "mp3_path": "",
                    "mp4_path": "",
                    "error": "",
                }]

            def retry_queue_id(self, queue_id):
                row = self.rows_by_queue_ids([queue_id])[0]
                row["mp3_status"] = "pending"
                return {"ok": True, "reason": "reset", "row": row}

        result = music.handle_text("music retry retry-1", signal=True, client=RetryClient())
        self.assertEqual(result["route_result"], "retry_queued")
        self.assertEqual(result["queue_ids"], ["retry-1"])
        batch = music.load_active_batch()
        self.assertEqual(batch["queue_ids"], ["retry-1"])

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

    def test_music_run_does_not_reprocess_active_already_exported_queue_id(self):
        exported = self.base / "dropoff" / "ILLIT - Its Me.mp3"
        exported.parent.mkdir(parents=True, exist_ok=True)
        exported.write_bytes(b"audio")
        candidate = music.MusicCandidate(
            artist="ILLIT",
            title="Its Me",
            request="download illit it's me",
            mp3_query="https://youtu.be/sbs",
            url="https://youtu.be/sbs",
            source_class="broadcast_live",
        )
        batch = music.save_last_batch([candidate], text="download illit it's me", slug="illit-its-me", queue_rows=[{
            "queue_id": "illit-1",
            "artist": "ILLIT",
            "title": "Its Me",
            "want_mp3": "true",
            "want_mp4": "false",
            "mp3_status": "done",
            "mp4_status": "skipped",
            "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT - Its Me.mp3",
            "mp4_path": "",
            "mp3_query": "https://youtu.be/sbs",
            "source_class": "broadcast_live",
            "broadcast_audio_authorized": "true",
        }])
        batch["export"] = {
            "status": "ok",
            "exported": [{
                "filename": exported.name,
                "path": str(exported),
                "bytes": 5,
                "queue_id": "illit-1",
                "export_status": "new",
            }],
            "failed": [],
        }
        music.persist_batch(batch)

        class ExportedClient(FakeMusicClient):
            def rows_by_queue_ids(self, queue_ids):
                return [{
                    "queue_id": "illit-1",
                    "artist": "ILLIT",
                    "title": "Its Me",
                    "want_mp3": "true",
                    "want_mp4": "false",
                    "mp3_status": "done",
                    "mp4_status": "skipped",
                    "mp3_path": r"Z:\music\source-downloads\korean\mp3\ILLIT - Its Me.mp3",
                    "mp4_path": "",
                    "mp3_query": "https://youtu.be/sbs",
                    "source_class": "broadcast_live",
                    "broadcast_audio_authorized": "true",
                }]

        client = ExportedClient()
        result = music.handle_text("music run", signal=True, client=client)
        self.assertEqual(result["route_result"], "already_exported")
        self.assertEqual(client.run_calls, 0)
        self.assertIn(str(exported), result["answer_text"])
        self.assertFalse(music.ACTIVE_RUN_TARGET.exists())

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

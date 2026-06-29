import tempfile
import unittest
from pathlib import Path
import json

import sys

sys.path.insert(0, "/home/tori/.openclaw/workspace/tools")

import music_downloader as music  # noqa: E402
import tori_dm_router  # noqa: E402


class FakeMusicClient(music.ZephyMusicClient):
    def __init__(self):
        pass

    def metadata(self, url: str) -> dict:
        return {"title": "Artist - Linked Song", "uploader": "Artist"}

    def search(self, query: str, limit: int = 5) -> list[dict]:
        return [
            {"title": "Some Artist - Some Title", "uploader": "Some Artist", "webpage_url": "https://youtu.be/abc"},
            {"title": "Other Artist - Some Title", "uploader": "Other Artist", "webpage_url": "https://youtu.be/def"},
        ]

    def enqueue(self, c: music.MusicCandidate, *, priority: int = 50) -> dict:
        return {"returncode": 0, "stdout": f"ADDED: {c.artist} - {c.title}", "stderr": ""}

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
        return {"returncode": 0, "stdout": "OK", "stderr": ""}


class MusicDownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old_pending = music.PENDING
        self.old_audit = music.AUDIT
        music.PENDING = self.base / "pending.json"
        music.AUDIT = self.base / "audit.jsonl"
        self.client = FakeMusicClient()

    def tearDown(self):
        music.PENDING = self.old_pending
        music.AUDIT = self.old_audit
        self.tmp.cleanup()

    def test_known_artist_enqueue(self):
        result = music.handle_text("get IU good day", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "queued")
        self.assertIn("IU - good day", result["answer_text"])
        row = json.loads(music.AUDIT.read_text(encoding="utf-8").splitlines()[-1])
        self.assertNotIn("request", row["details"])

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

    def test_status_summary(self):
        result = music.handle_text("music status", signal=True, client=self.client)
        self.assertEqual(result["route_result"], "deterministic_answered")
        self.assertIn("229 rows", result["answer_text"])

    def test_router_music_dry_run(self):
        event = tori_dm_router.sample_event("personal", "add BigBang Lies")
        event["music_dry_run"] = True
        result = tori_dm_router.apply_route(event, tori_dm_router.args_for_event(event))
        self.assertEqual(result["route_attempted"], "music_downloader")
        self.assertEqual(result["route_result"], "queued_dry_run")


if __name__ == "__main__":
    unittest.main()

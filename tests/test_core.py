"""Pure-Python tests for seal_format and stats (no Anki runtime required)."""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import importlib.util
import types

ROOT = Path(__file__).resolve().parent.parent
_pkg = types.ModuleType("ankiseal_testpkg")
_pkg.__path__ = [str(ROOT / "addon")]
sys.modules["ankiseal_testpkg"] = _pkg

def _load_mod(name: str):
    spec = importlib.util.spec_from_file_location(f"ankiseal_testpkg.{name}", ROOT / "addon" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod

seal_format = _load_mod("seal_format")
stats = _load_mod("stats")
storage = _load_mod("storage")
link_share = _load_mod("link_share")


class TestSealFormat(unittest.TestCase):
    def test_roundtrip_and_no_plaintext_leak(self):
        fake_img = b"\xff\xd8\xff\xe0FAKEJPEGDATA" * 40
        secret = "Meet me for ramen after Step 1!"
        blob, header = seal_format.seal_challenge(
            image_bytes=fake_img,
            image_mime="image/jpeg",
            image_w=800,
            image_h=600,
            sender="Maya",
            hint="For your Cardio block",
            secret_message=secret,
            goal_type="reviews",
            goal_target=1000,
            deck_filter="AnKing",
            reveal_mode="anti_spoiler",
            kintsugi=True,
            seed=12345,
        )

        # Ensure neither raw secret nor image signature appears unencrypted in blob
        self.assertNotIn(secret.encode("utf-8"), blob)
        self.assertNotIn(b"FAKEJPEGDATA", blob)

        parsed_hdr = seal_format.read_header(blob)
        self.assertEqual(parsed_hdr.challenge_id, header.challenge_id)
        self.assertEqual(parsed_hdr.sender, "Maya")
        self.assertEqual(parsed_hdr.hint, "For your Cardio block")
        self.assertEqual(parsed_hdr.goal_target, 1000)

        uhdr, out_img, out_secret = seal_format.unseal_challenge(blob)
        self.assertEqual(uhdr.seed, 12345)
        self.assertEqual(out_img, fake_img)
        self.assertEqual(out_secret, secret)

    def test_tamper_detection(self):
        blob, _ = seal_format.seal_challenge(
            image_bytes=b"hello-world-image-bytes",
            goal_type="mature_cards",
            goal_target=50,
        )
        tampered = bytearray(blob)
        tampered[-40] ^= 0x01
        with self.assertRaises(seal_format.SealFormatError):
            seal_format.read_header(bytes(tampered))

    def test_invalid_magic_rejected(self):
        with self.assertRaises(seal_format.SealFormatError):
            seal_format.read_header(b"NOT_A_SEAL_FILE" * 10)


class _FakeDecks:
    def __init__(self, items):
        self._items = items

    def all_names_and_ids(self):
        return [SimpleNamespace(id=did, name=name) for did, name in self._items]


class TestStats(unittest.TestCase):
    def _make_col(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            """
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY,
                did INTEGER NOT NULL,
                queue INTEGER NOT NULL,
                ivl INTEGER NOT NULL,
                due INTEGER NOT NULL
            );
            CREATE TABLE revlog (
                id INTEGER PRIMARY KEY,
                cid INTEGER NOT NULL,
                ease INTEGER NOT NULL,
                type INTEGER NOT NULL,
                time INTEGER NOT NULL
            );
            """
        )
        # Decks: 1 = AnKing Step Deck, 2 = AnKing::Cardio, 3 = Spanish
        decks = _FakeDecks([(1, "AnKing Step Deck"), (2, "AnKing::Cardio"), (3, "Spanish")])

        # Cards: 101 mature in AnKing, 102 young in AnKing::Cardio, 103 suspended mature, 201 Spanish
        conn.executemany(
            "INSERT INTO cards (id, did, queue, ivl, due) VALUES (?, ?, ?, ?, ?)",
            [
                (101, 1, 2, 30, 50),   # mature, not due (today=10)
                (102, 2, 2, 12, 10),   # young, due today
                (103, 1, -1, 45, 5),   # suspended mature (must not count!)
                (104, 2, 1, 0, 0),     # learning card (counts as due now)
                (201, 3, 2, 60, 10),   # Spanish mature
            ],
        )

        # Reviews starting at t = 1_000_000 ms
        conn.executemany(
            "INSERT INTO revlog (id, cid, ease, type, time) VALUES (?, ?, ?, ?, ?)",
            [
                (999_000, 101, 3, 1, 5000),     # BEFORE challenge start (ignored)
                (1_000_100, 101, 3, 1, 6000),   # AnKing review: Good (correct)
                (1_000_200, 102, 1, 1, 8000),   # AnKing::Cardio review: Again (incorrect + lapse)
                (1_000_300, 102, 3, 2, 4000),   # Relearn step: Good (relearned lapse!)
                (1_000_400, 102, 4, 1, 3000),   # AnKing::Cardio review: Easy (correct)
                (1_000_500, 201, 3, 1, 9000),   # Spanish review (filtered out for AnKing)
            ],
        )
        return SimpleNamespace(
            db=conn,
            decks=decks,
            sched=SimpleNamespace(today=10, day_cutoff=2_000_000),
        )

    def test_anking_prefix_filtering_and_accuracy(self):
        col = self._make_col()
        prog = stats.evaluate_challenge(
            col,
            goal_type="reviews",
            goal_target=10,
            started_at_ms=1_000_000,
            deck_filter="AnKing",
        )
        # 3 passing reviews in AnKing + AnKing::Cardio (excludes Again, pre-start, and Spanish)
        self.assertEqual(prog.total_reviews, 3)
        self.assertAlmostEqual(prog.current_value, 3)
        self.assertAlmostEqual(prog.progress_ratio, 0.3)
        # type == 1 reviews only: 101 Good, 102 Again, 102 Easy => 2 correct / 1 incorrect
        self.assertEqual(prog.review_correct, 2)
        self.assertEqual(prog.review_incorrect, 1)
        self.assertEqual(prog.accuracy_pct, 67)
        # Card 102 lapsed (Again) and was later rated Good/Easy
        self.assertEqual(prog.relearned_lapses, 1)
        self.assertAlmostEqual(prog.study_minutes, (6000 + 8000 + 4000 + 3000) / 60000.0)

    def test_mature_and_due_counts(self):
        col = self._make_col()
        # Only card 101 is non-suspended mature in AnKing*
        self.assertEqual(stats.count_mature_cards(col, deck_filter="AnKing"), 1)
        # All non-suspended mature: 101 + 201 = 2
        self.assertEqual(stats.count_mature_cards(col, deck_filter=""), 2)
        # Due now in AnKing*: card 102 (queue=2, due<=10) and 104 (queue=1)
        self.assertEqual(stats.count_due_reviews_now(col, deck_filter="AnKing"), 2)

        prog = stats.evaluate_challenge(
            col,
            goal_type="mature_cards",
            goal_target=4,
            started_at_ms=1_000_000,
            deck_filter="AnKing",
            baseline_mature=0,
        )
        self.assertEqual(prog.current_value, 1)
        self.assertAlmostEqual(prog.progress_ratio, 0.25)

    def test_due_zero_days_goal(self):
        col = self._make_col()
        prog = stats.evaluate_challenge(
            col,
            goal_type="due_zero_days",
            goal_target=3,
            started_at_ms=1_000_000,
            deck_filter="AnKing",
            due_zero_dates=["2026-12-27", "2026-12-28", "2026-12-29"],
        )
        self.assertTrue(prog.is_complete)
        self.assertEqual(prog.progress_ratio, 1.0)


class TestStorageAndGallery(unittest.TestCase):
    def test_layout_prefs_and_reset(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            orig_uf = storage.user_files_dir
            storage.user_files_dir = lambda: td_path
            try:
                blob, hdr = seal_format.seal_challenge(
                    image_bytes=b"img-bytes-123",
                    goal_type="reviews",
                    goal_target=50,
                    deck_filter="AnKing",
                )
                seal_file = td_path / "tmp.ankiseal"
                seal_file.write_bytes(blob)

                _, rec = storage.import_seal_file(str(seal_file), baseline_mature=100)
                rec.due_zero_dates = ["2026-12-28"]
                rec.completed_at = 999
                storage.update_record(rec)

                # Update gallery prefs and card layout
                prefs = storage.update_gallery_prefs({"wall": "sage", "spotlight": False, "snap": True, "home_locked": True})
                self.assertEqual(prefs["wall"], "sage")
                self.assertFalse(prefs["spotlight"])
                self.assertTrue(prefs["snap"])
                self.assertTrue(prefs["home_locked"])
                self.assertFalse(storage.update_gallery_prefs({"home_locked": False})["home_locked"])
                self.assertEqual(prefs["text_font"], "sans")
                self.assertEqual(prefs["text_color"], "")

                # Plaque font and color validation & persistence
                prefs_txt = storage.update_gallery_prefs({"text_font": "editorial", "text_color": "#F5E6C8"})
                self.assertEqual(prefs_txt["text_font"], "editorial")
                self.assertEqual(prefs_txt["text_color"], "#f5e6c8")
                prefs_bad = storage.update_gallery_prefs({"text_font": "bogus", "text_color": "not-a-hex"})
                self.assertEqual(prefs_bad["text_font"], "editorial")
                self.assertEqual(prefs_bad["text_color"], "#f5e6c8")
                self.assertEqual(storage.update_gallery_prefs({"text_color": "auto"})["text_color"], "")

                updated = storage.update_record_layout(
                    hdr.challenge_id,
                    {"pos_x": 220, "pos_y": 140, "scale": 1.3, "rotation": -6, "frame_style": "walnut", "z_index": 5},
                )
                self.assertIsNotNone(updated)
                self.assertEqual(updated.frame_style, "walnut")
                self.assertAlmostEqual(updated.scale, 1.3)
                self.assertAlmostEqual(updated.rotation, -6.0)

                # Reset progress must NOT wipe layout or frame style
                reset_rec = storage.reset_challenge_progress(
                    hdr.challenge_id,
                    new_baseline_mature=250,
                    now_ms=123456789,
                )
                self.assertEqual(reset_rec.started_at_ms, 123456789)
                self.assertEqual(reset_rec.baseline_mature, 250)
                self.assertEqual(reset_rec.due_zero_dates, [])
                self.assertIsNone(reset_rec.completed_at)
                self.assertEqual(reset_rec.frame_style, "walnut")
                self.assertEqual(reset_rec.pos_x, 220.0)

                # Bulk layout update
                storage.update_bulk_layouts([{"id": hdr.challenge_id, "pos_x": 80, "pos_y": 90, "rotation": 0}])
                reloaded = storage.get_record(hdr.challenge_id)
                self.assertEqual(reloaded.pos_x, 80.0)
                self.assertEqual(reloaded.rotation, 0.0)

                # New textured walls and custom background image round-trip
                for wall in ("modern_gallery", "wood", "glass", "marble", "botanical"):
                    self.assertEqual(storage.update_gallery_prefs({"wall": wall})["wall"], wall)

                # All modern -> classic -> antique frames persist cleanly
                for frame in ("minimal", "shadowbox", "black", "chrome", "cream", "oak", "walnut", "brass", "gold", "mahogany"):
                    self.assertEqual(storage.update_record_layout(hdr.challenge_id, {"frame_style": frame}).frame_style, frame)

                storage.save_custom_bg(b"fake-bg-jpeg", mime="image/jpeg")
                self.assertEqual(storage.get_gallery_prefs()["wall"], "custom")
                self.assertTrue(storage.load_custom_bg_data_url().startswith("data:image/jpeg;base64,"))
                storage.clear_custom_bg()
                self.assertEqual(storage.load_custom_bg_data_url(), "")
                self.assertEqual(storage.get_gallery_prefs()["wall"], "charcoal")

                # Personal Seal drafts round-trip (save -> list -> load -> update -> delete)
                entry = storage.save_draft(
                    layer_png_bytes=b"\x89PNG-layer-1",
                    thumb_png_bytes=b"\x89PNG-thumb-1",
                    bg_color="#0047ff",
                    width=800,
                    height=800,
                    text_boxes=[{"text": "Hello", "size": 32, "color": "#111827"}],
                    title="My First Seal",
                )
                self.assertEqual(len(storage.list_drafts()), 1)
                loaded = storage.load_draft(entry["id"])
                self.assertEqual(loaded["title"], "My First Seal")
                self.assertEqual(loaded["bgColor"], "#0047ff")
                self.assertEqual(loaded["textBoxes"][0]["text"], "Hello")
                storage.delete_draft(entry["id"])
                self.assertEqual(storage.list_drafts(), [])

                # Hide/unhide on home page
                storage.set_challenge_hidden(hdr.challenge_id, True)
                self.assertTrue(storage.get_record(hdr.challenge_id).hidden_from_home)
                storage.unhide_all_home()
                self.assertFalse(storage.get_record(hdr.challenge_id).hidden_from_home)
            finally:
                storage.user_files_dir = orig_uf

    def test_only_active_challenge_progresses_and_multi_deck(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            orig_uf = storage.user_files_dir
            storage.user_files_dir = lambda: td_path
            try:
                conn = sqlite3.connect(":memory:")
                conn.executescript(
                    """
                    CREATE TABLE cards (id INTEGER PRIMARY KEY, did INTEGER, queue INTEGER, ivl INTEGER, due INTEGER);
                    CREATE TABLE revlog (id INTEGER PRIMARY KEY, cid INTEGER, ease INTEGER, type INTEGER, time INTEGER);
                    """
                )
                decks = _FakeDecks([(1, "AnKing Step Deck"), (2, "Spanish")])
                conn.executemany(
                    "INSERT INTO cards VALUES (?, ?, ?, ?, ?)",
                    [(10, 1, 2, 30, 5), (20, 2, 2, 5, 5)],
                )
                # 2 reviews at t=2000 (1 AnKing, 1 Spanish)
                conn.executemany(
                    "INSERT INTO revlog VALUES (?, ?, ?, ?, ?)",
                    [(2000, 10, 3, 1, 3000), (2100, 20, 3, 1, 3000)],
                )
                col = SimpleNamespace(db=conn, decks=decks, sched=SimpleNamespace(today=5, day_cutoff=9000))

                # Multi-deck filter counts both AnKing + Spanish
                both = stats.evaluate_challenge(
                    col, goal_type="reviews", goal_target=10, started_at_ms=1000, deck_filter=["AnKing", "Spanish"]
                )
                self.assertEqual(both.current_value, 2)

                # Create & import challenge A (active) then switch to B -> A banks & pauses!
                blob_a, hdr_a = seal_format.seal_challenge(image_bytes=b"imgA", goal_type="reviews", goal_target=10)
                blob_b, hdr_b = seal_format.seal_challenge(image_bytes=b"imgB", goal_type="reviews", goal_target=10)
                pa = td_path / "a.ankiseal"
                pb = td_path / "b.ankiseal"
                pa.write_bytes(blob_a)
                pb.write_bytes(blob_b)

                _, rec_a = storage.import_seal_file(str(pa), selected_decks=["AnKing"])
                rec_a.started_at_ms = 1000
                rec_a.tracking_started_ms = 1000
                storage.update_record(rec_a)

                # Switch active to B -> banks A's 1 AnKing review and pauses A
                _, rec_b = storage.import_seal_file(str(pb), selected_decks=["Spanish"], col=col)
                rec_a_after = storage.get_record(hdr_a.challenge_id)
                self.assertIsNone(rec_a_after.tracking_started_ms)
                self.assertEqual(rec_a_after.accumulated_reviews, 1)

                # Add new reviews after switch; A stays frozen at 1 while B advances
                future_ts = rec_b.tracking_started_ms + 1000
                conn.execute("INSERT INTO revlog VALUES (?, ?, ?, ?, ?)", (future_ts, 10, 3, 1, 2000))
                conn.execute("INSERT INTO revlog VALUES (?, ?, ?, ?, ?)", (future_ts + 1, 20, 3, 1, 2000))

                prog_a = stats.evaluate_challenge(
                    col,
                    goal_type="reviews",
                    goal_target=10,
                    started_at_ms=rec_a_after.tracking_started_ms,
                    deck_filter=rec_a_after.effective_decks(""),
                    accumulated_reviews=rec_a_after.accumulated_reviews,
                    is_tracking=False,
                )
                prog_b = stats.evaluate_challenge(
                    col,
                    goal_type="reviews",
                    goal_target=10,
                    started_at_ms=rec_b.tracking_started_ms,
                    deck_filter=rec_b.effective_decks(""),
                    accumulated_reviews=rec_b.accumulated_reviews,
                    is_tracking=True,
                )
                self.assertEqual(prog_a.current_value, 1)
                self.assertEqual(prog_b.current_value, 1)
            finally:
                storage.user_files_dir = orig_uf


class TestLinkShare(unittest.TestCase):
    def test_normalize_worker_url(self):
        self.assertEqual(
            link_share.normalize_worker_url("ankiseal.example.workers.dev/"),
            "https://ankiseal.example.workers.dev",
        )
        self.assertEqual(
            link_share.normalize_worker_url("https://ankiseal.example.workers.dev/sub/"),
            "https://ankiseal.example.workers.dev/sub",
        )
        with self.assertRaises(link_share.LinkShareError):
            link_share.normalize_worker_url("   ")

    def test_normalize_download_url_rewrites_share_landing_page(self):
        self.assertEqual(
            link_share.normalize_download_url("https://ankiseal.example.workers.dev/c/abc123"),
            "https://ankiseal.example.workers.dev/raw/abc123",
        )
        self.assertEqual(
            link_share.normalize_download_url("https://ankiseal.example.workers.dev/raw/xyz789"),
            "https://ankiseal.example.workers.dev/raw/xyz789",
        )
        with self.assertRaises(link_share.LinkShareError):
            link_share.normalize_download_url("ftp://example.com/file.ankiseal")
        with self.assertRaises(link_share.LinkShareError):
            link_share.normalize_download_url("")

    def test_extract_url_and_format_share_message(self):
        msg = link_share.format_share_message(
            "https://ankiseal-share.black8sheep.workers.dev/c/abc123",
            sender="Maya",
            hint="Finish 150 cards!",
            goal_label="150 reviews",
        )
        self.assertIn("AnkiSeal", msg)
        self.assertIn("Maya", msg)
        self.assertIn("Finish 150 cards!", msg)
        self.assertEqual(
            link_share.extract_share_url(msg),
            "https://ankiseal-share.black8sheep.workers.dev/c/abc123",
        )
        self.assertEqual(
            link_share.normalize_download_url(msg),
            "https://ankiseal-share.black8sheep.workers.dev/raw/abc123",
        )


if __name__ == "__main__":
    unittest.main()

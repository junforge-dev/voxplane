"""Check a synthetic, single-loader experiment independently of the GUI process."""
from collections import Counter
from itertools import pairwise
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent / 'manual'))
from benchmark_windows_reader import MODES, orders, frame_streams, path_query


class Loader:
    """The same path-opening protocol as the large indexed read."""
    def read_frame(self, instance_path, frame_index=None, *, expected_instance=None):
        with instance_path.open("rb") as stream:
            if expected_instance == "fail":
                raise ValueError("Synthetic failure")
            return stream, stream.read(2)


class Experiments(unittest.TestCase):
    def test_query_uses_current_path_and_restores_query_after_failure(self):
        from types import SimpleNamespace
        original = lambda path: "normal"
        module = SimpleNamespace(_windows_path_stat=original)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "file.dcm"
            target.write_bytes(b"initial")
            with path_query(module, False):
                self.assertIs(module._windows_path_stat, original)
            with self.assertRaises(FileNotFoundError):
                with path_query(module, True):
                    self.assertEqual(module._windows_path_stat(target).st_size, 7)
                    second = Path(directory) / "new.dcm"
                    second.write_bytes(b"replacement")
                    second.replace(target)
                    self.assertEqual(module._windows_path_stat(target).st_size, 11)
                    target.unlink()
                    module._windows_path_stat(target)
            self.assertIs(module._windows_path_stat, original)

    def test_scanner_resolved_spelling_still_instruments_the_original_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "input").mkdir()
            supplied = root / "input" / ".." / "target.dcm"
            supplied.write_bytes(b"ab")
            scanned = supplied.resolve(strict=True)
            self.assertNotEqual(supplied, scanned)
            with frame_streams(Loader, supplied, "normal") as report:
                reader, pixels = Loader().read_frame(scanned)
                self.assertTrue(reader.closed)
                self.assertEqual(pixels, b"ab")
            self.assertEqual(report["reads"], 1)

    def test_order_balances_positions_and_predecessors(self):
        layout = list(orders(4))
        self.assertEqual(len(layout), 16)
        self.assertTrue(all(set(row) == set(MODES) for row in layout))
        for pos in range(4):
            self.assertEqual(Counter(row[pos] for row in layout), Counter({name: 4 for name in MODES}))
        pairs = Counter(pair for row in layout for pair in pairwise(row))
        self.assertEqual(pairs, Counter({(x, y): 4 for x in MODES for y in MODES if x != y}))

    def test_close_on_success_and_failure_and_no_peer_interception(self):
        before = Loader.read_frame
        with tempfile.TemporaryDirectory() as folder:
            source, other = [Path(folder) / name for name in ("target.dcm", "other.dcm")]
            source.write_bytes(b"abcd")
            other.write_bytes(b"efgh")
            for mode in MODES:
                loaded = []
                def open_for_test(path, requested):
                    self.assertEqual(requested, mode)
                    self.assertEqual(path, source)
                    loaded.append(Path(path).open("rb"))
                    return loaded[-1]
                with self.subTest(mode=mode):
                    with self.assertRaisesRegex(ValueError, "Synthetic failure"):
                        with frame_streams(Loader, source, mode, opener=open_for_test) as report:
                            reader = Loader()
                            for index in range(3):
                                s, data = reader.read_frame(source, index)
                                self.assertEqual(data, b"ab")
                                self.assertEqual(s.closed, mode != "kept")
                            peer, data = reader.read_frame(other)
                            self.assertEqual(data, b"ef")
                            self.assertTrue(peer.closed)
                            self.assertEqual(len(loaded), 1 if mode == "kept" else 3)
                            reader.read_frame(source, expected_instance="fail")
                    self.assertTrue(all(stream.closed for stream in loaded))
                    self.assertEqual(report["reads"], 4)
                    self.assertEqual(len(report["close_ms"]), 1 if mode == "kept" else 4)
                    self.assertEqual(len(report["open_ms"]), len(report["close_ms"]))
                    self.assertIs(Loader.read_frame, before)

    @unittest.skipUnless(os.name == "nt", "Uses the real Windows file sharing options")
    def test_live_path_replacement_changes_the_observed_identity(self):
        from isotome_core.source_identity import file_revision
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mode in MODES:
                path = root / f"capture-{mode}.dcm"
                path.write_bytes(b"original")
                alternate = path.with_suffix(".bak")
                with frame_streams(Loader, path, mode):
                    loader = Loader()
                    first, _ = loader.read_frame(path)
                    path.rename(alternate)
                    path.write_bytes(b"restored")
                    if mode == "kept":
                        self.assertFalse(first.closed)
                        with self.assertRaises(ValueError):
                            file_revision(path, stream=first)
                    else:
                        self.assertTrue(first.closed)
                self.assertTrue(first.closed)
                alternate.unlink()
                path.unlink()


if __name__ == "__main__":
    unittest.main()

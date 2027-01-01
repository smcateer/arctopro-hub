"""Hardware-independent tests using a simulated configuration transport."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "em06", Path(__file__).resolve().parents[1] / "em06-config.py"
)
em06 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(em06)


class FakeTransport:
    def __init__(self):
        self.profile_id = 2
        self.tables = {p: bytearray(256) for p in range(4)}
        for table in self.tables.values():
            for addr in em06.SLOTS:
                table[addr:addr + 4] = bytes.fromhex("00 00 00 55")
        self.writes = []
        self.drop_next_write_echo = False
        self.ignore_next_write = False

    def request(self, op, addr=0, length=0, data=b"", reply_length=None, **kwargs):
        if op == 3:
            return b"\x01"
        if op == 0x0E:
            return bytes([self.profile_id])
        if op == 0x0F:
            self.profile_id = data[0]
            return data
        table = self.tables[self.profile_id]
        if op == 8:
            return bytes(table[addr:addr + length])
        if op == 7:
            self.writes.append((self.profile_id, addr, data))
            if self.ignore_next_write:
                self.ignore_next_write = False
                raise TimeoutError("mock ignored write")
            table[addr:addr + length] = data
            if self.drop_next_write_echo:
                self.drop_next_write_echo = False
                raise TimeoutError("mock dropped write echo")
            return data
        raise AssertionError(f"unexpected command {op:#x}")


@contextlib.contextmanager
def temporary_cwd():
    original = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            yield
        finally:
            os.chdir(original)


class ProtocolTests(unittest.TestCase):
    def test_known_wire_packets(self):
        self.assertEqual(
            em06.packet(7, 0x68, 4, em06.assignment(6)).hex(" "),
            "08 07 00 00 68 04 01 20 00 34 00 00 00 00 00 00 85",
        )
        self.assertEqual(
            em06.packet(3).hex(" "),
            "08 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 4a",
        )
        self.assertEqual(
            em06.packet(0x0F, 0, 1, b"\x02").hex(" "),
            "08 0f 00 00 00 01 02 00 00 00 00 00 00 00 00 00 3b",
        )

    def test_all_button_records(self):
        expected = ["01 01 00 53", "01 02 00 52", "01 04 00 50",
                    "01 08 00 4c", "01 10 00 44", "01 20 00 34",
                    "01 40 00 14", "01 80 00 d4"]
        self.assertEqual([em06.assignment(n).hex(" ") for n in range(1, 9)], expected)
        for n in range(1, 9):
            self.assertTrue(em06.valid_record(em06.assignment(n)))
        with self.assertRaises(ValueError):
            em06.assignment(9)

    def test_mapping(self):
        self.assertEqual([(key, button) for key, _, button in em06.MAP],
                         list(zip([f"M{i}" for i in range(8)], [6, 5, 4, 7, 2, 3, 1, 8])))
        self.assertEqual({button for _, _, button in em06.MAP}, set(range(1, 9)))
        self.assertEqual(len(em06.SLOTS), 8)

    def test_print_map_uses_only_m_identifiers(self):
        baseline = {addr: em06.assignment(1) for addr in em06.SLOTS}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            em06.print_map(baseline, em06.assignment_table())
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[1].split(), ["Key", "Address", "Current", "record", "Current", "action", "Target"])
        self.assertEqual([line.split()[0] for line in lines[2:10]], [f"M{i}" for i in range(8)])
        self.assertIn("M0   0x0068", lines[2])
        self.assertNotIn("DPI", out.getvalue())

    def test_swap_changes_only_two_known_records_and_restores(self):
        normal = em06.assignment_table()
        swapped = em06.setup_records(normal, True)
        self.assertEqual({a for a in normal if normal[a] != swapped[a]}, {0x80, 0x74})
        self.assertEqual(swapped[0x80], em06.assignment(8))
        self.assertEqual(swapped[0x74], em06.assignment(7))
        self.assertEqual(em06.setup_records(swapped, True), swapped)
        with self.assertRaises(em06.ProtocolError):
            em06.setup_records({**normal, 0x60: em06.assignment(2)}, True)
        transport = FakeTransport()
        device = em06.EM06(transport)
        with contextlib.redirect_stdout(io.StringIO()):
            em06.apply(device, normal, 2)
            transport.writes.clear()
            em06.apply(device, swapped, 2)
            self.assertEqual(em06.snapshot(device)[2], swapped)
            self.assertEqual({addr for _, addr, _ in transport.writes}, {0x80, 0x74})
            self.assertEqual(len(transport.writes), 2)
            transport.writes.clear()
            em06.apply(device, em06.setup_records(swapped), 2)
        self.assertEqual(em06.snapshot(device)[2], normal)
        self.assertEqual(len(transport.writes), 2)

    def test_swap_conflict_pairs_and_expected_masks(self):
        pairs = em06.chord_pairs(conflicts=True, both_orders=True)
        self.assertEqual(len(pairs), 8)
        self.assertEqual(set(pairs), {(a, b) for pair in [("M0", "M3"), ("M0", "M7"),
                            ("M5", "M3"), ("M5", "M7")] for a, b in (pair, pair[::-1])})
        expected = {("M0", "M3"): 0xa0, ("M0", "M7"): 0x60,
                    ("M3", "M5"): 0x84, ("M5", "M7"): 0x44}
        for (a, b), mask in expected.items():
            self.assertEqual(em06.chord_steps(a, b, True)[1][1], mask)
            self.assertEqual(em06.chord_steps(b, a, True)[1][1], mask)
        with self.assertRaises(ValueError):
            em06.chord_pairs(["M0", "M3"], conflicts=True)
        reports = iter(bytes([1, mask, 0, 0, 0, 0, 0, 0]) for mask in (0x20, 0xa0, 0x80, 0))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(em06.run_chord_pairs([("M0", "M3")],
                lambda deadline: next(reports), lambda kind, **fields: None,
                lambda: self.fail("Unexpected recovery"), swap_m3_m7=True), 0)

    def test_standard_button_mapping_targets_four_distinct_bits(self):
        normal = em06.assignment_table()
        standard = em06.setup_records(normal, standard_buttons=True)
        self.assertEqual({a for a in normal if normal[a] != standard[a]}, {0x68, 0x80, 0x74})
        self.assertEqual({key: button for key, _, button in em06.button_map(standard_buttons=True)},
                         {"M0": 4, "M1": 5, "M2": 4, "M3": 5, "M4": 2,
                          "M5": 3, "M6": 1, "M7": 2})
        self.assertEqual(em06.chord_pairs(standard_buttons=True),
                         em06.chord_pairs(both_orders=True, conflicts=True))
        masks = {("M0", "M3"): 0x18, ("M0", "M7"): 0x0a,
                 ("M3", "M5"): 0x14, ("M5", "M7"): 0x06}
        for (a, b), mask in masks.items():
            self.assertEqual(em06.chord_steps(a, b, standard_buttons=True)[1][1], mask)
            self.assertEqual(em06.chord_steps(b, a, standard_buttons=True)[1][1], mask)
        with self.assertRaises(ValueError):
            em06.chord_steps("M0", "M2", standard_buttons=True)
        with self.assertRaises(ValueError):
            em06.button_map(True, True)
        with self.assertRaises(em06.ProtocolError):
            em06.setup_records(em06.assignment_table(True), standard_buttons=True)
        transport = FakeTransport()
        device = em06.EM06(transport)
        with contextlib.redirect_stdout(io.StringIO()):
            em06.apply(device, normal, 2)
            transport.writes.clear()
            em06.apply(device, standard, 2)
            self.assertEqual(em06.snapshot(device)[2], standard)
            self.assertEqual({a for _, a, _ in transport.writes}, {0x68, 0x80, 0x74})
            self.assertEqual(len(transport.writes), 3)
            transport.writes.clear()
            em06.apply(device, normal, 2)
        self.assertEqual(em06.snapshot(device)[2], normal)
        self.assertEqual(len(transport.writes), 3)

    def test_usb_mouse_interface_selects_mouse_not_keyboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, desc in [("hidraw3", bytes.fromhex("05 01 09 06 a1 01")),
                               ("hidraw5", em06.MOUSE_COLLECTION + em06.CONFIG_COLLECTION),
                               ("hidraw6", em06.MOUSE_COLLECTION)]:
                directory = root / name / "device"
                directory.mkdir(parents=True)
                hid_id = em06.BT_ID if name == "hidraw6" else em06.USB_ID
                (directory / "uevent").write_text(f"HID_ID={hid_id}\n")
                (directory / "report_descriptor").write_bytes(desc)
            def fake_path(path):
                return root if path == "/sys/class/hidraw" else Path(path)
            with patch.object(em06, "Path", side_effect=fake_path):
                self.assertEqual(em06.input_device(usb=True), Path("/dev/hidraw5"))
                self.assertEqual(em06.input_device(), Path("/dev/hidraw6"))
                self.assertEqual(em06.unique_device(em06.USB_ID, configuration=True), Path("/dev/hidraw5"))

    def test_chord_pair_generation_and_masks(self):
        self.assertEqual(len(em06.chord_pairs()), 28)
        self.assertEqual(len(em06.chord_pairs(both_orders=True)), 56)
        self.assertEqual(em06.chord_pairs(["M0", "M7"], True),
                         [("M0", "M7"), ("M7", "M0")])
        self.assertEqual([mask for _, mask in em06.chord_steps("M0", "M7")],
                         [0x20, 0xa0, 0x80, 0])
        with self.assertRaises(ValueError):
            em06.chord_pairs(["M0", "M0"])

    def test_chord_transition_checks(self):
        report = lambda mask: bytes([1, mask, 0, 0, 0, 0, 0, 0])
        def evaluate(packets, previous, expected):
            source = iter(packets)
            observed = []
            result = em06.await_transition(
                lambda deadline: next(source, None), previous, expected, observed.append)
            return result, observed
        (ok, _), observed = evaluate([report(0x20), report(0xa0)], 0x20, 0xa0)
        self.assertTrue(ok)
        self.assertEqual(observed, [report(0x20), report(0xa0)])
        (ok, reason), _ = evaluate([report(0x80)], 0x20, 0xa0)
        self.assertFalse(ok)
        self.assertIn("unexpected", reason)
        (ok, reason), _ = evaluate([report(0x20)], 0x20, 0xa0)
        self.assertFalse(ok)
        self.assertIn("timed out", reason)
        (ok, _), _ = evaluate([report(0)], 0x80, 0)
        self.assertTrue(ok)

    def test_chord_suite_continues_after_unexpected_transition_and_timeout(self):
        pairs = [("M0", "M3"), ("M0", "M7"), ("M1", "M3"), ("M1", "M2")]
        states = iter([0x20, 0x40,                 # unexpected state
                       0x20, 0xa0, 0x80, 0,       # pass
                       0x10, None,                 # timeout
                       0x10, 0x18, 0x08, 0])      # pass
        events = []
        def read_report(deadline):
            state = next(states)
            return None if state is None else bytes([1, state, 0, 0, 0, 0, 0, 0])
        def log(kind, **fields):
            events.append((kind, fields))
        def recover():
            log("recovered")
            return False
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = em06.run_chord_pairs(pairs, read_report, log, recover)
        self.assertEqual(status, 1)
        self.assertEqual([e[1]["index"] for e in events if e[0] == "pair"], [1, 2, 3, 4])
        self.assertEqual([e[0] for e in events if e[0] in ("failed", "recovered", "pair_pass")],
                         ["failed", "recovered", "pair_pass", "failed", "recovered", "pair_pass"])
        summary = events[-1][1]
        self.assertEqual(events[-1][0], "complete")
        self.assertEqual((summary["passed"], summary["failed"], summary["total"]), (2, 2, 4))
        self.assertIn("unexpected", summary["failures"][0]["reason"])
        self.assertIn("timed out", summary["failures"][1]["reason"])
        self.assertIn("2/4 passed, 2 failed", out.getvalue())

    def test_chord_suite_all_pass(self):
        reports = iter(bytes([1, mask, 0, 0, 0, 0, 0, 0]) for mask in (0x20, 0xa0, 0x80, 0))
        events = []
        with contextlib.redirect_stdout(io.StringIO()):
            status = em06.run_chord_pairs([("M0", "M7")], lambda deadline: next(reports),
                                          lambda kind, **fields: events.append((kind, fields)),
                                          lambda: self.fail("Unexpected recovery"))
        self.assertEqual(status, 0)
        self.assertEqual(events[-1], ("complete", dict(passed=1, failed=0, total=1, failures=[],
                                                       retries=0, passed_after_retry=0)))

    def test_chord_suite_retry_restarts_pair_and_retains_failed_attempts(self):
        pairs = [("M0", "M7"), ("M1", "M2")]
        states = iter([0x20, 0x80,             # wrong chord
                       0x20, None,             # timeout on retry
                       0x20, 0xa0, 0x80, 0,   # second retry passes
                       0x10, 0x18, 0x08, 0])  # next pair passes
        def read_report(deadline):
            state = next(states)
            return None if state is None else bytes([1, state, 0, 0, 0, 0, 0, 0])
        events = []
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = em06.run_chord_pairs(pairs, read_report,
                                          lambda kind, **fields: events.append((kind, fields)),
                                          lambda: True)
        self.assertEqual(status, 0)
        self.assertEqual([(e[1]["index"], e[1]["attempt"]) for e in events if e[0] == "pair"],
                         [(1, 1), (1, 2), (1, 3), (2, 1)])
        self.assertEqual([e[1]["attempt"] for e in events if e[0] == "failed"], [1, 2])
        self.assertEqual([e[1]["retry"] for e in events if e[0] == "decision"], [True, True])
        self.assertEqual(events[-1], ("complete", dict(passed=2, failed=0, total=2, failures=[],
                                                       retries=2, passed_after_retry=1)))
        self.assertIn("PASS (attempt 3)", out.getvalue())

    def test_retry_prompt(self):
        with contextlib.redirect_stdout(io.StringIO()), patch("builtins.input", side_effect=["oops", "R"]):
            self.assertTrue(em06.retry_prompt())
        with patch("builtins.input", return_value=""):
            self.assertFalse(em06.retry_prompt())

    def test_individual_mapping_can_retry_timeout(self):
        # No reports queued at the start of either attempt, then timeout / pass.
        states = [None, 0x20, 0]
        def ready(read, write, errors, timeout):
            if timeout == 0:
                return [], [], []
            if states[0] is None:
                states.pop(0)
                return [], [], []
            return read, [], []
        def read_report(fd, size):
            return bytes([1, states.pop(0), 0, 0, 0, 0, 0, 0])
        with (patch.object(em06, "MAP", em06.MAP[:1]),
              patch.object(em06, "unique_device", return_value="/dev/hidraw0"),
              patch.object(em06.os, "open", return_value=3),
              patch.object(em06.os, "close"),
              patch.object(em06.os, "read", side_effect=read_report),
              patch.object(em06.select, "select", side_effect=ready),
              patch.object(em06, "retry_prompt", return_value=True) as retry,
              contextlib.redirect_stdout(io.StringIO()) as out):
            self.assertEqual(em06.verify(), 0)
        retry.assert_called_once()
        self.assertIn("PASS (attempt 2)", out.getvalue())
        self.assertIn("Press/release M0: expect 00100000", out.getvalue())

    def test_profile_prompt(self):
        with patch("builtins.input", return_value="3"):
            self.assertEqual(em06.choose_profile(2), 2)
        with patch("builtins.input", return_value="1"):
            self.assertEqual(em06.choose_profile(2), 0)
        with patch("builtins.input", return_value="4"):
            self.assertEqual(em06.choose_profile(2), 3)
        with patch("builtins.input", return_value=""):
            self.assertEqual(em06.choose_profile(3), 3)

    def test_zero_based_wire_profile_ids(self):
        transport = FakeTransport()
        device = em06.EM06(transport)
        self.assertEqual(em06.profile_label(device.profile()), "3 (device ID 2)")
        device.activate_profile(0)
        self.assertEqual(device.profile(), 0)
        device.activate_profile(3)
        self.assertEqual(device.profile(), 3)
        with self.assertRaises(em06.ProtocolError):
            device.activate_profile(4)
        self.assertEqual(device.profile(), 3)
        transport.profile_id = 4
        with self.assertRaises(em06.ProtocolError):
            device.profile()

    def test_backup_versions_preserve_wire_profile_id(self):
        device = em06.EM06(FakeTransport())
        profile, table, records = em06.snapshot(device)
        self.assertEqual(profile, 2)
        with temporary_cwd():
            backup = em06.save_backup(profile, table, records)
            self.assertTrue(backup.name.endswith("em06-profile-3.json"))
            data = json.loads(backup.read_text())
            self.assertEqual((data["format"], data["profile"], data["profile_id"]),
                             ("em06-config-v2", 3, 2))
            self.assertEqual(em06.backup_profile_id(data), 2)
            self.assertEqual(em06.load_backup(backup, 2), records)
            with self.assertRaises(em06.ProtocolError):
                em06.load_backup(backup, 1)
            with self.assertRaises(em06.ProtocolError):
                em06.backup_profile_id({**data, "profile": 2})
            legacy = {**data, "format": "em06-config-v1", "profile": 2}
            legacy.pop("profile_id")
            legacy_path = Path("legacy.json")
            legacy_path.write_text(json.dumps(legacy))
            self.assertEqual(em06.backup_profile_id(legacy), 2)
            self.assertEqual(em06.load_backup(legacy_path, 2), records)
            with self.assertRaises(em06.ProtocolError):
                em06.load_backup(legacy_path, 1)
            with self.assertRaises(em06.ProtocolError):
                em06.backup_profile_id({**legacy, "profile": 4})

    def test_backup_setup_restore_and_profile_isolation(self):
        transport = FakeTransport()
        device = em06.EM06(transport)
        old_profile_2 = bytes(transport.tables[2])
        device.activate_profile(3)
        self.assertEqual(device.profile(), 3)
        profile, table, records = em06.snapshot(device)
        desired = {a: em06.assignment(b) for _, a, b in em06.MAP}
        with temporary_cwd():
            backup = em06.save_backup(profile, table, records)
            em06.apply(device, desired, profile)
            self.assertEqual(em06.snapshot(device)[2], desired)
            self.assertTrue(all(p == 3 for p, _, _ in transport.writes))
            self.assertEqual(bytes(transport.tables[2]), old_profile_2)
            self.assertEqual(em06.load_backup(backup, profile), records)
            with self.assertRaises(em06.ProtocolError):
                em06.load_backup(backup, 2)
            em06.apply(device, records, profile)
            self.assertEqual(em06.snapshot(device)[2], records)
            self.assertEqual(bytes(transport.tables[2]), old_profile_2)

    def test_missing_ack_uses_readback(self):
        transport = FakeTransport()
        transport.drop_next_write_echo = True
        device = em06.EM06(transport)
        device.write_slot(0x68, em06.assignment(6), 2)
        self.assertEqual(device.read_slot(0x68), em06.assignment(6))
        self.assertEqual(len(transport.writes), 1)

    def test_failed_write_is_retried_after_unchanged_readback(self):
        transport = FakeTransport()
        transport.ignore_next_write = True
        device = em06.EM06(transport)
        device.write_slot(0x68, em06.assignment(6), 2)
        self.assertEqual(device.read_slot(0x68), em06.assignment(6))
        self.assertEqual(len(transport.writes), 2)

    def test_refuse_outside_allowlist_invalid_record_and_wrong_profile(self):
        transport = FakeTransport()
        device = em06.EM06(transport)
        with self.assertRaises(em06.ProtocolError):
            device.write_slot(0x78, em06.assignment(6), 2)
        with self.assertRaises(em06.ProtocolError):
            device.write_slot(0x68, b"\x01\x20\x00\x00", 2)
        with self.assertRaises(em06.ProtocolError):
            device.write_slot(0x68, em06.assignment(6), 3)
        self.assertEqual(transport.writes, [])


if __name__ == "__main__":
    unittest.main()

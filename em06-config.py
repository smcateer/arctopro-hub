#!/usr/bin/env python3
"""Experimental ProtoArc EM06 configuration tool, using Linux hidraw.

Only the eight candidate physical-button records are written. No firmware,
pairing, DPI settings or macro storage is modified. Close ProtoArc Hub first.
"""
import argparse
import datetime as dt
import json
from itertools import combinations
import os
from pathlib import Path
import select
import sys
import time

USB_ID = "0003:0000260D:00001254"
BT_ID = "0005:000025A7:0000FA67"
# Exact vendor report collection from the observed USB descriptor.
CONFIG_COLLECTION = bytes.fromhex("06 02 ff 09 02 a1 01 85 08")
# Mouse collection prefix from both captured USB and Bluetooth descriptors.
# ID 1, five button bits plus three padding bits, followed by movement fields.
MOUSE_COLLECTION = bytes.fromhex("05 01 09 02 a1 01 85 01 09 01 a1 00 "
                                 "05 09 19 01 29 05 15 00 25 01 95 05 75 01 81 02 95 01 75 03 81 01")
REPORT_ID = 8
PROFILE_IDS = range(4)  # Wire identifiers 0–3; Hub labels 1–4.
# Physical addresses verified in an end-to-end USB setup / Bluetooth input test.
# Keep the readback and verification checks for other devices and revisions.
# Preserve ordinary pointer behaviour when used without the Kyria dongle.
# Assign undocumented bits only to the three remaining physical switches.
# Unmarked switches are identified only by their M0–M7 addresses.
MAP = [
    ("M0", 0x68, 6),
    ("M1", 0x70, 5),
    ("M2", 0x6c, 4),
    ("M3", 0x80, 7),
    ("M4", 0x64, 2),
    ("M5", 0x8c, 3),
    ("M6", 0x60, 1),
    ("M7", 0x74, 8),
]
SLOTS = {a for _, a, _ in MAP}

class ProtocolError(RuntimeError):
    pass

def profile_label(profile_id):
    if type(profile_id) is not int or profile_id not in PROFILE_IDS:
        raise ProtocolError(f"Unrecognised profile identifier: {profile_id!r}")
    return f"{profile_id + 1} (device ID {profile_id})"

def find_devices(hid_id, configuration=False, mouse_input=False):
    found = []
    for p in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            u = (p / "device/uevent").read_text()
            if f"HID_ID={hid_id}" not in u.splitlines():
                continue
            if configuration and CONFIG_COLLECTION not in (
                    p / "device/report_descriptor").read_bytes():
                continue
            if mouse_input and MOUSE_COLLECTION not in (
                    p / "device/report_descriptor").read_bytes():
                continue
            found.append(Path("/dev") / p.name)
        except OSError:
            continue
    return found

def unique_device(hid_id, configuration=False, mouse_input=False):
    found = find_devices(hid_id, configuration, mouse_input)
    if not found:
        raise ProtocolError(
            "EM06 USB configuration interface not found. Connect via USB-C "
            "or its 2.4 GHz receiver." if configuration else
            "EM06 USB mouse interface not found. Connect its receiver or USB cable."
            if hid_id == USB_ID else
            "Bluetooth EM06 not found. Connect it directly to Ubuntu via Bluetooth.")
    if len(found) != 1:
        raise ProtocolError(f"Multiple matching devices: {found}. Disconnect extras.")
    return found[0]

def input_device(usb=False):
    return unique_device(USB_ID if usb else BT_ID, mouse_input=True)

def packet(op, address=0, length=0, data=b""):
    if not (0 <= address < 2**24 and 0 <= length <= 10):
        raise ValueError("Invalid address or length")
    if len(data) > 10 or (data and len(data) != length):
        raise ValueError("Invalid payload length")
    p = bytearray(16)
    p[0] = op
    p[1:4] = address.to_bytes(3, "big")
    p[4] = length
    p[5:5+len(data)] = data
    p[15] = (0x4d - sum(p)) & 0xff
    return bytes([REPORT_ID]) + p

def assignment(button):
    if not 1 <= button <= 8:
        raise ValueError("Mouse button must be 1–8")
    r = bytes([1, 1 << (button - 1), 0])
    return r + bytes([(0x55 - sum(r)) & 0xff])

def button_map(swap_m3_m7=False, standard_buttons=False):
    """Keep M-addresses fixed; select the diagnostic HID assignments."""
    if swap_m3_m7 and standard_buttons:
        raise ValueError("Choose only one diagnostic mapping")
    # Four distinct standard bits for the conflicts. Deliberate duplicates
    # outside the focused test preserve M1–M2 and M4–M6 for normal clicking.
    swaps = ({"M0": 4, "M3": 5, "M7": 2} if standard_buttons else
             {"M3": 8, "M7": 7} if swap_m3_m7 else {})
    return [(key, addr, swaps.get(key, button)) for key, addr, button in MAP]

def assignment_table(swap_m3_m7=False, standard_buttons=False):
    return {addr: assignment(button) for _, addr, button in button_map(swap_m3_m7, standard_buttons)}

def setup_records(current, swap_m3_m7=False, standard_buttons=False):
    desired = assignment_table(swap_m3_m7, standard_buttons)
    if (swap_m3_m7 or standard_buttons) and current not in (assignment_table(), desired):
        raise ProtocolError("Diagnostic experiment requires the normal eight-button mapping first. "
                            "Run ordinary setup, or restore the correct backup.")
    return desired

def print_diagnostic_mapping(swap_m3_m7=False, standard_buttons=False):
    if swap_m3_m7:
        print("Diagnostic mapping: M3=B8, M7=B7.")
    if standard_buttons:
        print("Diagnostic mapping: M0=B4, M3=B5, M5=B3, M7=B2.")
        print("Some other keys share these assignments. Do not hold them during the tests.")

def valid_record(record):
    return len(record) == 4 and sum(record) % 256 == 0x55

class HidTransport:
    def __init__(self, dev, debug=False):
        self.dev = dev
        self.debug = debug
        self.fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
    def close(self):
        os.close(self.fd)
    def request(self, op, addr=0, length=0, data=b"",
                reply_length=None, timeout=1.5):
        expected = length if reply_length is None else reply_length
        payload = packet(op, addr, length, data)
        # Drop stale queued traffic; bounded so continuous mouse movement can't hang us.
        for _ in range(128):
            try:
                os.read(self.fd, 256)
            except BlockingIOError:
                break
        if self.debug:
            print("TX", payload.hex(" "), file=sys.stderr)
        n = os.write(self.fd, payload)
        if n != len(payload):
            raise ProtocolError(f"Short HID write: {n}/{len(payload)}")
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                raise TimeoutError(f"No response to 0x{op:02x} at 0x{addr:04x}")
            try:
                raw = os.read(self.fd, 256)
            except BlockingIOError:
                continue
            if not raw:
                raise ProtocolError("Device disconnected")
            if len(raw) != 17 or raw[0] != REPORT_ID:
                continue
            if self.debug:
                print("RX", raw.hex(" "), file=sys.stderr)
            b = raw[1:]
            if sum(b) % 256 != 0x4d:
                continue
            if (b[0] == op and int.from_bytes(b[1:4], "big") == addr
                    and b[4] == expected):
                return b[5:5+expected]

class EM06:
    def __init__(self, transport):
        self.t = transport
    def query(self, *args, **kwargs):
        # Read-only commands may be retried; writes are handled separately.
        for attempt in range(3):
            try:
                return self.t.request(*args, **kwargs)
            except TimeoutError:
                if attempt == 2:
                    raise
                time.sleep(0.15)
    def online(self):
        r = self.query(3, reply_length=1)
        if r != b"\x01":
            raise ProtocolError(f"EM06 is not reporting online (status {r.hex()}).")
    def profile(self):
        r = self.query(0x0e, reply_length=1)
        if len(r) != 1 or r[0] not in PROFILE_IDS:
            raise ProtocolError(f"Unrecognised active profile: {r.hex()}")
        return r[0]
    def activate_profile(self, target):
        # Internal callers always use the raw device identifier.
        profile_label(target)
        for attempt in range(3):
            self.online()
            if self.profile() == target:
                return
            try:
                ack = self.t.request(0x0f, 0, 1, bytes([target]))
                if ack != bytes([target]):
                    raise ProtocolError(f"Unexpected profile selection echo: {ack.hex()}")
            except TimeoutError:
                print("Profile selection echo missing; checking active profile",
                      file=sys.stderr)
            if self.profile() == target:
                return
            if attempt < 2:
                time.sleep(0.2)
        raise ProtocolError(f"Could not confirm profile {target} activation")

    def read_table(self):
        return b"".join(self.query(8, a, min(10, 256-a))
                        for a in range(0, 256, 10))
    def read_slot(self, addr):
        # Read the same 10-byte blocks used by Hub, even if a slot spans blocks.
        start = (addr // 10) * 10
        data = self.query(8, start, 10)
        off = addr - start
        if off + 4 > 10:
            data += self.query(8, start + 10, 10)
        r = data[off:off+4]
        if not valid_record(r):
            raise ProtocolError(f"Invalid record checksum at 0x{addr:04x}: {r.hex(' ')}")
        return r
    def write_slot(self, addr, record, profile):
        profile_label(profile)
        if addr not in SLOTS or not valid_record(record):
            raise ProtocolError("Refusing write outside allowlisted slots or bad checksum")
        for attempt in range(3):
            self.online()
            if self.profile() != profile:
                raise ProtocolError("Active profile changed; stopping before further writes")
            before = self.read_slot(addr)
            if before == record:
                return
            # Hub does an online query immediately before configuration writes.
            self.online()
            try:
                ack = self.t.request(7, addr, 4, record)
                if ack != record:
                    raise ProtocolError(f"Unexpected write echo at 0x{addr:04x}")
            except TimeoutError:
                # An absent echo does not prove a write failed. Read back first.
                print(f"Write echo missing at 0x{addr:04x}; checking readback",
                      file=sys.stderr)
            if self.profile() != profile:
                raise ProtocolError("Active profile changed during write; stopping")
            after = self.read_slot(addr)
            if after == record:
                return
            if after != before:
                raise ProtocolError(f"Unexpected changed record at 0x{addr:04x}: {after.hex(' ')}")
            if attempt == 2:
                raise ProtocolError(f"Write not confirmed at 0x{addr:04x}")
            time.sleep(0.2)

def table_records(table):
    if len(table) != 256:
        raise ProtocolError("Incomplete profile table")
    records = {a: table[a:a+4] for a in SLOTS}
    for a, r in records.items():
        if not valid_record(r):
            raise ProtocolError(f"Invalid configuration record at 0x{a:04x}: {r.hex(' ')}")
    return records

def describe(r):
    if r[0] == 1 and r[2] == 0 and r[1] and r[1] & (r[1]-1) == 0:
        return f"mouse button {r[1].bit_length()}"
    return {0: "disabled", 1: "mouse mask", 2: "DPI",
            5: "shortcut/media", 6: "macro", 8: "special/drag"}.get(
                r[0], f"type 0x{r[0]:02x}")

def snapshot(e):
    e.online()
    p = e.profile()
    table = e.read_table()
    if e.profile() != p:
        raise ProtocolError("Active profile changed during read; retry")
    return p, table, table_records(table)

def print_map(records, desired=None):
    print("Button assignments (verify after setup)")
    print("Key  Address  Current record  Current action        Target")
    for key, a, _ in MAP:
        r = records[a]
        target = f"B{desired[a][1].bit_length()}" if desired and a in desired else "-"
        print(f"{key:4} 0x{a:04x}   {r.hex(' '):14}  {describe(r):20}  {target}")
    print()

def user_ownership(fd_or_path):
    if os.geteuid() == 0 and "SUDO_UID" in os.environ and "SUDO_GID" in os.environ:
        uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
        if isinstance(fd_or_path, int):
            os.fchown(fd_or_path, uid, gid)
        else:
            os.chown(fd_or_path, uid, gid)

def logs_folder():
    folder = Path("logs")
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        if not folder.is_dir():
            raise ProtocolError(f"{folder} exists but is not a directory")
    else:
        user_ownership(folder)
    return folder

def log_path(suffix):
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S-%f")
    return logs_folder() / f"{stamp}-{suffix}"

def save_backup(profile, table, records):
    profile_label(profile)
    path = log_path(f"em06-profile-{profile + 1}.json")
    payload = {
        "format": "em06-config-v2", "usb_id": USB_ID,
        "profile": profile + 1, "profile_id": profile,
        "table_0000_00ff": table.hex(),
        "records": {f"0x{a:04x}": r.hex() for a, r in sorted(records.items())},
    }
    with path.open("x", encoding="utf-8") as out:
        os.fchmod(out.fileno(), 0o600)
        user_ownership(out.fileno())
        json.dump(payload, out, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    print(f"Backup saved: {path}")
    return path

def backup_profile_id(b):
    if b.get("usb_id") != USB_ID:
        raise ProtocolError("Backup device differs from current device")
    if b.get("format") == "em06-config-v1":
        # Historical files stored the raw ID in the profile field, despite
        # displaying it as a Hub number. Never subtract one from these files.
        profile = b.get("profile")
        profile_label(profile)
        return profile
    if b.get("format") == "em06-config-v2":
        profile = b.get("profile_id")
        profile_label(profile)
        if type(b.get("profile")) is not int or b["profile"] != profile + 1:
            raise ProtocolError("Backup profile number does not match its device ID")
        return profile
    raise ProtocolError("Unrecognised backup format")

def load_backup(path, profile):
    with open(path, encoding="utf-8") as f:
        b = json.load(f)
    if backup_profile_id(b) != profile:
        raise ProtocolError("Backup format/device/profile differs from current device")
    records = {int(a, 16): bytes.fromhex(r) for a, r in b["records"].items()}
    if set(records) != SLOTS or not all(valid_record(r) for r in records.values()):
        raise ProtocolError("Backup has missing, unexpected or invalid records")
    table = bytes.fromhex(b["table_0000_00ff"])
    if table_records(table) != records:
        raise ProtocolError("Backup records disagree with saved table")
    return records

def confirm(prompt):
    return input(prompt + " [y/N] ").strip().lower() in {"y", "yes"}

def choose_profile(active):
    profile_label(active)
    while True:
        reply = input(f"Which Hub profile should be activated (1–4)? [{active + 1}] ").strip()
        if not reply:
            return active
        if reply in ("1", "2", "3", "4"):
            return int(reply) - 1
        print("Enter 1, 2, 3 or 4; Ctrl+C cancels.")

def apply(e, records, profile):
    # Keep normal left/right controls until last, and don't rewrite unchanged records.
    ordered = [a for _, a, _ in MAP if a not in (0x60, 0x64)] + [0x64, 0x60]
    for a in ordered:
        e.write_slot(a, records[a], profile)
        print(f"0x{a:04x}: verified {records[a].hex(' ')}", flush=True)

def retry_prompt():
    """Confirm physical release and choose whether to repeat the test."""
    while True:
        answer = input("  Release ALL mouse buttons. [r] Retry / [Enter] Continue: ").strip().lower()
        if answer in ("r", "retry"):
            return True
        if not answer:
            return False
        print("  Enter r to retry, or press Enter to accept the failure.")


def verify(swap_m3_m7=False, standard_buttons=False, usb=False):
    dev = input_device(usb)
    transport = "USB" if usb else "Bluetooth"
    print(f"{transport} raw report reader: {dev}")
    print("For each key, press/release it once without holding any other button.")
    print("Each test has a 10-second timeout; failed tests can be retried.")
    print_diagnostic_mapping(swap_m3_m7, standard_buttons)
    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    passed = True
    try:
        for key, _, button in button_map(swap_m3_m7, standard_buttons):
            attempt = 1
            while True:
                for _ in range(128):
                    if not select.select([fd], [], [], 0)[0]:
                        break
                    try:
                        raw = os.read(fd, 64)
                    except BlockingIOError:
                        break
                    if not raw:
                        raise ProtocolError(f"{transport} device disconnected")
                expected = 1 << (button - 1)
                suffix = f" (attempt {attempt})" if attempt > 1 else ""
                print(f"Press/release {key}: expect {expected:08b}{suffix}", flush=True)
                deadline = time.monotonic() + 10
                seen_press = False
                unexpected = False
                actual = None
                ok = False
                while time.monotonic() < deadline:
                    if not select.select([fd], [], [], max(0, deadline-time.monotonic()))[0]:
                        break
                    try:
                        raw = os.read(fd, 64)
                    except BlockingIOError:
                        continue
                    if not raw:
                        raise ProtocolError(f"{transport} device disconnected")
                    if len(raw) != 8 or raw[0] != 1:
                        continue
                    state = raw[1]
                    if state:
                        actual = state
                        seen_press = True
                        unexpected |= state != expected
                        print(f"  {state:08b}  {raw.hex(' ')}", flush=True)
                    elif seen_press:
                        print(f"  {state:08b}  {raw.hex(' ')}", flush=True)
                        ok = actual == expected and not unexpected
                        break
                if ok:
                    print("  PASS" if attempt == 1 else f"  PASS (attempt {attempt})", flush=True)
                    break
                print(f"  FAIL (observed {actual!r})", flush=True)
                if not retry_prompt():
                    passed = False
                    break
                attempt += 1
        print("All eight physical mappings verified." if passed else
              "Some physical mappings differ or could not be verified.")
        return 0 if passed else 1
    finally:
        os.close(fd)


def chord_pairs(pair=None, both_orders=False, conflicts=False, standard_buttons=False):
    keys = [key for key, _, _ in MAP]
    if pair and conflicts:
        raise ValueError("Choose --pair or --conflicts, not both")
    if standard_buttons and not pair:
        # This diagnostic has duplicates outside the four target keys.
        conflicts = both_orders = True
    if conflicts:
        pairs = [("M0", "M3"), ("M0", "M7"), ("M3", "M5"), ("M5", "M7")]
    else:
        pairs = [tuple(pair)] if pair else list(combinations(keys, 2))
    if any(a == b or a not in keys or b not in keys for a, b in pairs):
        raise ValueError("Choose two different physical buttons (M0–M7)")
    if both_orders:
        pairs = [ordered for a, b in pairs for ordered in ((a, b), (b, a))]
    return pairs

def chord_steps(first, second, swap_m3_m7=False, standard_buttons=False):
    masks = {key: 1 << (button - 1) for key, _, button in button_map(swap_m3_m7, standard_buttons)}
    a, b = masks[first], masks[second]
    if a == b:
        raise ValueError(f"{first} and {second} share a HID button; their holds cannot be distinguished")
    return [(f"Press {first}", a),
            (f"Press {second} while holding {first}", a | b),
            (f"Release {first} while holding {second}", b),
            (f"Release {second}", 0)]

def await_transition(read_report, previous, expected, record, timeout=10):
    """Require exactly the requested transition; ignore unchanged-state reports."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = read_report(deadline)
        if raw is None:
            break
        if len(raw) != 8 or raw[0] != 1:
            continue
        state = raw[1]
        record(raw)
        if state == previous:
            continue
        if state == expected:
            return True, "matched"
        return False, f"unexpected button state {state:08b}, expected {expected:08b}"
    return False, f"timed out waiting for {expected:08b}"

def run_chord_attempt(a, b, read_report, log, swap_m3_m7=False, standard_buttons=False):
    """Return failure details, or None if all four transitions pass."""
    previous = 0
    for action, expected in chord_steps(a, b, swap_m3_m7, standard_buttons):
        print(f"  {action}: expect {expected:08b}", flush=True)
        log("step", action=action, expected=expected, previous=previous)
        def record(raw):
            log("report", buttons=raw[1], raw=raw.hex(" "))
            if raw[1] != previous:
                print(f"    {raw[1]:08b} | {raw.hex(' ')}", flush=True)
        ok, reason = await_transition(read_report, previous, expected, record)
        log("result", ok=ok, reason=reason)
        if not ok:
            return dict(first=a, second=b, action=action, reason=reason)
        previous = expected
    return None


def run_chord_pairs(pairs, read_report, log, recover, swap_m3_m7=False, standard_buttons=False):
    """Run all pairs, offering a fresh attempt after every failure."""
    passed = 0
    failures = []
    retries = 0
    passed_after_retry = 0
    for index, (a, b) in enumerate(pairs, 1):
        attempt = 1
        while True:
            suffix = f" (attempt {attempt})" if attempt > 1 else ""
            print(f"\nPair {index}/{len(pairs)}: {a} + {b}{suffix}", flush=True)
            log("pair", first=a, second=b, index=index, attempt=attempt)

            def attempt_log(kind, **fields):
                log(kind, index=index, attempt=attempt, **fields)

            failure = run_chord_attempt(a, b, read_report, attempt_log, swap_m3_m7, standard_buttons)
            if failure is None:
                passed += 1
                passed_after_retry += attempt > 1
                print("  PASS" if attempt == 1 else f"  PASS (attempt {attempt})", flush=True)
                attempt_log("pair_pass", first=a, second=b)
                break
            print(f"  FAIL: {failure['reason']}", flush=True)
            attempt_log("failed", **failure)
            retry = recover()
            attempt_log("decision", first=a, second=b, retry=bool(retry))
            if not retry:
                failures.append(dict(attempt=attempt, **failure))
                break
            attempt += 1
            retries += 1
    log("complete", passed=passed, failed=len(failures), total=len(pairs),
        failures=failures, retries=retries, passed_after_retry=passed_after_retry)
    print(f"\nResults: {passed}/{len(pairs)} passed, {len(failures)} failed.")
    if retries:
        print(f"Retries: {retries}; {passed_after_retry} pair(s) passed after retry.")
    for failure in failures:
        print(f"  {failure['first']} + {failure['second']}: "
              f"{failure['action']} — {failure['reason']}")
    return 1 if failures else 0

def verify_chords(pair=None, both_orders=False, swap_m3_m7=False, conflicts=False,
                  standard_buttons=False, usb=False):
    pairs = chord_pairs(pair, both_orders, conflicts, standard_buttons)
    for a, b in pairs:
        chord_steps(a, b, swap_m3_m7, standard_buttons)  # reject duplicate masks before opening
    dev = input_device(usb)
    transport = "USB" if usb else "Bluetooth"
    print(f"{transport} raw report reader: {dev}")
    print(f"Testing {len(pairs)} ordered pair(s). Follow each press/release prompt.")
    print("This is read-only. After a failed attempt, retry or continue to the next pair.")
    print_diagnostic_mapping(swap_m3_m7, standard_buttons)
    input("Release all mouse buttons, then press Enter to start: ")
    path = log_path("em06-chords.jsonl")
    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with path.open("x", encoding="utf-8", buffering=1) as out:
            os.fchmod(out.fileno(), 0o600)
            user_ownership(out.fileno())

            def log(kind, **fields):
                out.write(json.dumps({"time": dt.datetime.now(dt.timezone.utc).isoformat(),
                                      "monotonic": time.monotonic(),
                                      "kind": kind, **fields}) + "\n")

            def read_report(deadline):
                while time.monotonic() < deadline:
                    if not select.select([fd], [], [], max(0, deadline-time.monotonic()))[0]:
                        return None
                    try:
                        raw = os.read(fd, 64)
                    except BlockingIOError:
                        continue
                    if not raw:
                        raise ProtocolError(f"{transport} device disconnected")
                    return raw
                return None

            def drain_reports():
                # Discard stale reports before another pair, logging any recovery traffic.
                for _ in range(128):
                    if not select.select([fd], [], [], 0)[0]:
                        break
                    try:
                        raw = os.read(fd, 64)
                    except BlockingIOError:
                        break
                    if not raw:
                        raise ProtocolError(f"{transport} device disconnected")
                    if len(raw) == 8 and raw[0] == 1:
                        log("resync_report", buttons=raw[1], raw=raw.hex(" "))

            def recover():
                log("recovery_start")
                retry = retry_prompt()
                drain_reports()
                log("recovery_complete")
                return retry

            log("start", pairs=pairs, swap_m3_m7=swap_m3_m7, standard_buttons=standard_buttons,
                transport=transport.lower(),
                mapping={key: button for key, _, button in button_map(swap_m3_m7, standard_buttons)})
            try:
                drain_reports()
                return run_chord_pairs(pairs, read_report, log, recover, swap_m3_m7, standard_buttons)
            except (Exception, KeyboardInterrupt) as exc:
                log("aborted", error=str(exc))
                raise
            finally:
                print(f"Chord log: {path}", flush=True)
    finally:
        os.close(fd)

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--debug", action="store_true", help="print raw configuration packets")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("inspect", help="read and display active profile without writing")
    setup = sub.add_parser("setup", help="back up assignment table and configure eight mouse buttons")
    restore = sub.add_parser("restore", help="restore eight records from a previous setup backup")
    restore.add_argument("backup", type=Path)
    verify_parser = sub.add_parser("verify", help="test all eight physical buttons (read-only)")
    chords = sub.add_parser("verify-chords", help="test simultaneous button holds (read-only)")
    for parser in (setup, verify_parser, chords):
        mapping = parser.add_mutually_exclusive_group()
        mapping.add_argument("--swap-m3-m7", action="store_true",
                            help="use the diagnostic mapping: M3=B8, M7=B7")
        mapping.add_argument("--standard-buttons", action="store_true",
                             help="use the standard HID diagnostic mapping (B1–B5 only)")
    for parser in (verify_parser, chords):
        parser.add_argument("--usb", action="store_true",
                            help="read the USB mouse interface instead of Bluetooth")
    pair_selection = chords.add_mutually_exclusive_group()
    pair_selection.add_argument("--pair", nargs=2, choices=[key for key, _, _ in MAP],
                        metavar=("FIRST", "SECOND"), help="test just these two physical buttons")
    pair_selection.add_argument("--conflicts", action="store_true",
                                help="test the four pairs relevant to the M3/M7 swap experiment")
    chords.add_argument("--both-orders", action="store_true",
                        help="also repeat each pair with the press order reversed")
    args = ap.parse_args()
    if args.command == "verify":
        return verify(args.swap_m3_m7, args.standard_buttons, args.usb)
    if args.command == "verify-chords":
        return verify_chords(args.pair, args.both_orders, args.swap_m3_m7, args.conflicts,
                             args.standard_buttons, args.usb)
    dev = unique_device(USB_ID, configuration=True)
    print(f"USB configuration interface: {dev}")
    t = HidTransport(dev, debug=args.debug)
    try:
        e = EM06(t)
        e.online()
        active = e.profile()
        print(f"Current active profile: {profile_label(active)}")
        target = active
        if args.command == "setup":
            target = choose_profile(active)
        elif args.command == "restore":
            with args.backup.open(encoding="utf-8") as f:
                backup_info = json.load(f)
            target = backup_profile_id(backup_info)
            if backup_info.get("format") == "em06-config-v1":
                print(f"Legacy backup: stored raw device ID {target} refers to Hub profile {target + 1}.")
            # Validate the backup before switching profiles.
            load_backup(args.backup, target)
            if target != active and not confirm(f"Activate profile {profile_label(target)} for restoration?"):
                print("Cancelled; no configuration written.")
                return 0
        if target != active:
            e.activate_profile(target)
        profile, table, current = snapshot(e)
        if profile != target:
            raise ProtocolError("Unexpected active profile; no assignments written")
        print(f"Active profile: {profile_label(profile)}")
        if args.command == "inspect":
            print_map(current)
            return 0
        if args.command == "setup":
            desired = setup_records(current, args.swap_m3_m7, args.standard_buttons)
            print_map(current, desired)
            print_diagnostic_mapping(args.swap_m3_m7, args.standard_buttons)
            print("This changes the active profile only.")
            print("The usual primary pointer assignments are preserved (M6=B1, M4=B2, M5=B3). "
                  "Keep a spare pointer until the mapping is verified.")
        else:
            desired = load_backup(args.backup, profile)
            print_map(current)
            print(f"Restore records from {args.backup}")
        if current == desired:
            print("Already configured as requested; no writes.")
            return 0
        if not confirm("Proceed?"):
            print("Cancelled; no configuration written.")
            return 0
        backup = save_backup(profile, table, current)
        try:
            apply(e, desired, profile)
        except (Exception, KeyboardInterrupt):
            print(f"Stopped. Some assignments may have changed. Recovery: "
                  f"sudo python3 em06-config.py restore {backup}", file=sys.stderr)
            raise
        print("All eight configuration records verified by readback.")
        verify_flag = (" --swap-m3-m7" if args.command == "setup" and args.swap_m3_m7 else
                       " --standard-buttons" if args.command == "setup" and args.standard_buttons else "")
        print(f"Switch to Bluetooth and run: sudo python3 em06-config.py verify{verify_flag}")
        return 0
    finally:
        t.close()

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError, KeyError, EOFError, ProtocolError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

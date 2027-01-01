# Hardware verification

The first round of experiments established that additional button masks are stored by the EM06 and that individual presses transmit bits 5–7 over Bluetooth, despite the advertised padding. On 2027-01-01 the native CLI also verified all eight configuration writes and all eight physical button press/release mappings on the tested EM06. The next round should establish independent simultaneous holds.

## 1. Configuration

1. Keep an existing profile unchanged and use a spare profile for the test.
2. Close the vendor Hub. Connect the configuration interface via USB.
3. Run `sudo python3 em06-config.py inspect`; check that it identifies the expected device and Hub profile. The command displays the raw device ID alongside the one-based Hub number. Earlier CLI versions showed the raw ID alone; their reported profile 2 was actually Hub profile 3.
4. Run `sudo python3 em06-config.py setup`, select the spare profile, review the assignments and confirm.
5. Retain the generated backup path. Check that all eight records report verified readback.

If setup fails, preserve the error and use the backup to restore the affected records. Re-run with `--debug` for packet-level diagnosis. Do not repeatedly write speculative addresses.

## 2. Physical mapping

Connect via Bluetooth and run:

```sh
sudo python3 em06-config.py verify
```

Follow the prompts to press and release the specified physical buttons individually. If any test fails, note the expected and observed bitmasks (or whether there was no report). Release all buttons and enter `r` to retry, or press Enter to accept the failure and proceed. The complete mapping was verified on the development device; repeat on other hardware or firmware revisions.

## 3. Multi-button and movement tests

After individual mapping is established, run the automated read-only pair verifier:

```sh
sudo python3 em06-config.py verify-chords
```

This checks all 28 distinct pairs: hold the first, hold the second, release the first, release the second. Each pair must produce a sequence of one bit, two bits, one bit, zero. Run with `--both-orders` to additionally reverse the identities of the first and second button for each pair, or use `--pair M0 M7` to test one pair. On an unexpected transition or 10-second timeout, the command records the failed attempt and skips its remaining steps. Release all buttons and enter `r` to restart that pair from its first press, or press Enter to accept the failure and proceed to the next pair. The command drains queued release reports before the next attempt. Every attempt, raw report, step result, recovery report and retry decision is saved as JSONL under `./logs/`. The final summary counts each pair once and reports retries, passes after retry and accepted failures. A completed suite returns status 1 if any pair remains failed.

Initial Bluetooth chord observations on Hub profile 3 (device ID 2, 2027-01-01):

| Press order | Observed button masks (hex) | Result |
| --- | --- | --- |
| M0, M1 | 20 → 30 → 10 → 00 | PASS |
| M0, M2 | 20 → 28 → 08 → 00 | PASS |
| M0, M3 | 20 → 40 (expected 60) | FAIL |
| M3, M0 | 40 → 20 (expected 60) | FAIL |
| M0, M7 | 20 → A0 → 80 → 00 | PASS |

The M0/M3 failures suggest a conflict in both press orders, assuming both switches were physically held. M0/M7 demonstrates simultaneous assertion of two undocumented bits. The cause and extent of the conflict are not established. The subsequent complete run of the revised verifier (2027-01-01, Hub profile 3 / device ID 2, direct Bluetooth) tested all 28 distinct pairs with the lower M-number pressed first and released first. It recorded 26 passes and two final failures, with two retries. The M0+M7 first attempt produced an unexpected 0xA0 when releasing M7 (expected 0x00), then passed on retry; M5+M7 failed on both attempts.

| Failed pair | First press | Expected combined mask | Next observed mask |
| --- | --- | --- | --- |
| M0, M3 | 0x20 | 0x60 | 0x40 |
| M5, M7 | 0x04 | 0x84 | 0x80 |

All other pairs passed in the tested order. These observations also verify that the retry/continuation procedure runs to completion on hardware.

A targeted reverse-order M7+M5 test failed too: 0x80 → 0x04 (expected combined mask 0x84), then 0x00 during recovery. The operator clarified the physical sequence for the failing chords: the first press is reported, the second press produces no change, and the first release exposes the second button's bit. The verifier reports that last transition as an unexpected mask because it was still waiting for the combined state of both buttons. This is evidence of pair-specific rollover suppression with deferred recognition, not immediate replacement of the first bit by the second press. The raw log does not independently timestamp physical actions. It remains unclear whether the conflict follows the physical switches or their assigned HID bits. The other reverse press orders and alternate release orders remain untested.

### Controlled assignment swap

The normal setup assigns M3=B7 (0x40) and M7=B8 (0x80). Exchanging only these two assignments separates the two proposed causes without changing the other six keys or physical switch positions.

On the same profile as the baseline, connect via USB, run `sudo python3 em06-config.py setup --swap-m3-m7`, and retain the printed backup path. The setup requires the normal (or already-swapped) eight-button mapping and changes only the two known records. Switch to direct Bluetooth, run `sudo python3 em06-config.py verify --swap-m3-m7` to verify individual inputs, then run:

```sh
sudo python3 em06-config.py verify-chords --swap-m3-m7 --conflicts --both-orders
```

| Physical pair | Combined mask after swap | If physical conflict persists | If HID-bit conflict moves |
| --- | --- | --- | --- |
| M0 + M3 | 0xA0 | FAIL | PASS |
| M0 + M7 | 0x60 | PASS | FAIL |
| M3 + M5 | 0x84 | PASS | FAIL |
| M5 + M7 | 0x44 | FAIL | PASS |

The swapped mapping was subsequently tested on hardware (2027-01-01). Four directed trials passed and four failed; the M0→M3 trial was repeated once with the same failure. The table below shows the reported states (hexadecimal), excluding recovery reports.

| Press order | Expected combined mask | Report sequence | Result |
| --- | --- | --- | --- |
| M0, M3 | A0 | 20 → 80 | FAIL (both attempts) |
| M3, M0 | A0 | 80 → 20 | FAIL |
| M0, M7 | 60 | 20 → 60 → 40 → 00 | PASS |
| M7, M0 | 60 | 40 → 60 → 20 → 00 | PASS |
| M3, M5 | 84 | 80 → 84 → 04 → 00 | PASS |
| M5, M3 | 84 | 04 → 84 → 80 → 00 | PASS |
| M5, M7 | 44 | 04 → 40 | FAIL |
| M7, M5 | 44 | 40 → 04 | FAIL |

The results match the physical-switch hypothesis in all eight trials. In particular, both HID combinations that failed in the normal mapping (0x60 and 0x84) passed after the swap, and both combinations that previously passed (0xA0 and 0x44) now failed. The limitation follows the physical switches in these tests; whether it originates in electrical scanning or in firmware logic keyed to physical inputs remains unknown. This does not establish rollover of three or more simultaneous buttons, or exhaustively test alternative mappings.

To revert, reconnect via USB and run ordinary `setup` on the same profile (or use the pre-swap backup). The swap and focused verifier were hardware-tested; restoration has been simulator-tested but hardware restoration is not yet confirmed.

### Assignment-history control

After the swap experiment, the operator restored defaults through Hub and assigned all eight keys to B1 (left click). CLI inspection confirmed the identical record `01 01 00 53` at each of the eight addresses on Hub profile 3 (device ID 2). This establishes a common starting assignment state for another experiment; it does not prove that any other profile data or internal state has been cleared.

Reapply the normal mapping with `sudo python3 em06-config.py setup` on Hub profile 3, then reconnect via Bluetooth and verify the individual mappings. Run `sudo python3 em06-config.py verify-chords --conflicts --both-orders` to repeat the eight targeted chord trials. If the same conflicts persist, the prior per-button assignments are less likely to explain the observed limitation. Testing chords while all eight keys emit B1 cannot distinguish simultaneously held switches using their HID masks.

The operator reapplied the normal mapping and ran all eight targeted trials over Bluetooth (2027-01-01). The log recorded the normal expected mapping and exactly reproduced the previous outcomes, with no retries:

| Press order | Report sequence (hex) | Result |
| --- | --- | --- |
| M0, M3 | 20 → 40 | FAIL |
| M3, M0 | 40 → 20 | FAIL |
| M0, M7 | 20 → A0 → 80 → 00 | PASS |
| M7, M0 | 80 → A0 → 20 → 00 | PASS |
| M3, M5 | 40 → 44 → 04 → 00 | PASS |
| M5, M3 | 04 → 44 → 40 → 00 | PASS |
| M5, M7 | 04 → 80 | FAIL |
| M7, M5 | 80 → 04 | FAIL |

The assignment-history control did not change the conflicts. Previous assignments in the eight observed records are therefore less likely to explain the limitation. The operator recalls that earlier firmware revisions had fixed actions for some keys, particularly M3. Legacy per-switch logic is a plausible hypothesis, not a demonstrated cause; neither the earlier firmware nor the electrical scanning implementation has been verified. A useful further diagnostic would be to repeat the conflicting pair tests with conventional, distinct HID button assignments and compare the behaviour on the USB/2.4 GHz and Bluetooth input transports.

### Standard HID buttons across transports

Use the same profile and normal starting mapping as the baseline. Set up a temporary conventional-button mapping with `sudo python3 em06-config.py setup --standard-buttons`. The actual setup changes only three records: M0 B6→B4, M3 B7→B5 and M7 B8→B2. M5 stays B3. All eight records now use B1–B5; M1/M3, M2/M0 and M4/M7 deliberately duplicate assignments so ordinary pointer actions at M6, M4 and M5 stay available. Only the four diagnostic keys have distinct masks from one another, and tests involving two keys with identical masks are rejected.

| Physical pair | Expected combined mask |
| --- | --- |
| M0 + M3 | 0x18 |
| M0 + M7 | 0x0A |
| M3 + M5 | 0x14 |
| M5 + M7 | 0x06 |

1. With the ProtoArc 2.4 GHz receiver connected and selected on the mouse, run the individual verifier with `--standard-buttons --usb`, then `sudo python3 em06-config.py verify-chords --standard-buttons --usb`.
2. Switch to direct Bluetooth, verify individual inputs with `--standard-buttons`, and run `sudo python3 em06-config.py verify-chords --standard-buttons`.
3. Retain both logs (the start record identifies USB vs Bluetooth and the expected mapping).
4. Restore the normal unique eight-button mapping using ordinary `setup` on the same profile.

The standard-button chord mode defaults to the same four diagnostic pairs in both press orders. Using identical expected masks on both transports eliminates the nonstandard padding-bit representation as a variable. If the original physical conflicts persist on both transports, this supports shared switch-handling logic or scanning before transport-specific reporting; a transport difference would warrant investigation of the respective reporting path. The USB input reader is based on the captured descriptor. The standard-button mapping was tested on the device on 2027-01-01, first on the USB receiver and then via direct Bluetooth, with identical results. Both runs completed four passes and four failures without retries. The observed changing button masks were:

| Press order | Expected combined mask | USB receiver | Bluetooth | Result on both |
| --- | --- | --- | --- | --- |
| M0, M3 | 0x18 | 08 → 10 | 08 → 10 | FAIL |
| M3, M0 | 0x18 | 10 → 08 | 10 → 08 | FAIL |
| M0, M7 | 0x0A | 08 → 0A → 02 → 00 | 08 → 0A → 02 → 00 | PASS |
| M7, M0 | 0x0A | 02 → 0A → 08 → 00 | 02 → 0A → 08 → 00 | PASS |
| M3, M5 | 0x14 | 10 → 14 → 04 → 00 | 10 → 14 → 04 → 00 | PASS |
| M5, M3 | 0x14 | 04 → 14 → 10 → 00 | 04 → 14 → 10 → 00 | PASS |
| M5, M7 | 0x06 | 04 → 02 | 04 → 02 | FAIL |
| M7, M5 | 0x06 | 02 → 04 | 02 → 04 | FAIL |

The first USB trial also included an unchanged 00 report. Results reproduce the original two incompatible physical pairs without using the undocumented bits. Taken together, the swap, assignment-history control and two-transport control strongly support an internal physical-input handling limitation shared by both transports. The specific electrical or firmware cause remains unverified.

Additional manual experiments:

- Test releasing the second button first (reverse release order without reversing press order).
- Hold buttons 6–8 individually and roll the ball. Confirm that the button state remains asserted during movement.
- Repeat with a conventional mouse button held with an additional one.
- Test wheel and horizontal scroll concurrently with held buttons.
- Test all eight held where physically practicable. Check that releases are not deferred or lost.

The aim is to reproduce the earlier tests comparing mouse and keyboard emulation, using only mouse report bits. Only after those experiments can we confidently replace all trackball keyboard-emulated events.

## 4. Kyria integration

The Kyria BLE host needs an EM06-specific decoder path that accepts the entire mouse button byte rather than masking the descriptor-defined five bits. Map each bit to its physical address using the assignment table in the README (the bit number is not the physical M-number), and generate transitions from previous state to new state.

Preserve simultaneous state and do not conflate wheel, pointer or keyboard reports with the mouse button byte. Verify the modified dongle behaviour using the unified-input test suite.

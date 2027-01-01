# Hardware verification

The first round of experiments established that additional button masks are stored by the EM06 and that individual presses transmit bits 5–7 over Bluetooth, despite the advertised padding. The next round should establish whether the complete configuration works.

## 1. Configuration

1. Keep an existing profile unchanged and use a spare profile for the test.
2. Close the vendor Hub. Connect the configuration interface via USB.
3. Run `sudo python3 em06-config.py inspect`; check that it identifies the expected device and active profile.
4. Run `sudo python3 em06-config.py setup`, select the spare profile, review the assignments and confirm.
5. Retain the generated backup path. Check that all eight records report verified readback.

If setup fails, preserve the error and use the backup to restore the affected records. Re-run with `--debug` for packet-level diagnosis. Do not repeatedly write speculative addresses.

## 2. Physical mapping

Connect via Bluetooth and run:

```sh
sudo python3 em06-config.py verify
```

Follow the prompts to press and release the specified physical buttons individually. If any test fails, record the expected and observed bitmasks (or whether there was no report). In particular check M1 and M7, whose address assignments are provisional.

## 3. Multi-button and movement tests

After individual mapping is established, use a raw Bluetooth report capture to test the following. These are manual experiments, not covered by the `verify` command yet.

- Every unordered pair of buttons: hold the first, hold the second, release the first, release the second. Expect a sequence of one bit, two bits, one bit, zero.
- Repeat with press and release order reversed.
- Hold buttons 6–8 individually and roll the ball. Confirm that the button state remains asserted during movement.
- Repeat with a conventional mouse button held with an additional one.
- Test wheel and horizontal scroll concurrently with held buttons.
- Test all eight held where physically practicable. Check that releases are not deferred or lost.

The aim is to reproduce the earlier tests comparing mouse and keyboard emulation, using only mouse report bits. Only after those experiments can we confidently replace all trackball keyboard-emulated events.

## 4. Kyria integration

The Kyria BLE host needs an EM06-specific decoder path that accepts the entire mouse button byte rather than masking the descriptor-defined five bits. Map each bit to its physical address using the assignment table in the README (the bit number is not the physical M-number), and generate transitions from previous state to new state.

Preserve simultaneous state and do not conflate wheel, pointer or keyboard reports with the mouse button byte. Verify the modified dongle behaviour using the unified-input test suite.

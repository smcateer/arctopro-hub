# arctopro-hub

An experimental, independent Linux configuration utility for the ProtoArc EM06 trackball.

The EM06's firmware can transmit eight distinct mouse-button bits over Bluetooth, even though its HID descriptor advertises only five buttons. ProtoArc Hub does not offer the three additional assignments. This tool configures them using the device's existing profile protocol, without changing the firmware.

The original motivation is to use the EM06 as an input device for a [Halcyon Kyria dongle](https://github.com/smcateer/zmk-halcyon-config), with button behaviours resolved by the keyboard's firmware rather than by the trackball's keyboard shortcuts or macros.

**Experimental:** the native Linux configuration tool has now been tested on an EM06, with all eight writes verified by readback and all eight physical press/release mappings verified over Bluetooth. All 28 distinct button pairs have been tested in one press order; 26 passed and two failed. See the testing notes. Native profile switching remains to be hardware-tested. Keep a second pointer available and use a spare profile for experiments. This project is independent of ProtoArc.

## Requirements

- Linux with `hidraw` (developed for Ubuntu).
- Python 3, standard library only.
- An EM06 exposing USB VID:PID `260d:1254` for configuration.
- Direct Bluetooth connection for the raw input verification step.

No browser, special Python packages, or firmware update required.

## Getting started

```sh
git clone https://github.com/smcateer/arctopro-hub.git
cd arctopro-hub
```

Close ProtoArc Hub and connect the EM06 using the same USB configuration connection you use with Hub (wired or its 2.4 GHz receiver, where supported).

First inspect the currently active profile without writing anything:

```sh
sudo python3 em06-config.py inspect
```

Then configure a spare profile:

```sh
sudo python3 em06-config.py setup
```

The script asks which Hub profile (1–4) to activate, using the active profile as the default. It displays both the one-based Hub label and the zero-based device ID. It verifies the selected profile, reads its assignment table and displays the proposed changes. After confirmation, it saves a backup under `./logs/` and writes only the eight candidate physical-button records. Every write is verified by reading it back. Other profiles, macro storage and firmware are not changed.

The eight-button mapping was verified on Hub profile 3 (device ID 2) of the development device. Earlier versions incorrectly displayed the raw device ID as the profile number. The script does not hardcode a profile.

## Button numbering

Physical buttons are labelled M0–M7 in order around the trackball, starting with the DPI button, with the side button last. The ordinary mouse buttons retain their conventional HID assignments so this profile can be used without the Kyria dongle. DPI, drag-scroll and the side button use the newly discovered bits.

| Physical key | Conventional function | Configuration address | HID button | Mask |
| --- | --- | --- | --- | --- |
| M0 | DPI | `0x0068` | 6 | `0x20` |
| M1 | Forward | `0x0070` | 5 | `0x10` |
| M2 | Back | `0x006C` | 4 | `0x08` |
| M3 | Drag-scroll | `0x0080` | 7 | `0x40` |
| M4 | Right | `0x0064` | 2 | `0x02` |
| M5 | Middle | `0x008C` | 3 | `0x04` |
| M6 | Left | `0x0060` | 1 | `0x01` |
| M7 | Side | `0x0074` | 8 | `0x80` |

All eight physical-address assignments in this table passed the hardware verification on the tested EM06. Run the verification step on your device, particularly if its firmware or hardware revision differs.

A normal OS can still use the trackball for movement, left/right/middle click, back and forward (assuming the same physical mapping). The former DPI, drag-scroll and side functions instead transmit buttons 6–8, which a standard HID parser may ignore. The Kyria dongle can interpret these bits independently once its decoder is updated.

## Verify over Bluetooth

Disconnect from the USB configuration connection as necessary and connect the EM06 directly to the Linux computer via Bluetooth.

```sh
sudo python3 em06-config.py verify
```

Follow the prompts to press and release M0 through M7, one at a time. The script reads the raw HID reports, compares each press with the expected bitmask and checks for release. On failure or timeout, release all buttons and enter `r` to retry the same key, or press Enter to accept the failure and continue. A PASS here means the physical address mapping and raw transmission agree for that button. It does not by itself establish that multiple simultaneous holds work independently.

Check all 28 distinct button pairs:

```sh
sudo python3 em06-config.py verify-chords
```

Follow each prompt while keeping the specified button held. The verifier checks the individual press, combined mask, individual release and final release. On an unexpected transition or a 10-second timeout, release all buttons and enter `r` to repeat the full pair, or press Enter to accept the failure and move on. You can retry as often as needed. The JSONL log under `./logs/` retains every attempt, raw report and decision. The summary counts each pair once, separately reporting retries and passes after retry. The command returns exit status 1 if any pair remains failed.

For a specific pair or both press orders:

```sh
sudo python3 em06-config.py verify-chords --pair M0 M7 --both-orders
```

A complete hardware run passed 26 of 28 distinct pairs (including M0+M7 after retry). M0+M3 and M5+M7 failed in both press orders: the second button is not reported while the first is physically held, but appears when the first is released. A controlled swap of M3 and M7's HID assignments reproduced both conflicts, in both press orders, while the other two diagnostic pairs passed. The limitation follows the physical switches rather than the HID assignments. Other reverse press orders remain untested.

## Diagnostic M3/M7 swap

Temporarily exchange M3 and M7's HID assignments to determine whether the observed rollover limitation follows physical buttons or HID assignments. No firmware update is involved.

With the normal eight-button mapping already configured, connect via USB as for setup:

```sh
sudo python3 em06-config.py setup --swap-m3-m7
```

Select the same profile used for the baseline test (Hub profile 3 (device ID 2) on the development device). Review and confirm. The command refuses an unrecognised starting mapping, saves a backup, and changes only M3 (B7 to B8) and M7 (B8 to B7).

Switch to direct Bluetooth and run:

```sh
sudo python3 em06-config.py verify --swap-m3-m7
sudo python3 em06-config.py verify-chords --swap-m3-m7 --conflicts --both-orders
```

The second command checks the four relevant pairs in both press orders. The log records the expected mapping. To run the entire pair matrix instead, omit `--conflicts`.

Reconnect via USB and rerun ordinary `setup` on the same profile to return to the normal mapping. Alternatively restore the backup created immediately before the swap.

## Restore

Each setup or restoration that makes changes saves the selected profile's 256-byte configuration table and the eight affected records under `./logs/`. Backup files are owned by the invoking user when running under `sudo`. New backups record both the Hub profile number and raw device ID. Legacy v1 backups retain the raw identifier in the `profile` field; for example, a legacy backup named `em06-profile-2.json` refers to Hub profile 3. The restore command handles both formats without shifting legacy identifiers.

Reconnect the USB configuration interface and run:

```sh
sudo python3 em06-config.py restore logs/<backup-filename>.json
```

Use the actual filename printed by setup. The script checks the backup, asks to activate its profile if necessary, backs up the current state, and restores the eight records. It does not overwrite the whole table or the separate macro data.

If a write fails, the script stops and reports its recovery command. Some earlier records may already have changed; restore the backup before repeating the experiment.

## Commands

| Command | Description |
| --- | --- |
| `inspect` | Read the active profile and display the candidate button records. |
| `setup` | Select a profile, confirm, back up and configure M0–M7. |
| `verify` | Read Bluetooth input reports and check the physical button mapping. |
| `verify-chords` | Check simultaneous holds and independent releases for all 28 pairs; logs JSONL. |
| `restore <backup>` | Restore the eight records from a backup. |
| `--debug inspect` | Include hexadecimal configuration request/response packets. |
| `--help` | List available commands. |

To diagnose an unsuccessful connection:

```sh
sudo python3 em06-config.py --debug inspect
```

Close the vendor Hub first to avoid concurrent configuration transactions. If the correct USB interface cannot be found, try the USB connection that worked with Hub. The tool deliberately refuses to write to an unrecognised device or an ambiguous set of matching devices.

## Protocol and tests

- [Reverse-engineering notes](docs/protocol.md): packet format, checksums, assignments and captured evidence.
- [Hardware verification plan](docs/testing.md): the remaining experiments.

Run the hardware-independent tests:

```sh
python3 -m unittest discover -s tests -v
```

The simulator covers packet encoding, profile isolation, configuration, backup, restoration, dropped write acknowledgements and chord transition validation. The Linux USB configuration and individual Bluetooth input tests also passed on real hardware; the revised chord verifier has also completed a hardware run, exercising retry and continuation.

## Scope

This is a configuration utility, not replacement firmware or a complete reimplementation of ProtoArc Hub. It does not write firmware, pairing data, macro storage or DPI settings. It is not a tool for other ProtoArc devices.

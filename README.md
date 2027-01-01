# arctopro-hub

An experimental, independent Linux configuration utility for the ProtoArc EM06 trackball.

The EM06's firmware can transmit eight independent mouse-button bits over Bluetooth, even though its HID descriptor advertises only five buttons. ProtoArc Hub does not offer the three additional assignments. This tool configures them using the device's existing profile protocol, without changing the firmware.

The original motivation is to use the EM06 as an input device for a [Halcyon Kyria dongle](https://github.com/smcateer/zmk-halcyon-config), with button behaviours resolved by the keyboard's firmware rather than by the trackball's keyboard shortcuts or macros.

**Experimental:** individual HID buttons 6–8 have been verified on an EM06 over Bluetooth. The native Linux configuration tool and the complete physical-button mapping still need a hardware test. Keep a second pointer available and use a spare profile. This project is independent of ProtoArc.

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

The script asks which onboard profile (1–4) to activate, using the active profile as the default. It verifies the selected profile, reads its assignment table and displays the proposed changes. After confirmation, it saves a backup under `./logs/` and writes only the eight candidate physical-button records. Every write is verified by reading it back. Other profiles, macro storage and firmware are not changed.

For the Kyria setup, profile 2 can be kept as the existing configuration and profile 3 used for the eight-button experiment. The script does not hardcode either profile.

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

**The physical-address associations are inferred, especially M1/M7.** The verification step is intended to establish them on the actual hardware.

A normal OS can still use the trackball for movement, left/right/middle click, back and forward (subject to physical-address verification). The former DPI, drag-scroll and side functions instead transmit buttons 6–8, which a standard HID parser may ignore. The Kyria dongle can interpret these bits independently once its decoder is updated.

## Verify over Bluetooth

Disconnect from the USB configuration connection as necessary and connect the EM06 directly to the Linux computer via Bluetooth.

```sh
sudo python3 em06-config.py verify
```

Follow the prompts to press and release M0 through M7, one at a time. The script reads the raw HID reports, compares each press with the expected bitmask and checks for release. A PASS here means the physical address mapping and raw transmission agree for that button. It does not by itself establish that multiple simultaneous holds work independently.

## Restore

Each setup or restoration that makes changes saves the selected profile's 256-byte configuration table and the eight affected records under `./logs/`. Backup files are owned by the invoking user when running under `sudo`.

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

The simulator covers packet encoding, profile isolation, configuration, backup, restoration and a dropped write acknowledgement. It does not establish the actual Linux USB transport or multi-button behaviour.

## Scope

This is a configuration utility, not replacement firmware or a complete reimplementation of ProtoArc Hub. It does not write firmware, pairing data, macro storage or DPI settings. It is not a tool for other ProtoArc devices.

# EM06 configuration protocol

## Discovery

The vendor web Hub exchanges WebHID output and input reports, using report ID 8 and a 16-byte payload on vendor-defined usage page `0xFF02`. A passive browser logger recorded 755 outgoing and 506 incoming reports while assignments and profiles were changed. All 1,261 packets met the checksum rule below.

Observed USB configuration interface: `260D:1254`. Observed Bluetooth interface: `25A7:FA67`. The configuration interface is distinct from the ordinary mouse and keyboard collections. Configuration was initially tested via the browser's USB connection and subsequently via the native Linux hidraw utility. Input transmission was verified separately using Bluetooth.

## Packet layout

The layout inferred from the capture:

| Byte(s) | Meaning |
| --- | --- |
| 0 | Command |
| 1–3 | Address, big-endian |
| 4 | Length |
| 5–14 | Data (up to ten bytes), padded with zeroes for ordinary writes |
| 15 | Checksum |

For each complete payload:

```text
sum(payload) mod 256 = 0x4D
```

Therefore the last byte is `(0x4D - sum(first 15 bytes)) & 0xFF`.

Linux hidraw prepends the report ID (`08`) to the 16-byte payload. It is not included in that checksum. WebHID passes report ID 8 separately. See the [Linux hidraw documentation](https://docs.kernel.org/hid/hidraw.html).

### Commands used

| Command | Observed behaviour |
| --- | --- |
| `03` | Status; byte 5 was 1 when the device was online, 0 when disconnected. |
| `07` | Write a record or data block; a successful response normally echoes the request. |
| `08` | Read a data block; response contains the requested address, length and data. |
| `0E` | Read active profile identifier. |
| `0F` | Select profile; length 1, selected profile byte as data. |

Other commands were visible during Hub polling and initialization but are not needed here. Their purpose is not established by this capture.

### Profile numbering

The initial capture contains a read of command 0E returning payload `02`, and successful profile selection requests using raw identifiers 01 and 02. On the development device the operator subsequently verified that CLI raw ID 2 corresponds to Hub's displayed profile 3. This supports a zero-based wire identifier convention (0–3) for the four Hub profiles (1–4); the endpoint profiles have not independently been checked on hardware.

The CLI now uses raw IDs for protocol commands, profile-isolation checks and restore operations, translating only at the user-interface boundary. Its v2 backup format contains both `profile_id` (raw) and `profile` (Hub number). The v1 backup format stored raw identifiers in `profile`, so restoring a legacy backup must not subtract one from that field.

Hub reads the profile table in blocks of ten bytes (six bytes in the last block of the `0x0000–0x00FF` range). A profile switch was followed by reading the same address range with different contents, consistent with the addresses being relative to the active profile.

Example: assign HID button 6 at address `0x0068`:

```text
07 00 00 68 04 01 20 00 34 00 00 00 00 00 00 85
```

This exact assignment was written through the browser and successfully read back. The leading `08` is added only when sending via hidraw.

## Button assignment records

The primary assignment table contains four-byte records. In the capture, records at addresses `0x0060–0x008F` were populated with assignment information, including nonphysical or special functions. The tool writes only the eight candidate physical button addresses listed in the README.

The four-byte record checksum is independently calculated:

```text
sum(record) mod 256 = 0x55
```

| Action | Four-byte record | Status |
| --- | --- | --- |
| Disabled | `00 00 00 55` | Observed in Hub |
| Left / B1 | `01 01 00 53` | Observed in Hub |
| Right / B2 | `01 02 00 52` | Observed in Hub |
| Middle / B3 | `01 04 00 50` | Observed in Hub |
| Back / B4 | `01 08 00 4C` | Observed in Hub |
| Forward / B5 | `01 10 00 44` | Observed in Hub |
| B6 | `01 20 00 34` | Written and transmitted over Bluetooth |
| B7 | `01 40 00 14` | Written and transmitted over Bluetooth |
| B8 | `01 80 00 D4` | Written and transmitted over Bluetooth |

The second byte of a mouse assignment is a one-bit mask. The third byte was zero for all observed standard button assignments and remains zero for the experiments. The meaning of that byte has not been established.

Other observed action types:

| First byte | Interpretation |
| --- | --- |
| `00` | Disabled |
| `01` | Mouse button mask |
| `02` | DPI functions |
| `05` | Keyboard shortcut or consumer/media action, using a separate sequence record |
| `06` | Recorded macro, using separate storage |
| `08` | Special drag-related action (tentative interpretation) |

The trace also suggests that the separate shortcut sequence encodes modifier, keyboard and consumer press/release events with opcodes `80/40`, `81/41` and `82/42` respectively. This is not implemented in the CLI.

## Why buttons 6–8 work

Both observed USB and Bluetooth mouse descriptors contain this portion of the mouse input report:

```text
05 09 19 01 29 05 15 00 25 01
95 05 75 01 81 02 95 01 75 03 81 01
```

Decoded:

- Button usage page, usages 1–5.
- Five one-bit data fields.
- Three constant padding bits.

Thus the HID descriptor advertises only five buttons, but the first mouse data byte is eight bits wide. The firmware does not clear the upper three bits when configured with corresponding mouse masks.

The individual experimental assignments were applied to the same physical button, one at a time. The raw Bluetooth report (report ID 1, eight bytes including ID) showed:

```text
B6 press     01 20 00 00 00 00 00 00
B6 release   01 00 00 00 00 00 00 00

B7 press     01 40 00 00 00 00 00 00
B7 release   01 00 00 00 00 00 00 00

B8 press     01 80 00 00 00 00 00 00
B8 release   01 00 00 00 00 00 00 00
```

The capture contained three B6 press/release cycles and two each for B7 and B8. No firmware flashing or descriptor modification was involved.

The mouse report also carries two 16-bit relative coordinates, an eight-bit wheel and an eight-bit horizontal scroll field. Its ordinary button byte is therefore at offset 0 in the report payload (offset 1 when the raw capture includes report ID).

A standard HID parser may ignore the upper three bits because they are declared constant. A receiver such as the Kyria dongle that reads the raw report can instead treat the whole byte as button state. This should be done only for the known EM06 mouse report format, rather than by overriding padding semantics globally.

## End-to-end native configuration test

On 2027-01-01 the CLI configured its eight standard assignment records in active Hub profile 3 (device ID 2, originally displayed as profile 2 by the CLI) using the USB hidraw interface. All eight were verified by readback. The device was then connected directly via Bluetooth and the individual input verifier passed every physical button:

| Physical position | Press mask | Release mask |
| --- | --- | --- |
| M0 | `0x20` | `0x00` |
| M1 | `0x10` | `0x00` |
| M2 | `0x08` | `0x00` |
| M3 | `0x40` | `0x00` |
| M4 | `0x02` | `0x00` |
| M5 | `0x04` | `0x00` |
| M6 | `0x01` | `0x00` |
| M7 | `0x80` | `0x00` |

This verifies the full physical mapping and the native USB configuration transport on the tested device, not just the browser probe. The profile was already active, so this run did not exercise native profile switching.

## Hub default restoration

After the eight-button and swap experiments, the operator restored defaults in ProtoArc Hub on the development device (2027-01-01). A subsequent read-only CLI inspection reported Hub profile 3, raw device ID 2, confirming the corrected display numbering. The eight records read back as follows:

| Physical position | Address | Record | Decoded action |
| --- | --- | --- | --- |
| M0 | 0x0068 | `01 04 00 50` | B3 (middle) |
| M1 | 0x0070 | `01 10 00 44` | B5 (forward) |
| M2 | 0x006C | `01 08 00 4C` | B4 (back) |
| M3 | 0x0080 | `08 05 00 48` | Special drag-related action |
| M4 | 0x0064 | `01 02 00 52` | B2 (right) |
| M5 | 0x008C | `00 00 00 55` | Disabled |
| M6 | 0x0060 | `01 01 00 53` | B1 (left) |
| M7 | 0x0074 | `02 01 00 52` | DPI |

The unmarked switches are identified only by their M0–M7 identifiers; the decoded action column describes the actual assignment records, not physical markings. These records establish what Hub's restore-defaults operation produced on the tested profile, not the default contents of every profile or a verification of every restored action over Bluetooth. No firmware flash was required.

The operator subsequently assigned left click (B1) to all eight keys through Hub. The read-only CLI inspection showed the same four-byte record, `01 01 00 53`, at all eight addresses on Hub profile 3 (device ID 2). This is the starting state for the assignment-history control described in testing.md.

## Unverified details

- Individual buttons and pairwise holds have been tested; see testing.md for the two physical-switch rollover conflicts and controlled swap results. Movement under held buttons and higher-order chords remain unverified.
- USB receiver and Bluetooth input were compared with standard B1–B5 assignments; both reproduce the same physical-switch conflicts. Transmission of the upper three bits through wired USB or the proprietary 2.4 GHz link remains unverified.
- How the manufacturer internally stores or represents button state is not known.
- The Linux hidraw write path and all eight USB configuration records have been hardware-tested. Native profile switching and restoration have been tested in the simulator, not yet on the device.
- Raw profile identifiers 1 and 2 were observed during capture; the operator identified raw 2 as Hub profile 3. The CLI assumes zero-based wire IDs 0–3 for Hub labels 1–4; the endpoint IDs and native activation require hardware verification. Actual activation is verified before writing.

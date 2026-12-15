# Mi Router Universal — PC Recovery App v12

A Windows recovery helper for Xiaomi Mi Routers: TTL serial terminal,
U-Boot menu catch, TFTP server, LAN/IP handling and model-aware safety
gates in one fullscreen split-screen window (controls left, live
log/terminal right, draggable splitter).

> **Honest test status:** only the **Mi Router 3 (R3)** is proven on real
> hardware (TTL menu catch, TFTP RAM-load of a stock kernel, USB stock
> recovery). Every other model is a researched *profile* with
> conservative safety gates — not hardware-tested. No app can guarantee
> every model; this one refuses flash writes it cannot verify.

## Features

- **Model selector + auto-detect** from boot log (SoC/board/prompt) and
  from firmware file header/filename; mismatch warning in the status line.
- **Generic/Unknown mode:** terminal + command box + TFTP + menu catch
  work; flash-write is blocked until model + file + partition are verified.
  RAM load is allowed with a warning.
- **Hard safety blocks** (typed confirmation does *not* override):
  wrong-model HDR1 firmware, image larger than the verified target
  partition (the R3 `mi.trx` overlap lesson), flash-write in Generic
  mode or with unverified partition sizes, menu modes the model does
  not have. Menu 9 / bootloader is never sent automatically.
- **File analyzer:** Xiaomi HDR1 (hardware/version), uImage, TRX (HDR0),
  UBI, SquashFS, FIT, OpenWrt sysupgrade/factory and Breed naming, dumps.
  Stock HDR1 routes to USB `miwifi.bin` / web, never blind Menu 2.
- **TTL:** PL2303 / CP2102 / CH340 / FTDI auto-detect on any COM number
  (chip name shown, not just COM), auto-connect/reconnect.
  ⚠ Qualcomm AX models use **1.8 V TTL** — a 3.3 V module can damage them.
  Stock MediaTek models often ship `uart_en=0` (log visible, input
  ignored) until enabled.
- **Menu catch:** selected digit flooded over TTL at 25/sec until the
  router echoes the choice, then stopped immediately; Y/N, device IP,
  server IP and filename each answered **once** per prompt; stall
  re-arm across disconnects and power cycles.
- **LAN/IP:** live cable detection; PC IP held constant at
  `192.168.31.100` (router `192.168.31.1`), restored if removed
  (Admin), firewall helper, TFTP (UDP 69) with self-test.
- **Click-only commands** filtered by model (R3 boot-flag fix and SSH
  plan are R3-only), manual command box with history and dangerous-
  command warnings, raw terminal always visible.
- Log Copy / Save / Folder / Problem Report / Clear, live diagnosis line.
- English UI.

## Supported model profiles

| Model | SoC | RAM | Flash | Menu catch | Recovery route |
|---|---|---|---|---|---|
| Generic / Unknown | — | — | — | Ralink-style assumed | terminal+TFTP, flash blocked |
| R1D | BCM4709 | 256 MB | 16 MB + HDD | ✖ (CFE) | web |
| R2D | BCM4709C | 256 MB | 512 MB + HDD | ✖ (CFE) | web / USB dev ROM |
| **R3** ✔ proven | MT7620A | 128 MB | 128 MB NAND | ✔ 1/2/3/4 | USB `miwifi.bin` / web |
| R3L = R3C | MT7628 | 64 MB | 16 MB NOR | ✔ assumed | web / TFTP repair |
| R3G | MT7621A | 256 MB | 128 MB NAND | ✔ | USB `miwifi.bin` / Breed |
| R3P | MT7621A | 512 MB | 256 MB NAND | ✔ assumed | USB `miwifi.bin` / Breed |
| R3A | MT7628AN | 64 MB | 16 MB NOR | ✔ assumed | web / TFTP repair |
| R4 | MT7621A | 128 MB | 128 MB NAND | ✔ | web / TFTP repair |
| R4A Gigabit | MT7621A | 128 MB | 16 MB NOR | ✔ assumed | web / TFTP `test.bin` |
| R4A 100M (R4AC) | MT7628 | 64 MB | 16 MB NOR | ✔ assumed | web / TFTP `test.bin` |
| R4C (R4CM) | MT7628 | 64 MB | 16 MB NOR | ✔ assumed | web / TFTP repair |
| R4S | unverified model | — | — | ✖ | verify label first |
| 4Q | QCA9561 | 64 MB | 16 MB NOR | ✖ (CLI) | web / `tftpboot` CLI |
| AX1800 | IPQ6000 | 256 MB | 128 MB | ✖ (CLI) | web / TFTP repair |
| AX3600 | IPQ8071A | 512 MB | 256 MB NAND | ✖ (CLI) | web / TFTP repair |
| AX6000 | IPQ5018 | 512 MB | 128 MB | ✖ (CLI) | web / TFTP repair |
| AX9000 | IPQ8072A | 1 GB | 256 MB NAND | ✖ (CLI) | web / TFTP repair |

Name-collision warnings: R3C = R3L (same device); Mi 4C (R4CM) vs 4Q;
AX1800 (IPQ6000) vs Redmi AX1800 (MT7621); AX6000 (IPQ5018) vs Redmi
AX6000 (MT7986); R4A Gigabit (MT7621) vs 100M (MT7628) firmware/Breed
are **not** interchangeable.

## How to use

1. Run `MiRouterUniversal-v12.exe` as Administrator (needed to hold
   `192.168.31.100` and open UDP 69). Or run the source:
   `python pc/MiRouterUniversal.py` (needs `pyserial`).
2. Select your exact router model (or power the router on with TTL
   connected and let auto-detect fill it — then confirm it yourself).
3. Connect TTL (TX→RX, RX→TX, GND→GND, **no VCC**; check 3.3 V vs 1.8 V)
   and LAN cable PC → router **LAN** port.
4. Select a file — read the analysis + route. Read file + menu together
   before any power cycle.
5. Press a menu button (it arms and catches by itself), then power
   cycle the router. Watch the raw terminal; do not touch power/USB
   while a write percentage is rising.
6. Stuck? Press **Report** and share the Problem Report (check it for
   anything private first).

## Safety warnings

- Flashing the wrong model/file/partition **bricks routers**. Verify
  model, file size/hash and `cat /proc/mtd` partition sizes first.
  Back up the bootloader partition before raw writes.
- Prefer RAM load / vendor USB recovery / Breed over raw flash writes.
- Custom firmware images may contain baked-in Wi-Fi/PPPoE credentials —
  never upload/share them publicly. This repo contains **no firmware
  files and no credentials**.
- This tool is provided as-is; you flash at your own risk.

## Build

Source is a single file: `pc/MiRouterUniversal.py` (Python 3 + Tkinter
+ pyserial). Self-test: `python pc/MiRouterUniversal.py --selftest`.

The Windows `.exe` is a small Go launcher embedding a payload zip
(embedded Python + Tkinter + pyserial + `app.py` = the source above);
on first run it extracts to `%TEMP%\MiRouterUniversal-v12` and runs it.
Rebuild: zip the payload folder as `payload.zip` next to the launcher
`main.go`, then
`GOOS=windows GOARCH=amd64 go build -ldflags="-H windowsgui"`.

## Repo layout

```
pc/MiRouterUniversal.py   # full source (single file)
MiRouterUniversal-v12.exe # ready Windows app (release asset, not in git)
README.md                 # project overview
LICENSE                  # GPL-3.0
.gitignore                # firmware/logs/build artifacts excluded
```

## Sources for model profiles

- OpenWrt wiki / forum device pages and patches (R3, R3C, R3G, R4,
  R4A, R4C, 4Q, AX1800, AX3600, AX6000, AX9000):
  https://openwrt.org/toh/xiaomi/start ,
  https://forum.openwrt.org/t/xiaomi-mi-wifi-3-support/2252 ,
  https://forum.openwrt.org/t/support-for-xiaomi-miwifi-3c/11643 ,
  https://forum.openwrt.org/t/support-for-xiaomi-mi-router-4c-r4cm/36418 ,
  https://forum.openwrt.org/t/support-for-xiaomi-wifi-router-4q/16030 ,
  https://forum.openwrt.org/t/add-support-for-xiaomi-ax1800-wifi-6-router/66911
- Xiaomi HDR1 device IDs: https://github.com/openwrt-xiaomi/xmir-patcher ,
  https://lxr.openwrt.org/source/firmware-utils/src/xiaomifw.c
- Breed index: https://breed.hackpascal.net/
- TFTP repair flow: https://forum.openwrt.org/t/xiaomi-ax3600-bricked/106300

## License

GPL-3.0 — see `LICENSE`.

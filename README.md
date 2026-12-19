# Mi Router Recovery

Unofficial TTL recovery tools for Xiaomi Mi Router models — a **PC app**
(`pc/`, v12) and an **Android app** (`android/`, v19) that work together:
the phone catches the U-Boot menu over USB-TTL while the PC serves the
firmware file over TFTP on the LAN cable.

> **Honest test status:** only the **Mi Router 3 (R3, MT7620)** is proven
> on real hardware (TTL menu catch, TFTP RAM-load, USB stock recovery).
> Every other model is a researched *profile* with conservative safety
> gates — not hardware-tested yet. Reports are welcome via Issues.

## PC app — Mi Router Universal v12 (`pc/`)

Windows recovery helper in one fullscreen split-screen window (controls
left, live log/terminal right).

- **TTL serial terminal** — PL2303 / CP2102 / CH340 / FTDI auto-detect on
  any COM number (chip name shown, not just COM), auto-connect/reconnect.
- **U-Boot menu catch** — Menu 1/2/3/4 digit flooded at 25/sec until the
  router echoes the choice; Y/N, device IP, server IP and filename each
  answered once per prompt; stall re-arm across power cycles.
- **TFTP server** (UDP 69, U-Boot compatible) with self-test; PC IP held
  constant at `192.168.31.100` (router `192.168.31.1`), live LAN cable
  detection, firewall helper.
- **Model selector + auto-detect** from boot log and firmware header;
  profiles for R1D, R2D, R3, R3L/R3C, R3G, R3P, R3A, R4, R4A, R4C, R4S,
  AX1800/AX5, AX3600, AX6000 and Generic/Unknown.
- **File analyzer** — Xiaomi HDR1, uImage, TRX, UBI, SquashFS, FIT,
  OpenWrt sysupgrade/factory, Breed naming, dumps; each file is routed
  the correct way automatically.
- **Hard safety blocks** — wrong-model firmware, oversize image for the
  target partition, and flash-write in Generic mode are refused.
  Menu 9 (bootloader) is never sent automatically.
- Click-only commands filtered by model, manual command box with
  dangerous-command warnings, log Copy/Save, one-click Problem Report.
- English UI. Source is a single Python file (`pc/MiRouterUniversal.py`,
  needs `pyserial`). No ready Windows `.exe` is attached to the
  `android-v19` release yet (the release currently has no binary assets),
  so run it from source for now: `pip install -r pc/requirements.txt`
  then `python pc/MiRouterUniversal.py`.

Full PC details: [README_PC.md](README_PC.md)

## Android app — MI Router Universal v19 (`android/`)

One compact one-screen app: big live terminal in the middle, Menu 1/2/3/4
catch buttons, click-only commands, log copy/save/share, Problem Report.

- **Model selector + auto-detect** from the boot log (board/SoC/model
  strings); same model profiles as the PC app.
- **Menu catch** over USB-TTL at 25x/sec; prompts answered once each;
  stall (>10s no data) re-arms automatically.
- **USB TTL drivers built in** — PL2303, CP2102, CH340, FTDI, generic CDC.
  No external dependencies, no ads, no tracking.
- **Baud selectable** — 115200 8N1 default; tap to cycle
  57600/9600/38400/230400 if text is garbled.
- **Safety** — unknown model = terminal + Menu 1 (RAM load) only; flash
  (Menu 2) needs model + filename + exact size within the profile limit;
  models without a numbered U-Boot menu have menu buttons disabled with
  the reason shown; Menu 9 is never sent; AUTO boot-flag fix is R3 only.
- The Android app does **not** serve TFTP files — pair it with the PC app
  (LAN cable PC → router LAN port) for Menu 1/2 transfers.
- Package `com.mirouter3.serial17`, version 19.0 (versionCode 19),
  minSdk 26. Plain Java, no Gradle: `cd android && ./build.sh`
  (JDK 17+ and Android SDK build-tools 34 required).

![Android app](fastlane/metadata/android/en-US/images/phoneScreenshots/1.jpg)

Full Android details: [README_ANDROID.md](README_ANDROID.md)

## Safety (read this)

- TTL wiring: 3.3V logic, TX→RX, RX→TX, GND→GND. **Never connect VCC.**
  Qualcomm AX models use **1.8V TTL** — a 3.3V module can damage them.
- No firmware files or credentials are included in this repo. Never
  publish firmware with baked-in Wi-Fi/PPPoE credentials.
- Flashing can brick a router. Verify the exact model, file and
  partition sizes before writing.

## License

GPL-3.0 — see [LICENSE](LICENSE).

This is an unofficial community tool, not affiliated with Xiaomi.

# MI Router Universal (Android) v19

TTL serial recovery helper for **all Xiaomi Mi Router models** — one compact
one-screen app: big live terminal in the middle, Menu 1/2/3/4 catch buttons,
click-only commands, log copy/save/share and a Problem Report.

> বাংলা সারাংশ: সব Mi Router মডেলের জন্য একটাই অ্যাপ। Model বেছে নাও বা
> রাউটার চালু করলে boot log থেকে নিজে চিনে নেবে। Terminal সবসময় মাঝখানে
> দেখা যাবে, কিছু কাটবে না। শুধু R3 আসল হার্ডওয়্যারে প্রমাণিত; বাকি
> মডেলগুলো profile অনুযায়ী।

## Features

- **Model selector + auto-detect** from boot log (board/SoC/model strings).
  Profiles: R1D, R2D, R3, R3L, R3C, R3G, R3P, R3A, R4, R4A, R4C, R4S,
  AX1800/AX5, AX3600, AX6000, Generic/Unknown.
- **Menu catch**: digit sent over TTL serial **25x/sec** until the router
  detects it, then Y/N + IP/filename prompts answered **once per prompt**.
  Stall in CONFIRM/INPUTS (>10s no data) re-arms automatically.
- **Baud selectable** (115200 default 8N1; tap baud button to cycle
  57600/9600/38400/230400 if text is garbled).
- **USB TTL drivers built in**: PL2303, CP2102, CH340, FTDI, generic CDC.
- Compact layout: status, Model/Baud, Connect, Menu row (equal widths),
  STOP+File, **terminal fills the middle (always visible)**, command
  input+Send, click-only command chips, Copy/Save/Share/Report/Clear.
  Nothing cut off or below the fold at 360dp width.
- Crash-proof start (no USB work in `onCreate`); crash reason is saved and
  shown on next launch for the Problem Report.

## Safety (read this)

- **Unknown model = terminal + Menu 1 (RAM load) catch only.** Flash is
  blocked until a model is selected or auto-detected.
- **Menu 2 (FLASH) requires** model + file name (`.bin/.trx/.ubi/.img`) +
  exact file size, checked against the profile maximum. On R3/R3G/R3P/R4
  class, Menu 2 writes **both kernel slots ~4MB apart**, so files over
  4MB overlap and corrupt the first slot — the app blocks them.
- Models without a numbered U-Boot menu (R1D, R2D, AX1800, AX3600, AX6000)
  have menu buttons disabled with the reason shown; use the terminal,
  manual commands and vendor recovery.
- **Menu 9 (bootloader) is never sent.**
- AUTO boot-flag fix is **R3 only** (flag values differ per model).
- TTL wiring: 3.3V logic, TX→RX, RX→TX, GND→GND. **Never connect VCC.**
- This app does **not** serve TFTP files — pair it with the PC app
  (LAN cable PC → router LAN port) for Menu 1/2 transfers.
- Never publish firmware files with baked-in Wi-Fi/PPPoE credentials.

## Honest test status

- **R3 (MT7620) + PL2303: proven on real hardware** (Menu 1/4 catch,
  kernel0 RAM load, stock USB recovery).
- All other models: **profile-based** (baud/IP/menu style from public
  sources below), not yet tested on those routers. Reports welcome —
  use the in-app Report button and paste the result.
- Emulator launch test: no device available in the build environment.

## Build from source

Requirements: JDK 17+, Android SDK build-tools 34.0.0 + platform android-34,
`zip`. No Gradle.

```sh
cd android
./build.sh            # writes ../MI_Router_Universal_v19.apk
```

Env overrides: `ANDROID_SDK`, `JAVA_HOME`, `KEYSTORE`, `OUT`.
The signing keystore defaults to `~/.android/debug.keystore` (**outside**
the repo, generated locally if missing). **Never commit a keystore.**

> Release signing note: an APK you build yourself has **your** signature,
> different from the author's release APK. Android will refuse to install
> it over the author's build — uninstall the old app first, then install
> yours (and vice versa).

## Repo layout

```
android/
  AndroidManifest.xml
  build.sh
  res/xml/device_filter.xml
  src/com/mirouter3/serial17/MainActivity.java   (whole app, plain Java)
README.md
LICENSE           (GPL-3.0)
.gitignore
```

## Sources for model profiles

- R3G/R3P/R4/R4A Ralink menu 1/2/3/4, 115200 8N1, kernel slots at
  0x200000/0x600000, Menu 2 writes both:
  https://forum.openwrt.org/t/support-for-xiaomi-wifi-r3p-pro/20290?page=35
  https://forum.openwrt.org/t/xiaomi-mi-wifi-r4-exploration/23322
  https://forum.openwrt.org/t/mi-router-4a-gigabit-edition-stuck-in-initramfs-mode/151177
- R3C/R3L (MT7628), ipaddr 192.168.31.1, serverip 192.168.31.10:
  https://forum.openwrt.org/t/support-for-xiaomi-mi-3c/84973?page=12
- AX3600 serial 115200 8N1, uart_en/boot_wait, TFTP recovery 192.168.31.100:
  https://irq5.io/2020/08/10/custom-firmware-for-the-xiaomi-ax3600-wireless-router/
  https://forum.openwrt.org/t/adding-openwrt-support-for-xiaomi-ax3600-part-1/55049?page=184
- AX6000 UART 115200 8N1, 3.3V only, never VCC:
  https://rny0007.github.io/openwrt-router-hardware-explorer/guides/recovery/xiaomi-redmi-ax6000/

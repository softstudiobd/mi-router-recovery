#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'\nMi Router 3 (R3) — PC Recovery App v11\nSimple, organized Windows app, like the Android app.\n\nWhat it does:\n  * Auto-detects all TTL modules: PL2303 / CP2102 / CH340 / FTDI (VID/PID) —\n    works on any COM number, shows the chip name big\n    ("TTL Module: PL2303 (Prolific) — COM3 ✔ connected"), never just COM.\n    COM selector dropdown + Refresh, auto-connect, auto-reconnect on replug.\n  * LAN cable live detect (Ethernet link checked every ~2s) + PC IP\n    CONSTANT 192.168.31.100 — IP is never auto-detected, it stays fixed:\n    cable plugged later / IP removed -> set again automatically (Admin needed).\n    LAN ✔ + IP ✔ + TFTP ✔ shows "ready to send".\n  * U-Boot Menu 1 / 2 / 3 / 4 — automatic selector buttons for all four.\n    Press a button and it catches the menu itself (digit flood), Y/N -> y,\n    Input 1/2 -> Enter, Input 3 -> filename, all auto.\n  * TFTP server (UDP 69, plain 512-byte, U-Boot compatible) — file preloaded\n    in RAM, whatever name the router asks, the selected file is sent.\n  * Menu 4 command buttons: exact boot-flag fix commands in one click,\n    auto fix too (waits for saveenv Done, then asks before reset).\n  * Live serial log, save log, clear status — no fake status.\n  * v9: Log Copy / Save / Folder, auto-save session log file,\n    one-click Problem Report (copy + file, to send to Muse),\n    live plain-English diagnosis line (where the problem is + what to do),\n    TTL Command panel (manual terminal + U-Boot/Linux quick buttons,\n    history, dangerous-command warnings), stats line, raw view.\n  * Any file works: the app analyzes the selected file (header/size/type)\n    and routes it the correct way automatically (uImage/trx -> Menu 1/2 TFTP,\n    official HDR1 .bin -> USB recovery miwifi.bin, dumps/rootfs/unknown ->\n    guided route with clear confirmations). Full English UI.\n\nSafety:\n  * Stock HDR1 .bin is never sent via Menu 1/2 by default (blocked;\n    only with explicit typed confirmation and a brick warning).\n  * Menu 9 (bootloader) is never sent automatically.\n  * kernel1 "Bad Data CRC" is expected (mi.trx 11.1MB, kernel1/kernel2\n    only 4MB apart, they overlap) — Padavan boots from kernel2.\n'
import hashlib
import os
import platform
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime

APP_NAME = "Mi Router Universal PC Recovery"
APP_VERSION = "v12 universal"
PC_IP = "192.168.31.100"  # CONSTANT — কখনো auto-detect/বদল নয়, এটাই স্থির
ROUTER_IP = "192.168.31.1"
BAUD = 115200
EXPECTED_TRX_SIZE = 11642489
# v11 compact layout: one window, nothing hidden. Terminal row expands;
# every control row is fixed-height and always on screen.
LAYOUT = {
    "geometry": "1180x720", "minsize": (900, 560), "maximized": True,
    "fits": [(1280, 720), (1024, 640)],
    "rows": {"head": 0, "toolbar": 0, "filebar": 1, "menu": 2,
             "bootflags": 3, "clickcmds": 4, "cmdrow": 5,
             "terminal": 0, "logrow": 1},
    "terminal_row_weight": 1, "column_weight": 1,
    "split": True, "split_default": 0.5,
    "click_cols": 4,
}

BOOT_FLAG_COMMANDS = [
    "setenv flag_try_sys1_failed 1",
    "setenv flag_try_sys2_failed 0",
    "setenv flag_last_success 1",
    "saveenv",
    "reset",
]

# ---------------------------------------------------------------- TTL chips
# (VID, PID or None=any, নাম) — সব পরিচিত TTL module
CHIP_TABLE = [
    (0x067B, 0x2303, "PL2303 (Prolific)"),
    (0x067B, None,   "PL2303 family (Prolific)"),
    (0x10C4, 0xEA60, "CP2102 (Silicon Labs)"),
    (0x10C4, None,   "CP210x (Silicon Labs)"),
    (0x1A86, 0x7523, "CH340 / CH340G (WCH)"),
    (0x1A86, 0x5523, "CH341 (WCH)"),
    (0x1A86, None,   "CH340 family (WCH)"),
    (0x0403, 0x6001, "FT232RL (FTDI)"),
    (0x0403, 0x6010, "FT2232 / FT232H (FTDI)"),
    (0x0403, 0x6011, "FT4232 (FTDI)"),
    (0x0403, 0x6014, "FT232H (FTDI)"),
    (0x0403, 0x6015, "FT230X / FT231X (FTDI)"),
    (0x0403, None,   "FTDI"),
]
# auto-detect পছন্দের ক্রম: ব্যবহারকারীর PL2303 আগে
_TTL_PREFERENCE = [(0x067B, None), (0x10C4, None), (0x1A86, None), (0x0403, None)]
_DESC_HINTS = [
    ("PL2303", "PL2303 (Prolific)"), ("PROLIFIC", "PL2303 (Prolific)"),
    ("CP210", "CP2102 (Silicon Labs)"), ("SILICON LABS", "CP210x (Silicon Labs)"),
    ("CH340", "CH340 (WCH)"), ("CH341", "CH341 (WCH)"), ("WCH", "CH340 family (WCH)"),
    ("FT232", "FT232RL (FTDI)"), ("FTDI", "FTDI"),
]


def identify_chip(vid, pid, description=""):
    """TTL chip name from VID/PID (or description if no match)."""
    if vid is not None:
        for v, p, name in CHIP_TABLE:
            if vid == v and (p is None or pid == p):
                return name
    desc = (description or "").upper()
    for hint, name in _DESC_HINTS:
        if hint in desc:
            return name
    return "Unknown USB-Serial"


def pick_ttl_port(ports):
    """ports: [{device,vid,pid,chip,...}] -> best TTL adapter or None."""
    if not ports:
        return None
    for vid, _ in _TTL_PREFERENCE:
        for p in ports:
            if p.get("vid") == vid:
                return p
    for p in ports:  # description দিয়ে চেনা গেলেও নাও
        if p.get("chip") and "Unknown" not in p["chip"]:
            return p
    return ports[0]


def list_serial_ports():
    """Real COM port list (pyserial). [] if pyserial is missing."""
    try:
        from serial.tools import list_ports
    except Exception:
        return []
    out = []
    for p in list_ports.comports():
        desc = p.description or ""
        out.append({
            "device": p.device, "vid": p.vid, "pid": p.pid,
            "description": desc, "hwid": p.hwid or "",
            "chip": identify_chip(p.vid, p.pid, desc),
        })
    out.sort(key=lambda x: x["device"])
    return out


def _vidpid_text(vid, pid):
    if vid is None:
        return ""
    return f"VID:PID {vid:04X}:{(pid or 0):04X}"


def ttl_chip_label(port):
    """Chip name first — if unknown, also shows description + VID:PID,
    so detection is visible. port: dict (device/chip/description/vid/pid)."""
    chip = (port or {}).get("chip") or "Unknown USB-Serial"
    if "Unknown" in chip:
        extra = []
        desc = ((port or {}).get("description") or "").strip()
        if desc:
            extra.append(desc)
        vp = _vidpid_text((port or {}).get("vid"), (port or {}).get("pid"))
        if vp:
            extra.append(vp)
        if extra:
            chip = f"{chip} ({', '.join(extra)})"
    return chip


def port_label(port):
    """Selector text — chip first, then COM: 'PL2303 (Prolific) — COM3'."""
    return f"{ttl_chip_label(port)} — {port.get('device', '?')}"


def device_from_label(label):
    """Extract COM from selector text (chip first is fine)."""
    m = re.search(r"\b(COM\d+)\b", label or "", re.IGNORECASE)
    return m.group(1).upper() if m else ""


def ttl_display(port, connected):
    """Big TTL line for banner/status — never just 'COM3'."""
    if not port:
        return "TTL Module: ❌ not found — searching… (plug in the module)"
    state = "✔ connected" if connected else "detected, connecting…"
    return f"TTL Module: {port_label(port)} {state}"


# ---------------------------------------------------------------- file check
def is_stock_hdr1(data):
    """Whether it has the Xiaomi stock firmware HDR1 header."""
    return bool(data) and data[:4] == b"HDR1"


def check_file_for_mode(data, mode, confirmed=False, name="", model_id="generic"):
    """(ok, English message) - any-file routing for Menu 1/2.

    uImage/trx: OK. HDR1 stock: USB recovery route (TFTP only with
    typed confirmation, confirmed=True). rootfs/kernel_fixed: SSH
    plan route. Dump/unknown/bad header: generic TFTP only with
    typed confirmation. No file is rejected just for being unknown.
    """
    if mode in (1, 2) and not data:
        return False, "Choose a file first (any file)."
    if mode not in (1, 2):
        return True, ""
    analysis = analyze_file(data, name)
    ok, _action, msg = universal_route_decision(
        analysis, mode, model_id=model_id, confirmed=confirmed)
    return ok, ("" if ok else msg)


# পরিচিত ফাইল (size + SHA-256 দিয়ে চেনা) — 2026-12-14 যাচাই করা
KNOWN_FILES = {
    "494aba6fd378501e9db16aed578f162e74c21537b66e7811964c239a7d9beaab":
        ("mi_trx", "Padavan mi.trx (11,642,489) — Menu 2 TFTP flash file."),
    "cc9294b3463fd61f8e6e8d7527cf7d18324a1ae1ffbc0a24442bea641f3c86da":
        ("kernel1_orig", 'Original kernel1.bin — wrong header (claims 11,642,425, '
         'file is only 1,310,720). Do not boot/write this! Use kernel1_fixed.bin.'),
    "1e00bfeb7775d139609eafe3667f77995955ba293afb780ad1d89dfdd6ae8716":
        ("kernel1_fixed", 'kernel1_fixed.bin (header fixed) — over SSH '
         'write to the kernel1 partition with mtd write (see SSH plan below).'),
    "9f5625444a102c46725c0ff6ca96a522f9af37fb44aee28f859aa341353de361":
        ("rootfs0", 'rootfs0.bin - write to the rootfs0 partition with mtd write over SSH (see SSH plan below).'),
    "c4be28f3f0945f6fc22bda10fab39f6c937f49d7107137d9272a71a4271c51d5":
        ("stock22641", 'Verified stock R3 2.26.41 miwifi.bin — USB recovery only '
         '(named miwifi.bin in pendrive root). Not via Menu 1/2.'),
}
PADAVAN_KINDS = ("mi_trx", "kernel1_orig", "kernel1_fixed", "rootfs0")
CRED_WARNING = ('⚠ This Padavan file has WiFi/PPPoE passwords built in — '
                'do not share publicly.')

# SSH one-shot plan (ONE_SHOT_PLAN_BN) — শর্ত: router stock-এ boot করছে,
# SSH চালু, root login হচ্ছে। প্রতিটা gate না মিললে থামুন।
SSH_PLAN = [
    ("Gate 0 — check partitions (kernel1 00400000, rootfs0 02000000)",
     "cat /proc/mtd"),
    ("Gate 1 — Bootloader backup (pendrive must be plugged in)",
     "dd if=/dev/mtd1 of=/extdisks/sda1/Bootloader.bin"),
    ("Gate 1 — backup size must be 262144",
     "ls -l /extdisks/sda1/Bootloader.bin"),
    ("Gate 2 — copy files (put kernel1_fixed.bin + rootfs0.bin on pendrive)",
     "cp /extdisks/sda1/kernel1_fixed.bin /tmp/kernel1.bin"),
    ("Gate 2 — copy file",
     "cp /extdisks/sda1/rootfs0.bin /tmp/rootfs0.bin"),
    ("Gate 2 — sizes must be 1310720 and 10331769",
     "ls -l /tmp/kernel1.bin /tmp/rootfs0.bin"),
    ("Gate 2 — SHA must be 1e00bfeb…8716",
     "sha256sum /tmp/kernel1.bin"),
    ("Gate 2 — SHA must be 9f562544…e361",
     "sha256sum /tmp/rootfs0.bin"),
    ("Gate 3 — nvram flag", "nvram set flag_try_sys1_failed=0"),
    ("Gate 3 — nvram flag", "nvram set flag_try_sys2_failed=0"),
    ("Gate 3 — nvram flag", "nvram set flag_last_success=1"),
    ("Gate 3 — nvram flag", "nvram set flag_boot_rootfs=1"),
    ("Gate 3 — nvram flag", "nvram set boot_wait=on"),
    ("Gate 3 — nvram flag", "nvram set uart_en=1"),
    ("Gate 3 — nvram flag", "nvram set ssh_en=1"),
    ("Gate 3 — commit", "nvram commit"),
    ("Gate 3 — verify: answer must be 1", "nvram get flag_last_success"),
    ("Gate 3 — verify: answer must be 0", "nvram get flag_try_sys1_failed"),
    ("Gate 3 — verify: answer must be 0", "nvram get flag_try_sys2_failed"),
    ("Gate 3 — verify: answer must be 1", "nvram get flag_boot_rootfs"),
    ("Gate 4 — write kernel1", "mtd write /tmp/kernel1.bin kernel1"),
    ("Gate 4 — verify (no match = no reboot)", "mtd verify /tmp/kernel1.bin kernel1"),
    ("Gate 4 — write rootfs0", "mtd write /tmp/rootfs0.bin rootfs0"),
    ("Gate 4 — verify (no match = no reboot)", "mtd verify /tmp/rootfs0.bin rootfs0"),
    ("Reboot only if every gate passes, then wait 3 minutes", "reboot"),
]


def identify_file(data):
    """(kind, English description) — known file / HDR1 / bad uImage header."""
    if not data:
        return "none", ""
    sha = hashlib.sha256(data).hexdigest()
    if sha in KNOWN_FILES:
        return KNOWN_FILES[sha]
    if is_stock_hdr1(data):
        return "stock_hdr1", ('Stock firmware (HDR1) — USB recovery only '
                              '(named miwifi.bin on pendrive) / web upgrade. '
                              'Not via Menu 1/2.')
    if len(data) >= 64 and data[:4] == b"\x27\x05\x19\x56":
        ih_size = struct.unpack(">I", data[12:16])[0]
        if ih_size + 64 != len(data):
            return "bad_header", (
                f"⛔ uImage header is wrong: header says {ih_size + 64:,} bytes, the file is actually {len(data):,} bytes. Do not boot/write this — use kernel1_fixed.bin.")
        return "uimage", "uImage kernel file."
    return "unknown", "Unknown file — do not flash unless you are sure."

# ------------------------------------------------- v9: any-file analysis
# The app analyzes ANY selected file and routes it the correct way.
# Known-file hashes are information only, never a requirement.
DUMP_SIZES = {
    262144: ("bootloader dump (256 KB)", "Bootloader"),
    65536: ("small partition dump (64 KB, Config/Factory?)", "Factory/Config"),
    4194304: ("kernel partition dump (4 MB)", "kernel1/kernel2"),
    33554432: ("rootfs partition dump (32 MB)", "rootfs"),
    67108864: ("half-flash dump (64 MB)", "half NAND"),
    134217728: ("FULL NAND dump (128 MB)", "full NAND"),
    135266304: ("FULL NAND dump with OOB (129 MB)", "full NAND+OOB"),
}
_DUMP_NAME_HINTS = ("dump", "nand", "mtd", "bootloader", "u-boot", "uboot",
                    "factory", "backup", "fullflash", "full_flash")
# Mi Router 3 (R3) NAND layout — confident regions only. kernel writes
# proven by serial log: sys1 at 0x200000, sys2 at 0x600000. Verify with
# "cat /proc/mtd" on the router before restoring anything.
R3_PARTITION_MAP = [
    ("Bootloader", 0x000000, 0x040000),
    ("Config",     0x040000, 0x010000),
    ("Factory",    0x050000, 0x010000),
    ("kernel1",    0x200000, 0x400000),
    ("kernel2",    0x600000, 0x400000),
]
FULL_NAND_SIZES = {134217728, 135266304, 138412032, 67108864}
_PART_NAME_HINTS = [
    ("bootloader", "Bootloader"), ("u-boot", "Bootloader"),
    ("uboot", "Bootloader"), ("factory", "Factory"),
    ("config", "Config"), ("cfg", "Config"),
    ("kernel0", "kernel0"), ("kernel1", "kernel1"),
    ("kernel2", "kernel2"), ("rootfs0", "rootfs0"),
    ("rootfs", "rootfs0"),
]


def partition_from_name(name):
    low = (name or "").lower()
    for hint, part in _PART_NAME_HINTS:
        if hint in low:
            return part
    return ""


def scan_dump_images(data):
    """Find uImage / SquashFS images inside a dump by magic.
    -> [{offset, kind, size}] (size from header when known)."""
    found = []
    if not data:
        return found
    for m in re.finditer(b"\x27\x05\x19\x56", data):
        off = m.start()
        if off + 64 <= len(data):
            ih = struct.unpack(">I", data[off + 12:off + 16])[0]
            if 0 < ih <= len(data):
                found.append({"offset": off, "kind": "uImage",
                              "size": min(ih + 64, len(data) - off)})
    for m in re.finditer(b"hsqs", data):
        off = m.start()
        if off + 40 <= len(data):
            used = struct.unpack("<Q", data[off + 40:off + 48])[0] \
                if off + 48 <= len(data) else 0
            if 0 < used <= len(data) - off:
                found.append({"offset": off, "kind": "squashfs",
                              "size": int(used)})
    # de-dupe overlapping uImage hits inside another image
    found.sort(key=lambda x: x["offset"])
    out, end = [], -1
    for f in found:
        if f["offset"] >= end:
            out.append(f)
            end = f["offset"] + max(f["size"], 1)
    return out


def extract_dump_partitions(data, folder):
    """Extract R3 partitions + scanned images to folder with manifest.
    -> (manifest_path, [ {name, offset, size, sha} ])"""
    os.makedirs(folder, exist_ok=True)
    rows = []
    def save(name, off, blob):
        path = os.path.join(folder, name)
        with open(path, "wb") as fh:
            fh.write(blob)
        rows.append({"name": name, "offset": off, "size": len(blob),
                     "sha": hashlib.sha256(blob).hexdigest()})
    for part, off, size in R3_PARTITION_MAP:
        if off + size <= len(data):
            save(part + ".bin", off, data[off:off + size])
    for img in scan_dump_images(data):
        ext = ".trx" if img["kind"] == "uImage" else ".squashfs"
        save(f"image_{img['kind']}_at_0x{img['offset']:X}{ext}",
             img["offset"],
             data[img["offset"]:img["offset"] + img["size"]])
    manifest = os.path.join(folder, "MANIFEST.txt")
    with open(manifest, "w", encoding="utf-8") as fh:
        fh.write("Mi Router 3 dump extraction\n"
                 f"source size: {len(data):,} bytes\n"
                 f"source sha256: {hashlib.sha256(data).hexdigest()}\n"
                 "Verify partition sizes with 'cat /proc/mtd' on the "
                 "router before restoring. Bootloader restore is "
                 "brick-risk: never casual, never Menu 9.\n\n")
        for r in rows:
            fh.write(f"{r['name']}  offset=0x{r['offset']:X}  "
                     f"size={r['size']:,}  sha256={r['sha']}\n")
    return manifest, rows



def analyze_file(data, name=""):
    """Analyze any file: {kind,label,route,desc,magic,size,sha,confirm_word}

    route: 'tftp' (Menu 1/2 OK), 'usb_recovery' (HDR1 stock),
    'ssh_plan' (rootfs/kernel_fixed), 'confirm_tftp' (dump/unknown/bad
    header — generic TFTP only after typed confirmation).
    """
    data = data or b""
    size = len(data)
    magic = data[:4].hex(" ") if data else ""
    sha = hashlib.sha256(data).hexdigest() if data else ""
    kind, desc = identify_file(data)
    lname = (name or "").lower()
    hdr1 = parse_hdr1(data)
    out = {"kind": kind, "label": desc, "route": "confirm_tftp",
           "desc": desc, "magic": magic, "size": size, "sha": sha,
           "confirm_word": "SEND", "partition": "",
           "hdr1_hardware": hdr1["hardware"],
           "hdr1_version": hdr1["version"],
           "model_hint": model_hint_from_name(name)}
    if not data:
        out.update(kind="none", label="No file", route="none",
                   desc="Choose a file first.")
        return out
    if kind in ("stock_hdr1", "stock22641"):
        out.update(
            label=("Official Xiaomi stock firmware (HDR1"
                   + (f" {out['hdr1_hardware']}" if out["hdr1_hardware"]
                      else "")
                   + (f" {out['hdr1_version']}" if out["hdr1_version"]
                      else "") + " .bin)"),
            route="usb_recovery", confirm_word="SEND",
            desc="Official stock firmware. Correct route: USB recovery "
                 "(copy renamed to miwifi.bin on a pendrive, hold Reset "
                 "while powering on). Sending it via Menu 1/2 TFTP can "
                 "corrupt the router - that is how kernel0 gets "
                 "overwritten. TFTP is possible only with typed "
                 "confirmation.")
        return out
    if kind == "mi_trx":
        out.update(label="Padavan mi.trx (known file)", route="tftp",
                   desc="Padavan firmware image. Menu 1 (RAM) / Menu 2 "
                        "(flash) via TFTP.")
        return out
    if kind == "kernel1_fixed":
        out.update(label="kernel1_fixed.bin (kernel partition image)",
                   route="ssh_plan",
                   desc="Correct route: SSH one-shot plan (mtd write to "
                        "kernel1). TFTP serve is possible with typed "
                        "confirmation.")
        return out
    if kind in ("rootfs0",) or data[:4] == b"hsqs":
        out.update(kind="rootfs_squashfs",
                   label="rootfs SquashFS image",
                   route="ssh_plan",
                   desc="SquashFS root filesystem. Correct route: SSH "
                        "one-shot plan (mtd write to rootfs0). TFTP "
                        "serve is possible with typed confirmation.")
        return out
    if kind == "uimage":
        out.update(label="uImage kernel/firmware image", route="tftp",
                   desc="uImage with a correct header. Menu 1 (RAM) / "
                        "Menu 2 (flash) via TFTP.")
        return out
    if kind in ("kernel1_orig", "bad_header"):
        out.update(label="uImage with WRONG header",
                   route="confirm_tftp",
                   desc=desc + " Sending it can fail to boot or corrupt "
                        "flash. Generic TFTP only with typed "
                        "confirmation.")
        return out
    part_by_name = partition_from_name(lname)
    if size in FULL_NAND_SIZES or (size >= 60000000 and
                                   any(h in lname
                                       for h in _DUMP_NAME_HINTS)):
        out.update(kind="dump", label="FULL NAND dump (128 MB class)",
                   route="confirm_tftp", partition="full NAND",
                   confirm_word="DUMP",
                   desc="Full flash dump. Correct route: press "
                        "'Extract partitions' to split Bootloader / "
                        "Config / Factory / kernel images into a folder "
                        "with hashes, then restore only the needed "
                        "partition by its proper route. Never write the "
                        "whole dump via Menu 2. Verify it is from THIS "
                        "R3, not R3G/R3P/R3D.")
        return out
    if part_by_name and kind == "unknown":
        word = "BOOTLOADER" if part_by_name == "Bootloader" else "DUMP"
        out.update(kind="dump",
                   label=f"{part_by_name} partition dump",
                   route="confirm_tftp", partition=part_by_name,
                   confirm_word=word,
                   desc=f"Looks like the {part_by_name} partition "
                        f"({size:,} bytes). Restore only to the "
                        f"{part_by_name} partition, only if from THIS "
                        "R3. " + ("Bootloader = brick risk, never "
                                  "casual, never Menu 9."
                                  if part_by_name == "Bootloader"
                                  else "Generic TFTP only after typed "
                                       "confirmation."))
        return out
    # dump detection by exact size (+ name hints for smaller partitions)
    if size in DUMP_SIZES and (size >= 67108864
                               or any(h in lname
                                      for h in _DUMP_NAME_HINTS)):
        label, part = DUMP_SIZES[size]
        out.update(kind="dump", label="Dump file: " + label,
                   route="confirm_tftp", partition=part,
                   confirm_word="BOOTLOADER" if part == "Bootloader"
                   else "DUMP",
                   desc="This looks like a " + label + " (" + part +
                        "). Restoring a dump is dangerous: wrong model "
                        "or wrong partition = brick. Check it is from "
                        "THIS Mi Router 3 (R3), not R3G/R3P/R3D. The "
                        "app will never auto-write a dump or use Menu 9 "
                        "by itself; generic TFTP serve only after typed "
                        "confirmation" +
                        (" and the size is verified 262144 bytes."
                         if part == "Bootloader" else "."))
        return out
    if data[:4] == b"HDR0":
        out.update(kind="trx", label="TRX firmware image (HDR0)",
                   route="confirm_tftp",
                   desc="TRX container (Padavan/OpenWrt class). Verify "
                        "it is built for THIS exact model and fits the "
                        "target partition before any flash. Generic "
                        "TFTP only after typed confirmation.")
        return out
    if data[:4] == b"UBI#":
        out.update(kind="ubi", label="UBI image",
                   route="confirm_tftp",
                   desc="UBI volume image. Correct route is usually "
                        "ubiformat/SSH on the router, not Menu 2. "
                        "Generic TFTP only after typed confirmation.")
        return out
    if data[:4] == b"\xd0\x0d\xfe\xed":
        out.update(kind="fit", label="FIT image (device-tree kernel)",
                   route="confirm_tftp",
                   desc="FIT/uImage-legacy successor used by Qualcomm "
                        "models. Verify exact model first. Generic "
                        "TFTP only after typed confirmation.")
        return out
    if "sysupgrade" in lname or "factory" in lname or "breed" in lname:
        kind2 = ("breed" if "breed" in lname else
                 "sysupgrade" if "sysupgrade" in lname else "factory")
        out.update(kind=kind2,
                   label=f"{kind2} image (by filename)",
                   route="confirm_tftp",
                   desc="Filename says " + kind2 + ". Verify it is for "
                        "THIS exact model (filename model hint: " +
                        (out["model_hint"] or "none") + ") and use its "
                        "proper route (web/Breed/SSH), not blind Menu 2. "
                        "Generic TFTP only after typed confirmation.")
        return out
    out.update(kind="unknown",
               label="Unknown file type",
               route="confirm_tftp",
               desc="Header magic bytes: " + (magic or "none") +
                    ". Type not recognized. Generic TFTP mode can "
                    "serve it under whatever filename the router "
                    "requests, after typed confirmation. Only send "
                    "files you trust for this router.")
    return out


def file_one_line(name, analysis):
    route_txt = {"tftp": "Menu 1/2 TFTP ✔",
                 "usb_recovery": "USB recovery miwifi.bin (NOT Menu 2)",
                 "ssh_plan": "SSH one-shot plan",
                 "confirm_tftp": "needs confirmation before any send",
                 "none": "no file"}.get(analysis.get("route", ""), "?")
    return (f"{name} — {analysis.get('label','')} "
            f"({analysis.get('size',0):,} bytes) → {route_txt}")


def route_decision(analysis, mode, confirmed=False):
    """(ok, action, English message) for Menu 1/2 file routing."""
    if mode not in (1, 2):
        return True, "none", ""
    if not analysis or analysis.get("route") == "none":
        return False, "none", "Choose a file first (any file)."
    route = analysis["route"]
    if route == "tftp":
        return True, "tftp", ""
    if confirmed:
        return True, "tftp_confirmed", ""
    if route == "usb_recovery":
        return False, "usb_recovery", (
            "This is official stock firmware (HDR1). Do NOT send it "
            "via Menu 1/2 - use USB recovery: prepare miwifi.bin on a "
            "pendrive, plug it in, hold Reset while powering on. "
            "Force TFTP only with typed confirmation.")
    if route == "ssh_plan":
        return False, "ssh_plan", (
            analysis["label"] + ": correct route is the SSH one-shot "
            "plan (button below). TFTP serve only with typed "
            "confirmation.")
    return False, "confirm_tftp", (
        analysis["label"] + ": " + analysis["desc"])


def typed_confirm_ok(word, typed):
    return bool(word) and (typed or "").strip().upper() == word.upper()


def prepare_miwifi_bin(data, folder):
    """Copy stock firmware to folder/miwifi.bin for USB recovery."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "miwifi.bin")
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def tftp_serve_name(requested, selected):
    """Generic TFTP: whatever name the router asks, serve selected file."""
    return selected or requested or "mi.trx"


def sanitize_send_name(name):
    base = os.path.basename(name or "mi.trx")
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return base or "mi.trx"



# ------------------------------------------------- v12: universal models
# Honest scope: only R3 is hardware-proven by the author. Other profiles
# are researched (OpenWrt wiki / vendor specs, see README sources) and
# safety-gated: unknown partition/menu => flash-write routes stay blocked.
# menus: {mode: label} for Ralink-style U-Boot menus that this app can
# catch by digit flood; None = no such menu known -> buttons disabled.
_RALINK_MENUS = {1: "1 RAM load", 2: "2 Flash TFTP", 3: "3 Boot flash",
                 4: "4 Command line"}
def _prof(name, soc, ram, flash, menus=None, recovery="USB miwifi.bin / web",
          baud=115200, hw=(), detect=(), partitions=None, notes="",
          commands=("linux",)):
    return {"name": name, "soc": soc, "ram_mb": ram, "flash": flash,
            "menus": menus, "recovery": recovery, "baud": baud,
            "hw_ids": tuple(hw), "detect": tuple(detect),
            "partitions": partitions or {}, "notes": notes,
            "commands": tuple(commands), "ip": ROUTER_IP}

MODEL_PROFILES = {
 "generic": _prof("Generic / Unknown Mi Router", "unknown", 0, "unknown",
    menus=_RALINK_MENUS, recovery="terminal + TFTP only (flash blocked)",
    notes="Flash-write blocked until model+file+partition verified. "
          "RAM load allowed with warning."),
 "r1d": _prof("Mi Router R1D", "Broadcom BCM4709C", 256, "16MB + HDD",
    hw=("R1D",), detect=("bcm4709", "r1d"),
    notes="No Ralink menu; use vendor recovery/web. Profile only."),
 "r2d": _prof("Mi Router R2D", "Broadcom BCM4709C", 256, "512MB NAND + HDD",
    hw=("R2D",), detect=("bcm4709", "r2d"),
    notes="No Ralink menu; use vendor recovery/web. Profile only."),
 "r3": _prof("Mi Router 3 (R3)", "MediaTek MT7620A", 128, "128MB NAND",
    menus=_RALINK_MENUS, hw=("R3",),
    detect=("mt7620", "ralink apsoc", "board: ralink"),
    partitions={"kernel1": 0x400000, "kernel2": 0x400000,
                "rootfs0": 0x2000000, "Bootloader": 0x40000},
    notes="HARDWARE-PROVEN. Menu 2 writes at 0x200000 AND 0x600000: "
          "an image bigger than 4MB overlaps and corrupts kernel1. "
          "Oversize flash is blocked.",
    commands=("linux", "uboot", "r3flags", "nvram")),
 "r3l": _prof("Mi Router 3C / 3 Lite (R3L=R3C)", "MediaTek MT7628", 64, "16MB NOR",
    menus=_RALINK_MENUS, hw=("R3L",), detect=("r3l",),
    notes="Ralink-style menu assumed; partition sizes unverified, "
          "so flash-write stays blocked. Profile only.",
    commands=("linux", "uboot", "nvram")),
 "r3c": _prof("Mi Router 3C (R3C, same as R3L)", "MediaTek MT7628", 64, "16MB NOR",
    menus=_RALINK_MENUS, hw=("R3C",), detect=("mt7628", "r3c"),
    notes="Partition sizes unverified; flash-write blocked. Profile only.",
    commands=("linux", "uboot", "nvram")),
 "r3g": _prof("Mi Router 3G (R3G)", "MediaTek MT7621A", 256, "128MB NAND",
    menus=_RALINK_MENUS, hw=("R3G",), detect=("r3g",),
    recovery="USB miwifi.bin / Breed / web",
    notes="No Ralink digit menu in stock U-Boot; Breed is the common "
          "recovery. Profile only.", commands=("linux", "nvram")),
 "r3p": _prof("Mi Router 3 Pro (R3P)", "MediaTek MT7621A", 512,
    "256MB NAND", menus=_RALINK_MENUS, hw=("R3P",), detect=("r3p",),
    recovery="USB miwifi.bin / Breed / web",
    notes="Profile only.", commands=("linux", "nvram")),
 "r3a": _prof("Mi Router 3A (R3A)", "MediaTek MT7628AN", 64, "16MB NOR",
    menus=_RALINK_MENUS, hw=("R3A",), detect=("r3a",), recovery="web / TFTP repair tool (no USB)",
    notes="Profile only.", commands=("linux", "nvram")),
 "r4": _prof("Mi Router 4 (R4)", "MediaTek MT7621A", 128, "128MB NAND",
    menus=_RALINK_MENUS, hw=("R4",), detect=("mi router 4",), recovery="web / TFTP repair tool (no USB)",
    notes="Profile only.", commands=("linux", "nvram")),
 "r4a_giga": _prof("Mi Router 4A Gigabit (R4A)", "MediaTek MT7621A", 128,
    "16MB", hw=("R4A",), detect=("r4a", "4a gigabit"),
    menus=_RALINK_MENUS, recovery="web / TFTP test.bin repair tool (no USB)",
    notes="Profile only.", commands=("linux", "nvram")),
 "r4a_100m": _prof("Mi Router 4A 100M (R4AC)", "MediaTek MT7628", 64,
    "16MB", menus=_RALINK_MENUS, hw=("R4AC",), detect=("r4ac",),
    notes="Partition sizes unverified; flash-write blocked. Profile only.",
    commands=("linux", "uboot", "nvram")),
 "r4c": _prof("Mi Router 4C (R4C)", "MediaTek MT7628", 64, "16MB",
    menus=_RALINK_MENUS, hw=("R4C",), detect=("r4c",),
    notes="Partition sizes unverified; flash-write blocked. Profile only.",
    commands=("linux", "uboot", "nvram")),
 "r4s": _prof("Mi Router 4S (R4S) — UNVERIFIED model", "unknown", 0, "unknown",
    hw=("R4S",), detect=("r4s",), recovery="verify label photo first",
    notes="No Xiaomi R4S router found in research. Treat as Generic: "
          "flash blocked until the exact label/model is verified."),
 "4q": _prof("Mi Router 4Q", "Qualcomm QCA9561", 64, "16MB NOR",
    hw=("4Q",), detect=("qca9561", "qca9563", "4q"), recovery="web / U-Boot tftpboot CLI (Enter to interrupt, no digit menu)",
    notes="Profile only."),
 "ax1800": _prof("Mi Router AX1800", "Qualcomm IPQ6000", 256, "128MB NAND",
    hw=("RA67", "RM1800", "AX1800"), detect=("ipq6000", "ax1800"),
    recovery="web / TFTP repair tool, PC 192.168.31.100 (no USB recovery)",
    notes="Qualcomm U-Boot CLI, no Ralink menu. ⚠ TTL is 1.8V on AX models — a 3.3V TTL module can damage it. Profile only."),
 "ax3600": _prof("Mi Router AX3600", "Qualcomm IPQ8071A", 512, "256MB NAND",
    hw=("R3600", "AX3600"), detect=("ipq807", "ax3600"),
    recovery="web / TFTP repair tool, PC 192.168.31.100 (no USB recovery)",
    notes="Qualcomm U-Boot CLI, no Ralink menu. ⚠ TTL is 1.8V on AX models — a 3.3V TTL module can damage it. Profile only."),
 "ax6000": _prof("Mi Router AX6000", "Qualcomm IPQ5018", 512, "128MB NAND",
    hw=("RA72", "AX6000"), detect=("ipq5018", "ax6000"),
    recovery="web / TFTP repair tool, PC 192.168.31.100 (no USB recovery)",
    notes="Qualcomm U-Boot CLI, no Ralink menu. ⚠ TTL is 1.8V on AX models — a 3.3V TTL module can damage it. Profile only."),
 "ax9000": _prof("Mi Router AX9000", "Qualcomm IPQ8072A", 1024,
    "256MB NAND", hw=("RA70", "AX9000"), detect=("ipq807", "ax9000"),
    recovery="web / TFTP repair tool, PC 192.168.31.100 (no USB recovery)",
    notes="Qualcomm U-Boot CLI, no Ralink menu. ⚠ TTL is 1.8V on AX models — a 3.3V TTL module can damage it. Profile only."),
}
MODEL_ORDER = ["generic", "r1d", "r2d", "r3", "r3l", "r3c", "r3g", "r3p",
               "r3a", "r4", "r4a_giga", "r4a_100m", "r4c", "r4s", "4q",
               "ax1800", "ax3600", "ax6000", "ax9000"]

def profile_of(model_id):
    return MODEL_PROFILES.get(model_id or "generic",
                              MODEL_PROFILES["generic"])

def model_label(model_id):
    p = profile_of(model_id)
    return f"{p['name']} — {p['soc']}, RAM {p['ram_mb'] or '?'}MB, {p['flash']}"

def menu_labels(model_id):
    """{mode: (label, enabled, reason)} adapted to the profile."""
    p = profile_of(model_id)
    out = {}
    func = {1: "RAM load", 2: "Flash via TFTP", 3: "Boot flash",
            4: "Command line"}
    for m in (1, 2, 3, 4):
        if p["menus"] and m in p["menus"]:
            out[m] = (p["menus"][m], True, "")
        else:
            out[m] = (f"{m} {func[m]} ✖", False,
                      f"{p['name']} has no Ralink-style Menu {m} in "
                      f"stock U-Boot. Recovery: {p['recovery']}.")
    return out

def parse_hdr1(data):
    """Best-effort HDR1 header parse -> {hardware, version} (may be '')."""
    out = {"hardware": "", "version": ""}
    if not is_stock_hdr1(data):
        return out
    head = data[:4096]
    for mid in MODEL_ORDER:
        for hw in profile_of(mid)["hw_ids"]:
            if re.search(rb"(?<![A-Z0-9])" + hw.encode() +
                         rb"(?![A-Z0-9])", head):
                # longest hw id wins (R3G before R3)
                if len(hw) > len(out["hardware"]):
                    out["hardware"] = hw
    m = re.search(rb"(\d+\.\d+\.\d+)", head)
    if m:
        out["version"] = m.group(1).decode()
    return out

def model_from_hw(hw):
    for mid in MODEL_ORDER:
        if hw and hw in profile_of(mid)["hw_ids"]:
            return mid
    return ""

def model_hint_from_name(name):
    low = (name or "").lower().replace("-", "_")
    hints = [("ax9000", "ax9000"), ("ax6000", "ax6000"),
             ("ax3600", "ax3600"), ("ax1800", "ax1800"),
             ("r4ac", "r4a_100m"), ("r4a", "r4a_giga"), ("r4c", "r4c"),
             ("r4s", "r4s"), ("r3g", "r3g"), ("r3p", "r3p"),
             ("r3l", "r3l"), ("r3c", "r3c"), ("r3a", "r3a"),
             ("r1d", "r1d"), ("r2d", "r2d"), ("4q", "4q"),
             ("r3_", "r3"), ("mi_3", "r3"), ("mi3", "r3")]
    for hint, mid in hints:
        if hint in low:
            return mid
    return ""

def detect_model_from_log(text):
    """(model_id, evidence) from boot-log text, or ('', '')."""
    low = (text or "").lower()
    if not low:
        return "", ""
    # specific model tokens first
    for mid in MODEL_ORDER[1:]:
        for tok in profile_of(mid)["detect"]:
            if tok in ("mt7620", "mt7621", "mt7628", "bcm4709",
                       "ipq807", "ralink apsoc", "board: ralink"):
                continue
            if tok in low:
                return mid, tok
    if "mt7620" in low or "ralink apsoc" in low or "mt7620 #" in low:
        return "r3", "MT7620 (R3-class; confirm exact model)"
    if "mt7621" in low:
        return "r3g", "MT7621 (R3G/R3P/R4-class; confirm exact model)"
    if "mt7628" in low:
        return "r3c", "MT7628 (R3C/R4C-class; confirm exact model)"
    if "ipq6000" in low:
        return "ax1800", "IPQ6000"
    if "ipq5018" in low:
        return "ax6000", "IPQ5018"
    if "ipq807" in low:
        return "ax3600", "IPQ807x (AX3600/AX9000-class; confirm)"
    if "bcm4709" in low:
        return "r1d", "BCM4709 (R1D/R2D-class; confirm exact model)"
    if "qca9563" in low:
        return "4q", "QCA9563"
    return "", ""

def universal_route_decision(analysis, mode, model_id="generic",
                             confirmed=False):
    """Model-aware gate on top of route_decision. (ok, action, msg).

    Hard blocks (typed confirmation does NOT override): wrong-model
    HDR1 file, oversize image for the verified target partition,
    flash-write in Generic mode or with unverified partitions, and
    menu modes the profile does not have. RAM load (mode 1) stays
    allowed with the normal confirmation flow."""
    p = profile_of(model_id)
    labels = menu_labels(model_id)
    if mode in labels and not labels[mode][1]:
        return False, "no_menu", labels[mode][2]
    if not analysis or mode not in (1, 2):
        return route_decision(analysis, mode, confirmed=confirmed)
    hw = analysis.get("hdr1_hardware", "")
    file_model = model_from_hw(hw) or analysis.get("model_hint", "")
    if hw and model_id != "generic" and file_model and \
            file_model != model_id:
        return False, "wrong_model", (
            f"⛔ WRONG MODEL file: this HDR1 firmware is for "
            f"{profile_of(file_model)['name']} ({hw}), but the selected "
            f"router is {p['name']}. Sending it can brick the router. "
            f"Hard block — no confirmation override.")
    if mode == 2:
        if model_id == "generic":
            return False, "generic_block", (
                "⛔ Generic/Unknown mode: flash-write (Menu 2) is "
                "blocked until the exact model, file and target "
                "partition are verified. Select/detect the model "
                "first. RAM load (Menu 1) and terminal/TFTP still work.")
        part_size = p["partitions"].get("kernel1")
        if not part_size:
            return False, "unverified_partition", (
                f"⛔ {p['name']}: target partition size is not verified "
                f"in this profile, so Menu 2 flash-write is blocked. "
                f"Safe routes: {p['recovery']}. Verify partitions with "
                f"'cat /proc/mtd' on the router first.")
        if analysis.get("size", 0) > part_size:
            return False, "oversize", (
                f"⛔ OVERSIZE for flash: file is "
                f"{analysis.get('size',0):,} bytes but the verified "
                f"kernel1 partition is only {part_size:,} bytes. "
                f"Writing it overlaps the next partition and corrupts "
                f"the router (the R3 mi.trx lesson). Hard block. "
                f"Use RAM load, USB recovery, or the SSH plan instead.")
    return route_decision(analysis, mode, confirmed=confirmed)

# ---------------------------------------------------------------- auto engine
# PL2303 garbling: অক্ষর বাদ পড়ে, তাই fragment দিয়ে fuzzy match।
def _has(text, patterns):
    return any(p in text for p in patterns)


def _find(text, patterns):
    """(start, end) of the earliest pattern, or None."""
    best = None
    for p in patterns:
        i = text.find(p)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, i + len(p))
    return best


_YN = ("(y/n)", "(y/)", "(/n)", "y/n", "re you sure", "are you sur",
       "arning", "erase linux", "rase linux")
_INPUT = ("input", "iput", "nput", "inpu")
_FILENAME = ("filename", "ilenam", "filenam", "ernel filename")
_TERMINATED = ("terminated", "erminaed", "erminated", "terminatd",
               "erminat", "teminat", "ermina")
_BAD_CRC = ("bad data crc", "bad dta crc", "ad data crc", "ba data crc")
_KERNEL2 = ("verifying kernel2", "verifying kenel2", "erifying kernel2",
            "booting image at bc600000", "booting system", "boting system")
_SUCCESS = ("uncompressing kernel", "uncomprssing", "mounted root",
            "starting kernel", "sarting kernel", "linux version 3.4",
            "vfs: mounted", "press enter to activate", "login:",
            "padavan", "busybox v")
_PROGRESS = ("bytes transferred", "bytes transfered", "ytes transferred",
             "writing to flash", "writing image", "erasing flash",
             "flashing", "writing kernel", "done, rebooting")
_PANIC = ("kernel panic", "unable to mount root", "no filesystem could mount")
_PROMPT = ("mt7620 #", "mt7620#", "mt720 #", "mt760 #", "mt762 #")
_MENU = ("please choose", "please choos", "lease choose", "choose the operatio",
         "load system code", "oad system code")
_CHOOSED_RE = re.compile(
    r"(?:choosed|chosed|chooed|coosed|hoosed|osed|chose)\s*([1-9])")


class AutoEngine:
    """Menu 1/2/3/4 auto-catch state machine — testable without GUI.

    v7: while armed it keeps going by itself — wrong menu / terminated /
    router power cycle returns to catching (unlimited
    retry), stops only on success / kernel panic / Menu 9 / user STOP.
    feed(text)/tick(now) -> [(kind, payload)]; kind: 'send' bytes,
    'event' str, 'log' English str.
    """

    DIGIT_INTERVAL = 0.04     # 25/sec — user-এর module এতেই ধরে (20-25/sec);
    # choosed/prompt/success detect হলেই flood সঙ্গে সঙ্গে বন্ধ
    Y_INTERVAL = 0.15

    def __init__(self, mode, filename="mi.trx"):
        assert mode in (1, 2, 3, 4)
        self.mode = mode
        self.filename = filename or "mi.trx"
        self.state = "idle"  # catching/confirm/inputs/transfer/booting/prompt/done/failed
        self.input_count = 0
        self.cycle = 1
        self.digit_sent = 0
        self.y_sent = 0
        self._buf = ""
        self._last_digit = 0.0
        self._last_y = 0.0
        self._state_since = 0.0
        self._tick_state = "idle"
        self._last_rx = 0.0
        self._reset_cycle_flags()

    def _reset_cycle_flags(self):
        self._bad_crc_logged = False
        self._kernel2_logged = False
        self._menu_logged = False
        self._progress_logged = False
        self._success = False

    def start(self):
        self.state = "catching"
        self.input_count = 0
        self.cycle = 1
        self._buf = ""
        self._reset_cycle_flags()
        return [("log", f"▶ Menu {self.mode} ARMED — from now it catches the menu by itself. Turn router power off and on again; if it does not catch, power cycle again, the app keeps trying.")]

    def stop(self):
        self.state = "idle"
        return [("log", "■ Auto stopped (STOP).")]

    def rearm(self, reason):
        """Disconnect / terminated / power cycle — catching again."""
        if self.state in ("done", "failed", "idle"):
            return []
        self.state = "catching"
        self.input_count = 0
        self.cycle += 1
        self._buf = ""
        self._reset_cycle_flags()
        return [("log", f"↻ Catching Menu {self.mode} again (attempt #{self.cycle})"
                        f" — {reason}"),
                ("event", "rearm")]

    STALL_TIMEOUT = 10.0  # confirm/inputs: no RX this long -> re-arm

    def tick(self, now=None):
        now = time.monotonic() if now is None else now
        if self.state != self._tick_state:
            self._tick_state = self.state
            self._state_since = now
            if not self._last_rx:
                self._last_rx = now
        if self.state in ("confirm", "inputs") and \
                now - max(self._state_since, self._last_rx) > \
                self.STALL_TIMEOUT:
            out = [("log", "⚠ No router response for 10s in "
                           f"{self.state} — re-arming menu catch. "
                           "Power cycle the router; check TTL wires "
                           "TX→RX, RX→TX, GND.")]
            out += self.rearm("stalled in " + self.state +
                              " (no RX for 10s)")
            self._tick_state = self.state
            self._state_since = now
            self._last_rx = now
            return out
        out = []
        if self.state == "catching" and \
                now - self._last_digit >= self.DIGIT_INTERVAL:
            self._last_digit = now
            self.digit_sent += 1
            out.append(("send", str(self.mode).encode()))
        # confirm: 'y' is sent EXACTLY ONCE when the menu is caught
        # (see _step). Never flood 'y' here: once U-Boot accepts it, the
        # next prompt is the device-IP field and repeated 'y' characters
        # land inside that field ("192.168.31.1yyyy..."), breaking TFTP.
        # If the single 'y' is dropped, the 10s stall re-arm recatches.
        return out

    def feed(self, text, now=None):
        now = time.monotonic() if now is None else now
        if text:
            self._last_rx = now
        _prev_state = self.state
        if self.state in ("idle", "done", "failed"):
            if _has(text.lower(), _PROMPT):
                return [("event", "prompt")]
            return []
        self._buf = (self._buf + text.lower())[-8000:]
        out = []
        # এক chunk-এ অনেক ধাপ থাকতে পারে — অগ্রগতি থাকলে loop চালাও
        for _ in range(12):
            step = self._step(now)
            if not step:
                break
            out += step
            if self.state in ("done", "failed"):
                break
        if self.state != _prev_state:
            self._tick_state = self.state
            self._state_since = now
        return out

    def _consume(self, end):
        self._buf = self._buf[end:]

    def _step(self, now):
        buf = self._buf
        if not buf:
            return []
        # panic / success যেকোনো active state-এই ধরতে হবে
        # (catching-এ digit flood Linux console-এ যাওয়া বন্ধ করতে)
        m = _find(buf, _PANIC)
        if m:
            self._consume(m[1])
            self.state = "failed"
            return [("log", '❌ Kernel panic / root did not mount — not '
                            'not reflashing by itself. Send a Problem Report.'),
                    ("event", "failed")]
        m = _find(buf, _SUCCESS)
        if m and not self._success:
            self._consume(m[1])
            self._success = True
            self.state = "done"
            return [("log", '🎉 Success! Padavan Linux has booted. Flood stopped. '
                            'Check Wi-Fi / admin page (192.168.31.1).'),
                    ("event", "success")]

        if self.state == "catching":
            if _has(buf, _MENU) and not self._menu_logged:
                self._menu_logged = True
                return [("log", f"👀 U-Boot menu seen — catching Menu {self.mode} catching ('{self.mode}' sending, so far {self.digit_sent} times)."),
                        ("event", "menu_seen")]
            m = _CHOOSED_RE.search(buf)
            if m:
                chosen = int(m.group(1))
                self._consume(m.end())
                if chosen == 9:
                    self.state = "failed"
                    return [("log", '⛔ Menu 9 caught — bootloader, '
                                    'never! Turn router power off.'),
                            ("event", "failed")]
                if chosen != self.mode:
                    self._buf = ""
                    self.cycle += 1
                    self._reset_cycle_flags()
                    return [("log", f"⚠ Menu {chosen} caught, I wanted "
                                    f"{self.mode} — trying again (#{self.cycle})।"),
                            ("event", "rearm")]
                if self.mode in (1, 2):
                    self.state = "confirm"
                    self._last_y = now
                    self.y_sent += 1
                    return [("log", f"✔ Menu {self.mode} caught — sending 'y' to Y/N."),
                            ("event", "choosed"), ("send", b"y")]
                if self.mode == 3:
                    self.state = "booting"
                    return [("log", '✔ Menu 3 caught — booting from flash. '
                                    'booting. If kernel1 Bad Data CRC appears, do not '
                                    'fear, wait for kernel2.'),
                            ("event", "choosed")]
                self.state = "prompt"
                return [("log", '✔ Menu 4 caught — command line coming. '
                                'Command buttons enable at the MT7620 # prompt.'),
                        ("event", "menu4")]
            if self.mode in (1, 2) and (_has(buf, _INPUT + _FILENAME)
                                        or _has(buf, _YN)):
                # "You choosed N" line dropped/garbled, but Y/N or Input
                # prompt proves the menu was caught — do not keep flooding
                # digits into the answer fields.
                self.state = "confirm"
                self._last_y = now
                self.y_sent += 1
                return [("log", f"✔ Menu {self.mode} caught (Y/N/Input seen) "
                                "— answering."),
                        ("event", "choosed"), ("send", b"y")]
            if self.mode == 3 and (_has(buf, _BAD_CRC)
                                    or _has(buf, _KERNEL2)):
                self.state = "booting"
                return [("log", "✔ Menu 3 booting (kernel text seen)."),
                        ("event", "choosed")]
            if self.mode == 4:
                m = _find(buf, _PROMPT)
                if m:
                    self._consume(m[1])
                    self.state = "prompt"
                    return [("log", "🟢 MT7620 # prompt arrived."),
                            ("event", "prompt")]
            # পুরনো text জমতে দিও না (pattern অর্ধেক কাটা এড়াতে doneাংশ রাখো)
            if len(buf) > 2000:
                self._buf = buf[-1000:]
            return []

        if self.state == "confirm":
            m = _find(buf, _INPUT + _FILENAME)
            if m:
                self.state = "inputs"
                return [("log", "👀 Input prompt arrived — answering.")]
            if _has(buf, _TERMINATED):
                return self.rearm("Operation terminated")
            if len(buf) > 2000:
                self._buf = buf[-1000:]
            return []

        if self.state == "inputs":
            mf = _find(buf, _FILENAME)
            mi = _find(buf, _INPUT)
            # filename prompt সবার doneে; input_count>=2 হলে সেটাই final
            if mf and (self.input_count >= 2 or mi is None
                       or mf[0] <= mi[0] + 30):
                # filename prompt is final even if earlier Input prompts
                # were garbled away (input_count < 2)
                self._consume(mf[1])
                return self._answer_input(final=True)
            if mi:
                self._consume(mi[1])
                return self._answer_input(final=False)
            if _has(buf, _TERMINATED):
                return self.rearm("Operation terminated")
            if len(buf) > 2000:
                self._buf = buf[-1000:]
            return []

        if self.state in ("transfer", "booting"):
            if self.state == "booting":
                m = _find(buf, ("(y/n)", "y/n"))
                if m:
                    self._consume(m[1])
                    self.y_sent += 1
                    return [("log", "✔ Menu 3 Y/N — sending 'y'."),
                            ("send", b"y")]
            m = _find(buf, _PROGRESS)
            if m and not getattr(self, "_progress_logged", False):
                self._progress_logged = True
                self._consume(m[1])
                return [("log", "✔ Transfer/write progress seen — "
                                "do not turn off power.")]
            m = _find(buf, _BAD_CRC)
            if m and not self._bad_crc_logged:
                self._bad_crc_logged = True
                self._consume(m[1])
                return [("log", 'ℹ kernel1: Bad Data CRC — this is expected '
                                '(mi.trx is big, overlap). Wait for kernel2. '
                                'please wait.')]
            m = _find(buf, _KERNEL2)
            if m and not self._kernel2_logged:
                self._kernel2_logged = True
                self._consume(m[1])
                return [("log", "✔ kernel2 verifying/booting…")]
            if self.state == "transfer" and _has(buf, _TERMINATED):
                return self.rearm('Operation terminated — when the router resets '
                                  'will catch again')
            # router আবার power cycle হয়ে menu ফিরে এলে আবার ধরো
            if _has(buf, _MENU):
                return self.rearm("router is back at the menu")
            if len(buf) > 2000:
                self._buf = buf[-1000:]
            return []

        if self.state == "prompt":
            m = _find(buf, _PROMPT)
            if m:
                self._consume(m[1])
                return [("event", "prompt")]
            if _has(buf, _MENU):
                return self.rearm("router is back at the menu")
            if len(buf) > 2000:
                self._buf = buf[-1000:]
            return []
        return []

    def _answer_input(self, final):
        clear = b"\x08" * 32  # 25/sec flood-এর জমা digit field থেকে পরিষ্কার
        if final or self.input_count >= 2:
            self.state = "transfer"
            return [("log", f"✔ Input 3 (filename) → {self.filename}"),
                    ("send", clear + self.filename.encode() + b"\r"),
                    ("event", "filename_sent")]
        self.input_count += 1
        ip = ROUTER_IP if self.input_count == 1 else PC_IP
        # Send the IP explicitly: pressing Enter trusts the U-Boot env
        # default, which may be wrong and silently breaks TFTP.
        return [("log", f"✔ Input {self.input_count} → {ip}"),
                ("send", clear + ip.encode() + b"\r")]


# ---------------------------------------------------------------- TFTP server
# v10: OACK/blksize+tsize, transfer socket bound to PC_IP when present
# (U-Boot rejects DATA from a wrong source IP, e.g. WiFi), any filename,
# RRQ tracking for diagnosis, built-in self-test, firewall helper.
SELFTEST_NAME = "__mirouter3_selftest__"
SELFTEST_DATA = (b"MiRouter3PC TFTP self-test OK\n" * 40)  # 1200 bytes


def parse_rrq(pkt):
    """RRQ packet -> (filename, mode, options dict) or None."""
    if len(pkt) < 4 or struct.unpack(">H", pkt[:2])[0] != 1:
        return None
    parts = pkt[2:].split(b"\x00")
    if len(parts) < 2:
        return None
    name = parts[0].decode(errors="ignore")
    mode = parts[1].decode(errors="ignore") if len(parts) > 1 else ""
    opts = {}
    rest = [p.decode(errors="ignore") for p in parts[2:] if p]
    for i in range(0, len(rest) - 1, 2):
        opts[rest[i].lower()] = rest[i + 1]
    return name, mode, opts


def negotiate_options(opts, data_len):
    """-> (blocksize, oack_options). Honors blksize (cap 2048), tsize."""
    blksize = 512
    oack = {}
    try:
        want = int(opts["blksize"]) if "blksize" in opts else 512
        if "blksize" in opts and 8 <= want <= 65464:
            blksize = min(want, 2048)
            oack["blksize"] = str(blksize)
    except (TypeError, ValueError):
        pass
    if "tsize" in opts:
        oack["tsize"] = str(data_len)
    return blksize, oack


def local_ipv4_addresses():
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    return addrs


class TFTPServer:
    """TFTP (UDP 69) — old U-Boot compatible, options/OACK supported.
    Whatever filename is requested, the RAM-preloaded file is sent."""

    def __init__(self, log_cb=None, progress_cb=None, port=69):
        self.log_cb = log_cb or (lambda m: None)
        self.progress_cb = progress_cb or (lambda s, t: None)
        self.port = port
        self.data = b""
        self.filename = ""
        self.sock = None
        self.thread = None
        self.stop_event = threading.Event()
        self.transfers = 0
        self.rrq_count = 0
        self.sent = 0
        self.last_error = ""
        self.running = False
        self.transferring = False
        self.last_rrq_at = 0.0     # monotonic
        self.last_asked = ""
        self.last_client = ""
        self.stalled_pct = None
        self.firewall_state = "unknown"  # ok / failed / no-admin / unknown

    def set_file(self, data, filename):
        self.data = data or b""
        self.filename = filename or ""
        self.sent = 0

    @property
    def progress_pct(self):
        if not self.data:
            return 0
        return min(100, self.sent * 100 // len(self.data))

    def start(self):
        if self.running:
            return True, ""
        if not self.data:
            self.last_error = "no file selected"
            return False, "TFTP: choose a file first."
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", self.port))
            s.settimeout(0.5)
        except PermissionError:
            self.last_error = "Admin needed (UDP 69)"
            return False, (f"⛔ UDP {self.port} could not be opened — press "
                           "'Run as Admin' below. Menu catch keeps running, "
                           "TFTP retries by itself.")
        except OSError as e:
            self.last_error = str(e)
            return False, (f"⛔ UDP {self.port} bind failed: {e} — another "
                           "TFTP app (tftpd64?) may hold port 69; close it. "
                           "Menu catch keeps running, will retry.")
        self.sock = s
        self.stop_event.clear()
        self.running = True
        self.last_error = ""
        self.thread = threading.Thread(target=self._serve, daemon=True,
                                       name="tftp")
        self.thread.start()
        self.log_cb(f"🟢 TFTP server running (UDP {self.port}, all "
                    f"interfaces) — file ready in RAM: {self.filename} "
                    f"({len(self.data):,} bytes). Waiting for router RRQ…")
        return True, ""

    def stop(self):
        self.stop_event.set()
        self.running = False
        self.transferring = False
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def _serve(self):
        while not self.stop_event.is_set():
            try:
                pkt, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = parse_rrq(pkt)
            if not parsed:
                continue
            asked, _mode, opts = parsed
            self.rrq_count += 1
            self.last_rrq_at = time.monotonic()
            self.last_asked = asked
            self.last_client = f"{addr[0]}:{addr[1]}"
            self.stalled_pct = None
            if asked == SELFTEST_NAME:
                self.log_cb("🧪 TFTP self-test request received — answering.")
                self._send_file(addr, SELFTEST_DATA, opts, selftest=True)
            else:
                self.log_cb(
                    f"📥 TFTP request #{self.rrq_count}: router "
                    f"({addr[0]}:{addr[1]}) asked for '{asked}' → sending "
                    f"{tftp_serve_name(asked, self.filename)} "
                    f"({len(self.data):,} bytes)"
                    + (f" options={opts}" if opts else ""))
                self._send_file(addr, self.data, opts)

    def _send_file(self, addr, data, opts=None, selftest=False):
        opts = opts or {}
        blksize, oack = negotiate_options(opts, len(data))
        total_blocks = len(data) // blksize + 1
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Reply FROM 192.168.31.100 when that IP exists: U-Boot expects
        # DATA from the server IP it asked; a WiFi source IP = ignored.
        bind_ip = PC_IP if PC_IP in local_ipv4_addresses() else "0.0.0.0"
        try:
            s.bind((bind_ip, 0))
        except OSError:
            bind_ip = "0.0.0.0"
            s.bind((bind_ip, 0))
        s.settimeout(1.0)
        started = time.time()
        self.transferring = True
        if not selftest:
            self.sent = 0
        last_pct = -1
        try:
            if oack:
                pkt = struct.pack(">H", 6)
                for k, v in oack.items():
                    pkt += k.encode() + b"\x00" + v.encode() + b"\x00"
                if not self._send_wait_ack(s, pkt, addr, 0):
                    self._stall(data, 0)
                    return
            for block in range(1, total_blocks + 1):
                if self.stop_event.is_set():
                    return
                chunk = data[(block - 1) * blksize:block * blksize]
                pkt = struct.pack(">HH", 3, block & 0xFFFF) + chunk
                if not self._send_wait_ack(s, pkt, addr, block):
                    self._stall(data, block * blksize)
                    return
                if not selftest:
                    self.sent = min(block * blksize, len(data))
                    pct = self.progress_pct
                    if pct != last_pct:
                        last_pct = pct
                        self.progress_cb(self.sent, len(data))
            if not selftest:
                self.transfers += 1
            secs = max(time.time() - started, 0.001)
            self.log_cb(
                f"✔ TFTP {'self-test ' if selftest else ''}transfer "
                f"finished: {len(data):,} bytes from {bind_ip}, "
                f"blksize {blksize}, {secs:.1f}s. "
                + ("" if selftest else
                   "Do not turn off power while flash is writing — "
                   "waiting for boot log."))
        except OSError as e:
            self.last_error = str(e)
            self.log_cb(f"❌ TFTP error: {e}")
        finally:
            self.transferring = False
            s.close()

    def _stall(self, data, sent_bytes):
        pct = min(100, sent_bytes * 100 // max(1, len(data)))
        self.stalled_pct = pct
        self.last_error = f"no ACK, stalled at {pct}%"
        self.log_cb(f"❌ TFTP stalled at {pct}% — router stopped ACKing. "
                    "Check LAN cable (router LAN port), PC IP "
                    "192.168.31.100, Windows Firewall. "
                    "Menu catch keeps running.")

    def _send_wait_ack(self, s, pkt, addr, block):
        retries = 0
        while not self.stop_event.is_set():
            s.sendto(pkt, addr)
            try:
                ack, src = s.recvfrom(4096)
            except socket.timeout:
                retries += 1
                if retries > 10:
                    return False
                continue
            if src[0] != addr[0]:
                continue  # someone else's packet
            if len(ack) >= 4 and struct.unpack(">HH", ack[:4]) == \
                    (4, block & 0xFFFF):
                return True
            if len(ack) >= 4 and struct.unpack(">H", ack[:2])[0] == 5:
                self.last_error = "client sent TFTP ERROR"
                self.log_cb("❌ TFTP: router sent ERROR packet.")
                return False
        return False

    def selftest(self, timeout=5.0):
        """RRQ to ourselves; PASS if DATA/OACK arrives. (ok, message)"""
        if not self.running:
            return False, ("TFTP server is not running — choose a file "
                           "and press Menu 1/2 first (or run as Admin).")
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        try:
            req = struct.pack(">H", 1) + SELFTEST_NAME.encode() + \
                b"\x00octet\x00blksize\x001024\x00tsize\x000\x00"
            s.sendto(req, ("127.0.0.1", self.port))
            got_oack = got_data = False
            deadline = time.time() + timeout
            while time.time() < deadline:
                pkt, src = s.recvfrom(4096)
                op = struct.unpack(">H", pkt[:2])[0] if len(pkt) >= 2 else 0
                if op == 6:  # OACK -> ACK 0
                    got_oack = True
                    s.sendto(struct.pack(">HH", 4, 0), src)
                elif op == 3:  # DATA
                    blk = struct.unpack(">H", pkt[2:4])[0]
                    got_data = True
                    s.sendto(struct.pack(">HH", 4, blk), src)
                    if blk >= 2 or len(pkt) < 4 + 1024:
                        break
                elif op == 5:
                    return False, "Server replied TFTP ERROR."
            if got_data:
                return True, ("PASS — TFTP server answered RRQ"
                              + (" with OACK" if got_oack else "")
                              + " and sent DATA blocks. If the router "
                              "still does not transfer, the problem is "
                              "cable / IP / Firewall / menu, not TFTP.")
            return False, ("FAIL — no DATA from TFTP server. Another app "
                           "may hold UDP 69, or Firewall/antivirus blocks "
                           "it. Run as Admin and press 'Fix Firewall'.")
        except socket.timeout:
            return False, ("FAIL — no answer on UDP 69 (timeout). Another "
                           "TFTP app may hold the port, or Firewall blocks "
                           "it. Run as Admin, press 'Fix Firewall', close "
                           "tftpd64/other TFTP apps.")
        except OSError as e:
            return False, f"FAIL — {e}"
        finally:
            s.close()


def ensure_firewall_rule(log_cb=None):
    """Add inbound UDP 69 allow rule (Admin). -> state str."""
    log = log_cb or (lambda m: None)
    if os.name != "nt":
        return "unknown"
    if not is_admin():
        log("⚠ Firewall: not Admin — Windows Firewall may block the "
            "router's TFTP request (UDP 69). Press 'Run as Admin', then "
            "'Fix Firewall'. If Windows asked 'Allow access?' earlier and "
            "you clicked Cancel, that is the block.")
        return "no-admin"
    name = "MiRouter3PC TFTP UDP69"
    try:
        subprocess.run(["netsh", "advfirewall", "firewall", "delete",
                        "rule", f"name={name}"],
                       capture_output=True, text=True, timeout=20,
                       creationflags=getattr(subprocess,
                                             "CREATE_NO_WINDOW", 0))
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "add", "rule",
             f"name={name}", "dir=in", "action=allow", "protocol=UDP",
             "localport=69", "profile=any"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode == 0:
            log("🟢 Firewall rule added: inbound UDP 69 allowed "
                "(MiRouter3PC TFTP UDP69).")
            return "ok"
        log(f"❌ Firewall rule failed: {out[:200]}")
        return "failed"
    except Exception as e:
        log(f"❌ Firewall rule error: {e}")
        return "failed"


# ---------------------------------------------------------------- Windows IP
def is_admin():
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin():
    """Relaunch this exe elevated. -> (ok, message)"""
    if os.name != "nt":
        return False, "Admin relaunch works on Windows only."
    exe = os.environ.get("MIROUTER_EXE") or ""
    if not exe or not exe.lower().endswith(".exe"):
        cand = sys.argv[0] if sys.argv else ""
        exe = cand if cand.lower().endswith(".exe") else ""
    if not exe:
        return False, ("Could not find the exe path — close the app, "
                       "right-click MiRouter3PC-v10.exe → "
                       "Run as administrator.")
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, "", None, 1)
        if rc > 32:
            return True, ("Admin copy starting — approve the Windows "
                          "prompt, then close this non-Admin window.")
        return False, f"Windows refused elevation (code {rc})."
    except Exception as e:
        return False, f"Elevation failed: {e}"


# ---- adapter enumeration (locale-proof: PowerShell JSON first) ----
_VIRTUAL_HINTS = ("virtual", "vmware", "hyper-v", "tap", "vpn", "loopback",
                  "bluetooth", "wan miniport", "teredo", "isatap",
                  "6to4", "pseudo", "docker", "wsl")
_WIFI_HINTS = ("802.11", "wireless", "wi-fi", "wifi", "wlan")
_WIRED_HINTS = ("802.3", "ethernet", "realtek", "gigabit", "usb 3.0 to",
                "usb to ethernet", "asix", "ax88179", "rtl815")


def classify_adapter(a):
    text = " ".join(str(a.get(k, "")) for k in
                    ("name", "desc", "media")).lower()
    if any(h in text for h in _WIFI_HINTS):
        return "wifi"
    if any(h in text for h in _VIRTUAL_HINTS):
        return "virtual"
    if any(h in text for h in _WIRED_HINTS):
        return "wired"
    return "other"


def pick_adapter(adapters, manual=""):
    """Manual override > wired Up > wired > other Up > any non-wifi."""
    if not adapters:
        return None
    if manual:
        for a in adapters:
            if a.get("name") == manual:
                return a
    for kind in ("wired", "other"):
        for a in adapters:
            if a.get("kind") == kind and a.get("status") == "Up":
                return a
    for a in adapters:
        if a.get("kind") == "wired":
            return a
    for a in adapters:
        if a.get("kind") not in ("wifi", "virtual"):
            return a
    return adapters[0]


def parse_adapters_json(text):
    """PowerShell ConvertTo-Json output -> adapter dicts."""
    import json
    text = (text or "").strip()
    if not text:
        return []
    # tolerate noise before/after the JSON
    start = min([i for i in (text.find("["), text.find("{")) if i >= 0],
                default=-1)
    if start < 0:
        return []
    try:
        data = json.loads(text[start:])
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for d in data:
        if not isinstance(d, dict):
            continue
        ips = d.get("IPs") or []
        if isinstance(ips, str):
            ips = [ips]
        a = {"name": str(d.get("Name") or ""),
             "desc": str(d.get("Description") or ""),
             "status": str(d.get("Status") or ""),
             "speed": str(d.get("LinkSpeed") or ""),
             "media": str(d.get("MediaType") or ""),
             "ifindex": d.get("ifIndex"),
             "ips": [str(i) for i in ips if i]}
        a["kind"] = classify_adapter(a)
        out.append(a)
    return out


def parse_netsh_interfaces(text):
    """netsh interface show interface -> adapter dicts (fallback)."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*(Enabled|Disabled)\s+(Connected|Disconnected)"
                     r"\s+(\S+)\s+(.+?)\s*$", line)
        if m:
            a = {"name": m.group(4), "desc": "", "media": "",
                 "status": "Up" if m.group(2) == "Connected"
                 else "Disconnected",
                 "speed": "", "ifindex": None, "ips": []}
            a["kind"] = classify_adapter(a)
            out.append(a)
    return out


def parse_ipconfig(text):
    """ipconfig /all -> {adapter_name: [ipv4,...]} locale-tolerant."""
    result = {}
    current = None
    for line in (text or "").splitlines():
        m = re.match(r"^(\S.*adapter .+?):\s*$", line, re.I)
        if m:
            current = m.group(1).split("adapter ", 1)[-1].strip()
            result.setdefault(current, [])
            continue
        m = re.search(r"IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", line)
        if m and current:
            result[current].append(m.group(1))
    return result


def _run(cmd, timeout=20):
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def enumerate_adapters():
    """-> (adapters, source, error). PS JSON, then netsh+ipconfig."""
    if os.name != "nt":
        return [], "none", "Not Windows — LAN detect works on Windows"
    ps = (
        "$ads = @(Get-NetAdapter -ErrorAction SilentlyContinue); "
        "$out = foreach ($a in $ads) { "
        "$ips = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex "
        "-AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "ForEach-Object { $_.IPAddress }); "
        "[pscustomobject]@{ Name=$a.Name; "
        "Description=$a.InterfaceDescription; Status=[string]$a.Status; "
        "LinkSpeed=[string]$a.LinkSpeed; MediaType=[string]$a.MediaType; "
        "ifIndex=$a.ifIndex; IPs=$ips } }; "
        "@($out) | ConvertTo-Json -Compress -Depth 3")
    try:
        r = _run(["powershell", "-NoProfile", "-ExecutionPolicy",
                  "Bypass", "-Command", ps], timeout=25)
        adapters = parse_adapters_json(r.stdout or "")
        if adapters:
            return adapters, "powershell", ""
    except Exception:
        pass
    try:
        r = _run(["netsh", "interface", "show", "interface"])
        adapters = parse_netsh_interfaces(r.stdout or "")
        r2 = _run(["ipconfig", "/all"])
        ipmap = parse_ipconfig(r2.stdout or "")
        for a in adapters:
            a["ips"] = ipmap.get(a["name"], [])
        if adapters:
            return adapters, "netsh", ""
    except Exception as e:
        return [], "none", str(e)
    return [], "none", "No network adapters found (PowerShell and netsh both empty)"


def _set_ip_attempts(adapter):
    """Yield (method, argv) IP-set attempts for the chosen adapter."""
    name = adapter.get("name", "")
    if adapter.get("ifindex"):
        yield ("New-NetIPAddress",
               ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-Command",
                f"New-NetIPAddress -InterfaceIndex {adapter['ifindex']} "
                f"-IPAddress '{PC_IP}' -PrefixLength 24 "
                "-ErrorAction Stop | Out-Null"])
    yield ("netsh set address (static)",
           ["netsh", "interface", "ip", "set", "address",
            f"name={name}", "static", PC_IP, "255.255.255.0"])
    yield ("netsh add address (secondary)",
           ["netsh", "interface", "ip", "add", "address",
            f"name={name}", PC_IP, "255.255.255.0"])


def probe_lan(allow_set, manual=""):
    """One LAN check (worker thread). Enumerates ALL adapters, picks
    wired (or manual), optionally sets CONSTANT IP and VERIFIES by
    re-enumerating. Never claims IP ✔ without seeing it."""
    obs = {"cable": None, "adapter": "", "ip_present": None,
           "did_set": False, "set_error": "", "error": "",
           "adapters": [], "source": "", "set_log": []}
    adapters, source, err = enumerate_adapters()
    obs["adapters"] = adapters
    obs["source"] = source
    if not adapters:
        obs["error"] = err or "No adapters"
        return obs
    chosen = pick_adapter(adapters, manual)
    obs["adapter"] = chosen["name"]
    obs["cable"] = (chosen.get("status") == "Up")
    obs["ip_present"] = PC_IP in (chosen.get("ips") or [])
    if allow_set and not obs["ip_present"] and obs["cable"]:
        obs["did_set"] = True
        errors = []
        for method, argv in _set_ip_attempts(chosen):
            try:
                r = _run(argv, timeout=25)
                out = ((r.stdout or "") + " " + (r.stderr or "")).strip()
            except Exception as e:
                out = str(e)
                r = None
            # verify by re-reading, whatever the tool claimed
            adapters2, _s, _e = enumerate_adapters()
            chosen2 = pick_adapter(adapters2, manual) or {}
            if PC_IP in (chosen2.get("ips") or []):
                obs["adapters"] = adapters2
                obs["adapter"] = chosen2.get("name", obs["adapter"])
                obs["cable"] = chosen2.get("status") == "Up"
                obs["ip_present"] = True
                obs["set_log"].append(
                    f"IP set via {method} and VERIFIED on "
                    f"'{obs['adapter']}'.")
                return obs
            errors.append(f"{method}: {out[:160] or 'no error text, but IP not present after'}")
        obs["set_error"] = " | ".join(errors)
    return obs


def restore_dhcp(adapter_name):
    """-> (ok, message)"""
    if os.name != "nt" or not adapter_name:
        return False, "No adapter chosen."
    try:
        r = _run(["netsh", "interface", "ip", "set", "address",
                  f"name={adapter_name}", "dhcp"], timeout=25)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode == 0:
            return True, f"'{adapter_name}' restored to DHCP (automatic IP)."
        return False, f"DHCP restore failed: {out[:200]}"
    except Exception as e:
        return False, f"DHCP restore failed: {e}"


def adapters_text(adapters, chosen_name=""):
    lines = []
    for a in adapters or []:
        mark = "➜" if a.get("name") == chosen_name else " "
        ips = ", ".join(a.get("ips") or []) or "no IPv4"
        lines.append(f"{mark} [{a.get('kind','?')}] {a.get('name')} — "
                     f"{a.get('status')}"
                     + (f" {a['speed']}" if a.get("speed") else "")
                     + f" | {ips}"
                     + (f" | {a['desc']}" if a.get("desc") else ""))
    return "\n".join(lines) or "(no adapters detected yet)"


class LanWatchdog:
    """LAN cable + CONSTANT IP 192.168.31.100 held fixed (v10).

    Enumerates every adapter; wired auto-pick + manual override;
    IP set is verified by re-reading; exact errors logged."""

    def __init__(self, log_cb):
        self.log = log_cb
        self.ip = PC_IP
        self.cable = None
        self.adapter = ""
        self.ip_present = None
        self.error = ""
        self.admin = False
        self.keep_active = True
        self.ip_keep = True
        self.next_set_at = 0.0
        self.backoff = 5.0
        self.adapters = []
        self.manual_adapter = ""
        self.source = ""
        self._cable_logged = None
        self._ip_logged = None
        self._adapters_logged = ""

    def allow_set(self, now):
        return bool(self.keep_active and self.ip_keep and self.admin
                    and self.cable is not False
                    and self.ip_present is not True
                    and now >= self.next_set_at)

    def update(self, obs, now):
        was_ip = self.ip_present
        self.cable = obs.get("cable")
        self.adapter = obs.get("adapter") or self.adapter
        self.ip_present = obs.get("ip_present")
        self.error = obs.get("error") or ""
        self.adapters = obs.get("adapters") or self.adapters
        self.source = obs.get("source") or self.source
        for line in obs.get("set_log") or []:
            self.log("🟢 " + line)
        summary = adapters_text(self.adapters, self.adapter)
        if summary != self._adapters_logged and self.adapters:
            self._adapters_logged = summary
            self.log(f"🌐 Network adapters ({self.source}):\n" + summary)
        if self.cable is not None and self.cable != self._cable_logged:
            self._cable_logged = self.cable
            if self.cable:
                self.log(f"🟢 LAN cable detect: ✔ link Up on "
                         f"'{self.adapter}'")
            else:
                self.log(f"❌ LAN link Down on '{self.adapter or '?'}' — "
                         "plug cable into router LAN port (not WAN), "
                         "router power on. Wrong adapter? Pick it in "
                         "the LAN adapter dropdown. Detects by itself.")
        if self.ip_present is True:
            self.backoff = 5.0
            self.next_set_at = 0.0
            if self._ip_logged != "ok":
                self._ip_logged = "ok"
                self.log(f"🟢 PC IP: {self.ip} ✔ verified on "
                         f"'{self.adapter}'")
        elif self.ip_present is False:
            if obs.get("did_set") and obs.get("set_error"):
                self.next_set_at = now + self.backoff
                self.backoff = min(self.backoff * 2, 30.0)
                key = "set_fail:" + obs["set_error"][:80]
                if self._ip_logged != key:
                    self._ip_logged = key
                    self.log(f"❌ PC IP {self.ip} could not be set on "
                             f"'{self.adapter}'. Exact errors: "
                             f"{obs['set_error'][:400]} — retrying by "
                             "itself.")
            elif was_ip is True:
                self.next_set_at = 0.0
                self._ip_logged = "removed"
                self.log(f"⚠ PC IP {self.ip} removed — setting again.")
            elif self.keep_active and self.cable and not self.admin:
                if self._ip_logged != "no_admin":
                    self._ip_logged = "no_admin"
                    self.log(f"❌ PC IP {self.ip} needs Admin — press "
                             "'Run as Admin' in the LAN panel. TTL/Menu "
                             "catch still works.")

    def lan_text(self):
        if self.cable is True:
            return f"LAN cable: ✔ link Up ({self.adapter})"
        if self.cable is False:
            return (f"LAN cable: ❌ link Down ({self.adapter or 'no adapter'})"
                    " — cable/router power/adapter choice")
        return "LAN cable: ⏳ detecting…"

    def ip_text(self):
        if self.ip_present is True:
            return f"PC IP: {self.ip} ✔ verified"
        if self.keep_active and self.cable and not self.admin:
            return f"PC IP: {self.ip} ❌ Admin needed (Run as Admin button)"
        if self.cable is False:
            return f"PC IP: {self.ip} ⏳ will set+verify when link is Up"
        return f"PC IP: {self.ip} ⏳ setting+verifying…"

    def ready_text(self, tftp_running, armed_mode, rrq_count=0):
        if armed_mode not in (1, 2):
            return "TFTP: not needed for this menu"
        missing = []
        if self.cable is not True:
            missing.append("LAN link")
        if self.ip_present is not True:
            missing.append(f"IP {self.ip}")
        if not tftp_running:
            missing.append("TFTP server")
        if not missing:
            if rrq_count:
                return "🟢 TFTP: router asked (RRQ seen) — transferring"
            return ("🟢 ready to send — waiting for router RRQ "
                    "(no request seen yet)")
        return "⏳ waiting to send — still needed: " + ", ".join(missing)


def connect_error_reason(exc, device):
    """Plain English reason for a connect failure."""
    s = str(exc).lower()
    if "permission" in s or "access" in s or "denied" in s or \
            "busy" in s or "in use" in s:
        return (f"{device} busy — another app is holding it (close Serial USB Terminal / PuTTY), or the driver is stuck (unplug and replug the module). The app will try again.")
    if "not found" in s or "no such" in s or "cannot find" in s or \
            "filenotfound" in s or "device not found" in s:
        return (f"{device} cannot be opened — driver missing/broken, or module unplugged. Install the PL2303 driver and replug the module. The app keeps searching.")
    return f"{device} connect failed: {exc} — the app will try again."



# ---------------------------------------------------------------- controller
class SessionController:
    """Armed watchdog — tick/feed only from GUI thread (thread-safe).

    Menu button = ARM: searches if no adapter, connects and starts
    flood when found; unplug/terminated/power cycle -> auto re-arm;
    TFTP bind fail does not stop menu catching, bind keeps retrying.
    Disarm only on success / panic / Menu 9 / STOP.
    connect_fn(device) -> ser (has write/close), raises on failure.
    """

    SCAN_INTERVAL = 0.5
    CONNECT_BACKOFF = 3.0
    TFTP_RETRY = 3.0
    TRANSFER_TIMEOUT = 60.0
    RX_REOPEN_AFTER = 15.0   # armed + zero RX this long -> reopen port

    def __init__(self, log_cb, connect_fn, tftp):
        self.log = log_cb
        self.connect_fn = connect_fn
        self.tftp = tftp
        self.armed_mode = None
        self.engine = None
        self.ser = None
        self.device = ""
        self.chip = ""
        self.auto = True
        self.manual_device = ""
        self.paused = False          # user Disconnect চাপলে
        self.file_data = b""
        self.file_name = ""
        self.file_ok = False
        self.file_confirmed = False   # typed confirmation for risky route
        self.file_analysis = None
        self.file_block_msg = ""
        self.armed_at = 0.0
        self.rx_bytes = 0
        self.last_rx_at = 0.0
        self.last_scan_at = 0.0
        self.next_connect_at = 0.0
        self.next_tftp_at = 0.0
        self.tftp_attempts = 0
        self._connect_err_key = ""
        self._waiting_logged = ""
        self.filename_sent_at = 0.0
        self.rx_reopen_count = 0
        self._last_reopen_at = 0.0
        self.result = ""             # success/failed banner-এর জন্য
        self.prompt_seen = False
        self.on_event = lambda ev: None
        self.port_info = {}          # connected TTL port dict (chip/desc/vid)
        self.last_seen_port = None   # scan-এ দেখা সেরা TTL module
        self.lock = threading.RLock()
        self.lan = LanWatchdog(log_cb)   # app খুললেই LAN/IP watchdog
        self._rx_events = []         # (time, bytes) — RX rate-এর জন্য
        self._digit_times = []       # flood rate-এর জন্য
        self.garbled_bytes = 0
        self.last_error = ""
        self.tx_bytes = 0            # মোট পাঠানো bytes (stats-এর জন্য)
        self.session_started = time.monotonic()
        self.model_id = "generic"      # selected profile
        self.detected_model = ""       # from boot log / file header
        self.detect_evidence = ""
        self._rx_tail = ""

    # ---- model ----
    def set_model(self, model_id):
        self.model_id = model_id if model_id in MODEL_PROFILES \
            else "generic"
        self._check_file()
        self.log(f"Router model: {model_label(self.model_id)} | "
                 f"recovery: {profile_of(self.model_id)['recovery']} | "
                 f"{profile_of(self.model_id)['notes']}")
        return self.model_id

    def model_text(self):
        sel = profile_of(self.model_id)["name"]
        if self.detected_model:
            det = profile_of(self.detected_model)["name"]
            warn = (" ⚠ MISMATCH with selected!" if
                    self.model_id != "generic" and
                    self.detected_model != self.model_id else "")
            return f"Model: {sel} | detected: {det}{warn}"
        return f"Model: {sel} | detected: — (power on router / choose file)"

    # ---- file ----
    def set_file(self, data, name, confirmed=False):
        self.file_data = data or b""
        self.file_name = name or ""
        self.file_confirmed = bool(confirmed)
        self.file_analysis = analyze_file(self.file_data, self.file_name)
        _fm = model_from_hw(self.file_analysis.get("hdr1_hardware", "")) \
            or self.file_analysis.get("model_hint", "")
        if _fm:
            self.detected_model = _fm
            self.detect_evidence = "file header/name"
            if self.model_id != "generic" and _fm != self.model_id:
                self.log(f"⚠ File is for {profile_of(_fm)['name']} but "
                         f"selected model is "
                         f"{profile_of(self.model_id)['name']} — "
                         f"mismatch!")
        self.tftp.set_file(self.file_data, self.file_name or "mi.trx")
        self._check_file()
        if self.armed_mode in (1, 2) and self.file_ok:
            self.next_tftp_at = 0.0
            self.log("✔ File is OK — TFTP + menu catch starting now.")

    def _check_file(self):
        if self.armed_mode in (1, 2):
            self.file_ok, self.file_block_msg = check_file_for_mode(
                self.file_data, self.armed_mode,
                confirmed=self.file_confirmed, name=self.file_name,
                model_id=self.model_id)
        else:
            self.file_ok, self.file_block_msg = True, ""

    # ---- arm / disarm ----
    def arm(self, mode, now=None):
        _lbl, _enabled, _reason = menu_labels(self.model_id)[mode]
        if not _enabled:
            self.log("⛔ " + _reason)
            return False
        now = time.monotonic() if now is None else now
        self.armed_mode = mode
        self.result = ""
        self.prompt_seen = False
        self.paused = False
        self.armed_at = now
        self.rx_bytes = 0
        self.last_rx_at = 0.0
        self.rx_reopen_count = 0
        self._last_reopen_at = now
        self._waiting_logged = ""
        self.engine = AutoEngine(mode, self.file_name or "mi.trx")
        self._check_file()
        for kind, payload in self.engine.start():
            if kind == "log":
                self.log(payload)
        if mode in (1, 2) and not self.file_ok:
            self.log("⏳ ARMED waiting for a file — " +
                     (self.file_block_msg or "Choose a file first.") +
                     " Choose a file and it starts by itself, no need to press the button again.")
        if not self.ser:
            self.log('⏳ Waiting for TTL module — plug it in and auto-connect '
                     'auto-connect + menu catch will start.')
        self.next_connect_at = 0.0
        self.next_tftp_at = 0.0
        self.last_scan_at = 0.0
        self.log("🔍 Diagnosis: " + self.checklist_text(now))

    def disarm(self, reason="STOP"):
        if self.engine and reason == "STOP":
            for kind, payload in self.engine.stop():
                if kind == "log":
                    self.log(payload)
        self.armed_mode = None
        self.engine = None

    @property
    def armed(self):
        return self.armed_mode is not None

    def engine_ready(self):
        """Whether digit flood may run (mode 1/2 needs a valid file)."""
        if not self.armed or not self.ser or self.paused:
            return False
        if self.armed_mode in (1, 2) and not self.file_ok:
            return False
        return True

    # ---- serial ----
    def _send(self, data):
        if not self.ser:
            return False
        try:
            raw = data if isinstance(data, bytes) else data.encode()
            self.ser.write(raw)
            self.tx_bytes += len(raw)
            if len(raw) > 1:  # command/answer পুরোটা বেরিয়ে যাক
                flush = getattr(self.ser, "flush", None)
                if flush:
                    flush()
            return True
        except Exception as e:
            self.log(f"⚠ Serial send failed ({e}) — the module seems unplugged, searching again.")
            self.handle_disconnect("module lost while sending")
            return False

    def send_command(self, cmd):
        cmd = (cmd or "").strip()
        if not cmd:
            return False
        if cmd == "9":
            self.log("⛔ Menu 9 = bootloader — never!")
            return False
        self.log(f"➤ Sent: {cmd}")
        return self._send(cmd + "\r")

    def handle_disconnect(self, reason):
        ser, self.ser = self.ser, None
        if ser:
            stop = getattr(ser, "_reader_stop", None)
            if stop is not None:
                try:
                    stop.set()
                except Exception:
                    pass
            try:
                ser.close()
            except Exception:
                pass
        if self.device:
            self.last_error = f"TTL disconnect: {reason}"
            self.log(f"🔌 TTL unplugged ({port_label(self.port_info) if self.port_info else self.device}) — {reason}।"
                     + (' Still ARMED, plug it back in and auto-connect + menu '
                        'catch starts again.' if self.armed else ""))
        self.device = ""
        self.chip = ""
        self.port_info = {}
        self._connect_err_key = ""
        self.next_connect_at = 0.0
        if self.armed and self.engine:
            for kind, payload in self.engine.rearm("waiting for module replug"):
                if kind == "log":
                    self.log(payload)

    def _try_connect(self, ports, now):
        if self.ser or self.paused or now < self.next_connect_at:
            return
        if not self.armed and not self.auto:
            return
        target = None
        if self.manual_device and not self.auto:
            target = next((p for p in ports
                           if p["device"] == self.manual_device), None)
            if target is None:
                self._waiting("manual",
                              f"⏳ The chosen {self.manual_device} is not there — plug in the module, searching…")
                return
        elif ports:
            target = pick_ttl_port(ports)
        if target is None:
            self._waiting("noport",
                          '⏳ No TTL module found — plug in a module '
                          '(PL2303/CP2102/CH340/FTDI), is the driver installed? '
                          'Searching every moment…')
            return
        self._waiting_logged = ""
        try:
            ser = self.connect_fn(target["device"])
        except Exception as e:
            self.next_connect_at = now + self.CONNECT_BACKOFF
            key = target["device"] + str(e)
            self.last_error = connect_error_reason(e, target["device"])
            if key != self._connect_err_key:
                self._connect_err_key = key
                self.log("❌ " + self.last_error)
            return
        self.ser = ser
        self.device = target["device"]
        self.chip = target.get("chip", "")
        self.port_info = dict(target)
        self.last_seen_port = dict(target)
        self._connect_err_key = ""
        self.log(f"🟢 TTL connect: {self.chip} — {self.device}, {BAUD} 8N1"
                 + (f"। Menu {self.armed_mode} catch starting!"
                    if self.armed else "।"))
        self.on_event("connected")

    def _waiting(self, key, msg):
        if self._waiting_logged != key:
            self._waiting_logged = key
            self.log(msg)

    # ---- RX ----
    def feed_bytes(self, chunk, now=None):
        with self.lock:
            return self._feed_bytes(chunk, now)

    def _feed_bytes(self, chunk, now=None):
        now = time.monotonic() if now is None else now
        if not chunk:
            return
        self.rx_bytes += len(chunk)
        self.last_rx_at = now
        self._rx_events.append((now, len(chunk)))
        self._rx_events = [(t, n) for t, n in self._rx_events
                           if now - t <= 3.0]
        raw = chunk if isinstance(chunk, (bytes, bytearray)) \
            else chunk.encode(errors="ignore")
        self.garbled_bytes += sum(
            1 for b in raw if b not in (9, 10, 13) and not 32 <= b <= 126)
        text = chunk.decode(errors="ignore") \
            if isinstance(chunk, (bytes, bytearray)) else chunk
        self._rx_tail = (self._rx_tail + text)[-4000:]
        _dm, _ev = detect_model_from_log(self._rx_tail)
        if _dm and _dm != self.detected_model:
            self.detected_model = _dm
            self.detect_evidence = _ev
            self.log(f"🔎 Detected from boot log: "
                     f"{profile_of(_dm)['name']} ({_ev})")
            if self.model_id != "generic" and _dm != self.model_id:
                self.log("⚠ Detected model differs from selected "
                         "model — check before flashing!")
        if self.engine and self.armed:
            self._process(self.engine.feed(text, now), now)
        elif _has(text.lower(), _PROMPT):
            self.prompt_seen = True
            self.on_event("prompt")

    def _process(self, actions, now):
        for kind, payload in actions:
            if kind == "send":
                if isinstance(payload, (bytes, bytearray)) and \
                        len(payload) == 1 and payload.isdigit():
                    self._digit_times.append(now)
                    self._digit_times = [t for t in self._digit_times
                                         if now - t <= 2.0]
                self._send(payload)
            elif kind == "log":
                self.log(payload)
            elif kind == "event":
                if payload in ("prompt", "menu4"):
                    self.prompt_seen = True
                elif payload == "filename_sent":
                    self.filename_sent_at = now
                elif payload == "success":
                    self.result = "success"
                    mode = self.armed_mode
                    self.disarm(reason="success")
                    self.log(f"🏁 Menu {mode} done — SUCCESS. Press a menu button again if needed.")
                elif payload == "failed":
                    self.result = "failed"
                    self.disarm(reason="failed")
                self.on_event(payload)

    # ---- watchdog tick (GUI pump থেকে ~100ms পরপর) ----
    def tick(self, now=None, ports=None):
        with self.lock:
            return self._tick(now, ports)

    def _tick(self, now=None, ports=None):
        now = time.monotonic() if now is None else now
        # adapter scan + connect/reconnect
        if ports is not None and now - self.last_scan_at >= \
                self.SCAN_INTERVAL:
            self.last_scan_at = now
            self.last_seen_port = pick_ttl_port(ports) if ports else None
            if self.ser and self.device not in \
                    [p["device"] for p in ports]:
                self.handle_disconnect("disappeared from the COM port list")
            self._try_connect(ports, now)
        # TFTP: bind fail হলেও menu ধরা থামে না, retry চলতে থাকে
        if self.armed_mode in (1, 2) and self.file_ok and \
                not self.tftp.running and now >= self.next_tftp_at:
            self.tftp_attempts += 1
            if getattr(self.tftp, "firewall_state", "ok") == "unknown":
                self.tftp.firewall_state = ensure_firewall_rule(self.log)
            ok, msg = self.tftp.start()
            if not ok:
                self.next_tftp_at = now + self.TFTP_RETRY
                self.last_error = msg
                if self.tftp_attempts == 1 or self.tftp_attempts % 10 == 0:
                    self.log(msg + f" (TFTP attempt #{self.tftp_attempts})")
        # RX recovery: armed, port open, but zero bytes ever for 15s ->
        # close/reopen same COM (re-assert DTR/RTS in connect_fn), keep
        # armed menu/file/TFTP. Unlimited until STOP/success.
        if (self.armed and self.ser and not self.paused
                and self.rx_bytes == 0
                and now - max(self.armed_at, self._last_reopen_at)
                > self.RX_REOPEN_AFTER):
            self.rx_reopen_count += 1
            self._last_reopen_at = now
            dev = self.device
            self.log(f"⚠ No data from router yet (RX 0 bytes) — reopening "
                     f"{dev} (recovery #{self.rx_reopen_count}). Power "
                     "router OFF then ON; check wires TX→RX, RX→TX, "
                     "GND→GND (no VCC).")
            ser, self.ser = self.ser, None
            stop = getattr(ser, "_reader_stop", None)
            if stop is not None:
                try:
                    stop.set()
                except Exception:
                    pass
            try:
                ser.close()
            except Exception:
                pass
            self.device = ""
            self.next_connect_at = 0.0
            if self.engine:
                for kind, payload in self.engine.rearm(
                        "RX recovery: port reopen"):
                    if kind == "log":
                        self.log(payload)
            self._try_connect(ports or [], now)
        # engine flood
        if self.engine and self.engine_ready():
            self._process(self.engine.tick(now), now)
        # transfer আটকে থাকলে (filename-এর পর অনেকক্ষণ কোনো সাড়া নেই
        # আর TFTP transfer-ও done হয়নি) আবার menu ধরো
        if self.engine and self.engine.state == "transfer" and \
                self.filename_sent_at and \
                now - max(self.filename_sent_at, self.last_rx_at) > \
                self.TRANSFER_TIMEOUT and not self.tftp.transferring and \
                self.tftp.transfers == 0:
            self.filename_sent_at = 0.0
            self.log('⚠ No router response for a long time — check LAN cable/IP. '
                     'catching the menu again, power cycle the router.')
            for kind, payload in self.engine.rearm("transfer timeout"):
                if kind == "log":
                    self.log(payload)

    def status_text(self, now=None):
        now = time.monotonic() if now is None else now
        if self.result == "success":
            return "🎉 SUCCESS — Padavan has booted"
        if self.result == "failed":
            return "❌ Failed — see the log, send a Problem Report"
        if not self.armed:
            return "⚪ Not ARMED — press a Menu 1/2/3/4 button to start automatically"
        eng = self.engine
        state_bn = {
            "catching": "catching menu", "confirm": "answering Y/N",
            "inputs": "answering Input", "transfer": "TFTP/flash in progress",
            "booting": "waiting for boot", "prompt": "command line (MT7620 #)",
            "done": "done", "failed": "failed", "idle": "—",
        }.get(eng.state if eng else "idle", "?")
        if self.armed_mode in (1, 2) and not self.file_ok:
            state_bn = "waiting for file (choose a file)"
        elif not self.ser:
            state_bn = "waiting for TTL module"
        elif self.paused:
            state_bn = "paused (Disconnect pressed)"
        elapsed = int(now - self.armed_at) if self.armed_at else 0
        return (f"🔴 ARMED Menu {self.armed_mode} — {state_bn} (attempt #{eng.cycle if eng else 1}, {elapsed}s)")

    def ttl_text(self):
        if self.ser:
            info = self.port_info or {"chip": self.chip,
                                      "device": self.device}
            return ttl_display(info, True)
        return ttl_display(self.last_seen_port, False)

    def flood_rate(self, now=None):
        now = time.monotonic() if now is None else now
        return sum(1 for t in self._digit_times if now - t <= 1.0)

    def rx_rate(self, now=None):
        now = time.monotonic() if now is None else now
        return sum(n for t, n in self._rx_events if now - t <= 1.0)

    def garbled(self):
        return self.rx_bytes > 200 and \
            self.garbled_bytes / max(1, self.rx_bytes) > 0.2

    def checklist_text(self, now=None):
        """Live diagnosis checklist — where it is stuck, at a glance."""
        now = time.monotonic() if now is None else now
        eng = self.engine
        ttl = (f"✔ TTL {port_label(self.port_info)}" if self.ser else
               f"⏳ TTL {port_label(self.last_seen_port)}" if
               self.last_seen_port else "❌ No TTL module")
        com = f"✔ {self.device}" if self.ser else "⏳ COM —"
        if self.rx_bytes:
            ago = (f"{max(0, int(now - self.last_rx_at))}s ago"
                   if self.last_rx_at else "now")
            rx = f"✔ RX {self.rx_bytes:,}B (last {ago})"
            if self.garbled():
                rx += " ⚠ garbled"
        else:
            rx = "❌ RX 0B — no data from router yet"
        if eng and self.armed and eng.state == "catching":
            flood = f"✔ Flood '{self.armed_mode}' {self.flood_rate(now)}/s"
        elif self.armed:
            flood = "✔ Flood stopped"
        else:
            flood = "⏳ Flood —"
        lan = ("✔ LAN cable" if self.lan.cable is True else
               "❌ No LAN cable" if self.lan.cable is False
               else "⏳ LAN detect")
        ip = (f"✔ IP {PC_IP}" if self.lan.ip_present is True else
              f"❌ IP {PC_IP} (Admin needed)" if
              self.lan.cable and not self.lan.admin
              else f"⏳ IP {PC_IP}")
        if self.armed_mode in (3, 4):
            tftp = "— TFTP not needed"
        elif self.tftp.running:
            tftp = "✔ TFTP 69"
        else:
            tftp = "⏳ TFTP —"
        if self.armed_mode in (3, 4):
            fle = "— file not needed"
        elif self.file_ok and self.file_name:
            fle = f"✔ File {self.file_name}"
        else:
            fle = "❌ File —"
        mdl = "✔ Model " + profile_of(self.model_id)["name"] + \
            (f" (detected {profile_of(self.detected_model)['name']}"
             + (" ⚠MISMATCH)" if self.model_id != "generic" and
                self.detected_model != self.model_id else ")")
             if self.detected_model else "")
        return " | ".join([mdl, ip, lan, ttl, com, rx, flood, tftp, fle])

    def detail_text(self, now=None):
        now = time.monotonic() if now is None else now
        eng = self.engine
        adapter = ttl_display(
            self.port_info or {"chip": self.chip, "device": self.device},
            True) if self.ser else ttl_display(self.last_seen_port, False)
        rx_ago = f"{now - self.last_rx_at:.0f}s ago" \
            if self.last_rx_at else "not received yet"
        if self.tftp.running:
            tftp_txt = (f"TFTP running UDP 69, requests {self.tftp.rrq_count}, "
                        f"progress {self.tftp.progress_pct}%")
        elif self.armed_mode in (1, 2):
            tftp_txt = (f"TFTP off ({self.tftp.last_error or 'starting'}) — will try again by itself")
        else:
            tftp_txt = "TFTP not needed for this menu"
        return (f"{adapter} | sent: '{self.armed_mode}'×"
                f"{eng.digit_sent if eng else 0} "
                f"({self.flood_rate(now)}/sec) 'y'×{eng.y_sent if eng else 0}"
                f" | RX: {self.rx_bytes:,} bytes ({self.rx_rate(now)} B/s), "
                f"done {rx_ago} | {tftp_txt} | "
                f"File: {self.file_name or 'not selected'} | "
                f"{'Admin ✔' if is_admin() else 'not Admin ⚠'}"
                + (f" | last problem: {self.last_error}"
                   if self.last_error else ""))


    # ---- v9: manual command / diagnosis / stats ----
    def manual_decision(self):
        """Whether a manual command may be sent now (no flood clash)."""
        return manual_send_decision(
            connected=bool(self.ser), armed=self.armed,
            engine_state=self.engine.state if self.engine else "")

    def send_manual(self, cmd, confirmed=False):
        """Command from the manual terminal. Returns (ok, English message).
        Dangerous command with confirmed=False is not sent, warns instead."""
        cmd = (cmd or "").strip()
        if not cmd:
            return False, "Empty command — type something."
        if cmd == "9":
            self.log("⛔ Menu 9 = bootloader — never!")
            return False, "⛔ Menu 9 = bootloader — never sent!"
        ok, why = self.manual_decision()
        if not ok:
            self.log("⏳ Command not sent — " + why)
            return False, why
        danger = dangerous_reason(cmd)
        if danger and not confirmed:
            return False, "⚠ Dangerous command: " + danger
        self.log(f"➤ Manual sent: {cmd}")
        if self._send(cmd + "\r"):
            return True, f"Sent: {cmd}"
        return False, "Could not send — the module seems unplugged."

    def send_raw_key(self, name):
        """Quick key: Enter / Ctrl+C / Ctrl+D / Esc. Returns (ok, message)."""
        data = RAW_KEYS.get(name)
        if data is None:
            return False, f"Unknown key: {name}"
        ok, why = self.manual_decision()
        if not ok:
            self.log("⏳ Key not sent — " + why)
            return False, why
        self.log(f"➤ Key sent: {name}")
        if self._send(data):
            return True, f"{name} sent."
        return False, "Could not send — the module seems unplugged."

    def diagnosis_state(self):
        return {
            "result": self.result,
            "ttl_connected": bool(self.ser),
            "ttl_seen": bool(self.last_seen_port or self.ser),
            "ttl_label": self.ttl_text(),
            "rx_bytes": self.rx_bytes,
            "garbled": self.garbled(),
            "armed_mode": self.armed_mode,
            "engine_state": self.engine.state if self.engine else "",
            "prompt_seen": self.prompt_seen,
            "cable": self.lan.cable,
            "adapter": self.lan.adapter,
            "ip_present": self.lan.ip_present,
            "admin": self.lan.admin,
            "tftp_running": bool(self.tftp.running),
            "tftp_rrq": getattr(self.tftp, "rrq_count", 0),
            "tftp_pct": getattr(self.tftp, "progress_pct", 0),
            "rx_reopen_count": self.rx_reopen_count,
            "tftp_stalled": getattr(self.tftp, "stalled_pct", None),
            "firewall": getattr(self.tftp, "firewall_state", "unknown"),
            "file_ok": self.file_ok,
            "model_id": self.model_id,
            "detected_model": self.detected_model,
            "file_name": self.file_name,
            "last_error": self.last_error,
        }

    def diagnosis(self):
        """One plain-English line: where the problem is + what to do."""
        return diagnosis_text(self.diagnosis_state())

    def stats_text(self, now=None):
        now = time.monotonic() if now is None else now
        elapsed = int(now - self.session_started)
        eng = self.engine
        return (f"⏱ Session {elapsed // 60}:{elapsed % 60:02d} | "
                f"TX {self.tx_bytes:,} B | RX {self.rx_bytes:,} B "
                f"({self.rx_rate(now)} B/s) | attempt #{eng.cycle if eng else 0} | digits sent {eng.digit_sent if eng else 0} "
                f"({self.flood_rate(now)}/sec) | "
                f"TFTP request {self.tftp.rrq_count}, "
                f"transfer {self.tftp.transfers}")


# ------------------------------------------------- v9: command safety
# Manual command-এ এই শব্দ থাকলে confirm ছাড়া পাঠানো হয় না।
_DANGEROUS = [
    ("nand erase", "NAND erase — flash will be erased!"),
    ("erase", "erase command — flash may be erased!"),
    ("nand write", "Direct NAND write — a mistake bricks the router!"),
    ("mtd write", 'mtd write — writes a partition, without the SSH plan gates '
     'do not do it!'),
    ("mtd erase", "mtd erase — the partition will be erased!"),
    ("bootloader", "bootloader command — brick risk!"),
    ("uboot", "U-Boot/bootloader command — brick risk!"),
    ("u-boot", "U-Boot/bootloader command — brick risk!"),
    ("protect off", "flash protection off — dangerous!"),
    ("mw ", "memory write (mw) — wrong address can brick!"),
    ("cp.b", "memory copy (cp.b) — can write flash, dangerous!"),
]


def dangerous_reason(cmd):
    """English reason if the command is dangerous, else ''."""
    low = " " + (cmd or "").strip().lower() + " "
    for needle, reason in _DANGEROUS:
        if needle in low:
            return reason
    return ""


RAW_KEYS = {
    "Enter": b"\r",
    "Ctrl+C": b"\x03",
    "Ctrl+D": b"\x04",
    "Esc": b"\x1b",
}

# Quick button: (label, exact command, confirm লাগবে কি না)
# এখানে কোনো erase / nand write / mtd write / Menu 9 নেই — কখনো নয়।
UBOOT_QUICK = [
    ("printenv (show all settings)", "printenv", False),
    ("version (U-Boot version)", "version", False),
    ("Check flag: flag_try_sys1_failed",
     "printenv flag_try_sys1_failed", False),
    ("Check flag: flag_try_sys2_failed",
     "printenv flag_try_sys2_failed", False),
    ("Check flag: flag_last_success",
     "printenv flag_last_success", False),
    ("saveenv (setting save)", "saveenv", True),
    ("reset (restart router)", "reset", True),
]
LINUX_QUICK = [
    ("cat /proc/mtd (show partitions)", "cat /proc/mtd", False),
    ("ifconfig (show IP)", "ifconfig", False),
    ("ip addr (show IP)", "ip addr", False),
    ("uname -a (Linux version)", "uname -a", False),
    ("dmesg | tail -20 (last log lines)", "dmesg | tail -20", False),
    ("Show nvram flags", "nvram show | grep flag", False),
    ("free (show RAM)", "free", False),
    ("reboot (restart router)", "reboot", True),
]


def manual_send_decision(connected, armed, engine_state):
    """(ok, English reason) — manual send blocked while flood/auto runs,
    so engine work is not corrupted. Allowed at a prompt."""
    if not connected:
        return False, ('TTL module not connected — plug in the module; '
                       'you can send commands once connected.')
    if armed and engine_state in ("catching", "confirm", "inputs",
                                  "transfer", "booting"):
        return False, ('Auto work is running (menu catch/transfer) — a manual '
                       'command now would corrupt it. Press ■ STOP first, '
                       'then send commands.')
    return True, ""


class CommandHistory:
    """Manual box history — Up/Down arrows for previous commands."""

    def __init__(self, limit=100):
        self.items = []
        self.limit = limit
        self.pos = None      # None = নতুন লেখা হচ্ছে

    def add(self, cmd):
        cmd = (cmd or "").strip()
        if cmd and (not self.items or self.items[-1] != cmd):
            self.items.append(cmd)
            self.items = self.items[-self.limit:]
        self.pos = None

    def up(self, current=""):
        if not self.items:
            return current
        if self.pos is None:
            self.pos = len(self.items) - 1
        elif self.pos > 0:
            self.pos -= 1
        return self.items[self.pos]

    def down(self, current=""):
        if self.pos is None:
            return current
        if self.pos < len(self.items) - 1:
            self.pos += 1
            return self.items[self.pos]
        self.pos = None
        return ""


def format_terminal_rx(text, timestamp=None):
    """Raw RX exactly as received for the terminal pane.
    Only \r\n normalized to \n; partial lines kept as-is."""
    out = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if timestamp:
        lines = out.split("\n")
        out = "\n".join((f"[{timestamp}] " + ln) if ln else ln
                        for ln in lines)
    return out


# ------------------------------------------------- v9: diagnosis (সহজ বাংলা)
def diagnosis_text(s):
    """One line from checklist state: where the problem is + what to do.
    For a user who cannot read logs. s: diagnosis_state() dict."""
    if s.get("result") == "success":
        return "🟢 Success — Padavan has booted. Nothing more to do."
    if s.get("result") == "failed":
        return ('❌ Problem: the job failed → press the 🩺 Problem Report button and '
                'press and send the report to Muse, then try again.')
    if not s.get("ttl_connected"):
        if not s.get("ttl_seen"):
            return ('❌ Problem: TTL module not found → plug the module into the PC, '
                    'plug it in, unplug and replug, check the PL2303 driver '
                    'check whether it is installed.')
        return ('❌ Problem: TTL module is visible but not connecting '
                '→ close another app (Serial USB Terminal/PuTTY), unplug and replug the module '
                'unplug and replug it.'
                + (f" ({s['last_error']})" if s.get("last_error") else ""))
    if s.get("garbled"):
        return ('❌ Problem: router text is coming garbled → check wires '
                'check: TX→RX, RX→TX, GND→GND, 3.3V (not VCC).')
    mode = s.get("armed_mode")
    if mode in (1, 2) and not s.get("file_ok"):
        return ("❌ Problem: no valid file selected → press '📁 Choose file' and "
                'give the Padavan mi.trx file.')
    if mode in (1, 2) and s.get("cable") is False:
        return ('❌ Problem: LAN cable not connected → plug the PC LAN cable '
                'plug into the router LAN port (not WAN), keep router power '
                'keep it on.')
    if mode in (1, 2) and s.get("ip_present") is not True:
        if not s.get("admin"):
            return (f"❌ Problem: PC IP {PC_IP} cannot be set → close the app, right-click the exe → Run as administrator, open again.")
        return (f"⏳ Please wait: setting PC IP {PC_IP} setting — with the LAN cable connected it will finish by itself.")
    if mode in (1, 2) and not s.get("tftp_running"):
        return ('❌ Problem: TFTP server did not start → run the app as Admin '
                'run as Administrator (right-click → Run as administrator), close other TFTP '
                'close the app. The app keeps retrying.')
    state = s.get("engine_state") or ""
    if mode and state == "transfer":
        if s.get("tftp_stalled") is not None:
            return (f"❌ Problem: TFTP stalled at {s['tftp_stalled']}% — "
                    "check LAN cable, IP, Firewall. Power-cycle router "
                    "to retry.")
        if not s.get("tftp_rrq"):
            return ("🟡 Filename sent, waiting for router TFTP request "
                    "(no RRQ seen yet) — if it stays, check LAN cable / "
                    "IP 192.168.31.100 / Firewall (Fix Firewall button).")
        return (f"🟡 TFTP RRQ seen — transferring "
                f"{s.get('tftp_pct', 0)}%. Do not turn off power.")
    if mode and state == "confirm":
        return "🟡 Menu caught — answering Y/N automatically, please wait."
    if mode and state == "inputs":
        return ("🟡 Menu caught — sending device IP 192.168.31.1, server "
                "IP 192.168.31.100 and filename automatically.")
    if mode and state == "booting":
        return ("🟡 Booting from flash — if Bad Data CRC appears, wait "
                "for kernel2. Do not turn off power.")
    if mode and state == "catching":
        if not s.get("rx_bytes"):
            return ('❌ No data from router (RX 0 bytes) → power router '
                    'OFF then ON; check wires TX→RX, RX→TX, GND→GND '
                    '(no VCC). The app reopens the port by itself'
                    + (f" (recovery #{s['rx_reopen_count']})"
                       if s.get("rx_reopen_count") else "") + '.')
        return ('🟡 Data is arriving, menu not caught yet — keep the '
                'digit flood running and power-cycle the router (OFF, '
                'wait 5s, ON) so the menu appears while flooding.')
    if s.get("prompt_seen") or state == "prompt":
        return ('🟢 Command line (MT7620 #) ready — use the command buttons below '
                'or use the manual box.')
    if s.get("cable") is False:
        return ('🟡 TTL module is OK, but LAN cable is not connected → '
                'For Menu 1/2 plug the PC LAN cable into the router LAN port. '
                'plug it in. Then press a Menu button.')
    if not mode:
        return ('🟢 Everything is OK — press a Menu 1/2/3/4 button, then '
                'turn router power off and on again.')
    return "🟢 Everything is OK — work in progress, please wait."


# ------------------------------------------------- v9: log system
def default_log_dirs():
    """Log locations (in preference order) — Documents first."""
    home = os.path.expanduser("~")
    dirs = [os.path.join(home, "Documents", "MiRouter3PC-logs"),
            os.path.join(home, "MiRouter3PC-logs")]
    try:
        import tempfile
        dirs.append(os.path.join(tempfile.gettempdir(),
                                 "MiRouter3PC-logs"))
    except Exception:
        pass
    return dirs


class SessionLog:
    """Every session log auto-saved to a file (live append) + memory.

    Even if the app crashes the log file remains. If a folder is not
    writable, tries the next place; if nowhere works, memory only
    (path = ''), the app does not stop.
    """

    def __init__(self, dirs=None, now=None):
        self.lines = []
        self.path = ""
        self.dir = ""
        self._lock = threading.Lock()
        stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
        for d in (dirs if dirs is not None else default_log_dirs()):
            try:
                os.makedirs(d, exist_ok=True)
                path = os.path.join(d, f"MiRouter3PC-log-{stamp}.txt")
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(f"=== {APP_NAME} {APP_VERSION} session log started {stamp} ===\n")
                self.path, self.dir = path, d
                break
            except OSError:
                continue

    def write(self, msg, ts=None):
        ts = ts or datetime.now().strftime("%H:%M:%S")
        new = [f"[{ts}] {line}" for line in str(msg).split("\n")]
        with self._lock:
            self.lines.extend(new)
            if len(self.lines) > 20000:
                self.lines = self.lines[-20000:]
            if self.path:
                try:
                    with open(self.path, "a", encoding="utf-8") as fh:
                        fh.write("\n".join(new) + "\n")
                except OSError:
                    self.path = ""   # আর লেখা যাচ্ছে না, memory-তেই থাক

    def text(self):
        with self._lock:
            return "\n".join(self.lines) + ("\n" if self.lines else "")


def windows_version_text():
    try:
        return (f"{platform.system()} {platform.release()} "
                f"({platform.version()}) {platform.machine()}")
    except Exception:
        return "Unknown"


def build_problem_report(info, log_text):
    """One-click Problem Report — to paste/share with Muse.
    info: dict (all values string), log_text: full log."""
    def g(k, default="—"):
        v = info.get(k)
        return str(v) if v not in (None, "") else default
    lines = [
        "=" * 60,
        f"🩺 Mi Router Universal PC Recovery — Problem Report ({APP_VERSION})",
        "=" * 60,
        f"Date/time: {g('datetime')}",
        f"App version: {APP_NAME} {APP_VERSION}",
        f"Windows: {g('windows')}",
        f"Running as Admin: {g('admin')}",
        "",
        "--- Problem in plain English ---",
        g("diagnosis"),
        "",
        "--- Status ---",
        f"TTL module: {g('ttl')}",
        f"LAN cable/adapter: {g('lan')}",
        f"PC IP (constant {PC_IP}): {g('ip')}",
        f"TFTP: {g('tftp')}",
        f"TFTP requests (RRQ): {g('tftp_rrq')}",
        f"Firewall (UDP 69): {g('firewall')}",
        "Network adapters:",
        g("adapters"),
        f"File: {g('file')}",
        f"Menu/engine state: {g('engine')}",
        f"Statistics: {g('stats')}",
        f"Last problem: {g('last_error')}",
        "",
        "--- Checklist ---",
        g("checklist"),
        "",
        "--- Full Log ---",
        (log_text or "(log is empty)").rstrip("\n"),
        "",
        "=" * 60,
        "End of report — copy all of this and send it to Muse.",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- GUI
def run_gui():
    import tkinter as tk
    from tkinter import (filedialog, messagebox, scrolledtext,
                     simpledialog, ttk)

    try:
        import serial  # pyserial
        HAVE_SERIAL = True
    except Exception:
        serial = None
        HAVE_SERIAL = False

    root = tk.Tk()
    try:  # DPI-aware on Windows so nothing is scaled off-screen
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root.title(f"{APP_NAME} {APP_VERSION} — all Mi Router models (safe profiles)")
    root.geometry(LAYOUT["geometry"])
    root.minsize(*LAYOUT["minsize"])
    if LAYOUT.get("maximized"):
        # Open full screen (maximized) so the bottom command/log rows are
        # never cut off. Windows: state('zoomed'); X11: -zoomed attribute;
        # last resort: size to the screen.
        try:
            root.state("zoomed")
        except Exception:
            try:
                root.attributes("-zoomed", True)
            except Exception:
                try:
                    root.geometry(
                        f"{root.winfo_screenwidth()}x"
                        f"{root.winfo_screenheight()}+0+0")
                except Exception:
                    pass
    root.columnconfigure(0, weight=LAYOUT["column_weight"])
    root.rowconfigure(0, weight=0)
    root.rowconfigure(1, weight=1)  # split pane fills the rest
    _compact = root.winfo_screenheight() <= 720
    FONT = ("Segoe UI", 8 if _compact else 9)
    FONT_B = ("Segoe UI", 8 if _compact else 9, "bold")
    FONT_BIG = ("Segoe UI", 10 if _compact else 11, "bold")

    q = queue.Queue()  # worker thread -> GUI (একমাত্র পথ)

    def log(msg):
        q.put(("log", msg))

    tftp = TFTPServer(
        log_cb=lambda m: q.put(("log", m)),
        progress_cb=lambda s, t: q.put(("tftp_progress", (s, t))))

    def connect_fn(device):
        if not HAVE_SERIAL:
            raise RuntimeError("pyserial missing")
        ser = serial.Serial(
            device, baudrate=BAUD, bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
            timeout=0.05, write_timeout=2,
            xonxoff=False, rtscts=False, dsrdtr=False)
        ser.dtr = True   # PL2303-এর জন্য DTR/RTS চালু
        ser.rts = True
        # Reader must NOT check ctl.ser: connect_fn runs before ctl.ser
        # is assigned, so that check raced and the reader could exit
        # instantly (TX worked, RX never arrived). Use a stop event.
        ser._reader_stop = threading.Event()
        t = threading.Thread(target=reader_thread, args=(ser,),
                             daemon=True, name="serial-reader")
        ser._reader_thread = t
        t.start()
        return ser

    ctl = SessionController(log, connect_fn, tftp)
    ctl.on_event = lambda ev: q.put(("ctl_event", ev))

    state = {"ports": [], "rx_tail": "", "partial": "",
             "prompt_seen": False, "auto_fix": None, "scan_due": 0.0,
             "lan_due": 0.0, "lan_inflight": False, "refresh_due": 0.0,
             "admin": is_admin()}
    ctl.lan.admin = state["admin"]  # app খুললেই LAN/IP watchdog চালু
    slog = SessionLog()  # auto-save session log (crash হলেও থেকে যাবে)
    history = CommandHistory()

    def reader_thread(ser):
        # শুধু পড়ে queue-তে দেয় — Tk/GUI/engine কিছুই ছোঁয় না
        stop = getattr(ser, "_reader_stop", None)
        while stop is None or not stop.is_set():
            try:
                chunk = ser.read(512)
            except Exception:
                q.put(("disconnected", ser))
                return
            if chunk:
                q.put(("rx", chunk))

    # ---- banner + live status ----
    head = tk.Frame(root, bg="#37474f")
    head.grid(row=LAYOUT["rows"]["head"], column=0, sticky="ew")
    banner_var = tk.StringVar(value="⚪ Not ARMED — press a Menu button")
    banner = tk.Label(head, textvariable=banner_var, bg="#37474f",
                      fg="white", font=FONT_BIG, anchor="w", padx=8, pady=2)
    banner.pack(fill="x")
    ttl_var = tk.StringVar(value=ttl_display(None, False))
    tk.Label(head, textvariable=ttl_var, bg="#37474f", fg="#ffe082",
             font=FONT_B, anchor="w", padx=8)  # not packed: in checklist
    lan_var = tk.StringVar(value="")
    tk.Label(head, textvariable=lan_var, bg="#37474f", fg="#a5d6a7",
             font=FONT, anchor="w", padx=8)  # not packed: in checklist
    check_var = tk.StringVar(value="")
    _check_lbl = tk.Label(head, textvariable=check_var, bg="#37474f",
                          fg="white", font=FONT, anchor="w", padx=8,
                          justify="left")
    _check_lbl.pack(fill="x")
    detail_var = tk.StringVar(value="")
    # v10 light UI: detail/stats/tail go to Problem Report, not screen
    diag_var = tk.StringVar(value="")
    diag_label = tk.Label(head, textvariable=diag_var, bg="#37474f",
                          fg="white", font=FONT_B, anchor="w", padx=8,
                          pady=2, justify="left")
    diag_label.pack(fill="x")

    def _wrap_to_window(_e=None):
        w = max(400, root.winfo_width() - 24)
        _check_lbl.config(wraplength=w)
        diag_label.config(wraplength=w)
    root.bind("<Configure>", _wrap_to_window)
    stats_var = tk.StringVar(value="")

    tail_var = tk.StringVar(value="Serial: (nothing received yet)")


    # ---- split screen: left = work/controls, right = LOG/terminal ----
    # Drag the middle sash left/right to resize the log side.
    paned = tk.PanedWindow(root, orient="horizontal", sashwidth=8,
                           sashrelief="raised", bg="#90a4ae")
    paned.grid(row=1, column=0, sticky="nsew")
    left = tk.Frame(paned)
    right = tk.Frame(paned)
    left.columnconfigure(0, weight=1)
    right.columnconfigure(0, weight=1)
    right.rowconfigure(0, weight=1)
    paned.add(left, minsize=380, stretch="always")
    paned.add(right, minsize=300, stretch="always")

    def _split_half():
        try:
            paned.sash_place(0, max(380, root.winfo_width() // 2), 0)
        except Exception:
            pass
    root.after(80, _split_half)

    # ---- 1) TTL ----
    bar1 = tk.Frame(left)
    bar1.grid(row=LAYOUT["rows"]["toolbar"], column=0, sticky="ew",
              padx=4, pady=1)
    bar1.columnconfigure(0, weight=1)
    f1 = tk.LabelFrame(bar1, text="TTL Module — auto-detect",
                       font=FONT_B, padx=4, pady=2)
    f1.grid(row=0, column=0, sticky="ew", padx=(0, 2))
    port_var = tk.StringVar()
    port_box = ttk.Combobox(f1, textvariable=port_var, width=24,
                            state="readonly", font=FONT)
    port_box.grid(row=0, column=0, padx=2, pady=1, sticky="ew")
    f1.columnconfigure(0, weight=1)
    auto_var = tk.BooleanVar(value=True)
    tk.Checkbutton(f1, text="Auto", variable=auto_var,
                   font=FONT, command=lambda: on_auto_toggle()).grid(
                       row=0, column=1, padx=2)
    connect_btn = tk.Button(f1, text="Connect", font=FONT_B, width=11,
                            command=lambda: on_connect_btn())
    connect_btn.grid(row=0, column=2, padx=2)
    tk.Button(f1, text="↻", font=FONT_B, width=3,
              command=lambda: scan_ports(force_log=True)).grid(
                  row=0, column=3, padx=2)

    # ---- model selector (v12 universal) ----
    fmodel = tk.LabelFrame(bar1, text="Router Model — select or AUTO-DETECT from boot log / file",
                           font=FONT_B, padx=4, pady=2)
    fmodel.grid(row=2, column=0, sticky="ew", pady=(2, 0))
    fmodel.columnconfigure(0, weight=1)
    model_var = tk.StringVar(value=model_label("generic"))
    _model_by_label = {model_label(m): m for m in MODEL_ORDER}
    model_box = ttk.Combobox(fmodel, textvariable=model_var, width=34,
                             state="readonly", font=FONT)
    model_box["values"] = [model_label(m) for m in MODEL_ORDER]
    model_box.grid(row=0, column=0, padx=2, pady=1, sticky="ew")
    model_info_var = tk.StringVar(
        value="Generic: terminal+TFTP work, flash-write BLOCKED until model verified.")
    tk.Label(fmodel, textvariable=model_info_var, font=FONT, anchor="w",
             wraplength=900, justify="left").grid(
                 row=1, column=0, padx=2, sticky="ew")
    def on_model_selected(_e=None):
        mid = _model_by_label.get(model_var.get(), "generic")
        ctl.set_model(mid)
        p = profile_of(mid)
        model_info_var.set(
            f"{p['name']}: {p['soc']}, RAM {p['ram_mb'] or '?'}MB, "
            f"{p['flash']}, IP {p['ip']}, baud {p['baud']}. "
            f"Recovery: {p['recovery']}. {p['notes']}")
        refresh_menu_buttons()
    model_box.bind("<<ComboboxSelected>>", on_model_selected)

    def on_auto_toggle():
        ctl.auto = auto_var.get()
        if ctl.auto:
            ctl.manual_device = ""
            ctl.paused = False
            ctl.next_connect_at = 0.0
            log("Auto-detect on — will connect by itself when a module is found.")
        else:
            log("Auto-detect off — choose a COM yourself and press Connect.")

    def on_port_selected(_event=None):
        dev = device_from_label(port_var.get())
        if not dev:
            return
        ctl.manual_device = dev
        ctl.auto = False
        auto_var.set(False)
        ctl.paused = False
        ctl.next_connect_at = 0.0
        log(f"Manually chosen COM: {dev} — this one will be used (until Auto is turned on again).")
        if ctl.ser and ctl.device != dev:
            ctl.handle_disconnect("a different COM was chosen manually")

    port_box.bind("<<ComboboxSelected>>", on_port_selected)

    def on_connect_btn():
        if ctl.ser:
            ctl.paused = True
            ctl.handle_disconnect("you pressed Disconnect")
            log("Paused — press Connect again or a menu button to continue.")
        else:
            ctl.paused = False
            ctl.next_connect_at = 0.0
            dev = device_from_label(port_var.get())
            if dev and not ctl.auto:
                ctl.manual_device = dev
            scan_ports(force_log=True)

    def scan_ports(force_log=False):
        ports = list_serial_ports()
        state["ports"] = ports
        values = [port_label(p) for p in ports]
        if list(port_box["values"]) != values:
            port_box["values"] = values
        cur = device_from_label(port_var.get())
        if values and cur not in [p["device"] for p in ports]:
            port_var.set(port_label(pick_ttl_port(ports)))
        if not values:
            port_var.set("")
        if force_log:
            log("TTL module: " + (", ".join(port_label(p) for p in ports)
                or "none at all — plug in a TTL module, is the driver installed?"))
        return ports

    # ---- 2) file ----
    bar2 = tk.Frame(left)
    bar2.grid(row=LAYOUT["rows"]["filebar"], column=0, sticky="ew",
              padx=4, pady=1)
    bar2.columnconfigure(0, weight=1)
    f2 = tk.LabelFrame(bar2, text="File", font=FONT_B, padx=4, pady=2)
    f2.grid(row=0, column=0, sticky="ew")
    file_var = tk.StringVar(value="No file selected")
    tk.Label(f2, textvariable=file_var, font=FONT, anchor="w").pack(
        side="left", fill="x", expand=True, padx=4)
    ip_var = tk.BooleanVar(value=True)
    tk.Checkbutton(f2, text=f"IP {PC_IP} fixed",
                   variable=ip_var, font=FONT,
                   command=lambda: setattr(ctl.lan, "ip_keep",
                                           ip_var.get())).pack(
                       side="right", padx=2)
    tk.Button(f2, text="📁 Select File", font=FONT_B,
              command=lambda: choose_file()).pack(side="right", padx=2)
    extract_btn = tk.Button(f2, text="🗂 Extract",
                            font=FONT_B, state="disabled",
                            command=lambda: extract_dump_gui())
    extract_btn.pack(side="right", padx=2)

    def extract_dump_gui():
        item = state.get("last_file")
        if not item:
            messagebox.showinfo("Extract", "Choose a dump file first.")
            return
        data, name, _a = item
        folder = filedialog.askdirectory(
            title="Folder to extract partitions into")
        if not folder:
            return
        out_dir = os.path.join(
            folder, os.path.splitext(name)[0] + "-partitions")
        try:
            manifest, rows = extract_dump_partitions(data, out_dir)
        except OSError as e:
            messagebox.showerror("Extract failed", str(e))
            return
        log(f"🗂 Extracted {len(rows)} partitions/images to {out_dir}")
        for r in rows:
            log(f"   {r['name']}  {r['size']:,} bytes  "
                f"sha256 {r['sha'][:16]}…")
        messagebox.showinfo(
            "Extract done",
            f"{len(rows)} files extracted to:\n{out_dir}\n\n"
            "Manifest with sizes + SHA-256:\n" + manifest)

    # ---- LAN panel (v10, compact): adapter + IP + TFTP tools ----
    flan = tk.LabelFrame(bar1, text="LAN + IP 192.168.31.100 + TFTP",
                         font=FONT_B, padx=4, pady=2)
    flan.grid(row=1, column=0, sticky="ew", pady=(2, 0))
    lan_adapter_var = tk.StringVar(value="(auto)")
    lan_adapter_box = ttk.Combobox(flan, textvariable=lan_adapter_var,
                                   width=12, state="readonly", font=FONT)
    lan_adapter_box.pack(side="left", padx=1)

    def on_lan_adapter(_e=None):
        v = lan_adapter_var.get()
        ctl.lan.manual_adapter = "" if v == "(auto)" else v
        ctl.lan.next_set_at = 0.0
        state["lan_due"] = 0.0
        log("LAN adapter: " + (v if ctl.lan.manual_adapter else
                               "auto (wired Ethernet)"))

    lan_adapter_box.bind("<<ComboboxSelected>>", on_lan_adapter)

    def run_bg(fn):
        threading.Thread(target=lambda: q.put(("log", fn())),
                         daemon=True).start()

    def btn_admin():
        ok, msg = relaunch_as_admin()
        log(("🛡 " if ok else "❌ ") + msg)

    def btn_firewall():
        def work():
            ctl.tftp.firewall_state = ensure_firewall_rule(log)
            return "Firewall state: " + ctl.tftp.firewall_state
        threading.Thread(target=work, daemon=True).start()

    def btn_selftest():
        def work():
            if not ctl.tftp.running and ctl.file_data:
                ctl.tftp.set_file(ctl.file_data, ctl.file_name or "mi.trx")
                ctl.tftp.start()
            ok, msg = ctl.tftp.selftest()
            q.put(("log", ("🧪 TFTP self-test: " if ok else
                           "🧪 TFTP self-test ") + msg))
        threading.Thread(target=work, daemon=True).start()
        log("🧪 TFTP self-test running…")

    def btn_dhcp():
        name = ctl.lan.adapter
        if name and messagebox.askyesno(
                "Restore DHCP",
                f"Remove fixed IP from '{name}' and restore automatic "
                "(DHCP) IP?"):
            run_bg(lambda: restore_dhcp(name)[1])

    tk.Button(flan, text="🛡 Admin", font=FONT_B,
              command=btn_admin).pack(side="left", padx=1)
    tk.Button(flan, text="🔥 Firewall", font=FONT_B,
              command=btn_firewall).pack(side="left", padx=1)
    tk.Button(flan, text="🧪 TFTP Test", font=FONT_B,
              command=btn_selftest).pack(side="left", padx=1)
    tk.Button(flan, text="DHCP", font=FONT,
              command=btn_dhcp).pack(side="left", padx=1)


    def choose_file():
        path = filedialog.askopenfilename(
            title="Choose a file (any file - auto-analyzed)",
            filetypes=[("All files", "*.*"),
                       ("Firmware", "*.trx *.bin *.img")])
        if not path:
            if ctl.armed_mode in (1, 2) and not ctl.file_ok:
                log("No file chosen - still ARMED. Press 'Choose file' "
                    "and give a file, it starts by itself.")
            return False
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as e:
            messagebox.showerror("Could not read file", str(e))
            return False
        name = os.path.basename(path)
        analysis = analyze_file(data, name)
        _fm = model_from_hw(analysis.get("hdr1_hardware", "")) or \
            analysis.get("model_hint", "")
        if _fm and ctl.model_id != "generic" and _fm != ctl.model_id:
            log(f"⚠⚠ File model {profile_of(_fm)['name']} != selected "
                f"{profile_of(ctl.model_id)['name']} — flash routes "
                f"for this file are hard-blocked.")
        send_name = sanitize_send_name(name)
        confirmed = False
        log("File analysis: " + name + " (" + format(len(data), ",")
            + " bytes)")
        log("   Type: " + analysis["label"])
        log("   Magic: " + (analysis["magic"] or "none")
            + " | SHA-256: " + analysis["sha"])
        log("   Route: " + analysis["route"] + " - " + analysis["desc"])
        if analysis["kind"] in PADAVAN_KINDS or \
                analysis["kind"] == "rootfs_squashfs":
            log(CRED_WARNING)
        if analysis["route"] == "usb_recovery":
            if messagebox.askyesno(
                    "Official stock firmware (HDR1)",
                    analysis["desc"] + "\n\n"
                    "Prepare USB recovery file now?\n"
                    "YES = copy this file as miwifi.bin to a folder/"
                    "pendrive you choose (safe, recommended).\n"
                    "NO = do not prepare (you will be asked about "
                    "forcing TFTP)."):
                folder = filedialog.askdirectory(
                    title="Choose pendrive / folder for miwifi.bin")
                if folder:
                    try:
                        out = prepare_miwifi_bin(data, folder)
                        log("USB recovery file ready: " + out)
                        messagebox.showinfo(
                            "USB recovery file ready",
                            "Saved: " + out + "\n\nSteps:\n"
                            "1. Pendrive must be FAT32, miwifi.bin in "
                            "the root folder.\n"
                            "2. Plug pendrive into the router USB "
                            "port.\n"
                            "3. Hold the Reset button, turn power on, "
                            "keep holding about 10 seconds.\n"
                            "4. Wait 3-5 minutes. Do not turn off "
                            "power.\n"
                            "Note: this needs the stock recovery "
                            "(kernel0) intact.")
                    except OSError as e:
                        messagebox.showerror("Could not copy file",
                                             str(e))
                ctl.set_file(data, send_name, confirmed=False)
                file_var.set(name + " - " + analysis["label"]
                             + " - route: USB recovery (miwifi.bin)")
                return True
            typed = simpledialog.askstring(
                "Force TFTP? BRICK WARNING",
                "Sending official HDR1 stock firmware via Menu 1/2 "
                "TFTP can CORRUPT the router (this overwrote kernel0 "
                "before).\n\nOnly do this if you are 100% sure.\n"
                "Type SEND to force TFTP, or Cancel:")
            confirmed = typed_confirm_ok("SEND", typed)
            if not confirmed:
                log("HDR1 file not sent via TFTP (no typed "
                    "confirmation). USB recovery is the correct route.")
        elif analysis["route"] in ("ssh_plan", "confirm_tftp"):
            word = analysis["confirm_word"]
            typed = simpledialog.askstring(
                "Confirm file route",
                analysis["label"] + "\n\n" + analysis["desc"]
                + "\n\nCancel = do not send via TFTP (recommended "
                "route above).\nType " + word + " to serve this file "
                "via generic TFTP anyway:")
            confirmed = typed_confirm_ok(word, typed)
            if not confirmed:
                log("File not confirmed for TFTP: " + name
                    + " - route: " + analysis["route"])
        ctl.set_file(data, send_name, confirmed=confirmed)
        file_var.set(file_one_line(name, analysis)
                     + (" (confirmed)" if confirmed else ""))
        state["last_file"] = (data, name, analysis)
        extract_btn.config(
            state="normal" if analysis["kind"] == "dump" else "disabled")
        if ctl.armed_mode in (1, 2) and not ctl.file_ok:
            log("This file is not going via Menu 1/2 yet - staying "
                "ARMED. " + ctl.file_block_msg)
        return True

    # ---- 3) menu buttons = ARM + START ----
    f3 = tk.Frame(left)
    f3.grid(row=LAYOUT["rows"]["menu"], column=0, sticky="ew",
            padx=4, pady=2)
    MODES = [(m, menu_labels("generic")[m][0]) for m in (1, 2, 3, 4)]
    mode_btns = {}
    for i, (m, label) in enumerate(MODES):
        b = tk.Button(f3, text=label, font=FONT_BIG, height=1,
                      bg="#e0e0e0",
                      command=lambda m=m: on_menu_button(m))
        b.grid(row=0, column=i, padx=2, pady=1, sticky="ew")
        mode_btns[m] = b
        f3.columnconfigure(i, weight=1)
    stop_btn = tk.Button(f3, text="■ STOP", font=FONT_BIG,
                         bg="#b71c1c", fg="white", height=1,
                         command=lambda: on_stop())
    stop_btn.grid(row=0, column=4, sticky="ew", padx=2, pady=1)
    f3.columnconfigure(4, weight=1)

    def refresh_menu_buttons():
        labels = menu_labels(ctl.model_id)
        for m, b in mode_btns.items():
            label, enabled, _reason = labels[m]
            MODES[m - 1] = (m, label)
            b.config(text=label + (" ● ARMED" if ctl.armed_mode == m
                                   else ""),
                     state="normal" if enabled else "disabled")
        # boot-flag fix + SSH plan are R3-specific
        _r3 = ctl.model_id == "r3"
        for b in cmd_btns:
            b.config(state="normal" if (_r3 and
                     (state["prompt_seen"] or ctl.prompt_seen))
                     else "disabled")
        _af_on = _r3 and (state["prompt_seen"] or ctl.prompt_seen)
        auto_fix_btn.config(state="normal" if _af_on else "disabled",
                            bg="#1565c0" if _r3 else "#9e9e9e",
                            text="⚡ AUTO fix" if _r3 else
                            "⚡ AUTO fix (R3 only)")
    def on_menu_button(mode):
        if ctl.armed_mode == mode:
            on_stop()
            return
        if mode == 2 and not messagebox.askyesno(
                "Menu 2 = FLASH",
                'Menu 2 will write to flash. Once ARMED it keeps trying '
                'by itself until success (STOP stops it).\n'
                "Do not turn off power while writing. Are you sure?"):
            log("Menu 2 not ARMED (you said no).")
            return
        ctl.arm(mode)
        if mode in (1, 2) and not ctl.file_ok:
            choose_file()  # picker; cancel হলেও ARMED থাকবে
        scan_ports()

    def on_stop():
        ctl.disarm("STOP")
        log("■ STOP — auto stopped. Press a menu button to start again.")

    # ---- 4) menu 4 commands ----
    f4 = tk.LabelFrame(left, text="Boot-flag commands (MT7620 # prompt)",
                       font=FONT_B, padx=4, pady=2)
    f4.grid(row=LAYOUT["rows"]["bootflags"], column=0, sticky="ew",
            padx=4, pady=1)
    cmd_btns = []
    for i, cmd in enumerate(BOOT_FLAG_COMMANDS):
        b = tk.Button(f4, text=cmd, font=("Consolas", 8), state="disabled",
                      command=lambda c=cmd: ctl.send_command(c))
        b.grid(row=i // 3, column=i % 3, padx=2, pady=0, sticky="ew")
        f4.columnconfigure(i % 3, weight=1)
        cmd_btns.append(b)
    auto_fix_btn = tk.Button(
        f4, text="⚡ AUTO fix", font=FONT_B, bg="#1565c0",
        fg="white", state="disabled", command=lambda: start_auto_fix())
    auto_fix_btn.grid(row=1, column=2, sticky="ew", padx=2, pady=1)
    f4.columnconfigure(2, weight=1)
    manual_var = tk.StringVar()

    # auto boot-flag fix: GUI thread state machine (worker thread নয়)
    def start_auto_fix():
        if state["auto_fix"]:
            log("Auto boot-flag fix is already running…")
            return
        state["auto_fix"] = {"step": -1, "deadline": time.time() + 4,
                             "mark": len(state["rx_tail"])}
        ctl._send(b"\r")
        log("⚡ Auto boot-flag fix started — looking for prompt…")

    def tick_auto_fix():
        af = state["auto_fix"]
        if not af:
            return
        new = state["rx_tail"][af["mark"]:].lower() \
            if len(state["rx_tail"]) >= af["mark"] else \
            state["rx_tail"].lower()
        step = af["step"]
        if step == -1:
            if _has(new, _PROMPT):
                af["step"] = 0
                af["mark"] = len(state["rx_tail"])
                af["deadline"] = time.time() + 6
                log(f"➤ {BOOT_FLAG_COMMANDS[0]}")
                ctl._send(BOOT_FLAG_COMMANDS[0] + "\r")
            elif time.time() > af["deadline"]:
                state["auto_fix"] = None
                log('❌ MT7620 # prompt not found — first ARM with the Menu 4 button to '
                    'enter the command line, then try again.')
            return
        cmd = BOOT_FLAG_COMMANDS[step]
        if cmd == "saveenv":
            if _has(new, ("done", "doe", "don")) and \
                    _has(new, ("aving", "environment")):
                log("✔ Saving Environment to NAND... Done — saved!")
                state["auto_fix"] = None
                if messagebox.askyesno(
                        "Boot-flag fix saved",
                        "saveenv Done — flags are saved.\n"
                        'Reset now? The router will restart and boot straight '
                        'will boot from kernel2/Padavan.'):
                    log("➤ reset")
                    ctl._send("reset\r")
                    log('🎉 Boot-flag fix done — router will boot straight '
                        'will boot from kernel2/Padavan.')
                else:
                    log('Reset not sent — flags are saved. Send '
                        "'reset' command yourself later or power cycle.")
            elif time.time() > af["deadline"]:
                state["auto_fix"] = None
                log('❌ saveenv Done not seen — not sending reset. '
                    'Send a Problem Report.')
            return
        if _has(new, _PROMPT):
            af["step"] = step + 1
            af["mark"] = len(state["rx_tail"])
            af["deadline"] = time.time() + 10
            nxt = BOOT_FLAG_COMMANDS[af["step"]]
            log(f"➤ {nxt}")
            ctl._send(nxt + "\r")
        elif time.time() > af["deadline"]:
            state["auto_fix"] = None
            log(f"❌ '{cmd}' the prompt did not return — stopped. See the log.")

    # ---- SSH plan ----
    def show_ssh_plan():
        if ctl.model_id != "r3":
            messagebox.showwarning(
                "SSH plan is R3-only",
                "This SSH one-shot plan (kernel1_fixed + rootfs0) is "
                "verified only for Mi Router 3 (R3). For " +
                profile_of(ctl.model_id)["name"] + " use: " +
                profile_of(ctl.model_id)["recovery"] +
                ". Do not write R3 partitions to another model.")
            return
        win = tk.Toplevel(root)
        win.title("SSH One-Shot Plan — Padavan install (from stock)")
        win.geometry("720x520")
        tk.Label(win, text='Condition: router boots stock, SSH on, root '
                           'login works. Put kernel1_fixed.bin + '
                           'rootfs0.bin on the pendrive. Stop if any gate does not match. '
                           'stop.\n' + CRED_WARNING,
                 font=FONT, justify="left", wraplength=690).pack(
                     anchor="w", padx=8, pady=6)
        box = scrolledtext.ScrolledText(win, font=("Consolas", 10),
                                        height=24)
        box.pack(fill="both", expand=True, padx=8)
        lines = []
        for label, cmd in SSH_PLAN:
            lines.append(f"# {label}")
            lines.append(cmd)
        box.insert("end", "\n".join(lines))
        box.config(state="disabled")
        row = tk.Frame(win)
        row.pack(fill="x", padx=8, pady=6)

        def copy_all():
            root.clipboard_clear()
            root.clipboard_append("\n".join(c for _, c in SSH_PLAN))
            log("📋 All SSH plan commands copied.")
        tk.Button(row, text="📋 Copy all commands", font=FONT_B,
                  command=copy_all).pack(side="left", padx=4)
        tk.Label(row, text='Paste into SSH one at a time and verify each gate — '
                           'not all at once.', font=FONT).pack(side="left")

    tk.Button(bar2, text="📋 SSH Plan", font=FONT_B, bg="#6a1b9a",
              fg="white", command=show_ssh_plan).grid(
                  row=0, column=1, sticky="ew", padx=(4, 0))

    # ---- 5) TTL command panel (manual terminal + quick buttons) ----
    fcmd = tk.LabelFrame(left, text="Click commands (U-Boot / Linux)",
                         font=FONT_B, padx=4, pady=2)
    fcmd.grid(row=LAYOUT["rows"]["clickcmds"], column=0, sticky="ew",
              padx=4, pady=1)
    cmd_status_var = tk.StringVar(value="")
    for c in range(LAYOUT["click_cols"]):
        fcmd.columnconfigure(c, weight=1)

    def send_manual_gui(cmd=None):
        text = (manual_var.get() if cmd is None else cmd).strip()
        if not text:
            return
        danger = dangerous_reason(text)
        confirmed = False
        if danger:
            if not messagebox.askyesno(
                    "Dangerous command",
                    "Command: " + text + "\n\n" + danger + "\n\n"
                    "This can brick the router. Send it anyway?"):
                log("Dangerous command not sent: " + text)
                return
            confirmed = True
        ok, msg = ctl.send_manual(text, confirmed=confirmed)
        if ok:
            write_log("» TX: " + text)
            history.add(text)
            if cmd is None:
                manual_var.set("")
        else:
            messagebox.showwarning("Command not sent", msg)

    def hist_up(_e):
        manual_var.set(history.up(manual_var.get()))
        return "break"

    def hist_down(_e):
        manual_var.set(history.down(manual_var.get()))
        return "break"

    def send_key_gui(key_name):
        ok, msg = ctl.send_raw_key(key_name)
        if not ok:
            messagebox.showwarning("Key not sent", msg)

    quick_btns = []

    def quick_cmd_gui(cmd, confirm):
        if cmd.startswith("KEY:"):
            send_key_gui(cmd[4:])
            return
        if confirm and not messagebox.askyesno(
                "Confirm command", "Send this command?\n\n" + cmd):
            log("Command cancelled: " + cmd)
            return
        ok, msg = ctl.send_manual(cmd, confirmed=True)
        if ok:
            history.add(cmd)
        else:
            messagebox.showwarning("Command not sent", msg)

    def add_quick_row(row, title, items):
        cols = LAYOUT["click_cols"]
        for i, (label, cmd, confirm) in enumerate(items):
            _lbl = (label.split(" (")[0]
                    .replace("Check flag: flag_try_", "flag ")
                    .replace("_failed", "?")
                    .replace("cat /proc/mtd", "/proc/mtd")
                    .replace("dmesg | tail -20", "dmesg tail"))
            b = tk.Button(fcmd, text=_lbl,
                          font=("Consolas", 8),
                          command=lambda c=cmd, cf=confirm:
                          quick_cmd_gui(c, cf))
            b.grid(row=row + i // cols, column=i % cols, padx=2,
                   pady=0, sticky="ew")
            quick_btns.append(b)
        return row + (len(items) + cols - 1) // cols

    add_quick_row(0, "", UBOOT_QUICK + LINUX_QUICK + [
        ("Enter", "KEY:Enter", False), ("Ctrl+C", "KEY:Ctrl+C", False),
        ("Ctrl+D", "KEY:Ctrl+D", False), ("Esc", "KEY:Esc", False)])

    # ---- log ----
    f5 = tk.LabelFrame(right, text="LOG / TERMINAL — live router output (drag middle bar to resize)",
                       font=FONT_B, padx=4, pady=2)
    f5.grid(row=LAYOUT["rows"]["terminal"], column=0, sticky="nsew",
            padx=4, pady=1)
    f5.columnconfigure(0, weight=1)
    f5.rowconfigure(0, weight=1)
    term_head_var = tk.StringVar(value="Terminal: waiting…")
    tk.Label(f5, textvariable=term_head_var, font=FONT_B, anchor="w",
             fg="#1b5e20")  # not gridded: state is in banner/checklist
    log_box = scrolledtext.ScrolledText(f5, font=("Consolas", 9),
                                        bg="#111111", fg="#69f0ae",
                                        wrap="word", height=8)
    log_box.grid(row=0, column=0, sticky="nsew")
    log_box.config(state="disabled")
    cmd_row = tk.Frame(left)
    cmd_row.grid(row=LAYOUT["rows"]["cmdrow"], column=0, sticky="ew",
                 padx=4, pady=2)
    tk.Label(cmd_row, text="Command:", font=FONT_B).pack(side="left", padx=2)
    term_entry = tk.Entry(cmd_row, textvariable=manual_var,
                          font=("Consolas", 11))
    term_entry.pack(side="left", fill="x", expand=True, padx=2)
    term_entry.bind("<Return>", lambda e: send_manual_gui())
    term_entry.bind("<Up>", hist_up)
    term_entry.bind("<Down>", hist_down)
    tk.Button(cmd_row, text="▶ Send", font=FONT_B,
              command=lambda: send_manual_gui()).pack(side="left", padx=2)
    pause_var = tk.BooleanVar(value=False)
    tk.Checkbutton(cmd_row, text="Pause scroll", variable=pause_var,
                   font=FONT).pack(side="left", padx=2)
    btn_row = tk.Frame(right)
    btn_row.grid(row=LAYOUT["rows"]["logrow"], column=0, sticky="ew",
                 padx=1, pady=2)
    tk.Button(btn_row, text="📋 Copy", font=FONT_B,
              command=lambda: copy_log()).pack(side="left", padx=0)
    tk.Button(btn_row, text="💾 Save", font=FONT_B,
              command=lambda: save_log()).pack(side="left", padx=0)
    tk.Button(btn_row, text="📂 Folder", font=FONT_B,
              command=lambda: open_log_folder()).pack(side="left", padx=0)
    tk.Button(btn_row, text="🩺 Report", font=FONT_B,
              bg="#ef6c00", fg="white",
              command=lambda: problem_report()).pack(side="left", padx=0)
    tk.Button(btn_row, text="Clear", font=FONT,
              command=lambda: clear_log()).pack(side="left", padx=0)
    ts_var = tk.BooleanVar(value=True)
    tk.Checkbutton(btn_row, text="Time", variable=ts_var,
                   font=FONT).pack(side="left", padx=1)
    raw_var = tk.BooleanVar(value=False)
    tk.Checkbutton(btn_row, text="Raw", variable=raw_var,
                   font=FONT).pack(side="left", padx=1)
    log_path_var = tk.StringVar(value="")
    tk.Label(btn_row, textvariable=log_path_var, font=FONT,
             fg="#555555", anchor="w")  # not packed: path is in log/report

    def write_log(msg):
        ts = datetime.now().strftime("%H:%M:%S")
        slog.write(msg, ts=ts)  # auto-save file + memory (always timed)
        log_box.config(state="normal")
        for line in str(msg).split("\n"):
            prefix = f"[{ts}] " if ts_var.get() else ""
            log_box.insert("end", f"{prefix}{line}\n")
        if not pause_var.get():
            log_box.see("end")
        log_box.config(state="disabled")
        log_path_var.set("Log auto-saved" if slog.path else
                         "Log: memory only")

    def copy_log():
        root.clipboard_clear()
        root.clipboard_append(slog.text())
        write_log("📋 Full log copied to clipboard — paste it to Muse "
                  "or anywhere to share.")

    def open_log_folder():
        folder = slog.dir or os.path.expanduser("~")
        try:
            if os.name == "nt":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
            write_log("📂 Log folder opened: " + folder)
        except Exception as e:
            messagebox.showwarning(
                "Log Folder",
                "Could not open the folder automatically.\n"
                "Log folder is:\n" + folder + "\n(" + str(e) + ")")

    def problem_report():
        now = time.monotonic()
        info = {
            "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "windows": windows_version_text(),
            "admin": "yes" if state["admin"] else "NO - run as "
                     "administrator for IP/TFTP",
            "diagnosis": ctl.diagnosis(),
            "ttl": ctl.ttl_text(),
            "lan": ctl.lan.lan_text(),
            "ip": ctl.lan.ip_text(),
            "tftp": ("running UDP 69, requests "
                     + str(ctl.tftp.rrq_count) + ", transfers "
                     + str(ctl.tftp.transfers)) if ctl.tftp.running
                    else "not running (" + (ctl.tftp.last_error
                                            or "not started") + ")",
            "file": (ctl.file_name + " (" + format(len(ctl.file_data),
                     ",") + " bytes)") if ctl.file_name
                    else "no file selected",
            "engine": ctl.status_text(now),
            "stats": ctl.stats_text(now),
            "last_error": ctl.last_error,
            "checklist": ctl.checklist_text(now),
            "adapters": adapters_text(ctl.lan.adapters, ctl.lan.adapter),
            "firewall": ctl.tftp.firewall_state,
            "tftp_rrq": f"{ctl.tftp.rrq_count} (last asked: "
                        f"{ctl.tftp.last_asked or '-'} from "
                        f"{ctl.tftp.last_client or '-'})",
        }
        report = build_problem_report(info, slog.text())
        saved = ""
        if slog.dir:
            try:
                saved = os.path.join(
                    slog.dir, "Problem-Report-"
                    + datetime.now().strftime("%Y-%m-%d_%H%M%S") + ".txt")
                with open(saved, "w", encoding="utf-8") as fh:
                    fh.write(report)
            except OSError:
                saved = ""
        root.clipboard_clear()
        root.clipboard_append(report)
        write_log("🩺 Problem Report created and copied to clipboard"
                  + (" — saved to " + saved if saved else "")
                  + ". Paste it to Muse to share.")
        messagebox.showinfo(
            "Problem Report ready",
            "The full Problem Report is copied to your clipboard.\n"
            "Paste it to Muse (or anywhere) to share.\n"
            + ("Saved file:\n" + saved if saved else
               "File could not be saved, but the copy worked."))

    def clear_log():
        log_box.config(state="normal")
        log_box.delete("1.0", "end")
        log_box.config(state="disabled")

    def save_log():
        path = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Text", "*.txt")],
            initialfile="mi-router-3-log.txt")
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(slog.text())
            write_log(f"Log saved: {path}")

    def handle_rx(chunk):
        text = chunk.decode(errors="ignore")
        state["rx_tail"] = (state["rx_tail"] + text)[-8000:]
        ctl.feed_bytes(chunk)
        # v10 terminal: RX exactly as received, partial lines live
        slog.write("RX: " + text.replace("\n", "\\n"))
        log_box.config(state="normal")
        log_box.insert("end", format_terminal_rx(
            text, datetime.now().strftime("%H:%M:%S")
            if ts_var.get() and state.get("rx_at_line_start", True)
            else None))
        state["rx_at_line_start"] = text.endswith(("\n", "\r"))
        if not pause_var.get():
            log_box.see("end")
        log_box.config(state="disabled")

    def refresh_banner():
        now = time.monotonic()
        banner_var.set(ctl.status_text(now))
        ttl_var.set(ctl.ttl_text())
        lan_var.set(ctl.lan.lan_text() + "  |  " + ctl.lan.ip_text()
                    + "  |  " + ctl.lan.ready_text(
                        ctl.tftp.running, ctl.armed_mode,
                        ctl.tftp.rrq_count))
        _eng = ctl.engine
        _rx_ago = ("never" if not ctl.last_rx_at else
                   f"{max(0, int(now - ctl.last_rx_at))}s ago")
        term_head_var.set(
            (f"Sending '{ctl.armed_mode}' × {ctl.flood_rate(now)}/sec | "
             if ctl.armed and _eng and _eng.state == "catching" else "")
            + f"State: {_eng.state if _eng else 'idle'} | "
            f"RX {ctl.rx_bytes:,} B (last {_rx_ago}) | "
            f"TFTP RRQ {ctl.tftp.rrq_count} | "
            f"transfer {ctl.tftp.progress_pct}%")
        _names = ["(auto)"] + [a["name"] for a in ctl.lan.adapters]
        if list(lan_adapter_box["values"]) != _names:
            lan_adapter_box["values"] = _names
        check_var.set("🔍 " + ctl.checklist_text(now))
        detail_var.set(ctl.detail_text(now))
        diag = ctl.diagnosis()
        diag_var.set(diag)
        diag_label.config(bg="#1b5e20" if diag.startswith("🟢") else
                          "#b71c1c" if diag.startswith("❌") else
                          "#e65100")
        stats_var.set(ctl.stats_text(now))
        ok_cmd, why_cmd = ctl.manual_decision()
        cmd_status_var.set(
            "Commands ready — type below or use a quick button. "
            "Up/Down arrows = history." if ok_cmd else
            "Commands paused: " + why_cmd)
        for b in quick_btns:
            b.config(state="normal" if ok_cmd else "disabled")
        if ctl.result == "success":
            bg = "#1b5e20"
        elif ctl.result == "failed":
            bg = "#b71c1c"
        elif ctl.armed:
            bg = "#bf360c"
        else:
            bg = "#37474f"
        head.config(bg=bg)
        banner.config(bg=bg)
        for m, b in mode_btns.items():
            if ctl.armed_mode == m:
                b.config(bg="#d84315", fg="white")
            else:
                b.config(bg="#e0e0e0", fg="black")
        refresh_menu_buttons()
        connect_btn.config(text="Disconnect" if ctl.ser else "Connect")
        tail = (state["rx_tail"][-220:].replace("\r", " ")
                .replace("\n", " ⏎ "))
        tail_var.set("Serial live: " + (tail or "(nothing received yet)"))
        # model-aware quick commands: R3 flags/nvram only where valid
        _cmds = profile_of(ctl.model_id)["commands"]
        for _b, (_lbl, _cmd, _cf) in zip(
                quick_btns, UBOOT_QUICK + LINUX_QUICK +
                [("Enter", "KEY:Enter", False),
                 ("Ctrl+C", "KEY:Ctrl+C", False),
                 ("Ctrl+D", "KEY:Ctrl+D", False),
                 ("Esc", "KEY:Esc", False)]):
            _ok = ok_cmd
            if "flag_" in _cmd and "r3flags" not in _cmds:
                _ok = False
            if _cmd.startswith("nvram") and "nvram" not in _cmds:
                _ok = False
            if _cmd in ("printenv", "version", "saveenv", "reset") \
                    and "uboot" not in _cmds and ctl.model_id != "generic":
                _ok = False
            _b.config(state="normal" if _ok else "disabled")

    # ---- একটাই pump loop: queue + watchdog + heartbeat ----
    def pump():
        try:
            while True:
                kind, payload = q.get_nowait()
                if kind == "log":
                    write_log(payload)
                elif kind == "rx":
                    handle_rx(payload)
                elif kind == "disconnected":
                    if ctl.ser is payload:
                        ctl.handle_disconnect('module unplugged / cannot '
                                              'cannot be done')
                elif kind == "ctl_event":
                    if payload in ("prompt", "menu4"):
                        if not state["prompt_seen"]:
                            state["prompt_seen"] = True
                            write_log("🟢 MT7620 # prompt — Menu 4 command "
                                      'buttons enabled.')
                    elif payload == "connected":
                        pass
                elif kind == "tftp_progress":
                    pass  # heartbeat-এ progress দেখায়
                elif kind == "ports":
                    state["scan_inflight"] = False
                    state["ports"] = payload
                    _vals = [port_label(p) for p in payload]
                    if list(port_box["values"]) != _vals:
                        port_box["values"] = _vals
                    _cur = device_from_label(port_var.get())
                    if _vals and _cur not in [p["device"]
                                              for p in payload]:
                        port_var.set(port_label(pick_ttl_port(payload)))
                    if not _vals:
                        port_var.set("")
                elif kind == "lan":
                    state["lan_inflight"] = False
                    ctl.lan.update(payload, time.monotonic())
        except queue.Empty:
            pass
        now = time.monotonic()
        ports = state["ports"]
        if now >= state["scan_due"] and not state.get("scan_inflight"):
            state["scan_due"] = now + SessionController.SCAN_INTERVAL
            state["scan_inflight"] = True

            def scan_worker():
                q.put(("ports", list_serial_ports()))
            threading.Thread(target=scan_worker, daemon=True,
                             name="com-scan").start()
        # LAN cable + constant IP: app খোলা থাকলেই প্রতি 2s-এ যাচাই
        # (worker thread-এ, একটাই in-flight; GUI আটকায় না)
        if now >= state["lan_due"] and not state["lan_inflight"]:
            state["lan_due"] = now + 2.0
            state["lan_inflight"] = True
            ctl.lan.ip_keep = ip_var.get()
            allow = ctl.lan.allow_set(now)

            def lan_worker(allow=allow,
                           manual=ctl.lan.manual_adapter):
                q.put(("lan", probe_lan(allow, manual)))
            threading.Thread(target=lan_worker, daemon=True,
                             name="lan-probe").start()
        # reader watchdog: port open but reader thread dead -> restart
        _ser = ctl.ser
        if _ser is not None:
            _t = getattr(_ser, "_reader_thread", None)
            _stop = getattr(_ser, "_reader_stop", None)
            if (_t is None or not _t.is_alive()) and \
                    not (_stop is not None and _stop.is_set()):
                write_log("⚠ Serial reader stopped — restarting it "
                          "(RX watchdog).")
                if _stop is None:
                    _ser._reader_stop = threading.Event()
                _t = threading.Thread(target=reader_thread,
                                      args=(_ser,), daemon=True,
                                      name="serial-reader")
                _ser._reader_thread = _t
                _t.start()
        ctl.tick(now, ports=ports)   # 20ms pump -> 25/sec flood সম্ভব
        tick_auto_fix()
        if now >= state["refresh_due"]:
            state["refresh_due"] = now + 0.1
            refresh_banner()
        root.after(20, pump)

    if not state["admin"]:
        write_log(f"⚠ Not running as Admin — to set PC IP {PC_IP} and UDP 69, right-click → Run as administrator. TTL/Menu catch still works, LAN detect too.")
    if not HAVE_SERIAL:
        write_log("⛔ pyserial not found — the TTL part will not work.")
    write_log(f"{APP_NAME} {APP_VERSION} ready — works with all Mi Router models via safe profiles (only R3 hardware-proven; other models: flash blocked until verified). Select your model above, or power on the router for AUTO-DETECT. ")
    write_log(f"{APP_NAME} {APP_VERSION} ready. From app start, TTL module, LAN cable and constant IP {PC_IP} detection/holding begins. Just press a Menu button — connect, 25/sec digit flood menu catch, Y/N, Input, TFTP all run by themselves. STOP to stop.")
    write_log("🔍 Diagnosis: " + ctl.checklist_text())
    write_log("📋 Log auto-saves to: " + (slog.path or
              "(could not create a log file - use Log Copy)"))
    write_log("🩺 Problem? Press the Problem Report button, then paste "
              "the copied report to Muse.")
    def flood_thread():
        # 25/sec digit flood must not depend on GUI redraw/scan stalls
        while True:
            time.sleep(0.01)
            try:
                if ctl.engine and ctl.engine_ready():
                    with ctl.lock:
                        ctl._process(ctl.engine.tick(time.monotonic()),
                                     time.monotonic())
            except Exception:
                pass
    threading.Thread(target=flood_thread, daemon=True,
                     name="digit-flood").start()
    if state["admin"]:
        threading.Thread(
            target=lambda: setattr(
                ctl.tftp, "firewall_state",
                ensure_firewall_rule(log)),
            daemon=True, name="firewall").start()
    scan_ports(force_log=True)
    pump()
    root.mainloop()


# ---------------------------------------------------------------- self-test
def selftest():
    """Core + watchdog simulation without GUI/router. Exit 0 if all pass."""
    fails = []

    def check(name, cond):
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    def sends(actions):
        return [p for k, p in actions if k == "send"]

    # chip identify / pick
    check("PL2303 identify", "PL2303" in identify_chip(0x067B, 0x2303))
    check("CP2102 identify", "CP2102" in identify_chip(0x10C4, 0xEA60))
    check("CH340 identify", "CH340" in identify_chip(0x1A86, 0x7523))
    check("FTDI identify", "FT232" in identify_chip(0x0403, 0x6001))
    check("desc identify",
          "PL2303" in identify_chip(None, None, "Prolific USB"))
    ports = [{"device": "COM5", "vid": 0x0403, "pid": 0x6001,
              "chip": "FTDI"},
             {"device": "COM3", "vid": 0x067B, "pid": 0x2303,
              "chip": "PL2303 (Prolific)"}]
    check("pick PL2303 first", pick_ttl_port(ports)["device"] == "COM3")

    # file safety
    stock = b"HDR1" + b"\x00" * 100
    trx = b"\x27\x05\x19\x56" + b"\x00" * 8 + \
        struct.pack(">I", 40) + b"\x00" * 88
    check("stock HDR1 blocked menu2", not check_file_for_mode(stock, 2)[0])
    check("stock HDR1 blocked menu1", not check_file_for_mode(stock, 1)[0])
    check("trx allowed menu2", check_file_for_mode(trx, 2, model_id="r3")[0])
    check("no file blocked menu2", not check_file_for_mode(b"", 2)[0])
    check("menu3 no file ok", check_file_for_mode(b"", 3)[0])
    bad = b"\x27\x05\x19\x56" + b"\x00" * 8 + \
        struct.pack(">I", 11642425) + b"\x00" * 148
    check("bad uimage header detected",
          identify_file(bad)[0] == "bad_header")
    check("bad header blocked menu2", not check_file_for_mode(bad, 2)[0])
    check("known stock22641", KNOWN_FILES[
        "c4be28f3f0945f6fc22bda10fab39f6c937f49d7107137d9272a71a4271c51d5"
    ][0] == "stock22641")
    check("ssh plan commands", any(
        c == "mtd write /tmp/kernel1.bin kernel1" for _, c in SSH_PLAN)
        and any(c == "mtd verify /tmp/rootfs0.bin rootfs0"
                for _, c in SSH_PLAN))

    # engine: menu2 garbled full flow, এক chunk-এ অনেক ধাপ
    e = AutoEngine(2, "mi.trx"); e.start()
    check("digit flood", sends(e.tick(100.0)) == [b"2"]
          and e.digit_sent == 1)
    a = e.feed("Please choose the operation:\nYou chosed 2\r\n"
               "Warning (Y/)", now=100.1)
    check("menu seen + garbled choosed2 -> y",
          b"y" in sends(a) and e.state == "confirm" and e.y_sent >= 1)
    a = e.feed("Input device IP (192.168.31.1) == ", now=100.2)
    check("input1 enter", sends(a) and sends(a)[0].endswith(b"\r")
          and e.input_count == 1)
    e.feed("Iput server IP (192.168.31.100) == ", now=100.3)
    check("input2 garbled", e.input_count == 2)
    a = e.feed("Input Linux Kernel filenam == ", now=100.4)
    check("input3 filename", b"mi.trx\r" in sends(a)[0]
          and e.state == "transfer")
    a = e.feed("Verifying kernel1 ... Bad Data CRC\n", now=100.5)
    check("bad crc expected, still transfer",
          any("expected" in p for k, p in a if k == "log")
          and e.state == "transfer")
    a = e.feed("Verifying kernel2 ... OK\nUncompressing Kernel ... OK\n"
               "VFS: Mounted root (squashfs)", now=100.6)
    check("boot success done", e.state == "done")

    # engine: success while catching stops flood
    e = AutoEngine(3); e.start(); e.tick(1.0)
    e.feed("Linux version 3.4.113 booting", now=1.1)
    check("success in catching stops flood",
          e.state == "done" and sends(e.tick(5.0)) == [])

    # engine: wrong menu -> rearm, terminated -> rearm, panic stops
    e = AutoEngine(2, "mi.trx"); e.start()
    e.feed("You choosed 3", now=1.0)
    check("wrong menu rearms", e.state == "catching" and e.cycle == 2)
    e.feed("You choosed 2 (Y/N)", now=1.1)
    e.feed("Input device IP ==", now=1.2)
    e.feed("Input server IP ==", now=1.3)
    e.feed("Input filename ==", now=1.4)
    e.feed("Operation terminated", now=1.5)
    check("terminated rearms", e.state == "catching" and e.cycle == 3)
    e.feed("Kernel panic - not syncing", now=1.6)
    check("panic fails, no reflash", e.state == "failed"
          and sends(e.tick(9.0)) == [])
    e = AutoEngine(2); e.start()
    e.feed("You choosed 9", now=1.0)
    check("menu9 blocked", e.state == "failed")
    e = AutoEngine(4); e.start()
    check("menu4 digit", sends(e.tick(1.0)) == [b"4"])
    a = e.feed("You choosed 4\r\nMT7620 # ", now=1.1)
    check("menu4 prompt", e.state == "prompt")
    # v11 layout: fits 1024x640, terminal row expands, all rows present
    check("v11 layout fits 1024x640 + 1280x720",
          LAYOUT["minsize"][0] <= 1024 and LAYOUT["minsize"][1] <= 640
          and (1024, 640) in LAYOUT["fits"]
          and (1280, 720) in LAYOUT["fits"])
    check("v11 split screen log right, controls left",
          LAYOUT.get("split") is True
          and LAYOUT["split_default"] == 0.5
          and LAYOUT["terminal_row_weight"] == 1)
    _src = open(__file__, encoding="utf-8").read() \
        if "__file__" in globals() else ""
    check("v11 grid weights in GUI code",
          "PanedWindow" in _src and "sash_place" in _src
          and 'sticky="nsew"' in _src) if _src else None
    check("v11 opens maximized/full screen",
          LAYOUT.get("maximized") is True
          and 'state("zoomed")' in _src) if _src else None
    # v11 stall: confirm/inputs with no RX for 10s -> re-arm catching
    e = AutoEngine(1, "kernel0.bin"); e.start()
    e.feed("You choosed 1 (Y/N)", now=200.0)
    check("stall setup confirm", e.state == "confirm")
    e.tick(205.0)
    check("no stall before 10s", e.state == "confirm")
    a = e.tick(211.0)
    check("confirm stall 10s re-arms catching",
          e.state == "catching"
          and any("No router response" in p for k, p in a if k == "log"))
    e.feed("You choosed 1 (Y/N)", now=212.0)
    e.feed("Input device IP == ", now=212.1)
    check("stall setup inputs", e.state == "inputs")
    a = e.tick(223.0)
    check("inputs stall 10s re-arms catching",
          e.state == "catching" and e.input_count == 0)
    # v11 single-answer: 'y' exactly once, no flood into IP field
    # (Android v18 log: "Input device IP =:192.168.31.1yyyy...")
    e = AutoEngine(1, "mi.trx"); e.start()
    e.tick(400.0)
    a = e.feed("You choosed 1\r\nWarning (Y/N) ", now=400.1)
    check("y sent exactly once on catch",
          sends(a) == [b"y"] and e.y_sent == 1 and e.state == "confirm")
    _flood = []
    for _t in range(401, 410):
        _flood += sends(e.tick(float(_t)))
    check("no y flood while waiting in confirm",
          _flood == [] and e.y_sent == 1)
    a = e.feed("Inpu deiceIP (192.168.31.1) =:", now=410.1)
    check("device IP answer once explicit",
          sends(a) == [b"\x08" * 32 + b"192.168.31.1\r"]
          and e.input_count == 1)
    a = e.feed("Input server IP (192.168.31.100) == ", now=410.2)
    check("server IP answer once explicit",
          sends(a) == [b"\x08" * 32 + b"192.168.31.100\r"]
          and e.input_count == 2)
    a = e.feed("Input Linux Kernel filename == ", now=410.3)
    check("filename answer once",
          sends(a) == [b"\x08" * 32 + b"mi.trx\r"]
          and e.state == "transfer")
    check("no sends in transfer tick", sends(e.tick(411.0)) == [])
    # v11 Menu 2 full garbled transcript: choosed line dropped, explicit
    # IPs, filename, progress, Bad CRC -> kernel2 -> login success
    e = AutoEngine(2, "mi.trx"); e.start()
    check("menu2 flood digit 2", sends(e.tick(300.0)) == [b"2"])
    a = e.feed("Wrnig: erase linux (Y/N) ", now=300.1)
    check("menu2 choosed dropped, Y/N catches",
          e.state == "confirm" and b"y" in sends(a))
    a = e.feed("Input device IP (10.0.0.1) == ", now=300.2)
    check("menu2 input1 explicit router IP",
          any(b"192.168.31.1\r" in x for x in sends(a)))
    a = e.feed("Iput server IP (10.0.0.2) == ", now=300.3)
    check("menu2 input2 explicit PC IP",
          any(b"192.168.31.100\r" in x for x in sends(a)))
    a = e.feed("Input Linux Kernel filenam == ", now=300.4)
    check("menu2 filename -> transfer",
          any(b"mi.trx\r" in x for x in sends(a))
          and e.state == "transfer")
    a = e.feed("Bytes transferred = 11642489\nWriting to flash...\n",
               now=300.5)
    check("menu2 progress logged, still transfer",
          any("progress" in x for k, x in a if k == "log")
          and e.state == "transfer")
    e.feed("Verifying kernel1 Bad Dta CRC\n", now=300.6)
    check("menu2 bad crc waits, not failed", e.state == "transfer")
    e.feed("Verifying kenel2 OK\nPlease press Enter to activate "
           "this console\nlogin: ", now=300.7)
    check("menu2 login success done", e.state == "done")
    # Menu 2 filename prompt with earlier inputs garbled away
    e = AutoEngine(2, "mi.trx"); e.start()
    e.feed("You choosed 2 (Y/N)", now=310.0)
    a = e.feed("Input filenam == ", now=310.1)
    check("menu2 filename-only prompt answers",
          any(b"mi.trx\r" in x for x in sends(a))
          and e.state == "transfer")
    # Menu 3: flood, Y/N confirm, Bad CRC wait, kernel2, login
    e = AutoEngine(3); e.start()
    check("menu3 flood digit 3", sends(e.tick(320.0)) == [b"3"])
    e.feed("Please choose\nYou chosed 3\nAre you sure (Y/N) ",
           now=320.1)
    a = e.feed("", now=320.2)
    check("menu3 booting state", e.state == "booting")
    a = e.feed("Bad Data CRC\n", now=320.3)
    check("menu3 bad crc waits kernel2", e.state == "booting")
    e.feed("Booting image at bc600000\nLinux version 3.4.113\n"
           "login: ", now=320.4)
    check("menu3 boot success done", e.state == "done")
    # Menu 1 + 4 re-verify
    e = AutoEngine(1, "kernel0.bin"); e.start()
    e.feed("You choosed 1 (Y/N)", now=330.0)
    e.feed("Input device IP == ", now=330.1)
    e.feed("Input server IP == ", now=330.2)
    a = e.feed("Input filename == ", now=330.3)
    check("menu1 filename transfer",
          any(b"kernel0.bin\r" in x for x in sends(a))
          and e.state == "transfer")
    e = AutoEngine(4); e.start()
    check("menu4 flood digit 4", sends(e.tick(331.0)) == [b"4"])
    e.feed("MT7620 # ", now=331.1)
    check("menu4 prompt catch", e.state == "prompt")
    # RX zero -> diagnosis + port reopen recovery (controller level)
    _src2 = open(__file__, encoding="utf-8").read() \
        if "__file__" in globals() else ""
    check("reader race fix in source",
          "while ctl.ser is " + "ser:" not in _src2
          and "_reader_stop" in _src2
          and "RX watchdog" in _src2) if _src2 else None
    _zero = {"ttl_connected": True, "ttl_seen": True, "rx_bytes": 0,
             "garbled": False, "armed_mode": 2,
             "engine_state": "catching", "cable": True,
             "ip_present": True, "admin": True, "tftp_running": True,
             "file_ok": True, "rx_reopen_count": 1}
    check("diagnosis zero RX wires",
          "No data from router" in diagnosis_text(_zero)
          and "TX" in diagnosis_text(_zero)
          and "recovery #1" in diagnosis_text(_zero))
    check("boot flag commands exact", BOOT_FLAG_COMMANDS == [
        "setenv flag_try_sys1_failed 1", "setenv flag_try_sys2_failed 0",
        "setenv flag_last_success 1", "saveenv", "reset"])

    # ---- watchdog simulation ----
    class FakeSer:
        def __init__(self):
            self.written = []
            self.closed = False
            self.fail_write = False

        def write(self, data):
            if self.fail_write:
                raise OSError("device disconnected")
            self.written.append(data)
            return len(data)

        def close(self):
            self.closed = True

    class FakeTFTP:
        def __init__(self, fail_first=0):
            self.running = False
            self.transferring = False
            self.transfers = 0
            self.rrq_count = 0
            self.sent = 0
            self.data = b""
            self.filename = ""
            self.last_error = ""
            self.fail_first = fail_first
            self.start_calls = 0

        def set_file(self, data, name):
            self.data, self.filename = data, name

        @property
        def progress_pct(self):
            return 0

        def start(self):
            self.start_calls += 1
            if self.start_calls <= self.fail_first:
                self.last_error = "bind fail (test)"
                return False, "⛔ UDP 69 bind failed (test)"
            self.running = True
            return True, ""

    logs = []
    made = []

    def fake_connect(device):
        ser = FakeSer()
        made.append((device, ser))
        return ser

    # arm with NO adapter -> adapter appears -> connect -> flood
    tftp = FakeTFTP(fail_first=1)  # প্রথম TFTP bind fail
    ctl = SessionController(logs.append, fake_connect, tftp)
    ctl.set_file(trx, "mi.trx")
    ctl.model_id="r3"; ctl.arm(2, now=1000.0)
    ctl.tick(1000.0, ports=[])
    check("arm no adapter: armed waiting, no crash",
          ctl.armed and ctl.ser is None)
    ctl.tick(1000.6, ports=ports)  # PL2303 COM3 আসে
    check("adapter appears -> auto-connect PL2303",
          ctl.ser is not None and ctl.device == "COM3")
    ser = ctl.ser
    ctl.tick(1000.7, ports=ports)
    ctl.tick(1000.9, ports=ports)
    check("flood after connect despite TFTP bind fail",
          b"2" in ser.written and ctl.engine.digit_sent >= 1
          and not tftp.running)
    ctl.tick(1004.5, ports=ports)  # TFTP retry সময় পার
    check("TFTP bind retry succeeds, catch never died",
          tftp.running and ctl.armed)
    check("live counters in detail", "RX:" in ctl.detail_text(1004.5)
          and "ARMED Menu 2" in ctl.status_text(1004.5))

    # garbled flow -> terminated -> rearm -> power cycle -> success
    ctl.feed_bytes(b"Please choose the operation\r\nYou chosed 2 (Y/)",
                   now=1005.0)
    check("watchdog choosed2 -> y sent", b"y" in ser.written)
    ctl.feed_bytes(b"Input device IP == ", now=1005.1)
    ctl.feed_bytes(b"Iput server IP == ", now=1005.2)
    ctl.feed_bytes(b"Input filenam == ", now=1005.3)
    check("filename sent via watchdog",
          any(b"mi.trx" in w for w in ser.written))
    rx_before = ctl.rx_bytes
    ctl.feed_bytes(b"Operation terminated\r\n", now=1005.4)
    check("terminated -> rearm, still armed",
          ctl.armed and ctl.engine.state == "catching"
          and ctl.rx_bytes > rx_before)
    ctl.tick(1005.6, ports=ports)
    ctl.feed_bytes(b"You choosed 2 (Y/N)", now=1005.7)
    ctl.feed_bytes(b"Input device IP == Input server IP == "
                   b"Input filename == ", now=1005.8)
    check("second cycle inputs in one chunk",
          ctl.engine.state == "transfer")
    ctl.feed_bytes(b"Bad Data CRC\r\nVerifying kernel2 OK\r\n"
                   b"Uncompressing Kernel OK\r\nMounted root",
                   now=1006.0)
    check("success -> disarm + banner",
          not ctl.armed and ctl.result == "success"
          and "SUCCESS" in ctl.status_text(1006.0))

    # zero RX armed 15s -> port reopen recovery, still armed, file kept
    ctlr = SessionController(logs.append, fake_connect, FakeTFTP())
    ctlr.set_file(trx, "mi.trx")
    ctlr.model_id="r3"; ctlr.arm(2, now=1500.0)
    ctlr.tick(1500.0, ports=ports)
    _ser1 = ctlr.ser
    ctlr.tick(1510.0, ports=ports)
    check("zero RX no reopen before 15s",
          ctlr.ser is _ser1 and ctlr.rx_reopen_count == 0)
    ctlr.tick(1516.0, ports=ports)
    check("zero RX 15s reopens port, still armed",
          ctlr.rx_reopen_count == 1 and ctlr.armed
          and ctlr.armed_mode == 2 and ctlr.file_ok
          and ctlr.ser is not None and ctlr.ser is not _ser1
          and _ser1.closed)
    # RX arriving in small garbled chunks -> counter + menu catch
    for i, ch in enumerate([b"Please cho", b"ose\nYou ch", b"osed 2 (Y/",
                            b"N)\nInput dev", b"ice IP == "]):
        ctlr.feed_bytes(ch, now=1517.0 + i * 0.1)
    check("chunked RX counter + inputs state",
          ctlr.rx_bytes > 0 and ctlr.engine.state == "inputs"
          and ctlr.last_rx_at > 1517.0)
    ctlr.tick(1540.0, ports=ports)
    check("no reopen once RX arrived", ctlr.rx_reopen_count == 1)

    # disconnect / reconnect mid-catch, COM বদলে যায়
    ctl2 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl2.set_file(trx, "mi.trx")
    ctl2.model_id="r3"; ctl2.arm(2, now=2000.0)
    ctl2.tick(2000.0, ports=ports)
    ctl2.tick(2000.2, ports=ports)
    first_ser = ctl2.ser
    ctl2.handle_disconnect("test unplug")
    check("disconnect mid-catch: still armed",
          ctl2.armed and ctl2.ser is None
          and ctl2.engine.state == "catching")
    new_ports = [{"device": "COM7", "vid": 0x067B, "pid": 0x2303,
                  "chip": "PL2303 (Prolific)"}]
    ctl2.tick(2001.0, ports=new_ports)
    check("reconnect on new COM7",
          ctl2.ser is not None and ctl2.device == "COM7"
          and ctl2.ser is not first_ser)
    ctl2.tick(2001.2, ports=new_ports)
    check("flood resumes after reconnect", b"2" in ctl2.ser.written)
    # write fail -> disconnect handled, armed থাকে
    ctl2.ser.fail_write = True
    ctl2.tick(2001.5, ports=new_ports)
    check("write fail -> waiting reconnect, armed",
          ctl2.armed and ctl2.ser is None)

    # arm without file: waiting, file দিলেই শুরু; blocked file-ও waiting
    ctl3 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl3.model_id="r3"; ctl3.arm(2, now=3000.0)
    ctl3.tick(3000.0, ports=ports)
    ctl3.tick(3000.2, ports=ports)
    check("arm no file: connected but no flood yet",
          ctl3.armed and ctl3.ser is not None
          and b"2" not in ctl3.ser.written
          and "waiting for file" in ctl3.status_text(3000.2))
    ctl3.set_file(stock, "miwifi.bin")
    ctl3.tick(3000.4, ports=ports)
    check("stock file: still waiting, no flood",
          b"2" not in ctl3.ser.written and not ctl3.file_ok)
    ctl3.set_file(trx, "mi.trx")
    ctl3.tick(3000.6, ports=ports)
    check("correct file -> flood starts automatically",
          b"2" in ctl3.ser.written and ctl3.tftp.running)

    # connect failure backoff + বাংলা কারণ
    def bad_connect(device):
        raise PermissionError("Access is denied")
    ctl4 = SessionController(logs.append, bad_connect, FakeTFTP())
    ctl4.arm(4, now=4000.0)
    ctl4.tick(4000.0, ports=ports)
    n_logs = len(logs)
    ctl4.tick(4000.6, ports=ports)
    ctl4.tick(4001.2, ports=ports)
    check("connect fail backoff, no spam, armed",
          ctl4.armed and ctl4.ser is None and len(logs) == n_logs
          and any("another app" in m for m in logs))

    # manual COM respected
    ctl5 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl5.auto = False
    ctl5.manual_device = "COM5"
    ctl5.arm(3, now=5000.0)
    ctl5.tick(5000.0, ports=ports)
    check("manual COM5 respected (not PL2303 COM3)",
          ctl5.device == "COM5")

    # thread-safety audit: reader thread Tk/GUI ছোঁয় না
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    reader = src.split("def reader_thread")[1].split("def on_auto_toggle")[0] \
        if "def reader_thread" in src else ""
    # reader function-এর body শুধু (পরের def পর্যন্ত)
    reader_body = reader.split("\n    # ----")[0]
    check("reader thread: no Tk/widget calls",
          all(tok not in reader_body for tok in
              ("tk.", ".config(", "messagebox", "write_log", "ctl.feed",
               "refresh_banner", "root.")))
    check("single pump loop (one root.after pump)",
          sum(1 for ln in src.splitlines()
              if "root.after(20, " + "pump)" in ln) == 1)

    # ---- v8: TTL display chip-first (কখনো শুধু COM3 নয়) ----
    for vid, pid, name in [(0x067B, 0x2303, "PL2303"),
                           (0x10C4, 0xEA60, "CP2102"),
                           (0x1A86, 0x7523, "CH340"),
                           (0x0403, 0x6001, "FT232")]:
        p = {"device": "COM9", "vid": vid, "pid": pid,
             "description": "", "chip": identify_chip(vid, pid)}
        d = ttl_display(p, True)
        check(f"ttl display {name} chip-first",
              name in d and d.index(name) < d.index("COM9")
              and "connected" in d and port_label(p).startswith(
                  identify_chip(vid, pid)[:4]))
    unk = {"device": "COM4", "vid": 0x1234, "pid": 0x5678,
           "description": "USB Serial Device",
           "chip": identify_chip(0x1234, 0x5678, "USB Serial Device")}
    check("ttl display unknown shows desc+VID:PID",
          "1234:5678" in ttl_display(unk, True)
          and "USB Serial Device" in ttl_display(unk, True))
    check("selector label parse chip-first",
          device_from_label(port_label(ports[1])) == "COM3"
          and port_label(ports[1]).index("PL2303")
          < port_label(ports[1]).index("COM3"))
    check("ttl display none", "not found" in ttl_display(None, False))

    # ---- v8: LAN cable + CONSTANT IP watchdog (app খুললেই, arm ছাড়া) ----
    lan_logs = []
    lan = LanWatchdog(lan_logs.append)
    lan.admin = True
    check("IP constant value", lan.ip == "192.168.31.100" == PC_IP)
    check("IP ensure from app start (not armed)",
          lan.allow_set(0.0) is True)
    lan.update({"cable": False, "adapter": "Ethernet",
                "ip_present": False, "did_set": False,
                "set_error": "", "error": ""}, now=1.0)
    check("cable absent detected", lan.cable is False
          and "❌" in lan.lan_text() and lan.allow_set(1.0) is False)
    lan.update({"cable": True, "adapter": "Ethernet",
                "ip_present": False, "did_set": True,
                "set_error": "", "error": ""}, now=3.0)
    # probe IP বসিয়েছে কিন্তু পরের observation-এ IP আছে
    lan.update({"cable": True, "adapter": "Ethernet",
                "ip_present": True, "did_set": False,
                "set_error": "", "error": ""}, now=5.0)
    check("cable plugged -> IP set -> fixed",
          lan.cable is True and lan.ip_present is True
          and "✔ verified" in lan.ip_text()
          and any("LAN cable detect" in m or "link Up" in m for m in lan_logs))
    lan.update({"cable": True, "adapter": "Ethernet",
                "ip_present": False, "did_set": False,
                "set_error": "", "error": ""}, now=7.0)
    check("IP removed -> re-add allowed immediately",
          lan.allow_set(7.0) is True
          and any("removed" in m for m in lan_logs))
    lan.update({"cable": True, "adapter": "Ethernet",
                "ip_present": True, "did_set": True,
                "set_error": "", "error": ""}, now=9.0)
    check("IP re-added, still constant", lan.ip_present is True
          and lan.ip == "192.168.31.100")
    check("ready text all ok",
          "ready to send" in lan.ready_text(True, 2))
    check("ready text missing tftp",
          "TFTP" in lan.ready_text(False, 2)
          and "ready" not in lan.ready_text(False, 2).split("—")[0])
    lan2 = LanWatchdog(lambda m: None)
    lan2.admin = False
    lan2.update({"cable": True, "adapter": "Ethernet",
                 "ip_present": False, "did_set": False,
                 "set_error": "", "error": ""}, now=1.0)
    check("no admin: no set, live warning",
          lan2.allow_set(1.0) is False and "Admin" in lan2.ip_text())
    lan3 = LanWatchdog(lambda m: None)
    lan3.admin = True
    lan3.update({"cable": True, "adapter": "Ethernet",
                 "ip_present": False, "did_set": True,
                 "set_error": "denied", "error": ""}, now=10.0)
    check("set fail backoff", lan3.allow_set(11.0) is False
          and lan3.allow_set(16.0) is True)
    # v10 adapter enumeration parsing
    import json as _json
    sample = _json.dumps([
        {"Name": "Wi-Fi", "Description": "Intel Wireless-AC",
         "Status": "Up", "LinkSpeed": "866 Mbps", "MediaType": "802.11",
         "ifIndex": 9, "IPs": ["192.168.1.5"]},
        {"Name": "Local Area Connection 2",
         "Description": "Realtek USB GbE Family Controller",
         "Status": "Disconnected", "LinkSpeed": "0 bps",
         "MediaType": "", "ifIndex": 12, "IPs": []},
        {"Name": "Ethernet", "Description": "Realtek PCIe GbE",
         "Status": "Up", "LinkSpeed": "100 Mbps", "MediaType": "802.3",
         "ifIndex": 7, "IPs": ["192.168.31.100"]}])
    ads = parse_adapters_json(sample)
    check("v10 parse adapters json", len(ads) == 3
          and ads[0]["kind"] == "wifi" and ads[2]["kind"] == "wired")
    check("v10 pick wired Up not wifi",
          pick_adapter(ads)["name"] == "Ethernet")
    check("v10 manual adapter override",
          pick_adapter(ads, "Local Area Connection 2")["ifindex"] == 12)
    ads2 = parse_adapters_json(_json.dumps(
        {"Name": "".join(map(chr,[0x987,0x9a5,0x9be,0x9b0,0x9a8,0x9c7,0x99f])), "Description": "USB 3.0 to Ethernet",
         "Status": "Up", "LinkSpeed": "100 Mbps", "MediaType": "",
         "ifIndex": 3, "IPs": "192.168.31.100"}))
    check("v10 localized name + single object",
          len(ads2) == 1 and ads2[0]["kind"] == "wired"
          and ads2[0]["ips"] == ["192.168.31.100"])
    check("v10 netsh parse", len(parse_netsh_interfaces(
        "Enabled Connected Dedicated Ethernet\n"
        "Enabled Disconnected Dedicated Wi-Fi\n")) == 2)
    check("v10 ipconfig parse",
          parse_ipconfig("Ethernet adapter Ethernet:\n"
                         "   IPv4 Address. . . : 192.168.31.100\n")
          .get("Ethernet") == ["192.168.31.100"])
    attempts = [m for m, _a in _set_ip_attempts(
        {"name": "Ethernet 2", "ifindex": 7})]
    check("v10 ip set attempts 3 methods", len(attempts) == 3)

    # ---- v8: flood 20-25/sec + stop-on-detect ----
    check("digit interval 40ms", AutoEngine.DIGIT_INTERVAL == 0.04)
    ctl6 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl6.set_file(trx, "mi.trx")
    ctl6.arm(1, now=6000.0)
    ctl6.tick(6000.0, ports=ports)
    t = 6000.0
    while t < 6001.0:      # 20ms pump simulation
        t += 0.02
        ctl6.tick(t, ports=ports)
    check("flood rate 20-25/sec",
          20 <= ctl6.engine.digit_sent <= 26
          and 18 <= ctl6.flood_rate(6001.0) <= 26)
    sent_before = ctl6.engine.digit_sent
    ctl6.feed_bytes(b"You choosed 1 (Y/N)", now=6001.1)
    t = 6001.1
    while t < 6002.1:
        t += 0.02
        ctl6.tick(t, ports=ports)
    check("flood stops immediately on detect",
          ctl6.engine.digit_sent == sent_before
          and ctl6.engine.state == "confirm")
    # জমা digit input field নষ্ট করে না (backspace clear simulation)
    ctl6.feed_bytes(b"Input device IP == ", now=6002.2)
    ctl6.feed_bytes(b"Input server IP == ", now=6002.3)
    ctl6.feed_bytes(b"Input filename == ", now=6002.4)
    last = [w for w in ctl6.ser.written if b"mi.trx" in w][-1]
    field = "1" * 20       # flood-এর জমা digit field-এ আছে ধরে নিলাম
    for b in last.decode(errors="ignore"):
        if b == "\x08":
            field = field[:-1]
        elif b != "\r":
            field += b
    check("queued digits cleared before filename", field == "mi.trx")
    # 30/sec flood-এও জমা digit পরিষ্কার হয় (32 backspace > 30)
    field30 = "2" * 30
    for b in (b"\x08" * 32 + b"mi.trx\r").decode():
        if b == "\x08":
            field30 = field30[:-1]
        elif b != "\r":
            field30 += b
    check("30/sec queued digits cleared", field30 == "mi.trx")
    check("flood target within 20-30/sec all modes",
          20 <= 1.0 / AutoEngine.DIGIT_INTERVAL <= 30
          and all(AutoEngine(m).mode == m for m in (1, 2, 3, 4)))

    # ---- v8: checklist transitions ----
    ctl7 = SessionController(logs.append, fake_connect, FakeTFTP())
    c0 = ctl7.checklist_text(7000.0)
    check("checklist initial missing",
          "❌ No TTL" in c0 and "⏳ IP 192.168.31.100" in c0
          and "❌ File" in c0)
    ctl7.set_file(trx, "mi.trx")
    ctl7.model_id="r3"; ctl7.arm(2, now=7000.0)
    ctl7.tick(7000.0, ports=ports)
    ctl7.feed_bytes(b"U-Boot 1.1.3\r\nPlease choose\r\n", now=7000.5)
    ctl7.lan.admin = True
    ctl7.lan.update({"cable": True, "adapter": "Ethernet",
                     "ip_present": True, "did_set": False,
                     "set_error": "", "error": ""}, now=7000.6)
    ctl7.tick(7000.7, ports=ports)
    c1 = ctl7.checklist_text(7000.7)
    check("checklist all green",
          "✔ TTL PL2303" in c1 and "✔ COM3" in c1
          and "✔ RX" in c1 and "✔ LAN cable" in c1
          and "✔ IP 192.168.31.100" in c1 and "✔ TFTP" in c1
          and "✔ File mi.trx" in c1)
    check("ttl_text chip-first connected",
          ctl7.ttl_text().index("PL2303") < ctl7.ttl_text().index("COM3")
          and "connected" in ctl7.ttl_text())
    check("driver vs busy distinction",
          "driver" in connect_error_reason(
              FileNotFoundError("device not found"), "COM3")
          and "busy" in connect_error_reason(
              PermissionError("Access is denied"), "COM3"))

    # ---- v9: log system / report / diagnosis / commands ----
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        sl = SessionLog(dirs=[td])
        sl.write("first line\nsecond line", ts="01:02:03")
        check("session log auto-save file",
              sl.path.endswith(".txt")
              and "first line" in open(sl.path, encoding="utf-8").read()
              and "[01:02:03] second line" in sl.text())
        sl2 = SessionLog(dirs=[os.path.join(td, "nope", "x")])
        check("session log creates nested dir", bool(sl2.path))
    sl3 = SessionLog(dirs=["/proc/definitely-not-writable-xyz"])
    sl3.write("memory only")
    check("session log unwritable fallback",
          sl3.path == "" and "memory only" in sl3.text())
    rep = build_problem_report(
        {"datetime": "2026-12-14 14:30:00", "windows": "Windows 11",
         "admin": "yes", "diagnosis": "Problem: LAN cable",
         "ttl": "PL2303 COM3", "lan": "connected", "ip": "fixed",
         "tftp": "running", "file": "mi.trx (123 bytes)",
         "engine": "ARMED Menu 2", "stats": "TX 1 RX 2",
         "last_error": "none", "checklist": "all green"},
        "[14:30:00] hello log")
    check("problem report content",
          "Problem Report (v12 universal)" in rep and "Windows 11" in rep
          and "PL2303 COM3" in rep and "hello log" in rep
          and "Problem in plain English" in rep)
    base = {"result": "", "ttl_connected": True, "ttl_seen": True,
            "rx_bytes": 100, "garbled": False, "armed_mode": 2,
            "engine_state": "catching", "prompt_seen": False,
            "cable": True, "ip_present": True, "admin": True,
            "tftp_running": True, "file_ok": True, "last_error": ""}
    check("diagnosis catching ok",
          "menu not caught yet" in diagnosis_text(base))
    check("diagnosis no ttl",
          "TTL module not found" in diagnosis_text(
              dict(base, ttl_connected=False, ttl_seen=False)))
    check("diagnosis ttl not connecting",
          "not connecting" in diagnosis_text(
              dict(base, ttl_connected=False, ttl_seen=True)))
    check("diagnosis garbled",
          "garbled" in diagnosis_text(dict(base, garbled=True)))
    check("diagnosis no file",
          "no valid file" in diagnosis_text(dict(base, file_ok=False)))
    check("diagnosis lan cable",
          "LAN cable not connected" in diagnosis_text(
              dict(base, cable=False)))
    check("diagnosis admin ip",
          "Run as administrator" in diagnosis_text(
              dict(base, ip_present=False, admin=False)))
    check("diagnosis tftp",
          "TFTP server did not start" in diagnosis_text(
              dict(base, tftp_running=False)))
    check("diagnosis success",
          "Success" in diagnosis_text(dict(base, result="success")))
    check("diagnosis all ok not armed",
          "Everything is OK" in diagnosis_text(
              dict(base, armed_mode=None, engine_state="")))
    check("dangerous detection",
          bool(dangerous_reason("nand erase 0x0"))
          and bool(dangerous_reason("mtd write /tmp/x kernel1"))
          and bool(dangerous_reason("erase linux"))
          and not dangerous_reason("printenv")
          and not dangerous_reason("cat /proc/mtd"))
    check("quick commands exact + safe",
          ("printenv", False) in [(c, cf) for _l, c, cf in UBOOT_QUICK]
          and any(c == "cat /proc/mtd" for _l, c, _f in LINUX_QUICK)
          and any(c == "dmesg | tail -20" for _l, c, _f in LINUX_QUICK)
          and all(not dangerous_reason(c)
                  for _l, c, _f in UBOOT_QUICK + LINUX_QUICK)
          and all(c != "9" for _l, c, _f in UBOOT_QUICK + LINUX_QUICK))
    hist = CommandHistory()
    hist.add("printenv"); hist.add("version")
    check("command history up/down",
          hist.up() == "version" and hist.up() == "printenv"
          and hist.down() == "version" and hist.down() == "")
    check("manual decision interlock",
          not manual_send_decision(False, False, "")[0]
          and not manual_send_decision(True, True, "catching")[0]
          and not manual_send_decision(True, True, "transfer")[0]
          and manual_send_decision(True, True, "prompt")[0]
          and manual_send_decision(True, False, "")[0])
    ctl8 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl8.tick(8000.0, ports=ports)  # auto-connect (not armed)
    ok_m, _ = ctl8.send_manual("printenv")
    check("manual send exact bytes",
          ok_m and ctl8.ser.written[-1] == b"printenv\r")
    ok_m, msg_m = ctl8.send_manual("nand erase 0x0")
    check("manual dangerous blocked unconfirmed",
          not ok_m and "Dangerous" in msg_m)
    ok_m, _ = ctl8.send_manual("nand erase 0x0", confirmed=True)
    check("manual dangerous confirmed sends", ok_m)
    ok_m, _ = ctl8.send_manual("9", confirmed=True)
    check("manual menu9 always blocked", not ok_m)
    ctl8.set_file(trx, "mi.trx")
    ctl8.model_id="r3"; ctl8.arm(2, now=8001.0)
    ok_m, msg_m = ctl8.send_manual("printenv")
    check("manual blocked while flood armed",
          not ok_m and "STOP" in msg_m)
    ok_k, _ = ctl8.send_raw_key("Ctrl+C")
    check("raw key blocked while flood armed", not ok_k)
    ctl8.disarm("STOP")
    ok_k, _ = ctl8.send_raw_key("Ctrl+C")
    check("raw key exact byte", ok_k
          and ctl8.ser.written[-1] == b"\x03")
    check("stats line", "TX" in ctl8.stats_text(8002.0)
          and "attempt #" in ctl8.stats_text(8002.0))
    check("controller diagnosis english",
          ctl8.diagnosis().startswith(("🟢", "🟡", "❌", "⏳")))

    # ---- v9: any-file analysis + routing ----
    hdr1 = b"HDR1" + b"\x00" * 1000
    a = analyze_file(hdr1, "miwifi_r3_all_2.26.41.bin")
    check("hdr1 -> usb recovery route",
          a["route"] == "usb_recovery"
          and not check_file_for_mode(hdr1, 2)[0]
          and not check_file_for_mode(hdr1, 1)[0]
          and check_file_for_mode(hdr1, 2, confirmed=True, model_id="r3")[0])
    a = analyze_file(trx, "anything.trx")
    check("any uimage -> tftp route",
          a["route"] == "tftp" and check_file_for_mode(trx, 2, model_id="r3")[0])
    sq = b"hsqs" + b"\x00" * 1000
    a = analyze_file(sq, "rootfs.bin")
    check("squashfs -> ssh plan route",
          a["route"] == "ssh_plan"
          and not check_file_for_mode(sq, 2, name="rootfs.bin")[0]
          and check_file_for_mode(sq, 2, confirmed=True,
                                  name="rootfs.bin", model_id="r3")[0])
    a = analyze_file(bad, "kernel1.bin")
    check("bad header -> confirm route",
          a["route"] == "confirm_tftp"
          and not check_file_for_mode(bad, 2)[0]
          and check_file_for_mode(bad, 2, confirmed=True, model_id="r3")[0])
    dump_full = b"\x00" * 134217728
    a = analyze_file(dump_full, "full_dump.bin")
    check("full nand dump detected",
          a["kind"] == "dump" and a["confirm_word"] == "DUMP"
          and "FULL NAND" in a["label"]
          and not check_file_for_mode(dump_full, 2,
                                      name="full_dump.bin")[0]
          and not check_file_for_mode(dump_full, 2, confirmed=True,
                                  name="full_dump.bin",
                                  model_id="r3")[0])  # oversize hard block
    del dump_full
    boot_dump = b"\x00" * 262144
    a = analyze_file(boot_dump, "Bootloader.bin")
    check("bootloader dump typed confirm",
          a["kind"] == "dump" and a["confirm_word"] == "BOOTLOADER"
          and a["partition"] == "Bootloader")
    unk = b"\xde\xad\xbe\xef" + b"\x11" * 500
    a = analyze_file(unk, "mystery.xyz")
    check("unknown -> generic confirm + magic",
          a["kind"] == "unknown" and a["route"] == "confirm_tftp"
          and "de ad be ef" in a["desc"]
          and check_file_for_mode(unk, 1, confirmed=True,
                                  name="mystery.xyz")[0])
    check("typed confirm", typed_confirm_ok("SEND", " send ")
          and not typed_confirm_ok("SEND", "yes")
          and not typed_confirm_ok("DUMP", None))
    check("generic tftp filename mapping",
          tftp_serve_name("whatever.bin", "mystery.xyz")
          == "mystery.xyz"
          and tftp_serve_name("", "mi.trx") == "mi.trx")
    check("sanitize send name",
          sanitize_send_name("my file (1).bin") == "my_file__1_.bin")
    with tempfile.TemporaryDirectory() as td:
        out = prepare_miwifi_bin(hdr1, td)
        check("prepare miwifi.bin",
              out.endswith("miwifi.bin")
              and open(out, "rb").read() == hdr1)
    ctl9 = SessionController(logs.append, fake_connect, FakeTFTP())
    ctl9.model_id="r3"; ctl9.arm(2, now=9000.0)
    ctl9.set_file(hdr1, "stock.bin")
    check("controller hdr1 not ok unconfirmed", not ctl9.file_ok)
    ctl9.set_file(hdr1, "stock.bin", confirmed=True)
    check("controller hdr1 ok after typed confirm", ctl9.file_ok)
    ctl9.set_file(unk, "mystery.xyz", confirmed=True)
    check("controller unknown ok after confirm", ctl9.file_ok
          and ctl9.file_analysis["kind"] == "unknown")

    # ---- v9: English UI audit (no Bengali in string constants) ----
    import ast as _ast
    _src = open(os.path.abspath(__file__), encoding="utf-8").read()
    _bn = [n.value for n in _ast.walk(_ast.parse(_src))
           if isinstance(n, _ast.Constant)
           and isinstance(n.value, str)
           and any(chr(0x980) <= ch <= chr(0x9FF) for ch in n.value)]
    check("english UI: no Bengali string constants", _bn == [])

    # TFTP loopback (sandbox-এ UDP blocked হলে SKIP)
    payload = os.urandom(5000)
    srv = TFTPServer(port=10699)
    srv.set_file(payload, "mi.trx")
    ok, _msg = srv.start()
    check("tftp start", ok)
    if ok:
        c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        c.settimeout(3)
        try:
            c.sendto(b"\x00\x01whatever.bin\x00octet\x00",
                     ("127.0.0.1", 10699))
            got = b""
            while True:
                pkt, addr = c.recvfrom(2048)
                op, block = struct.unpack(">HH", pkt[:4])
                assert op == 3
                got += pkt[4:]
                c.sendto(struct.pack(">HH", 4, block), addr)
                if len(pkt[4:]) < 512:
                    break
            check("tftp loopback data + any-name", got == payload
                  and srv.transfers == 1 and srv.rrq_count == 1)
        except (PermissionError, socket.timeout, OSError):
            print("SKIP tftp loopback (sandbox UDP blocked)")
        c.close()
        srv.stop()


    # ---- v10: TFTP options / self-test / any-name (loopback) ----
    rrq = struct.pack(">H", 1) + b"whatever.bin\x00octet\x00" \
        b"blksize\x001024\x00tsize\x000\x00"
    parsed = parse_rrq(rrq)
    check("v10 rrq parse options", parsed[0] == "whatever.bin"
          and parsed[2].get("blksize") == "1024")
    blk, oack = negotiate_options(parsed[2], 5000)
    check("v10 oack negotiate", blk == 1024
          and oack == {"blksize": "1024", "tsize": "5000"})
    check("v10 no options = 512", negotiate_options({}, 10) == (512, {}))
    srv = TFTPServer(port=19669)
    srv.set_file(b"X" * 3000, "mi.trx")
    ok_start, _msg = srv.start()
    _udp_ok = True
    try:
        _probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        _probe.sendto(b"x", ("127.0.0.1", 19669))
        _probe.close()
    except OSError:
        _udp_ok = False
        print("SKIP v10 tftp loopback (sandbox UDP blocked)")
    try:
        if not _udp_ok:
            raise RuntimeError("skip")
        ok_st, msg_st = srv.selftest(timeout=3.0)
        check("v10 tftp selftest PASS", ok_start and ok_st
              and "PASS" in msg_st)
        # any filename + blksize transfer via raw client
        cs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        cs.settimeout(3.0)
        cs.sendto(rrq, ("127.0.0.1", 19669))
        got = b""
        while True:
            pkt, src = cs.recvfrom(4096)
            op = struct.unpack(">H", pkt[:2])[0]
            if op == 6:
                cs.sendto(struct.pack(">HH", 4, 0), src)
            elif op == 3:
                blkno = struct.unpack(">H", pkt[2:4])[0]
                got += pkt[4:]
                cs.sendto(struct.pack(">HH", 4, blkno), src)
                if len(pkt) < 4 + 1024:
                    break
        cs.close()
        check("v10 tftp any-name blksize transfer",
              got == b"X" * 3000 and srv.rrq_count >= 2
              and srv.last_asked == "whatever.bin")
    except RuntimeError:
        pass
    finally:
        srv.stop()
    check("v10 diagnosis no-RRQ vs stalled",
          "no RRQ" in diagnosis_text(
              {"ttl_connected": True, "armed_mode": 2, "file_ok": True,
               "cable": True, "ip_present": True, "admin": True,
               "tftp_running": True, "engine_state": "transfer",
               "tftp_rrq": 0})
          and "stalled at 42%" in diagnosis_text(
              {"ttl_connected": True, "armed_mode": 2, "file_ok": True,
               "cable": True, "ip_present": True, "admin": True,
               "tftp_running": True, "engine_state": "transfer",
               "tftp_rrq": 1, "tftp_stalled": 42}))
    check("v10 terminal raw render",
          format_terminal_rx("MT7620 # partial", None)
          == "MT7620 # partial"
          and format_terminal_rx("a\r\nb", "10:00:00")
          == "[10:00:00] a\n[10:00:00] b")
    # garbled menu detect flow (PL2303 dropped chars)
    eng = AutoEngine(2, "mi.trx")
    eng.start()
    acts = eng.feed("Please choos the operatio\r\nYou chosed 2\r\n")
    check("v10 garbled choosed detect + y",
          eng.state == "confirm"
          and any(p == b"y" for k, p in acts if k == "send"))
    eng.feed("Iput device IP == ")
    eng.feed("Iput server IP == ")
    acts = eng.feed("Input filenam == ")
    check("v10 garbled inputs -> filename",
          eng.state == "transfer"
          and any(b"mi.trx" in p for k, p in acts if k == "send"))
    # ---- v10: dump detection + extract ----
    a_full = analyze_file(b"\x00" * 134217728, "backup.bin")
    check("v10 full NAND dump route",
          a_full["kind"] == "dump" and "Extract" in a_full["desc"])
    a_bl = analyze_file(b"\x00" * 262144, "Bootloader.bin")
    check("v10 bootloader dump confirm word",
          a_bl["partition"] == "Bootloader"
          and a_bl["confirm_word"] == "BOOTLOADER")
    a_fac = analyze_file(b"\xff" * 65536, "Factory.bin")
    check("v10 factory dump by name", a_fac["partition"] == "Factory")
    a_k0 = analyze_file(b"\x00" * 1000, "kernel0.bin")
    check("v10 kernel0 by name", a_k0["partition"] == "kernel0")
    check("v10 one-line file summary",
          "USB recovery" in file_one_line("x.bin", a_bl | {
              "route": "usb_recovery"}))
    import tempfile as _tf
    dump = bytearray(0xA00000)
    dump[0:4] = b"BOOT"
    img = bytearray(64 + 100)
    img[0:4] = b"\x27\x05\x19\x56"
    img[12:16] = struct.pack(">I", 100)
    dump[0x200000:0x200000 + len(img)] = img
    with _tf.TemporaryDirectory() as td:
        manifest, rows = extract_dump_partitions(bytes(dump), td)
        names = [r["name"] for r in rows]
        check("v10 dump extract partitions+image",
              "Bootloader.bin" in names and "Factory.bin" in names
              and any(n.startswith("image_uImage") for n in names)
              and os.path.exists(manifest)
              and all(len(r["sha"]) == 64 for r in rows))
    check("v10 checklist IP first",
          "IP 192.168.31.100" in ctl7.checklist_text(7000.0)
          and ctl7.checklist_text(7000.0).startswith("✔ Model "))

    # ---- v12 universal ----
    check("v12 profiles load (>=18 models)",
          len(MODEL_PROFILES) >= 18 and "r3" in MODEL_PROFILES
          and "ax9000" in MODEL_PROFILES and "generic" in MODEL_PROFILES)
    _hdr = b"HDR1" + b"\x00" * 100 + b" R3G 2.28.44 " + b"\x00" * 100
    _ph = parse_hdr1(_hdr)
    check("v12 HDR1 hardware+version parse",
          _ph["hardware"] == "R3G" and _ph["version"] == "2.28.44")
    _a_r3g = analyze_file(_hdr, "miwifi_r3g.bin")
    _ok, _act, _msg = universal_route_decision(_a_r3g, 1, "r3",
                                               confirmed=True)
    check("v12 wrong-model HDR1 hard block (even confirmed)",
          not _ok and _act == "wrong_model")
    _big = analyze_file(b"\x27\x05\x19\x56" + b"\x00" * 8 +
                        struct.pack(">I", 11642425) + b"\x00" * 48 +
                        b"X" * (11642489 - 64), "mi.trx")
    _ok, _act, _msg = universal_route_decision(_big, 2, "r3",
                                               confirmed=True)
    check("v12 oversize mi.trx Menu2 hard block on R3",
          not _ok and _act == "oversize")
    _ok, _act, _msg = universal_route_decision(_big, 1, "r3",
                                               confirmed=True)
    check("v12 RAM load still allowed (confirmed)", _ok)
    _ok, _act, _msg = universal_route_decision(_big, 2, "generic",
                                               confirmed=True)
    check("v12 generic mode blocks flash", not _ok and
          _act == "generic_block")
    _ok, _act, _msg = universal_route_decision(_big, 2, "r4c",
                                               confirmed=True)
    check("v12 unverified partition blocks flash", not _ok and
          _act == "unverified_partition")
    check("v12 auto-detect R3 log",
          detect_model_from_log("Board: Ralink APSoC MT7620 #")[0]
          == "r3")
    check("v12 auto-detect AX3600 log",
          detect_model_from_log("IPQ8071A AX3600 U-Boot 2016.01")[0]
          == "ax3600")
    check("v12 auto-detect MT7621 class",
          detect_model_from_log("MT7621A DRAM 256MB")[0] == "r3g")
    check("v12 menu labels R3 enabled / AX disabled",
          menu_labels("r3")[2][1] and not menu_labels("ax3600")[2][1]
          and "RAM" in menu_labels("r3")[1][0])
    check("v12 filename model hint",
          model_hint_from_name("openwrt-r3g-sysupgrade.bin") == "r3g"
          and model_hint_from_name("miwifi_r4ac.bin") == "r4a_100m")
    check("v12 TRX/UBI/FIT/sysupgrade analyze",
          analyze_file(b"HDR0" + b"\x00" * 100, "a.trx")["kind"] == "trx"
          and analyze_file(b"UBI#" + b"\x00" * 100, "a.ubi")["kind"]
          == "ubi"
          and analyze_file(b"\xd0\x0d\xfe\xed" + b"\x00" * 100,
                           "a.itb")["kind"] == "fit"
          and analyze_file(b"\x00" * 100,
                           "x-sysupgrade.bin")["kind"] == "sysupgrade")
    _ctl12 = SessionController(lambda m: None, lambda d: None,
                               TFTPServer())
    _ctl12.set_model("ax3600")
    check("v12 controller arm blocked on no-menu model",
          _ctl12.arm(2) is False and not _ctl12.armed)
    _ctl12.feed_bytes(b"U-Boot MT7620 # ")
    check("v12 controller log detect + mismatch text",
          _ctl12.detected_model == "r3"
          and "MISMATCH" in _ctl12.model_text())
    print("SELFTEST", "ALL PASS" if not fails else f"FAILURES: {fails}")
    return 0 if not fails else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    run_gui()

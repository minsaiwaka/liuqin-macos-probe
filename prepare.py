"""Offline input checks for the liuqin early boot test. No device connection."""
import hashlib
import re
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

BASE = Path.cwd()
DEV = BASE / "device"
UEFI = BASE / "uefi-liuqin"
PROFILE = "macos-27.3-26C5035r"
DEFCONFIG = "liuqin_prelink_probe_defconfig"
HASH = {
    "uefi.img": "4d9cded821eeea4df6db579bdb44a92cff88c2a0a04d3d40f1bbb2e79148493b",
    "vendor_boot.img": "752b75972f50a71b58ea0da2f227525f4eb16982fba1ea60449c5f63a8bc1b40",
    "liuqin-cape.dtb": "ce90f88b645ffdcc844ede7b0c57162c082079c4ee162f6b6e262389066b2d31",
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def replace_once(data, old, new):
    require(data.count(old) == 1, f"unexpected input for {old!r}")
    return data.replace(old, new)


def save(path, data):
    path.write_text(data, encoding="ascii", newline="\n")


def remove_storage_hooks():
    # The standalone arm64e link still requires weak imports. This kernel has
    # neither the storage provider nor its log writer. Omit their callers.
    folder = DEV / "patches/xnu-12377"
    series = folder / "series"
    save(series, replace_once(series.read_text(), "source-storage-runtime.patch\n", ""))
    for name, start, stop, expected in (
        ("zzzz-sheng-ipados27-bringup.patch", "diff --git a/bsd/kern/bsd_init.c ",
         "diff --git a/bsd/kern/kern_exec.c ", ("boot_log_rounds", "boot_log_checkpoint")),
        ("liuqin-macos27-hooks.patch", "@@ -777,6 +777,13 @@ bsd_init(void)",
         "@@ -1287,8 +1303,28 @@", ("boot_log_wdt_status", "native_source_storage_start")),
    ):
        p = folder / name
        text = p.read_text(encoding="utf-8")
        require(text.count(start) == text.count(stop) == 1, f"unexpected patch: {name}")
        a, b = text.index(start), text.index(stop)
        require(a < b and all(symbol in text[a:b] for symbol in expected), f"unexpected hooks: {name}")
        text = text[:a] + text[b:]
        require("boot_log_" not in text and "native_source_storage_start" not in text, name)
        p.write_text(text, encoding="utf-8", newline="\n")
    print("OK: omitted optional storage and UFS logging calls from bsd_init")


def configure():
    # Patch only the fresh, disposable checkout of the pinned device project.
    tool = DEV / "scripts/prepare-prelink-probe-board.py"
    board = DEV / "board.toml"
    txt = board.read_text(encoding="ascii")
    require(tomllib.loads(txt)["board"]["name"] == "liuqin", "wrong device")
    require(txt.count("liuqin_macos_defconfig") == 2, "unrecognized defconfig mapping")
    txt, n = re.subn(r"(?ms)^\[userdata\]\s*.*?(?=^\[kernel\])", "", txt)
    require(n == 1, "unexpected partition layout")
    # Remove desktop-only metadata, including the persisted Data handoff.
    txt = re.sub(r"(?m)^(root_policies|text_fixups|packed_data_ramdisk|persistent_data|data_seed_tool|data_gib)\s*=.*\n", "", txt)
    save(board, txt)
    require((BASE / "UniXNU/scripts/unixnu").is_dir(), "core checkout missing")
    for args in (["--self-test"], [str(board)]):
        subprocess.run([sys.executable, "-I", "-B", str(tool), *args], check=True)
    result = tomllib.loads(board.read_text(encoding="ascii"))
    payload = result["payload"]
    require(result["board"]["os_profile"] == PROFILE, "wrong target")
    require(result["package"]["defconfig"][PROFILE] == result["kernel"]["defconfig"] == DEFCONFIG, "wrong build mode")
    require(result["bootimg"]["image"]["header_version"] == 4, "unexpected boot header")
    for spec in [payload, result["os_overrides"][PROFILE]["payload"]]:
        require(spec["runtime"]["enabled"] is False, "desktop runtime enabled")
    require(not set(result).intersection({"userdata", "root"}), "disk layout present")
    require(not set(payload).intersection({"install", "root_policies"}), "install metadata present")
    require(not any(re.search(r"ufs|persist|storage|apfs", a) for a in payload["kernel_args"]), "storage arguments present")
    require(set(result["components"]["include"]) == {"ArmCpu","ArmDTPlatform","DarwinBoot","XnuPrelink","AppleKeyStoreState"}, "unexpected component")
    require("liuqin-hw-probe=1" in payload["kernel_args"] and "vc-text=1" in payload["kernel_args"], "missing probe")
    require(not any(a.startswith(("data-", "log=", "native-ufs", "diag-export")) for a in payload["kernel_args"]), "unsafe flags")
    spec = tomllib.loads((BASE/"UniXNU/profiles/os"/PROFILE/"profile.toml").read_text(encoding="utf-8"))
    require({"com.apple.security.AppleImage4", "com.apple.driver.AppleMobileFileIntegrity"} <= set(spec["kernel"]["prelink"]["roots"]), "missing prelink dependencies")
    cfg = (DEV / "configs" / DEFCONFIG).read_text().splitlines()
    for key in ("NATIVE_UFS", "SOURCE_STORAGE", "NATIVE_RAM_BLOCK"):
        require([v for v in cfg if v.startswith(f"CONFIG_XNU_{key}=")] == [f"CONFIG_XNU_{key}=n"], f"{key} not disabled")
    remove_storage_hooks()
    print("OK: test profile only, no target partition or desktop Data volume")


def inputs():
    for name, expected in HASH.items():
        with (BASE / "stock" / name).open("rb") as f:
            require(hashlib.file_digest(f, "sha256").hexdigest() == expected, f"Incorrect OS3.0.7.0 input: {name}")
    print("OK: liuqin stock firmware checksums")
    patch = DEV / "patches/uefi/0001-liuqin-unixnu-ramdisk.patch"
    subprocess.run(["git","apply","--ignore-whitespace","--check",str(patch)], cwd=UEFI, check=True)
    subprocess.run(["git","apply","--ignore-whitespace",str(patch)], cwd=UEFI, check=True)
    patchfile = UEFI / "Resources/MuPatches/Gic-Spurious.patch"
    raw = (DEV / "patches/uefi/Gic-Spurious.patch").read_text().splitlines()
    output = []
    active = False
    for line in raw:
        if line.startswith("@@ "):
            active = True
            output.append(line + "\n")
        elif active and line.startswith((" ", "+", "-")):
            output.append(line + "\r\n")
        else:
            active = False
            output.append(line + "\n")
    patchfile.write_bytes("".join(output).encode())
    subprocess.run(["git","apply","--check",str(patchfile)], cwd=UEFI/"Mu_Basecore", check=True)
    subprocess.run([sys.executable, "-I", "-B", str(UEFI/"scripts/import-liuqin-binaries.py"),
                    "--uefi-elf", str(BASE/"stock/uefi.img")], check=True)
    # Do not copy other devices' firmware to fill gaps in the template. Account
    # for nested EDK II conditions in the pinned probe build before checking files.
    inc = UEFI/"Platforms/Xiaomi/liuqinPkg/Include"
    defs = tomllib.loads((DEV / "board.toml").read_text(encoding="ascii"))["firmware"]["defines"]
    require(defs["BINARIES_DEVICE"] == "liuqin" and defs["LIUQIN_VENDOR_HW"] == "0","wrong firmware profile")
    require(re.search(r"(?m)^\s*USE_CUSTOM_DISPLAY_DRIVER\s*=\s*0\s*$", (inc.parent/"liuqin.dsc").read_text()),"unexpected display profile")
    conditions = {"!if $(LIUQIN_VENDOR_HW) == 1", "!if $(BINARIES_DEVICE) == pong", "!if $(USE_CUSTOM_DISPLAY_DRIVER) == 1"}
    files = set()
    for filename in ("RAW.inc","DXE.inc","APRIORI.inc"):
        use = []
        for line in (inc/filename).read_text(encoding="utf-8").splitlines():
            s = line.split("#",1)[0].strip()
            if s.startswith("!if"):
                require(s in conditions, f"unrecognized driver selector {s}")
                use.append(False)
            elif s.startswith("!else"):
                use[-1] = not use[-1]
            elif s.startswith("!endif"):
                use.pop()
            elif all(use):
                files.update(re.findall(r"Binaries/\$\(BINARIES_DEVICE\)/(\S+)", s))
        require(not use, "unclosed condition")
    require((UEFI/"Binaries/liuqin/QcomPkg/Drivers/PmicDxe/PmicDxeLa.inf").is_file(), "missing Xiaomi PMIC driver")
    require((UEFI/"Binaries/liuqin/QcomPkg/Drivers/SPMIDxe/SPMIDxe.inf").is_file(), "missing Xiaomi SPMI driver")
    missing = [name for name in sorted(files) if not (UEFI/"Binaries/liuqin"/name).is_file()]
    require(not missing, f"missing liuqin UEFI files: {missing}")
    print(f"OK: Xiaomi firmware imported. Vendor HW disabled, active vendor file references in the three include lists: {len(files)}")


def check_image():
    image = BASE / "UniXNU/out/liuqin" / PROFILE / "liuqin_prelink_probe/boot/boot.img"
    data = image.read_bytes()
    require(data[:8]==b"ANDROID!" and struct.unpack_from("<I",data,40)[0]==4,"wrong Android header")
    kernel, disk = struct.unpack_from("<II",data,8)
    require(0 < kernel and 0 < disk and 4096+kernel+disk <= len(data) <= 201326592,"bad boot image size")
    print("Test artifact SHA-256",hashlib.sha256(data).hexdigest())
    out = BASE/"result"
    out.mkdir(exist_ok=True)
    (out/"liuqin-probe.img").write_bytes(data)
    (out/"SHA256SUMS").write_text(hashlib.sha256(data).hexdigest()+"  liuqin-probe.img\n",encoding="ascii")


if __name__ == "__main__":
    {"config":configure,"inputs":inputs,"check-image":check_image}[sys.argv[1]]()

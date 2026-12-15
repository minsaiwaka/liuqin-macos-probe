"""Validate an offline liuqin desktop candidate. No USB or device commands."""
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys
import tomllib

from prepare import DEV, BASE, PROFILE, require, replace_once, save

OUT = BASE / "UniXNU/out/liuqin" / PROFILE / "liuqin_macos"
PART = "linux_home"
SIZE = 51501838336
DEST = BASE / "desktop"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def setup():
    path = DEV / "board.toml"
    original = path.read_text(encoding="ascii")
    board = tomllib.loads(original)
    require(board["board"]["name"] == "liuqin" and board["board"]["os_profile"] == PROFILE, "profile mismatch")
    ud = board["userdata"]
    require(ud["lba_bytes"] == 4096 and (ud["last_lba"] - ud["first_lba"] + 1) * 4096 == SIZE, "wrong target size")
    require(board["payload"]["runtime"]["data_gib"] == 28 and "install" not in board["payload"], "unexpected volume or menu")
    target = DEV / "drivers/ShengUfs/RootLayout.h"
    require('static const char wanted[] = "linux_home";' in target.read_text(encoding="utf-8"), "unexpected GPT name")
    # The reference device has an additional Linux partition. Use the GPT label.
    save(path, replace_once(original, 'device = "/dev/block/sda37"', 'device = "/dev/block/by-name/linux_home"'))
    # The upstream generic tool prints a flash hint for Android userdata.
    # An image built for linux_home must never carry that hint.
    file = BASE / "UniXNU/scripts/unixnu/userdata.py"
    s = file.read_text(encoding="utf-8")
    s = replace_once(s, "'flash_command': f'fastboot flash userdata {image}'", "'intended_label': 'linux_home'")
    s = replace_once(s, '''log(f'flash it yourself with: {data["flash_command"]}')''',
                     '''log('Offline image for linux_home only. Do not write Android userdata.')''')
    file.write_text(s, encoding="utf-8")
    print("Checked separate linux_home target, reference size only. No device access.")


def stage():
    meta = OUT / "linux_home-build-summary.json"
    info = json.loads(meta.read_text())
    require(info["partition"] == PART and info["device_node"] == "/dev/block/by-name/linux_home", "wrong partition")
    require(info["partition_bytes"] == SIZE and info["data_gib"] == 28, "size mismatch")
    root = info["userdata_root"]
    require("flash_command" not in root and root["intended_label"] == PART, "incorrect label")
    require(root["image_bytes"] + 28 * 2**30 + 512 * 2**20 <= SIZE, "insufficient room for data")
    require(set(info["windows"]) == {"OS", "SystemOS", "App"}, "unexpected component list")
    simg = OUT / "userdata/linux_home-macos27.simg"
    seed = OUT / "runtime/data.dbr"
    require(info["seed_sha256"] == digest(seed) and info["simg_sha256"] == digest(simg), "payload digest mismatch")
    with simg.open("rb") as f:
        magic, major, minor, head, chunk, block, count, chunks, _ = struct.unpack("<I4H4I", f.read(28))
    require((magic, major, minor, head, chunk, block) == (0xed26ff3a, 1, 0, 28, 12, 4096)
            and count * block == SIZE and chunks > 0, "invalid sparse image")
    for name in info["windows"]:
        dst = DEV / "scripts/policies" / PROFILE / name
        dst.mkdir(parents=True, exist_ok=True)
        for key in ("manifest.header.bin", "trusted-key.bin", "verification.json"):
            src = OUT / "policies" / PROFILE / name / key
            require(src.stat().st_size > 0, f"empty {name} policy")
            shutil.copyfile(src, dst / key)
    DEST.mkdir(exist_ok=True)
    shutil.copyfile(meta, DEST / meta.name)
    shutil.copyfile(seed, DEST / seed.name)
    shutil.copytree(OUT / "policies" / PROFILE, DEST / "policies")
    simg.rename(DEST / simg.name)
    print("Verified sparse geometry, seed, volume hashes and capacity for linux_home.")


def boot():
    img = OUT / "boot/boot.img"
    with img.open("rb") as f:
        h = f.read(4096)
    require(h[:8] == b"ANDROID!" and struct.unpack_from("<I", h, 40)[0] == 4, "bad v4 header")
    kernel, disk = struct.unpack_from("<II", h, 8)
    require(kernel and disk and 4096 + kernel + disk <= img.stat().st_size <= 201326592, "image size")
    shutil.copyfile(img, DEST / "desktop-test.img")
    print("Desktop candidate SHA-256", digest(img))


if __name__ == "__main__":
    {"setup": setup, "stage": stage, "boot": boot}[sys.argv[1]]()

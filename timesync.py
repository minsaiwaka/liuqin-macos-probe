"""Use the pinned macOS en0 frontend alone for TimeSync. No Wi-Fi or radio access."""
from pathlib import Path
import hashlib
import urllib.request
from prepare import DEV, require, replace_once

REV = "fad3ee4ed5aed1da9c489967db958164456c8e63"


def get(name, checksum):
    with urllib.request.urlopen(f"https://raw.githubusercontent.com/UniXNU/UniXNU-sheng/{REV}/{name}", timeout=45) as file:
        body = file.read()
    require(hashlib.sha256(body).hexdigest() == checksum, "source mismatch: " + name)
    return body.decode("utf-8")


def change(path, old, new):
    path.write_text(replace_once(path.read_text(), old, new), encoding="utf8", newline="\n")


def install():
    source = get("package/ShengEthernet.cpp", "99a883baf57ac4a311dc335d6a3c8a2bf118c3f05c237d9973148c46e539d05b")
    ref = get("scripts/build-gop-legacy-display-27.py", "00d6a997d32100c47fee5ba68d63b84bd1ca584899f25e55f20e533ced5548d0")
    fixture = get("scripts/net-ether-26C5035r.json", "c2b6151d9e19cb6cb6375cf99b97c5df936536bf95583001616306f1d65502fc")
    source = replace_once(source, "extern kmod_info_t g_kernel_kmod_info;",
                         'static_assert(sizeof(IOEthernetController) == 0x118, "Ethernet ABI");\nextern kmod_info_t g_kernel_kmod_info;')
    source = replace_once(source, "gController = controller; sheng_ethernet_state = 1;",
                         'gController = controller; sheng_ethernet_state = 1; IOLog("Liuqin: TimeSync controller ready\\n");')
    (DEV / "package/ShengEthernet.cpp").write_text(source)
    (DEV / "scripts/net-ether-26C5035r.json").write_text(fixture)
    # Include precisely the Ethernet build section, in the local display driver's compile context.
    first = ref.index("    ETH_OUT = board_dir / 'ethernet'")
    end = ref.index("\n", ref.index("    print(f'Ethernet:", first))
    block = replace_once(ref[first:end], "ETH_OUT = board_dir", "ETH_OUT = OUT")
    block = replace_once(block, "input_objects +=", "ethernet_objects =")
    target = DEV / "scripts/build-liuqin-display-aes-27.py"
    old = "    archive = OUT / 'libNativeLegacyDisplay.late.a'"
    change(target, old, block + "\n\n" + old)
    change(target, "         aes_late, aes_out / 'aes-bindings.o',", "         *ethernet_objects, aes_late, aes_out / 'aes-bindings.o',")
    change(target, "WEAK_H void sheng_ethernet_probe(void) {}", "")
    change(DEV / "package/LegacyDisplayProbe.cpp",
           'void sheng_ethernet_probe(void) __attribute__((weak_import));', 'void sheng_ethernet_probe(void);')
    change(DEV / "package/LegacyDisplayProbe.cpp", "if (sheng_ethernet_probe) sheng_ethernet_probe();", "sheng_ethernet_probe();")
    compile(target.read_text(), str(target), "exec")
    print("Added the Ethernet controller only. No networking backend or wireless transport.")


if __name__ == "__main__":
    install()

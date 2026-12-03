#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
PS4 Fat (Aeolia) dahili HDD "invalid argument" (unlock/IV-offset) fix'i icin
Thebe (DionKill) initramfs'ini yeniden paketler.

Ne yapar:
  - Thebe initramfs kaynagini indirir (gaycorp/thebe-initramfs, latest)
  - patches/0001-aeolia-iv-offset-probe.patch yamasini uygular
    (rootfs/bin/functions/ps4.sh: tek yanlis IV offset yerine, DOGRU offset'i
     iki adaydan -0 ve (part-1)<<32- UFS2 mount ederek otomatik secer)
  - Thebe'nin kendi build.sh'i ile initramfs.cpio.gz uretir
  - output/initramfs.cpio.gz olarak kopyalar

Neden gerekli:
  Thebe'nin ps4_iv_offset() fonksiyonu sda27 icin HER ZAMAN 111669149696 doner.
  Ama orijinal fat PS4 (Aeolia) IV offset KULLANMAZ (dogru deger: 0). Yanlis
  offset'te cryptsetup "basarili" olur ama disk cop cozulur -> "mount: invalid
  argument" / "Could not open the PS4 internal drive". Yama iki offset'i de
  deneyip hangisi gercekten UFS2 mount ediyorsa onu kullanir (beta-8 gibi).

=== WINDOWS KULLANIMI (WSL) ===
  1) WSL (Ubuntu) terminalini ac.
  2) Bu klasorun WSL'den gorunen yoluna gec, ornek:
         cd /mnt/c/Users/SEN/.../ps4-aeolia-fix
  3) Calistir:
         python3 build_initramfs.py
  4) Cikti: output/initramfs.cpio.gz  -> PS4'te /data/linux/boot/ icine koy.

Bu cok hizlidir (kernel degil, sadece initramfs; ~1 dakika).

Ornekler:
    python3 build_initramfs.py
    python3 build_initramfs.py --skip-deps
    python3 build_initramfs.py --source /yol/thebe-initramfs   # yerel kaynak
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

THEBE_TARGZ = "https://gitlab.com/gaycorp/thebe-initramfs/-/archive/latest/thebe-initramfs-latest.tar.gz"
PATCH_DIR = "initramfs-patch"  # buradaki TUM *.patch dosyalari sirayla uygulanir
# build.sh gz icin gereken araclar
APT_DEPS = ["cpio", "gzip", "lz4", "build-essential", "git", "patch", "curl"]

SCRIPT_DIR = Path(__file__).resolve().parent


class C:
    R = "\033[91m"; G = "\033[92m"; Y = "\033[93m"; B = "\033[94m"; X = "\033[0m"


def log(m):  print(f"{C.B}[*]{C.X} {m}", flush=True)
def ok(m):   print(f"{C.G}[+]{C.X} {m}", flush=True)
def warn(m): print(f"{C.Y}[!]{C.X} {m}", flush=True)
def err(m):  print(f"{C.R}[x]{C.X} {m}", flush=True)
def die(m, c=1): err(m); sys.exit(c)


def run(cmd, cwd=None, check=True):
    printable = " ".join(cmd) if isinstance(cmd, list) else cmd
    log(f"$ {printable}" + (f"   (cwd={cwd})" if cwd else ""))
    rc = subprocess.run(cmd, cwd=cwd, shell=isinstance(cmd, str)).returncode
    if check and rc != 0:
        die(f"Komut basarisiz (exit {rc}): {printable}")
    return rc


def have(b): return shutil.which(b) is not None
def is_wsl():
    r = platform.uname().release.lower()
    return "microsoft" in r or "wsl" in r


def preflight():
    log("Ortam kontrol ediliyor...")
    if platform.system() != "Linux":
        die("Bu script Linux gerektirir. Windows'ta WSL icinde calistir:\n"
            "    cd /mnt/c/.../ps4-aeolia-fix && python3 build_initramfs.py")
    ok("WSL algilandi." if is_wsl() else f"Linux algilandi ({platform.uname().release}).")
    patches = sorted((SCRIPT_DIR / PATCH_DIR).glob("*.patch"))
    if not patches:
        die(f"Hic yama bulunamadi: {PATCH_DIR}/*.patch (scriptle ayni klasorde olmali)")
    ok(f"{len(patches)} yama bulundu: " + ", ".join(p.name for p in patches))


def native_workdir(requested: str) -> Path:
    """WSL'de /mnt uzerindeyse native ext4'e tasi (build.sh +x ister, DrvFs bozar)."""
    wd = Path(requested).expanduser()
    try:
        on_mnt = str(wd.resolve()).startswith("/mnt/")
    except Exception:
        on_mnt = str(wd).startswith("/mnt/")
    if on_mnt and is_wsl():
        for base in (Path.home(), Path("/tmp")):
            if base and not str(base).startswith("/mnt/"):
                nd = base / "ps4-initramfs-build"
                nd.mkdir(parents=True, exist_ok=True)
                warn(f"Derleme dizini /mnt uzerindeydi; native diske tasindi: {nd}")
                return nd
    wd.mkdir(parents=True, exist_ok=True)
    return wd


def install_deps(skip):
    if skip:
        warn("--skip-deps: apt kurulumu atlandi."); return
    if not have("apt-get"):
        warn("apt-get yok; gerekli araclari elle kur: " + ", ".join(APT_DEPS)); return
    log("Bagimliliklar kuruluyor (sudo gerekebilir)...")
    sudo = ["sudo"] if os.geteuid() != 0 else []
    run(sudo + ["apt-get", "update"])
    run(sudo + ["apt-get", "install", "-y", "--no-install-recommends"] + APT_DEPS)
    ok("Bagimliliklar kuruldu.")


def get_source(src_root: Path, user_source: str | None) -> Path:
    """Thebe kaynagini hazirla; kaynak agacin kokunu (build.sh iceren) dondur."""
    if user_source:
        p = Path(user_source).expanduser().resolve()
        if not (p / "build.sh").is_file():
            die(f"--source yolunda build.sh yok: {p}")
        ok(f"Yerel kaynak kullaniliyor: {p}")
        return p

    src_root.mkdir(parents=True, exist_ok=True)
    tgz = src_root / "thebe.tar.gz"
    log(f"Thebe kaynagi indiriliyor: {THEBE_TARGZ}")
    try:
        urllib.request.urlretrieve(THEBE_TARGZ, tgz)
    except Exception as e:
        die(f"Indirme basarisiz: {e}")
    log("Arsiv aciliyor...")
    with tarfile.open(tgz) as t:
        t.extractall(src_root)
    # kokte build.sh iceren dizini bul
    for d in sorted(src_root.iterdir()):
        if d.is_dir() and (d / "build.sh").is_file():
            ok(f"Kaynak: {d}")
            return d
    die("Acilan arsivde build.sh bulunamadi (upstream yapi degismis olabilir).")


def apply_patch(src: Path):
    target = src / "rootfs" / "bin" / "functions" / "ps4.sh"
    if not target.is_file():
        die(f"Hedef dosya yok: {target}")
    patches = sorted((SCRIPT_DIR / PATCH_DIR).glob("*.patch"))
    for patch in patches:
        name = patch.name
        # bu yama zaten uygulanmis mi? (reverse-check; basariliysa uygulanmistir)
        rev = run(["patch", "-p1", "-R", "--dry-run", "-f", "-i", str(patch)],
                  cwd=str(src), check=False)
        if rev == 0:
            ok(f"{name}: zaten uygulanmis, atlandi.")
            continue
        log(f"Yama uygulaniyor: {name}")
        rc = run(["patch", "-p1", "-i", str(patch)], cwd=str(src), check=False)
        if rc != 0:
            die(f"{name} uygulanamadi. Upstream Thebe degismis olabilir; "
                "bana guncel rootfs/bin/functions/ps4.sh'i gonderirsen yamalari guncellerim.")
        ok(f"{name}: uygulandi.")
    # temel dogrulama
    txt = target.read_text()
    if "ps4hdd_skip()" not in txt:
        die("IV-offset fix (ps4hdd_skip) eklenmemis gorunuyor; durduruldu.")
    ok("Tum yamalar uygulandi (IV-offset + ext4 inode/alan).")


def build(src: Path):
    bs = src / "build.sh"
    os.chmod(bs, 0o755)
    log("Thebe build.sh ile initramfs uretiliyor (gz)...")
    # build.sh gz -> dist/initramfs.cpio.gz
    rc = run(["sh", "build.sh", "gz"], cwd=str(src), check=False)
    out = src / "dist" / "initramfs.cpio.gz"
    if rc != 0 or not out.is_file():
        die("build.sh basarisiz oldu. Yukaridaki ciktiya bak (cpio/lz4/make eksik olabilir).")
    return out


def verify_artifact(dst: Path):
    """Uretilen initramfs'in ICINDE yamalarin GERCEKTEN oldugunu kanitla.
    cpio icinde ps4.sh duz metin oldugu icin acip markerlari ararz."""
    import gzip
    log("Uretilen initramfs yamalari iceriyor mu, dogrulaniyor...")
    try:
        raw = gzip.decompress(dst.read_bytes())
    except Exception as e:
        warn(f"Dogrulama icin acilamadi: {e}")
        return
    markers = {
        "IV-offset fix (ps4hdd_skip)": b"ps4hdd_skip()",
        "ext4 inode fix (-i 4096)":    b"mkfs.ext4 -q -F -m 0 -i 4096",
    }
    all_ok = True
    for label, m in markers.items():
        if m in raw:
            ok(f"  ICERIYOR: {label}")
        else:
            err(f"  EKSIK: {label}")
            all_ok = False
    if not all_ok:
        die("Uretilen initramfs beklenen yamalari ICERMIYOR! Derleme dogru kaynaktan "
            "yapilmamis olabilir. --workdir'i silip tekrar dene.")
    ok("Dogrulama gecti: bu dosya DOGRU initramfs. Hata devam ederse sorun PS4'e "
       "kopyalama/eski imaj tarafindadir (asagidaki notlara bak).")


def collect(built: Path, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / "initramfs.cpio.gz"
    shutil.copy2(built, dst)
    import hashlib
    h = hashlib.sha256(dst.read_bytes()).hexdigest()
    (out_dir / "initramfs.cpio.gz.sha256").write_text(f"{h}  initramfs.cpio.gz\n")
    ok(f"SHA256: {h}")
    verify_artifact(dst)
    return dst


def main():
    ap = argparse.ArgumentParser(
        description="Thebe (DionKill) initramfs'ini Aeolia IV-offset fix'i ile yeniden paketler.")
    ap.add_argument("--workdir", default=str(SCRIPT_DIR / "initramfs-build"),
                    help="calisma dizini (varsayilan: ./initramfs-build; /mnt ise native'e tasinir)")
    ap.add_argument("--output", default=str(SCRIPT_DIR / "output"),
                    help="cikti dizini (varsayilan: ./output)")
    ap.add_argument("--source", default=None,
                    help="indirme yerine yerel Thebe kaynak agaci yolu (build.sh iceren)")
    ap.add_argument("--skip-deps", action="store_true", help="apt kurulumunu atla")
    args = ap.parse_args()

    print(f"{C.G}=== Thebe initramfs rebuilder (Aeolia IV-offset fix) ==={C.X}")
    preflight()
    workdir = native_workdir(args.workdir)
    out_dir = Path(args.output).expanduser()

    install_deps(args.skip_deps)
    src = get_source(workdir / "src", args.source)
    apply_patch(src)
    built = build(src)
    dst = collect(built, out_dir)

    print()
    ok(f"TAMAM! Yamalanmis initramfs: {dst}")
    print(f"""
{C.G}PS4'e kurulum:{C.X}
  1) {dst} dosyasini PS4'te /data/linux/boot/ icine initramfs.cpio.gz olarak koy
     (eski DionKill initramfs'inin UZERINE yaz).
  2) bzImage'ini (kendi derledigin ya da beta-8) ve diger boot dosyalarini birak.
  3) PS4BOOT etiketli FAT32 USB tak, payload'u calistir.
  4) Aeolia'da artik dogru IV offset (skip=0) otomatik secilir; disk acilir.
     Dmesg'de 'PS4 HDD unlocks with IV offset skip=0' gorursun.
""")


if __name__ == "__main__":
    main()

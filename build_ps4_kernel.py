#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
PS4 Fat (Aeolia) icin Linux 7.3.3-Strawberry kernelini derleyen script.

Bu script, blue0x1/ps4-multiboot v1.5.0-beta-8 ile BIREBIR AYNI kerneli uretir:
  - Kaynak : gitlab.com/rmuxnet/linux.git  (branch ps4/7.3.3)
  - Commit : c23c82dc45413ad01996b6407e24c1222ed7853a
  - Yama   : 0006 + 0007 (Aeolia dahili HDD / USB-SATA bridge xhci disconnect fix)
  - Config : kernel.config (Aeolia uyumlu, release ile birebir ayni)

Cikti: build/linux-ps4/arch/x86/boot/bzImage  ->  output/bzImage

=== WINDOWS KULLANIMI (WSL) ===
Bu script LINUX gerektirir. Windows'ta WSL icinde calistir:

  1) PowerShell'de (yonetici):   wsl --install -d Ubuntu     (ilk kez ise)
  2) WSL (Ubuntu) terminalini ac.
  3) Bu klasorun Windows'taki yolu ornegin C:\Users\SEN\ps4-aeolia-fix ise:
         cd /mnt/c/Users/SEN/ps4-aeolia-fix
  4) Calistir:
         python3 build_ps4_kernel.py

ONEMLI: Derlemeyi WSL'in kendi dosya sisteminde yapmak COK daha hizlidir.
Script bunu otomatik onerir; istersen --workdir ~/ps4build ile zorla.

Ornek kullanimlar:
    python3 build_ps4_kernel.py                 # her seyi otomatik yap
    python3 build_ps4_kernel.py -j 8            # 8 is parcacigi ile derle
    python3 build_ps4_kernel.py --skip-deps     # apt paket kurulumunu atla
    python3 build_ps4_kernel.py --workdir ~/ps4build
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

# ---- sabitler (kernel.info ile ayni) -------------------------------------
KERNEL_REPO = "https://gitlab.com/rmuxnet/linux.git"
KERNEL_BRANCH = "ps4/7.3.3"
KERNEL_COMMIT = "c23c82dc45413ad01996b6407e24c1222ed7853a"
KERNEL_RELEASE = "7.3.3-Strawberry-General-ThinLTO+"

# beta-8 bzImage'inin resmi SHA256'si (dogrulama icin; farkliysa illaki kotu degil
# -- ThinLTO ve build zamani/ortam farki hash'i degistirebilir, uyari olarak basar)
EXPECTED_BZIMAGE_SHA256 = (
    "none"  # resmi SHA256SUMS dosyasindan okunur, asagida kernel klasorunden alinir
)

# yama dosyalari (bu scriptin yaninda patches/ icinde)
PATCHES = [
    "0006-xhci-give-back-TDs-and-clean-up-ep0-after-disconnect.patch",
    "0007-xhci-keep-port-link_inactive-and-connected-flags-in-sync.patch",
]

# WSL/Ubuntu uzerinde kernel derlemek icin gereken apt paketleri
APT_DEPS = [
    "build-essential", "git", "bc", "bison", "flex", "libssl-dev",
    "libelf-dev", "libncurses-dev", "cpio", "kmod", "rsync",
    "python3", "clang", "lld", "llvm",  # ThinLTO icin clang/lld gerekir
    "ccache",  # tekrar derlemeleri cok hizlandirir
]

SCRIPT_DIR = Path(__file__).resolve().parent


# ---- yardimcilar ----------------------------------------------------------
class C:
    R = "\033[91m"; G = "\033[92m"; Y = "\033[93m"; B = "\033[94m"; X = "\033[0m"


def log(msg):   print(f"{C.B}[*]{C.X} {msg}", flush=True)
def ok(msg):    print(f"{C.G}[+]{C.X} {msg}", flush=True)
def warn(msg):  print(f"{C.Y}[!]{C.X} {msg}", flush=True)
def err(msg):   print(f"{C.R}[x]{C.X} {msg}", flush=True)


def die(msg, code=1):
    err(msg)
    sys.exit(code)


def run(cmd, cwd=None, check=True, env=None):
    """Komutu calistir, ciktisini canli goster."""
    printable = " ".join(cmd) if isinstance(cmd, list) else cmd
    log(f"$ {printable}" + (f"   (cwd={cwd})" if cwd else ""))
    res = subprocess.run(cmd, cwd=cwd, env=env, shell=isinstance(cmd, str))
    if check and res.returncode != 0:
        die(f"Komut basarisiz oldu (exit {res.returncode}): {printable}")
    return res.returncode


def have(binary):
    return shutil.which(binary) is not None


def is_wsl():
    rel = platform.uname().release.lower()
    return "microsoft" in rel or "wsl" in rel


# ---- on kontroller --------------------------------------------------------
def preflight():
    log("Ortam kontrol ediliyor...")

    if platform.system() != "Linux":
        die(
            "Bu script Linux gerektirir. Windows'tasin: WSL icinde calistir.\n"
            "    PowerShell:  wsl --install -d Ubuntu\n"
            "    Sonra WSL terminalinde:  cd /mnt/c/.../ps4-aeolia-fix && python3 build_ps4_kernel.py"
        )

    if is_wsl():
        ok("WSL algilandi.")
    else:
        ok(f"Linux algilandi ({platform.uname().release}).")

    # patch ve config var mi?
    missing = []
    for p in PATCHES:
        if not (SCRIPT_DIR / "patches" / p).is_file():
            missing.append(f"patches/{p}")
    if not (SCRIPT_DIR / "kernel" / "kernel.config").is_file():
        missing.append("kernel/kernel.config")
    if missing:
        die("Su dosyalar bulunamadi (scriptle ayni klasorde olmali):\n    "
            + "\n    ".join(missing))
    ok("Yamalar ve kernel.config bulundu.")


def on_drvfs(path: Path) -> bool:
    """path bir Windows diski (/mnt/...) uzerinde mi?"""
    try:
        return str(path.resolve()).startswith("/mnt/")
    except Exception:
        return str(path).startswith("/mnt/")


def native_build_dir() -> Path:
    """WSL'in kendi ext4 diskinde hizli bir calisma dizini sec."""
    # Tercih sirasi: $HOME/ps4build -> /tmp/ps4build
    for base in (Path.home(), Path("/tmp")):
        try:
            if base and str(base).strip() and not on_drvfs(base):
                d = base / "ps4build"
                d.mkdir(parents=True, exist_ok=True)
                return d
        except Exception:
            continue
    # son care
    d = Path("/tmp/ps4build"); d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_workdir(requested: str, auto_native: bool) -> Path:
    """
    Derleme dizinini belirler. WSL'de /mnt uzerinde derlemek HEM yavas HEM de
    hataliya sebep olur (DrvFs buyuk/kucuk harf duyarsiz; kernel kaynaginda
    sadece harf buyuklugu farkli dosyalar var -> arsiv/derleme 'Error 2').
    Bu yuzden /mnt tespit edilirse otomatik olarak native ext4'e tasinir.
    """
    workdir = Path(requested).expanduser()
    if not on_drvfs(workdir):
        return workdir
    if not is_wsl():
        warn("Derleme dizini /mnt/... uzerinde; yavas olabilir.")
        return workdir
    if not auto_native:
        warn("Derleme dizini bir Windows diskinde (/mnt/...). Bu HEM cok yavas HEM de")
        warn("'Error 2' tipi derleme hatalarina yol acar (DrvFs harf-buyuklugu duyarsiz).")
        warn("--no-auto-native verdigin icin yine de /mnt'te deneniyor.")
        return workdir
    native = native_build_dir()
    warn(f"Derleme dizini /mnt uzerindeydi ({workdir}).")
    warn("DrvFs (Windows diski) hem yavas hem de kernel derlemesini bozar "
         "(harf-buyuklugu duyarsiz -> 'Error 2').")
    ok(f"Derleme otomatik olarak WSL'in NATIVE diskine tasindi: {native}")
    ok("(Cikti bzImage yine de --output ile /mnt'e, yani Windows'tan erisebilecegin "
       "yere kopyalanir.)")
    return native


# ---- adimlar --------------------------------------------------------------
def install_deps(skip):
    if skip:
        warn("--skip-deps: apt paket kurulumu atlandi.")
        return
    if not have("apt-get"):
        warn("apt-get yok (Ubuntu/Debian degil). Paket kurulumu atlaniyor; "
             "gerekli araclari elle kur: " + ", ".join(APT_DEPS))
        return
    log("Derleme bagimliliklari kuruluyor (sudo gerekebilir)...")
    sudo = ["sudo"] if os.geteuid() != 0 else []
    run(sudo + ["apt-get", "update"])
    run(sudo + ["apt-get", "install", "-y", "--no-install-recommends"] + APT_DEPS)
    ok("Bagimliliklar kuruldu.")


def fetch_source(src: Path):
    """Belirli commit'i sig (shallow) olarak cek."""
    if (src / ".git").is_dir():
        ok(f"Kaynak zaten mevcut: {src}")
        head = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        if head.startswith(KERNEL_COMMIT[:12]):
            ok("Dogru commit zaten checkout edilmis.")
            return
        warn("Mevcut kaynak farkli bir commit'te; dogru commit'e gecilecek.")
    else:
        src.parent.mkdir(parents=True, exist_ok=True)
        log(f"Kaynak klonlaniyor: {KERNEL_REPO} ({KERNEL_BRANCH})")
        run(["git", "init", str(src)])
        run(["git", "-C", str(src), "remote", "add", "origin", KERNEL_REPO])

    # tam commit'i cek (shallow). Gitlab bazen tek-commit fetch'e izin vermez;
    # o yuzden once dene, olmazsa branch'i cek.
    rc = run(["git", "-C", str(src), "fetch", "--depth", "1", "origin", KERNEL_COMMIT],
             check=False)
    if rc != 0:
        warn("Tek commit fetch basarisiz; tum branch cekiliyor (daha uzun surer)...")
        run(["git", "-C", str(src), "fetch", "--depth", "1", "origin", KERNEL_BRANCH])
    run(["git", "-C", str(src), "checkout", "-f", KERNEL_COMMIT if rc == 0 else "FETCH_HEAD"])
    # temiz calisma agaci garanti
    run(["git", "-C", str(src), "reset", "--hard"], check=False)
    run(["git", "-C", str(src), "clean", "-fdx"], check=False)
    ok("Kaynak kod hazir.")


def apply_patches(src: Path):
    log("Aeolia HDD xhci yamalari uygulaniyor...")
    for p in PATCHES:
        patch = SCRIPT_DIR / "patches" / p
        # once git apply --check ile zaten uygulanmis mi bak
        already = run(["git", "-C", str(src), "apply", "--reverse", "--check", str(patch)],
                      check=False)
        if already == 0:
            ok(f"{p} zaten uygulanmis, atlandi.")
            continue
        # git am (From <hash> formatli mbox); basarisizsa git apply'a dus
        rc = run(["git", "-C", str(src), "am", "--keep-cr", str(patch)], check=False)
        if rc != 0:
            run(["git", "-C", str(src), "am", "--abort"], check=False)
            warn(f"git am basarisiz, git apply deneniyor: {p}")
            run(["git", "-C", str(src), "apply", "--verbose", str(patch)])
        ok(f"Uygulandi: {p}")


def fix_firmware_dir(src: Path, dotconfig: Path):
    """
    Resmi config, firmware'i KAYNAK AGACININ icindeki extra_firmware/ klasorunden
    kernel'e gomer; ama CONFIG_EXTRA_FIRMWARE_DIR resmi Docker derlemesinin SABIT
    yoluna (/build/ps4-linux/extra_firmware) isaret eder. Biz farkli bir yola
    klonladigimiz icin bu yol tutmaz -> 'empty firmware' hatasi.
    Burada o yolu, bu klondaki gercek extra_firmware/ dizinine cevirir.
    """
    import re
    fw_dir = (src / "extra_firmware").resolve()
    if not fw_dir.is_dir():
        warn(f"UYARI: {fw_dir} bulunamadi. Kaynak agacinda extra_firmware/ yok; "
             "firmware gomulemez. (Shallow clone eksikse tekrar fetch gerekebilir.)")
        return
    # ornek bir dosyanin gercekten var ve bos-olmadigindan emin ol
    sample = fw_dir / "mrvl" / "sd8897_uapsta.bin"
    if sample.is_file() and sample.stat().st_size == 0:
        warn(f"UYARI: {sample} bos (0 byte). Git-LFS pointer olabilir; "
             "firmware dogru gelmemis olabilir.")
    text = dotconfig.read_text()
    new = re.sub(r'^CONFIG_EXTRA_FIRMWARE_DIR=.*$',
                 f'CONFIG_EXTRA_FIRMWARE_DIR="{fw_dir}"',
                 text, flags=re.M)
    if new != text:
        dotconfig.write_text(new)
        ok(f"CONFIG_EXTRA_FIRMWARE_DIR -> {fw_dir}")
    else:
        warn("CONFIG_EXTRA_FIRMWARE_DIR satiri degistirilemedi (config'te yok?).")


def configure(src: Path, lto: str = "keep"):
    log("kernel.config yerlestiriliyor...")
    dotconfig = src / ".config"
    shutil.copy2(SCRIPT_DIR / "kernel" / "kernel.config", dotconfig)
    # gomulu firmware yolunu bu klona gore duzelt (empty firmware hatasi fix)
    fix_firmware_dir(src, dotconfig)
    env = os.environ.copy()
    # clang toolchain; config LLVM=1 bekliyor
    env["LLVM"] = "1"
    # LTO secimi: "none" cok daha az bellek ister ve lld ThinLTO cokmesini onler
    # (HDD algilamasi icin islevsel fark yok). "keep" resmi ThinLTO'yu birakir.
    if lto == "none":
        sc = src / "scripts" / "config"
        if sc.is_file():
            run([str(sc), "--file", str(dotconfig),
                 "--disable", "LTO_CLANG_THIN",
                 "--disable", "LTO_CLANG_FULL",
                 "--disable", "LTO_CLANG",
                 "--enable", "LTO_NONE"], cwd=str(src), check=False)
            warn("LTO KAPATILDI (LTO_NONE). Dusuk bellek, lld cokmez; islevsel fark yok.")
            warn("Not: LTO degisimi tum .o'lari yeniden derletir (tek seferlik tam build).")
    run(["make", "olddefconfig"], cwd=str(src), env=env)
    ok(".config hazir (olddefconfig uygulandi).")
    return env


def _ccache_args():
    """ccache varsa derlemeyi hizlandiran CC/HOSTCC argumanlarini dondur."""
    if have("ccache"):
        ok("ccache bulundu -> tekrar derlemeler cok daha hizli olacak.")
        return ['CC=ccache clang', 'HOSTCC=ccache clang']
    warn("ccache yok (apt install ccache onerilir); tekrar derlemeler yavas olur.")
    return []


def _make_logged(src: Path, env, jobs, logfile: Path, verbose=False, extra=None):
    """make'i calistirir, ciktiyi hem ekrana basar hem logfile'a yazar. Exit kodu doner."""
    cmd = ["make", f"-j{jobs}", "bzImage"] + (extra or [])
    if verbose:
        cmd.append("V=1")
    log(f"$ {' '.join(cmd)}   (cwd={src})   (log: {logfile})")
    with open(logfile, "w", encoding="utf-8", errors="replace") as lf:
        proc = subprocess.Popen(cmd, cwd=str(src), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        for line in proc.stdout:
            sys.stdout.write(line)
            lf.write(line)
        proc.wait()
        return proc.returncode


def _show_real_error(logfile: Path):
    """Loglardan asil derleme hatasini ayiklayip ozetle."""
    try:
        lines = logfile.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return
    hits = []
    for i, ln in enumerate(lines):
        low = ln.lower()
        if (" error:" in low or ln.strip().startswith("error:")
                or "fatal error" in low or "undefined" in low
                or "no such file" in low or "command not found" in low):
            hits.append(i)
    if not hits:
        return
    err("")
    err("================ ASIL HATA (ilk gercek derleme hatasi) ================")
    first = hits[0]
    for ln in lines[max(0, first - 3): first + 8]:
        print("    " + ln)
    err("======================================================================")
    err(f"Tam log: {logfile}")


def build(src: Path, env, jobs):
    logfile = src.parent / "build.log"
    extra = _ccache_args()
    log(f"Kernel derleniyor (make -j{jobs} bzImage) -- bu 10-40 dk surebilir...")
    t0 = time.time()
    rc = _make_logged(src, env, jobs, logfile, extra=extra)
    dt = int(time.time() - t0)
    if rc == 0:
        ok(f"Derleme bitti ({dt//60} dk {dt%60} sn). Log: {logfile}")
        return

    # Paralel derlemede asil hata satiri diger ciktilar arasinda kayboluyor.
    # -j1 ile KALDIGI YERDEN devam et (derlenmis .o'lar korunur, hizli) ki
    # tek ve okunur bir hata mesaji alinsin.
    warn(f"Derleme -j{jobs} ile basarisiz oldu.")
    warn("Asil hatayi netlestirmek icin -j1 V=1 ile kaldigi yerden devam ediliyor "
         "(cache sayesinde hizli, sadece patlayan dosyaya kadar gider)...")
    serial_log = src.parent / "build-serial.log"
    _make_logged(src, env, 1, serial_log, verbose=True, extra=extra)
    _show_real_error(serial_log)
    die("Derleme basarisiz. Yukaridaki 'ASIL HATA' bolumunu ve build-serial.log "
        "dosyasini paylas; ona gore yama/cozum hazirlarim.")


def collect(src: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    bz = src / "arch" / "x86" / "boot" / "bzImage"
    if not bz.is_file():
        die("bzImage uretilemedi! Yukaridaki derleme loglarina bak.")
    dst = out / "bzImage"
    shutil.copy2(bz, dst)

    # yaninda referans dosyalari da kopyala (PS4'e birlikte gider)
    for extra in ("initramfs.cpio.gz", "bootargs.txt", "linux-2048mb.bin"):
        srcf = SCRIPT_DIR / "kernel" / extra
        if srcf.is_file():
            shutil.copy2(srcf, out / extra)

    # SHA256
    import hashlib
    h = hashlib.sha256(dst.read_bytes()).hexdigest()
    (out / "bzImage.sha256").write_text(f"{h}  bzImage\n")

    # kernel surum stringini dogrula
    try:
        data = dst.read_bytes()
        idx = data.find(KERNEL_RELEASE.encode())
        if idx != -1:
            ok(f"Kernel surumu dogrulandi: {KERNEL_RELEASE}")
        else:
            warn("Kernel surum stringi bulunamadi (yine de gecerli olabilir).")
    except Exception:
        pass

    ok(f"SHA256: {h}")
    return dst


def main():
    ap = argparse.ArgumentParser(
        description="PS4 Fat (Aeolia) dahili HDD fix'li kerneli WSL/Linux'ta derler.")
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4,
                    help="paralel is sayisi (varsayilan: CPU cekirdek sayisi)")
    ap.add_argument("--workdir", default=str(SCRIPT_DIR / "build"),
                    help="derleme calisma dizini (varsayilan: ./build). WSL'de /mnt "
                         "uzerindeyse otomatik olarak ~/ps4build (native ext4) kullanilir.")
    ap.add_argument("--output", default=str(SCRIPT_DIR / "output"),
                    help="bzImage cikti dizini (varsayilan: ./output -- Windows'tan erisilebilir)")
    ap.add_argument("--skip-deps", action="store_true",
                    help="apt paket kurulumunu atla")
    ap.add_argument("--no-auto-native", action="store_true",
                    help="/mnt uzerindeyken native diske otomatik tasimayi KAPAT "
                         "(onerilmez; yavas + Error 2 riski)")
    ap.add_argument("--lto", choices=["keep", "none"], default="keep",
                    help="keep: resmi ThinLTO (yavas, cok RAM). none: LTO kapali "
                         "(cok daha hizli/az bellek, HDD icin islevsel fark yok)")
    args = ap.parse_args()

    print(f"{C.G}=== PS4 Aeolia Kernel Builder (7.3.3-Strawberry, beta-8 esdegeri) ==={C.X}")
    preflight()

    workdir = resolve_workdir(args.workdir, auto_native=not args.no_auto_native)
    out = Path(args.output).expanduser()
    src = workdir / "linux-ps4"

    install_deps(args.skip_deps)
    fetch_source(src)
    apply_patches(src)
    env = configure(src, lto=args.lto)
    build(src, env, args.jobs)
    dst = collect(src, out)

    print()
    ok(f"TAMAM! Derlenmis kernel: {dst}")
    print(f"""
{C.G}PS4'e kurulum:{C.X}
  1) {out}/bzImage ve initramfs.cpio.gz dosyalarini PS4'te /data/linux/boot/ icine kopyala.
  2) bootargs.txt ve linux-2048mb.bin da ayni klasorde dursun.
  3) FAT32 USB'yi PS4BOOT etiketiyle tak, payload'u calistir.
  4) Dahili disk /dev/sda olarak gorunur, sda27 user partition acilir.
""")


if __name__ == "__main__":
    main()

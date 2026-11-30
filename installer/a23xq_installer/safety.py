"""Partition-safety guard.

The installer may write to exactly two partitions: ``boot`` (the mainline boot
image) and ``userdata`` (the Linux root). Everything else on the phone is
read-only for us, and some partitions (modem calibration, IMEI, keys) can brick
the phone's radio for good if they are ever written.

Three layers, all in this file:

1. ``check_write_target(name)``: the Python-side allowlist/denylist check. Every
   plan step that writes a partition calls it while the plan is built.
2. ``GUARD_SH``: a POSIX sh function sent to the phone in front of every phone
   command. ``a23_guard boot`` finds the block device whose PARTNAME is ``boot``
   (via sysfs, not a hard-coded sdXN), refuses any other name, and sets
   ``$A23_DEV_BOOT``. Commands write only to ``"$A23_DEV_BOOT"`` or
   ``"$A23_DEV_USERDATA"``.
3. ``lint_phone_command(cmd)``: checks every phone command before it is run (and
   before it is printed in --dry-run). A write (dd of=, mkfs, mount rw,
   blockdev --setrw, redirect, tee ...) to any device that is not one of the
   guard variables is refused, as are partitioning/flashing tools.
"""

from __future__ import annotations

import re
import shlex

# The only partitions the installer may ever write.
ALLOWED_WRITE = frozenset({"boot", "userdata"})

# Partitions that must never be written, whatever the code around it says.
# Checked before the allowlist, so a future edit of ALLOWED_WRITE cannot
# re-enable any of these.
DENYLIST = frozenset({
    # radio calibration, IMEI, modem NV (named in docs/INSTALL.md)
    "modem", "efs", "sec_efs", "persist", "modemst1", "modemst2", "fsg", "fsc",
    # boot chain and TrustZone: a bad write here hard-bricks the phone
    "abl", "xbl", "xbl_config", "xbl_a", "xbl_b", "aop", "tz", "hyp", "rpm",
    "keymaster", "cmnlib", "cmnlib64", "devcfg", "qupfw", "uefisecapp",
    "imagefv", "storsec", "featenabler", "limits", "limits-cdsp", "apdp", "dpo",
    "mdtp", "mdtpsecapp", "bksecapp", "dip", "spunvm", "multiimgoem",
    # Samsung-specific
    "param", "up_param", "steady", "keydata", "keyrefuge", "keystore", "prism",
    "optics", "omr", "sec_efs", "persistent", "frp", "devinfo", "ddr", "cdt",
    "rawdump", "debug", "dqmdbg", "bota", "hdm", "btd", "pad", "logfs",
    "logdump", "questdatafv", "misc", "metadata", "carrier",
    # Android images we only ever back up
    "vbmeta", "vbmeta_system", "vendor_boot", "dtbo", "recovery", "super",
    "apnhlos", "dsp", "bluetooth", "cache",
    # whole LUNs
    "sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg",
})

# Phone-side variables set only by a23_guard.
GUARD_VARS = {"boot": "A23_DEV_BOOT", "userdata": "A23_DEV_USERDATA"}

# The mainline initramfs leaves only this partition writable (initramfs/init).
USERDATA_KERNEL_NAME = "sda35"


class UnsafeWrite(Exception):
    """Raised when something tries to write a partition it must not touch."""


def check_write_target(name: str) -> str:
    """Return ``name`` if the installer may write it, else raise UnsafeWrite."""
    if not isinstance(name, str):
        raise UnsafeWrite(f"partition name must be a string, got {name!r}")
    if name in DENYLIST or name.lower() in DENYLIST:
        raise UnsafeWrite(f"refusing to write '{name}': it is on the never-write list")
    if name not in ALLOWED_WRITE:
        raise UnsafeWrite(
            f"refusing to write '{name}': only {sorted(ALLOWED_WRITE)} may be written")
    return name


def guard_var(name: str) -> str:
    """The shell variable that holds the device path of an allowed partition."""
    return GUARD_VARS[check_write_target(name)]


# POSIX sh (works in TWRP's mksh/toybox and in busybox ash). A23_SYSFS and
# A23_GUARD_TEST exist only so the unit tests can run it against a fake sysfs.
GUARD_SH = r"""a23_guard() {
  case "$1" in boot|userdata) ;; *) echo "a23_guard: refusing to write partition '$1'" >&2; return 1 ;; esac
  _s=${A23_SYSFS:-/sys/class/block}; _n=; _c=0
  for _u in "$_s"/*/uevent; do
    grep -qx "PARTNAME=$1" "$_u" 2>/dev/null || continue
    _d=${_u%/uevent}; _n=${_d##*/}; _c=$((_c+1))
  done
  [ "$_c" = 1 ] || { echo "a23_guard: expected one '$1' partition, found $_c" >&2; return 1; }
  if [ "$1" = userdata ] && [ "$_n" != @USERDATA@ ]; then
    echo "a23_guard: userdata is $_n, but the initramfs only boots from @USERDATA@" >&2; return 1
  fi
  _t=-b; [ -n "$A23_GUARD_TEST" ] && _t=-e
  if [ $_t "/dev/block/$_n" ]; then _p=/dev/block/$_n
  elif [ $_t "/dev/$_n" ]; then _p=/dev/$_n
  else echo "a23_guard: no device node for $_n" >&2; return 1; fi
  case "$1" in boot) A23_DEV_BOOT=$_p ;; userdata) A23_DEV_USERDATA=$_p ;; esac
}""".replace("@USERDATA@", USERDATA_KERNEL_NAME)


# --- linter ------------------------------------------------------------------

_SAFE_DEV = {"/dev/null", "/dev/zero", "/dev/kmsg", "/dev/tty0", "/dev/console",
             "/dev/stdout", "/dev/stderr", "/dev/stdin", "/dev/urandom", "/dev/random"}
_BLOCKISH = re.compile(r"^/dev/(block/|disk/|sd[a-z]|mmcblk|dm-|mapper/|nvme|loop|ufs|vd[a-z]|mtd|bootdevice)")
_GUARD_REF = re.compile(r"^\$\{?(A23_DEV_BOOT|A23_DEV_USERDATA)\}?$")
_FORBIDDEN_TOOLS = {"fastboot", "heimdall", "odin", "odin4", "sgdisk", "gdisk", "sfdisk",
                    "fdisk", "parted", "wipefs", "blkdiscard", "flash_image", "flashcp",
                    "mtd", "nandwrite", "flash_eraseall"}
# Tools that modify the device they are given: only allowed on a guard variable.
_MKFS = re.compile(r"^(mkfs(\.\w+)?|mke2fs|mkswap|tune2fs|e2fsck|fsck(\.\w+)?|resize2fs|e2label)$")


def _segments(cmd: str):
    # Good enough for the commands this installer generates: split on shell
    # control operators. Quoted operators are rare in our commands and only
    # make the linter stricter, never looser.
    for seg in re.split(r"\|\||&&|;|\||\n|\(|\)", cmd):
        seg = seg.strip()
        if seg:
            yield seg


def _tokens(seg: str):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def _is_guard_ref(tok: str) -> bool:
    return bool(_GUARD_REF.match(tok))


def _dev_ok(tok: str) -> bool:
    return tok in _SAFE_DEV or _is_guard_ref(tok)


def lint_phone_command(cmd: str) -> None:
    """Raise UnsafeWrite if ``cmd`` could write a partition other than boot/userdata."""
    used_guards = set()
    for m in re.finditer(r"\ba23_guard\s+([^\s;&|)]+)", cmd):
        part = m.group(1).strip("'\"")
        check_write_target(part)
        used_guards.add(GUARD_VARS[part])
    if re.search(r"\bA23_DEV_\w+\s*=", cmd):
        raise UnsafeWrite("phone commands may not assign A23_DEV_* (only a23_guard sets them)")
    for var in set(re.findall(r"\$\{?(A23_DEV_\w+)\}?", cmd)):
        if var not in GUARD_VARS.values():
            raise UnsafeWrite(f"unknown guard variable ${var}")
        if var not in used_guards:
            raise UnsafeWrite(f"${var} is used without calling a23_guard first")

    # Redirections into device nodes.
    for m in re.finditer(r"(?<![0-9&])>>?\s*(\"?[^\s;|&)\"]+\"?)", cmd):
        target = m.group(1).strip('"')
        if target.startswith("/dev/") and not _dev_ok(target):
            raise UnsafeWrite(f"refusing redirect into {target}")
        if _is_guard_ref(target):
            continue

    for seg in _segments(cmd):
        toks = _tokens(seg)
        if not toks:
            continue
        # skip leading env assignments / wrappers
        while toks and (re.match(r"^\w+=", toks[0]) or toks[0] in ("exec", "busybox", "toybox", "nice", "ionice", "timeout", "chroot", "runuser", "sudo")):
            if toks[0] == "timeout" and len(toks) > 1:
                toks = toks[2:]
            elif toks[0] == "chroot" and len(toks) > 1:
                toks = toks[2:]
            else:
                toks = toks[1:]
        if not toks:
            continue
        prog = toks[0].rsplit("/", 1)[-1]
        args = toks[1:]
        if prog in _FORBIDDEN_TOOLS:
            raise UnsafeWrite(f"refusing to run {prog} on the phone")
        if prog == "dd":
            for a in args:
                if a.startswith("of="):
                    t = a[3:]
                    if t.startswith("/dev/") and not _dev_ok(t):
                        raise UnsafeWrite(f"refusing dd of={t}")
                    if t.startswith("$") and not _is_guard_ref(t):
                        raise UnsafeWrite(f"refusing dd to unverified target {t}")
        elif _MKFS.match(prog) or (prog == "blockdev" and "--setrw" in args):
            for a in args:
                if a.startswith("/dev/") or a.startswith("$"):
                    if not _is_guard_ref(a):
                        raise UnsafeWrite(f"refusing {prog} on {a}")
        elif prog == "mount":
            opts = ",".join(args[i + 1] for i, a in enumerate(args[:-1]) if a == "-o")
            ro = "ro" in opts.split(",") or "-r" in args
            for a in args:
                if (_BLOCKISH.match(a) or a.startswith("$A23") or a.startswith("${A23")) and not ro:
                    if not _is_guard_ref(a):
                        raise UnsafeWrite(f"refusing read-write mount of {a}")
        elif prog in ("tee", "cp", "mv", "cat", "install", "ln", "truncate", "shred", "rm"):
            for a in args:
                if _BLOCKISH.match(a) and prog != "cat":
                    raise UnsafeWrite(f"refusing {prog} with block device {a}")

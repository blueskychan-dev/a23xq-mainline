# a23xq installer

A TUI installer for mainline Linux on the Samsung Galaxy A23 5G (SM-A236E/B,
a23xq). It automates [docs/INSTALL.md](../docs/INSTALL.md): backups in TWRP, the
boot image, the root filesystem on userdata, firmware from your own phone, and
the Arch setup.

> **Status: first version, not yet tested on a phone.** Every step has been
> dry-run and unit-tested, and the telnet/nc transfer has been run against a
> real busybox telnetd. Read the plan (`--dry-run`) before you run it for real.

## Running it

```sh
# See everything it would do. Runs nothing, touches nothing (not even the phone):
installer/a23xq-install --dry-run
installer/a23xq-install --dry-run --distro generic --rootfs-file ~/void-aarch64-ROOTFS.tar.xz

# The real thing (wizard). Start with the phone in TWRP, connected over USB:
installer/a23xq-install

# NixOS, or anywhere the tools aren't installed:
nix shell nixpkgs#python3 nixpkgs#dialog nixpkgs#android-tools nixpkgs#gnupg \
  -c installer/a23xq-install
```

Non-interactive, for scripting:

```sh
installer/a23xq-install --non-interactive --distro arch --shell phosh \
  --ssh-key ~/.ssh/id_ed25519.pub --password-file ~/a23-pin --confirm ERASE
```

`installer/a23xq-install --help` lists every option. The important ones:

| Option | |
|---|---|
| `--distro arch\|generic` | Arch Linux ARM (default) or your own tarball. `--list-distros` shows the stubs too |
| `--shell phosh\|plasma` | Phosh is the default |
| `--rootfs-file F` / `--rootfs-sha256 H` | use a local tarball / pin its checksum |
| `--build-boot` | build the boot image with `scripts/mkboot.sh` instead of using `out/boot-mainline.img` |
| `--sensors` | also build and install `packages/` (slow) |
| `--no-proxy` | the phone has its own internet (no SOCKS proxy over SSH) |
| `--restart` | forget saved progress |

## What it does

The wizard asks for the distro, rootfs, shell, boot image, SSH key, options and
the `alarm` password, shows the plan, then asks you to type `ERASE`.

1. **PC**: download `ArchLinuxARM-aarch64-latest.tar.gz` and check its GPG
   signature (key `68B3537F…BDBE6A6`, the Arch Linux ARM build key), or check
   your local tarball. Check the boot image (header v2, ≤ 96 MiB), read the
   kernel release from it and find the matching modules in `out/modules*`
   (or `--modules-dir`). A mismatch stops the install.
2. **TWRP** (adb):
   - back up `boot vendor_boot dtbo vbmeta efs sec_efs persist modemst1 modemst2 fsg fsc`
     to `backup/a23-backup/` with `adb exec-out dd`, each checked against
     `sha256sum` on the phone (`SHA256SUMS` is written too). Existing verified
     backups are never overwritten;
   - with `--build-boot`: extract the stock dtb and run `scripts/mkboot.sh`;
   - firmware: read `modem apnhlos dsp super` the same way (read-only, about
     9 GB) and run `FW_IMAGES=… scripts/pull-firmware.sh`, which now also works
     from partition images. Skipped if `out/firmware` already exists;
   - read the factory Wi-Fi/BT addresses from the efs backup (never logged);
   - flash `boot`: sha256 checked locally, after `adb push`, and read back from
     the partition after `dd`. Skipped if boot already holds the image.
3. **Initramfs** (telnet 172.16.42.1, data over `nc -l` like INSTALL.md):
   format userdata (`mkfs.ext4 -L a23root`), unpack the rootfs to
   `userdata/<distro>`, kernel modules, `rootfs/` + UCM + setup files, depmod,
   write `/part/.a23root`, reboot. Every transfer is sha256-checked on the phone.
4. **Installed system** (Arch, over SSH): set the clock, pacman keyring,
   packages (internet through the PC: `ssh -R 8888` SOCKS proxy), rmtfs and
   tqftpserv, firmware, factory MACs, `scripts/arch-setup.sh`, the `alarm`
   password, optional sensor packages, services, the chosen shell, reboot.
5. **Next steps**: Wi-Fi, SSH, getting Android back.

### Resuming and logs

Progress is saved in `backup/installer/state.json` and the log in
`backup/installer/install.log` (both gitignored, like everything in `backup/`).
After a failure, fix the cause and run the installer again: finished steps are
skipped, and the phone-side steps check markers on userdata, so re-running a step
is safe. Changing the distro/shell/rootfs starts over. The log never contains the
adb serial, MAC addresses, IMEI-like numbers or the password.

## Safety

- **Only `boot` and `userdata` are ever written.** `safety.py` has an allowlist
  (`boot`, `userdata`) and a hard-coded denylist (modem, efs, sec_efs, persist,
  modemst1/2, fsg, fsc, the boot chain, …) that wins over the allowlist.
- On the phone, a `a23_guard <name>` shell function finds the partition by its
  GPT label in sysfs (not by a hard-coded `sdXN`), refuses any other name, and
  for userdata also checks that it is `sda35` (the only one the initramfs boots).
  Writes only go to the variables it sets.
- Every phone command is linted before it runs (and before it is printed in a
  dry run): `dd of=`, `mkfs`, read-write `mount`, `blockdev --setrw`,
  redirects or `tee` into a device that isn't a guard variable are refused, as are
  fastboot, heimdall and partitioning tools.
- Firmware is never shipped or downloaded: it comes from your phone's own
  partitions, read-only.

## Distros

Each distro is a small recipe in `a23xq_installer/distros/` (interface in
`base.py`): a rootfs source (URL + signature/sha256, or a local file), the
directory on userdata, an overlay, initramfs-stage steps, SSH-stage steps, the
shells it supports and its next steps.

| Distro | Status |
|---|---|
| Arch Linux ARM | **Supported**: the full INSTALL.md flow, Phosh or Plasma Mobile |
| Generic tarball | **Works**: unpacks any aarch64 `.tar.*`, adds modules, firmware, `rootfs/` and UCM. No users, services or shell setup: the `a23xq-*` units are systemd units |
| postmarketOS | Stub: needs `device-samsung-a23xq`, `linux-samsung-a23xq` and `firmware-samsung-a23xq` in pmaports (see `stubs.py`) |
| NixOS | Stub: needs a device module (mobile-nixos style) |
| Void | Stub: needs runit services and a setup script |
| Manjaro ARM | Stub: close to Arch, needs a rootfs source and different defaults |

## Why Python + dialog

- **Python 3, standard library only.** The installer is mostly orchestration with
  checks (sha256, retries, resumable state, a telnet client, tar streams), which
  is fragile in shell. No pip packages means nothing to install: every distro
  has `python3`, and on NixOS `nix shell nixpkgs#python3` is enough.
- **`dialog` or `whiptail` for the screens**, with plain prompts as a fallback
  (`--plain`, or automatically without a terminal). Both are tiny C programs in
  every distro (nixpkgs: `dialog`, `newt`). A full TUI framework such as
  textual would add a dependency tree for a linear wizard.
- The dry run and the tests use the same code path as the real run, with the
  commands printed instead of executed.

## Tests

```sh
cd installer && python3 -m unittest discover -s tests -v
```

- `test_safety.py`: the guard refuses everything except boot/userdata (Python
  checks, the linter, and the real `a23_guard` shell function against a fake sysfs).
- `test_plan.py`: dry-run plans of the Arch (Phosh, Plasma, options, build-boot)
  and generic flows: step order, key commands, writes only through the guard,
  no secrets in the output, and no subprocess, socket or file write during a dry run.
- `test_transport.py`: the telnet client against a fake telnetd on localhost.

## Layout

| File | |
|---|---|
| `a23xq-install` | launcher |
| `a23xq_installer/cli.py` | options, wizard, safety screen |
| `a23xq_installer/flows.py` | the plan: PC, TWRP and initramfs steps |
| `a23xq_installer/distros/` | distro recipes |
| `a23xq_installer/engine.py` | steps, actions, dry run, resumable state |
| `a23xq_installer/transport.py` | adb, telnet, ssh |
| `a23xq_installer/safety.py` | partition guard |
| `a23xq_installer/log.py` | log with redaction |
| `a23xq_installer/ui.py` | dialog/whiptail/plain front ends |

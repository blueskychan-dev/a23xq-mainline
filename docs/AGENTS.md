# Shared brief for helper agents (a23xq mainline port)

Device: Samsung Galaxy A23 5G, SM-A236E, codename a23xq, SoC Qualcomm SM6375 (Snapdragon 695,
downstream codename holi/blair). The phone now boots mainline Linux 7.4-rc4 and Arch/Alpine
userspace. You are drafting kernel support for one hardware area. The lead engineer tests on the
real phone and merges; you cannot touch the phone.

## Where things are
- Project notes: ~/Development/a23xq-mainline/PLAN.md, docs/SURVEY.md (hardware survey, boot tests)
- Stock device tree (decompiled from the running Samsung kernel, phandles are numeric):
  ~/Development/a23xq-mainline/docs/a23xq-stock.dts  (resolve a phandle with `grep -n "phandle = <0xNN>;"`)
- Stock dmesg / hardware info: ~/Development/a23xq-mainline/docs/dmesg.txt, hardware.txt, firmware-list.txt
- Mainline boot log: ~/Development/a23xq-mainline/docs/dmesg-mainline-first-boot.txt
- Samsung downstream kernel source (msm-5.4, reference for drivers/init sequences):
  ~/Development/wonderful-kernel-a23xq   (read-only reference; do not modify)
- Mainline kernel: your git worktree of ~/Development/linux-mainline, branch based on `a23xq`.
  Board dts: arch/arm64/boot/dts/qcom/sm6375-samsung-a23xq.dts, SoC: sm6375.dtsi
- Stock firmware blobs copied from the phone: ~/Development/a23xq-mainline/backup/firmware/ (do not commit them)

## Building (compile-check your work)
Toolchain via nix; the helper is ~/Development/build-a23xq.env. Use your OWN output dir:
    nix shell nixpkgs#llvmPackages.clang-unwrapped nixpkgs#llvmPackages.bintools-unwrapped nixpkgs#lld \
      nixpkgs#flex nixpkgs#bison nixpkgs#bc nixpkgs#gnumake nixpkgs#perl nixpkgs#python3 nixpkgs#gcc nixpkgs#binutils \
      -c bash -c 'cd <your worktree> && source ~/Development/build-a23xq.env && \
         cp ~/Development/build-a23xq/.config <outdir>/.config && \
         kmake O=<outdir> olddefconfig && kmake O=<outdir> qcom/sm6375-samsung-a23xq.dtb <path/to/file.o>'
(`kmake` passes O=../build-a23xq first; your later O= overrides it. Never build into ~/Development/build-a23xq.)
Make new drivers built-in (=y) in a config fragment file you create: <worktree>/a23xq-<area>.config
(one CONFIG_FOO=y per line). The lead merges fragments.

## Rules
- Mainline style: checkpatch-clean where practical, SPDX headers, DT bindings consistent with existing ones.
- Values (GPIOs, regulators, I2C addresses, timings, init sequences) must come from the stock DT or the
  downstream source; cite where each came from in comments or your report. Never guess a voltage.
- Safety: nothing may write to UFS partitions other than userdata. Never enable a regulator range
  outside what the stock DT allows. Don't enable charging current changes beyond stock defaults.
- Commit in your worktree with: git commit --author="Phapoom Saksri <hello@mindhas403.dev>"
  and env GIT_COMMITTER_NAME="Phapoom Saksri" GIT_COMMITTER_EMAIL="hello@mindhas403.dev".
  Plain, mainline-style subject lines ("Input: ...", "arm64: dts: qcom: ..."). NO Co-Authored-By or
  any AI attribution lines.
- Final report: what you added (files, commits), what it needs at runtime (firmware file names and
  install paths, userspace daemons), how the lead should test it on the phone (exact commands and what
  output means success), and open risks/unknowns. Be honest about anything untested or guessed.

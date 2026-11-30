# Audio notes

## ADSP restart (subsystem restart) does not bring audio back

If the ADSP crashes, remoteproc restarts it and the APR services come back.
Audio stays broken until a reboot. `a23xq-adsp-watch` shows a notification
when this happens.

What happens (tested 2026-11-30 by writing `2` to
`/sys/kernel/debug/remoteproc/remoteproc1/crash`):

1. The ADSP comes back up and `q6afe` re-registers. There are two
   `AFE set params failed -22` errors (clock votes).
2. The LPASS macros and SoundWire masters were reset with the ADSP, because
   LPASS is clocked through it. Their drivers keep their old state:
   `swrm_wait_for_wr_fifo_avail err write overflow`, and the WCD937x
   (`sdw:3:0:0217:010a:00:3`) gives `Failed to write config 3474: -61` /
   `Failed to sync masks`.
3. Sometimes the card fails to instantiate (`-61`). When it does come up,
   every capture or playback gets `DPN_PortCtrl register write failed`, and
   PipeWire only sees `auto_null`.

Why a userspace re-probe does not work:

- `rx_macro`, `tx_macro`, `va_macro` and `wcd937x_codec` set
  `suppress_bind_attrs`. A sysfs unbind gives `Permission denied`.
- Unloading the modules does not work either:
  - The macros stay referenced, so `snd_soc_lpass_va_macro` is still in use.
  - Reloading `soundwire_qcom` oopses in `irq_find_matching_fwspec()` from
    `qcom_swrm_probe()` -> `of_irq_get()`. It walks a stale IRQ domain;
    `wcd937x` probably does not remove its IRQ domain on unbind.

A proper fix needs kernel work:

- Handle ADSP restart (PDR/SSR) in the LPASS macros and `soundwire-qcom`: re-init
  the hardware and re-enumerate the bus.
- Or make the stack cleanly re-probeable:
  - Fix the `wcd937x` IRQ domain teardown.
  - Drop `suppress_bind_attrs` where it is safe.
  - Re-probe the card from a PDR notifier.

Known ADSP crash causes that are already avoided:

- The sensor process (SSC) asserts when hexagonrpcd can't write its registry.
  Fixed by serving the registry without the JSON configs.
- The sensor process asserts when hexagonrpcd is frozen in s2idle. Fixed by
  stopping it for suspend.

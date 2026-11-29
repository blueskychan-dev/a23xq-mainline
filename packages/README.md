# Packages (Arch Linux ARM PKGBUILDs)

Sensor stack for the ADSP sensor core (accelerometer, gyro, magnetometer):

| Package | What |
|---|---|
| `hexagonrpcd` | FastRPC file server for the DSP. Patched to serve Samsung's `sns_reg_version` and `/sys/class/sensors/ssc_core/ssc_hw_rev` (board revision) |
| `libssc` | Client library for the sensor core |
| `iio-sensor-proxy-ssc` | iio-sensor-proxy built with SSC support (replaces `iio-sensor-proxy`) |

Build on the phone (or in an aarch64 chroot) in this order, installing `libssc` before
building `iio-sensor-proxy-ssc`:

```sh
for p in hexagonrpcd libssc iio-sensor-proxy-ssc; do (cd $p && makepkg -si); done
```

The DSP files themselves come from `scripts/pull-firmware.sh` (`out/hexagonfs`, copy it to `/`).

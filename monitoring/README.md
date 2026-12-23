# Raspberry Pi Metrics Exporter

The tracked monitoring configuration exposes Raspberry Pi and robot-container metrics for an external Prometheus server.

## Start node_exporter

From the repository root:

```bash
docker compose -f monitoring/rpi/docker-compose.exporters.yaml up -d
```

`node_exporter` listens on host port `9100` and reads custom metrics from `monitoring/textfile`.

## Start the custom metrics writer

The writer publishes Raspberry Pi temperature, throttling state, ARM clock, Docker resource usage and top-process metrics.

For a foreground test:

```bash
TEXTFILE_DIR="$PWD/monitoring/textfile" \
  monitoring/rpi/scripts/write_rpi_metrics.sh --once
```

The tracked systemd unit assumes the repository is installed at `/home/raspberry/robot-stack`. If that is the deployed path:

```bash
sudo cp monitoring/rpi/systemd/rpi-robot-metrics.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rpi-robot-metrics.service
```

Verify the exporter locally:

```bash
curl http://127.0.0.1:9100/metrics
```

## Overheating protection

```bash
sudo monitoring/rpi/scripts/thermal_guard.sh install
journalctl -u rpi-thermal-guard
```

This host service powers the Raspberry Pi off when the CPU stays at 85 °C or more for 60 seconds, in robot mode as well, and requests a wake-up one hour later through the Pi 5 clock. Change the limits in `/etc/default/rpi-thermal-guard` (`THERMAL_LIMIT_C`, `THERMAL_HOLD_S`, `THERMAL_WAKE_AFTER_S`; `0` keeps it off), then restart the service.

Test the wake-up while you are next to the Pi. This powers it off immediately, and it should return after 3 minutes:

```bash
sudo rpi-thermal-guard test
```

If it stays off, run `sudo rpi-eeprom-config --edit`, set `POWER_OFF_ON_HALT=1` and `WAKE_ON_GPIO=0`, reboot and test again.

Prometheus and dashboard configuration are intentionally not stored in this repository.

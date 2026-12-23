#!/usr/bin/env bash
# Powers the Raspberry Pi off when it stays too hot, and asks the Pi 5 clock to
# switch it back on after it has cooled down. Installed as a host service:
#
#   sudo monitoring/rpi/scripts/thermal_guard.sh install
#   sudo rpi-thermal-guard test    # powers off NOW, should return in 3 minutes
#
# The Pi already slows itself down between 80 and 85 C, so staying at the limit
# means that cooling has failed, not that the Pi is merely busy.
set -euo pipefail

LIMIT_C="${THERMAL_LIMIT_C:-85}"
WARN_C="${THERMAL_WARN_C:-80}"
HOLD_S="${THERMAL_HOLD_S:-60}"
INTERVAL_S="${THERMAL_INTERVAL_S:-5}"
WAKE_AFTER_S="${THERMAL_WAKE_AFTER_S:-3600}" # 0 keeps the Pi off
SYS="${THERMAL_SYS:-/sys}"
INSTALLED=/usr/local/sbin/rpi-thermal-guard

read_millic() {
	local zone value
	for zone in "$SYS"/class/thermal/thermal_zone*; do
		if [ "$(cat "$zone/type" 2>/dev/null)" = cpu-thermal ]; then
			value="$(cat "$zone/temp" 2>/dev/null)" || return 1
			[[ "$value" =~ ^[0-9]+$ ]] || return 1
			echo "$value"
			return 0
		fi
	done
	return 1
}

power_off() {
	local wake_after="$1" alarm="$SYS/class/rtc/rtc0/wakealarm"
	if [ "$wake_after" -gt 0 ]; then
		if echo 0 >"$alarm" && echo "+$wake_after" >"$alarm"; then
			echo "Wake-up requested in ${wake_after}s."
		else
			echo "WARN: could not set the wake-up alarm; the Pi will stay off."
		fi 2>/dev/null
	fi
	sync
	systemctl poweroff
}

watch() {
	local millic hot_since="" warned=0 blind=0
	echo "Watching: power off at ${LIMIT_C}C held for ${HOLD_S}s."
	while true; do
		if ! millic="$(read_millic)"; then
			# Never power off without a reading.
			[ "$blind" = 1 ] || echo "WARN: cannot read the CPU temperature; protection is inactive."
			blind=1 hot_since=""
		else
			[ "$blind" = 0 ] || echo "CPU temperature is readable again."
			blind=0
			if ((millic >= WARN_C * 1000)); then
				[ "$warned" = 1 ] || echo "WARN: CPU is at $((millic / 1000))C."
				warned=1
			elif ((millic < (WARN_C - 5) * 1000)); then
				warned=0
			fi
			if ((millic < LIMIT_C * 1000)); then
				hot_since=""
			elif [ -z "$hot_since" ]; then
				hot_since=$SECONDS
			elif ((SECONDS - hot_since >= HOLD_S)); then
				echo "CRITICAL: CPU at $((millic / 1000))C for ${HOLD_S}s, powering off."
				power_off "$WAKE_AFTER_S" || echo "ERROR: power off failed, trying again."
			fi
		fi
		sleep "$INTERVAL_S"
	done
}

install_service() {
	local here
	here="$(cd "$(dirname "$0")" && pwd)"
	if ! read_millic >/dev/null; then
		echo "ERROR: no cpu-thermal sensor found; is this the Raspberry Pi?" >&2
		exit 1
	fi
	install -o root -g root -m 755 "$here/thermal_guard.sh" "$INSTALLED"
	install -o root -g root -m 644 "$here/../systemd/rpi-thermal-guard.service" /etc/systemd/system/
	systemctl daemon-reload
	systemctl enable rpi-thermal-guard.service
	systemctl restart rpi-thermal-guard.service
	echo "Installed. CPU is at $(($(read_millic) / 1000))C, limit ${LIMIT_C}C."
}

case "${1:-}" in
watch) watch ;;
install) install_service ;;
test) power_off 180 ;;
*)
	echo "Usage: $0 install|watch|test" >&2
	exit 2
	;;
esac

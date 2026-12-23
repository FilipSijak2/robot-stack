#!/usr/bin/env bash
# Switches the Raspberry Pi between robot mode and aquarium monitoring.
# Usage: scripts/aquarium_mode.sh on|off|status
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

aquarium() {
	local env_args=()
	[ -f .env ] && env_args=(--env-file .env)
	# -p wins over COMPOSE_PROJECT_NAME from the robot's .env.
	docker compose -p aquarium "${env_args[@]}" -f aquarium/docker-compose.yaml "$@"
}

health() {
	docker inspect -f '{{.State.Health.Status}}' aquarium_cam 2>/dev/null || true
}

case "${1:-}" in
on)
	# Build first: if it fails, the robot stack is left as it was.
	aquarium build
	# "down", not "stop": stopped containers with restart: always come back
	# after a power cut and would take the camera and enable the motor driver.
	docker compose down
	aquarium up -d
	echo "Waiting for the camera..."
	for _ in $(seq 1 45); do
		if [ "$(health)" = healthy ]; then
			ip="$(tailscale ip -4 2>/dev/null | head -n1 || true)"
			port="$(aquarium port aquarium_cam 8090 | head -n1)"
			echo "Aquarium camera is running: http://${ip:-<pi-ip>}:${port##*:}"
			exit 0
		fi
		sleep 2
	done
	echo "ERROR: no picture from the camera yet. Recent log:" >&2
	aquarium logs --tail 20 >&2
	exit 1
	;;
off)
	aquarium down
	docker compose up -d
	;;
status)
	aquarium ps
	;;
*)
	echo "Usage: $0 on|off|status" >&2
	exit 2
	;;
esac

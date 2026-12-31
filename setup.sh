#!/usr/bin/env bash
# Run as root on the server. Safe to run again: that is also how to update.
#   ./setup.sh            install or update
#   ./setup.sh my.domain  use a domain (point both my.domain and app.my.domain at this server)
set -euo pipefail
cd "$(dirname "$0")"
[ "$(id -u)" -eq 0 ] || { echo "Run this as root (or with sudo)." >&2; exit 1; }

if ! docker compose version >/dev/null 2>&1; then
  echo "Installing Docker..."
  command -v curl >/dev/null || { apt-get update -q && apt-get install -yq curl; }
  curl -fsSL https://get.docker.com | sh
fi

# The first time, ask for what only you know and make the passwords. Later runs keep them.
ask() { local answer="${!1:-}"; [ -n "$answer" ] || read -rp "$2" answer; printf -v "$1" %s "${answer:-$3}"; }
if [ ! -f .env ]; then
  ask NOTES_REPO "Private GitHub repository for your notes (owner/name): " ""
  [[ "$NOTES_REPO" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || { echo "That should look like owner/name." >&2; exit 1; }
  ask HOME_TZ "Your time zone [America/New_York]: " America/New_York
  [ -f "/usr/share/zoneinfo/$HOME_TZ" ] || { echo "$HOME_TZ is not a time zone name, such as Europe/Paris." >&2; exit 1; }
  ip="$(curl -4fsS https://api.ipify.org)"
  pass="$(openssl rand -hex 12)"
  printf 'me:%s\n' "$(printf '%s' "$pass" | openssl passwd -6 -stdin)" > config/users
  (umask 077; printf 'SITE=%s\nCAL_USER=me\nCAL_PASSWORD=%s\nNOTES_REMOTE=git@github.com:%s.git\nHOME_TZ=%s\n' "${ip//./-}.sslip.io" "$pass" "${NOTES_REPO%.git}" "$HOME_TZ" > .env)
fi
grep -q '^APP_PASSWORD=' .env || echo "APP_PASSWORD=$(openssl rand -hex 12)" >> .env
[ -z "${1:-}" ] || sed -i "s|^SITE=.*|SITE=$1|" .env
chmod 600 .env; chmod 644 config/users
[ -f config/calendars.txt ] || echo '# One calendar per line: Name  https://private-ical-link' > config/calendars.txt

# A key that can reach only the notes repository
mkdir -p keys
[ -f keys/notes ] || ssh-keygen -q -t ed25519 -N '' -C chronicle -f keys/notes
[ -s keys/known_hosts ] || curl -fsS https://api.github.com/meta | python3 -c 'import json,sys
for k in json.load(sys.stdin)["ssh_keys"]: print("github.com", k)' > keys/known_hosts
chown -R 1000:1000 keys config/calendars.txt; chmod 700 keys; chmod 600 keys/notes config/calendars.txt
. ./.env

docker compose build -q app
docker compose up -d --remove-orphans
docker compose restart caddy >/dev/null 2>&1  # reads a changed Caddyfile

for url in "https://$SITE/.well-known/caldav" "https://app.$SITE/healthz"; do
  echo "Waiting for $url ..."
  ready=
  for _ in $(seq 40); do curl -fsS -o /dev/null "$url" 2>/dev/null && { ready=1; break; }; sleep 3; done
  [ -n "$ready" ] || { echo "Not reachable over HTTPS yet. See: docker compose logs caddy app" >&2; exit 1; }
done
exec ./chronicle info

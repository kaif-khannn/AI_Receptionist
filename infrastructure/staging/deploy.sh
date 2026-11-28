#!/usr/bin/env bash
# Deploys one API image to the staging server, rolling back if it fails its health check.
# Runs ON the server as the deploy user, called by .github/workflows/deploy-staging.yml:
#
#   ./deploy.sh ghcr.io/OWNER/REPO/api:sha-abc123
#
# Registry login is done by the caller just before this runs (short-lived token).
set -euo pipefail

cd "$(dirname "$0")"

new_image="${1:?usage: deploy.sh <image reference>}"
health_url="http://127.0.0.1:8000/health/ready"   # checked inside the api container
compose=(docker compose --env-file .env --env-file image.env)

previous_image=""
if [[ -f image.env ]]; then
  previous_image="$(sed -n 's/^API_IMAGE=//p' image.env)"
fi

wait_healthy() {
  # Up to ~90 s: the API checks the database (Neon may be waking up) before it is ready.
  for _ in $(seq 1 30); do
    if "${compose[@]}" exec -T api python -c \
        "import urllib.request; urllib.request.urlopen('$health_url', timeout=2)" \
        >/dev/null 2>&1; then
      return 0
    fi
    sleep 3
  done
  return 1
}

echo "Deploying $new_image"
docker pull "$new_image"
echo "API_IMAGE=$new_image" > image.env
"${compose[@]}" up -d --remove-orphans

if wait_healthy; then
  echo "Healthy: $new_image"
  # Keep only the current and previous api images (the previous one is the rollback).
  docker images --format '{{.Repository}}:{{.Tag}}' "${new_image%:*}" \
    | grep -vxF -e "$new_image" -e "$previous_image" \
    | xargs -r docker rmi >/dev/null || true
  docker image prune -f >/dev/null
  exit 0
fi

echo "Health check FAILED for $new_image" >&2
"${compose[@]}" logs --tail 50 api >&2 || true

if [[ -n "$previous_image" ]]; then
  echo "Rolling back to $previous_image" >&2
  echo "API_IMAGE=$previous_image" > image.env
  "${compose[@]}" up -d --remove-orphans
  wait_healthy && echo "Rollback healthy" >&2 || echo "Rollback ALSO unhealthy" >&2
fi
exit 1

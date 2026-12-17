#!/usr/bin/env bash
# Run as ubuntu; SSM must invoke this script using sudo -u ubuntu -H.
set -Eeuo pipefail
umask 077

die() { echo "ERROR: $*" >&2; exit 1; }
[[ "$(id -un)" == ubuntu ]] || die "Run as ubuntu."
target="${1:-}"
mode="${2:-}"
[[ "$target" =~ ^[0-9a-f]{40}$ ]] || die "Supply an exact 40-character commit SHA."
[[ -z "$mode" || "$mode" == "--check" ]] || die "Unknown mode."
[[ $# -le 2 ]] || die "Too many arguments."

cd /home/ubuntu/devops-project
exec 9>/home/ubuntu/.ironpulse-deploy.lock
flock -n 9 || die "A deployment is already in progress."
sudo -n true || die "Passwordless sudo is required for Docker."

compose() {
  sudo -n docker compose -p ironpulse \
    -f docker-compose.yml -f docker-compose.ec2.yml -f compose.restart.yml "$@"
}

health() {
  curl -fsS --max-time 15 http://127.0.0.1:8000/ready >/dev/null || return 1
  curl -fsS --max-time 15 http://127.0.0.1:3000/ >/dev/null || return 1
  curl -fsS --max-time 15 https://ironpulse-demo.duckdns.org/api/demo/session >/dev/null || return 1
  [[ "$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' \
    https://ironpulse-demo.duckdns.org/api/members)" == 401 ]]
}

[[ -z "$(git status --porcelain --untracked-files=no)" ]] || die "Tracked files have local changes."
[[ -f .env && -f compose.restart.yml ]] || die "Production configuration missing."
[[ -z "$(git ls-files -- .env compose.restart.yml)" ]] || die "Production files must not be tracked."
previous="$(git rev-parse HEAD)"
previous_branch="$(git branch --show-current)"

git fetch --no-tags origin main
git cat-file -e "${target}^{commit}" || die "Commit not found."
[[ "$(git rev-parse "${target}^{commit}")" == "$target" ]] || die "Not a commit SHA."
git merge-base --is-ancestor "$target" origin/main || die "Commit is not on origin/main."
git merge-base --is-ancestor "$previous" "$target" || die "Older or divergent commit."
[[ -z "$(git ls-tree -r --name-only "$target" -- .env compose.restart.yml)" ]] \
  || die "Target tracks production-only files."

# Schema and infrastructure changes need an explicit deployment procedure.
git diff --quiet "$previous" "$target" -- \
  docker-compose.yml docker-compose.ec2.yml compose.restart.yml \
  deploy/nginx backend/alembic backend/alembic.ini backend/docker-entrypoint.sh backend/entrypoint.sh \
  || die "Migration, Compose, Nginx or entrypoint changes require manual review."

compose config --quiet
health || die "Current application is not healthy; refusing deployment."

backend_id="$(compose ps -q backend)"
frontend_id="$(compose ps -q frontend)"
postgres_id="$(compose ps -q postgres)"
[[ -n "$backend_id" && -n "$frontend_id" && -n "$postgres_id" ]] || die "Expected containers missing."
for id in "$backend_id" "$frontend_id" "$postgres_id"; do
  [[ "$(sudo -n docker inspect --format '{{.State.Health.Status}}' "$id")" == healthy ]] \
    || die "Container not healthy: $id"
done

old_backend="$(sudo -n docker inspect --format '{{.Image}}' "$backend_id")"
old_frontend="$(sudo -n docker inspect --format '{{.Image}}' "$frontend_id")"

# Assert the image tags match the deployed service names before relying on them.
[[ "$(sudo -n docker inspect --format '{{.Config.Image}}' "$backend_id")" == ironpulse-backend:local ]] \
  || die "Unexpected backend image tag."
[[ "$(sudo -n docker inspect --format '{{.Config.Image}}' "$frontend_id")" == ironpulse-frontend:local ]] \
  || die "Unexpected frontend image tag."

echo "Current commit: $previous"
echo "Requested commit: $target"
if [[ "$mode" == --check ]]; then
  echo "Preflight passed; no containers or checkout changed."
  exit 0
fi

# Pin both currently-running images before replacing the local build tags.
sudo -n docker image tag "$old_backend" ironpulse-backend:rollback
sudo -n docker image tag "$old_frontend" ironpulse-frontend:rollback

cutover_started=0
rollback() {
  rc=$?
  trap - EXIT INT TERM
  [[ "$rc" -ne 0 ]] || exit 0
  echo "Deployment failed; restoring previous checkout and image tags." >&2
  set +e
  if [[ "$previous_branch" == main && "$(git rev-parse main)" == "$previous" ]]; then
    git checkout --no-overwrite-ignore main
  else
    git checkout --detach --no-overwrite-ignore "$previous"
  fi
  git_rc=$?
  sudo -n docker image tag ironpulse-backend:rollback ironpulse-backend:local
  backend_rc=$?
  sudo -n docker image tag ironpulse-frontend:rollback ironpulse-frontend:local
  frontend_rc=$?
  if [[ "$git_rc" -ne 0 || "$backend_rc" -ne 0 || "$frontend_rc" -ne 0 ]]; then
    echo "ROLLBACK FAILED: checkout or image restoration failed. Manual intervention required." >&2
    exit 1
  fi
  if [[ "$cutover_started" == 1 ]]; then
    compose up -d --no-deps --no-build --pull never --force-recreate --wait --wait-timeout 180 backend frontend \
      || { echo "ROLLBACK FAILED: containers did not recover." >&2; exit 1; }
  fi
  health || { echo "ROLLBACK FAILED: health checks failed." >&2; exit 1; }
  echo "Rollback healthy. Deployment still marked failed." >&2
  exit "$rc"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Detached HEAD deliberately pins the checkout to the CI-approved commit.
git checkout --detach --no-overwrite-ignore "$target"
compose config --quiet
# Sequential builds reduce memory pressure on the small EC2 instance.
compose build backend
compose build frontend
cutover_started=1
compose up -d --no-deps --no-build --pull never --wait --wait-timeout 180 backend frontend
[[ "$(compose ps -q postgres)" == "$postgres_id" ]] || die "Unexpected database container change."
health || die "Post-deployment health checks failed."

trap - EXIT INT TERM
echo "Deployment successful: $target"

cd "d:/Personal/do_an/internship/AliBot"
set -u
fail() { echo "FAIL: $*"; docker logs web-ci 2>&1 | tail -20; docker rm -f web-ci > /dev/null 2>&1; docker volume rm -f alibot_ci > /dev/null 2>&1; exit 1; }
echo "## docker $(docker info --format '{{.ServerVersion}}')"
CREATED_ENV=0; [ -f .env ] || { touch .env; CREATED_ENV=1; }
docker compose config --quiet && docker compose --profile tools config --quiet && echo "compose config ok" || fail "compose config"
[ "$CREATED_ENV" = 1 ] && rm -f .env
echo "## build"
docker build -q -t alibot:latest . > docker_build.log 2>&1 || { tail -20 docker_build.log; fail "build"; }
echo "build ok: $(tail -1 docker_build.log)"
docker rm -f web-ci > /dev/null 2>&1
docker run -d --name web-ci -p 127.0.0.1:18080:8080 --read-only --tmpfs /tmp \
  -v alibot_ci:/data -e FLASK_SECRET_KEY=ci-secret alibot:latest > /dev/null || fail "run"
echo "## wait for HEALTHCHECK"
status=none
for i in $(seq 1 40); do
  status=$(docker inspect --format '{{.State.Health.Status}}' web-ci)
  [ "$status" = healthy ] && break
  [ "$status" = unhealthy ] && break
  sleep 3
done
echo "health=$status after ~$((i*3))s"; [ "$status" = healthy ] || fail "not healthy"
echo "## smoke"
curl -fsS http://127.0.0.1:18080/healthz | grep -q '"status":"ok"' && echo "healthz ok" || fail healthz
curl -fsS -o /dev/null http://127.0.0.1:18080/ && echo "landing 200" || fail landing
curl -fsS -o /dev/null http://127.0.0.1:18080/admin/login && echo "admin login 200" || fail adminlogin
curl -sSI http://127.0.0.1:18080/ | grep -qi '^x-content-type-options: nosniff' && echo "security headers ok" || fail headers
[ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18080/admin)" = 302 ] && echo "admin requires login" || fail "admin auth"
[ "$(docker exec web-ci id -u)" = 10001 ] && echo "runs as uid 10001" || fail uid
docker exec web-ci sh -c 'tr "\0" " " < /proc/1/cmdline' | grep -q gunicorn && echo "pid 1 is gunicorn" || fail gunicorn
echo "## backup drill"
docker exec web-ci python src/db_backup.py backup --dest /tmp/backups | head -1 || fail backup
FILE=$(docker exec web-ci sh -c 'ls /tmp/backups/alibot-*.sqlite3 | tail -1')
docker exec web-ci python src/db_backup.py verify "$FILE" | head -1 || fail verify
docker exec web-ci python src/db_backup.py --db /tmp/restored.sqlite3 restore "$FILE" --dest /tmp/backups --yes | head -1 || fail restore
docker rm -f web-ci > /dev/null; docker volume rm -f alibot_ci > /dev/null
echo DOCKER_CI_PASS

#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

site=component-trade.localhost
state_dir=${COMPONENT_STATE_DIR:-.state}
compose=(docker compose --env-file .env -f compose.yaml)
bench_once=("${compose[@]}" run --pull never --rm --no-deps bench bench)

if [[ ! -f .env ]]; then
    source_bench=${1:?首次启动请传入包含 Frappe、ERPNext 静态资源和 Linux env 的本地 Bench 目录}
    for entry in env/bin/python apps/frappe apps/erpnext/erpnext/public/dist sites/assets; do
        [[ -e "$source_bench/$entry" || -L "$source_bench/$entry" ]] || { echo "缺少 $source_bench/$entry" >&2; exit 1; }
    done
    source_bench=$(cd "$source_bench" && pwd -P)
    (
        umask 077
        set -C
        {
            printf 'SOURCE_BENCH=%s\n' "$source_bench"
            printf 'COMPONENT_DB_PASSWORD=%s\n' "$(openssl rand -hex 24)"
            printf 'COMPONENT_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 24)"
        } > .env
    )
fi

mkdir -p "$state_dir/sites" "$state_dir/logs" "$state_dir/config/pids"
if [[ ! -e "$state_dir/config/lab-password" ]]; then
    lab_password=$(sed -n 's/^COMPONENT_ADMIN_PASSWORD=//p' .env)
    : "${lab_password:?dev/.env 缺少 COMPONENT_ADMIN_PASSWORD}"
    (umask 077; set -C; printf '%s\n' "$lab_password" > "$state_dir/config/lab-password")
fi
apps=(erpnext china_finance custom_filters deeplinkerp_branding draft_notifications component_trade)
printf '%s\n' frappe "${apps[@]}" > "$state_dir/sites/apps.txt"
source_bench=$(sed -n 's/^SOURCE_BENCH=//p' .env)
python3 prepare_upstream.py "$source_bench" --state-dir "$state_dir"
if [[ ! -e "$state_dir/sites/common_site_config.json" ]]; then
    cat > "$state_dir/sites/common_site_config.json" <<'JSON'
{
  "db_host": "db",
  "db_port": 3306,
  "redis_cache": "redis://redis:6379/0",
  "redis_queue": "redis://redis:6379/1",
  "redis_socketio": "redis://redis:6379/2"
}
JSON
fi

"${compose[@]}" up --pull never -d --wait db redis
"${compose[@]}" run --pull never --rm -T --no-deps bench node - < build_upstream_frontend.cjs
"${compose[@]}" exec -T redis redis-cli DEL assets_json >/dev/null
if [[ ! -f "$state_dir/sites/$site/site_config.json" ]]; then
    "${bench_once[@]}" new-site "$site" --db-host db \
        --mariadb-user-host-login-scope '%' --set-default \
        --db-root-password "$(sed -n 's/^COMPONENT_DB_PASSWORD=//p' .env)" \
        --admin-password "$(sed -n 's/^COMPONENT_ADMIN_PASSWORD=//p' .env)"
fi
# Frappe caches the module list across runs. Clear it after changing apps.txt
# so install-app imports every new DocType before enabling document hooks.
"${bench_once[@]}" --site "$site" clear-cache
"${bench_once[@]}" --site "$site" install-app "${apps[@]}"
"${bench_once[@]}" --site "$site" migrate --skip-search-index
for setting in allow_tests disable_async; do
    "${bench_once[@]}" --site "$site" set-config "$setting" 1 --parse
done
"${bench_once[@]}" --site "$site" enable-scheduler
"${compose[@]}" up --pull never -d --wait mail
"${compose[@]}" up --pull never --no-deps --force-recreate -d --wait --wait-timeout 90 bench worker scheduler

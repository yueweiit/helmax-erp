#!/usr/bin/env bash
# Linux deployment tool for a dedicated MariaDB instance and an associated Frappe site.
set -euo pipefail
umask 077

action=${1:---plan}
if [[ $action == --plan ]]; then
    day=${2:-$(date +%F)}
elif [[ $action == --run && $# -eq 1 ]]; then
    day=$(date +%F)
else
    echo '用法：backup-policy.sh --plan [YYYY-MM-DD] 或 --run' >&2
    exit 2
fi
[[ $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || exit 2
weekday=$(date -d "$day" +%u)
kind=incremental
[[ $weekday == 7 ]] && kind=full
printf '%s %s\n' "$day" "$kind"
[[ $action == --run ]] || exit 0

: "${TRADE_BACKUP_ROOT:?请指定专用备份卷}"
: "${TRADE_SITE_PATH:?请指定 Frappe 站点目录}"
: "${TRADE_DATABASE_PATH:?请指定此专用 MariaDB 实例的数据目录}"
: "${TRADE_DATABASE_CNF:?请指定该实例的备份用户配置文件}"
root=$(realpath -e "$TRADE_BACKUP_ROOT")
site=$(realpath -e "$TRADE_SITE_PATH")
database=$(realpath -e "$TRADE_DATABASE_PATH")
defaults=$(realpath -e "$TRADE_DATABASE_CNF")
[[ -d $root && -f $site/site_config.json && -d $database/mysql && -r $defaults ]]
case "$root/" in "$site/"*|"$database/"*) echo '目标卷须独立于备份来源。' >&2; exit 1;; esac
exec 9>"$root/.component-trade.lock"
flock -x 9
dest="$root/$day"
if [[ -f "$dest/complete" ]]; then exit 0; fi
[[ ! -e $dest ]] || { echo '当天目标尚未完整，请核查存储。' >&2; exit 1; }
args=(--defaults-file="$defaults" --backup --datadir="$database")
if [[ $kind == incremental ]]; then
    parent=$(date -d "$day - 1 day" +%F)
    [[ -f "$root/$parent/complete" && -s "$root/$parent/files.snar" && ( -s "$root/$parent/database/xtrabackup_checkpoints" || -s "$root/$parent/database/mariadb_backup_checkpoints" ) ]] ||
        { echo "缺少前一日完整链节点 $parent" >&2; exit 1; }
    args+=(--incremental-basedir="$root/$parent/database")
fi
work=$(mktemp -d "$root/.partial-$day-XXXXXX")
# A failed run stays clearly marked as partial and is never used as a parent.
if [[ $kind == incremental ]]; then cp -- "$root/$parent/files.snar" "$work/files.snar"; fi
mariadb-backup "${args[@]}" --target-dir="$work/database"
tar --create --gzip --file="$work/site.tar.gz" --listed-incremental="$work/files.snar" \
    --directory="$site" -- site_config.json public/files private/files
printf '%s %s %s\n' "$day" "$kind" "${parent:-}" >"$work/complete"
mv -T -- "$work" "$dest"

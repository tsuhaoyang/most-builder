#!/usr/bin/env bash
# 人工驗收環境：拋棄式資料庫 + 假 DSX + 正式應用（前端與 API 同源，:8099；含背景 worker），接真的 ai_service（poc007、翻譯）。
#
#   scripts/acceptance_env.sh start    建庫、升級、種子資料、起假 DSX 與應用
#   scripts/acceptance_env.sh status
#   scripts/acceptance_env.sh stop     關掉兩個程序並刪掉拋棄式資料庫
#   scripts/acceptance_env.sh sample   產生一份假的 WI Excel（/tmp/most-accept/sample-wi.xlsx）供上傳測試
#
# 只能用假資料：座標是假的、ai_service 目前沒有資料保留期（ADR-037 D7 2026-12-17 追記），不要貼真實 WI。
# 不碰開發資料庫 ddm-v2-db（5432）與 8877 的舊容器。需要 ddm-mig-test 容器在跑（它只是借來開拋棄式資料庫）。
set -euo pipefail
cd "$(dirname "$0")/.."

CONTAINER=${ACCEPT_DB_CONTAINER:-ddm-mig-test}
DB=${ACCEPT_DB_NAME:-ddm_accept}
# 拋棄式測試容器的帳密（只綁本機 55432）；要換就設 ACCEPT_DB_PASSWORD
DB_PASSWORD=${ACCEPT_DB_PASSWORD:-zq7-Pw-91xk}
DB_URL=postgresql+asyncpg://test:${DB_PASSWORD}@127.0.0.1:55432/$DB
USER_NO=${ACCEPT_USER:-IEC141289}
PORT=${ACCEPT_PORT:-8099}
DSX_HOST=${ACCEPT_DSX_HOST:-172.17.0.1}
DSX_PORT=${ACCEPT_DSX_PORT:-8023}
AI_BASE=${ACCEPT_AI_BASE_URL:-http://172.17.0.1:8610}
AI_KEY_FILE=${ACCEPT_AI_KEY_FILE:-/home/howard/.secrets/most-ai-service.key}
RUN=/tmp/most-accept
PY=.venv/bin/python

# 防呆：這支腳本會 drop database，只允許名稱以 ddm_accept 開頭的拋棄式庫，且不准碰開發容器
[[ "$DB" =~ ^ddm_accept[a-z0-9_]*$ ]] || { echo "拒絕：資料庫名稱必須符合 ^ddm_accept[a-z0-9_]*\$（收到 '$DB'）"; exit 2; }
case "$CONTAINER" in ddm-v2-db|ddm-v2) echo "拒絕：不能用開發容器 $CONTAINER"; exit 2;; esac

psql_admin() { docker exec "$CONTAINER" psql -U test -d postgres -Atc "$1"; }
# 程序還在、而且真的是我們起的那一個（pid 被別的程序重用時不誤殺）
alive() {
  [ -f "$RUN/$1.pid" ] || return 1
  local pid; pid=$(cat "$RUN/$1.pid")
  kill -0 "$pid" 2>/dev/null && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "$2"
}
drop_db() { psql_admin "drop database if exists $DB with (force);" >/dev/null; }

start() {
  mkdir -p "$RUN"; chmod 700 "$RUN"
  if alive preview ddm_v2.main:create_app || alive dsx dsx_dummy_server.py; then echo "已在跑，先 $0 stop"; exit 1; fi
  if curl -s -m 2 -o /dev/null "http://127.0.0.1:$PORT/"; then echo "埠 $PORT 已被占用，先關掉或設 ACCEPT_PORT"; exit 1; fi
  [ -r "$AI_KEY_FILE" ] || echo "（找不到 ai_service 金鑰檔 $AI_KEY_FILE：AI 解析與翻譯會降級）"
  uptime | sed 's/.*load/load/'
  [ -d src/frontend/dist ] || (cd src/frontend && npm run build >/dev/null)
  drop_db
  psql_admin "create database $DB owner test;" >/dev/null
  export DATABASE_URL="$DB_URL" PYTHONPATH=src
  .venv/bin/alembic upgrade head > "$RUN/migrate.log" 2>&1 || { echo "alembic 失敗，見 $RUN/migrate.log"; exit 1; }
  for s in dev_seed_v2 dev_seed_templates dev_seed_synonyms dev_seed_i18n_labels; do
    $PY scripts/$s.py > "$RUN/seed-$s.log" 2>&1 || { echo "$s 失敗，見 $RUN/seed-$s.log"; exit 1; }
  done
  echo "資料庫 $DB 就緒"
  curl -s -m 60 http://127.0.0.1:11434/api/generate -d '{"model":"qwen2.5:7b","prompt":"","keep_alive":-1}' >/dev/null || echo "（Ollama 沒回應：ai_service 解析與翻譯會降級）"
  setsid nohup $PY scripts/dsx_dummy_server.py --host "$DSX_HOST" --port "$DSX_PORT" > "$RUN/dsx.log" 2>&1 < /dev/null &
  echo $! > "$RUN/dsx.pid"
  # 用正式的 create_app（有 lifespan：解析工作的背景 worker、候選物件自動翻譯 worker）；preview_server.py 沒有 lifespan，
  # 上傳後的解析會永遠停在「解析中 0/N」。
  AUTH_DEV_USER="$USER_NO" \
  DDM_DSX_INTEGRATION_ENABLED=true DDM_DSX_API_BASE_URL="http://$DSX_HOST:$DSX_PORT" \
  DDM_AI_SERVICE_ENABLED=1 DDM_AI_SERVICE_BASE_URL="$AI_BASE" DDM_AI_SERVICE_ALLOWED_HOSTS="$(echo "${AI_BASE#http://}" | cut -d: -f1)" \
  DDM_AI_SERVICE_ALLOW_PLAINTEXT=1 DDM_AI_SERVICE_KEY_FILE="$AI_KEY_FILE" DDM_AI_SERVICE_TIMEOUT_S=60 \
  DDM_AI_SERVICE_BUNDLE_CODE=most-wi-motion-parse-poc007 \
  DDM_AI_TRANSLATE_ENABLED=1 DDM_AI_TRANSLATE_BUNDLE_CODE=most-text-translate-poc001 \
  setsid nohup $PY -m uvicorn ddm_v2.main:create_app --factory --host 127.0.0.1 --port "$PORT" --log-level info > "$RUN/preview.log" 2>&1 < /dev/null &
  echo $! > "$RUN/preview.pid"
  for _ in $(seq 1 30); do curl -sf -m 2 -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 1; done
  curl -sf -m 2 -o /dev/null "http://127.0.0.1:$PORT/" || { echo "應用沒起來，見 $RUN/preview.log"; exit 1; }
  curl -s -m 2 -o /dev/null "http://$DSX_HOST:$DSX_PORT/embed/none" || { echo "假 DSX 沒起來，見 $RUN/dsx.log"; exit 1; }
  echo "開 http://127.0.0.1:$PORT/ （身分 $USER_NO，admin）；假 DSX http://$DSX_HOST:$DSX_PORT；log 在 $RUN/"
}

stop() {
  alive preview ddm_v2.main:create_app && kill "$(cat "$RUN/preview.pid")" 2>/dev/null || true
  alive dsx dsx_dummy_server.py && kill "$(cat "$RUN/dsx.pid")" 2>/dev/null || true
  rm -f "$RUN/preview.pid" "$RUN/dsx.pid"
  sleep 1
  drop_db && echo "已關閉並刪除 $DB"
}

sample() {
  mkdir -p "$RUN"; chmod 700 "$RUN"
  $PY - "$RUN/sample-wi.xlsx" <<'PYEOF'
import sys
from openpyxl import Workbook
wb = Workbook(); ws = wb.active; ws.title = "WI"
ws.append(["描述", "使用手", "數量"])
for row in [("從料盒拿取螺絲，放到主板上", "右手", 1), ("右手拿起電動起子，鎖附兩顆螺絲", "右手", 2),
            ("左手按壓機箱側板卡扣", "左手", 1), ("把DIMM放到插槽", "雙手", 1), ("目視檢查螺絲是否鎖緊", "", 1)]:
    ws.append(list(row))
wb.save(sys.argv[1])
print(sys.argv[1])
PYEOF
}

status() {
  alive preview ddm_v2.main:create_app && echo "app 在跑（pid $(cat $RUN/preview.pid)）" || echo "app 沒在跑"
  alive dsx dsx_dummy_server.py && echo "dsx 在跑（pid $(cat $RUN/dsx.pid)）" || echo "dsx 沒在跑"
  psql_admin "select datname from pg_database where datname='$DB';" | grep -q . && echo "資料庫 $DB 存在" || echo "資料庫 $DB 不存在"
}

case "${1:-}" in start) start;; stop) stop;; status) status;; sample) sample;; *) echo "用法：$0 start|status|stop|sample"; exit 2;; esac

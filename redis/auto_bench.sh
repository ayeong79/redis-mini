
#!/usr/bin/env bash
# Auto bench (robust): per-case retry, continue-on-error, rich logs
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR" 
CONF_TMPL="${ROOT_DIR}/redis/redis.conf.tmpl"
CONF_OUT="${ROOT_DIR}/redis/redis.conf"
CSV="${ROOT_DIR}/results.csv"
LOG_DIR="${ROOT_DIR}/logs"; mkdir -p "$LOG_DIR"

AOF_MODES=("yes" "no")
POLICIES=("allkeys-lru" "allkeys-random" "volatile-lru")
MAXMEM="256mb"
PASS="devpass123"

REQS=100000
PIPE=50
WARMUP_REQS=20000
SLEEP_AFTER_READY=2
FLUSH_BEFORE_BENCH=0

# ===== helpers =====
ts() { date +"%Y-%m-%d %H:%M:%S"; }
say() { echo "[$(ts)] $*"; }
err() { echo "[$(ts)] ERROR: $*" >&2; }

check_deps() {
  command -v docker >/dev/null || { err "docker 필요"; exit 1; }
  docker compose version >/dev/null || { err "'docker compose' 필요"; exit 1; }
  command -v awk >/dev/null || { err "awk 필요"; exit 1; }
  command -v sed >/dev/null || { err "sed 필요"; exit 1; }
  command -v python3 >/dev/null || { err "python3 필요"; exit 1; }
  [[ -f "$CONF_TMPL" ]] || { err "템플릿 없음: $CONF_TMPL"; exit 1; }
}

render_conf() {
  local aof="$1" policy="$2"
  sed -e "s/{{AOF}}/${aof}/g" \
      -e "s/{{POLICY}}/${policy}/g" \
      -e "s/{{MAXMEM}}/${MAXMEM}/g" \
      "$CONF_TMPL" > "$CONF_OUT"
  say "[conf] AOF=${aof}, POLICY=${policy}, MAXMEM=${MAXMEM} → redis.conf 생성"
}

wait_redis() {
  local tries=90
  echo -n "[$(ts)] [wait] Redis ready (ping + loading=0 + no BG save/rewrite) "
  for i in $(seq 1 $tries); do
    if docker compose exec -T redis redis-cli -a "$PASS" ping >/dev/null 2>&1; then
      local loading aofw rdbs
      loading=$(docker compose exec -T redis redis-cli -a "$PASS" INFO server \
        | awk -F: '$1=="loading"{gsub(/\r/,"",$2); print $2}')
      aofw=$(docker compose exec -T redis redis-cli -a "$PASS" INFO persistence \
        | awk -F: '$1=="aof_rewrite_in_progress"{gsub(/\r/,"",$2); print $2}')
      rdbs=$(docker compose exec -T redis redis-cli -a "$PASS" INFO persistence \
        | awk -F: '$1=="rdb_bgsave_in_progress"{gsub(/\r/,"",$2); print $2}')
      if [[ "$loading" == "0" && "$aofw" == "0" && "$rdbs" == "0" ]]; then
        echo "OK"; sleep "$SLEEP_AFTER_READY"; return 0
      fi
    fi
    sleep 1; echo -n "."
  done
  echo "FAIL"; return 1
}

info_field() {
  local section="$1" key="$2"
  docker compose exec -T redis redis-cli -a "$PASS" INFO "$section" \
    | awk -F: -v k="$key" '$1==k{gsub(/\r/,"",$2); print $2}'
}

ops_from_csv() {
  local op="$1"
  awk -F, -v op="\"${op}\"" '$1==op {gsub(/"/,"",$2); gsub(/ /,"",$2); print $2}'
}

# 재시도 래퍼: 커맨드를 실행하고 실패하면 대기→다시 wait→재시도 (최대 3회)
run_with_retry() {
  local try max=3; try=1
  local out rc
  while :; do
    out="$("$@" 2>&1)"; rc=$?
    if [[ $rc -eq 0 ]]; then
      printf "%s" "$out"; return 0
    fi
    err "명령 실패(try=${try}/${max}): $*"
    echo "$out" >&2
    if (( try >= max )); then return $rc; fi
    wait_redis || sleep 2
    sleep 2; try=$((try+1))
  done
}

append_csv() {
  local ts_str="$1" aof="$2" policy="$3" set_ops="$4" get_ops="$5" used_mb="$6" evicted="$7"
  echo "${ts_str},${aof},${policy},${set_ops},${get_ops},${used_mb},${evicted}" >> "$CSV"
  say "[csv] ${CSV} 에 한 줄 추가"
}

# ===== main =====
check_deps
[[ -f "$CSV" ]] || echo "timestamp,aof,policy,set_ops_per_sec,get_ops_per_sec,used_memory_mb,evicted_keys" > "$CSV"

for aof in "${AOF_MODES[@]}"; do
  for policy in "${POLICIES[@]}"; do
    say "============================================================"
    say "[case] AOF=${aof} | POLICY=${policy}"
    LOG_CASE="${LOG_DIR}/$(date +%Y%m%d_%H%M%S)_${aof}_${policy}.log"

    {
      render_conf "$aof" "$policy"

      docker compose restart redis
      wait_redis || { err "Redis 준비 실패"; exit 2; }

      if [[ "$FLUSH_BEFORE_BENCH" -eq 1 ]]; then
        say "[flush] FLUSHALL"
        run_with_retry docker compose exec -T redis redis-cli -a "$PASS" FLUSHALL >/dev/null || true
      fi

      say "[warmup] ${WARMUP_REQS} reqs"
      run_with_retry docker compose exec -T redis redis-benchmark -a "$PASS" -n "$WARMUP_REQS" -q >/dev/null || true

      say "[bench] SET/GET n=${REQS} P=${PIPE}"
      BENCH_OUT="$(run_with_retry docker compose exec -T redis \
        redis-benchmark -a "$PASS" -t set,get -n "$REQS" -P "$PIPE" --csv)"
      echo "$BENCH_OUT" | tee -a "$LOG_CASE" >/dev/null

      SET_OPS="$(echo "$BENCH_OUT" | ops_from_csv "SET")"
      GET_OPS="$(echo "$BENCH_OUT" | ops_from_csv "GET")"
      if [[ -z "$SET_OPS" || -z "$GET_OPS" ]]; then
        err "CSV 파싱 실패(SET/GET ops 비어있음). 원본을 로그에 저장했습니다: $LOG_CASE"
        # 그래도 0으로 기록하고 진행
        SET_OPS="${SET_OPS:-0}"
        GET_OPS="${GET_OPS:-0}"
      fi
      say "[result] SET=${SET_OPS} ops/s | GET=${GET_OPS} ops/s"

      USED_BYTES="$(info_field memory used_memory)"; USED_BYTES="${USED_BYTES:-0}"
      USED_MB="$(python3 - <<EOF
b=${USED_BYTES}
print(round(b/1024/1024,2))
EOF
)"
      EVICTED="$(info_field stats evicted_keys)"; EVICTED="${EVICTED:-0}"

      append_csv "$(ts)" "$aof" "$policy" "$SET_OPS" "$GET_OPS" "$USED_MB" "$EVICTED"
    } 2>&1 | tee -a "$LOG_CASE"

    # 어떤 이유로든 블록이 실패했어도 다음 케이스는 계속 진행
    true
  done
done

say "============================================================"
say "[done] 모든 조합 완료 → ${CSV} (개별 로그: ${LOG_DIR}/...)"



#!/usr/bin/env bash
# auto_bench.sh — Redis 설정 조합별 자동 벤치마크 & 메트릭 수집 (최종본: exec -e REDISCLI_AUTH)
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

ts()  { date +"%Y-%m-%d %H:%M:%S"; }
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
  local tries=30  # 90초에서 30초로 줄임
  printf "[%s] [wait] Redis ready (simple ping test) " "$(ts)"
  
  for i in $(seq 1 $tries); do
    # 컨테이너 상태 확인
    if ! docker compose ps redis | grep -q "running"; then
      printf "C"
      sleep 1
      continue
    fi
    
    # 간단한 ping + auth 테스트 (-a 플래그 사용)
    if docker compose exec -T redis redis-cli -a "$PASS" ping >/dev/null 2>&1; then
      echo " OK"
      sleep "$SLEEP_AFTER_READY"
      return 0
    fi
    
    printf "."
    sleep 1
  done
  
  echo " FAIL"
  err "Redis ping 실패 (${tries}초 타임아웃)"
  return 1
}

# "test,rps,..." CSV에서 SET/GET rps 추출 (공백/따옴표/대소문자 내구성)
ops_from_csv() {
  local op="$1"
  
  # CSV 데이터 정리 - 빈 줄과 **%** 같은 특수문자 제거, 따옴표가 포함된 라인만 선택
  local clean_csv=$(echo "$BENCH_OUT" | sed '/^[[:space:]]*$/d' | grep '"' | grep -v '\*\*%\*\*')
  
  if [[ -z "$clean_csv" ]]; then
    return
  fi
  
  # 첫 번째 라인에서 rps 컬럼 위치 찾기
  local header=$(echo "$clean_csv" | head -1)
  local rps_idx=$(echo "$header" | awk -F',' '
    { 
      for(i=1;i<=NF;i++) {
        field = $i
        gsub(/^[[:space:]]*"?|"?[[:space:]]*$/, "", field)
        if(tolower(field) == "rps") {print i; exit}
      }
    }')
  
  if [[ -z "$rps_idx" ]]; then
    return
  fi
  
  # 해당 operation의 RPS 값 추출
  local result=$(echo "$clean_csv" | awk -F',' -v op="$op" -v rps_idx="$rps_idx" '
    NR > 1 {
      test_name = $1
      gsub(/^[[:space:]]*"?|"?[[:space:]]*$/, "", test_name)
      if (toupper(test_name) == toupper(op)) {
        rps_val = $rps_idx
        gsub(/^[[:space:]]*"?|"?[[:space:]]*$/, "", rps_val)
        print rps_val
        exit
      }
    }')
  
  echo "$result"
}

run_with_retry() {
  local try=1 max=3 out rc
  while :; do
    out="$("$@" 2>&1)"; rc=$?
    if [[ $rc -eq 0 ]]; then printf "%s" "$out"; return 0; fi
    err "명령 실패(try=${try}/${max}): $*"; echo "$out" >&2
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

      say "[config] effective values after restart:"
      for k in appendonly maxmemory maxmemory-policy; do
        v=$(docker compose exec -T redis redis-cli -a "$PASS" CONFIG GET "$k" 2>/dev/null | awk 'NR==2{print}')
        say "  - $k = $v"
      done

      if [[ "$FLUSH_BEFORE_BENCH" -eq 1 ]]; then
        say "[flush] FLUSHALL"
        run_with_retry docker compose exec -T redis redis-cli -a "$PASS" FLUSHALL >/dev/null || true
      fi

      say "[warmup] ${WARMUP_REQS} reqs"
      run_with_retry docker compose exec -T redis \
        redis-benchmark -a "$PASS" -n "$WARMUP_REQS" -q 2>/dev/null | tee -a "$LOG_CASE" >/dev/null || true

      say "[bench] SET/GET n=${REQS} P=${PIPE}"
      # -a 플래그로 직접 인증 (REDISCLI_AUTH 대신)
      BENCH_OUT="$(docker compose exec -T redis \
        redis-benchmark -a "$PASS" -t set,get -n "$REQS" -P "$PIPE" --csv 2>/dev/null)"
      bench_rc=$?
      
      # 벤치마크 실패 시 재시도
      if [[ $bench_rc -ne 0 || -z "$BENCH_OUT" || ! "$BENCH_OUT" =~ "\"test\"" ]]; then
        say "[retry] 벤치마크 재시도..."
        sleep 2
        BENCH_OUT="$(docker compose exec -T redis \
          redis-benchmark -a "$PASS" -t set,get -n "$REQS" -P "$PIPE" --csv 2>/dev/null)"
        bench_rc=$?
      fi
      
      # 여전히 실패하면 더 간단한 테스트
      if [[ $bench_rc -ne 0 || ! "$BENCH_OUT" =~ "\"test\"" ]]; then
        say "[fallback] 간단한 벤치마크로 테스트..."
        BENCH_OUT="$(docker compose exec -T redis \
          redis-benchmark -a "$PASS" -t set,get -n 1000 -P 5 --csv 2>/dev/null)"
      fi

      echo "[DEBUG] ---- BENCH_RAW ----" | tee -a "$LOG_CASE" >/dev/null
      printf "%s\n" "$BENCH_OUT" | tee -a "$LOG_CASE" >/dev/null
      echo "[DEBUG] --------------------" | tee -a "$LOG_CASE" >/dev/null

      SET_OPS="$(ops_from_csv SET)"
      GET_OPS="$(ops_from_csv GET)"
      if [[ -z "$SET_OPS" || -z "$GET_OPS" ]]; then
        err "CSV 파싱 실패(SET/GET rps 비어있음). 원본은 로그에 저장됨: $LOG_CASE"
        SET_OPS="${SET_OPS:-0}"
        GET_OPS="${GET_OPS:-0}"
      fi
      say "[result] SET=${SET_OPS} ops/s | GET=${GET_OPS} ops/s"

      USED_BYTES="$(docker compose exec -T redis redis-cli -a "$PASS" INFO memory | awk -F: '$1=="used_memory"{gsub(/\r/,"",$2); print $2}')"
      USED_BYTES="${USED_BYTES:-0}"
      USED_MB="$(python3 - <<EOF
b=${USED_BYTES}
print(round(b/1024/1024,2))
EOF
)"
      EVICTED="$(docker compose exec -T redis redis-cli -a "$PASS" INFO stats | awk -F: '$1=="evicted_keys"{gsub(/\r/,"",$2); print $2}')"
      EVICTED="${EVICTED:-0}"

      append_csv "$(ts)" "$aof" "$policy" "$SET_OPS" "$GET_OPS" "$USED_MB" "$EVICTED"
    } 2>&1 | tee -a "$LOG_CASE"

    true
  done
done

say "============================================================"
say "[done] 모든 조합 완료 → ${CSV} (개별 로그: ${LOG_DIR}/...)"

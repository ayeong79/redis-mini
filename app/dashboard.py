
# app/dashboard.py
# 탭 통합: (1) 실시간 Redis 모니터링  (2) results.csv 기반 벤치마크 분석
# 실행: streamlit run app/dashboard.py
import os
import json
import time
from datetime import datetime
from typing import Optional

import streamlit as st
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

try:
    from redis import Redis
except Exception as e:
    Redis = None

# ─────────────────────────────────────────────────────────────
# 기본 설정
# ─────────────────────────────────────────────────────────────
st.set_page_config(page_title="Redis Dashboard (Monitor + Benchmarks)", page_icon="📊", layout="wide")
CSV_PATH_DEFAULT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "results.csv"))

# ─────────────────────────────────────────────────────────────
# Sidebar: 공통 설정
# ─────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("⚙️ Settings")

    redis_host = st.text_input("Redis Host", value="127.0.0.1")
    redis_port = st.number_input("Redis Port", min_value=1, max_value=65535, value=6379, step=1)
    redis_password = st.text_input("Redis Password", type="password", value="devpass123")
    refresh_sec = st.slider("Refresh interval (sec)", min_value=1, max_value=10, value=2, step=1)
    mem_alert_mb = st.number_input("Memory alert threshold (MB)", min_value=50, value=200, step=10)

    st.divider()
    csv_path = st.text_input("Results CSV path", value=CSV_PATH_DEFAULT)
    st.caption("벤치마크 분석 탭에서 사용할 CSV 경로입니다.")

# ─────────────────────────────────────────────────────────────
# Redis 연결 유틸
# ─────────────────────────────────────────────────────────────
def get_client(host: str, port: int, password: str) -> Optional[Redis]:
    if Redis is None:
        return None
    try:
        client = Redis(host=host, port=port, password=password, decode_responses=True, socket_connect_timeout=2)
        # ping으로 연결 테스트
        client.ping()
        return client
    except Exception:
        return None

def info_section(client: Redis, section: str) -> dict:
    try:
        return client.info(section)  # redis-py 가 dict로 변환
    except Exception:
        return {}

# ─────────────────────────────────────────────────────────────
# CSV 로드 / 가공
# ─────────────────────────────────────────────────────────────
@st.cache_data(show_spinner=False)
def load_csv(path: str) -> pd.DataFrame:
    if not os.path.exists(path):
        return pd.DataFrame(columns=[
            "timestamp","aof","policy","set_ops_per_sec","get_ops_per_sec","used_memory_mb","evicted_keys"
        ])
    
    # Try to read CSV and detect if it has headers
    df = pd.read_csv(path)
    
    # Check if first row looks like data rather than headers
    # If first column looks like a timestamp, assume no headers
    if len(df.columns) >= 7 and str(df.columns[0]).replace('-', '').replace(':', '').replace(' ', '').isdigit():
        # No headers detected, re-read with proper column names
        expected_columns = ["timestamp","aof","policy","set_ops_per_sec","get_ops_per_sec","used_memory_mb","evicted_keys"]
        df = pd.read_csv(path, names=expected_columns)
    
    # timestamp 파싱
    def _parse_ts(x):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(str(x), fmt)
            except Exception:
                pass
        try:
            return pd.to_datetime(x, errors="coerce")
        except Exception:
            return pd.NaT
    if "timestamp" in df.columns:
        df["timestamp"] = df["timestamp"].apply(_parse_ts)

    for c in ["set_ops_per_sec","get_ops_per_sec","used_memory_mb","evicted_keys"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    if "timestamp" in df.columns:
        df = df.sort_values("timestamp", ascending=True)
    return df

def bench_bar_plot(df_plot: pd.DataFrame, value_col: str, title: str):
    if df_plot.empty or value_col not in df_plot.columns:
        st.info("표시할 데이터가 없습니다.")
        return
    fig, ax = plt.subplots(figsize=(8, 4))
    labels = [f"AOF={a} | {p}" for a, p in zip(df_plot["aof"].astype(str), df_plot["policy"].astype(str))]
    ax.bar(labels, df_plot[value_col].values)
    ax.set_title(title)
    ax.set_ylabel(value_col)
    ax.set_xticklabels(labels, rotation=30, ha="right")
    ax.grid(axis="y", alpha=0.3)
    st.pyplot(fig, clear_figure=True)

# ─────────────────────────────────────────────────────────────
# Tabs
# ─────────────────────────────────────────────────────────────
tab_mon, tab_bench = st.tabs(["📡 실시간 모니터링", "📈 벤치마크 분석"])

# ─────────────────────────────────────────────────────────────
# 📡 실시간 모니터링 탭
# ─────────────────────────────────────────────────────────────
with tab_mon:
    st.title("📡 Redis Monitoring Dashboard")
    if Redis is None:
        st.error("`redis` 패키지가 필요합니다. 가상환경에서 `pip install redis` 후 다시 실행하세요.")
        st.stop()

    client = get_client(redis_host, redis_port, redis_password)
    if client is None:
        st.error("Redis 연결 실패: 호스트/포트/비밀번호를 확인하세요.")
        st.stop()

    # 상단 KPI
    col1, col2, col3, col4, col5 = st.columns(5)
    placeholder_details = st.empty()

    # 자동 갱신 루프 (Streamlit은 rerun 구조라 while 대신 sleep 후 종료)
    info_server = info_section(client, "server")  # 첫 호출로 연결 확인
    # 1회 표시 (Streamlit의 rerun 주기는 사용자가 F5/재실행 or 'Rerun' 버튼)
    info_stats = info_section(client, "stats")
    info_mem = info_section(client, "memory")
    info_clients = info_section(client, "clients")
    info_keyspace = info_section(client, "keyspace")

    ops = info_stats.get("instantaneous_ops_per_sec", 0)
    conn = info_clients.get("connected_clients", 0)
    used_mb = round((info_mem.get("used_memory", 0) or 0) / (1024*1024), 1)
    hits = info_stats.get("keyspace_hits", 0)
    misses = info_stats.get("keyspace_misses", 0)

    col1.metric("Ops/sec", f"{ops:,}")
    col2.metric("Connected Clients", f"{conn:,}")
    col3.metric("Used Memory (MB)", f"{used_mb}")
    col4.metric("Keyspace Hits", f"{hits:,}")
    col5.metric("Keyspace Misses", f"{misses:,}")

    # 메모리 알림
    if used_mb >= mem_alert_mb:
        st.error(f"⚠️ Memory usage exceeded threshold: {used_mb} MB ≥ {mem_alert_mb} MB")

    st.subheader("Memory Details")
    c1, c2 = st.columns(2)

    # 좌: 주요 메모리 지표
    with c1:
        view_a = {
            "maxmemory": info_mem.get("maxmemory"),
            "maxmemory_human": info_mem.get("maxmemory_human"),
            "mem_fragmentation_ratio": info_mem.get("mem_fragmentation_ratio"),
        }
        st.code(json.dumps(view_a, indent=2, ensure_ascii=False))
    # 우: eviction/expired/allocator
    with c2:
        view_b = {
            "evicted_keys": info_stats.get("evicted_keys", 0),
            "expired_keys": info_stats.get("expired_keys", 0),
            "allocator_frag_ratio": info_mem.get("allocator_frag_ratio"),
        }
        st.code(json.dumps(view_b, indent=2, ensure_ascii=False))

    st.caption(f"Refresh every {refresh_sec}s • Host={redis_host}:{redis_port}")

# ─────────────────────────────────────────────────────────────
# 📈 벤치마크 분석 탭
# ─────────────────────────────────────────────────────────────
with tab_bench:
    st.title("📈 Benchmark Analysis (results.csv)")
    df = load_csv(csv_path)
    st.caption(f"데이터 파일: `{csv_path}`")

    if df.empty:
        st.warning("`results.csv`에 데이터가 없습니다. auto_bench.sh 실행 후 다시 열어주세요.")
        st.stop()

    # Check if required columns exist
    required_columns = ["timestamp", "aof", "policy", "set_ops_per_sec", "get_ops_per_sec", "used_memory_mb", "evicted_keys"]
    missing_columns = [col for col in required_columns if col not in df.columns]
    
    if missing_columns:
        st.error(f"CSV 파일에 필요한 컬럼이 없습니다: {', '.join(missing_columns)}")
        st.info("현재 CSV 컬럼들:")
        st.write(list(df.columns))
        st.info("예상되는 CSV 형식:")
        st.code("timestamp,aof,policy,set_ops_per_sec,get_ops_per_sec,used_memory_mb,evicted_keys")
        st.stop()

    # 필터
    min_ts, max_ts = df["timestamp"].min(), df["timestamp"].max()
    cfa, cfb, cfc = st.columns(3)
    with cfa:
        if pd.notna(min_ts) and pd.notna(max_ts):
            date_range = st.date_input(
                "날짜 범위",
                value=(min_ts.date(), max_ts.date()))
        else:
            date_range = st.date_input(
                "날짜 범위",
                value=(datetime.now().date(), datetime.now().date()))
    with cfb:
        sel_aofs = st.multiselect("AOF", sorted(df["aof"].astype(str).unique()), default=sorted(df["aof"].astype(str).unique()))
    with cfc:
        sel_policies = st.multiselect("Eviction Policy", sorted(df["policy"].astype(str).unique()),
                                      default=sorted(df["policy"].astype(str).unique()))

    mask = (
        df["aof"].astype(str).isin(sel_aofs)
        & df["policy"].astype(str).isin(sel_policies)
    )
    
    # Add timestamp filter only if we have valid timestamps
    if pd.notna(min_ts) and pd.notna(max_ts):
        mask = mask & df["timestamp"].dt.date.between(date_range[0], date_range[1])
    
    fdf = df.loc[mask].copy()
    if fdf.empty:
        st.info("선택한 조건에 해당하는 데이터가 없습니다.")
        st.stop()

    agg_mode = st.radio("집계 방식", ["최근 실행 1건(조합별)", "평균(조합별)"], index=0, horizontal=True)

    if agg_mode.startswith("최근"):
        idx = fdf.sort_values("timestamp").groupby(["aof", "policy"])["timestamp"].idxmax()
        agg = fdf.loc[idx].sort_values(["aof", "policy"]).reset_index(drop=True)
    else:
        agg = (
            fdf.groupby(["aof", "policy"], as_index=False)
            .agg({
                "set_ops_per_sec":"mean",
                "get_ops_per_sec":"mean",
                "used_memory_mb":"mean",
                "evicted_keys":"mean",
                "timestamp":"max"
            })
            .sort_values(["aof","policy"])
            .reset_index(drop=True)
        )

    # 상단 KPI
    c1, c2, c3, c4 = st.columns(4)
    def _best_row(col):
        if col not in agg.columns or agg[col].isna().all():
            return None
        return agg.loc[agg[col].idxmax()]
    best_set = _best_row("set_ops_per_sec")
    best_get = _best_row("get_ops_per_sec")
    with c1: st.metric("표시 건수", f"{len(fdf):,}")
    with c2: st.metric("조합 수", f"{agg[['aof','policy']].drop_duplicates().shape[0]:,}")
    with c3:
        if best_set is not None:
            st.metric("최고 SET rps", f"{best_set['set_ops_per_sec']:,.0f}", help=f"AOF={best_set['aof']}, policy={best_set['policy']}")
    with c4:
        if best_get is not None:
            st.metric("최고 GET rps", f"{best_get['get_ops_per_sec']:,.0f}", help=f"AOF={best_get['aof']}, policy={best_get['policy']}")

    st.divider()

    # 그래프
    st.subheader("🚀 조합별 처리량(Throughput)")
    g1, g2 = st.columns(2)
    with g1: bench_bar_plot(agg, "set_ops_per_sec", "SET ops/sec by AOF × Policy")
    with g2: bench_bar_plot(agg, "get_ops_per_sec", "GET ops/sec by AOF × Policy")

    st.subheader("📦 메모리 vs 처리량")
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.scatter(agg["used_memory_mb"], agg["set_ops_per_sec"], label="SET")
    ax.scatter(agg["used_memory_mb"], agg["get_ops_per_sec"], label="GET")
    ax.set_xlabel("used_memory_mb")
    ax.set_ylabel("ops/sec")
    ax.grid(alpha=0.3)
    ax.legend()
    st.pyplot(fig, clear_figure=True)

    st.subheader("📄 원본 데이터(필터 적용)")
    st.dataframe(fdf.reset_index(drop=True))

    # 다운로드
    csv_bytes = fdf.to_csv(index=False).encode("utf-8")
    st.download_button("⬇️ CSV 다운로드(필터 적용본)", data=csv_bytes, file_name="results_filtered.csv", mime="text/csv")

# 끝

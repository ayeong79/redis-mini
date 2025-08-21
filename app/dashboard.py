
# app/dashboard.py
import time
from redis import Redis
import streamlit as st

# ─────────────────────────────────────────────────────────────
# 기본 설정
# ─────────────────────────────────────────────────────────────
st.set_page_config(page_title="Redis Monitoring Dashboard", page_icon="📊", layout="wide")
st.title("📊 Redis Monitoring Dashboard")

# 사이드바 설정(옵션)
st.sidebar.header("Settings")
redis_host = st.sidebar.text_input("Redis Host", value="127.0.0.1")
redis_port = st.sidebar.number_input("Redis Port", value=6379, step=1)
redis_password = st.sidebar.text_input("Redis Password", value="devpass123", type="password")
refresh_sec = st.sidebar.slider("Refresh interval (sec)", min_value=1, max_value=10, value=2)
mem_threshold_mb = st.sidebar.number_input("Memory alert threshold (MB)", value=200, step=50)

# Redis 연결
r = Redis(host=redis_host, port=redis_port, password=redis_password, decode_responses=True)

# ─────────────────────────────────────────────────────────────
# 레이아웃: 2열
# ─────────────────────────────────────────────────────────────
col1, col2 = st.columns(2)
placeholder = st.empty()

# ─────────────────────────────────────────────────────────────
# 대시보드 루프 (Streamlit에서는 while 루프 + sleep 형태로 갱신)
# ─────────────────────────────────────────────────────────────
while True:
    try:
        info = r.info()
    except Exception as e:
        st.error(f"Redis 연결 실패: {e}")
        time.sleep(refresh_sec)
        continue

    # 주요 지표
    ops = info.get("instantaneous_ops_per_sec")
    clients = info.get("connected_clients")
    used_memory = info.get("used_memory") or 0
    used_memory_mb = round(used_memory / (1024 * 1024), 2)
    hits = info.get("keyspace_hits")
    misses = info.get("keyspace_misses")

    with placeholder.container():
        st.subheader("Current Metrics")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Ops/sec", ops)
        m2.metric("Connected Clients", clients)
        m3.metric("Used Memory (MB)", used_memory_mb)
        m4.metric("Keyspace Hits", hits)
        m5.metric("Keyspace Misses", misses)

        # ─────────────────────────────────────────────────────
        # ⚠️ 메모리 경고 (요청하신 부분)
        # ─────────────────────────────────────────────────────
        if info.get("used_memory") and info.get("used_memory") > mem_threshold_mb * 1024 * 1024:
            st.error(f"⚠️ Memory usage exceeded {mem_threshold_mb}MB! (Current: {used_memory_mb} MB)")

        # 부가 정보(선택)
        st.markdown("### Memory Details")
        mem_col1, mem_col2 = st.columns(2)
        with mem_col1:
            st.write({
                "maxmemory": info.get("maxmemory"),
                "maxmemory_human": info.get("maxmemory_human"),
                "mem_fragmentation_ratio": info.get("mem_fragmentation_ratio"),
            })
        with mem_col2:
            st.write({
                "evicted_keys": info.get("evicted_keys"),
                "expired_keys": info.get("expired_keys"),
                "allocator_frag_ratio": info.get("allocator_frag_ratio"),
            })

    time.sleep(refresh_sec)



from redis import Redis
import time

r = Redis(host="127.0.0.1", port=6379, password="devpass123", decode_responses=True)

def collect_metrics():
    info = r.info()
    metrics = {
        "ops_per_sec": info.get("instantaneous_ops_per_sec"),
        "connected_clients": info.get("connected_clients"),
        "used_memory_mb": round(info.get("used_memory") / (1024*1024), 2),
        "hits": info.get("keyspace_hits"),
        "misses": info.get("keyspace_misses")
    }
    return metrics

if __name__ == "__main__":
    for i in range(5):  # 테스트용 5번 출력
        print(collect_metrics())
        time.sleep(2)


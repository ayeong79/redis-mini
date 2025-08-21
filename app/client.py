
from redis import Redis
import json

r = Redis(host="127.0.0.1", port=6379, password="devpass123", decode_responses=True)

def main():
    # 1) 연결 테스트
    print("PING ->", r.ping())

    # 2) 단건 set/get (TTL 포함)
    r.set("app:hello", "world", ex=30)
    print("GET app:hello ->", r.get("app:hello"))

    # 3) JSON 문자열 저장/조회
    user = {"id": 42, "name": "ae yun", "role": "dev"}
    r.set("app:user:42", json.dumps(user), ex=120)
    print("GET app:user:42 ->", r.get("app:user:42"))

    # 4) 카운터(원자 증가)
    r.delete("app:counter")
    for _ in range(5):
        print("INCR app:counter ->", r.incr("app:counter"))

    # 5) 파이프라인(트랜잭션)
    pipe = r.pipeline(transaction=True)
    for i in range(5):
        pipe.set(f"app:bulk:{i}", f"val-{i}", ex=60)
    res = pipe.execute()
    print("PIPELINE results ->", res)

    # 6) 스캔으로 키 나열
    cursor = 0
    keys = []
    while True:
        cursor, k = r.scan(cursor=cursor, match="app:*", count=100)
        keys.extend(k)
        if cursor == 0:
            break
    print("SCAN app:* ->", keys)

if __name__ == "__main__":
    main()


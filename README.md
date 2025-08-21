
# Redis Mini Project - Day 1

## 실행 방법
docker compose up -d
python app/client.py

## 오늘 한 일
- Docker + redis.conf로 Redis 실행
- CLI: TTL, SCAN, EXPIRE 확인
- Python 클라이언트로 CRUD, INCR, 파이프라인 테스트

## Day2 - Monitoring

### Run metrics collector
python app/metrics.py

### Run dashboard
streamlit run app/dashboard.py


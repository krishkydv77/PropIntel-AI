# Deploying on AWS (reference — not exercised in this repo's tests)
* **Database**: Amazon RDS for MySQL 8.x (Multi-AZ, automated backups, encryption). Set `DATABASE_URL`; run `alembic upgrade head` as a one-off task.
* **App**: build `backend/Dockerfile`, run on ECS Fargate (2+ tasks) behind an ALB with HTTPS (ACM). Health check `GET /health`, readiness `GET /ready`.
* **Worker**: same image, command `celery -A app.workers.celery_app.celery_app worker`; Redis on ElastiCache. Set `JOB_BACKEND=celery`.
* **Files/vectors**: mount EFS at `/data` (uploads, Chroma). For many replicas move uploads to S3 and use a hosted vector DB — the storage and vector-store layers are isolated behind small interfaces.
* **Secrets**: AWS Secrets Manager → env vars (`SECRET_KEY`, API keys, `RAZORPAY_*`). Never bake secrets into the image. `ENVIRONMENT=production` refuses weak secrets and the mock gateway.
* **Logs**: JSONL files under `/data/logs/structured` can be shipped to CloudWatch/Loki; metrics at `/metrics` (Prometheus/AMP).

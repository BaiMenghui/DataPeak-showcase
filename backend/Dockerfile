# DataPeak 后端镜像（阶段 7）
# 构建上下文为项目根目录（见 docker-compose.yml 的 build.context）
FROM python:3.13-slim

WORKDIR /app

# 先复制依赖文件，利用 Docker 层缓存
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制应用代码与初始化脚本
COPY backend/app ./app
COPY backend/init_db.py .
COPY scripts/init_db ./scripts/init_db
# 复制指标字典等文档（P0-1：NL2SQL 依赖 docs/metric-definitions.md）
COPY docs ./docs

RUN groupadd --gid 10001 datapeak && useradd --uid 10001 --gid 10001 --no-create-home datapeak \
    && install -d -m 0700 -o datapeak -g datapeak /var/lib/datapeak
USER datapeak

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

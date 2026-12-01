FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /workspace

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY agent ./agent
RUN mkdir -p /workspace/inputs /workspace/artifacts

# 本章容器先保持运行，方便 docker compose exec 进入运行示例。
# 后续增加 HTTP 服务时，可将这里改为 uvicorn 启动命令并映射服务端口。
CMD ["sleep", "infinity"]

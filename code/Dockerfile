FROM python:3.12-slim-bookworm

RUN sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends bash curl ca-certificates ripgrep file zip unzip bubblewrap=0.8.0-2+deb12u1 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

WORKDIR /workspace

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
RUN python -m playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*

COPY agent ./agent
COPY examples ./examples
COPY skills ./skills
COPY tests ./tests
RUN mkdir -p /workspace/inputs /workspace/artifacts /workspace/sessions /workspace/.session-state /workspace/memory

# 保持容器运行，方便 docker compose exec 进入运行示例。
CMD ["sleep", "infinity"]

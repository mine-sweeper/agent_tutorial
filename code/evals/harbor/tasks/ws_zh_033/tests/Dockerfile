FROM python:3.12-slim-bookworm
COPY requirements.txt /tmp/verifier-requirements.txt
RUN pip install --no-cache-dir -r /tmp/verifier-requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
COPY . /tests/
WORKDIR /workspace

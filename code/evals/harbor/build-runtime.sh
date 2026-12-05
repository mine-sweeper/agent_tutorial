#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
# Agent 构建上下文只复制运行文件，避免把题包、标准答案、个人配置带入镜像。
staging=$(mktemp -d)
trap 'rm -rf "$staging"' EXIT
cp Dockerfile "$staging/"
cp evals/harbor/runtime-requirements.txt "$staging/requirements.txt"
cp -R agent skills "$staging/"
find "$staging" -type d -name __pycache__ -prune -exec rm -rf {} +
mkdir "$staging/tests"
cp evals/harbor/runtime-AGENTS.md "$staging/AGENTS.md"
python - "$staging" <<'PY'
import hashlib
import sys
from pathlib import Path
root = Path(sys.argv[1])
digest = hashlib.sha256()
for p in sorted(root.rglob('*')):
    if p.is_file():
        digest.update(p.relative_to(root).as_posix().encode())
        digest.update(p.read_bytes())
(root / 'agent-version.txt').write_text(digest.hexdigest() + '\n')
with (root / 'Dockerfile').open('a') as stream:
    stream.write('\nCOPY AGENTS.md agent-version.txt ./\n')
PY
docker build -t agent-tutorial-eval:ch15 "$staging"

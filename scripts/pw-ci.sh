#!/usr/bin/env bash
# pw-ci.sh — PoseWear 工作台 CI 门禁三项（本地与 GitHub Actions 共用同一实现）
# 闸① 离线回归：npm run test:offline 无新增失败（基线白名单只许收紧）
# 闸② 预览冒烟：preview.mjs 起服务，首页/poses.json/关键静态资源 200
# 闸③ 文案一致性：STYLES 新增 id 必须在 style.css 有 data-style 映射
# 用法：bash scripts/pw-ci.sh          # 在项目根执行
set -uo pipefail
cd "$(dirname "$0")/.."

FAIL=0
step() { echo "== $*"; }

# ---------- 闸① 离线回归 ----------
step "闸① npm run test:offline（基线：已知失败套件白名单）"
# 基线白名单：缺 devDeps（playwright 等）导致的环境性失败，只许收紧不许放宽
BASELINE_FAILS=(
  clear-canvas-regressions.js
  creative-update-regressions.js
  gallery-regressions.js
  generation-plan-regressions.js
  image-queue-regressions.js
  locale-regressions.js
  local-workspace-regressions.mjs
  mcp-regressions.mjs
  polish-regressions.js
  pose-pair-regressions.js
  pose-picker-regressions.js
  provider-connection-regressions.js
  relay-regressions.js
  reference-regressions.js
  theme-regressions.js
)
OUT=$(npm run test:offline 2>&1) || true
NEW_FAILS=()
while IFS= read -r line; do
  f=$(echo "$line" | grep -oE '[a-z0-9-]+-(regressions|mjs|py)\.[a-z]+|build-post-regressions\.(mjs|py)' | head -1)
  [ -z "$f" ] && continue
  known=0
  for b in "${BASELINE_FAILS[@]}"; do [ "$f" = "$b" ] && known=1 && break; done
  [ $known -eq 0 ] && NEW_FAILS+=("$f")
done <<< "$(echo "$OUT" | grep -iE 'FAIL|failed')"
if [ ${#NEW_FAILS[@]} -gt 0 ]; then
  echo "FAIL: 新增失败套件（不在基线白名单）：${NEW_FAILS[*]}"
  FAIL=1
else
  echo "PASS: 无新增失败（基线 ${#BASELINE_FAILS[@]} 项）"
fi

# ---------- 闸② 预览冒烟 ----------
step "闸② 预览冒烟（port 8791 避免占用开发端口）"
export PORT=8791
node scripts/preview.mjs >/tmp/pw-ci-preview.log 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT
sleep 4
SMOKE_OK=1
for path in / /poses.json /studio.js /style.css /i18n.js; do
  CODE=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}${path}" || echo 000)
  if [ "$CODE" != "200" ]; then echo "FAIL: ${path} -> HTTP ${CODE}"; SMOKE_OK=0; FAIL=1; fi
done
# poses.json 必须是真实条目数组
CNT=$(curl -s "http://127.0.0.1:${PORT}/poses.json" | python3 -c "import json,sys; print(len(json.load(sys.stdin)))" 2>/dev/null || echo 0)
if [ "$CNT" -lt 1 ]; then echo "FAIL: poses.json 无真实条目"; FAIL=1; SMOKE_OK=0
else echo "poses.json 条目数: ${CNT}"; fi
[ $SMOKE_OK -eq 1 ] && echo "PASS: 预览冒烟全 200"
kill $PID 2>/dev/null; wait $PID 2>/dev/null

# ---------- 闸③ 文案一致性 ----------
step "闸③ STYLES 新增 id 与 style.css data-style 映射一致性"
MISMATCH=$(python3 - <<'PYEOF'
import re
styles_js = open('src/studio.js', encoding='utf-8').read()
m = re.search(r"const STYLES\s*=\s*\[(.*?)\n\s*\];", styles_js, re.S)
ids = set(re.findall(r"\[\s*'([a-z0-9]+)'\s*,", m.group(1))) if m else set()
css = open('src/style.css', encoding='utf-8').read()
mapped = set(re.findall(r"#wbStyles \[data-style=([a-z0-9]+)\]", css))
missing = ids - mapped
extra = mapped - ids - {'keep'}  # keep 是照片质感默认项，允许不在 STYLES
if missing: print('MISSING_CSS:' + ','.join(sorted(missing)))
if extra: print('ORPHAN_CSS:' + ','.join(sorted(extra)))
PYEOF
)
if [ -n "$MISMATCH" ]; then
  echo "FAIL: $MISMATCH"
  FAIL=1
else
  echo "PASS: STYLES 与 style.css 映射一致"
fi

echo ""
if [ $FAIL -ne 0 ]; then echo "结果：CI 红（存在 FAIL）"; exit 1; fi
echo "结果：CI 绿（三项全过）"
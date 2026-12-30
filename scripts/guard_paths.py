#!/usr/bin/env python3
"""guard_paths.py — 受保护路径机器闸（PoseWear 工作台版，参照 kingiu/cloudtv）。

受保护路径清单内的文件被 PR 触碰时，除非 PR 带 `owner-approved` 标签
（只有 owner 有权使用），否则退出码非零并打印命中清单。

接线方式：CI workflow（pw-ci.yml）前置步骤——失败即 CI 红，阻塞自动合并。
check_paths() 是判定唯一权威实现，被本脚本 CI 模式与 merge_gate.py 共用。

用法：
  python3 scripts/guard_paths.py --pr <PR号>            # CI 模式（gh pr files）
  python3 scripts/guard_paths.py --files f1 f2 ...     # 本地判定（无网络）
  python3 scripts/guard_paths.py --list-protected     # 打印清单

退出码：0 = 放行；1 = 命中且无 owner 放行；2 = 环境错误。
"""
import argparse
import subprocess
import sys

REPO = "kingiu/posewear"

PROTECTED_PATHS = [
    # 闸门自身——改闸门必须 owner 批准
    "scripts/merge_gate.py",
    "scripts/guard_paths.py",
    "scripts/pw-ci.sh",
    # 上游同步机制——破坏则预览/测试全挂
    "scripts/catalog-source.mjs",
    # 安全白名单
    "functions/api/proxy.js",
    # 12 库注册表三处同步点（catalog.js 改动必须三处一致，机器无法全自动核对，交 owner）
    "src/catalog.js",
    # 章程与角色提示词（修正案机制管辖）
    "docs/agents/team-charter.md",
    "docs/agents/orca-dev-bot.md",
]


def check_paths(files, has_owner_approved=False):
    """返回 (hits, ok)。hits=命中的受保护路径；ok=是否放行。"""
    hits = []
    for f in files:
        for p in PROTECTED_PATHS:
            if f == p or f.startswith(p + "/"):
                hits.append(f)
                break
    if not hits:
        return [], True
    return hits, bool(has_owner_approved)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pr", type=int)
    g.add_argument("--files", nargs="+")
    g.add_argument("--list-protected", action="store_true")
    ap.add_argument("--owner-approved", action="store_true", help="本地判定时手动声明 owner 放行")
    args = ap.parse_args()

    if args.list_protected:
        for p in PROTECTED_PATHS:
            print(p)
        sys.exit(0)

    has_owner = args.owner_approved
    if args.pr:
        try:
            r = subprocess.run(
                ["gh", "pr", "view", str(args.pr), "--repo", REPO, "--json", "files,labels"],
                capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                print(f"环境错误：gh pr view 失败\n{r.stderr}", file=sys.stderr)
                sys.exit(2)
            import json
            data = json.loads(r.stdout)
            files = [f["path"] for f in data.get("files", [])]
            has_owner = has_owner or any(l.get("name") == "owner-approved" for l in data.get("labels", []))
        except Exception as e:
            print(f"环境错误：{e}", file=sys.stderr)
            sys.exit(2)
    else:
        files = args.files

    hits, ok = check_paths(files, has_owner_approved=has_owner)
    if ok:
        if hits:
            print(f"命中受保护路径但 owner-approved 放行: {hits}")
        sys.exit(0)
    print("FAIL: 命中受保护路径且无 owner-approved 标签：")
    for h in hits:
        print(f"  - {h}")
    sys.exit(1)


if __name__ == "__main__":
    main()
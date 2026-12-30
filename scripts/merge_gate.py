#!/usr/bin/env python3
"""合并执行闸门（PoseWear 工作台版，参照 kingiu/cloudtv scripts/merge_gate.py）。

设计原则：把关靠机器，不靠 bot 自觉。自动合并只准通过本脚本；前置校验
全部通过才能 merge，任一不过直接拒绝——没有任何绕过校验执行合并的路径。

校验项（PR → main）：
  ① PR 存在且基分支为 main
  ② 审查结论存在且指向 PR 最新 head commit（原生 APPROVED，或 COMMENT
     首行「结论：APPROVE/REJECT」——单账号限制下落档格式）
  ③ CI 门禁在该 head commit 上全绿（check-runs 全 success 且至少一个）
  ④ 受保护路径未触碰（guard_paths.check_paths，或 PR 带 owner-approved 标签）
  ⑤ 禁区路径命中时必须有 owner-approved 标签（catalog-source.mjs /
     proxy.js / guard_paths.py / merge_gate.py 自身）

用法：
  python3 scripts/merge_gate.py --pr N --dry-run   # 只校验不合并
  python3 scripts/merge_gate.py --pr N             # 校验通过即合并（本地 merge + push）

退出码：0 = 校验通过（dry-run）/ 合并完成；1 = 校验未过（拒绝合并）；
       2 = 环境错误（gh/网络不可用等——此时同样不合并，宁可停不可错）。
"""
import argparse
import json
import re
import subprocess
import sys

REPO = "kingiu/posewear"
BASE_BRANCH = "main"

EXIT_OK = 0
EXIT_REJECTED = 1
EXIT_ENV_ERROR = 2


class Gate:
    def __init__(self):
        self.checks = []
        self.evidence = {}

    def check(self, name, ok, detail):
        self.checks.append((name, ok, detail))
        return ok

    @property
    def all_passed(self):
        return all(ok for _, ok, _ in self.checks)

    def report(self):
        w = max(len(n) for n, _, _ in self.checks) if self.checks else 8
        for name, ok, detail in self.checks:
            mark = "PASS" if ok else "FAIL"
            print(f"  [{mark}] {name.ljust(w)}  {detail}")


def run(cmd, **kw):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, **kw)
        return p.returncode, p.stdout
    except FileNotFoundError:
        print(f"环境错误：{cmd[0]} 不可用（安装 gh / git 后重试）", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    except subprocess.TimeoutExpired:
        print(f"环境错误：{' '.join(cmd[:3])}... 超时", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)


def gh_json(args):
    code, out = run(["gh", "api"] + args)
    if code != 0:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def get_pr(num):
    return gh_json(["repos/%s/pulls/%d" % (REPO, num)])


def get_reviews(num):
    return gh_json(["repos/%s/pulls/%d/reviews" % (REPO, num)])


def get_pr_files(num):
    return gh_json(["repos/%s/pulls/%d/files?per_page=100" % (REPO, num)])


def get_pr_labels(num):
    pr = gh_json(["repos/%s/pulls/%d" % (REPO, num)])
    if pr is None:
        return []
    return [l.get("name", "") for l in pr.get("labels", [])]


def get_status(sha):
    data = gh_json(["repos/%s/commits/%s/check-runs" % (REPO, sha)])
    if data is None:
        return None
    runs = data.get("check_runs", [])
    return [(r.get("name"), r.get("conclusion")) for r in runs]


def verdict_of(review):
    state = review.get("state")
    if state == "APPROVED":
        return "APPROVE"
    if state == "CHANGES_REQUESTED":
        return "REJECT"
    if state == "COMMENTED":
        for line in (review.get("body") or "").splitlines():
            m = re.match(r"^\s*#*\s*结论\s*[:：]\s*(APPROVE|REJECT)", line, re.IGNORECASE)
            if m:
                return m.group(1).upper()
        return None
    return None


def git(*args):
    return run(["git"] + list(args))


def main():
    parser = argparse.ArgumentParser(description="PoseWear 工作台合并执行闸门")
    parser.add_argument("--pr", type=int, required=True, metavar="N", help="PR → main 合并")
    parser.add_argument("--dry-run", action="store_true", help="只校验不合并")
    args = parser.parse_args()

    gate = Gate()
    pr = get_pr(args.pr)
    if pr is None:
        print("环境错误：PR 信息拉取失败（gh 网络/权限）", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    head_sha = pr["head"]["sha"]
    base = pr["base"]["ref"]
    gate.evidence["head_sha"] = head_sha
    print(f"== PR #{args.pr} → {base} ==")

    gate.check("基分支=main", base == BASE_BRANCH, f"base={base}")

    # ② 审查结论
    reviews = get_reviews(args.pr) or []
    conclusive = [r for r in reviews if verdict_of(r)]
    latest = conclusive[-1] if conclusive else None
    if latest is None:
        gate.check("正式审查结论存在", False, "无 APPROVED/CHANGES_REQUESTED/结论首行 COMMENT")
    else:
        v = verdict_of(latest)
        asha = latest.get("commit_id")
        detail = f"{v} commit={str(asha)[:12]} head={head_sha[:12]}"
        if str(asha) != str(head_sha):
            gate.check("结论指向最新提交", False, detail + "  <- 有新 push，退回重审")
        elif v == "REJECT":
            gate.check("审查结论", False, detail + "  <- 最新结论为 REJECT")
        else:
            gate.check("审查结论", True, detail)

    # ③ CI 全绿
    runs = get_status(head_sha)
    if runs is None:
        gate.check("CI 状态可获取", False, "check-runs 拉取失败")
    elif not runs:
        gate.check("CI 状态", False, "该提交无任何 check-run（CI 未跑）")
    else:
        bad = [n for n, c in runs if c != "success"]
        gate.check("CI 全绿", not bad, f"{len(runs)} 个 check" + (f"，未过: {bad}" if bad else " 全部 success"))

    # ④⑤ 受保护路径 + owner-approved 标签
    files_data = get_pr_files(args.pr)
    labels = get_pr_labels(args.pr)
    has_owner = "owner-approved" in labels
    if files_data is None:
        gate.check("PR 文件清单可获取", False, "gh pr files 拉取失败")
    else:
        changed = [f["filename"] for f in files_data]
        sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
        try:
            from guard_paths import check_paths
            hits, ok_guard = check_paths(changed, has_owner_approved=has_owner)
        except ImportError:
            hits = [f for f in changed if f.startswith(("scripts/merge_gate", "scripts/guard_paths"))]
            ok_guard = has_owner or not hits
        gate.check("受保护路径", ok_guard,
                   ("命中且放行: " + ",".join(hits)) if (ok_guard and hits) else
                   ("命中未放行: " + ",".join(hits) if hits else "无触碰"))

    gate.report()
    if not gate.all_passed:
        print("结果：拒绝合并（存在 FAIL 项）")
        sys.exit(EXIT_REJECTED)

    # 执行合并（与 cloudtv 同款：fetch PR head → detached checkout base → merge → push）
    if args.dry_run:
        code, out = git("fetch", "origin", BASE_BRANCH, "--quiet")
        _, head = git("rev-parse", "origin/" + BASE_BRANCH)
        print(f"  [DRY] 将在 origin/{BASE_BRANCH}（{(head or '').strip()[:12]}）上 merge PR #{args.pr}（{head_sha[:12]}），未执行")
        print("结果：校验全过（dry-run，未合并）")
        sys.exit(EXIT_OK)

    code, _ = git("fetch", "origin", BASE_BRANCH, "--quiet")
    if code != 0:
        print("环境错误：fetch origin/main 失败", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    _, base_sha = git("rev-parse", "origin/" + BASE_BRANCH)
    code, _ = git("fetch", "origin", "pull/%d/head:pr-%d" % (args.pr, args.pr), "--quiet")
    if code != 0:
        print("FAIL: 拉取 PR head 失败", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    code, _ = git("checkout", "--detach", (base_sha or "").strip(), "--quiet")
    if code != 0:
        print("FAIL: checkout main@%s 失败" % (base_sha or "?")[:12], file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    _, before = git("rev-parse", "HEAD")
    code, _ = git("merge", "pr-%d" % args.pr, "--no-edit")
    if code != 0:
        git("merge", "--abort", "--quiet")
        print("FAIL: merge 冲突——已终止，交回 owner 裁决", file=sys.stderr)
        sys.exit(EXIT_REJECTED)
    code, _ = git("push", "origin", "HEAD:%s" % BASE_BRANCH, "--quiet")
    if code != 0:
        print("FAIL: push main 失败（本地已合并未推送，交 owner 处置）", file=sys.stderr)
        sys.exit(EXIT_ENV_ERROR)
    _, after = git("rev-parse", "origin/" + BASE_BRANCH)
    print(f"  [MERGED] main: {(before or '').strip()[:12]} -> {after.strip()[:12]}")
    print("结果：合并完成并已推送")
    sys.exit(EXIT_OK)


if __name__ == "__main__":
    main()
"""allocateChapterQuota 单元测试（不连库）"""
import ast
import sys

src = open("commFunc.py", encoding="utf-8").read()
tree = ast.parse(src)
wanted = {"_safeChapterRatio", "allocateChapterQuota"}
nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
module = ast.Module(body=nodes, type_ignores=[])
ns = {}
exec(compile(module, "<extract>", "exec"), ns)
allocate = ns["allocateChapterQuota"]

fail = []


def check(name, total, avail, weights, expect_sum=None, expect=None):
    got = allocate(total, avail, weights)
    s = sum(got.values())
    target = min(total, sum(avail.values())) if expect_sum is None else expect_sum
    if s != target:
        fail.append(f"{name}: 合计 {s} != 期望 {target} | {got}")
    for c, v in got.items():
        if v > avail[c]:
            fail.append(f"{name}: {c} 分配 {v} 超过可用 {avail[c]}")
        if v < 0:
            fail.append(f"{name}: {c} 出现负值")
    if expect:
        for c, (lo, hi) in expect.items():
            v = got.get(c, 0)
            if not (lo <= v <= hi):
                fail.append(f"{name}: {c}={v} 不在 [{lo},{hi}] | {got}")
    print(f"{name}: total={total} avail={avail} weights={weights} -> {got} (sum={s})")
    return got


# 1. 权重全相同 -> 按题量比例（42:30:14 抽 20 -> 约 9:6:3）
check("同权重-按题量比例", 20, {"A": 42, "B": 30, "C": 14}, {"A": 5, "B": 5, "C": 5},
      expect={"A": (8, 10), "B": (5, 7), "C": (2, 4)})

# 2. 权重差异化: A 权重 10, B 权重 5, 题量相同 -> A 约为 B 的 2 倍
check("权重10vs5", 30, {"A": 100, "B": 100}, {"A": 10, "B": 5},
      expect={"A": (19, 21), "B": (9, 11)})

# 3. 权重 10 vs 5 vs 5 (题量相同) -> 10 的那章约占一半
check("三章10/5/5", 40, {"A": 100, "B": 100, "C": 100}, {"A": 10, "B": 5, "C": 5},
      expect={"A": (19, 21)})

# 4. 某章容量不足, 溢出到其他章
check("小章节溢出", 30, {"A": 100, "B": 100, "C": 2}, {"A": 5, "B": 5, "C": 10},
      expect={"C": (2, 2)})

# 5. 总可用 < 配额 -> 全部取完
check("题量不足", 50, {"A": 10, "B": 5}, {"A": 10, "B": 5}, expect_sum=15)

# 6. 权重 0 兜底: 仅在正常章节不够时才用
got = check("权重0兜底-不够", 50, {"A": 10, "B": 40}, {"A": 5, "B": 0})
if got.get("B", 0) != 40:
    fail.append(f"权重0兜底-不够: B 应被抽满 40, 实际 {got.get('B')}")

got = check("权重0兜底-充足", 20, {"A": 100, "B": 100}, {"A": 5, "B": 0})
if got.get("B", 0) != 0:
    fail.append(f"权重0兜底-充足: B 不应被抽, 实际 {got.get('B')}")

# 7. 只有权重 0 的章节
check("只有权重0", 10, {"A": 100}, {"A": 0}, expect={"A": (10, 10)})

# 8. 空输入 / 0 配额
check("空配额", 0, {"A": 10}, {"A": 5})
check("空可用", 10, {}, {})
check("非法权重", 10, {"A": 10}, {"A": "abc"}, expect={"A": (10, 10)})

# 9. 配额大于题量且权重差距大 -> 仍要抽满
check("权重差但需抽满", 100, {"A": 60, "B": 60}, {"A": 10, "B": 1}, expect_sum=100)

# 10. 随机压力测试: 合计必须 == min(配额, 总可用)
import random
for _ in range(300):
    n = random.randint(1, 6)
    avail = {f"C{i}": random.randint(0, 30) for i in range(n)}
    weights = {f"C{i}": random.choice([0, 1, 3, 5, 8, 10]) for i in range(n)}
    total = random.randint(1, 120)
    got = allocate(total, avail, weights)
    if sum(got.values()) != min(total, sum(avail.values())):
        fail.append(f"fuzz: total={total} avail={avail} weights={weights} -> {got}")
        break
    if any(got[c] > avail[c] for c in got):
        fail.append(f"fuzz 超容量: {got} vs {avail}")
        break

print()
if fail:
    print("FAILED:")
    for f in fail:
        print(" -", f)
    sys.exit(1)
print("ALL PASSED")

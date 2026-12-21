"""Local practice metrics. Event times in microseconds, stable sorting for ties."""

import bisect
import csv
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from sevenreview.input.capture import KEYS

PATTERNS = ["123", "321", "4567", "7654", "4321", "3456", "1234567", "7654321"]
FINGERS = ["左中", "左人", "左親", "右人", "右親", "右中", "右薬"]
CHOICE = ["不明"] + [h + f for h in "左右" for f in "親人中薬小"]


def transform(points: Sequence[Sequence[int]]) -> tuple[float, float] | None:
    if not points:
        return None
    x, y = points[0]
    rate = 1
    if len(points) == 2:
        a, b = points[1]
        if a <= x or b <= y:
            raise ValueError("終了点は開始点より後に指定してください")
        rate = (b - y) / (a - x)
    return rate, y - rate * x


def project(events, points, game_ms=0):
    tr = transform(points)
    if tr is None:
        return []
    a, b = tr
    out = []
    for e in events:
        z = dict(e)
        for k in ("t", "end"):
            if k in z:
                z[k] = round(e[k] * a + b + 1000 * game_ms)
        out.append(z)
    return out


def import_expected(file: str | Path) -> list[dict]:
    with open(file, encoding="utf-8-sig", newline="") as fp:
        rows = [
            dict(t=round(float(r["time_ms"]) * 1000), key=r["key"].strip(), source="期待")
            for r in csv.DictReader(fp)
        ]
    if not rows or any(e["key"] not in KEYS or e["t"] < 0 for e in rows):
        raise ValueError("time_ms,key を確認してください")
    return sorted(rows, key=lambda e: e["t"])


def grouped(events, chord):
    es = sorted(events, key=lambda e: e["t"])
    out = []
    i = 0
    while i < len(es):
        j = i + 1
        while j < len(es) and es[j]["t"] - es[i]["t"] <= chord:
            j += 1
        out.extend(
            dict(e, chord=j - i > 1, group=i) for e in sorted(es[i:j], key=lambda e: e["key"])
        )
        i = j
    return out


def align(E: list[dict], A: list[dict], tol: int) -> dict[int, int]:
    # Sparse weighted longest common subsequence. Fenwick prefixes retain a path.
    n = len(A)
    tree = [(0, None)] * (n + 1)

    def best(j):
        r = (0, None)
        while j:
            if tree[j][0] > r[0]:
                r = tree[j]
            j -= j & -j
        return r

    def put(j, r):
        while j <= n:
            if r[0] > tree[j][0]:
                tree[j] = r
            j += j & -j

    span = max(200000, 3 * tol)
    times = sorted((e["t"], j) for j, e in enumerate(A))
    for i, e in enumerate(E):
        t = e["t"]
        lo = bisect.bisect_left(times, (t - span, -1))
        hi = bisect.bisect_right(times, (t + span, n))
        for j in sorted((j for _, j in times[lo:hi] if A[j]["key"] == e["key"]), reverse=True):
            weight, path = best(j)
            put(j + 1, (weight + 2 - abs(A[j]["t"] - t) / span, (i, j, path)))
    matches = {}
    path = best(n)[1]
    while path:
        i, j, path = path
        matches[i] = j
    return matches


def compare(expected, actual, tol=50000, chord=12000):
    E, A = grouped(expected, chord), grouped(actual, chord)
    pairs = align(E, A, tol)
    missing = set(range(len(E))) - pairs.keys()
    extra = set(range(len(A))) - set(pairs.values())
    status = ["抜け"] * len(E)
    for i, j in pairs.items():
        dt = A[j]["t"] - E[i]["t"]
        status[i] = "正常" if abs(dt) <= tol else ("早い" if dt < 0 else "遅い")
    inversions = {}
    for i in sorted(missing):
        candidates = [
            j
            for j in extra
            if E[i]["key"] == A[j]["key"] and abs(E[i]["t"] - A[j]["t"]) <= max(250000, 3 * tol)
        ]
        if not candidates:
            continue
        j = min(candidates, key=lambda j: abs(E[i]["t"] - A[j]["t"]))
        crossed = [k for k, actual_index in pairs.items() if (k - i) * (actual_index - j) < 0]
        if crossed:
            status[i] = "同時化"
            for k in crossed:
                if A[j]["group"] == A[pairs[k]]["group"]:
                    if status[k] != "順序違い":
                        status[k] = "同時化"
                elif E[i]["group"] != E[k]["group"]:
                    status[i] = status[k] = "順序違い"
                else:
                    dt = A[j]["t"] - E[i]["t"]
                    status[i] = "正常" if abs(dt) <= tol else ("早い" if dt < 0 else "遅い")
            inversions[i] = j
            extra.remove(j)
    # Retain time deltas for the separately identified swaps. The ordered
    # alignment is fixed before these annotations are attached.
    pairs.update(inversions)
    groups = {}
    for i, j in pairs.items():
        if A[j]["chord"]:
            groups.setdefault(A[j]["group"], []).append(i)
    for indices in groups.values():
        if len({E[i]["group"] for i in indices}) > 1 and len({E[i]["key"] for i in indices}) > 1:
            for i in indices:
                if status[i] != "順序違い":
                    status[i] = "同時化"
    return E, A, pairs, status, sorted(extra)


def intervals(es):
    return [round((b["t"] - a["t"]) / 1000, 1) for a, b in zip(es, es[1:])]


def patterns(es):
    seq = "".join(e["key"] if not e["chord"] and len(e["key"]) == 1 else "_" for e in es)
    for pat in PATTERNS:
        i = seq.find(pat)
        while i >= 0:
            yield pat, i
            i = seq.find(pat, i + 1)


def report(expected: list[dict], actual: list[dict], tol: int, chord: int) -> str:
    E, A, m, s, extra = compare(expected, actual, tol, chord)
    base = E or A
    lines = []
    if E:
        good = s.count("正常")
        lines += [
            f"期待打の成功率  ±{tol / 1000:g} ms   {good}/{len(E)} 打  {good / len(E):.1%}",
            f"抜け {s.count('抜け')}   余分 {len(extra)}   順序違い {s.count('順序違い')} 打",
        ]
        if "同時化" in s:
            lines.append(f"別々のノーツが同時入力になった候補  {s.count('同時化')} 打")
        for i, e in enumerate(E):
            dt = f"  {(A[m[i]]['t'] - e['t']) / 1000:+.1f} ms" if i in m else ""
            lines.append(f"{i + 1}打目  {e['key']}  {s[i]}{dt}")
        for j in extra:
            lines.append(f"余分  {A[j]['key']}  実{j + 1}打目  {A[j]['t'] / 1e6:.3f} 秒")
    else:
        lines += ["期待譜面なし  ｜  順番と間隔のみ"]
    actual = sorted(A, key=lambda e: e["t"])
    lines += [
        "",
        "実入力  " + (" → ".join(e["key"] for e in actual) or "なし"),
        "間隔 (ms)  " + (" / ".join(map(str, intervals(actual))) or "—"),
    ]
    for a, b in zip(A, A[1:]):
        if {a["key"], b["key"]} == {"3", "4"} and not (a["chord"] or b["chord"]):
            lines.append(f"受け渡し {a['key']}→{b['key']}   {(b['t'] - a['t']) / 1000:.1f} ms")
    lines += [
        "",
        f"同時押し (≤{chord / 1000:g} ms)   期待 {sum(e['chord'] for e in E)} 打 / 実 {sum(e['chord'] for e in A)} 打",
        "階段別  " + ("期待列を集計" if E else "実入力を集計"),
    ]
    counts = Counter()
    breaks = {}
    for pat, i in patterns(base):
        counts[pat] += 1
        if E:
            for k in range(len(pat)):
                if s[i + k] != "正常":
                    breaks.setdefault(pat, Counter())[f"{k + 1}打目 {pat[k]}鍵 {s[i + k]}"] += 1
            for j in extra:
                if E[i]["t"] <= A[j]["t"] <= E[i + len(pat) - 1]["t"]:
                    pos = sum(e["t"] <= A[j]["t"] for e in E[i : i + len(pat)])
                    breaks.setdefault(pat, Counter())[f"{pos}打目の後 {A[j]['key']} 余分"] += 1
    for p in PATTERNS:
        lines.append(f"{p}   × {counts[p]}")
        for k, c in breaks.get(p, {}).items():
            lines.append(f"   {k}  × {c}")
    return "\n".join(lines)

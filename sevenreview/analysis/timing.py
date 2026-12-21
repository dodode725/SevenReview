"""Build one time-referenced result per expected hit or unmatched press."""

import csv

from sevenreview.analysis.stairs import compare, patterns

COLORS = {
    "正常": "#64e0bf",
    "抜け": "#ff737d",
    "余分": "#ffac67",
    "順序違い": "#f793e1",
    "同時化": "#c9a1ff",
    "早い": "#6bbcff",
    "遅い": "#ffca68",
    "未照合": "#9dacf9",
}


def relevant(expected, actual):
    if not expected or not all(e.get("auto") for e in expected):
        return actual
    # Exclude scratch and inputs outside the visually estimated passage.
    zones = []
    for e in sorted(expected, key=lambda e: e["t"]):
        t = e["t"]
        if not zones or t - zones[-1][1] > 1800000:
            zones.append([t, t])
        else:
            zones[-1][1] = t
    return [
        e
        for e in actual
        if e["key"].isdigit() and any(a - 200000 <= e["t"] <= b + 200000 for a, b in zones)
    ]


def make_rows(
    expected: list[dict],
    actual: list[dict],
    tol: int = 50000,
    chord: int = 12000,
    judges: dict | None = None,
) -> list[dict]:
    if not expected:
        return []
    actual = relevant(expected, actual)
    E, A, pairs, states, extras = compare(expected, actual, tol, chord)
    pats = {}
    for pat, i in patterns(E):
        if any(E[k + 1]["t"] - E[k]["t"] > 600000 for k in range(i, i + len(pat) - 1)):
            continue
        for k in range(len(pat)):
            pats.setdefault(i + k, []).append((pat, k + 1, E[i]["t"], E[i + len(pat) - 1]["t"]))
    rows = []

    def append(e, a, state, pattern):
        hit = e or a
        ident = f"{'N' if e else 'A'}-{hit['key']}-{hit['t']}"
        rows.append(
            dict(
                t=hit["t"],
                key=hit["key"],
                expected=e,
                actual=a,
                state=state,
                pattern=pattern,
                delta=(a["t"] - e["t"]) / 1000 if a and e else None,
                uid=ident,
                judge=(judges or {}).get(ident, ""),
            )
        )

    for i, e in enumerate(E):
        append(
            e,
            A[pairs[i]] if i in pairs else None,
            states[i] if actual else "未照合",
            sorted(pats.get(i, []), key=lambda p: -len(p[0])),
        )
    for j in extras:
        a = A[j]
        adjacent = []
        for pat, i in patterns(E):
            if E[i]["t"] <= a["t"] <= E[i + len(pat) - 1]["t"]:
                k = sum(x["t"] <= a["t"] for x in E[i : i + len(pat)])
                adjacent.append((pat, k, E[i]["t"], E[i + len(pat) - 1]["t"]))
        append(None, a, "余分", adjacent)
    return sorted(rows, key=lambda r: r["t"])


def mark(r):
    dt = r["delta"]
    if dt is None:
        return r["state"]
    return f"{dt:+.0f} ms"


def write_rows(path, rows, tol, chord=12, offset=0):
    with open(path, "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "鍵",
                "期待_ms",
                "実入力_ms",
                "差_実−期待_ms",
                "独自判定",
                "許容_ms",
                "同時幅_ms",
                "期待の出所",
                "入力の出所",
                "実際の指",
                "階段と位置",
                "ゲーム表示_手動",
                "USB補正_ms",
                "追跡フレーム数",
            ]
        )
        for r in rows:
            e, a = r["expected"], r["actual"]
            w.writerow(
                [
                    r["key"],
                    e["t"] / 1000 if e else "",
                    a["t"] / 1000 if a else "",
                    r["delta"] if r["delta"] is not None else "",
                    r["state"],
                    tol,
                    chord,
                    ("映像推定" if e.get("auto") else "手動・CSV") if e else "",
                    a["source"] if a else "",
                    a.get("finger", "") if a else "",
                    " / ".join(
                        f"{p} {k}打目" + ("の後" if not e else "") for p, k, *_ in r["pattern"]
                    ),
                    r["judge"],
                    offset if a and a["source"] == "USB" else "",
                    e.get("frames", "") if e else "",
                ]
            )

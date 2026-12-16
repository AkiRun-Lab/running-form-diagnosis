"""手前側の関節角度（膝・股関節・肘）の系列・集約値・キーフレームを計算する純粋モジュール。

骨格オーバーレイ機能（v1.14.0予定）の土台（STEP B）。numpyのみに依存し、
Streamlit・cv2・mediapipeには依存しない。入力は src/measurement.py の collect() が
返す analysis 辞書（縮小フレーム基準のpx座標・visibility・元フレーム番号・秒）。

既存5指標の計算には一切関与しない。呼び出し側（measurement.py）が例外を握りつぶし、
失敗時は pose=None にして既存結果をそのまま返す。

角度の定義:
- knee_flexion  : 180 − ∠(hip, knee, ankle)。0=伸展、大きいほど曲がる
- hip_angle     : 体幹線（hip→shoulder）を下向きに延長した線と太もも（hip→knee）の
                  符号付き角度。進行方向側に太ももが出ていれば正（屈曲）、後ろなら負（伸展）
- elbow_angle   : ∠(shoulder, elbow, wrist)

参照：docs/pose-metrics-design.md
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

# --- 定数 ---

# 信頼度ゲート（共通）
_MIN_VISIBILITY_MEDIAN = 0.5   # 手前側の該当点のvisibility中央値の下限
_MIN_VALID_FRAME_RATIO = 0.8   # 角度が計算できたフレームの割合の下限

# 妥当域（度）。域外は reliable=False
_KNEE_FLEXION_RANGE = (0.0, 170.0)
_HIP_EXTENSION_RANGE = (-10.0, 60.0)   # hip_extension_max（正=伸展）の妥当域
_ELBOW_ANGLE_RANGE = (30.0, 180.0)

_HIP_EXT_PERCENTILE = 5.0      # 最も後ろに振れた股関節角度（P5）
_KNEE_SWING_PERCENTILE = 95.0  # 遊脚の最大膝屈曲（P95）

# 脚の割り当て補正（MediaPipe lite の側面での左右取り違え対策）
_LENGTH_TOLERANCE = 0.25       # 太もも・すねの長さが基準長から±25%を超えたフレームは角度をNoneに
_LENGTH_BASE_WINDOW_SEC = 1.0  # 基準長は各フレームの前後0.5秒（計1秒）の移動中央値（遠近・カーブで人物の大きさが変わるため）
_CONTINUITY_WEIGHT = 1.0       # Viterbiの連続性コスト（人物高で正規化した移動量）の重み
_MISSING_POINT_COST = 2.0      # 状態に必要な点が欠けているときの長さコスト
_NEAR_PREFERENCE = 0.02        # 毎フレーム、生の手前側以外の状態に加える微小コスト（同長の脚での不要な入替え防止）
_INITIAL_NEAR_BIAS = 0.2       # 初期フレームで「手前側の割り当て」以外に加えるコスト

# 手前側判定・信頼度に使う点
_NEAR_SIDE_POINTS = ("shoulder", "hip", "knee", "ankle", "elbow", "wrist")
# キーフレームに保存する描画用ランドマーク（キー名 -> 点名）
_KEYFRAME_POINTS = {
    "shoulder": "shoulder", "elbow": "elbow", "wrist": "wrist",
    "hip": "hip", "knee": "knee", "ankle": "ankle",
    "heel": "heel", "foot_index": "toe",
}


def angle_3pt(a, b, c) -> Optional[float]:
    """bを頂点とする∠abc（度・0〜180）。いずれかがNone、または退化していればNone。"""
    if a is None or b is None or c is None:
        return None
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1 = math.hypot(*v1)
    n2 = math.hypot(*v2)
    if n1 < 1e-9 or n2 < 1e-9:
        return None
    cos = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    return float(math.degrees(math.acos(max(-1.0, min(1.0, cos)))))


def _vis_values(analysis: dict, prefix: str, name: str) -> list:
    return [v for v in analysis.get(f"{prefix}_{name}_vis", []) if v is not None]


def choose_near_side(analysis: dict) -> str:
    """左右それぞれの（肩・腰・膝・足首・肘・手首）visibility平均を比べ、大きい側を返す。

    同値なら "left"。データが無い側は平均0扱い。
    """
    means = {}
    for side, prefix in (("left", "l"), ("right", "r")):
        vals = []
        for name in _NEAR_SIDE_POINTS:
            vals.extend(_vis_values(analysis, prefix, name))
        means[side] = float(np.mean(vals)) if vals else 0.0
    return "right" if means["right"] > means["left"] else "left"


def _smooth_default(series: list, window: int) -> list:
    """measurement._smooth と同等の単純移動平均（Noneは除外して平均）。"""
    n = len(series)
    out = []
    half = window // 2
    for i in range(n):
        vals = [series[j] for j in range(max(0, i - half), min(n, i + half + 1))
                if series[j] is not None]
        out.append(sum(vals) / len(vals) if vals else None)
    return out


def _metric_default(value, unit, reliable, detail) -> dict:
    return {
        "value": None if value is None else round(float(value), 2),
        "unit": unit,
        "reliable": bool(reliable) if value is not None else False,
        "detail": detail,
    }


def hip_angle_signed(shoulder, hip, knee, forward_sign: float) -> Optional[float]:
    """体幹線（hip→shoulder）を下向きに延長した線と太もも（hip→knee）の符号付き角度。

    画像座標（y下向き）で、体幹の延長方向 d = hip − shoulder、太もも t = knee − hip。
    進行方向を+xに揃える（forward_sign を x に掛ける）と、直立（d=(0,+1)）で太ももが
    前（+x）へ出るとき正になる（屈曲）。後ろへ出れば負（伸展）。
    """
    if shoulder is None or hip is None or knee is None:
        return None
    dx = (hip[0] - shoulder[0]) * forward_sign
    dy = hip[1] - shoulder[1]
    tx = (knee[0] - hip[0]) * forward_sign
    ty = knee[1] - hip[1]
    if math.hypot(dx, dy) < 1e-9 or math.hypot(tx, ty) < 1e-9:
        return None
    return float(math.degrees(math.atan2(dy * tx - dx * ty, dx * tx + dy * ty)))


def _gate(vis_median: Optional[float], valid_ratio: float, value: Optional[float],
          value_range: tuple) -> tuple[bool, list]:
    """共通の信頼度ゲート。(reliable, 未達理由リスト) を返す。"""
    reasons = []
    if vis_median is None or vis_median < _MIN_VISIBILITY_MEDIAN:
        reasons.append(f"visibility中央値が{_MIN_VISIBILITY_MEDIAN}未満")
    if valid_ratio < _MIN_VALID_FRAME_RATIO:
        reasons.append(f"有効フレーム率{valid_ratio * 100:.0f}%が{_MIN_VALID_FRAME_RATIO * 100:.0f}%未満")
    if value is not None and not (value_range[0] <= value <= value_range[1]):
        reasons.append(f"値が{value_range[0]:.0f}〜{value_range[1]:.0f}°の範囲外")
    return (not reasons), reasons


def _nearest_index(series: list, target: float, candidates=None) -> Optional[int]:
    """seriesの中でtargetに最も近い値を持つindex（同差は先のindex）。候補なしならNone。"""
    best, best_diff = None, None
    idxs = candidates if candidates is not None else range(len(series))
    for i in idxs:
        v = series[i]
        if v is None:
            continue
        d = abs(v - target)
        if best_diff is None or d < best_diff:
            best, best_diff = i, d
    return best


def _round_list(series: list) -> list:
    return [None if v is None else round(float(v), 1) for v in series]


def compute_pose(
    analysis: dict,
    view: str,
    contacts: dict,
    min_contacts: int = 6,
    smoothing_window: int = 3,
    smooth_fn=None,
    metric_fn=None,
    frame_size=(None, None),
) -> Optional[dict]:
    """手前側の角度系列・集約値・キーフレームを計算する。側面以外はNone。

    contacts: {"left": [接地開始index...], "right": [...]}（analysis相対index。
    measurement側の既存接地検出結果を再利用して受け取る）
    戻り値はPython標準型のみ（numpy型を含まない）。
    """
    if view not in ("side_left", "side_right"):
        return None
    smooth_fn = smooth_fn or _smooth_default
    metric_fn = metric_fn or _metric_default

    near = choose_near_side(analysis)
    p = "l" if near == "left" else "r"
    forward_sign = 1.0 if view == "side_right" else -1.0

    n = len(analysis["valid"])
    valid = analysis["valid"]

    far = "r" if p == "l" else "l"

    def raw(side_p, name, i):
        series = analysis.get(f"{side_p}_{name}")
        if series is None or not valid[i]:
            return None
        return series[i]

    def dist(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    # --- 人物高（鼻y〜足の最下点yの中央値）：連続性コストの正規化とクロップに使う ---
    heights = []
    for i in range(n):
        nose_i = analysis["nose"][i] if valid[i] else None
        if nose_i is None:
            continue
        ys = [v[1] for side_p in ("l", "r") for nm in ("ankle", "heel", "toe")
              for v in [raw(side_p, nm, i)] if v is not None]
        if ys and max(ys) > nose_i[1]:
            heights.append(max(ys) - nose_i[1])
    person_height = round(float(np.median(heights)), 1) if heights else None

    # --- 脚の割り当て補正（Viterbi） ---
    # 状態＝(膝をどちら側から取るか, 足部グループ ankle/heel/toe をどちら側から取るか)。
    # 膝と足部は同じ物理脚から取る（混合状態は、存在しない脚を作って偽の屈曲を生むため禁止）
    states = [(p, p), (far, far)]   # 先頭が「生の手前側」（同コストなら優先）
    thighs, shanks = [], []
    for i in range(n):
        hp = raw(p, "hip", i)
        for sd in (p, far):
            kn, an = raw(sd, "knee", i), raw(sd, "ankle", i)
            if hp is not None and kn is not None:
                thighs.append(dist(hp, kn))
            if kn is not None and an is not None:
                shanks.append(dist(kn, an))
    base_t = float(np.median(thighs)) if thighs else 0.0
    base_s = float(np.median(shanks)) if shanks else 0.0

    # フレームごとの基準長：secs基準の移動中央値（左右両脚をまとめる）。窓内にサンプルが無ければ全区間中央値
    secs_arr = np.asarray(analysis["secs"], dtype=float)

    def moving_base(samples, fallback):
        if not samples:
            return [fallback] * n
        ts = np.array([t for t, _ in samples], dtype=float)
        vs = np.array([v for _, v in samples], dtype=float)
        order = np.argsort(ts, kind="stable")
        ts, vs = ts[order], vs[order]
        half = _LENGTH_BASE_WINDOW_SEC / 2.0
        out = []
        for i in range(n):
            lo = np.searchsorted(ts, secs_arr[i] - half, side="left")
            hi = np.searchsorted(ts, secs_arr[i] + half, side="right")
            out.append(float(np.median(vs[lo:hi])) if hi > lo else fallback)
        return out

    th_samples, sh_samples = [], []
    for i in range(n):
        hp = raw(p, "hip", i)
        for sd in (p, far):
            kn, an = raw(sd, "knee", i), raw(sd, "ankle", i)
            if hp is not None and kn is not None:
                th_samples.append((secs_arr[i], dist(hp, kn)))
            if kn is not None and an is not None:
                sh_samples.append((secs_arr[i], dist(kn, an)))
    bt_i = moving_base(th_samples, base_t)
    bs_i = moving_base(sh_samples, base_s)
    h_ref = person_height or ((base_t + base_s) or 1.0)
    chosen = [states[0]] * n
    if base_t > 1e-6 and base_s > 1e-6:
        vidx = [i for i in range(n) if valid[i]]

        def leg_cost(i, ks, fs, miss=_MISSING_POINT_COST):
            hp, kn, an = raw(p, "hip", i), raw(ks, "knee", i), raw(fs, "ankle", i)
            if hp is None or kn is None or an is None:
                return miss
            return abs(dist(hp, kn) - bt_i[i]) / bt_i[i] + abs(dist(kn, an) - bs_i[i]) / bs_i[i]

        def other(sd):
            return far if sd == p else p

        def unary(i, st):
            # 脚A（st）と脚B（もう一方の膝・足部）の両方の長さ一貫性
            pref = 0.0 if st == (p, p) else _NEAR_PREFERENCE
            return pref + leg_cost(i, st[0], st[1]) + leg_cost(i, other(st[0]), other(st[1]), _MISSING_POINT_COST / 2)

        def trans(i0, s0, i1, s1):
            tot = 0.0
            for (k0, f0), (k1, f1) in ((s0, s1), ((other(s0[0]), other(s0[1])), (other(s1[0]), other(s1[1])))):
                kp, ap = raw(k0, "knee", i0), raw(f0, "ankle", i0)
                kc, ac = raw(k1, "knee", i1), raw(f1, "ankle", i1)
                if kp is None or ap is None or kc is None or ac is None:
                    continue
                tot += (dist(kp, kc) + dist(ap, ac)) / h_ref
            return _CONTINUITY_WEIGHT * tot

        if vidx:
            cost = [unary(vidx[0], st) + (0.0 if k == 0 else _INITIAL_NEAR_BIAS)
                    for k, st in enumerate(states)]
            back = []
            for j in range(1, len(vidx)):
                new_cost, ptr = [], []
                for k1, s1 in enumerate(states):
                    best_k, best_c = 0, None
                    for k0, s0 in enumerate(states):
                        c = cost[k0] + trans(vidx[j - 1], s0, vidx[j], s1)
                        if best_c is None or c < best_c - 1e-12:
                            best_k, best_c = k0, c
                    new_cost.append(best_c + unary(vidx[j], s1))
                    ptr.append(best_k)
                cost = new_cost
                back.append(ptr)
            k = min(range(len(states)), key=lambda q: (cost[q], q))
            path = [k]
            for ptr in reversed(back):
                k = ptr[k]
                path.append(k)
            path.reverse()
            for i, k in zip(vidx, path):
                chosen[i] = states[k]

    # 補正後の手前脚（膝・足部）と奥の足部
    near_pts = {nm: [None] * n for nm in ("knee", "ankle", "heel", "toe")}
    far_pts = {nm: [None] * n for nm in ("knee", "ankle", "heel", "toe")}   # 脚B（もう一方の脚）
    leg_swap_frames = 0
    for i in range(n):
        if not valid[i]:
            continue
        ks, fs = chosen[i]
        if (ks, fs) != (p, p):
            leg_swap_frames += 1
        near_pts["knee"][i] = raw(ks, "knee", i)
        far_pts["knee"][i] = raw(far if ks == p else p, "knee", i)
        for nm in ("ankle", "heel", "toe"):
            near_pts[nm][i] = raw(fs, nm, i)
            far_pts[nm][i] = raw(far if fs == p else p, nm, i)

    def pt(name, i):
        if name in near_pts:
            return near_pts[name][i]
        return raw(p, name, i)

    knee_raw, hip_raw, elbow_raw = [], [], []
    knee_raw_b = []   # 脚B（奥側トラック）の膝屈曲
    length_rejected = length_rejected_b = 0

    def len_ok(hp, kn, an, i):
        if base_t > 1e-6 and base_s > 1e-6 and hp is not None and kn is not None and an is not None:
            return not (abs(dist(hp, kn) - bt_i[i]) / bt_i[i] > _LENGTH_TOLERANCE
                        or abs(dist(kn, an) - bs_i[i]) / bs_i[i] > _LENGTH_TOLERANCE)
        return True

    for i in range(n):
        sh, hp, kn = pt("shoulder", i), pt("hip", i), pt("knee", i)
        an, el, wr = pt("ankle", i), pt("elbow", i), pt("wrist", i)
        ok_len = len_ok(hp, kn, an, i)
        if not ok_len:
            length_rejected += 1
        a = angle_3pt(hp, kn, an) if ok_len else None
        knee_raw.append(None if a is None else 180.0 - a)
        hip_raw.append(hip_angle_signed(sh, hp, kn, forward_sign) if ok_len else None)
        elbow_raw.append(angle_3pt(sh, el, wr))
        knb, anb = far_pts["knee"][i], far_pts["ankle"][i]
        ok_b = len_ok(hp, knb, anb, i)
        if not ok_b:
            length_rejected_b += 1
        ab = angle_3pt(hp, knb, anb) if ok_b else None
        knee_raw_b.append(None if ab is None else 180.0 - ab)

    knee = smooth_fn(knee_raw, smoothing_window)
    knee_b = smooth_fn(knee_raw_b, smoothing_window)
    hip = smooth_fn(hip_raw, smoothing_window)
    elbow = smooth_fn(elbow_raw, smoothing_window)

    def valid_ratio(series):
        return (sum(v is not None for v in series) / n) if n else 0.0

    def vis_median(names):
        vals = []
        for name in names:
            vals.extend(_vis_values(analysis, p, name))
        return float(np.median(vals)) if vals else None

    def finite(series):
        return [v for v in series if v is not None]

    metrics = {}

    # --- 初期接地時の膝屈曲（手前側の脚の接地のみ） ---
    # 接地候補は左右の和集合。補正後の手前脚の足首が両足首で最も低く、かつ骨盤より前のものだけを採用
    cand = sorted({i for side_k in ("left", "right") for i in contacts.get(side_k, []) if 0 <= i < n})
    near_contacts = []
    for i in cand:
        na, fa, hp = near_pts["ankle"][i], far_pts["ankle"][i], pt("hip", i)
        if na is None or hp is None:
            continue
        if fa is not None and na[1] < fa[1]:
            continue
        if (na[0] - hp[0]) * forward_sign <= 0:
            continue
        near_contacts.append(i)
    contact_vals = [(i, knee[i]) for i in near_contacts if knee[i] is not None]
    contact_median = float(np.median([v for _, v in contact_vals])) if contact_vals else None
    gate_ok, reasons = _gate(vis_median(("hip", "knee", "ankle")), valid_ratio(knee),
                             contact_median, _KNEE_FLEXION_RANGE)
    enough_contacts = len(contact_vals) >= min_contacts
    if not enough_contacts:
        reasons.append(f"手前側の接地{len(contact_vals)}回が{min_contacts}回未満")
    detail = f"手前側（{near}）の初期接地{len(contact_vals)}回の膝屈曲の中央値（0=伸展）"
    if reasons:
        detail += "・信頼度低（" + "、".join(reasons) + "）"
    metrics["knee_flexion_at_contact"] = metric_fn(
        contact_median, "°", gate_ok and enough_contacts, detail)

    # --- 股関節の最大伸展（hip_angleのP5を正の度数で） ---
    hip_vals = finite(hip)
    if hip_vals:
        hip_ext = -float(np.percentile(np.array(hip_vals, dtype=float), _HIP_EXT_PERCENTILE))
        hip_p5 = -hip_ext
    else:
        hip_ext, hip_p5 = None, None
    ok, reasons = _gate(vis_median(("shoulder", "hip", "knee")), valid_ratio(hip),
                        hip_ext, _HIP_EXTENSION_RANGE)
    detail = f"手前側（{near}）の股関節角度のP{_HIP_EXT_PERCENTILE:.0f}（最も後ろに振れた角度）"
    if reasons:
        detail += "・信頼度低（" + "、".join(reasons) + "）"
    metrics["hip_extension_max"] = metric_fn(hip_ext, "°", ok, detail)

    # --- 遊脚の最大膝屈曲（P95）：左右両脚を一貫したトラックとして追跡し、両脚の信頼できるフレームから求める ---
    pool = [(i, "near", knee[i]) for i in range(n) if knee[i] is not None]
    pool += [(i, "far", knee_b[i]) for i in range(n) if knee_b[i] is not None]
    if pool:
        swing = float(np.percentile(np.array([v for _, _, v in pool], dtype=float), _KNEE_SWING_PERCENTILE))
    else:
        swing = None
    both_ratio = (valid_ratio(knee) + valid_ratio(knee_b)) / 2
    swing_vis = [v for sd in (p, far) for nm in ("hip", "knee", "ankle") for v in _vis_values(analysis, sd, nm)]
    swing_vis_median = float(np.median(swing_vis)) if swing_vis else None
    ok, reasons = _gate(swing_vis_median, both_ratio, swing, _KNEE_FLEXION_RANGE)
    swing_pick = None
    if swing is not None:
        swing_pick = min(pool, key=lambda t: abs(t[2] - swing))   # 同差は先頭（手前トラック・早いフレーム）
    swing_leg = None
    if swing_pick is not None:
        ks_, _ = chosen[swing_pick[0]]
        side_lbl = "left" if (ks_ if swing_pick[1] == "near" else (far if ks_ == p else p)) == "l" else "right"
        swing_leg = side_lbl
    detail = (f"左右両脚の膝屈曲のP{_KNEE_SWING_PERCENTILE:.0f}（遊脚の最大屈曲）"
              + (f"・最大屈曲の脚={swing_leg}（{'手前' if swing_pick[1] == 'near' else '奥'}トラック）" if swing_pick else ""))
    if reasons:
        detail += "・信頼度低（" + "、".join(reasons) + "）"
    metrics["knee_flexion_swing_max"] = metric_fn(swing, "°", ok, detail)

    # --- 肘角度（中央値） ---
    elbow_vals = finite(elbow)
    elbow_med = float(np.median(elbow_vals)) if elbow_vals else None
    ok, reasons = _gate(vis_median(("shoulder", "elbow", "wrist")), valid_ratio(elbow),
                        elbow_med, _ELBOW_ANGLE_RANGE)
    detail = f"手前側（{near}）の肘角度の中央値"
    if reasons:
        detail += "・信頼度低（" + "、".join(reasons) + "）"
    metrics["elbow_angle"] = metric_fn(elbow_med, "°", ok, detail)

    # --- キーフレーム選定 ---
    def make_keyframe(i, track="near"):
        if i is None:
            return None
        leg, other_leg = (near_pts, far_pts) if track == "near" else (far_pts, near_pts)
        landmarks = {}
        for out_name, pt_name in _KEYFRAME_POINTS.items():
            v = leg[pt_name][i] if pt_name in leg else raw(p, pt_name, i)
            if v is None:
                return None
            landmarks[out_name] = [round(float(v[0]), 1), round(float(v[1]), 1)]
        nose = analysis["nose"][i] if valid[i] else None
        if nose is None:
            return None
        landmarks["nose"] = [round(float(nose[0]), 1), round(float(nose[1]), 1)]
        # 頭の点：手前の耳 → 奥の耳 → 鼻（体軸=耳→肩→腰を描くため。noseは描画しない）
        head = raw(p, "ear", i) or raw(far, "ear", i) or nose
        landmarks["ear"] = [round(float(head[0]), 1), round(float(head[1]), 1)]
        # クロップ範囲決定用（描画しない）：手前側の全点＋奥側の足3点（取れていれば・補正後の奥側）
        extent = [list(v) for v in landmarks.values()]
        for far_name in ("ankle", "heel", "toe"):
            v = other_leg[far_name][i]
            if v is not None:
                extent.append([round(float(v[0]), 1), round(float(v[1]), 1)])
        return {
            "orig_idx": int(analysis["orig_idx"][i]),
            "sec": round(float(analysis["secs"][i]), 3),
            "landmarks": landmarks,
            "extent_points": extent,
        }

    contact_idx = None
    # キーフレームは接地1回以上で作る（metricのreliableゲート=min_contactsとは独立）
    if contact_median is not None:
        contact_idx = _nearest_index(knee, contact_median, [i for i, _ in contact_vals])
    toe_off_idx = _nearest_index(hip, hip_p5) if hip_p5 is not None else None
    swing_idx = swing_pick[0] if swing_pick else None
    swing_track = swing_pick[1] if swing_pick else "near"

    key_frames = {
        "contact": make_keyframe(contact_idx),
        "toe_off_ext": make_keyframe(toe_off_idx),
        "swing": make_keyframe(swing_idx, swing_track),
    }

    w, h = frame_size
    return {
        "near_side": near,
        "secs": [round(float(s), 3) for s in analysis["secs"]],
        "knee_flexion": _round_list(knee),
        "hip_angle": _round_list(hip),
        "elbow_angle": _round_list(elbow),
        "contacts": [int(i) for i in near_contacts],
        "key_frames": key_frames,
        "person_height_px": person_height,
        "leg_swap_frames": int(leg_swap_frames),
        "length_rejected_frames": int(length_rejected),
        "length_rejected_frames_far": int(length_rejected_b),
        "swing_leg": swing_leg,
        "metrics": metrics,
        "frame_size": [int(w) if w is not None else None, int(h) if h is not None else None],
    }

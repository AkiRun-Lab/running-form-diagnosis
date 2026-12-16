"""src/pose_angles.py のテスト（合成座標・MediaPipe不要）。"""
import json
import math
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import pose_angles as pa  # noqa: E402


def test_angle_3pt():
    assert pa.angle_3pt((1, 0), (0, 0), (0, 1)) == pytest.approx(90.0)
    assert pa.angle_3pt((1, 0), (0, 0), (-1, 0)) == pytest.approx(180.0)
    assert pa.angle_3pt(None, (0, 0), (0, 1)) is None
    assert pa.angle_3pt((0, 0), (0, 0), (0, 1)) is None  # 退化


def _analysis(n=30, knee_dx=0.0, knee_dy=100.0, ankle_off=(0.0, 200.0), vis_l=0.9, vis_r=0.3,
              side="l", thigh=None):
    """手前側(side)に固定姿勢を置いた合成analysis。肩(0,0)・腰(0,100)・膝・足首。"""
    other = "r" if side == "l" else "l"
    a = {"valid": [True] * n, "orig_idx": list(range(n)), "secs": [i / 30 for i in range(n)],
         "nose": [(0.0, -30.0)] * n}
    thigh = thigh or (knee_dx, knee_dy)
    for p, vis in ((side, vis_l), (other, vis_r)):
        a[f"{p}_shoulder"] = [(0.0, 0.0)] * n
        a[f"{p}_hip"] = [(0.0, 100.0)] * n
        a[f"{p}_knee"] = [(thigh[0], 100.0 + thigh[1])] * n
        a[f"{p}_ankle"] = [(ankle_off[0], ankle_off[1])] * n
        a[f"{p}_elbow"] = [(0.0, 50.0)] * n
        a[f"{p}_wrist"] = [(50.0, 50.0)] * n
        a[f"{p}_heel"] = [(0.0, 210.0)] * n
        a[f"{p}_toe"] = [(20.0, 210.0)] * n
        for name in pa._NEAR_SIDE_POINTS:
            a[f"{p}_{name}_vis"] = [vis] * n
    return a


def test_choose_near_side():
    assert pa.choose_near_side(_analysis(side="l", vis_l=0.9, vis_r=0.3)) == "left"
    a = _analysis(side="l", vis_l=0.3, vis_r=0.9)
    assert pa.choose_near_side(a) == "right"


def test_knee_flexion_straight_and_bent():
    # 直立: 腰(0,100)→膝(0,200)→足首(0,300) 一直線 = 屈曲0
    a = _analysis(knee_dy=100.0, ankle_off=(0.0, 300.0))
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["knee_flexion"][5] == pytest.approx(0.0, abs=0.1)
    # 90度曲げ: 腰(0,100)→膝(0,200)→足首(-100,200)
    a = _analysis(knee_dy=100.0, ankle_off=(-100.0, 200.0))
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["knee_flexion"][5] == pytest.approx(90.0, abs=0.1)


@pytest.mark.parametrize("view,thigh_dx,expected_sign", [
    ("side_right", 50.0, 1),    # 右向き走行でxが増える側へ太もも→屈曲(正)
    ("side_right", -50.0, -1),  # 後ろ→伸展(負)
    ("side_left", -50.0, 1),    # 左向き走行はx減少が前
    ("side_left", 50.0, -1),
])
def test_hip_angle_sign(view, thigh_dx, expected_sign):
    a = _analysis(thigh=(thigh_dx, 100.0))
    r = pa.compute_pose(a, view, {"left": [], "right": []})
    v = r["hip_angle"][3]
    assert math.copysign(1, v) == expected_sign
    assert abs(v) == pytest.approx(math.degrees(math.atan2(50, 100)), abs=0.1)


def test_hip_angle_zero_when_aligned():
    a = _analysis(thigh=(0.0, 100.0))
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["hip_angle"][0] == pytest.approx(0.0, abs=0.1)


def test_non_side_returns_none():
    assert pa.compute_pose(_analysis(), "front_or_back", {"left": [], "right": []}) is None


_CONTACTS = [10, 12, 14, 16, 29, 31, 33, 35, 48, 50]   # 手前脚の足首が最も低い（sin<0）区間


def _varying(n=60):
    """股関節・膝が周期的に動く系列。左脚(手前)接地=膝屈曲約20°を8回含む。"""
    a = _analysis(n=n)
    knees, ankles = [], []
    for i in range(n):
        ang = math.radians(20 + 50 * (1 + math.sin(i / 3.0)) / 2)  # 20〜70°の屈曲
        knees.append((0.0, 200.0))
        ankles.append((100.0 * math.sin(ang), 200.0 + 100.0 * math.cos(ang)))
    a["l_knee"] = knees
    a["l_ankle"] = ankles
    # 奥側の脚：逆位相で動く（手前脚の膝屈曲が小さい＝足首が最も低いとき、奥側は上がっている）
    a["r_ankle"] = [
        (100.0 * math.sin(math.radians(20 + 50 * (1 + math.sin(i / 3.0 + math.pi)) / 2)),
         200.0 + 100.0 * math.cos(math.radians(20 + 50 * (1 + math.sin(i / 3.0 + math.pi)) / 2)))
        for i in range(n)]
    return a


def test_reliable_gate_and_contacts():
    a = _varying()
    contacts = {"left": _CONTACTS, "right": []}
    r = pa.compute_pose(a, "side_right", contacts, min_contacts=6)
    m = r["metrics"]["knee_flexion_at_contact"]
    assert m["value"] is not None and m["reliable"] is True
    assert r["key_frames"]["contact"] is not None
    # 接地回数不足 → reliable False・contactキーフレームなし
    r2 = pa.compute_pose(a, "side_right", {"left": [10, 12], "right": []}, min_contacts=6)
    assert r2["metrics"]["knee_flexion_at_contact"]["reliable"] is False
    # 接地2回でもキーフレームは作られる（STEP C）。metricはreliable=Falseのまま
    assert r2["key_frames"]["contact"] is not None
    assert r2["metrics"]["knee_flexion_at_contact"]["value"] is not None
    # visibility不足 → 全てFalse
    low = _varying()
    for name in pa._NEAR_SIDE_POINTS:
        low[f"l_{name}_vis"] = [0.3] * 60
        low[f"r_{name}_vis"] = [0.2] * 60
    r3 = pa.compute_pose(low, "side_right", contacts, min_contacts=6)
    assert not r3["metrics"]["knee_flexion_swing_max"]["reliable"]
    # 有効フレーム率不足
    sparse = _varying()
    sparse["valid"] = [i >= 30 for i in range(60)]
    r4 = pa.compute_pose(sparse, "side_right", contacts, min_contacts=6)
    assert not r4["metrics"]["elbow_angle"]["reliable"]


def test_swing_and_keyframe_landmarks():
    r = pa.compute_pose(_varying(), "side_right", {"left": [], "right": []})
    kf = r["key_frames"]["swing"]
    assert kf["orig_idx"] >= 0 and "sec" in kf
    assert {"nose", "shoulder", "elbow", "wrist", "hip", "knee", "ankle", "heel", "foot_index"} <= set(kf["landmarks"])


def test_no_numpy_types_remain():
    a = _varying()
    # numpy型の入力でも出力はPython標準型
    a["l_knee"] = [tuple(np.float64(x) for x in p) for p in a["l_knee"]]
    a["secs"] = [np.float64(s) for s in a["secs"]]
    a["orig_idx"] = [np.int64(i) for i in a["orig_idx"]]
    r = pa.compute_pose(a, "side_right", {"left": [np.int64(i) for i in (4, 10, 16, 22, 28, 34)], "right": []},
                        frame_size=(np.int64(640), np.int64(360)))
    json.dumps(r)  # numpy型が残るとTypeError

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        else:
            assert type(o) in (int, float, str, bool, type(None)), type(o)
    walk(r)


def test_extent_points_and_person_height():
    a = _varying()
    r = pa.compute_pose(a, "side_right", {"left": _CONTACTS, "right": []}, min_contacts=6)
    kf = r["key_frames"]["swing"]
    assert len(kf["extent_points"]) == 10 + 3   # 手前の描画点(ear含む)＋nose＋奥側の足3点
    assert r["person_height_px"] and r["person_height_px"] > 0
    # 奥側の足が無くてもキーフレームは作られる
    b = _varying()
    for nm in ("r_ankle", "r_heel", "r_toe"):
        b[nm] = [None] * len(b["valid"])
    r2 = pa.compute_pose(b, "side_right", {"left": _CONTACTS, "right": []}, min_contacts=6)
    assert r2["key_frames"]["swing"] is not None
    assert len(r2["key_frames"]["swing"]["extent_points"]) == 10


def _two_legs(n=40):
    """手前=左脚（膝(20,200)・足首(20,300)）、奥=右脚（膝(-20,200)・足首(-20,300)）の静止姿勢。"""
    a = _analysis(n=n)
    a["l_knee"] = [(20.0, 200.0)] * n
    a["r_knee"] = [(-20.0, 200.0)] * n
    a["l_ankle"] = [(20.0, 300.0)] * n
    a["r_ankle"] = [(-20.0, 300.0)] * n
    return a


def test_leg_swap_is_corrected():
    a = _two_legs()
    for i in range(15, 25):   # 途中で脚ごと（膝・足首とも）左右入替え
        a["l_knee"][i], a["r_knee"][i] = a["r_knee"][i], a["l_knee"][i]
        a["l_ankle"][i], a["r_ankle"][i] = a["r_ankle"][i], a["l_ankle"][i]
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["leg_swap_frames"] == 10
    # 補正後は全フレームで膝が(20,200)＝足首(20,300)と同じ脚 → 膝屈曲は一定
    vals = [v for v in r["knee_flexion"] if v is not None]
    assert max(vals) - min(vals) < 0.5
    kf = r["key_frames"]["swing"]
    assert kf["landmarks"]["knee"] == [20.0, 200.0] and kf["landmarks"]["ankle"] == [20.0, 300.0]


def test_mixed_leg_state_is_never_chosen():
    """奥脚が畳まれ、手前脚が伸びている静止姿勢。膝と足首は必ず同じ脚から取る（偽の屈曲を作らない）。"""
    a = _two_legs()
    n = 40
    a["r_knee"] = [(60.0, 180.0)] * n       # 奥脚：太もも長100・すね長100で屈曲約143°
    a["r_ankle"] = [(-36.0, 152.0)] * n
    # 一部フレームで膝だけ入れ替わった生データ（脚Aの膝＋脚Bの足首は存在しない脚）
    for i in range(10, 20):
        a["l_knee"][i], a["r_knee"][i] = a["r_knee"][i], a["l_knee"][i]
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    for kf in (r["key_frames"]["swing"],):
        lm = kf["landmarks"]
        assert (lm["knee"], lm["ankle"]) in (([20.0, 200.0], [20.0, 300.0]), ([60.0, 180.0], [-36.0, 152.0]))
    assert r["swing_leg"] is not None


def test_length_base_follows_scale_change():
    """人物の大きさが区間内で2倍に変わっても、移動中央値の基準長なら除外されない。"""
    n = 60
    a = _analysis(n=n)
    for p, sx in (("l", 20.0), ("r", -20.0)):
        knees, ankles = [], []
        for i in range(n):
            sc = 1.0 + i / (n - 1)          # 1.0 → 2.0
            knees.append((sx * sc, 100.0 + 100.0 * sc))
            ankles.append((sx * sc, 100.0 + 200.0 * sc))
        a[f"{p}_knee"], a[f"{p}_ankle"] = knees, ankles
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["length_rejected_frames"] == 0 and r["length_rejected_frames_far"] == 0
    assert all(v is not None for v in r["knee_flexion"])


def test_length_gate_rejects_frames():
    a = _two_legs()
    for i in range(10, 14):   # 手前側の足首だけ大きくずれる（どの組合せでも長さが基準外）
        a["l_ankle"][i] = (20.0, 420.0)
        a["r_ankle"][i] = (-20.0, 420.0)
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["length_rejected_frames"] == 4
    assert r["leg_swap_frames"] == 0


def test_contact_requires_ankle_ahead_and_lowest():
    a = _two_legs()
    # 足首が骨盤(x=0)より進行方向(+x)前 → 接地として採用
    r = pa.compute_pose(a, "side_right", {"left": [5, 6], "right": []})
    assert r["contacts"] == [5, 6]
    # 足首が骨盤より後ろ（view=side_leftでは進行方向が-xなので+xは後ろ）→ 除外
    r2 = pa.compute_pose(a, "side_left", {"left": [5, 6], "right": []})
    assert r2["contacts"] == [] and r2["key_frames"]["contact"] is None
    # 奥側の足首の方が低い → 除外
    b = _two_legs()
    b["r_ankle"] = [(-20.0, 330.0)] * 40
    b["r_knee"] = [(-20.0, 230.0)] * 40
    r3 = pa.compute_pose(b, "side_right", {"left": [5], "right": []})
    assert r3["contacts"] == []


def test_ear_priority_and_nose_fallback():
    a = _two_legs()
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["key_frames"]["swing"]["landmarks"]["ear"] == [0.0, -30.0]      # 耳なし → nose
    a["r_ear"] = [(7.0, -35.0)] * 40                                          # 奥の耳のみ
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["key_frames"]["swing"]["landmarks"]["ear"] == [7.0, -35.0]
    a["l_ear"] = [(3.0, -33.0)] * 40                                          # 手前の耳が優先
    r = pa.compute_pose(a, "side_right", {"left": [], "right": []})
    assert r["key_frames"]["swing"]["landmarks"]["ear"] == [3.0, -33.0]

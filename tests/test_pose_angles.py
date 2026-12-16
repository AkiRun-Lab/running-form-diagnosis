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


def _varying(n=60):
    """股関節・膝が周期的に動く系列。左脚(手前)接地=膝屈曲約20°を8回含む。"""
    a = _analysis(n=n)
    knees, ankles = [], []
    for i in range(n):
        ang = math.radians(20 + 50 * (1 + math.sin(i / 3.0)) / 2)  # 20〜70°の屈曲
        knees.append((0.0, 200.0))
        ankles.append((-100.0 * math.sin(ang), 200.0 + 100.0 * math.cos(ang)))
    a["l_knee"] = knees
    a["l_ankle"] = ankles
    return a


def test_reliable_gate_and_contacts():
    a = _varying()
    contacts = {"left": [4, 10, 16, 22, 28, 34, 40, 46], "right": []}
    r = pa.compute_pose(a, "side_right", contacts, min_contacts=6)
    m = r["metrics"]["knee_flexion_at_contact"]
    assert m["value"] is not None and m["reliable"] is True
    assert r["key_frames"]["contact"] is not None
    # 接地回数不足 → reliable False・contactキーフレームなし
    r2 = pa.compute_pose(a, "side_right", {"left": [4, 10], "right": []}, min_contacts=6)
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
    r = pa.compute_pose(a, "side_right", {"left": [4, 10, 16, 22, 28, 34], "right": []}, min_contacts=6)
    kf = r["key_frames"]["swing"]
    assert len(kf["extent_points"]) == 9 + 3   # 手前9点＋奥側の足3点
    assert r["person_height_px"] and r["person_height_px"] > 0
    # 奥側の足が無くてもキーフレームは作られる
    b = _varying()
    for nm in ("r_ankle", "r_heel", "r_toe"):
        b[nm] = [None] * len(b["valid"])
    r2 = pa.compute_pose(b, "side_right", {"left": [4, 10, 16, 22, 28, 34], "right": []}, min_contacts=6)
    assert r2["key_frames"]["swing"] is not None
    assert len(r2["key_frames"]["swing"]["extent_points"]) == 9

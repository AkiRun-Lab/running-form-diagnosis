"""表示整形（src/result_view.py）の単体テスト"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.config import GEMINI_ANALYZER_FALLBACK_MODEL, GEMINI_FALLBACK_LABEL, SCORE_ITEMS  # noqa: E402
from src.result_view import (  # noqa: E402
    build_markdown, find_scenes, lowest_items, mark_times, measurement_display, overall_score, pose_display, split_sections,
)

BODY = "## 1. 全体評価（良い点）\nA [0:03]\n\n---\n\n## 2. 改善すべき点\n- [0:05、0:12] B\n- [0:07-0:09] C\n\n## 3. 具体的なトレーニング提案\n### 1. D [0:20]"
SCORES = dict(zip(SCORE_ITEMS, (7, 6, 8, 5, 8)))


def test_split():
    s = split_sections(BODY)
    assert s[1] == "A [0:03]" and s[2].endswith("C") and s[3] == "### 1. D [0:20]"


@pytest.mark.parametrize("text", [
    "本文だけ", "前置き\n" + BODY, BODY.replace("## 2.", "## 3."), BODY.split("## 3.")[0],
    BODY.replace("A [0:03]", ""), BODY + "\n## 1. もう一度\nX",
])
def test_split_falls_back(text):
    assert split_sections(text) is None


def test_scenes():
    assert find_scenes(split_sections(BODY)) == [(3, "0:03 良い点"), (5, "0:05 改善点"), (7, "0:07 改善点"), (12, "0:12 改善点")]
    assert find_scenes(None) == []
    assert find_scenes({1: "ペースは3:30/km、[参考](http://x)、[1:75]"}) == []
    assert len(find_scenes({1: "".join(f"[0:{i:02d}]" for i in range(20))})) == 8


def test_mark_times():
    assert mark_times("[0:03] と [0:05、0:08]、[0:01](x)、3:30/km") == "`0:03` と `0:05、0:08`、[0:01](x)、3:30/km"


def test_scores():
    assert overall_score(SCORES) == pytest.approx(6.8) and lowest_items(SCORES) == ["股関節伸展"]
    assert lowest_items(dict.fromkeys(SCORE_ITEMS, 7)) == []
    assert lowest_items({**SCORES, "pelvis_core": 5}) == ["骨盤・体幹", "股関節伸展"]


def test_measurement_filters():
    assert measurement_display(None) is None and measurement_display({"ok": False}) is None
    m = {"ok": True, "metrics": {"cadence": {"value": 1, "reliable": False}}}
    assert measurement_display(m) is None
    m["metrics"]["trunk_lean"] = {"value": 6.24, "reliable": True}
    assert measurement_display(m)["rows"] == [("体幹前傾角", "6.2", "°")]


def test_markdown():
    m = {"ok": True, "view": "side_left", "metrics": {"cadence": {"value": 182, "reliable": True}}}
    md = build_markdown("2026年12月04日", BODY, SCORES, m, "メモ", True)
    assert all(s in md for s in ("| **総合スコア** | **6.8** |", "182歩/分", "コンテキスト：メモ", GEMINI_FALLBACK_LABEL)) and md.endswith(BODY)
    assert "診断スコア" not in build_markdown("d", BODY)


def test_fallback_label_matches_model():
    assert GEMINI_FALLBACK_LABEL.lower().replace(" ", "-") == GEMINI_ANALYZER_FALLBACK_MODEL


def test_embed_script_survives_wordpress():
    """WordPressは表示時に本文中の & や < を書き換えるため、埋め込みのスクリプトでは使わない"""
    import re
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "wordpress-embed.html")
    with open(path, encoding="utf-8") as f:
        scripts = re.findall(r"<script>(.*?)</script>", f.read(), re.S)
    assert scripts and all("&" not in s and "<" not in s for s in scripts)


def _metric(value, reliable=True):
    return {"value": value, "unit": "°", "reliable": reliable, "detail": ""}


def _pose(**over):
    pose = {
        "images": {"contact": b"a", "toe_off_ext": b"b", "swing": b"c"},
        "key_frames": {"contact": {"sec": 7.4}, "toe_off_ext": {"sec": 67.0}, "swing": None},
        "metrics": {"knee_flexion_at_contact": _metric(23.6), "hip_extension_max": _metric(12.0, False),
                    "knee_flexion_swing_max": _metric(101.2), "elbow_angle": _metric(88.4)},
        "secs": [i * 0.1 for i in range(30)], "knee_flexion": [20.0 + i for i in range(30)],
        "hip_angle": [None if i == 5 else 10.0 for i in range(30)], "contacts": [3, 12, 22],
    }
    pose.update(over)
    return {"pose": pose}


def test_pose_display_none():
    assert pose_display(None) is None and pose_display({}) is None
    assert pose_display({"pose": {"images": {}}}) is None
    assert pose_display(_pose(images={})) is None


def test_pose_display_panels():
    d = pose_display(_pose())
    assert [p["title"] for p in d["panels"]] == ["接地の瞬間", "蹴り出し", "振り戻し"]
    assert d["panels"][0]["angle"] == "24°" and d["panels"][0]["time"] == "0:07"
    assert d["panels"][1]["angle"] is None and d["panels"][1]["time"] == "1:07"   # reliable=False は角度なし
    assert d["panels"][2]["angle"] == "101°" and d["panels"][2]["time"] is None
    assert d["elbow"] == "88°"
    # 画像がないパネルは出さない
    assert [p["key"] for p in pose_display(_pose(images={"swing": b"c"}))["panels"]] == ["swing"]


def test_pose_display_elbow_unreliable():
    m = _pose()
    m["pose"]["metrics"]["elbow_angle"] = _metric(88.0, False)
    assert pose_display(m)["elbow"] is None


def test_pose_display_chart():
    c = pose_display(_pose())["chart"]
    assert c["secs"][0] == pytest.approx(0.1) and c["secs"][-1] == pytest.approx(1.4)   # 接地3〜12の前後2サンプル
    assert c["contact_secs"] == [pytest.approx(0.3), pytest.approx(1.2)]
    assert None in c["hip"] and len(c["secs"]) == len(c["knee"]) == len(c["hip"])
    # 接地が足りないときは先頭から約1.5秒
    c = pose_display(_pose(contacts=[4]))["chart"]
    assert c["secs"][0] == 0 and c["secs"][-1] == pytest.approx(1.5) and c["contact_secs"] == [pytest.approx(0.4)]
    # 系列がすべて None なら描かない
    assert pose_display(_pose(knee_flexion=[None] * 30, hip_angle=[None] * 30))["chart"] is None


def test_markdown_pose():
    md = build_markdown("d", BODY, None, _pose())
    assert "## フォームの骨格チェック（β）" in md and "| 着地時の膝の曲がり（接地の瞬間） | 24° |" in md
    assert "| 腕振りの肘の角度 | 88° |" in md and "股関節の伸び" not in md
    assert "骨格チェック" not in build_markdown("d", BODY, None, _pose(images={}))


def test_pose_display_chart_gates():
    # 膝の畳み・股関節の伸びがどちらも reliable=False ならグラフを出さない（画像は出す）
    m = _pose()
    m["pose"]["metrics"]["knee_flexion_swing_max"] = _metric(101.2, False)
    d = pose_display(m)
    assert d["chart"] is None and len(d["panels"]) == 3
    # 表示区間で角度が取れているサンプルが6割未満なら出さない
    sparse = [None if i % 2 else 30.0 for i in range(30)]
    assert pose_display(_pose(knee_flexion=sparse))["chart"] is None


def test_pose_chart_knee_ref():
    assert pose_display(_pose())["chart"]["knee_ref"] == pytest.approx(101.2)
    m = _pose()
    m["pose"]["metrics"]["knee_flexion_swing_max"] = _metric(101.2, False)
    m["pose"]["metrics"]["hip_extension_max"] = _metric(12.0, True)
    assert pose_display(m)["chart"]["knee_ref"] is None   # 信頼できないときは点線を引かない

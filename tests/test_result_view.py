"""表示整形（src/result_view.py）の単体テスト"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.config import GEMINI_ANALYZER_FALLBACK_MODEL, GEMINI_FALLBACK_LABEL, SCORE_ITEMS  # noqa: E402
from src.result_view import (  # noqa: E402
    build_markdown, find_scenes, lowest_items, mark_times, measurement_display, overall_score, split_sections,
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

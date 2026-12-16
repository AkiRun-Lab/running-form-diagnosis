"""
結果画面の確認用ページ（開発用・Geminiは呼ばない）

動画を計測し、ダミーの診断本文・スコアで render_result を表示する。
計測結果は初回だけ計算してキャッシュする。

起動（RFDのルートで）:
    .venv/bin/streamlit run tools/preview_result.py --server.headless true --server.port 8599
動画は環境変数 RFD_PREVIEW_VIDEO で指定する（未指定なら下の DEFAULT_VIDEO）。
計測にはサンドボックス無効が必要。
"""
import os
import sys
from dataclasses import asdict

import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.ui.components import load_css, render_result  # noqa: E402

DEFAULT_VIDEO = "/Users/yasuchin/Downloads/05_ランニング/runx/test.MOV"
DUMMY_TEXT = ("## 1. 全体評価（良い点）\n[0:03] ダミーの良い点です。\n\n## 2. 改善すべき点\n- [0:05] ダミーの改善点です。\n\n"
              "## 3. 具体的なトレーニング提案\n1. ダミーの提案です。")
DUMMY_SCORES = {"foot_strike": 7, "pelvis_core": 6, "arm_swing": 8, "hip_extension": 5, "vertical_osc": 8}


@st.cache_data(show_spinner="計測中…")
def measure(path: str) -> dict:
    """job._measure と同じ流れ（計測→骨格画像の生成）"""
    from src.measurement import measure_running_form
    from src.overlay import render_keyframes
    measurements = asdict(measure_running_form(path))
    pose = measurements.get("pose")
    if pose:
        pose["images"] = render_keyframes(path, pose)
    return measurements


st.set_page_config(page_title="RFD 結果画面プレビュー", layout="centered")
load_css()
video = os.environ.get("RFD_PREVIEW_VIDEO", DEFAULT_VIDEO)
render_result(DUMMY_TEXT, DUMMY_SCORES, measure(video), video=None)

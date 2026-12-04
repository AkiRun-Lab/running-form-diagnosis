"""
Running Form Diagnosis - UI Components
再利用可能なUIコンポーネント
"""
import html
from pathlib import Path

import streamlit as st

from ..config import SCORE_ITEMS, WEAKNESS_CTA_VARIANTS
from ..result_view import SECTION_TITLES, find_scenes, lowest_items, mark_times, measurement_display, overall_score, split_sections

AFFILIATE_NOTE = "※ Amazonのアソシエイトとして適格販売により収入を得ています"


def load_css() -> None:
    """スタイルシート（styles.css）を読み込んで注入する"""
    css_path = Path(__file__).parent / "styles.css"
    css = css_path.read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def _e(v):
    return html.escape(str(v), quote=True)


def render_html(markup: str) -> None:
    """1行のHTMLを描画する（改行や字下げを入れるとMarkdownのコードブロックになる）"""
    st.markdown(markup, unsafe_allow_html=True)


def hero_html(scores: dict) -> str:
    """総合スコアと5項目の横棒"""
    low = lowest_items(scores)
    chip = f'<span class="rfd-chip warn">スコアが最も低い項目：{_e("・".join(low))}</span>' if low else ""
    bars = "".join(
        f'<div class="rfd-score{" low" if label in low else ""}"><span>{_e(label)}</span>'
        f'<div class="track"><i style="width:{int(scores[key]) * 10}%"></i></div><b>{int(scores[key])}</b></div>'
        for key, label in SCORE_ITEMS.items()
    )
    return (f'<div class="rfd-card"><div class="rfd-head"><span class="rfd-h2" role="heading" aria-level="2">診断結果</span>{chip}</div>'
            f'<div class="rfd-hero"><div><div class="rfd-label">総合スコア</div>'
            f'<div class="rfd-total">{overall_score(scores):.1f}<small> / 10</small></div></div><div>{bars}</div></div></div>')


def measurements_html(display: dict) -> str:
    cells = "".join(f'<div class="rfd-metric"><div class="rfd-label">{_e(label)}</div><div class="v">{_e(value)}<small>{_e(unit)}</small></div></div>'
                    for label, value, unit in display["rows"])
    return (f'<div class="rfd-card"><div class="rfd-h2" role="heading" aria-level="2">フォーム計測結果<span class="rfd-chip">試験版</span></div>'
            f'<div class="rfd-label">動画から自動で計測した数値です。</div><div class="rfd-metrics">{cells}</div>'
            f'<div class="rfd-label">解析区間 {_e(display["window"])} ｜ 撮影方向 {_e(display["view_label"])}</div></div>')


def gear_cta_html(weakness: str) -> str:
    """弱点カテゴリに合わせたAmazonリストへのCTA（未知のカテゴリは general）"""
    v = WEAKNESS_CTA_VARIANTS.get(weakness, WEAKNESS_CTA_VARIANTS["general"])
    return (f'<div class="rfd-card cta"><div class="rfd-h2" role="heading" aria-level="2">{_e(v["title"])}</div><div class="rfd-sub">{_e(v["sub"])}</div>'
            f'<a class="rfd-btn gold" href="{_e(v["url"])}" target="_blank" rel="noopener noreferrer sponsored">おすすめリストを見る（Amazon）›</a>'
            f'<div class="rfd-label">{AFFILIATE_NOTE}</div></div>')


@st.fragment
def render_video_review(video, scenes: list) -> None:
    """診断した動画と、診断文に出てきた時刻へのジャンプボタン

    fragmentにして、ボタンを押しても画面全体を再実行しない（Cookie処理・診断に触れない）。
    """
    with st.container(key="rfd-card-video"):
        render_html('<div class="rfd-h2" role="heading" aria-level="2">動画で確かめる</div><div class="rfd-label">時刻を押すと、その場面から再生します。音は出ません。</div>')
        player = st.empty()
        with st.container(key="rfd-scenes", horizontal=True):
            for i, (sec, label) in enumerate(scenes):
                if st.button(label, key=f"rfd_scene_{i}"):
                    st.session_state.rfd_scene = (sec, st.session_state.get("rfd_scene", (0, 0))[1] + 1)
        sec, presses = st.session_state.get("rfd_scene", (0, 0))
        if presses:
            # end_timeは動画の最大長より後ろ。押すたびに変え、同じ時刻でも再生し直させる
            player.video(video, start_time=sec, end_time=100000 + presses, autoplay=True, muted=True)
        else:
            player.video(video)


def render_result(result_text: str, scores: dict | None, measurements: dict | None, video=None) -> None:
    """診断結果（スコア→計測→動画→本文）。本文を分割できないときは全文を表示する"""
    if scores:
        render_html(hero_html(scores))
    else:
        render_html('<div class="rfd-card"><div class="rfd-h2" role="heading" aria-level="2">診断結果</div></div>')
    display = measurement_display(measurements)
    if display:
        render_html(measurements_html(display))
    sections = split_sections(result_text)
    scenes = find_scenes(sections)
    if video is not None and scenes:
        render_video_review(video, scenes)
    if sections:
        for number, title in SECTION_TITLES.items():
            with st.container(key=f"rfd-card-sec{number}"):
                render_html(f'<div class="rfd-h2" role="heading" aria-level="2">{_e(title)}</div>')
                st.markdown(mark_times(sections[number]))
    else:
        with st.container(key="rfd-card-full"):
            st.markdown(mark_times(result_text))


def render_gear_cta(weakness: str = "general") -> None:
    render_html(gear_cta_html(weakness))

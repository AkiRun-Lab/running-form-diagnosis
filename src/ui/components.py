"""
Running Form Diagnosis - UI Components
再利用可能なUIコンポーネント
"""
import html
from pathlib import Path

import streamlit as st

from ..config import APP_NAME, APP_VERSION, SCORE_ITEMS, WEAKNESS_CTA_VARIANTS
from ..result_view import SECTION_TITLES, find_scenes, lowest_items, mark_times, measurement_display, overall_score, split_sections

AFFILIATE_NOTE = "※ Amazonのアソシエイトとして適格販売により収入を得ています"


def load_css() -> None:
    """スポーツテックHUD風スタイルシート（styles.css）を読み込んで注入する"""
    css_path = Path(__file__).parent / "styles.css"
    css = css_path.read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def render_header() -> None:
    """アプリヘッダーを表示（スポーツテックHUD風ヒーロー）"""
    st.markdown(
        f'<h1 style="text-align:center; font-size:clamp(1.4rem, 6vw, 2.2rem); white-space:nowrap; '
        f'background:linear-gradient(90deg, #22D3EE, #3B82F6); -webkit-background-clip:text; '
        f'-webkit-text-fill-color:transparent; background-clip:text;">{APP_NAME}</h1>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<p style="text-align:center; color:#aaa; font-size:0.9rem; margin-top:-0.5rem;">'
        f'v{APP_VERSION}　|　Powered by Gemini｜AkiRun</p>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<p style="text-align:center; color:#ccc; margin-bottom:1rem;">'
        'ランニング動画をアップロードすると、バイオメカニクスの観点からフォームを診断します。'
        '</p>',
        unsafe_allow_html=True,
    )
    badges = ["⚡ Powered by Gemini", "🔬 バイオメカニクス解析", "🆓 1日1回無料"]
    chips_html = "".join(
        f'<span style="display:inline-block; margin:0 4px 6px; padding:4px 12px; '
        f'background:rgba(34,211,238,0.10); border:1px solid rgba(34,211,238,0.35); '
        f'color:#7DD3FC; font-size:0.78rem; border-radius:999px;">{badge}</span>'
        for badge in badges
    )
    st.markdown(
        f'<div style="text-align:center; margin-bottom:1rem;">{chips_html}</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div style="height:2px; margin-bottom:1.5rem; '
        'background:linear-gradient(90deg, transparent, #22D3EE, #3B82F6, transparent);"></div>',
        unsafe_allow_html=True,
    )


def render_step_indicator() -> None:
    """利用の流れを1行で示す控えめなステップガイド"""
    st.markdown(
        '<p style="text-align:center; color:#94A3B8; font-size:0.85rem; margin-bottom:1.2rem;">'
        '<span style="color:#38BDF8;">①</span> 動画アップロード '
        '→ <span style="color:#38BDF8;">②</span> AIチェック '
        '→ <span style="color:#38BDF8;">③</span> バイオメカニクス解析'
        '</p>',
        unsafe_allow_html=True,
    )


def _e(v):
    return html.escape(str(v), quote=True)


def _html(markup: str) -> None:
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
        _html('<div class="rfd-h2" role="heading" aria-level="2">動画で確かめる</div><div class="rfd-label">時刻を押すと、その場面から再生します。音は出ません。</div>')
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
        _html(hero_html(scores))
    else:
        _html('<div class="rfd-card"><div class="rfd-h2" role="heading" aria-level="2">診断結果</div></div>')
    display = measurement_display(measurements)
    if display:
        _html(measurements_html(display))
    sections = split_sections(result_text)
    scenes = find_scenes(sections)
    if video is not None and scenes:
        render_video_review(video, scenes)
    if sections:
        for number, title in SECTION_TITLES.items():
            with st.container(key=f"rfd-card-sec{number}"):
                _html(f'<div class="rfd-h2" role="heading" aria-level="2">{_e(title)}</div>')
                st.markdown(mark_times(sections[number]))
    else:
        with st.container(key="rfd-card-full"):
            st.markdown(mark_times(result_text))


def render_gear_cta(weakness: str = "general") -> None:
    _html(gear_cta_html(weakness))


def render_footer() -> None:
    """フッターを表示"""
    st.markdown(
        '<div style="height:1px; margin:1.5rem 0 1rem; '
        'background:linear-gradient(90deg, transparent, #22D3EE, #3B82F6, transparent);"></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        """
<div style="text-align:center; color:#aaa; font-size:0.85rem;">
    <p>
        <a href="https://akirun.net/" target="_blank" style="color:#38BDF8;">AkiRun｜走りを科学でアップデート</a>
        　|
        <a href="https://akirun.net/lp/marathon-simulator/" target="_blank" style="color:#38BDF8;">マラソンペース計算ツール（MPC）</a>
        　|
        <a href="https://akirun.net/lp/ai-marathon-coach/" target="_blank" style="color:#38BDF8;">マラソントレーニング・プランナー（MTP）</a>
    </p>
    <p style="margin-top:0.5rem;">© 2026 AkiRun</p>
</div>
        """,
        unsafe_allow_html=True,
    )

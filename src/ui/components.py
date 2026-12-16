"""
Running Form Diagnosis - UI Components
再利用可能なUIコンポーネント
"""
import base64
import html
from pathlib import Path

import streamlit as st

from ..config import SCORE_ITEMS, WEAKNESS_CTA_VARIANTS
from ..result_view import SECTION_TITLES, find_scenes, lowest_items, mark_times, measurement_display, overall_score, pose_display, split_sections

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


_CHART_W, _CHART_H = 320, 150
_CHART_L, _CHART_R, _CHART_T, _CHART_B = 30, 8, 8, 20


def _pose_chart_svg(chart: dict) -> str:
    """膝の曲がりと股関節角の折れ線（インラインSVG・文字は軸目盛の数字だけ）。Noneの区間は線を切る"""
    ref = chart.get("knee_ref")
    vals = [v for k in ("knee", "hip") for v in chart[k] if v is not None] + ([ref] if ref is not None else [])
    lo, hi = int(min(vals) // 10 * 10), int(-(-max(vals) // 10) * 10)
    if hi == lo:
        hi = lo + 10
    t0, t1 = chart["secs"][0], chart["secs"][-1]
    pw, ph = _CHART_W - _CHART_L - _CHART_R, _CHART_H - _CHART_T - _CHART_B

    def x(t):
        return _CHART_L + (t - t0) / (t1 - t0) * pw if t1 > t0 else _CHART_L

    def y(v):
        return _CHART_T + (hi - v) / (hi - lo) * ph

    out = [f'<svg class="rfd-chart" viewBox="0 0 {_CHART_W} {_CHART_H}" role="img" aria-label="膝の曲がりと股関節角の推移">']
    for v in sorted({lo, (lo + hi) // 2, hi}):
        out.append(f'<line class="g" x1="{_CHART_L}" x2="{_CHART_W - _CHART_R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                   f'<text x="{_CHART_L - 4}" y="{y(v) + 4:.1f}" text-anchor="end">{v}</text>')
    step = 0.5 if t1 - t0 <= 3 else 1
    t = int(t0 / step + 0.999) * step
    while t <= t1 + 1e-9:
        out.append(f'<text x="{x(t):.1f}" y="{_CHART_H - 5}" text-anchor="middle">{t:g}</text>')
        t += step
    for cs in chart["contact_secs"]:
        out.append(f'<line class="c" x1="{x(cs):.1f}" x2="{x(cs):.1f}" y1="{_CHART_T}" y2="{_CHART_T + ph}"/>')
    if ref is not None:   # 膝の畳みの代表値（解析区間全体）。一歩ごとの山はこれより高くも低くもなる
        out.append(f'<line class="ref" x1="{_CHART_L}" x2="{_CHART_W - _CHART_R}" y1="{y(ref):.1f}" y2="{y(ref):.1f}"/>'
                   f'<text class="ref" x="{_CHART_W - _CHART_R}" y="{y(ref) - 3:.1f}" text-anchor="end">{round(ref)}°</text>')
    for cls, series in (("knee", chart["knee"]), ("hip", chart["hip"])):
        run = []
        for sec, v in list(zip(chart["secs"], series)) + [(None, None)]:
            if v is not None:
                run.append(f"{x(sec):.1f},{y(v):.1f}")
            else:
                if len(run) >= 2:
                    out.append(f'<polyline class="{cls}" points="{" ".join(run)}"/>')
                run = []
    out.append("</svg>")
    return "".join(out)


def pose_html(display: dict) -> str:
    """骨格チェック（β）カード：3場面の骨格画像・肘の角度・角度グラフ"""
    figs = ""
    for p in display["panels"]:
        src = "data:image/jpeg;base64," + base64.b64encode(p["image"]).decode("ascii")
        when = f"<span>{_e(p['time'])}</span>" if p["time"] else ""
        angle = f'<div class="a">{_e(p["angle_label"])}<b>{_e(p["angle"])}</b></div>' if p["angle"] else '<div class="a">角度は計測が安定しなかったため表示していません</div>'
        figs += (f'<figure><img src="{src}" alt="{_e(p["title"])}の骨格"/>'
                 f'<figcaption><div class="t">{_e(p["title"])}{when}</div>{angle}</figcaption></figure>')
    elbow = f'<div class="rfd-sub">腕振りの肘の角度：<b>{_e(display["elbow"])}</b></div>' if display["elbow"] else ""
    chart = ""
    if display["chart"]:
        chart = ('<div class="rfd-chartbox"><div class="rfd-label">角度の推移（横軸は動画内の秒、縦線は接地。股関節はプラスが前・マイナスが後ろ）</div>'
                 f'{_pose_chart_svg(display["chart"])}'
                 '<div class="rfd-legend"><span><i class="knee"></i>膝の曲がり</span><span><i class="hip"></i>股関節の角度</span>'
                 '<span><i class="c"></i>接地</span>'
                 + ('<span><i class="ref"></i>膝の畳みの代表値</span>' if display["chart"].get("knee_ref") is not None else "")
                 + '</div>'
                 + ('<div class="rfd-label">点線は解析区間全体の代表値です。一歩ごとの山はこれより高くも低くもなります。</div>'
                    if display["chart"].get("knee_ref") is not None else "")
                 + '</div>')
    return ('<div class="rfd-h2" role="heading" aria-level="2">フォームの骨格チェック<span class="rfd-chip">β</span></div>'
            '<div class="rfd-sub">動画から関節の位置を推定し、3つの場面の骨格を重ねました。場面ごとに片脚と手前側の腕を描いています。</div>'
            f'<div class="rfd-pose">{figs}</div>{elbow}{chart}'
            '<div class="rfd-label">角度はスマホ動画からの推定値です。撮影角度や服装で数度ずれることがあります。</div>'
            '<div class="rfd-label">画像はこの画面にだけ表示し、外部には送信していません。</div>')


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
    pose = pose_display(measurements)
    if pose:
        with st.container(key="rfd-card-pose"):
            render_html(pose_html(pose))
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

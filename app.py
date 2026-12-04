"""
Running Form Diagnosis - Main App
ランニング動画をアップロードしてGeminiにフォーム診断させるStreamlitアプリ
"""
import hmac
import time
from datetime import timedelta

import streamlit as st
from google import genai
from streamlit_cookies_controller import CookieController

from src.config import (
    ANALYZE_EXPECTED_SEC,
    APP_NAME,
    MAX_DIAGNOSES_PER_DAY,
    MAX_VIDEO_SIZE_MB,
    RETRY_503_MAX_ATTEMPTS,
    SUPPORTED_VIDEO_TYPES,
    jst_now,
)
from src.job import ANALYZE, DiagnosisJob
from src.result_view import build_markdown, fallback_note
from src.ui.components import load_css, render_gear_cta, render_html, render_result
from src.ui.input_view import footer_html, progress_html, quota_html, shooting_tips_html, step_html, title_html

# =============================================
# ページ設定（最初に呼ぶ）
# =============================================
st.set_page_config(
    page_title=APP_NAME,
    page_icon="🏃",
    layout="centered",
    initial_sidebar_state="collapsed",
)

load_css()

# =============================================
# Cookie コントローラー
# =============================================
_cookie_controller = CookieController()


def _load_cookie_counts(controller: CookieController) -> int:
    """読み込み専用。書き込みは cookie_write_pending ブロックで行う。"""
    today = jst_now().strftime("%Y-%m-%d")
    cookie_date = controller.get("rfd_date") or ""
    if cookie_date != today:
        return 0
    return int(controller.get("rfd_diag_count") or "0")


# =============================================
# セッション状態の初期化
# =============================================
defaults = {
    "diagnosis_count": 0,
    "is_admin": False,
    "counts_loaded": False,
    "cookie_write_pending": False,
    "_first_render_done": False,
    "last_result": None,
    "last_context": "",
    "last_weakness": "general",
    "last_scores": None,
    "last_used_fallback": False,
    "last_measurements": None,
    "last_video": None,
    "counts_date": None,
    "scroll_to_top": False,
    "phase": "input",      # input / running / result
    "input_gen": 0,        # 入力欄のkeyの世代。診断を始めるたびに変え、前の動画や文面が残らないようにする
    "job": None,
    "job_video": None,
    "job_context": "",
    "job_error": None,
    "job_can_retry": False,
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

if not st.session_state.counts_loaded:
    if st.session_state._first_render_done:
        try:
            count = _load_cookie_counts(_cookie_controller)
            st.session_state.diagnosis_count = count
            st.session_state.counts_loaded = True
        except Exception:
            pass
    else:
        st.session_state._first_render_done = True

# rerun直前にset()すると書き込みが失われるため、次の描画サイクル先頭でまとめて書く
if st.session_state.get("cookie_write_pending"):
    _cookie_opts = dict(
        same_site='none',
        secure=True,
        partitioned=True,
        expires=jst_now() + timedelta(days=2),
    )
    _cookie_controller.set("rfd_date", jst_now().strftime("%Y-%m-%d"), **_cookie_opts)
    _cookie_controller.set("rfd_diag_count", str(st.session_state.diagnosis_count), **_cookie_opts)
    st.session_state.cookie_write_pending = False

# タブを開いたまま日付をまたいだら、回数を新しい日に合わせる（Cookieの書き込みより後に行う）
_today = jst_now().strftime("%Y-%m-%d")
if st.session_state.counts_date != _today:
    if st.session_state.counts_date is not None:
        st.session_state.diagnosis_count = 0
    st.session_state.counts_date = _today

# =============================================
# API クライアント初期化
# =============================================
api_key = st.secrets.get("GEMINI_API_KEY", "")
if not api_key:
    st.error("GEMINI_API_KEY が設定されていません。.streamlit/secrets.toml を確認してください。")
    st.stop()

client = genai.Client(api_key=api_key)

# =============================================
# サイドバー：管理者ログイン
# =============================================
with st.sidebar:
    st.markdown("#### 管理者")
    if st.session_state.is_admin:
        st.success("管理者モード（回数制限なし）")
        if st.button("ログアウト"):
            st.session_state.is_admin = False
            st.rerun()
    else:
        admin_pw = st.text_input("パスワード", type="password", label_visibility="collapsed")
        if st.button("ログイン"):
            expected_pw = st.secrets.get("ADMIN_PASSWORD", "")
            # ADMIN_PASSWORD未設定時は空パスワードが一致してしまうため、未設定なら常に拒否
            if expected_pw and hmac.compare_digest(admin_pw, expected_pw):
                st.session_state.is_admin = True
                st.rerun()
            else:
                st.error("パスワードが違います")


# =============================================
# 画面
# =============================================
def is_limited():
    return st.session_state.diagnosis_count >= MAX_DIAGNOSES_PER_DAY and not st.session_state.is_admin


def go_to(phase):
    st.session_state.phase = phase
    st.session_state.scroll_to_top = True


def report_height():
    """WordPressの埋め込み枠を中身に合わせるため、画面の高さを外側へ送り続ける（受け側はdocs/wordpress-embed.html）

    内容を毎回同じにして、再実行で作り直されないようにする。届かなければ埋め込みは固定の高さのまま。
    """
    with st.container(key="rfd-height"):
        st.iframe(
            """<script>
            let last = 0, sent = 0;
            setInterval(() => { try {
              const el = window.parent.document.querySelector('[data-testid="stMainBlockContainer"]');
              const h = el ? Math.ceil(el.scrollHeight) : 0;
              if (!h || (Math.abs(h - last) < 8 && Date.now() - sent < 3000)) return;
              last = h; sent = Date.now();
              window.top.postMessage({type: 'rfd:height', height: h}, '*');
            } catch (e) {} }, 300);
            </script>""", height=1)


def scroll_to_top_once():
    """画面が切り替わったとき、前の画面のスクロール位置が残らないようにする（失敗しても表示には影響しない）"""
    # 要素の位置がずれると後続が作り直されるため、入れ物は毎回置く
    with st.container(key="rfd-scroll"):
        slot = st.empty()
    if not st.session_state.scroll_to_top:
        return
    st.session_state.scroll_to_top = False
    with slot:
        # 同じ内容のままだと再実行されないため、時刻を入れて毎回別の内容にする
        st.iframe(
            f"<!-- {time.time()} -->"
            """<script>
            const go = () => { try {
              const main = window.parent.document.querySelector('[data-testid="stMain"]');
              if (main) main.scrollTo(0, 0);
            } catch (e) {}
            // WordPressの埋め込みでは外側のページを動かせないため、合図だけ送る（受け側はdocs/wordpress-embed.html）
            try { window.top.postMessage({type: 'rfd:scroll-top'}, '*'); } catch (e) {} };
            go(); setTimeout(go, 200); setTimeout(go, 700);
            </script>""", height=1)


def start_job():
    """診断ボタンのコールバック。次の描画で入力欄を出さずに診断中画面へ移る"""
    ss = st.session_state
    video = ss.get(f"rfd_video_{ss.input_gen}") or (ss.job_video if ss.job_can_retry else None)
    if video is None or is_limited() or ss.job is not None:
        return
    ss.job_video, ss.job_context = video, ss.get(f"rfd_context_{ss.input_gen}") or ""
    ss.job_error, ss.job_can_retry = None, False
    ss.job = DiagnosisJob(client, video.getvalue(), video.name, ss.job_context).start()
    ss.input_gen += 1
    go_to("running")


def render_input():
    ss = st.session_state
    if ss.job_error:
        st.error(ss.job_error)
    if ss.last_result:
        st.button("前回の診断結果を見る", key="rfd_show_result", on_click=go_to, args=("result",), width="stretch")

    with st.container(key="rfd-card-step1"):
        render_html(step_html(1, "動画を選ぶ"))
        uploaded = st.file_uploader(
            f"{' / '.join(SUPPORTED_VIDEO_TYPES).upper()}・最大{MAX_VIDEO_SIZE_MB}MB・5秒〜5分",
            type=SUPPORTED_VIDEO_TYPES, key=f"rfd_video_{ss.input_gen}",
        )
        if uploaded:
            st.video(uploaded)
        elif ss.job_can_retry:
            st.caption(f"前回の動画「{ss.job_video.name}」のまま再試行できます。別の動画にする場合は選び直してください。")
        render_html(shooting_tips_html())

    with st.container(key="rfd-card-step2"):
        render_html(step_html(2, "練習内容・気になる点", "任意"))
        st.text_area(
            "練習内容・気になる点", key=f"rfd_context_{ss.input_gen}", value=ss.job_context, height=140, label_visibility="collapsed",
            placeholder=(
                "例1：1000m×5インターバルの5本目後半です。ペースは3分30秒/kmです。\n"
                "例2：100m走のレース動画です。6コースの黄色いランシャツの選手のフォームを診断してください。"
            ),
        )

    with st.container(key="rfd-card-step3"):
        render_html(step_html(3, "診断する"))
        render_html(quota_html(ss.diagnosis_count, ss.is_admin))
        st.button(
            "フォームを診断する", type="primary", key="rfd_run", on_click=start_job, width="stretch",
            disabled=(uploaded is None and not ss.job_can_retry) or is_limited(),
        )


def progress_message(job):
    if job.stage < ANALYZE:
        return "動画を準備しています"
    if job.progress.get("fallback"):
        return "混雑のため代替モデルで解析しています"
    if job.progress["attempt"] > 1:
        return f"API混雑のため自動再試行しています（{job.progress['attempt']}回目/最大{RETRY_503_MAX_ATTEMPTS}回）"
    return "解析の目安は30秒〜2分です"


def render_running(placeholder):
    """処理は DiagnosisJob のスレッドが進める。再描画・再接続されても同じ処理に付き直すだけで、二重に実行しない"""
    ss = st.session_state
    job = ss.job
    while True:
        done = job.wait(0.5)
        now = time.monotonic()
        ratio = min((now - job.stage_started) / ANALYZE_EXPECTED_SEC, 0.95) if job.stage == ANALYZE else 0.0
        placeholder.markdown(progress_html(job.stage, now - job.started, ratio, progress_message(job), job.measured), unsafe_allow_html=True)
        if done:
            break
    placeholder.empty()

    ss.job = None
    if job.result:
        r = job.result
        ss.last_result, ss.last_scores, ss.last_weakness = r["text"], r["scores"], r["weakness"]
        ss.last_measurements, ss.last_context, ss.last_used_fallback = r["measurements"], r["context"], r["used_fallback"]
        ss.last_video, ss.job_video = ss.job_video, None
        ss.job_context = ""
        ss.pop("rfd_scene", None)
        ss.diagnosis_count += 1
        ss.cookie_write_pending = True
        go_to("result")
    else:
        ss.job_error, ss.job_can_retry = job.error, job.can_retry
        if not job.can_retry:
            ss.job_video = None
        go_to("input")
    # 動画の削除（cleanup）まで終わってからrerun → 次の描画サイクルの先頭でCookieを書く
    st.rerun()


def render_result_screen():
    ss = st.session_state
    render_result(ss.last_result, ss.last_scores, ss.last_measurements, ss.last_video)
    if ss.last_used_fallback:
        st.caption(fallback_note())
    render_gear_cta(ss.last_weakness)

    md_content = build_markdown(
        jst_now().strftime("%Y年%m月%d日"), ss.last_result, ss.last_scores,
        ss.last_measurements, ss.last_context, ss.last_used_fallback,
    )
    st.download_button(
        label="診断結果をダウンロード",
        data=md_content.encode("utf-8-sig"),
        file_name=f"running_form_diagnosis_{jst_now().strftime('%Y%m%d')}.md",
        mime="text/markdown",
        key="rfd_download",
        width="stretch",
        on_click="ignore",
    )
    st.button("入力画面に戻る", key="rfd_back", on_click=go_to, args=("input",), width="stretch")


report_height()
scroll_to_top_once()
render_html(title_html())
if st.session_state.phase == "running" and st.session_state.job is None:
    st.session_state.phase = "input"
# 画面全体を1つのst.emptyに入れる。診断中は中身ごと置き換わり、入力欄が薄く残らない
_slot = st.empty()
if st.session_state.phase == "running":
    render_running(_slot)
else:
    with _slot.container():
        if st.session_state.phase == "result" and st.session_state.last_result:
            render_result_screen()
        else:
            render_input()
render_html(footer_html(jst_now().year))

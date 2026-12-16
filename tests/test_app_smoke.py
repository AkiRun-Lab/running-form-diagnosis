"""
アプリ全体のスモークテスト（Streamlit AppTest）

実際の app.py を通し、入力→診断→結果・CTA・エラー・1日1回制限が壊れていないことを確認する。
Gemini・Cookie・測定層は必ず偽物に差し替える（APIは呼ばない・実キーも読まない）。
実行: python -m pytest tests
"""
import base64
import os
import re
import sys
from dataclasses import dataclass, field

import google.genai
import pytest
import streamlit_cookies_controller
from streamlit.testing.v1 import AppTest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)

import src.analyzer  # noqa: E402
import src.measurement  # noqa: E402
import src.screener  # noqa: E402
from src.config import WEAKNESS_CTA_VARIANTS, jst_now  # noqa: E402

BODY = "## 1. 全体評価（良い点）\n[0:03] 良い点の本文\n\n## 2. 改善すべき点\n- [0:05] 改善点の本文\n\n## 3. 具体的なトレーニング提案\n1. ヒップリフト"
SCORES = 'SCORES_JSON: {"foot_strike": 7, "pelvis_core": 6, "arm_swing": 8, "hip_extension": 5, "vertical_osc": 8}'
RESULT = f"{BODY}\n\n{SCORES}\nWEAKNESS_TAG: glute_core"
RUN = "フォームを診断する"


class FakeCookies:
    """ブラウザのCookieの代わり。書き込みは log に順番どおり残す"""
    store, log = {}, []

    def get(self, name):
        return type(self).store.get(name)

    def set(self, name, value, **opts):
        type(self).log.append((f"cookie:{name}", value, opts))


@dataclass
class FakeMeasurement:
    ok: bool = False
    reason: str = "検出できませんでした"
    metrics: dict = field(default_factory=dict)
    view: str = "side_left"
    window_start_sec: float = 1.2
    window_end_sec: float = 8.4
    pose: dict = None


class Env:
    def __init__(self):
        self.calls, self.result, self.error, self.screen, self.fallback = [], RESULT, None, {"ok": True, "reason": ""}, False
        self.measurement = FakeMeasurement()


@pytest.fixture
def env(monkeypatch):
    e = Env()
    FakeCookies.store, FakeCookies.log = {}, e.calls
    monkeypatch.chdir(APP_DIR)
    monkeypatch.setattr(google.genai, "Client", lambda **k: object())
    monkeypatch.setattr(streamlit_cookies_controller, "CookieController", FakeCookies)

    def upload(client, data, name):
        e.calls.append(("upload", data, name))
        return object()

    def analyze(client, video, context, progress, measurements):
        e.calls.append(("analyze", context, measurements))
        progress["fallback"] = e.fallback
        if e.error:
            raise e.error
        return e.result

    monkeypatch.setattr(src.analyzer, "upload_video", upload)
    monkeypatch.setattr(src.analyzer, "analyze_form", analyze)
    monkeypatch.setattr(src.analyzer, "cleanup_video", lambda c, v: e.calls.append(("cleanup", None, None)))
    monkeypatch.setattr(src.screener, "screen_video", lambda c, v: e.screen)
    monkeypatch.setattr(src.measurement, "measure_running_form", lambda p: e.measurement)
    return e


def start():
    at = AppTest.from_file(os.path.join(APP_DIR, "app.py"), default_timeout=20)
    at.secrets["GEMINI_API_KEY"] = "dummy"
    at.secrets["ADMIN_PASSWORD"] = "test-admin"
    return at.run()


def button(at, label=RUN):
    return next(b for b in at.button if b.label == label)


def diagnose(at, context="テスト練習"):
    at.file_uploader[0].set_value(("run.mp4", b"video-bytes", "video/mp4"))
    at.text_area[0].set_value(context)
    at.run()
    button(at).click()
    return at.run()


def names(e):
    return [c[0] for c in e.calls]


def text(at):
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption])


def plain(at):
    return re.sub(r"<[^>]+>", "", text(at))


def errors(at):
    return "\n".join(x.value for x in at.error)


def test_initial(env):
    at = start()
    assert not at.exception
    assert button(at).disabled and not env.calls and not at.download_button


def test_missing_key(env):
    at = AppTest.from_file(os.path.join(APP_DIR, "app.py"), default_timeout=20)
    at.secrets["GEMINI_API_KEY"] = ""
    at.run()
    assert "GEMINI_API_KEY" in errors(at) and not at.file_uploader


def test_success_order_and_cookie(env):
    at = diagnose(start())
    assert not at.exception and not at.error
    # 診断 → 動画削除 → 次の描画でCookie書き込み（rerun直前の書き込みは失われる）
    assert names(env) == ["upload", "analyze", "cleanup", "cookie:rfd_date", "cookie:rfd_diag_count"]
    assert env.calls[0][1:] == (b"video-bytes", "run.mp4") and env.calls[1][1] == "テスト練習"
    assert env.calls[4][1] == "1"
    for call in env.calls[3:]:
        assert call[2]["same_site"] == "none" and call[2]["secure"] and call[2]["partitioned"]
    body = text(at)
    assert all(s in body for s in ("良い点の本文", "改善点の本文", "ヒップリフト", "6.8", WEAKNESS_CTA_VARIANTS["glute_core"]["url"]))
    assert "SCORES_JSON" not in body and "WEAKNESS_TAG" not in body
    assert "sponsored" in body and at.download_button
    assert at.session_state.diagnosis_count == 1 and not at.file_uploader


def test_rerun_does_not_diagnose_or_write_again(env):
    at = diagnose(start())
    at.run()
    assert names(env).count("analyze") == 1 and names(env).count("cookie:rfd_date") == 1


def test_scores_missing(env):
    env.result = BODY
    at = diagnose(start())
    assert not at.exception and "良い点の本文" in text(at)
    assert at.session_state.last_scores is None and at.session_state.last_weakness == "general"


def test_unstructured_body(env):
    env.result = "見出しのない診断文"
    at = diagnose(start())
    assert not at.exception and "見出しのない診断文" in text(at)


def test_measurement_shown_and_passed(env):
    env.measurement = FakeMeasurement(ok=True, reason="", metrics={
        "cadence": {"value": 182.4, "reliable": True}, "duty_factor": {"value": 30.0, "reliable": False}})
    at = diagnose(start())
    assert "182歩/分" in plain(at) and "接地時間比" not in text(at)
    assert env.calls[1][2]["metrics"]["cadence"]["value"] == 182.4


def test_pose_card_shown(env, monkeypatch):
    jpeg = base64.b64decode("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=")
    import src.overlay
    monkeypatch.setattr(src.overlay, "render_keyframes", lambda path, pose: {"contact": jpeg})   # 実動画がないので描画は偽物
    env.measurement = FakeMeasurement(ok=True, reason="", metrics={"cadence": {"value": 182.4, "reliable": True}}, pose={
        "key_frames": {"contact": {"sec": 7.4}},
        "metrics": {"knee_flexion_at_contact": {"value": 23.6, "reliable": True},
                    "knee_flexion_swing_max": {"value": 101.2, "reliable": True}},
        "secs": [i * 0.1 for i in range(20)], "knee_flexion": [20.0 + i for i in range(20)],
        "hip_angle": [10.0] * 20, "contacts": [2, 12]})
    at = diagnose(start())
    assert not at.exception
    page = plain(at)
    assert "フォームの骨格チェック" in page and "着地時の膝の曲がり" in page and "24°" in page and "0:07" in page
    assert "<svg" in text(at) and "data:image/jpeg;base64," in text(at)
    assert "良い点の本文" in text(at)


def test_pose_card_hidden_without_images(env, monkeypatch):
    import src.overlay
    monkeypatch.setattr(src.overlay, "render_keyframes", lambda path, pose: {})
    env.measurement = FakeMeasurement(ok=True, reason="", metrics={"cadence": {"value": 182.4, "reliable": True}},
                                      pose={"images": {}, "metrics": {}})
    assert "フォームの骨格チェック" not in plain(diagnose(start()))


def test_measurement_exception_continues(env, monkeypatch):
    def boom(_):
        raise ImportError
    monkeypatch.setattr(src.measurement, "measure_running_form", boom)
    at = diagnose(start())
    assert not at.exception and env.calls[1][2] is None and "良い点の本文" in text(at)


def test_screening_ng(env):
    env.screen = {"ok": False, "reason": "人物が映っていません"}
    at = diagnose(start())
    assert "人物が映っていません" in errors(at)
    assert names(env) == ["upload", "cleanup"] and at.session_state.diagnosis_count == 0


@pytest.mark.parametrize("error,message", [
    (RuntimeError("429_RATE_LIMITED: x"), "レート制限"),
    (RuntimeError("503_SERVICE_UNAVAILABLE: x"), "一時的に利用できません"),
    (RuntimeError("TIMEOUT_EXCEEDED: x"), "5分を超えた"),
    (RuntimeError("その他のエラー"), "その他のエラー"),
    (ValueError("動画の長さが 3.0 秒です"), "動画の長さ"),
])
def test_errors_do_not_consume_quota(env, error, message):
    env.error = error
    at = diagnose(start())
    assert not at.exception and message in errors(at)
    assert names(env) == ["upload", "analyze", "cleanup"] and at.session_state.diagnosis_count == 0


def test_fallback_note(env):
    env.fallback = True
    assert "代替モデル（Gemini 3.6 Flash）" in text(diagnose(start()))


def test_limit_from_cookie(env):
    FakeCookies.store = {"rfd_date": jst_now().strftime("%Y-%m-%d"), "rfd_diag_count": "1"}
    at = start().run()  # Cookieは2回目以降の描画で読む
    assert at.session_state.diagnosis_count == 1
    at.file_uploader[0].set_value(("run.mp4", b"v", "video/mp4"))
    at.run()
    assert button(at).disabled


def test_old_cookie_does_not_limit(env):
    FakeCookies.store = {"rfd_date": "2020-01-01", "rfd_diag_count": "1"}
    assert start().run().session_state.diagnosis_count == 0


def back(at):
    at.button(key="rfd_back").click()
    return at.run()


def test_back_and_show_result(env):
    at = back(diagnose(start()))
    assert button(at).disabled and "今日の診断は終了" in text(at) and not at.download_button
    at.button(key="rfd_show_result").click()
    at.run()
    assert at.download_button and "良い点の本文" in text(at) and names(env).count("analyze") == 1


def test_admin_login_unlocks(env):
    at = back(diagnose(start()))
    at.file_uploader[0].set_value(("run2.mp4", b"v2", "video/mp4"))
    at.run()
    at.sidebar.text_input[0].set_value("wrong")
    button(at, "ログイン").click()
    at.run()
    assert not at.session_state.is_admin and button(at).disabled
    at.sidebar.text_input[0].set_value("test-admin")
    button(at, "ログイン").click()
    at.run()
    assert at.session_state.is_admin and not button(at).disabled


def test_scene_buttons_do_not_rediagnose(env):
    at = diagnose(start())
    assert [b.label for b in at.button if b.key and b.key.startswith("rfd_scene_")] == ["0:03 良い点", "0:05 改善点"]
    at.button(key="rfd_scene_1").click()
    at.run()
    assert not at.exception and at.session_state.rfd_scene == (5, 1)
    at.button(key="rfd_scene_1").click()
    at.run()
    assert at.session_state.rfd_scene == (5, 2) and names(env).count("analyze") == 1


def test_error_hides_previous_result(env):
    at = back(diagnose(start()))
    at.session_state.is_admin = True
    env.error = RuntimeError("503_SERVICE_UNAVAILABLE: x")
    at.run()
    at = diagnose(at)
    assert "一時的に利用できません" in errors(at) and "良い点の本文" not in text(at) and not at.download_button
    # 前回の結果は消さず、別画面で見られる
    at.button(key="rfd_show_result").click()
    assert "良い点の本文" in text(at.run())


def test_retry_with_same_video(env):
    env.error = RuntimeError("503_SERVICE_UNAVAILABLE: x")
    at = diagnose(start(), "メモ")
    assert not button(at).disabled and "run.mp4" in text(at) and at.text_area[0].value == "メモ"
    env.error = None
    button(at).click()
    at.run()
    assert "良い点の本文" in text(at) and not at.error
    assert [c[1:] for c in env.calls if c[0] == "upload"] == [(b"video-bytes", "run.mp4")] * 2


def test_rejected_video_cannot_retry(env):
    env.screen = {"ok": False, "reason": "NG"}
    assert button(diagnose(start())).disabled


def test_unexpected_exception_is_not_leaked(env):
    env.error = KeyError("internal")
    at = diagnose(start())
    assert not at.exception and "予期しないエラー" in errors(at) and names(env)[-1] == "cleanup"


def test_reconnect_attaches_to_running_job(env):
    """処理中の画面が再実行されても、同じ処理に付き直すだけで二重に実行しない"""
    from src.job import DiagnosisJob
    at = start()
    job = DiagnosisJob(object(), b"v", "run.mp4", "").start()
    at.session_state.job, at.session_state.phase = job, "running"
    at.run()
    assert names(env).count("analyze") == 1 and at.session_state.phase == "result" and at.session_state.diagnosis_count == 1
    assert at.session_state.job is None


def test_running_without_job_returns_to_input(env):
    at = start()
    at.session_state.phase = "running"
    at.run()
    assert at.file_uploader and not at.exception and not env.calls


def test_running_screen_has_no_inputs(env, monkeypatch):
    """診断中は入力欄と診断ボタンを出さない"""
    from src.job import DiagnosisJob

    class Endless(DiagnosisJob):
        def wait(self, timeout):
            raise RuntimeError("stop here")
    at = start()
    at.session_state.job, at.session_state.phase = Endless(object(), b"v", "run.mp4", ""), "running"
    at.run()
    assert not at.file_uploader and not [b for b in at.button if b.label == RUN]


def test_quota_resets_when_date_changes(env):
    at = back(diagnose(start()))
    at.session_state.counts_date = "2020-01-01"
    at.run()
    assert at.session_state.diagnosis_count == 0 and "今日の残り" in text(at)


def test_cookie_written_before_date_reset(env):
    """日付が変わる瞬間に診断が終わっても、Cookieには消費した回数を書く"""
    at = start()
    at.session_state.diagnosis_count, at.session_state.cookie_write_pending = 1, True
    at.session_state.counts_date, at.session_state.counts_loaded = "2020-01-01", True
    at.run()
    assert [c[1] for c in env.calls if c[0] == "cookie:rfd_diag_count"] == ["1"]


def test_screening_ng_keeps_footer(env):
    env.screen = {"ok": False, "reason": "NG"}
    assert "AkiRun" in text(diagnose(start())).split("©")[-1]


def test_ai_html_is_not_rendered(env):
    env.result = RESULT.replace("良い点の本文", "<script>x</script>")
    at = diagnose(start())
    assert all(not m.allow_html for m in at.markdown if "<script>" in m.value)


def test_stale_click_over_limit_is_refused(env):
    """ボタンが有効に見えていても、上限に達していれば診断を始めない"""
    at = start()
    at.file_uploader[0].set_value(("run.mp4", b"v", "video/mp4"))
    at.run()
    at.session_state.diagnosis_count = 1
    button(at).click()
    at.run()
    assert not env.calls and at.session_state.phase == "input"


def test_second_click_while_running_is_refused(env):
    from src.job import DiagnosisJob
    at = start()
    at.file_uploader[0].set_value(("run.mp4", b"v", "video/mp4"))
    at.run()
    at.session_state.job = DiagnosisJob(object(), b"first", "first.mp4", "").start()
    button(at).click()
    at.run()
    assert [c[1] for c in env.calls if c[0] == "upload"] == [b"first"]

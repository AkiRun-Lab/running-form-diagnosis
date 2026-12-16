"""
診断1回分の処理（計測→アップロード→チェック→解析→動画削除）をバックグラウンドで実行する

画面の再実行や再接続で処理が中断・二重実行（＝二重課金）されないよう、画面から切り離す。
このモジュールと、ここから呼ぶ関数では streamlit（st.*）を呼ばないこと。
"""
import os
import tempfile
import threading
import time
from dataclasses import asdict

from . import analyzer, screener
from .config import MEASUREMENT_ENABLED

MEASURE, UPLOAD, SCREEN, ANALYZE = range(4)
_UNEXPECTED = "予期しないエラーが発生しました。しばらく待ってから再試行してください。"


class DiagnosisJob:
    def __init__(self, client, video_bytes, filename, context):
        self.client, self.video_bytes, self.filename, self.context = client, video_bytes, filename, context
        self.stage = MEASURE
        self.measured = None          # None=未完了 / True=計測できた / False=計測なし
        self.progress = {"attempt": 1}
        self.started = time.monotonic()
        self.stage_started = self.started
        self.result = None            # 成功時の dict
        self.error = None             # 失敗時の表示文
        self.can_retry = False        # 同じ動画でもう一度試せる失敗か
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def wait(self, timeout):
        """終わったら True"""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _next(self, stage):
        self.stage, self.stage_started = stage, time.monotonic()

    def _measure(self):
        """失敗（mediapipe未導入・検出不能等）はすべて握りつぶし、診断は必ず続行する"""
        if not MEASUREMENT_ENABLED:
            return None
        path = None
        try:
            suffix = os.path.splitext(self.filename)[1] or ".mp4"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                path = tmp.name
                tmp.write(self.video_bytes)
            # mediapipe未導入環境ではImportErrorになりうるため遅延import
            from .measurement import measure_running_form
            measurements = asdict(measure_running_form(path))
            pose = measurements.get("pose")
            if pose:
                t0 = time.perf_counter()
                try:
                    from .overlay import render_keyframes
                    pose["images"] = render_keyframes(path, pose)
                except Exception:
                    pose["images"] = {}
                pose["overlay_ms"] = round((time.perf_counter() - t0) * 1000)
            return measurements
        except Exception:
            return None
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _run(self):
        video_file = None
        try:
            measurements = self._measure()
            self.measured = bool(measurements and measurements.get("ok"))
            self._next(UPLOAD)
            video_file = analyzer.upload_video(self.client, self.video_bytes, self.filename)
            self.video_bytes = None
            self._next(SCREEN)
            screened = screener.screen_video(self.client, video_file)
            if not screened["ok"]:
                raise ValueError(f"この動画は診断できません。\n\n{screened['reason']}")
            self._next(ANALYZE)
            text = analyzer.analyze_form(self.client, video_file, self.context, self.progress, measurements)
            body, scores = analyzer.extract_scores_json(text)
            body, weakness = analyzer.extract_weakness_tag(body)
            result = {"text": body, "scores": scores, "weakness": weakness, "measurements": measurements,
                      "context": self.context.strip(), "used_fallback": bool(self.progress.get("fallback"))}
        except ValueError as e:
            self.error = str(e)
        except RuntimeError as e:
            self.error, self.can_retry = error_message(str(e)), True
        except Exception:
            self.error, self.can_retry = _UNEXPECTED, True
        else:
            self.result = result
        finally:
            self.video_bytes = None
            if video_file:
                analyzer.cleanup_video(self.client, video_file)


def error_message(err):
    if "429_RATE_LIMITED" in err:
        return "APIのレート制限に達しました。しばらく待ってから再試行してください。"
    if "503_SERVICE_UNAVAILABLE" in err:
        return "APIが一時的に利用できません。しばらく待ってから再試行してください。"
    if "TIMEOUT_EXCEEDED" in err:
        return "解析が5分を超えたため中断しました。動画を短くする・圧縮するなどして再試行してください。（診断回数は消費されていません）"
    return err

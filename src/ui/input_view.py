"""
ヘッダー・入力画面・診断中画面・フッターのHTML部品。1行のHTML文字列を返す
（改行や字下げを入れるとMarkdownのコードブロックになる）
"""
import html

from ..config import APP_NAME, APP_VERSION, MAX_DIAGNOSES_PER_DAY

BLOG_URL = "https://akirun.net/"
GUIDE_URL = "https://akirun.net/running-form-diagnosis-app-howto/"
MPC_URL = "https://akirun.net/lp/marathon-simulator/"
MTP_URL = "https://akirun.net/lp/ai-marathon-coach/"
PHASES = ("フォームを計測", "動画をアップロード", "診断できる動画かチェック", "フォームを解析")


def _e(v):
    return html.escape(str(v), quote=True)


def title_html():
    return (f'<div class="rfd-title"><div class="k">RUNNING FORM DIAGNOSIS</div><div class="h" role="heading" aria-level="1">{_e(APP_NAME).replace("診断", "<wbr>診断")}</div>'
            f'<div class="s">動画1本で、AIが走りの課題を診断</div><div class="v">v{_e(APP_VERSION)}</div></div>')


def step_html(number, title, note=""):
    n = f'<span class="rfd-label">{_e(note)}</span>' if note else ""
    return f'<div class="rfd-step"><span class="n">{int(number)}</span><span class="t" role="heading" aria-level="2">{_e(title)}</span>{n}</div>'


def shooting_tips_html():
    chips = "".join(f'<span class="rfd-chip">{c}</span>' for c in ("真横から", "ランナー1人", "全身が映る", "5秒以上", "通常速度"))
    return ('<div class="rfd-tips"><b>おすすめの撮り方</b><div class="rfd-label">この撮り方なら、フォーム診断に加えて、ピッチ（1分間の歩数）や体の前傾角度なども自動で測れます。</div>'
            f'<div class="chips">{chips}</div><div class="rfd-label">レース動画やスロー撮影でも、フォーム診断は受けられます（数値の計測は付きません）。</div></div>')


def quota_html(used, is_admin):
    if is_admin:
        return '<div class="rfd-quota">管理者モード（回数制限なし）</div>'
    left = max(MAX_DIAGNOSES_PER_DAY - used, 0)
    if not left:
        return '<div class="rfd-quota warn">今日の診断は終了しました。明日またお試しください。</div>'
    return f'<div class="rfd-quota">今日の残り <b>{left}</b> 回（1日{MAX_DIAGNOSES_PER_DAY}回無料）</div>'


def progress_html(stage, elapsed, ratio, message, measured=None):
    m, s = divmod(int(elapsed), 60)
    rows = []
    for i, name in enumerate(PHASES):
        if i < stage:
            mark, label, cls = "✓", name, "ok"
            if i == 0 and measured is False:
                mark, label = "–", f"{name}（この動画では計測なし）"
        else:
            mark, label, cls = i + 1, name, "on" if i == stage else ""
        rows.append(f'<div class="ph {cls}"><i>{mark}</i>{_e(label)}</div>')
    return (f'<div class="rfd-card rfd-prog"><div class="rfd-head"><div class="rfd-h2" role="heading" aria-level="2">フォームを診断中</div><div class="clock">{m}:{s:02d}</div></div>'
            f'{"".join(rows)}<div class="track"><i style="width:{ratio * 100:.0f}%"></i></div><div class="msg">{_e(message)}</div>'
            '<div class="rfd-label">診断が終わるまで、この画面を開いたままにしてください。</div></div>')


def footer_html(year):
    return (f'<div class="rfd-foot"><div class="bt"><a class="rfd-link on" href="{BLOG_URL}" target="_blank" rel="noopener noreferrer">AkiRun ブログ ›</a>'
            f'<a class="rfd-link" href="{GUIDE_URL}" target="_blank" rel="noopener noreferrer">使い方ガイド ›</a></div>'
            f'<div class="rfd-label"><a href="{MPC_URL}" target="_blank" rel="noopener noreferrer">マラソンペース計算ツール</a> ｜ '
            f'<a href="{MTP_URL}" target="_blank" rel="noopener noreferrer">マラソントレーニング・プランナー</a></div>'
            f'<div class="rfd-label">{_e(APP_NAME)} v{_e(APP_VERSION)} ｜ © {int(year)} AkiRun</div></div>')

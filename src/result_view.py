"""
診断結果の表示整形（純粋関数）

AIの診断本文・スコア・計測値を、画面とダウンロード用Markdownに使うデータへ変換する。
診断の中身は変えない。見出しが想定と違う本文は分割せず、呼び出し側が全文を表示する。
"""
import re

from .config import GEMINI_FALLBACK_LABEL, SCORE_ITEMS

SECTION_TITLES = {1: "全体評価（良い点）", 2: "改善すべき点", 3: "具体的なトレーニング提案"}
# 「動画で確かめる」のボタン名（トレーニング提案の時刻は場面を指さないため対象外）
_SCENE_LABELS = {1: "良い点", 2: "改善点"}
MAX_SCENES = 8

_HEADING_RE = re.compile(r"^##[ \t]+([1-3])[.．][ \t]*.*$", re.MULTILINE)
# [0:03] [0:03-0:05] [0:03、0:15] のような角括弧。ペース（3:30/km）は角括弧で囲まれないため拾わない
_TIME_BRACKET_RE = re.compile(r"\[((?:\d{1,2}:[0-5]\d)(?:\s*[-–〜~、,，]\s*\d{1,2}:[0-5]\d)*)\](?!\()")
_TIME_RE = re.compile(r"(\d{1,2}):([0-5]\d)")

# metrics辞書のキー → (表示ラベル, 値のフォーマット関数, 単位)。順序は表示順
_MEASUREMENT_DISPLAY = [
    ("cadence", "ケイデンス（ピッチ）", lambda v: f"{v:.0f}", "歩/分"),
    ("trunk_lean", "体幹前傾角", lambda v: f"{v:.1f}", "°"),
    ("vertical_osc_ratio", "上下動比（対身長）", lambda v: f"{v:.1f}", "%"),
    ("overstride", "オーバーストライド指標（対身長）", lambda v: f"{v:.1f}", "%"),
    ("duty_factor", "接地時間比", lambda v: f"{v:.0f}", "%"),
]
_VIEW_LABELS = {"side_left": "側面", "side_right": "側面", "front_or_back": "前後方向"}


def split_sections(text):
    """本文を {1: 本文, 2: 本文, 3: 本文} に分ける。1〜3が順に1回ずつ揃わなければ None。

    最初の見出しより前に文章がある場合も、表示から落とさないよう None を返す。
    """
    heads = list(_HEADING_RE.finditer(text))
    if [int(h.group(1)) for h in heads] != [1, 2, 3] or text[:heads[0].start()].strip(" \n\t-"):
        return None
    ends = [h.start() for h in heads[1:]] + [len(text)]
    sections = {int(h.group(1)): re.sub(r"(?:^|\n)-{3,}\s*$", "", text[h.end():e].strip()).strip() for h, e in zip(heads, ends)}
    return sections if all(sections.values()) else None


def mark_times(text):
    """本文中の [0:03] を、時刻チップとして表示するためインラインコードにする"""
    return _TIME_BRACKET_RE.sub(r"`\1`", text)


def find_scenes(sections):
    """[(秒, "0:03 良い点"), ...] を時刻順に返す（同じ時刻・同じ種類は1つにまとめる）"""
    scenes = set()
    for number, label in _SCENE_LABELS.items():
        for bracket in _TIME_BRACKET_RE.finditer((sections or {}).get(number, "")):
            # 範囲は先頭の時刻だけ、列挙は全部
            for part in re.split(r"[、,，]", bracket.group(1)):
                m, s = map(int, _TIME_RE.search(part).groups())
                scenes.add((m * 60 + s, f"{m}:{s:02d} {label}"))
    return sorted(scenes)[:MAX_SCENES]


def overall_score(scores):
    return sum(scores.values()) / len(scores)


def lowest_items(scores):
    """最も低い項目のラベル。全項目が同点なら空（強調しない）"""
    low = min(scores.values())
    if low == max(scores.values()):
        return []
    return [label for key, label in SCORE_ITEMS.items() if scores[key] == low]


def measurement_display(measurements):
    """信頼できる計測値が1つ以上あるときだけ表示用データを返す（なければ None）

    Returns: {"rows": [(label, 値, 単位), ...], "window": "1.2〜8.4秒", "view_label": str}
    """
    if not measurements or not measurements.get("ok"):
        return None
    metrics = measurements.get("metrics") or {}
    rows = []
    for key, label, fmt, unit in _MEASUREMENT_DISPLAY:
        m = metrics.get(key)
        if m and m.get("reliable") and m.get("value") is not None:
            rows.append((label, fmt(m["value"]), unit))
    if not rows:
        return None
    start, end = measurements.get("window_start_sec") or 0.0, measurements.get("window_end_sec") or 0.0
    return {"rows": rows, "window": f"{start:.1f}〜{end:.1f}秒",
            "view_label": _VIEW_LABELS.get(measurements.get("view"), "不明")}


# 骨格チェックのパネル：(key_frames/imagesのキー, 場面名, 角度の見出し, metricsのキー)。順序は表示順
_POSE_PANELS = [
    ("contact", "接地の瞬間", "着地時の膝の曲がり", "knee_flexion_at_contact"),
    ("toe_off_ext", "蹴り出し", "股関節の伸び（後ろへの振り）", "hip_extension_max"),
    ("swing", "振り戻し", "膝の畳み（最大の曲がり）", "knee_flexion_swing_max"),
]
_CHART_FALLBACK_SEC = 1.5   # 接地が1回以下のとき、解析区間の先頭から切り出す長さ
_CHART_PAD = 2              # 接地間の前後に足すサンプル数
_CHART_MIN_VALID_RATIO = 0.6  # 表示区間で角度が取れているサンプルの割合の下限（下回るとグラフを出さない）
_CHART_GATE_METRICS = ("knee_flexion_swing_max", "hip_extension_max")  # どちらかがreliableのときだけグラフを出す


def format_sec(sec):
    """動画内の秒を 0:07 形式にする（診断文の時刻表記と同じ）"""
    total = int(max(0, sec))
    return f"{total // 60}:{total % 60:02d}"


def _pose_angle(pose, key):
    m = (pose.get("metrics") or {}).get(key)
    if m and m.get("reliable") and m.get("value") is not None:
        return f"{round(m['value'])}°"
    return None


def _pose_chart(pose):
    """膝・股関節の角度系列から表示用の区間を切り出す。Noneは残す。描ける系列がなければ None"""
    if not any(_pose_angle(pose, k) for k in _CHART_GATE_METRICS):
        return None  # 角度が信頼できないときは推移も見せない（途切れた線や外れ値が並ぶだけになる）
    secs = pose.get("secs") or []
    knee, hip = pose.get("knee_flexion") or [], pose.get("hip_angle") or []
    n = min(len(secs), len(knee), len(hip))
    if n < 2:
        return None
    contacts = [i for i in (pose.get("contacts") or []) if 0 <= i < n]
    if len(contacts) >= 2:
        lo, hi = max(0, contacts[0] - _CHART_PAD), min(n - 1, contacts[1] + _CHART_PAD)
    else:
        lo = 0
        hi = max(i for i in range(n) if secs[i] - secs[0] <= _CHART_FALLBACK_SEC)
    if hi <= lo:
        return None
    knee, hip = knee[lo:hi + 1], hip[lo:hi + 1]
    valid = sum(k is not None and h is not None for k, h in zip(knee, hip))
    if valid < _CHART_MIN_VALID_RATIO * len(knee):
        return None
    m = (pose.get("metrics") or {}).get("knee_flexion_swing_max") or {}
    knee_ref = float(m["value"]) if m.get("reliable") and m.get("value") is not None else None
    return {"secs": secs[lo:hi + 1], "knee": knee, "hip": hip,
            "contact_secs": [secs[i] for i in contacts if lo <= i <= hi],
            "knee_ref": knee_ref}   # 膝の畳みの代表値（解析区間全体のP95）。グラフに横の点線で示す


def pose_display(measurements):
    """骨格チェック（β）カードの表示用データ。画像が1枚もなければ None

    Returns: {"panels": [{"key","title","time","angle_label","angle","image"}], "elbow": "95°" | None, "chart": dict | None}
    """
    pose = (measurements or {}).get("pose")
    if not pose:
        return None
    images = pose.get("images") or {}
    key_frames = pose.get("key_frames") or {}
    panels = []
    for key, title, angle_label, metric_key in _POSE_PANELS:
        image = images.get(key)
        if not image:
            continue
        sec = (key_frames.get(key) or {}).get("sec")
        panels.append({"key": key, "title": title, "image": image,
                       "time": format_sec(sec) if sec is not None else None,
                       "angle_label": angle_label, "angle": _pose_angle(pose, metric_key)})
    if not panels:
        return None
    return {"panels": panels, "elbow": _pose_angle(pose, "elbow_angle"), "chart": _pose_chart(pose)}


def fallback_note():
    return f"※ APIの混雑のため、代替モデル（{GEMINI_FALLBACK_LABEL}）で診断しました。"


def build_markdown(today, text, scores=None, measurements=None, context="", used_fallback=False):
    """ダウンロード用のMarkdown"""
    note = f"\n> {fallback_note()}\n" if used_fallback else ""
    ctx = f"\n> コンテキスト：{context}\n" if context else ""
    parts = [f"# ランニングフォーム診断レポート\n\n診断日：{today}{note}{ctx}\n\n---\n"]
    if scores:
        rows = "\n".join(f"| {label} | {scores[key]} |" for key, label in SCORE_ITEMS.items())
        parts.append(f"## 診断スコア\n\n| 項目 | スコア |\n|---|---|\n{rows}\n| **総合スコア** | **{overall_score(scores):.1f}** |\n\n---\n")
    display = measurement_display(measurements)
    if display:
        rows = "\n".join(f"| {label} | {value}{unit} |" for label, value, unit in display["rows"])
        parts.append(f"## フォーム計測結果（試験版）\n\n| 指標 | 値 |\n|---|---|\n{rows}\n\n"
                     f"解析区間：{display['window']}　撮影方向：{display['view_label']}\n\n---\n")
    pose = pose_display(measurements)
    if pose:
        rows = [f"| {p['angle_label']}（{p['title']}） | {p['angle']} |" for p in pose["panels"] if p["angle"]]
        if pose["elbow"]:
            rows.append(f"| 腕振りの肘の角度 | {pose['elbow']} |")
        if rows:
            parts.append("## フォームの骨格チェック（β）\n\n| 指標 | 値 |\n|---|---|\n" + "\n".join(rows)
                         + "\n\n角度はスマホ動画からの推定値です。撮影角度や服装で数度ずれることがあります。\n\n---\n")
    return "\n".join(parts + [text])

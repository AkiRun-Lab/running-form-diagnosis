"""キーフレームの静止画（手前側の骨格を描いたJPEG）を生成する（STEP C）。

cv2・numpyのみに依存し、Streamlitには依存しない。動画は measurement.py の collect() と
同じ方法（先頭から順読み・シーク不使用・同じ縮小）で読む。文字は描かない（ラベルはUI側）。
"""
from __future__ import annotations

import cv2
import numpy as np

from .measurement import _TARGET_LONG_EDGE_PX, _resize_long_edge

_MAX_REREAD_FRAMES = 18000
_JPEG_QUALITY = 80
_ACCENT_BGR = (238, 211, 34)   # アプリのアクセント #22D3EE（RGB）をBGRで
_OUTLINE_BGR = (20, 15, 11)    # 暗色の縁取り
_OPACITY = 0.8
_OUT_MAX_HEIGHT = 640
_ASPECT = 3.0 / 4.0            # 横:縦
_PAD_TOP, _PAD_BOTTOM, _PAD_SIDE = 0.35, 0.15, 0.45   # 人物高に対する余白
_BIG_JOINTS = ("hip", "knee", "elbow")

# 描画する線分（点名の並び）
_POLYLINES = [
    ("shoulder", "elbow", "wrist"),
    ("shoulder", "hip", "knee", "ankle", "heel", "foot_index", "ankle"),
]


def draw_skeleton(frame: np.ndarray, landmarks: dict) -> np.ndarray:
    """frameのコピーに手前側の骨格を半透明で描いて返す。入力は変更しない。

    線幅・円径は画像の高さ基準（高さ640pxで線2〜3px・関節円4px・強調円6px）。
    """
    base = frame.copy()
    layer = frame.copy()
    h, w = base.shape[:2]
    k = max(h, w) / 640.0 if max(h, w) < 640 else h / 640.0
    k = max(k, 0.5)
    line_w = max(2, int(round(2.5 * k)))
    thin_w = max(1, int(round(line_w * 0.6)))
    r_small = max(3, int(round(4 * k)))
    r_big = max(4, int(round(6 * k)))
    outline = 1

    def P(name):
        v = landmarks.get(name)
        if v is None:
            return None
        return (int(round(v[0])), int(round(v[1])))

    segments = []  # (p1, p2, 太さ)
    for chain in _POLYLINES:
        for a_, b_ in zip(chain[:-1], chain[1:]):
            pa, pb = P(a_), P(b_)
            if pa and pb:
                segments.append((pa, pb, line_w))
    pn, ps = P("ear") or P("nose"), P("shoulder")   # 体軸：耳→肩（鼻は顔の前端で軸が前に傾くため使わない）
    if pn and ps:
        segments.append((pn, ps, thin_w))

    for pa, pb, t in segments:   # 縁取りを先に
        cv2.line(layer, pa, pb, _OUTLINE_BGR, t + 2 * outline, cv2.LINE_AA)
    for pa, pb, t in segments:
        cv2.line(layer, pa, pb, _ACCENT_BGR, t, cv2.LINE_AA)

    for name in landmarks:
        p = P(name)
        if p is None or name == "nose":
            continue
        r = r_big if name in _BIG_JOINTS else r_small
        cv2.circle(layer, p, r + outline, _OUTLINE_BGR, -1, cv2.LINE_AA)
        cv2.circle(layer, p, r, _ACCENT_BGR, -1, cv2.LINE_AA)
    return cv2.addWeighted(layer, _OPACITY, base, 1.0 - _OPACITY, 0)


def compute_crop(landmarks: dict, img_w: int, img_h: int) -> tuple:
    """全landmarksの外接矩形に余白を付け、3:4（横:縦）にした (x0, y0, x1, y1) を返す。

    画像外にはみ出す分は内側へずらし、それでも収まらなければ画像端でクリップする。
    """
    xs = [v[0] for v in landmarks.values()]
    ys = [v[1] for v in landmarks.values()]
    x_min, x_max, y_min, y_max = min(xs), max(xs), min(ys), max(ys)
    person_h = max(y_max - y_min, 1.0)
    top = y_min - _PAD_TOP * person_h
    bottom = y_max + _PAD_BOTTOM * person_h
    left = x_min - _PAD_SIDE * person_h
    right = x_max + _PAD_SIDE * person_h
    cw, ch = right - left, bottom - top
    cx, cy = (left + right) / 2, (top + bottom) / 2
    if cw / ch < _ASPECT:
        cw = ch * _ASPECT
    else:
        ch = cw / _ASPECT
    x0, y0 = cx - cw / 2, cy - ch / 2
    # はみ出しを内側へずらす
    if x0 < 0:
        x0 = 0.0
    if y0 < 0:
        y0 = 0.0
    if x0 + cw > img_w:
        x0 = img_w - cw
    if y0 + ch > img_h:
        y0 = img_h - ch
    x0, y0 = max(x0, 0.0), max(y0, 0.0)
    x1, y1 = min(x0 + cw, img_w), min(y0 + ch, img_h)
    return int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))


def compute_fixed_crop(extent_points, hip_x: float, person_h: float, img_w: int, img_h: int) -> tuple:
    """人物高から決めた固定サイズ（高さ=人物高x1.5・幅=高さx3/4）の枠を返す (x0, y0, x1, y1)。

    中心はx=腰・y=extent_pointsの外接矩形の中心。extentがはみ出す場合は枠を移動して収める
    （サイズは変えない）。画像外は内側へずらし、それでも足りなければ画像端でクリップする。
    """
    ch = person_h * (_PAD_TOP + 1.0 + _PAD_BOTTOM)
    cw = ch * _ASPECT
    ys = [p[1] for p in extent_points]
    xs = [p[0] for p in extent_points]
    cy = (min(ys) + max(ys)) / 2
    x0, y0 = hip_x - cw / 2, cy - ch / 2
    # extentを収める
    if max(xs) - min(xs) <= cw:
        x0 = min(max(x0, max(xs) - cw), min(xs))
    if max(ys) - min(ys) <= ch:
        y0 = min(max(y0, max(ys) - ch), min(ys))
    # 画像内へ
    x0 = max(0.0, min(x0, img_w - cw))
    y0 = max(0.0, min(y0, img_h - ch))
    ix0, iy0 = int(round(x0)), int(round(y0))
    icw, ich = int(round(cw)), int(round(ch))   # サイズは整数に固定（3枚で同一）
    return ix0, iy0, min(ix0 + icw, img_w), min(iy0 + ich, img_h)


def frame_person_height(landmarks: dict, extent_points) -> float | None:
    """その場面の人物高（頭の点＝鼻、無ければ耳 〜 足部の最下点のy差・縮小フレームpx）。求まらなければ None"""
    head = landmarks.get("nose") or landmarks.get("ear")
    ys = [p[1] for p in (extent_points or [])]
    if not head or not ys:
        return None
    h = max(ys) - head[1]
    return float(h) if h > 0 else None


def _render_one(orig_frame: np.ndarray, small_size: tuple, kf: dict, person_h) -> bytes:
    """元解像度フレームを人物周辺でクロップし、縦640px以下に縮小して骨格を描いたJPEG bytes。"""
    landmarks = kf["landmarks"]
    oh, ow = orig_frame.shape[:2]
    scale = max(ow, oh) / float(max(small_size))
    lm = {k: (v[0] * scale, v[1] * scale) for k, v in landmarks.items()}
    if person_h:
        ext_small = kf.get("extent_points") or list(landmarks.values())
        h_frame = frame_person_height(landmarks, ext_small)
        if h_frame:   # その場面の人物高で切り出す（カメラに近づく/遠ざかる動画でも人物の大きさを揃える）
            person_h = h_frame
        ext = [(p[0] * scale, p[1] * scale) for p in ext_small]
        x0, y0, x1, y1 = compute_fixed_crop(ext, lm["hip"][0], person_h * scale, ow, oh)
    else:
        x0, y0, x1, y1 = compute_crop(lm, ow, oh)
    crop = orig_frame[y0:y1, x0:x1]
    ch = crop.shape[0]
    f = min(1.0, _OUT_MAX_HEIGHT / float(ch))   # 拡大はしない
    if f < 1.0:
        crop = cv2.resize(crop, (max(1, int(round(crop.shape[1] * f))), max(1, int(round(ch * f)))),
                          interpolation=cv2.INTER_AREA)
    lm_out = {k: ((v[0] - x0) * f, (v[1] - y0) * f) for k, v in lm.items()}
    img = draw_skeleton(crop, lm_out)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, _JPEG_QUALITY])
    if not ok:
        raise ValueError("encode failed")
    return buf.tobytes()


def render_keyframes(video_path: str, pose: dict) -> dict:
    """pose["key_frames"]の各フレームに骨格を描いたJPEG bytesを {キー名: bytes} で返す。"""
    key_frames = (pose or {}).get("key_frames") or {}
    wanted: dict = {}  # orig_idx -> [name...]
    for name, kf in key_frames.items():
        if not kf:
            continue
        idx = int(kf["orig_idx"])
        if idx >= _MAX_REREAD_FRAMES:
            continue
        wanted.setdefault(idx, []).append(name)
    if not wanted:
        return {}

    person_h = pose.get("person_height_px")
    expected = pose.get("frame_size") or [None, None]
    last = max(wanted)
    out: dict = {}
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return {}
    try:
        idx = 0
        while idx <= last:
            ok, frame = cap.read()
            if not ok:
                break
            if idx in wanted:
                try:
                    small = _resize_long_edge(frame, _TARGET_LONG_EDGE_PX)
                    fh, fw = small.shape[:2]
                    if [fw, fh] == list(expected):
                        for name in wanted[idx]:
                            out[name] = _render_one(frame, (fw, fh), key_frames[name], person_h)
                except Exception:
                    pass
            idx += 1
    finally:
        cap.release()
    return out

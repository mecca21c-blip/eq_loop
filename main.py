import os
import sys
import math
import shutil
import tempfile
import subprocess
from dataclasses import dataclass
from typing import Optional, Tuple, List

from PIL import Image, ImageDraw, ImageOps

from PySide6.QtCore import Qt, QRectF, QPointF, QSizeF
from PySide6.QtGui import QPixmap, QImage, QAction, QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFileDialog, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QComboBox, QSpinBox, QDoubleSpinBox, QSlider, QMessageBox,
    QGraphicsView, QGraphicsScene, QGraphicsItem, QGraphicsObject, QGroupBox, QFormLayout,
    QCheckBox
)

APP_NAME = "eq_loop"


# -------------------------
# Utils
# -------------------------
def which_ffmpeg() -> Optional[str]:
    # 1) PyInstaller onefile 실행 시: _MEIPASS 안에 포함 파일이 풀림
    if hasattr(sys, "_MEIPASS"):
        cand = os.path.join(sys._MEIPASS, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if os.path.isfile(cand):
            return cand

    # 2) exe 옆(배포 폴더)에 ffmpeg.exe가 있는 경우
    exe_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    cand = os.path.join(exe_dir, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if os.path.isfile(cand):
        return cand

    # 3) 개발 중: main.py 폴더 옆
    here = os.path.dirname(os.path.abspath(__file__))
    cand = os.path.join(here, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if os.path.isfile(cand):
        return cand

    # 4) PATH
    return shutil.which("ffmpeg")

def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    qimg = QImage(data, img.width, img.height, QImage.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


def is_image(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in [".png", ".jpg", ".jpeg", ".webp", ".bmp"]


def is_video(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in [".mp4", ".mov", ".m4v", ".webm"]


def safe_run(cmd: list) -> Tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True)
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    return p.returncode, out


def extract_first_frame(ffmpeg: str, video_path: str) -> Image.Image:
    tmpdir = tempfile.mkdtemp(prefix="eq_loop_prev_")
    try:
        outpng = os.path.join(tmpdir, "frame0.png")
        cmd = [
            ffmpeg, "-y",
            "-ss", "0",
            "-i", video_path,
            "-vframes", "1",
            outpng
        ]
        code, out = safe_run(cmd)
        if code != 0 or (not os.path.isfile(outpng)):
            raise RuntimeError("MP4 미리보기 프레임 추출 실패:\n" + out)
        return Image.open(outpng).convert("RGBA")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def loop_phase(t: float, duration: float) -> float:
    return 2.0 * math.pi * (t / max(0.0001, duration))


# -------------------------
# Color presets
# -------------------------
COLOR_PRESETS = {
    "시안-퍼플": ((0, 220, 255), (200, 60, 255)),
    "그린-블루": ((60, 255, 180), (80, 160, 255)),
    "오렌지-핑크": ((255, 170, 60), (255, 80, 180)),
    "화이트": ((245, 245, 245), (245, 245, 245)),
}


def lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def color_at(c1, c2, t: float) -> Tuple[int, int, int, int]:
    t = clamp(t, 0.0, 1.0)
    return (lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t), 255)


def tint_rgba_by_luma(src: Image.Image, c1, c2, opacity: float) -> Image.Image:
    """
    src RGBA -> luma 기반 컬러라이즈 + 원래 alpha 유지.
    opacity는 최종 alpha 스케일로 반영.
    """
    if src.mode != "RGBA":
        src = src.convert("RGBA")

    r, g, b, a = src.split()
    # luma(밝기) 만들기
    gray = ImageOps.grayscale(Image.merge("RGB", (r, g, b)))
    # 컬러라이즈
    colored = ImageOps.colorize(gray, black=(0, 0, 0), white=(255, 255, 255)).convert("RGBA")

    # gradient tint: x축 기준으로 c1->c2
    w, h = src.size
    grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = grad.load()
    for x in range(w):
        t = x / max(1, w - 1)
        rr, gg, bb, _ = color_at(c1, c2, t)
        for y in range(h):
            px[x, y] = (rr, gg, bb, 255)

    # colored의 밝기(luma)를 grad에 곱해 느낌 만들기
    # 간단히: colored의 RGB를 grad로 대체하고 alpha는 src alpha
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out_r, out_g, out_b, out_a = grad.split()
    # alpha = 원래 alpha * opacity
    a2 = a.point(lambda v: int(v * opacity))
    out = Image.merge("RGBA", (out_r, out_g, out_b, a2))
    return out


# -------------------------
# Built-in EQ generators
# -------------------------
def gen_eq_bars(rect_w: int, rect_h: int, t: float, duration: float, intensity: float, bars_count: int, invert: bool,
               c1, c2, opacity: float) -> Image.Image:
    img = Image.new("RGBA", (rect_w, rect_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bars = int(clamp(bars_count, 8, 160))
    gap = max(1, int(rect_w * 0.005))
    bar_w = max(2, (rect_w - (bars - 1) * gap) // bars)

    ph = loop_phase(t, duration)
    for i in range(bars):
        v = (
            0.55 * math.sin(ph * 1 + i * 0.35 + 0.7) +
            0.30 * math.sin(ph * 3 + i * 0.18 + 1.9) +
            0.15 * math.sin(ph * 5 + i * 0.11 + 0.2)
        )
        amp = 0.5 + 0.5 * v
        amp = clamp(amp, 0.06, 0.98)
        amp = clamp(amp * intensity, 0.02, 1.0)

        h = int(rect_h * amp)

        x0 = i * (bar_w + gap)
        x1 = x0 + bar_w

        # gradient color across x
        rr, gg, bb, _ = color_at(c1, c2, i / max(1, bars - 1))
        alpha = int(255 * opacity)

        if invert:
            y0, y1 = 0, h
        else:
            y0, y1 = rect_h - h, rect_h

        draw.rounded_rectangle([x0, y0, x1, y1], radius=max(2, bar_w // 2), fill=(rr, gg, bb, alpha))
    return img


def gen_eq_wave(rect_w: int, rect_h: int, t: float, duration: float, intensity: float, bars_count: int, invert: bool,
               c1, c2, opacity: float) -> Image.Image:
    img = Image.new("RGBA", (rect_w, rect_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    ph = loop_phase(t, duration)
    mid = rect_h // 2
    amp_scale = rect_h * 0.35 * intensity

    pts = []
    for x in range(rect_w):
        v = (
            0.55 * math.sin(ph * 1 + x * 0.02 + 0.2) +
            0.30 * math.sin(ph * 2 + x * 0.04 + 1.1) +
            0.15 * math.sin(ph * 4 + x * 0.07 + 2.0)
        )
        y = int(mid + amp_scale * v)
        if invert:
            y = rect_h - y
        pts.append((x, y))

    a = int(255 * opacity)
    draw.line(pts, fill=(c1[0], c1[1], c1[2], a), width=6)
    draw.line(pts, fill=(c2[0], c2[1], c2[2], int(a * 0.6)), width=2)
    return img


def gen_eq_dots(rect_w: int, rect_h: int, t: float, duration: float, intensity: float, bars_count: int, invert: bool,
               c1, c2, opacity: float) -> Image.Image:
    img = Image.new("RGBA", (rect_w, rect_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    cols = int(clamp(bars_count, 8, 160))
    gap = rect_w / cols

    ph = loop_phase(t, duration)
    for i in range(cols):
        v = (
            0.60 * math.sin(ph * 1 + i * 0.45 + 0.6) +
            0.25 * math.sin(ph * 3 + i * 0.20 + 2.2) +
            0.15 * math.sin(ph * 5 + i * 0.12 + 1.0)
        )
        amp = 0.5 + 0.5 * v
        amp = clamp(amp, 0.08, 0.98)
        amp = clamp(amp * intensity, 0.02, 1.0)

        y = int(rect_h - rect_h * amp)
        if invert:
            y = rect_h - y

        x = int(i * gap + gap * 0.5)
        r = int(3 + 10 * amp)

        rr, gg, bb, _ = color_at(c1, c2, i / max(1, cols - 1))
        a = int(255 * opacity)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(rr, gg, bb, a))
    return img


BUILTIN_EQ_TYPES = ["막대(Bars)", "파형(Wave)", "점(Dots)"]


def make_builtin_eq(eq_type: str, rect_w: int, rect_h: int, t: float, duration: float,
                    intensity: float, bars_count: int, invert: bool,
                    color_name: str, opacity: float) -> Image.Image:
    c1, c2 = COLOR_PRESETS.get(color_name, COLOR_PRESETS["시안-퍼플"])
    if eq_type.startswith("막대"):
        return gen_eq_bars(rect_w, rect_h, t, duration, intensity, bars_count, invert, c1, c2, opacity)
    if eq_type.startswith("파형"):
        return gen_eq_wave(rect_w, rect_h, t, duration, intensity, bars_count, invert, c1, c2, opacity)
    return gen_eq_dots(rect_w, rect_h, t, duration, intensity, bars_count, invert, c1, c2, opacity)


# -------------------------
# User PNG animation
# -------------------------
def animate_single_png_as_slices(src_rgba: Image.Image, rect_w: int, rect_h: int,
                                 t: float, duration: float,
                                 intensity: float, slices: int, invert: bool,
                                 color_name: str, opacity: float) -> Image.Image:
    base = src_rgba.convert("RGBA").resize((rect_w, rect_h), Image.Resampling.LANCZOS)

    # 컬러 프리셋 적용(원본을 색상화)
    c1, c2 = COLOR_PRESETS.get(color_name, COLOR_PRESETS["시안-퍼플"])
    base = tint_rgba_by_luma(base, c1, c2, opacity=1.0)  # 여기선 alpha는 유지하고, 최종 opacity는 별도 적용

    out = Image.new("RGBA", (rect_w, rect_h), (0, 0, 0, 0))
    slices = int(clamp(slices, 8, 200))
    slice_w = max(1, rect_w // slices)

    ph = loop_phase(t, duration)

    for i in range(slices):
        x0 = i * slice_w
        x1 = rect_w if i == slices - 1 else (x0 + slice_w)

        strip = base.crop((x0, 0, x1, rect_h))

        # 완전 루프 보장하는 주기함수 혼합
        v = (
            0.55 * math.sin(ph * 1 + i * 0.35 + 0.7) +
            0.30 * math.sin(ph * 3 + i * 0.18 + 1.9) +
            0.15 * math.sin(ph * 5 + i * 0.11 + 0.2)
        )
        amp = 0.55 + 0.45 * v
        amp = clamp(amp * intensity, 0.02, 1.0)

        new_h = max(1, int(rect_h * amp))
        strip2 = strip.resize((x1 - x0, new_h), Image.Resampling.BILINEAR)

        if invert:
            y = 0
        else:
            y = rect_h - new_h

        # alpha opacity 반영
        if opacity < 0.999:
            r, g, b, a = strip2.split()
            a2 = a.point(lambda vv: int(vv * opacity))
            strip2 = Image.merge("RGBA", (r, g, b, a2))

        out.paste(strip2, (x0, y), strip2)

    return out


# -------------------------
# Resizable EQ item (handles)
# -------------------------
class ResizableEQItem(QGraphicsObject):
    """
    - 내부에 Pixmap을 들고 있고
    - 모서리/변 핸들로 드래그 리사이즈
    - 전체 아이템은 드래그로 이동
    """
    def __init__(self):
        super().__init__()
        self._pixmap = QPixmap()
        self._w = 600
        self._h = 150
        self.setZValue(10)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)

        self._handle_size = 10
        self._hover_handle = None
        self._drag_handle = None
        self._press_pos = QPointF()
        self._press_rect = QRectF()

    def boundingRect(self) -> QRectF:
        # 핸들까지 포함해서 조금 여유
        pad = self._handle_size
        return QRectF(-pad, -pad, self._w + pad * 2, self._h + pad * 2)

    def rect(self) -> QRectF:
        return QRectF(0, 0, self._w, self._h)

    def set_size(self, w: int, h: int):
        w = int(clamp(w, 40, 5000))
        h = int(clamp(h, 20, 3000))
        if w == self._w and h == self._h:
            return
        self.prepareGeometryChange()
        self._w = w
        self._h = h
        self.update()

    def size(self) -> Tuple[int, int]:
        return self._w, self._h

    def set_pixmap(self, pm: QPixmap):
        self._pixmap = pm
        self.update()

    def _handles(self) -> dict:
        s = self._handle_size
        r = self.rect()
        x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        # 8 handles: corners + edges
        return {
            "tl": QRectF(x0 - s/2, y0 - s/2, s, s),
            "tr": QRectF(x1 - s/2, y0 - s/2, s, s),
            "bl": QRectF(x0 - s/2, y1 - s/2, s, s),
            "br": QRectF(x1 - s/2, y1 - s/2, s, s),
            "tm": QRectF(cx - s/2, y0 - s/2, s, s),
            "bm": QRectF(cx - s/2, y1 - s/2, s, s),
            "ml": QRectF(x0 - s/2, cy - s/2, s, s),
            "mr": QRectF(x1 - s/2, cy - s/2, s, s),
        }

    def _hit_handle(self, p: QPointF) -> Optional[str]:
        for k, rc in self._handles().items():
            if rc.contains(p):
                return k
        return None

    def hoverMoveEvent(self, e):
        h = self._hit_handle(e.pos())
        self._hover_handle = h

        if h in ("tl", "br"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif h in ("tr", "bl"):
            self.setCursor(Qt.SizeBDiagCursor)
        elif h in ("tm", "bm"):
            self.setCursor(Qt.SizeVerCursor)
        elif h in ("ml", "mr"):
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)

        super().hoverMoveEvent(e)

    def mousePressEvent(self, e):
        self._drag_handle = self._hit_handle(e.pos())
        self._press_pos = e.pos()
        self._press_rect = self.rect()

        if self._drag_handle:
            self.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return

        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag_handle:
            dp = e.pos() - self._press_pos
            w0 = self._press_rect.width()
            h0 = self._press_rect.height()

            new_w = w0
            new_h = h0

            # 각 핸들별 리사이즈 규칙(우측/하단 기준 확장)
            if self._drag_handle in ("tr", "br", "mr"):
                new_w = w0 + dp.x()
            if self._drag_handle in ("tl", "bl", "ml"):
                new_w = w0 - dp.x()
                # 좌측을 잡아당길 땐 아이템 위치도 이동(시각적으로 고정점 유지)
                self.setX(self.x() + dp.x())

            if self._drag_handle in ("bl", "br", "bm"):
                new_h = h0 + dp.y()
            if self._drag_handle in ("tl", "tr", "tm"):
                new_h = h0 - dp.y()
                self.setY(self.y() + dp.y())

            self.set_size(int(new_w), int(new_h))
            e.accept()
            return

        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag_handle = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def paint(self, painter: QPainter, option, widget=None):
        # pixmap draw (stretch to rect)
        r = self.rect()

        if not self._pixmap.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(r, self._pixmap, QRectF(0, 0, self._pixmap.width(), self._pixmap.height()))

        # selection border + handles
        if self.isSelected():
            pen = QPen(QColor(255, 255, 255, 200))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(r)

            painter.setBrush(QColor(255, 255, 255, 220))
            painter.setPen(QPen(QColor(0, 0, 0, 140), 1))
            for _, rc in self._handles().items():
                painter.drawRect(rc)


# -------------------------
# Drag-drop view
# -------------------------
class DropGraphicsView(QGraphicsView):
    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.setAcceptDrops(True)
        self.setRenderHints(self.renderHints() | QPainter.Antialiasing | QPainter.SmoothPixmapTransform)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if not urls:
            return
        path = urls[0].toLocalFile()
        self.main.handle_drop_path(path)
        e.acceptProposedAction()


@dataclass
class OverlayParams:
    intensity: float = 1.0        # 0.0~2.0
    bars_count: int = 48          # 8~160
    invert: bool = False
    color_name: str = "시안-퍼플"
    opacity: float = 1.0          # 0.0~1.0


# -------------------------
# Main window
# -------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)

        self.ffmpeg = which_ffmpeg()

        self.bg_path: Optional[str] = None
        self.bg_is_video: bool = False
        self.bg_preview_img: Optional[Image.Image] = None
        self.bg_w: int = 0
        self.bg_h: int = 0

        # EQ source
        self.eq_source_mode = "내장"  # "내장" / "사용자 PNG"
        self.user_eq_paths: List[str] = []
        self.user_eq_imgs: List[Image.Image] = []
        self.user_eq_is_sequence: bool = False

        self.params = OverlayParams()

        # Scene
        self.scene = QGraphicsScene(self)
        self.view = DropGraphicsView(self)
        self.view.setScene(self.scene)

        self.bg_item = QGraphicsItemPixmap()
        self.eq_item = ResizableEQItem()
        self.eq_item.setOpacity(1.0)

        self.scene.addItem(self.bg_item)
        self.scene.addItem(self.eq_item)

        # UI right panel
        right = QWidget()
        right_l = QVBoxLayout(right)

        hint = QLabel(
            "✅ 미리보기 영역에 배경(PNG/JPG/MP4)을 드래그&드롭하세요.\n"
            "✅ 이퀄라이저는 드래그로 위치 이동, 모서리/변 핸들을 드래그로 크기 변경(포토샵처럼) 가능합니다.\n"
            "✅ MP4 내보내기: 배경은 그대로 유지되고 이퀄라이저만 합성됩니다(오디오 없음)."
        )
        hint.setWordWrap(True)
        right_l.addWidget(hint)

        # Load background
        self.btn_load_bg = QPushButton("배경 불러오기")
        self.btn_load_bg.clicked.connect(self.load_bg_dialog)
        right_l.addWidget(self.btn_load_bg)

        # EQ group
        g_eq = QGroupBox("이퀄라이저")
        f_eq = QFormLayout(g_eq)

        self.combo_eq_source = QComboBox()
        self.combo_eq_source.addItems(["내장", "사용자 PNG"])

        self.combo_eq = QComboBox()
        self.combo_eq.addItems(BUILTIN_EQ_TYPES)

        self.btn_load_eq_png = QPushButton("사용자 이퀄라이저 PNG 불러오기(단일)")
        self.btn_load_eq_seq = QPushButton("사용자 이퀄라이저 PNG 시퀀스 폴더 불러오기")

        # Animation options
        self.slider_intensity = QSlider(Qt.Horizontal)
        self.slider_intensity.setRange(0, 200)     # 0~200%
        self.slider_intensity.setValue(100)
        self.lbl_intensity = QLabel("100%")

        self.spin_bars = QSpinBox()
        self.spin_bars.setRange(8, 160)
        self.spin_bars.setValue(48)

        self.chk_invert = QCheckBox("반전(위로 자라기/아래로 자라기)")
        self.combo_color = QComboBox()
        self.combo_color.addItems(list(COLOR_PRESETS.keys()))

        self.slider_opacity = QSlider(Qt.Horizontal)
        self.slider_opacity.setRange(0, 100)
        self.slider_opacity.setValue(100)
        self.lbl_opacity = QLabel("100%")

        f_eq.addRow("소스", self.combo_eq_source)
        f_eq.addRow("내장 타입", self.combo_eq)
        f_eq.addRow("", self.btn_load_eq_png)
        f_eq.addRow("", self.btn_load_eq_seq)

        f_eq.addRow("애니메이션 강도", self._row_widget(self.slider_intensity, self.lbl_intensity))
        f_eq.addRow("막대/슬라이스 개수", self.spin_bars)
        f_eq.addRow("", self.chk_invert)
        f_eq.addRow("색상", self.combo_color)
        f_eq.addRow("투명도", self._row_widget(self.slider_opacity, self.lbl_opacity))

        right_l.addWidget(g_eq)

        # Export group
        g_out = QGroupBox("내보내기")
        f_out = QFormLayout(g_out)

        self.spin_duration = QSpinBox()
        self.spin_duration.setRange(1, 36000)  # 제한 없음(사실상)
        self.spin_duration.setValue(6)

        self.spin_eq_period = QDoubleSpinBox()
        self.spin_eq_period.setRange(0.2, 60.0)   # 0.2초~60초
        self.spin_eq_period.setSingleStep(0.2)
        self.spin_eq_period.setValue(6.0)         # 기본 6초(적당히 빠름)

        self.chk_snap_duration = QCheckBox("끊김 방지: 재생시간을 EQ 주기 배수로 자동 보정")
        self.chk_snap_duration.setChecked(True)

        self.combo_fps = QComboBox()
        self.combo_fps.addItems(["24", "30"])
        self.combo_fps.setCurrentText("30")

        self.combo_ratio = QComboBox()
        self.combo_ratio.addItems(["원본", "유튜브 16:9", "쇼츠 9:16"])

        self.combo_fit = QComboBox()
        self.combo_fit.addItems(["가운데 크롭", "레터박스"])
        self.combo_fit.setCurrentText("가운데 크롭")

        f_out.addRow("재생시간(초)", self.spin_duration)
        f_out.addRow("EQ 주기(초)", self.spin_eq_period)
        f_out.addRow("", self.chk_snap_duration)
        f_out.addRow("FPS", self.combo_fps)
        f_out.addRow("출력 비율", self.combo_ratio)
        f_out.addRow("맞춤 방식", self.combo_fit)

        right_l.addWidget(g_out)

        # Export
        self.btn_export = QPushButton("MP4 내보내기")
        self.btn_export.clicked.connect(self.export_mp4)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)

        right_l.addWidget(self.btn_export)
        right_l.addWidget(self.lbl_status, 1)

        # Root layout
        root = QWidget()
        root_l = QHBoxLayout(root)
        root_l.addWidget(self.view, 3)
        root_l.addWidget(right, 2)
        self.setCentralWidget(root)

        # Signals
        self.combo_eq_source.currentTextChanged.connect(self.on_eq_source_changed)
        self.combo_eq.currentTextChanged.connect(self.refresh_eq_preview)

        self.btn_load_eq_png.clicked.connect(self.load_user_eq_png)
        self.btn_load_eq_seq.clicked.connect(self.load_user_eq_sequence_folder)

        self.slider_intensity.valueChanged.connect(self.on_intensity_changed)
        self.spin_bars.valueChanged.connect(self.on_bars_changed)
        self.chk_invert.stateChanged.connect(self.on_invert_changed)
        self.combo_color.currentTextChanged.connect(self.on_color_changed)
        self.slider_opacity.valueChanged.connect(self.on_opacity_changed)

        # Menu
        act_quit = QAction("종료", self)
        act_quit.triggered.connect(self.close)
        self.menuBar().addAction(act_quit)

        # initial state
        self.resize(1360, 800)
        self.refresh_eq_preview()
        self._set_default_eq_position()

    # ---- helper UI row
    def _row_widget(self, slider: QSlider, label: QLabel) -> QWidget:
        w = QWidget()
        l = QHBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        l.addWidget(slider)
        l.addWidget(label)
        return w

    # ---- background
    def handle_drop_path(self, path: str):
        if not os.path.isfile(path):
            return
        if is_image(path) or is_video(path):
            self.set_background(path)
        else:
            QMessageBox.information(self, "지원하지 않음", "PNG/JPG/MP4 파일만 드롭할 수 있습니다.")

    def load_bg_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "배경 선택", "",
            "미디어 (*.png *.jpg *.jpeg *.webp *.bmp *.mp4 *.mov *.m4v *.webm)"
        )
        if path:
            self.set_background(path)

    def set_background(self, path: str):
        if is_video(path):
            if not self.ffmpeg:
                QMessageBox.critical(self, "FFmpeg 없음", "ffmpeg.exe를 프로젝트 폴더에 넣어주세요.")
                return
            try:
                prev = extract_first_frame(self.ffmpeg, path)
            except Exception as e:
                QMessageBox.critical(self, "미리보기 실패", str(e))
                return
            self.bg_is_video = True
            self.bg_preview_img = prev
            self.bg_w, self.bg_h = prev.size
        else:
            try:
                img = Image.open(path).convert("RGBA")
            except Exception as e:
                QMessageBox.critical(self, "불러오기 실패", f"이미지 로드 실패:\n{e}")
                return
            self.bg_is_video = False
            self.bg_preview_img = img
            self.bg_w, self.bg_h = img.size

        self.bg_path = path
        self.bg_item.setPixmap(pil_to_qpixmap(self.bg_preview_img))
        self.scene.setSceneRect(QRectF(0, 0, self.bg_w, self.bg_h))
        self.view.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)

        self._set_default_eq_position()
        self.lbl_status.setText(f"배경 로드 완료: {os.path.basename(path)}")

    def _set_default_eq_position(self):
        # bottom-center
        if not self.bg_w or not self.bg_h:
            self.eq_item.setPos(QPointF(80, 80))
            return
        w, h = self.eq_item.size()
        x = (self.bg_w - w) / 2
        y = self.bg_h - h - 40
        self.eq_item.setPos(QPointF(x, y))
        self.eq_item.setSelected(True)

    # ---- EQ source
    def on_eq_source_changed(self, text: str):
        self.eq_source_mode = text
        self.refresh_eq_preview()

    def load_user_eq_png(self):
        path, _ = QFileDialog.getOpenFileName(self, "사용자 이퀄라이저 PNG 선택", "", "PNG (*.png)")
        if not path:
            return
        try:
            img = Image.open(path).convert("RGBA")
        except Exception as e:
            QMessageBox.critical(self, "불러오기 실패", str(e))
            return

        self.user_eq_paths = [path]
        self.user_eq_imgs = [img]
        self.user_eq_is_sequence = False

        self.combo_eq_source.setCurrentText("사용자 PNG")
        self.lbl_status.setText(f"사용자 PNG 로드: {os.path.basename(path)}")
        self.refresh_eq_preview()

    def load_user_eq_sequence_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "사용자 이퀄라이저 PNG 시퀀스 폴더 선택")
        if not folder:
            return
        pngs = [os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(".png")]
        if not pngs:
            QMessageBox.warning(self, "PNG 없음", "선택한 폴더에 PNG가 없습니다.")
            return

        def sort_key(p):
            base = os.path.basename(p)
            import re
            m = re.search(r"(\d+)", base)
            return (int(m.group(1)) if m else 10**9, base.lower())

        pngs.sort(key=sort_key)

        imgs = []
        try:
            for p in pngs:
                imgs.append(Image.open(p).convert("RGBA"))
        except Exception as e:
            QMessageBox.critical(self, "불러오기 실패", str(e))
            return

        self.user_eq_paths = pngs
        self.user_eq_imgs = imgs
        self.user_eq_is_sequence = True

        self.combo_eq_source.setCurrentText("사용자 PNG")
        self.lbl_status.setText(f"사용자 시퀀스 로드: {os.path.basename(folder)} ({len(imgs)}프레임)")
        self.refresh_eq_preview()

    # ---- params
    def on_intensity_changed(self, v: int):
        self.params.intensity = v / 100.0
        self.lbl_intensity.setText(f"{v}%")
        self.refresh_eq_preview()

    def on_bars_changed(self, v: int):
        self.params.bars_count = v
        self.refresh_eq_preview()

    def on_invert_changed(self, _):
        self.params.invert = self.chk_invert.isChecked()
        self.refresh_eq_preview()

    def on_color_changed(self, text: str):
        self.params.color_name = text
        self.refresh_eq_preview()

    def on_opacity_changed(self, v: int):
        self.params.opacity = v / 100.0
        self.lbl_opacity.setText(f"{v}%")
        self.eq_item.setOpacity(self.params.opacity)  # preview opacity
        self.refresh_eq_preview()

    # ---- eq render
    def render_user_rect(self, rect_w: int, rect_h: int, t: float, duration: float) -> Image.Image:
        if not self.user_eq_imgs:
            return Image.new("RGBA", (rect_w, rect_h), (0, 0, 0, 0))

        # 시퀀스면 프레임 순환(루프)
        if self.user_eq_is_sequence and len(self.user_eq_imgs) > 1:
            idx = int((t / duration) * len(self.user_eq_imgs)) % len(self.user_eq_imgs)
            frame = self.user_eq_imgs[idx].copy().resize((rect_w, rect_h), Image.Resampling.LANCZOS)

            # 색상/투명도 적용
            c1, c2 = COLOR_PRESETS.get(self.params.color_name, COLOR_PRESETS["시안-퍼플"])
            frame = tint_rgba_by_luma(frame, c1, c2, opacity=self.params.opacity)
            return frame

        # 단일 PNG: 슬라이스 변형
        return animate_single_png_as_slices(
            self.user_eq_imgs[0], rect_w, rect_h,
            t=t, duration=duration,
            intensity=self.params.intensity,
            slices=self.params.bars_count,
            invert=self.params.invert,
            color_name=self.params.color_name,
            opacity=self.params.opacity
        )

    def refresh_eq_preview(self):
        # EQ item size 기준으로 프리뷰 생성
        rect_w, rect_h = self.eq_item.size()
        rect_w = int(clamp(rect_w, 40, 5000))
        rect_h = int(clamp(rect_h, 20, 3000))

        # preview frame uses eq_period from UI
        t = 0.0
        dur = float(self.spin_eq_period.value())

        if self.eq_source_mode == "사용자 PNG":
            img = self.render_user_rect(rect_w, rect_h, t=t, duration=dur)
        else:
            img = make_builtin_eq(
                self.combo_eq.currentText(),
                rect_w, rect_h,
                t=t, duration=dur,
                intensity=self.params.intensity,
                bars_count=self.params.bars_count,
                invert=self.params.invert,
                color_name=self.params.color_name,
                opacity=self.params.opacity
            )

        self.eq_item.set_pixmap(pil_to_qpixmap(img))

    # ---- Output sizing
    def compute_output_size(self) -> Tuple[int, int, str]:
        if not self.bg_w or not self.bg_h:
            raise RuntimeError("먼저 배경을 불러오세요.")

        mode = self.combo_ratio.currentText()
        fit = self.combo_fit.currentText()
        src_w, src_h = self.bg_w, self.bg_h

        if mode == "원본":
            return src_w, src_h, "scale=iw:ih"

        target_ar = (16, 9) if mode == "유튜브 16:9" else (9, 16)
        tar = target_ar[0] / target_ar[1]
        sar = src_w / src_h

        if fit == "가운데 크롭":
            if sar > tar:
                new_w = int(src_h * tar)
                new_h = src_h
            else:
                new_w = src_w
                new_h = int(src_w / tar)
            x = (src_w - new_w) // 2
            y = (src_h - new_h) // 2
            vf = f"crop={new_w}:{new_h}:{x}:{y}"
            return new_w, new_h, vf

        # 레터박스
        if sar > tar:
            out_w = src_w
            out_h = int(src_w / tar)
        else:
            out_h = src_h
            out_w = int(src_h * tar)

        pad_x = (out_w - src_w) // 2
        pad_y = (out_h - src_h) // 2
        vf = f"scale=iw:ih,pad={out_w}:{out_h}:{pad_x}:{pad_y}:color=black"
        return out_w, out_h, vf

    # ---- Export
    def export_mp4(self):
        if not self.ffmpeg:
            QMessageBox.critical(self, "FFmpeg 없음", "ffmpeg.exe를 프로젝트 폴더에 넣어주세요.")
            return
        if not self.bg_path:
            QMessageBox.warning(self, "배경 없음", "먼저 배경을 불러오세요.")
            return

        out_path, _ = QFileDialog.getSaveFileName(self, "MP4 저장", "loop.mp4", "MP4 (*.mp4)")
        if not out_path:
            return

        duration = int(self.spin_duration.value())
        fps = int(self.combo_fps.currentText())
        eq_period = float(self.spin_eq_period.value())

        # 끊김 방지: duration을 eq_period의 정수배로 자동 보정
        if self.chk_snap_duration.isChecked():
            mul = max(1, int(round(duration / eq_period)))
            duration = int(round(mul * eq_period))
            total_frames = duration * fps
        else:
            total_frames = duration * fps

        try:
            out_w, out_h, bg_vf = self.compute_output_size()
        except Exception as e:
            QMessageBox.critical(self, "오류", str(e))
            return

        # overlay position on output canvas:
        # NOTE: 현재 프리뷰는 bg 원본 크기 좌표 기반이므로,
        # crop/letterbox가 걸리면 위치가 달라질 수 있음.
        # v1에선 단순화해서 "같은 좌표"로 처리.
        # (원본/크롭/패딩 대응은 다음 단계에서 정교화 가능)
        pos = self.eq_item.pos()
        x = int(round(pos.x()))
        y = int(round(pos.y()))

        rect_w, rect_h = self.eq_item.size()

        tmpdir = tempfile.mkdtemp(prefix="eq_loop_frames_")
        try:
            # 1) EQ 프레임을 "전체 캔버스(out_w x out_h) 투명 PNG"로 생성
            for i in range(total_frames):
                t = i / fps
                t_eq = t % eq_period
                canvas = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))

                if self.eq_source_mode == "사용자 PNG":
                    rect_img = self.render_user_rect(rect_w, rect_h, t=t_eq, duration=eq_period)
                else:
                    rect_img = make_builtin_eq(
                        self.combo_eq.currentText(),
                        rect_w, rect_h,
                        t=t_eq, duration=eq_period,
                        intensity=self.params.intensity,
                        bars_count=self.params.bars_count,
                        invert=self.params.invert,
                        color_name=self.params.color_name,
                        opacity=self.params.opacity
                    )

                canvas.paste(rect_img, (x, y), rect_img)

                fn = os.path.join(tmpdir, f"eq_{i:05d}.png")
                canvas.save(fn, "PNG")

            self.lbl_status.setText("렌더링 중...")
            QApplication.processEvents()

            # 2) ffmpeg 합성
            if is_video(self.bg_path):
                cmd = [
                    self.ffmpeg, "-y",
                    "-stream_loop", "-1",
                    "-t", str(duration),
                    "-i", self.bg_path,
                    "-framerate", str(fps),
                    "-i", os.path.join(tmpdir, "eq_%05d.png"),
                    "-filter_complex",
                    f"[0:v]{bg_vf},format=rgba[bg];"
                    f"[1:v]format=rgba[eq];"
                    f"[bg][eq]overlay=0:0:format=auto,format=yuv420p[v]",
                    "-map", "[v]",
                    "-an",
                    "-c:v", "libx264",
                    "-movflags", "+faststart",
                    out_path
                ]
            else:
                cmd = [
                    self.ffmpeg, "-y",
                    "-loop", "1",
                    "-t", str(duration),
                    "-i", self.bg_path,
                    "-framerate", str(fps),
                    "-i", os.path.join(tmpdir, "eq_%05d.png"),
                    "-filter_complex",
                    f"[0:v]{bg_vf},format=rgba[bg];"
                    f"[1:v]format=rgba[eq];"
                    f"[bg][eq]overlay=0:0:format=auto,format=yuv420p[v]",
                    "-map", "[v]",
                    "-an",
                    "-c:v", "libx264",
                    "-movflags", "+faststart",
                    out_path
                ]

            code, out = safe_run(cmd)

            # 1) ffmpeg 종료코드 체크
            if code != 0:
                raise RuntimeError("ffmpeg 실행 실패:\n" + out)

            # 2) 실제 파일 생성/용량 검증 (핵심)
            if (not os.path.isfile(out_path)) or (os.path.getsize(out_path) < 50_000):
                # 50KB 미만이면 사실상 저장 실패로 간주 (필요시 숫자 조정 가능)
                raise RuntimeError(
                    "내보내기가 완료된 것처럼 보였지만, 출력 파일이 생성되지 않았거나 너무 작습니다.\n\n"
                    f"- 출력 경로: {out_path}\n"
                    f"- 존재 여부: {os.path.isfile(out_path)}\n"
                    f"- 파일 크기: {os.path.getsize(out_path) if os.path.isfile(out_path) else 'N/A'} bytes\n\n"
                    "아래는 ffmpeg 로그입니다:\n" + out
                )

            self.lbl_status.setText("완료 ✅")
            QMessageBox.information(self, "완료", f"저장 완료:\n{out_path}\n\n재생시간: {duration}초 / 오디오 없음")
        except Exception as e:
            QMessageBox.critical(self, "실패", str(e))
            self.lbl_status.setText("실패 ❌")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


# -------------------------
# A tiny helper for background item (pixmap only)
# -------------------------
class QGraphicsItemPixmap(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self._pixmap = QPixmap()

    def setPixmap(self, pm: QPixmap):
        self.prepareGeometryChange()
        self._pixmap = pm
        self.update()

    def boundingRect(self) -> QRectF:
        if self._pixmap.isNull():
            return QRectF(0, 0, 1, 1)
        return QRectF(0, 0, self._pixmap.width(), self._pixmap.height())

    def paint(self, painter: QPainter, option, widget=None):
        if not self._pixmap.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(0, 0, self._pixmap)


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

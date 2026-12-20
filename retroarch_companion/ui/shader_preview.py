"""Real OpenGL GPU shader preview widget for RetroArch .glslp presets."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from .glsl_renderer import get_glsl_renderer
from .icons import fa_icon


def _build_console_scene() -> QImage:
    """Draw a crisp 256x160 16-bit style retro pixel-art test scene (native console res)."""
    w, h = 256, 160
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    # Sky bands
    sky_colors = [
        QColor(22, 34, 88),
        QColor(34, 62, 138),
        QColor(52, 102, 186),
        QColor(86, 148, 218),
        QColor(138, 192, 236),
    ]
    band_h = 22
    for i, col in enumerate(sky_colors):
        p.fillRect(0, i * band_h, w, band_h + 2, col)

    # Pixel sun
    p.fillRect(196, 18, 28, 28, QColor(255, 224, 90))
    p.fillRect(202, 24, 16, 16, QColor(255, 248, 180))

    # Distant mountains
    p.fillRect(16, 80, 52, 38, QColor(58, 76, 126))
    p.fillRect(28, 66, 28, 14, QColor(78, 98, 152))
    p.fillRect(92, 74, 64, 44, QColor(48, 66, 114))
    p.fillRect(108, 58, 32, 16, QColor(72, 92, 146))

    # Clouds
    for cx, cy in ((32, 24), (118, 30)):
        p.fillRect(cx, cy, 36, 10, QColor(242, 246, 255))
        p.fillRect(cx + 6, cy - 6, 24, 6, QColor(255, 255, 255))

    # Grass & brick ground
    p.fillRect(0, 116, w, 10, QColor(64, 192, 74))
    p.fillRect(0, 126, w, 34, QColor(156, 82, 46))
    for by in range(126, h, 12):
        offset = 9 if ((by - 126) // 12) % 2 else 0
        for bx in range(-offset, w, 18):
            p.fillRect(bx, by, 17, 11, QColor(178, 96, 54))
            p.fillRect(bx, by, 17, 2, QColor(212, 128, 76))

    # Green retro pipe
    p.fillRect(182, 84, 32, 32, QColor(36, 154, 56))
    p.fillRect(178, 74, 40, 10, QColor(56, 196, 76))
    p.fillRect(186, 76, 6, 40, QColor(124, 234, 124))

    # Pixel hero sprite
    hx, hy = 72, 86
    p.fillRect(hx + 4, hy, 16, 6, QColor(224, 48, 48))
    p.fillRect(hx + 4, hy + 6, 14, 8, QColor(252, 208, 162))
    p.fillRect(hx + 12, hy + 8, 3, 3, QColor(24, 24, 24))
    p.fillRect(hx + 2, hy + 14, 20, 10, QColor(44, 108, 228))
    p.fillRect(hx + 4, hy + 24, 6, 6, QColor(102, 56, 24))
    p.fillRect(hx + 14, hy + 24, 6, 6, QColor(102, 56, 24))

    # Question block
    p.fillRect(122, 58, 18, 18, QColor(232, 168, 40))
    p.fillRect(125, 61, 12, 12, QColor(252, 212, 76))
    p.fillRect(128, 64, 6, 6, QColor(168, 96, 24))

    # Top-left HUD + fine 1px checkerboard & RGB color bars (reveals CRT/dithering/sharp differences!)
    p.fillRect(6, 6, 84, 14, QColor(16, 16, 24, 220))
    for i, col in enumerate(
        (
            QColor(240, 64, 64),
            QColor(64, 224, 80),
            QColor(64, 128, 248),
            QColor(248, 224, 64),
            QColor(248, 248, 248),
        )
    ):
        p.fillRect(10 + i * 12, 9, 10, 8, col)
    # 1px dithering test patch
    for dy in range(8):
        for dx in range(14):
            c = QColor(240, 240, 240) if (dx + dy) % 2 == 0 else QColor(40, 40, 48)
            p.setPen(c)
            p.drawPoint(72 + dx, 9 + dy)

    p.end()
    return img


def _build_handheld_scene() -> QImage:
    """Draw a crisp 160x144 DMG/Game Boy LCD pixel-art test scene."""
    w, h = 160, 144
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    c0 = QColor(155, 188, 15)
    c1 = QColor(139, 172, 15)
    c2 = QColor(48, 98, 48)
    c3 = QColor(15, 56, 15)

    p.fillRect(0, 0, w, h, c0)
    p.fillRect(0, 0, w, 18, c1)
    p.fillRect(6, 5, 28, 8, c3)
    p.fillRect(40, 5, 20, 8, c2)
    p.fillRect(114, 5, 38, 8, c3)

    # Pixel castle silhouette
    p.fillRect(96, 50, 48, 56, c2)
    for tx in (96, 110, 124, 138):
        p.fillRect(tx, 40, 6, 10, c2)
    p.fillRect(114, 74, 12, 32, c3)
    p.fillRect(102, 60, 8, 8, c0)
    p.fillRect(130, 60, 8, 8, c0)

    # Ground + checker tiles
    p.fillRect(0, 106, w, 38, c2)
    for gy in range(106, h, 8):
        for gx in range(0, w, 8):
            if ((gx + gy) // 8) % 2 == 0:
                p.fillRect(gx, gy, 8, 8, c3)

    # Pixel character
    p.fillRect(32, 82, 14, 14, c3)
    p.fillRect(34, 84, 10, 7, c0)
    p.fillRect(36, 86, 2, 2, c3)
    p.fillRect(41, 86, 2, 2, c3)
    p.fillRect(34, 96, 10, 10, c2)

    # Floating platforms
    p.fillRect(56, 82, 28, 6, c3)
    p.fillRect(62, 62, 20, 6, c2)

    p.end()
    return img


def _render_error_message(error_code: str) -> str:
    messages = {
        "unsupported_slangp": tr(
            "GPU-предпросмотр доступен только для .glslp\n(формат .slangp требует Vulkan / Slang)"
        ),
        "unsupported_cgp": tr(
            "GPU-предпросмотр доступен только для .glslp\n(формат .cgp для PS Vita не поддерживается на ПК)"
        ),
        "missing_shader_file": tr(
            "Невозможно отрендерить пресет:\nотсутствует файл шейдера (.glsl)"
        ),
        "compile_error": tr(
            "Не удалось скомпилировать этот GLSL-шейдер\nв встроенном окне OpenGL"
        ),
        "too_many_passes": tr(
            "Слишком много проходов для встроенного превью (>12)"
        ),
        "no_opengl_context": tr(
            "OpenGL-контекст недоступен на этом устройстве"
        ),
        "no_offscreen_surface": tr(
            "OpenGL-контекст недоступен на этом устройстве"
        ),
    }
    return messages.get(
        error_code,
        tr("Предпросмотр недоступен для этого пресета ({code})", code=error_code),
    )


def _load_custom_screenshot(path: Path | None) -> QImage | None:
    if path is None or not path.is_file():
        return None
    img = QImage(str(path))
    if img.isNull():
        return None
    # Cap huge screenshots to native-ish retro resolution so shaders (scanlines/CRT) look authentic
    if img.width() > 640 or img.height() > 480:
        img = img.scaled(
            640,
            480,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
    return img.convertToFormat(QImage.Format.Format_ARGB32)


def render_real_shader_preview(
    preset_path: Path | None,
    scene: str,
    params: dict[str, str],
    *,
    retroarch_dir: Path | None = None,
    custom_image_path: Path | None = None,
    show_original: bool = False,
    split_compare: bool = False,
    width: int = 512,
    height: int = 320,
) -> tuple[QImage | None, str]:
    """Render a real GPU preview of a .glslp preset, or return (None, reason_code)."""
    base = _load_custom_screenshot(custom_image_path)
    if base is None:
        base = _build_handheld_scene() if scene == "handheld" else _build_console_scene()
    # Preserve base aspect ratio for output target
    if base.width() > 0 and base.height() > 0:
        aspect = base.width() / base.height()
        if width / max(1, height) > aspect:
            out_h = height
            out_w = max(64, int(round(out_h * aspect)))
        else:
            out_w = width
            out_h = max(64, int(round(out_w / aspect)))
    else:
        out_w, out_h = width, height

    orig = base.scaled(
        out_w,
        out_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    if show_original:
        return orig, ""
    if preset_path is None:
        return None, "no_preset"

    rendered, err = get_glsl_renderer().render_preset(
        preset_path,
        base,
        retroarch_dir=retroarch_dir,
        param_overrides=params,
        out_width=out_w,
        out_height=out_h,
    )
    if rendered is None:
        return None, err

    if split_compare:
        mid = rendered.width() // 2
        orig_match = base.scaled(
            rendered.width(),
            rendered.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        p = QPainter(rendered)
        p.drawImage(0, 0, orig_match, 0, 0, mid, rendered.height())
        p.setPen(QPen(QColor(255, 255, 255, 210), 2))
        p.drawLine(mid, 0, mid, rendered.height())
        p.end()

    return rendered, ""


class _ClickablePreviewLabel(QLabel):
    """QLabel that emits clicked() on left mouse press."""

    clicked = pyqtSignal()

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class ShaderPreviewDialog(QDialog):
    """Large resizable real GPU shader preview window with Before/After split view."""

    def __init__(
        self,
        preset_path: Path,
        scene: str,
        params: dict[str, str],
        *,
        retroarch_dir: Path | None = None,
        custom_image_path: Path | None = None,
        show_original: bool = False,
        title_suffix: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._preset_path = preset_path
        self._retroarch_dir = retroarch_dir
        self._custom_image_path = custom_image_path
        self._scene = scene
        self._params = dict(params)
        self._last_image: QImage | None = None

        title = tr("Предпросмотр шейдера")
        if title_suffix:
            title = f"{title} — {title_suffix}"
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1100, 720)
        self.setWindowState(Qt.WindowState.WindowMaximized)

        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.btn_scene = QPushButton()
        self.btn_scene.setIcon(fa_icon("gamepad", "primary"))
        self.btn_scene.clicked.connect(self._toggle_scene)
        top.addWidget(self.btn_scene)

        self.chk_split = QCheckBox(tr("Сравнение До | После"))
        self.chk_split.setChecked(not show_original)
        self.chk_split.toggled.connect(self._render)
        top.addWidget(self.chk_split)

        self.chk_original = QCheckBox(tr("Только оригинал (240p)"))
        self.chk_original.setChecked(show_original)
        self.chk_original.toggled.connect(self._render)
        top.addWidget(self.chk_original)
        top.addStretch(1)
        layout.addLayout(top)

        self.canvas_lbl = QLabel()
        self.canvas_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas_lbl.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.canvas_lbl.setStyleSheet(
            "QLabel { background-color: #0e1015; border: 1px solid #353945; border-radius: 6px; }"
        )
        layout.addWidget(self.canvas_lbl, 1)

        note = QLabel(
            tr("Реальный GPU-рендер GLSL-шейдера (слева — оригинал при включённом сравнении)")
        )
        note.setStyleSheet("color: #9aa0a6;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._update_scene_btn()
        self._render()

    def _update_scene_btn(self) -> None:
        self.btn_scene.setText(
            tr("Сцена: Портативка") if self._scene == "handheld" else tr("Сцена: 2D Консоль")
        )

    def _toggle_scene(self) -> None:
        self._custom_image_path = None
        self._scene = "handheld" if self._scene == "console" else "console"
        self._update_scene_btn()
        self._render()

    def _render(self) -> None:
        only_orig = self.chk_original.isChecked()
        self.chk_split.setEnabled(not only_orig)
        img, err = render_real_shader_preview(
            self._preset_path,
            self._scene,
            self._params,
            retroarch_dir=self._retroarch_dir,
            custom_image_path=self._custom_image_path,
            show_original=only_orig,
            split_compare=(self.chk_split.isChecked() and not only_orig),
            width=1280,
            height=800,
        )
        self._last_image = img
        if img is None:
            self.canvas_lbl.clear()
            self.canvas_lbl.setText(_render_error_message(err))
        else:
            self._apply_scaled_pixmap()

    def _apply_scaled_pixmap(self) -> None:
        if self._last_image is None:
            return
        pix = QPixmap.fromImage(self._last_image)
        avail_w = max(320, self.canvas_lbl.width() - 12)
        avail_h = max(200, self.canvas_lbl.height() - 12)
        self.canvas_lbl.setPixmap(
            pix.scaled(
                avail_w,
                avail_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_scaled_pixmap()


class ShaderPreviewWidget(QWidget):
    """Real GPU preview widget inside the Shader Inspector (click to enlarge)."""

    custom_image_changed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = "console"
        self._preset_path: Path | None = None
        self._retroarch_dir: Path | None = None
        self._custom_image_path: Path | None = None
        self._params: dict[str, str] = {}
        self._preset_name = ""
        self._has_preset = False
        self._last_image: QImage | None = None
        self._last_error: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        ctrl_header = QHBoxLayout()
        self.lbl_header = QLabel()
        ctrl_header.addWidget(self.lbl_header)
        ctrl_header.addStretch(1)
        layout.addLayout(ctrl_header)

        ctrl = QHBoxLayout()
        self.btn_pick_shot = QPushButton()
        self.btn_pick_shot.setIcon(fa_icon("image", "primary"))
        self.btn_pick_shot.clicked.connect(self._on_pick_screenshot)
        ctrl.addWidget(self.btn_pick_shot)

        self.btn_scene = QPushButton()
        self.btn_scene.setIcon(fa_icon("gamepad", "primary"))
        self.btn_scene.clicked.connect(self._toggle_scene)
        ctrl.addWidget(self.btn_scene)

        self.chk_original = QCheckBox()
        self.chk_original.toggled.connect(self._render)
        ctrl.addWidget(self.chk_original)

        ctrl.addStretch(1)

        self.btn_expand = QPushButton()
        self.btn_expand.setIcon(fa_icon("expand", "primary"))
        self.btn_expand.clicked.connect(self.open_large_preview)
        ctrl.addWidget(self.btn_expand)
        layout.addLayout(ctrl)

        self.preview_lbl = _ClickablePreviewLabel()
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_lbl.setWordWrap(True)
        self.preview_lbl.setMinimumSize(320, 260)
        self.preview_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        self.preview_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_lbl.setStyleSheet(
            "QLabel { background-color: #111318; border: 1px solid #353945; border-radius: 4px; color: #9aa0a6; }"
        )
        self.preview_lbl.clicked.connect(self.open_large_preview)
        layout.addWidget(self.preview_lbl, 1)

        self.note_lbl = QLabel()
        self.note_lbl.setStyleSheet("color: #9aa0a6; font-size: 11px;")
        layout.addWidget(self.note_lbl)

        self.retranslate_ui()
        self.clear_preview()

    def set_expanded_mode(self, expanded: bool) -> None:
        """Let the preview expand to fill the inspector in Simple mode, or stay compact in Pro mode."""
        if expanded:
            self.preview_lbl.setMinimumSize(320, 280)
            self.preview_lbl.setMaximumSize(16777215, 16777215)
        else:
            self.preview_lbl.setMinimumSize(320, 220)
            self.preview_lbl.setMaximumSize(16777215, 320)
        self._apply_scaled_pixmap()

    def retranslate_ui(self) -> None:
        self.lbl_header.setText(tr("Предпросмотр шейдера (GPU):"))
        self.btn_pick_shot.setText(tr("Скриншот..."))
        self.btn_pick_shot.setToolTip(
            tr("Выбрать существующий скриншот с диска для предпросмотра шейдера")
        )
        self.chk_original.setText(tr("До (оригинал)"))
        self.btn_expand.setToolTip(tr("Открыть предпросмотр в большом окне"))
        self.preview_lbl.setToolTip(tr("Нажмите, чтобы открыть предпросмотр в большом окне"))
        self._update_scene_button_text()
        self._update_note_text()

    def set_custom_image_path(self, path_str: str, *, rerender: bool = True) -> None:
        cleaned = (path_str or "").strip()
        p = Path(cleaned) if cleaned else None
        self._custom_image_path = p if (p is not None and p.is_file()) else None
        self._update_scene_button_text()
        if rerender and self._has_preset:
            self._render()

    def _on_pick_screenshot(self) -> None:
        start_dir = ""
        if self._custom_image_path is not None and self._custom_image_path.parent.is_dir():
            start_dir = str(self._custom_image_path.parent)
        elif self._retroarch_dir is not None:
            for cand in (
                self._retroarch_dir / "thumbnails",
                self._retroarch_dir / "screenshots",
                self._retroarch_dir,
            ):
                if cand.is_dir():
                    start_dir = str(cand)
                    break
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите скриншот для предпросмотра шейдера"),
            start_dir,
            tr("Изображения (*.png *.jpg *.jpeg *.bmp)"),
        )
        if not chosen:
            return
        self._custom_image_path = Path(chosen)
        self._update_scene_button_text()
        self.custom_image_changed.emit(chosen)
        if self._has_preset:
            self._render()

    def _update_scene_button_text(self) -> None:
        if self._custom_image_path is not None and self._custom_image_path.is_file():
            self.btn_scene.setText(tr("Сцена: Сброс"))
            self.btn_scene.setToolTip(
                tr(
                    "Используется скриншот: {name}\nНажмите, чтобы вернуться к встроенной сцене",
                    name=self._custom_image_path.name,
                )
            )
        elif self._scene == "handheld":
            self.btn_scene.setText(tr("Сцена: Портативка"))
            self.btn_scene.setToolTip("")
        else:
            self.btn_scene.setText(tr("Сцена: 2D Консоль"))
            self.btn_scene.setToolTip("")

    def _update_note_text(self) -> None:
        if not self._has_preset:
            self.note_lbl.setText("")
        elif self.chk_original.isChecked():
            self.note_lbl.setText(tr("Показан исходный кадр 240p без шейдера"))
        elif self._last_image is not None:
            if self._custom_image_path is not None and self._custom_image_path.is_file():
                self.note_lbl.setText(
                    tr(
                        "GPU-рендер ({name}) — нажмите на картинку для полного экрана",
                        name=self._custom_image_path.name,
                    )
                )
            else:
                self.note_lbl.setText(
                    tr("Реальный GPU-рендер (OpenGL) — нажмите на картинку для увеличения")
                )
        else:
            self.note_lbl.setText("")

    def _toggle_scene(self) -> None:
        if self._custom_image_path is not None:
            self._custom_image_path = None
            self.custom_image_changed.emit("")
        else:
            self._scene = "handheld" if self._scene == "console" else "console"
        self._update_scene_button_text()
        if self._has_preset:
            self._render()

    def clear_preview(self) -> None:
        self._has_preset = False
        self._preset_path = None
        self._last_image = None
        self._last_error = ""
        self._preset_name = ""
        self.btn_expand.setEnabled(False)
        self.preview_lbl.clear()
        self.preview_lbl.setText(tr("Нет пресета для предпросмотра"))
        self._update_note_text()

    def update_preview(
        self,
        preset_path: Path | None,
        category: str,
        params: dict[str, str],
        *,
        retroarch_dir: Path | None = None,
        auto_scene: bool = False,
        preset_name: str = "",
    ) -> None:
        self._has_preset = preset_path is not None
        self._preset_path = preset_path
        self._retroarch_dir = retroarch_dir
        self._params = dict(params)
        if preset_name:
            self._preset_name = preset_name
        elif preset_path is not None:
            self._preset_name = preset_path.name
        if auto_scene:
            self._scene = "handheld" if (category or "").lower() == "handheld" else "console"
            self._update_scene_button_text()
        self._render()

    def _render(self) -> None:
        if not self._has_preset or self._preset_path is None:
            return
        img, err = render_real_shader_preview(
            self._preset_path,
            self._scene,
            self._params,
            retroarch_dir=self._retroarch_dir,
            custom_image_path=self._custom_image_path,
            show_original=self.chk_original.isChecked(),
            width=960,
            height=600,
        )
        self._last_image = img
        self._last_error = err
        if img is None:
            self.btn_expand.setEnabled(False)
            self.preview_lbl.clear()
            self.preview_lbl.setText(_render_error_message(err))
        else:
            self.btn_expand.setEnabled(True)
            self._apply_scaled_pixmap()
        self._update_note_text()

    def _apply_scaled_pixmap(self) -> None:
        if self._last_image is None:
            return
        pix = QPixmap.fromImage(self._last_image)
        avail_w = max(120, self.preview_lbl.width() - 8)
        avail_h = max(120, self.preview_lbl.height() - 8)
        self.preview_lbl.setPixmap(
            pix.scaled(
                avail_w,
                avail_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_scaled_pixmap()

    def open_large_preview(self) -> None:
        if not self._has_preset or self._preset_path is None or self._last_image is None:
            return
        dlg = ShaderPreviewDialog(
            self._preset_path,
            self._scene,
            self._params,
            retroarch_dir=self._retroarch_dir,
            custom_image_path=self._custom_image_path,
            show_original=self.chk_original.isChecked(),
            title_suffix=self._preset_name,
            parent=self,
        )
        dlg.exec()

"""Tests for shader preset path rewriting and global/per-core shader settings."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.shader_manager import (
    CoreShaderRow,
    analyze_shader_static_metrics,
    apply_core_shader_preset,
    apply_global_shader_preset,
    classify_shader_preset,
    estimate_shader_hardware_load,
    inspect_core_shaders,
    inspect_global_shader,
    inspect_shader_preset,
    is_lightweight_platform,
    recommend_shader_for_core,
    rewrite_preset_relative_paths,
    save_shader_preset_parameters,
    set_core_shader_override,
)
from retroarch_companion.ui.shader_panel import ShaderPanel
from retroarch_companion.ui.shader_preview import render_real_shader_preview

_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        return _QAPP
    _QAPP = app  # type: ignore[assignment]
    return _QAPP


def test_rewrite_preset_relative_paths_for_global_and_core(tmp_path: Path) -> None:
    ps1_dir = tmp_path / "config" / "PCSX-ReARMed"
    gb_dir = tmp_path / "config" / "Gambatte"
    zfast_dir = tmp_path / "shaders" / "zfast"
    ps1_dir.mkdir(parents=True)
    gb_dir.mkdir(parents=True)
    zfast_dir.mkdir(parents=True)

    ps1_preset = (
        'shaders = "1"\n'
        'shader0 = "../../shaders/crt/shaders/fakelottes.glsl"\n'
        'textures = "iqLUT;scanLUT"\n'
        'iqLUT = "../../shaders/zfast/zfast_resources/zfast_iqlut.png"\n'
        'scanLUT = "../../shaders/zfast/zfast_resources/zfast_scanlut.png"\n'
        'warpX = "0.031000"\n'
    )
    rewritten_global = rewrite_preset_relative_paths(
        ps1_preset, ps1_dir, tmp_path / "config"
    )
    assert 'shader0 = "../shaders/crt/shaders/fakelottes.glsl"' in rewritten_global
    assert 'iqLUT = "../shaders/zfast/zfast_resources/zfast_iqlut.png"' in rewritten_global
    assert 'scanLUT = "../shaders/zfast/zfast_resources/zfast_scanlut.png"' in rewritten_global
    assert 'warpX = "0.031000"' in rewritten_global

    lcd_preset = 'shaders = "1"\nshader0 = "zfast_lcd_720p.glsl"\n'
    rewritten_gb = rewrite_preset_relative_paths(lcd_preset, zfast_dir, gb_dir)
    assert 'shader0 = "../../shaders/zfast/zfast_lcd_720p.glsl"' in rewritten_gb


def test_global_and_core_shader_overrides_preserve_existing_config(tmp_path: Path) -> None:
    cfg_root = tmp_path / "config"
    pcsx_dir = cfg_root / "PCSX-ReARMed"
    n64_dir = cfg_root / "GLupeN64 Xtreme"
    pcsx_dir.mkdir(parents=True)
    n64_dir.mkdir(parents=True)

    (tmp_path / "retroarch.cfg").write_text(
        'video_driver = "gl"\nvideo_shader_enable = "false"\nauto_shaders_enable = "true"\n',
        encoding="utf-8",
    )
    ps1_preset = pcsx_dir / "PCSX-ReARMed.glslp"
    ps1_preset.write_text(
        'shaders = "1"\nshader0 = "../../shaders/crt/shaders/fakelottes.glsl"\n',
        encoding="utf-8",
    )
    n64_cfg = n64_dir / "GLupeN64 Xtreme.cfg"
    n64_cfg.write_text('input_overlay = ":/overlay/Bezels/N64.cfg"\n', encoding="utf-8")

    global_preset = apply_global_shader_preset(tmp_path, ps1_preset, enable_global=True)
    assert global_preset.is_file()
    state = inspect_global_shader(tmp_path)
    assert state.shader_enable is True
    assert state.global_preset_exists is True
    assert state.global_shader0 == "../shaders/crt/shaders/fakelottes.glsl"

    set_core_shader_override(tmp_path, "GLupeN64 Xtreme", False)
    n64_text = n64_cfg.read_text(encoding="utf-8")
    assert 'input_overlay = ":/overlay/Bezels/N64.cfg"' in n64_text
    assert 'video_shader_enable = "false"' in n64_text

    # Unset core override leaves input_overlay intact
    set_core_shader_override(tmp_path, "GLupeN64 Xtreme", None)
    assert 'input_overlay = ":/overlay/Bezels/N64.cfg"' in n64_cfg.read_text(encoding="utf-8")
    assert "video_shader_enable" not in n64_cfg.read_text(encoding="utf-8")

    # Apply core preset
    zfast_preset = tmp_path / "shaders" / "zfast" / "zfast_lcd_720p.glslp"
    zfast_preset.parent.mkdir(parents=True)
    zfast_preset.write_text('shaders = "1"\nshader0 = "zfast_lcd_720p.glsl"\n', encoding="utf-8")
    apply_core_shader_preset(tmp_path, "Gambatte", zfast_preset, enable_for_core=True)
    rows = {r.core_dir: r for r in inspect_core_shaders(tmp_path)}
    assert rows["Gambatte"].shader_enable_override is True
    assert rows["Gambatte"].preset_shader0 == "../../shaders/zfast/zfast_lcd_720p.glsl"


def test_shader_panel_headless_load_and_actions(tmp_path: Path) -> None:
    app = _ensure_qapp()
    (tmp_path / "retroarch.cfg").write_text('video_driver = "gl"\nvideo_shader_enable = "false"\n', encoding="utf-8")
    pcsx_dir = tmp_path / "config" / "PCSX-ReARMed"
    pcsx_dir.mkdir(parents=True)
    (pcsx_dir / "PCSX-ReARMed.glslp").write_text(
        'shaders = "1"\nshader0 = "../../shaders/crt/shaders/fakelottes.glsl"\n', encoding="utf-8"
    )
    (pcsx_dir / "SCES-00002.opt").write_text('pcsx_rearmed_region = "NTSC"\n', encoding="utf-8")

    cfg = AppConfig(retroarch_dir=str(tmp_path))
    panel = ShaderPanel(cfg)
    try:
        panel.ensure_loaded()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.processEvents()
            if panel.cores_table.rowCount() == 1:
                break
            time.sleep(0.01)
        assert panel.cores_table.rowCount() == 1
        panel.cores_table.selectRow(0)
        app.processEvents()
        assert panel.btn_copy_core_global.isEnabled() is True

        panel._on_copy_selected_core_globally()
        assert (tmp_path / "config" / "global.glslp").is_file()
        assert inspect_global_shader(tmp_path).shader_enable is True

    finally:
        panel.shutdown_workers()
        panel.close()


def test_shader_double_click_edits_selected_core_preset(tmp_path: Path, monkeypatch):
    _ensure_qapp()
    preset = tmp_path / "config" / "Snes9x" / "Snes9x.slangp"
    preset.parent.mkdir(parents=True)
    preset.write_text('shaders = "1"\nshader0 = "crt.slang"\n', encoding="utf-8")
    panel = ShaderPanel(AppConfig(retroarch_dir=str(tmp_path), ui_mode="pro"))
    row = CoreShaderRow(
        core_dir="Snes9x",
        cfg_path=preset.parent / "Snes9x.cfg",
        shader_enable_override=True,
        preset_path=preset,
        preset_exists=True,
        preset_shader0="crt.slang",
        opt_files_count=0,
    )
    panel._core_rows = [row]
    opened: list[Path] = []
    monkeypatch.setattr(panel, "_edit_shader_preset", lambda path: opened.append(path))
    try:
        panel.cores_table.setRowCount(1)
        panel.cores_table.cellDoubleClicked.emit(0, 0)
        assert opened == [preset]
    finally:
        panel.close()


def test_shader_preset_editor_saves_updated_parameters(tmp_path: Path, monkeypatch):
    _ensure_qapp()
    import retroarch_companion.ui.shader_panel as shader_panel_module

    preset = tmp_path / "global.slangp"
    preset.write_text('warpX = "0.1"\n', encoding="utf-8")

    class _Editor:
        def toPlainText(self) -> str:
            return 'warpX = "0.25"\n'

    class _Dialog:
        def __init__(self, _path, _text, _parent):
            self.editor = _Editor()

        def exec(self):
            from PyQt6.QtWidgets import QDialog

            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(shader_panel_module, "_ShaderPresetEditorDialog", _Dialog)
    panel = ShaderPanel(AppConfig(retroarch_dir=str(tmp_path), ui_mode="pro"))
    monkeypatch.setattr(panel, "refresh_shaders", lambda: None)
    try:
        panel._edit_shader_preset(preset)
        assert preset.read_text(encoding="utf-8") == 'warpX = "0.25"\n'
    finally:
        panel.close()


def test_classify_shader_preset_categories_and_perf() -> None:
    assert classify_shader_preset("shaders/crt/zfast_crt.glslp") == ("crt", "light")
    assert classify_shader_preset("shaders/crt/crt-royale.slangp") == ("crt", "heavy")
    assert classify_shader_preset("shaders/handheld/lcd3x.glslp") == ("handheld", "light")
    assert classify_shader_preset("shaders/sharp-bilinear-simple.glslp") == ("sharp", "light")
    assert classify_shader_preset("shaders/xbr/4xbrz-linear.slangp") == ("smoothing", "heavy")
    assert classify_shader_preset("shaders/misc/scanline.glslp") == ("scanlines", "light")


def test_inspect_and_save_shader_preset_parameters(tmp_path: Path) -> None:
    shaders_dir = tmp_path / "shaders" / "crt"
    shaders_dir.mkdir(parents=True)
    ok_shader = shaders_dir / "fakelottes.glsl"
    ok_shader.write_text("// ok\n", encoding="utf-8")

    core_dir = tmp_path / "config" / "Snes9x"
    core_dir.mkdir(parents=True)
    preset = core_dir / "Snes9x.glslp"
    preset.write_text(
        'shaders = "2"\n'
        'shader0 = "../../shaders/crt/fakelottes.glsl"\n'
        'shader1 = "../../shaders/crt/missing_pass.glsl"\n'
        'filter_linear0 = "true"\n'
        'warpX = "0.031"\n'
        'MASK_STRENGTH = "0.25"\n',
        encoding="utf-8",
    )

    info = inspect_shader_preset(preset, tmp_path)
    assert info.category == "crt"
    assert info.pass_count == 2
    assert info.missing_count == 1
    assert len(info.references) == 2
    assert info.references[0].exists is True
    assert info.references[1].exists is False
    assert info.parameters == [("warpX", "0.031"), ("MASK_STRENGTH", "0.25")]

    save_shader_preset_parameters(preset, {"warpX": "0.05", "MASK_STRENGTH": "0.40"})
    updated = inspect_shader_preset(preset, tmp_path)
    assert updated.parameters == [("warpX", "0.05"), ("MASK_STRENGTH", "0.40")]


def test_recommend_shader_for_core_and_platform(tmp_path: Path) -> None:
    assert is_lightweight_platform("switch") is True
    assert is_lightweight_platform("ps_vita") is True
    assert is_lightweight_platform("windows") is False

    presets = [
        ("shaders/crt/zfast_crt.glslp", tmp_path / "shaders" / "crt" / "zfast_crt.glslp"),
        ("shaders/crt/crt-royale.glslp", tmp_path / "shaders" / "crt" / "crt-royale.glslp"),
        ("shaders/crt/crt-lottes.slangp", tmp_path / "shaders" / "crt" / "crt-lottes.slangp"),
        ("shaders/handheld/lcd3x.glslp", tmp_path / "shaders" / "handheld" / "lcd3x.glslp"),
        ("shaders/sharp/sharp-bilinear.glslp", tmp_path / "shaders" / "sharp" / "sharp-bilinear.glslp"),
    ]

    # Handheld -> LCD
    p, cat, reason = recommend_shader_for_core(
        "Gambatte", presets, preferred_ext=".glslp", lightweight_only=True
    )
    assert p is not None and p.name == "lcd3x.glslp"
    assert cat == "handheld" and reason == "handheld_lcd"

    # 2D Console lightweight -> zfast_crt (never crt-royale)
    p, cat, reason = recommend_shader_for_core(
        "Snes9x", presets, preferred_ext=".glslp", lightweight_only=True
    )
    assert p is not None and p.name == "zfast_crt.glslp"
    assert cat == "crt" and reason == "console_crt"

    # 3D core lightweight -> disable
    p, _cat, reason = recommend_shader_for_core(
        "Mupen64Plus-Next", presets, preferred_ext=".glslp", lightweight_only=True
    )
    assert p is None and reason == "3d_disable"

    # 3D core desktop -> sharp-bilinear
    p, cat, reason = recommend_shader_for_core(
        "Mupen64Plus-Next", presets, preferred_ext=".glslp", lightweight_only=False
    )
    assert p is not None and p.name == "sharp-bilinear.glslp"
    assert cat == "sharp" and reason == "3d_sharp"


def test_shader_panel_filter_inspector_and_inline_params(tmp_path: Path) -> None:
    app = _ensure_qapp()
    (tmp_path / "retroarch.cfg").write_text('video_driver = "gl"\n', encoding="utf-8")
    sh_crt = tmp_path / "shaders" / "crt"
    sh_lcd = tmp_path / "shaders" / "handheld"
    sh_crt.mkdir(parents=True)
    sh_lcd.mkdir(parents=True)
    (sh_crt / "zfast_crt.glsl").write_text("// ok\n", encoding="utf-8")
    (sh_crt / "zfast_crt.glslp").write_text('shaders = "1"\nshader0 = "zfast_crt.glsl"\n', encoding="utf-8")
    (sh_crt / "crt-lottes.slangp").write_text('shaders = "1"\nshader0 = "crt-lottes.slang"\n', encoding="utf-8")
    (sh_lcd / "lcd3x.glslp").write_text('shaders = "1"\nshader0 = "lcd3x.glsl"\n', encoding="utf-8")

    snes_dir = tmp_path / "config" / "Snes9x"
    snes_dir.mkdir(parents=True)
    snes_preset = snes_dir / "Snes9x.glslp"
    snes_preset.write_text(
        'shaders = "1"\nshader0 = "../../shaders/crt/zfast_crt.glsl"\nwarpX = "0.02"\n',
        encoding="utf-8",
    )

    panel = ShaderPanel(AppConfig(retroarch_dir=str(tmp_path), ui_mode="pro"))
    try:
        panel.ensure_loaded()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.processEvents()
            if panel.cores_table.rowCount() == 1:
                break
            time.sleep(0.01)

        # Compatible-only checked by default: .slangp excluded, .glslp included
        combo_items = [panel.global_preset_combo.itemText(i) for i in range(panel.global_preset_combo.count())]
        assert any("zfast_crt.glslp" in t for t in combo_items)
        assert not any(".slangp" in t for t in combo_items)

        # Filter to handheld -> only lcd3x.glslp
        idx = panel.category_combo.findData("handheld")
        assert idx >= 0
        panel.category_combo.setCurrentIndex(idx)
        app.processEvents()
        hh_items = [panel.global_preset_combo.itemText(i) for i in range(panel.global_preset_combo.count())]
        assert len(hh_items) == 1 and "lcd3x.glslp" in hh_items[0]

        # Picking a candidate preset in global/core combo previews it BEFORE applying
        panel.global_preset_combo.activated.emit(0)
        app.processEvents()
        assert "lcd3x.glslp" in panel.inspector_title_lbl.text()
        assert panel._inspected_is_candidate is True
        assert panel.btn_save_params.isEnabled() is False

        # Select Snes9x -> inspector switches back to core's active preset & inline warpX
        panel.cores_table.selectRow(0)
        app.processEvents()
        assert panel.passes_list.count() == 1
        assert "Switch 720p" in panel.inspector_hw_lbl.text()
        assert "warpX" in panel._param_inputs
        panel._param_inputs["warpX"].setText("0.07")
        panel._on_inline_param_edited()
        panel._on_save_inspector_params()
        assert 'warpX = "0.07"' in snes_preset.read_text(encoding="utf-8")
    finally:
        panel.shutdown_workers()
        panel.close()


def test_static_hardware_load_analyzer_switch_and_vita(tmp_path: Path) -> None:
    sh_dir = tmp_path / "shaders" / "crt"
    sh_dir.mkdir(parents=True)

    # Lightweight 1-pass GLSL shader (commented fetches should be ignored)
    light_src = sh_dir / "zfast_crt.glsl"
    light_src.write_text(
        "// texture2D(a, b) texture2D(c, d) for (int i = 0; i < 10; i++) {}\n"
        "vec4 col = COMPAT_TEXTURE(Texture, uv);\n"
        "float s = sin(uv.y * 3.14);\n",
        encoding="utf-8",
    )
    light_preset = sh_dir / "zfast_crt.glslp"
    light_preset.write_text(
        'shaders = "1"\nshader0 = "zfast_crt.glsl"\n', encoding="utf-8"
    )

    m_light = analyze_shader_static_metrics(light_preset, tmp_path)
    assert m_light.pass_count == 1
    assert m_light.analyzed_files == 1
    assert m_light.texture_fetches == 1
    assert m_light.loop_count == 0
    assert m_light.math_ops == 1

    est_switch = {
        e.target_id: e
        for e in estimate_shader_hardware_load(
            light_preset, m_light, platform_id="switch", core_dir="Snes9x"
        )
    }
    assert est_switch["switch_720p"].verdict == "ok"
    assert est_switch["switch_1080p"].verdict == "ok"

    # GLSL preset on PS Vita -> incompatible (Vita needs .cgp)
    est_vita_glsl = estimate_shader_hardware_load(
        light_preset, m_light, platform_id="ps_vita", core_dir="Snes9x"
    )
    assert est_vita_glsl[0].verdict == "incompatible"
    assert "vita_needs_cgp" in est_vita_glsl[0].reasons

    # Heavy multi-pass shader with float_framebuffer and loops
    heavy_src = sh_dir / "heavy_pass.glsl"
    heavy_src.write_text(
        "for (int i = 0; i < 8; i++) {\n"
        "  for (int j = 0; j < 8; j++) {\n"
        + "  c += texture2D(s, uv);\n" * 18
        + "  c = pow(c, vec4(2.2));\n"
        "  }\n}\n",
        encoding="utf-8",
    )
    heavy_preset = sh_dir / "crt-royale.glslp"
    heavy_preset.write_text(
        'shaders = "4"\n'
        'shader0 = "heavy_pass.glsl"\n'
        'float_framebuffer0 = "true"\n'
        'scale_type0 = "viewport"\n'
        'shader1 = "heavy_pass.glsl"\n'
        'scale_type1 = "viewport"\n'
        'shader2 = "heavy_pass.glsl"\n'
        'scale_type2 = "viewport"\n'
        'shader3 = "heavy_pass.glsl"\n'
        'scale_type3 = "viewport"\n',
        encoding="utf-8",
    )
    m_heavy = analyze_shader_static_metrics(heavy_preset, tmp_path)
    assert m_heavy.pass_count == 4
    assert m_heavy.float_fb_passes == 1
    assert m_heavy.loop_count == 2
    assert m_heavy.texture_fetches == 18

    est_heavy_switch = {
        e.target_id: e
        for e in estimate_shader_hardware_load(
            heavy_preset, m_heavy, platform_id="switch", core_dir="Mupen64Plus-Next"
        )
    }
    assert est_heavy_switch["switch_1080p"].verdict == "heavy"
    assert "float_fb" in est_heavy_switch["switch_1080p"].reasons
    assert "heavy_3d_core" in est_heavy_switch["switch_1080p"].reasons


def test_render_real_shader_preview_formats_and_original(tmp_path: Path) -> None:
    _ensure_qapp()
    from retroarch_companion.ui.glsl_renderer import _prepare_glsl_stage
    from retroarch_companion.ui.shader_preview import ShaderPreviewDialog

    # Original 240p frame always works even without OpenGL
    orig, err = render_real_shader_preview(None, "console", {}, show_original=True)
    assert err == "" and orig is not None and orig.width() == 512 and orig.height() == 320

    # Non-GLSL formats return explicit unsupported reason codes (never fake images)
    slang = tmp_path / "crt.slangp"
    slang.write_text('shaders = "1"\n', encoding="utf-8")
    img_s, err_s = render_real_shader_preview(slang, "console", {})
    assert img_s is None and err_s == "unsupported_slangp"

    cgp = tmp_path / "crt.cgp"
    cgp.write_text('shaders = "1"\n', encoding="utf-8")
    img_c, err_c = render_real_shader_preview(cgp, "console", {})
    assert img_c is None and err_c == "unsupported_cgp"

    # Missing .glsl file returns missing_shader_file
    missing_p = tmp_path / "broken.glslp"
    missing_p.write_text('shaders = "1"\nshader0 = "nope.glsl"\n', encoding="utf-8")
    img_m, err_m = render_real_shader_preview(missing_p, "console", {})
    assert img_m is None and err_m == "missing_shader_file"

    # GLSL stage preprocessor keeps #version first and strips #pragma parameter
    prepared = _prepare_glsl_stage(
        '#pragma parameter WARP "Warp" 0.03 0.0 0.1 0.01\n#version 130\nvoid main() {}\n',
        "FRAGMENT",
    )
    assert prepared.splitlines()[0] == "#version 130"
    assert "#define FRAGMENT" in prepared
    assert "#pragma parameter" not in prepared

    dlg = ShaderPreviewDialog(slang, "console", {}, show_original=True, title_suffix="crt.slangp")
    try:
        from PyQt6.QtCore import Qt

        assert "crt.slangp" in dlg.windowTitle()
        assert bool(dlg.windowState() & Qt.WindowState.WindowMaximized)
        assert dlg.canvas_lbl.pixmap() is not None and not dlg.canvas_lbl.pixmap().isNull()
    finally:
        dlg.close()


def test_profile_shader_preview_image_and_overlay_show_shader(tmp_path: Path) -> None:
    _ensure_qapp()
    from retroarch_companion.ui.overlay_panel import OverlayPanel, _resolve_active_glsl_preset

    # Per-profile preview screenshot persistence
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        active_profile="Switch",
        device_profiles=[{"name": "Switch", "retroarch_dir": str(tmp_path), "platform": "switch"}],
    )
    shot = tmp_path / "snap.png"
    shot.write_bytes(b"png")
    cfg.set_shader_preview_image(str(shot))
    cfg_path = tmp_path / "config.json"
    cfg.save(cfg_path)
    loaded = AppConfig.load(cfg_path)
    assert loaded.get_shader_preview_image() == str(shot)

    # _resolve_active_glsl_preset prefers core preset and respects video_shader_enable = false
    core_dir = tmp_path / "config" / "Snes9x"
    core_dir.mkdir(parents=True)
    core_preset = core_dir / "Snes9x.glslp"
    core_preset.write_text('shaders = "1"\n', encoding="utf-8")
    assert _resolve_active_glsl_preset(tmp_path, "Snes9x") == core_preset

    (core_dir / "Snes9x.cfg").write_text('video_shader_enable = "false"\n', encoding="utf-8")
    assert _resolve_active_glsl_preset(tmp_path, "Snes9x") is None

    # OverlayPanel has chk_show_shader next to chk_show_screenshot
    ov = OverlayPanel(loaded, None)
    try:
        assert ov.chk_show_shader.isEnabled() is ov.chk_show_screenshot.isChecked()
        ov.chk_show_screenshot.setChecked(False)
        assert ov.chk_show_shader.isEnabled() is False
    finally:
        ov.shutdown_workers()
        ov.close()


def test_shader_panel_reset_discards_unsaved_ui_changes(tmp_path: Path) -> None:
    app = _ensure_qapp()
    ra = tmp_path / "ra"
    (ra / "config").mkdir(parents=True)
    (ra / "shaders" / "crt").mkdir(parents=True)
    (ra / "shaders" / "handheld").mkdir(parents=True)

    (ra / "retroarch.cfg").write_text(
        'video_driver = "gl"\nvideo_shader_enable = "false"\nauto_shaders_enable = "true"\n',
        encoding="utf-8",
    )
    saved_global = ra / "config" / "global.glslp"
    saved_global.write_text(
        'shaders = "1"\nshader0 = "../shaders/crt/a.glsl"\nSCANLINE = "0.5"\n',
        encoding="utf-8",
    )
    alt_preset = ra / "shaders" / "handheld" / "lcd.glslp"
    alt_preset.write_text(
        'shaders = "1"\nshader0 = "lcd.glsl"\n',
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra), ui_mode="pro")
    panel = ShaderPanel(cfg)
    try:
        panel.refresh_shaders()
        deadline = time.time() + 5.0
        while panel._scan_worker is not None and time.time() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()

        # User pokes around without saving/applying
        panel.chk_global_enable.setChecked(True)
        crt_idx = panel.category_combo.findData("crt")
        panel.category_combo.setCurrentIndex(crt_idx)
        panel._preview_candidate = (alt_preset, "Preview", True)
        panel._refresh_inspector()
        assert panel._inspected_is_candidate is True

        # Reset restores saved checkbox, category, saved preset & clears candidate
        panel.btn_reset_preview.click()
        app.processEvents()
        assert panel.chk_global_enable.isChecked() is False
        assert panel.category_combo.currentData() == "all"
        assert panel._preview_candidate is None
        assert panel._inspected_is_candidate is False
        assert panel._inspected_preset == saved_global
        assert "SCANLINE" in panel._param_inputs
        assert panel._param_inputs["SCANLINE"].text() == "0.5"

        # Editing inline param and clicking Reset restores saved value without modifying disk
        panel._param_inputs["SCANLINE"].setText("0.9")
        panel.btn_reset_preview.click()
        app.processEvents()
        assert panel._param_inputs["SCANLINE"].text() == "0.5"
        assert 'SCANLINE = "0.5"' in saved_global.read_text(encoding="utf-8")
    finally:
        panel.shutdown_workers()
        panel.close()



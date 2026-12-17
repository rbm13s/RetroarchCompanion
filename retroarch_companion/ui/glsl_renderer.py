"""Real offscreen OpenGL renderer for RetroArch .glslp shader presets."""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QSize
from PyQt6.QtGui import (
    QImage,
    QMatrix4x4,
    QOffscreenSurface,
    QOpenGLContext,
    QSurfaceFormat,
    QVector2D,
    QVector4D,
)
from PyQt6.QtOpenGL import (
    QOpenGLFramebufferObject,
    QOpenGLFramebufferObjectFormat,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVersionFunctionsFactory,
    QOpenGLVersionProfile,
)

from ..shader_manager import (
    _KV_LINE_RE,
    _REF_LINE_RE,
    _SHADER_KEY_RE,
    _parse_kv_map,
    _read_text_safe,
    _resolve_preset_ref,
)

logger = logging.getLogger(__name__)

_PRAGMA_PARAM_RE = re.compile(
    r'^\s*#pragma\s+parameter\s+([A-Za-z0-9_]+)\s+"([^"]*)"\s+'
    r'([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+'
    r'([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+'
    r'([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)'
    r'(?:\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?))?',
    re.MULTILINE,
)
_PRAGMA_STRIP_RE = re.compile(r"^\s*#pragma\s+(?:parameter|name|stage|format)\b.*$", re.MULTILINE)
_VERSION_LINE_RE = re.compile(r"^\s*(#version\b[^\r\n]*)", re.MULTILINE)

# GL constants
_GL_FLOAT = 0x1406
_GL_TRIANGLE_STRIP = 0x0005
_GL_TEXTURE0 = 0x84C0
_GL_TEXTURE_2D = 0x0DE1
_GL_TEXTURE_MIN_FILTER = 0x2801
_GL_TEXTURE_MAG_FILTER = 0x2800
_GL_TEXTURE_WRAP_S = 0x2802
_GL_TEXTURE_WRAP_T = 0x2803
_GL_NEAREST = 0x2600
_GL_LINEAR = 0x2601
_GL_CLAMP_TO_EDGE = 0x812F
_GL_COLOR_BUFFER_BIT = 0x00004000
_GL_RGBA16F = 0x881A


@dataclass(slots=True)
class _PassSpec:
    source_path: Path
    filter_linear: bool
    scale_type_x: str
    scale_type_y: str
    scale_x: float
    scale_y: float
    float_fb: bool
    alias: str = ""


def _parse_float(raw: str | None, default: float) -> float:
    if raw is None:
        return default
    try:
        v = float(raw)
        return v if math.isfinite(v) else default
    except ValueError:
        return default


def _load_preset_chain(
    preset_path: Path,
    retroarch_dir: Path | None,
    _depth: int = 0,
) -> tuple[Path, dict[str, str]] | None:
    """Resolve #reference chains and return (base_preset_dir, merged_kv)."""
    path = Path(preset_path)
    if not path.is_file() or _depth > 3:
        return None
    text = _read_text_safe(path)
    kv = _parse_kv_map(text)
    preset_dir = path.parent.resolve() if path.parent.exists() else path.parent

    shader_keys = [k for k in kv if _SHADER_KEY_RE.match(k)]
    if not shader_keys:
        for line in text.splitlines():
            ref_m = _REF_LINE_RE.match(line)
            if ref_m:
                raw_ref = next((g for g in ref_m.groups()[1:] if g), "").strip()
                resolved, exists, _is_ext = _resolve_preset_ref(
                    raw_ref, preset_dir, retroarch_dir
                )
                if exists and resolved is not None and resolved != path.resolve():
                    inner = _load_preset_chain(resolved, retroarch_dir, _depth + 1)
                    if inner is not None:
                        base_dir, inner_kv = inner
                        merged = dict(inner_kv)
                        merged.update(kv)
                        return base_dir, merged
                break
    return preset_dir, kv


def _prepare_glsl_stage(raw_source: str, stage_define: str) -> str:
    """Prepare a RetroArch single-file .glsl for Vertex or Fragment compilation."""
    cleaned = _PRAGMA_STRIP_RE.sub("", raw_source)
    m = _VERSION_LINE_RE.search(cleaned)
    if m:
        version_line = m.group(1).strip()
        body = cleaned[: m.start()] + cleaned[m.end() :]
    else:
        version_line = "#version 120"
        body = cleaned
    header = (
        f"{version_line}\n"
        f"#define {stage_define}\n"
        "#define PARAMETER_UNIFORM\n"
    )
    return header + body


def _compute_pass_size(
    spec: _PassSpec,
    in_w: int,
    in_h: int,
    out_w: int,
    out_h: int,
    is_last: bool,
) -> tuple[int, int]:
    def _axis(st: str, sc: float, src_dim: int, vp_dim: int) -> int:
        if st == "viewport":
            return max(16, min(2048, int(round(vp_dim * sc))))
        if st == "absolute":
            return max(16, min(2048, int(round(sc))))
        if st == "source":
            return max(16, min(2048, int(round(src_dim * sc))))
        return vp_dim if is_last else src_dim

    w = _axis(spec.scale_type_x, spec.scale_x, in_w, out_w)
    h = _axis(spec.scale_type_y, spec.scale_y, in_h, out_h)
    return w, h


class RetroArchGLSLRenderer:
    """Offscreen OpenGL 2.1 renderer for RetroArch .glslp shader presets."""

    def __init__(self) -> None:
        self._ctx: QOpenGLContext | None = None
        self._surface: QOffscreenSurface | None = None
        self._funcs = None
        self._init_error: str | None = None
        self._initialized = False

    def _ensure_context(self) -> tuple[bool, str]:
        if self._initialized:
            return (self._ctx is not None and self._funcs is not None), (
                self._init_error or ""
            )
        self._initialized = True
        try:
            fmt = QSurfaceFormat()
            fmt.setVersion(2, 1)
            fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
            ctx = QOpenGLContext()
            ctx.setFormat(fmt)
            if not ctx.create():
                self._init_error = "no_opengl_context"
                return False, self._init_error
            surf = QOffscreenSurface()
            surf.setFormat(ctx.format())
            surf.create()
            if not surf.isValid() or not ctx.makeCurrent(surf):
                self._init_error = "no_offscreen_surface"
                return False, self._init_error
            prof = QOpenGLVersionProfile()
            prof.setVersion(2, 1)
            funcs = QOpenGLVersionFunctionsFactory.get(prof, ctx)
            ctx.doneCurrent()
            if funcs is None or not hasattr(funcs, "glDrawArrays"):
                self._init_error = "no_gl_functions"
                return False, self._init_error
            self._ctx = ctx
            self._surface = surf
            self._funcs = funcs
            return True, ""
        except Exception as exc:
            logger.debug("OpenGL offscreen init failed: %s", exc)
            self._init_error = str(exc)
            return False, self._init_error

    def render_preset(
        self,
        preset_path: Path,
        input_image: QImage,
        *,
        retroarch_dir: Path | None = None,
        param_overrides: dict[str, str] | None = None,
        out_width: int = 640,
        out_height: int = 400,
    ) -> tuple[QImage | None, str]:
        """Render a .glslp preset on GPU. Returns (QImage, '') or (None, error_code_or_msg)."""
        path = Path(preset_path)
        ext = path.suffix.lower()
        if ext == ".slangp":
            return None, "unsupported_slangp"
        if ext == ".cgp":
            return None, "unsupported_cgp"
        if ext != ".glslp":
            return None, "unsupported_format"

        chain = _load_preset_chain(path, retroarch_dir)
        if chain is None:
            return None, "preset_unreadable"
        base_dir, kv = chain

        try:
            num_passes = int(kv.get("shaders", "0"))
        except ValueError:
            num_passes = 0
        if num_passes <= 0:
            shader_keys = [k for k in kv if _SHADER_KEY_RE.match(k)]
            num_passes = len(shader_keys)
        if num_passes <= 0:
            return None, "no_passes"
        if num_passes > 12:
            return None, "too_many_passes"

        # Resolve all pass shader files before touching GL
        passes: list[_PassSpec] = []
        param_defaults: dict[str, float] = {}
        sources: list[str] = []
        for i in range(num_passes):
            raw_sh = kv.get(f"shader{i}", "").strip()
            resolved, exists, _is_ext = _resolve_preset_ref(
                raw_sh, base_dir, retroarch_dir
            )
            if not exists or resolved is None:
                return None, "missing_shader_file"
            src = _read_text_safe(resolved)
            if not src.strip():
                return None, "missing_shader_file"
            sources.append(src)
            for pm in _PRAGMA_PARAM_RE.finditer(src):
                param_defaults[pm.group(1)] = _parse_float(pm.group(3), 0.0)

            st_common = kv.get(f"scale_type{i}", "").strip().lower()
            st_x = kv.get(f"scale_type_x{i}", st_common).strip().lower()
            st_y = kv.get(f"scale_type_y{i}", st_common).strip().lower()
            sc_common = _parse_float(kv.get(f"scale{i}"), 1.0)
            sc_x = _parse_float(kv.get(f"scale_x{i}"), sc_common)
            sc_y = _parse_float(kv.get(f"scale_y{i}"), sc_common)
            flt = kv.get(f"filter_linear{i}", "false").strip().lower() == "true"
            float_fb = kv.get(f"float_framebuffer{i}", "false").strip().lower() == "true"
            alias = kv.get(f"alias{i}", "").strip()
            passes.append(
                _PassSpec(
                    source_path=resolved,
                    filter_linear=flt,
                    scale_type_x=st_x,
                    scale_type_y=st_y,
                    scale_x=sc_x,
                    scale_y=sc_y,
                    float_fb=float_fb,
                    alias=alias,
                )
            )

        # Merge preset values and live parameter overrides
        uniform_floats = dict(param_defaults)
        for k, v in kv.items():
            try:
                fv = float(v)
                if math.isfinite(fv):
                    uniform_floats[k] = fv
            except ValueError:
                pass
        if param_overrides:
            for k, v in param_overrides.items():
                try:
                    fv = float(v)
                    if math.isfinite(fv):
                        uniform_floats[k] = fv
                except ValueError:
                    pass

        # Resolve LUT textures
        lut_specs: list[tuple[str, Path, bool]] = []
        for tok in kv.get("textures", "").split(";"):
            name = tok.strip()
            if not name or name not in kv:
                continue
            resolved, exists, _is_ext = _resolve_preset_ref(
                kv[name], base_dir, retroarch_dir
            )
            if exists and resolved is not None:
                lin = kv.get(f"{name}_linear", "true").strip().lower() == "true"
                lut_specs.append((name, resolved, lin))

        ok, err = self._ensure_context()
        if not ok or self._ctx is None or self._surface is None or self._funcs is None:
            return None, err or "no_opengl_context"

        if not self._ctx.makeCurrent(self._surface):
            return None, "make_current_failed"

        funcs = self._funcs
        orig_tex: QOpenGLTexture | None = None
        lut_textures: list[tuple[str, QOpenGLTexture]] = []
        fbos: list[QOpenGLFramebufferObject] = []
        programs: list[QOpenGLShaderProgram] = []

        try:
            # QImage has Y=0 at top; mirror vertically so OpenGL bottom-left origin matches fbo.toImage()
            rgba_in = input_image.convertToFormat(QImage.Format.Format_RGBA8888).mirrored(False, True)
            orig_tex = QOpenGLTexture(rgba_in)
            orig_tex.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
            orig_w, orig_h = rgba_in.width(), rgba_in.height()

            for lut_name, lut_path, lut_lin in lut_specs:
                lut_img = QImage(str(lut_path))
                if lut_img.isNull():
                    continue
                t = QOpenGLTexture(lut_img.convertToFormat(QImage.Format.Format_RGBA8888))
                t.setMinMagFilters(
                    QOpenGLTexture.Filter.Linear if lut_lin else QOpenGLTexture.Filter.Nearest,
                    QOpenGLTexture.Filter.Linear if lut_lin else QOpenGLTexture.Filter.Nearest,
                )
                t.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
                lut_textures.append((lut_name, t))

            # Fullscreen quad in [0, 1] x [0, 1]
            quad_pos = [
                QVector2D(0.0, 0.0),
                QVector2D(1.0, 0.0),
                QVector2D(0.0, 1.0),
                QVector2D(1.0, 1.0),
            ]
            quad_tex = [
                QVector2D(0.0, 0.0),
                QVector2D(1.0, 0.0),
                QVector2D(0.0, 1.0),
                QVector2D(1.0, 1.0),
            ]
            quad_col = [QVector4D(1.0, 1.0, 1.0, 1.0)] * 4

            mvp = QMatrix4x4()
            mvp.ortho(0.0, 1.0, 0.0, 1.0, -1.0, 1.0)

            cur_tex_id = orig_tex.textureId()
            cur_w, cur_h = orig_w, orig_h
            pass_history: list[tuple[int, int, int, str]] = []

            for idx, (spec, raw_src) in enumerate(zip(passes, sources)):
                is_last = idx == len(passes) - 1
                pass_w, pass_h = _compute_pass_size(
                    spec, cur_w, cur_h, out_width, out_height, is_last
                )

                prog = QOpenGLShaderProgram()
                vsrc = _prepare_glsl_stage(raw_src, "VERTEX")
                fsrc = _prepare_glsl_stage(raw_src, "FRAGMENT")
                if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vsrc):
                    logger.debug("GLSL vertex compile error (%s): %s", spec.source_path.name, prog.log())
                    return None, "compile_error"
                if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fsrc):
                    logger.debug("GLSL fragment compile error (%s): %s", spec.source_path.name, prog.log())
                    return None, "compile_error"
                if not prog.link():
                    logger.debug("GLSL link error (%s): %s", spec.source_path.name, prog.log())
                    return None, "compile_error"
                programs.append(prog)

                fbo_fmt = QOpenGLFramebufferObjectFormat()
                if spec.float_fb and not is_last:
                    fbo_fmt.setInternalTextureFormat(_GL_RGBA16F)
                fbo = QOpenGLFramebufferObject(QSize(pass_w, pass_h), fbo_fmt)
                if not fbo.isValid():
                    fbo = QOpenGLFramebufferObject(QSize(pass_w, pass_h))
                if not fbo.isValid():
                    return None, "fbo_error"
                fbos.append(fbo)

                fbo.bind()
                funcs.glViewport(0, 0, pass_w, pass_h)
                funcs.glClearColor(0.0, 0.0, 0.0, 1.0)
                funcs.glClear(_GL_COLOR_BUFFER_BIT)

                prog.bind()

                # Bind input texture on unit 0
                filt = _GL_LINEAR if spec.filter_linear else _GL_NEAREST
                funcs.glActiveTexture(_GL_TEXTURE0)
                funcs.glBindTexture(_GL_TEXTURE_2D, cur_tex_id)
                funcs.glTexParameteri(_GL_TEXTURE_2D, _GL_TEXTURE_MIN_FILTER, filt)
                funcs.glTexParameteri(_GL_TEXTURE_2D, _GL_TEXTURE_MAG_FILTER, filt)
                funcs.glTexParameteri(_GL_TEXTURE_2D, _GL_TEXTURE_WRAP_S, _GL_CLAMP_TO_EDGE)
                funcs.glTexParameteri(_GL_TEXTURE_2D, _GL_TEXTURE_WRAP_T, _GL_CLAMP_TO_EDGE)

                prog.setUniformValue("Texture", 0)
                prog.setUniformValue("MVPMatrix", mvp)
                prog.setUniformValue("TextureSize", QVector2D(float(cur_w), float(cur_h)))
                prog.setUniformValue("InputSize", QVector2D(float(cur_w), float(cur_h)))
                prog.setUniformValue("OutputSize", QVector2D(float(pass_w), float(pass_h)))
                if re.search(r"\bfloat\s+FrameCount\b", raw_src):
                    prog.setUniformValue("FrameCount", 1.0)
                else:
                    prog.setUniformValue("FrameCount", 1)
                prog.setUniformValue("FrameDirection", 1)

                # Bind OrigTexture on unit 1
                unit = 1
                if prog.uniformLocation("OrigTexture") >= 0:
                    funcs.glActiveTexture(_GL_TEXTURE0 + unit)
                    funcs.glBindTexture(_GL_TEXTURE_2D, orig_tex.textureId())
                    prog.setUniformValue("OrigTexture", unit)
                    prog.setUniformValue("OrigTextureSize", QVector2D(float(orig_w), float(orig_h)))
                    prog.setUniformValue("OrigInputSize", QVector2D(float(orig_w), float(orig_h)))
                    unit += 1

                # Bind previous pass outputs (PassTextureN and aliasN) if referenced
                for p_idx, (p_tex_id, pw, ph, p_alias) in enumerate(pass_history):
                    uname = f"PassTexture{p_idx}"
                    if prog.uniformLocation(uname) >= 0 and unit < 15:
                        funcs.glActiveTexture(_GL_TEXTURE0 + unit)
                        funcs.glBindTexture(_GL_TEXTURE_2D, p_tex_id)
                        prog.setUniformValue(uname, unit)
                        prog.setUniformValue(f"PassTextureSize{p_idx}", QVector2D(float(pw), float(ph)))
                        prog.setUniformValue(f"PassInputSize{p_idx}", QVector2D(float(pw), float(ph)))
                        unit += 1
                    if p_alias and prog.uniformLocation(p_alias) >= 0 and unit < 15:
                        funcs.glActiveTexture(_GL_TEXTURE0 + unit)
                        funcs.glBindTexture(_GL_TEXTURE_2D, p_tex_id)
                        prog.setUniformValue(p_alias, unit)
                        prog.setUniformValue(f"{p_alias}Size", QVector2D(float(pw), float(ph)))
                        unit += 1

                # Bind LUT textures
                for lut_name, lut_tex in lut_textures:
                    if prog.uniformLocation(lut_name) >= 0 and unit < 15:
                        funcs.glActiveTexture(_GL_TEXTURE0 + unit)
                        lut_tex.bind()
                        prog.setUniformValue(lut_name, unit)
                        unit += 1

                # Bind shader parameters
                for pname, pval in uniform_floats.items():
                    loc = prog.uniformLocation(pname)
                    if loc >= 0:
                        prog.setUniformValue(loc, float(pval))

                # Vertex attributes
                v_loc = prog.attributeLocation("VertexCoord")
                t_loc = prog.attributeLocation("TexCoord")
                c_loc = prog.attributeLocation("COLOR")
                if v_loc >= 0:
                    prog.enableAttributeArray(v_loc)
                    prog.setAttributeArray(v_loc, quad_pos)
                if t_loc >= 0:
                    prog.enableAttributeArray(t_loc)
                    prog.setAttributeArray(t_loc, quad_tex)
                if c_loc >= 0:
                    prog.enableAttributeArray(c_loc)
                    prog.setAttributeArray(c_loc, quad_col)

                funcs.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)

                if v_loc >= 0:
                    prog.disableAttributeArray(v_loc)
                if t_loc >= 0:
                    prog.disableAttributeArray(t_loc)
                if c_loc >= 0:
                    prog.disableAttributeArray(c_loc)

                prog.release()
                fbo.release()

                cur_tex_id = fbo.texture()
                cur_w, cur_h = pass_w, pass_h
                pass_history.append((cur_tex_id, cur_w, cur_h, spec.alias))

            final_img = fbos[-1].toImage().convertToFormat(QImage.Format.Format_ARGB32)
            return final_img, ""
        except Exception as exc:
            logger.debug("GLSL render failed for %s: %s", path.name, exc)
            return None, "render_error"
        finally:
            for prog in programs:
                del prog
            for fbo in fbos:
                del fbo
            for _name, t in lut_textures:
                t.destroy()
            if orig_tex is not None:
                orig_tex.destroy()
            self._ctx.doneCurrent()


_SHARED_RENDERER: RetroArchGLSLRenderer | None = None


def get_glsl_renderer() -> RetroArchGLSLRenderer:
    global _SHARED_RENDERER
    if _SHARED_RENDERER is None:
        _SHARED_RENDERER = RetroArchGLSLRenderer()
    return _SHARED_RENDERER

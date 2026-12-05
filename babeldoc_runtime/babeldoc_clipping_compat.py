"""Runtime compatibility shim for BabelDOC 0.6.4 native text clipping.

BabelDOC 0.6.4 records clip paths on positioned characters but omits them when
it projects native characters back into the intermediate representation. This
shim is loaded only in the BabelDOC child process and restores the recorded clip
paths in the source event's CTM coordinate system. Other BabelDOC versions are
left untouched until explicitly validated.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import logging

_LOG = logging.getLogger(__name__)
_PATCH_MARKER = "_insitucad_native_text_clip_compat"
_IDENTITY_CTM = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def install() -> bool:
    """Patch BabelDOC 0.6.4's native projector in this process only."""
    try:
        version = importlib.metadata.version("babeldoc")
    except importlib.metadata.PackageNotFoundError:
        return False

    if version != "0.6.4":
        _LOG.info("BabelDOC clipping compatibility shim not applied to version %s", version)
        return False

    try:
        module = importlib.import_module(
            "babeldoc.format.pdf.document_il.frontend.il_creater_active"
        )
        ActiveILCreater = module.ActiveILCreater
    except (ImportError, AttributeError) as exc:
        _LOG.warning("BabelDOC clipping compatibility shim unavailable: %s", exc)
        return False

    if getattr(ActiveILCreater, _PATCH_MARKER, False):
        return True

    original_project = ActiveILCreater.project_native_char
    original_create_graphic_state = ActiveILCreater.create_graphic_state

    def project_native_char(self, char):
        self._insitucad_active_native_char = char
        try:
            return original_project(self, char)
        finally:
            self._insitucad_active_native_char = None

    def create_graphic_state(
        self,
        gs,
        include_clipping=False,
        target_ctm=None,
        clip_paths=None,
        extra_passthrough_instruction=None,
        preserve_extgstate_ctm=False,
    ):
        char = getattr(self, "_insitucad_active_native_char", None)
        if char is not None and not include_clipping:
            recorded_paths = getattr(char, "clip_paths", None)
            if recorded_paths:
                include_clipping = True
                # CharacterRenderUnit emits passthrough instructions before BT/Tm
                # in page-root coordinates (after ctm_for_ops / xobject end op).
                target_ctm = _IDENTITY_CTM
                clip_paths = recorded_paths
        return original_create_graphic_state(
            self,
            gs,
            include_clipping=include_clipping,
            target_ctm=target_ctm,
            clip_paths=clip_paths,
            extra_passthrough_instruction=extra_passthrough_instruction,
            preserve_extgstate_ctm=preserve_extgstate_ctm,
        )

    ActiveILCreater.project_native_char = project_native_char
    ActiveILCreater.create_graphic_state = create_graphic_state
    setattr(ActiveILCreater, _PATCH_MARKER, True)
    _LOG.info("Applied InSituCAD native-text clipping compatibility for BabelDOC %s", version)
    return True

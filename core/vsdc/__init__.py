"""
core/vsdc — Visual Sera DOM Crosshair (VSDC)
============================================
Zero-browser-footprint visual scraping and session assembly subsystem for Project Sera.

Exports are resolved lazily via PEP 562 ``__getattr__`` so importing a lightweight
helper (e.g. ``core.vsdc.vsdc_assembler.get_status_rank`` from ``database``) does not
eagerly pull in ``winrt``, ``PIL``, ``comtypes``, ``numpy``, or ``PySide6``.
"""

import importlib
from typing import Any, Dict, Tuple

_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    "ALL_CROSSHAIRS": (".vsdc_crosshairs", "ALL_CROSSHAIRS"),
    "CROSSHAIRS_BY_ID": (".vsdc_crosshairs", "CROSSHAIRS_BY_ID"),
    "get_crosshair": (".vsdc_crosshairs", "get_crosshair"),
    "ITR_CROSSHAIRS": (".vsdc_crosshairs", "ITR_CROSSHAIRS"),
    "GST_CROSSHAIRS": (".vsdc_crosshairs", "GST_CROSSHAIRS"),
    "CrosshairDefinition": (".vsdc_crosshairs", "CrosshairDefinition"),
    "match_url_crosshair": (".vsdc_crosshairs", "match_url_crosshair"),
    "repair_numeric_ack": (".vsdc_regex", "repair_numeric_ack"),
    "extract_everify_transaction_id": (".vsdc_regex", "extract_everify_transaction_id"),
    "find_ack_candidates": (".vsdc_regex", "find_ack_candidates"),
    "repair_gst_arn": (".vsdc_regex", "repair_gst_arn"),
    "extract_pan": (".vsdc_regex", "extract_pan"),
    "extract_gstin": (".vsdc_regex", "extract_gstin"),
    "extract_assessment_year": (".vsdc_regex", "extract_assessment_year"),
    "extract_filing_type": (".vsdc_regex", "extract_filing_type"),
    "classify_verification_status": (".vsdc_regex", "classify_verification_status"),
    "extract_gst_filing_preference": (".vsdc_regex", "extract_gst_filing_preference"),
    "extract_gst_form_table": (".vsdc_regex", "extract_gst_form_table"),
    "extract_gst_fy": (".vsdc_regex", "extract_gst_fy"),
    "extract_gst_tax_period": (".vsdc_regex", "extract_gst_tax_period"),
    "extract_gst_status": (".vsdc_regex", "extract_gst_status"),
    "format_gst_period_label": (".vsdc_regex", "format_gst_period_label"),
    "resolve_gst_form_type_from_url": (".vsdc_regex", "resolve_gst_form_type_from_url"),
    "extract_gst_filing_date": (".vsdc_regex", "extract_gst_filing_date"),
    "sanitize_visual_name": (".vsdc_name_parser", "sanitize_visual_name"),
    "is_valid_name": (".vsdc_name_parser", "is_valid_name"),
    "is_better_taxpayer_name": (".vsdc_name_parser", "is_better_taxpayer_name"),
    "parse_human_name": (".vsdc_name_parser", "parse_human_name"),
    "extract_name_from_ocr_lines": (".vsdc_name_parser", "extract_name_from_ocr_lines"),
    "extract_composite_form_name": (".vsdc_name_parser", "extract_composite_form_name"),
    "extract_proximity_labeled_names": (".vsdc_name_parser", "extract_proximity_labeled_names"),
    "extract_header_profile_caps_name": (".vsdc_name_parser", "extract_header_profile_caps_name"),
    "extract_gst_welcome_name": (".vsdc_name_parser", "extract_gst_welcome_name"),
    "VSDCOcrEngine": (".vsdc_ocr", "VSDCOcrEngine"),
    "uia_text_available": ("core.capture.uia_text", "is_available"),
    "uia_read_page_text": ("core.capture.uia_text", "read_page_text"),
    "VisualSessionAssembler": (".vsdc_assembler", "VisualSessionAssembler"),
    "VSDCRouter": (".vsdc_router", "VSDCRouter"),
    "VSDCWorker": (".vsdc_worker", "VSDCWorker"),
    "VSDCSessionLogger": (".vsdc_session_logger", "VSDCSessionLogger"),
}

__all__ = [
    "ALL_CROSSHAIRS",
    "CROSSHAIRS_BY_ID",
    "get_crosshair",
    "ITR_CROSSHAIRS",
    "GST_CROSSHAIRS",
    "CrosshairDefinition",
    "match_url_crosshair",
    "repair_numeric_ack",
    "extract_everify_transaction_id",
    "find_ack_candidates",
    "repair_gst_arn",
    "extract_pan",
    "extract_gstin",
    "extract_assessment_year",
    "extract_filing_type",
    "classify_verification_status",
    "extract_gst_filing_preference",
    "extract_gst_form_table",
    "extract_gst_fy",
    "extract_gst_tax_period",
    "extract_gst_status",
    "format_gst_period_label",
    "resolve_gst_form_type_from_url",
    "extract_gst_filing_date",
    "sanitize_visual_name",
    "is_valid_name",
    "is_better_taxpayer_name",
    "parse_human_name",
    "extract_name_from_ocr_lines",
    "extract_composite_form_name",
    "extract_proximity_labeled_names",
    "extract_header_profile_caps_name",
    "VSDCOcrEngine",
    "uia_text_available",
    "uia_read_page_text",
    "VisualSessionAssembler",
    "VSDCRouter",
    "VSDCWorker",
    "VSDCSessionLogger",
]


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    mod = importlib.import_module(mod_name, __name__ if mod_name.startswith(".") else None)
    val = getattr(mod, attr_name)
    globals()[name] = val
    return val


def __dir__():
    return sorted(set(globals()) | set(__all__))

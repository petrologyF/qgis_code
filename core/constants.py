"""Centralized constants and limits for QGIS_code (pure Python, no QGIS import)."""

PIPE_NAME = "qgis_code_remote"
LOG_TAG = "QGIS_code"

DEFAULT_TIMEOUT_SEC = 120
MAX_OUTPUT_CHARS = 16_000
MAX_REQUEST_BYTES = 1_000_000

DEFAULT_PREVIEW_WIDTH = 500
DEFAULT_LAYOUT_DPI = 150
DEFAULT_SUMMARY_MAX_FIELDS = 8
MAX_STATE_FIELDS = 20
MAX_VALIDATION_SAMPLES = 10
DEFAULT_GRADUATED_CLASSES = 5

TASK_FINISHED_TTL_SEC = 3600
TASK_MAX_FINISHED = 100

MAX_MEMORY_CHARS = 8_000
MAX_SKILL_CHARS = 20_000

TEMP_PREFIXES = ("qgis_code_preview_", "qgis_code_layout_", "qgis_code_snap_", "layout_")
TEMP_MAX_AGE_SEC = 86400

COUNTABLE_PROVIDERS = frozenset({"ogr", "memory", "delimitedtext", "spatialite", "virtual"})

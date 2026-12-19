"""Logging helper using QgsMessageLog with graceful fallback when QGIS is unavailable."""
from .constants import LOG_TAG


def log_warning(msg):
    """Log a warning message to QGIS Message Log, falling back to print if unavailable."""
    try:
        from qgis.core import Qgis, QgsMessageLog

        QgsMessageLog.logMessage(str(msg), LOG_TAG, Qgis.MessageLevel.Warning)
    except Exception:  # noqa: BLE001 - fallback when QGIS is unavailable or mocked
        print(f"[{LOG_TAG}] WARNING: {msg}")

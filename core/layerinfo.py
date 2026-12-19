"""Shared layer inspection, summary formatting, and diff helpers."""
from qgis.core import QgsVectorLayer, QgsWkbTypes

from .constants import COUNTABLE_PROVIDERS, MAX_STATE_FIELDS


def fmt_extent(rect):
    """Return [xmin, ymin, xmax, ymax] rounded to 6 decimals, or None if empty."""
    if rect is None or rect.isNull() or rect.isEmpty():
        return None
    return [
        round(rect.xMinimum(), 6),
        round(rect.yMinimum(), 6),
        round(rect.xMaximum(), 6),
        round(rect.yMaximum(), 6),
    ]


def collect_layer_info(layer, node=None, max_fields=MAX_STATE_FIELDS):
    """Return a JSON-serializable metadata dict for a map layer."""
    crs = layer.crs()
    crs_auth = crs.authid() if crs.isValid() else ""
    info = {
        "id": layer.id(),
        "name": layer.name(),
        "type": layer.type().name if hasattr(layer.type(), "name") else str(layer.type()),
        "provider": layer.providerType() if hasattr(layer, "providerType") else "",
        "crs": crs_auth,
        "is_geographic": bool(crs.isValid() and crs.isGeographic()),
        "visible": bool(node.isVisible()) if node is not None else True,
        "extent": fmt_extent(layer.extent()),
        "source": layer.source(),
    }
    if hasattr(layer, "wkbType"):
        info["geometry"] = QgsWkbTypes.displayString(layer.wkbType())
    if hasattr(layer, "fields"):
        fields = list(layer.fields())
        info["fields"] = [f"{f.name()}:{f.typeName()}" for f in fields[:max_fields]]
        if len(fields) > max_fields:
            info["fields_truncated"] = len(fields) - max_fields
    if hasattr(layer, "selectedFeatureCount"):
        info["selected_count"] = layer.selectedFeatureCount()
    if hasattr(layer, "featureCount") and info["provider"] in COUNTABLE_PROVIDERS:
        info["feature_count"] = layer.featureCount()
    return info


def describe_vector_fields(layer, max_fields):
    """Return a compact 'fields=a,b,+N' string for a vector layer."""
    names = [field.name() for field in layer.fields()]
    hidden_count = len(names) - max_fields
    suffix = f",+{hidden_count}" if hidden_count > 0 else ""
    return "fields=" + ",".join(names[:max_fields]) + suffix


def describe_extent(layer):
    """Return an 'extent=...' string for a layer, or '' if empty."""
    e = layer.extent()
    if e is None or e.isNull() or e.isEmpty():
        return ""
    return f"extent={e.xMinimum():.7g},{e.yMinimum():.7g},{e.xMaximum():.7g},{e.yMaximum():.7g}"


def describe_layer(node, max_fields, compact=False):
    """Return one summary line for a layer tree node."""
    layer = node.layer()
    if layer is None:
        return f"{node.name()} | missing"

    parts = [layer.name()]
    if isinstance(layer, QgsVectorLayer):
        parts.append(QgsWkbTypes.displayString(layer.wkbType()))
        if layer.providerType() in COUNTABLE_PROVIDERS:
            parts.append(f"n={layer.featureCount()}")
        if not compact:
            parts.append(describe_vector_fields(layer, max_fields))
    else:
        parts.append(type(layer).__name__.replace("Qgs", "").replace("Layer", ""))
    parts.append(layer.crs().authid())

    if not compact:
        prov = layer.providerType() if hasattr(layer, "providerType") else ""
        if prov:
            parts.append(f"provider={prov}")
        src = layer.source() if hasattr(layer, "source") else ""
        if src:
            parts.append(f"source={src}")
        if hasattr(layer, "isEditable") and layer.isEditable():
            parts.append("editable")
        if hasattr(layer, "subsetString"):
            subset = layer.subsetString()
            if subset:
                parts.append(f"subset={subset}")
        is_web_tiles = prov == "wms"  # covers the world, so its extent says nothing
        if not is_web_tiles:
            ext = describe_extent(layer)
            if ext:
                parts.append(ext)
    if not node.isVisible():
        parts.append("hidden")
    return " | ".join(parts)


def format_layer_summary(lyr, node=None, max_fields=MAX_STATE_FIELDS):
    """Return multi-line detailed summary text for a single layer."""
    info = collect_layer_info(lyr, node=node, max_fields=max_fields)
    info["editable"] = bool(lyr.isEditable()) if hasattr(lyr, "isEditable") else False
    info["subset_string"] = lyr.subsetString() if hasattr(lyr, "subsetString") else ""
    lines = [
        f"layer={info['name']} id={info['id']}",
        f"type={info['type']} provider={info['provider']} crs={info['crs'] or '(none)'}",
        f"source={info['source']}",
        f"editable={info['editable']} visible={info['visible']}",
    ]
    if info.get("geometry"):
        count = info.get("feature_count")
        count_str = f" n={count}" if count is not None else ""
        lines.append(f"geometry={info['geometry']}{count_str}")
    if info["subset_string"]:
        lines.append(f"subset={info['subset_string']}")
    if info.get("extent"):
        lines.append("extent=" + ",".join(str(v) for v in info["extent"]))
    if info.get("fields"):
        extra = f" (+{info['fields_truncated']} more)" if info.get("fields_truncated") else ""
        lines.append("fields=" + ", ".join(info["fields"]) + extra)
    return "\n".join(lines)


def snapshot_layers(project):
    """Capture lightweight per-layer state for project diffing."""
    snap = {}
    for lid, lyr in project.mapLayers().items():
        prov = lyr.providerType() if hasattr(lyr, "providerType") else ""
        count = lyr.featureCount() if hasattr(lyr, "featureCount") and prov in COUNTABLE_PROVIDERS else None
        renderer = lyr.renderer() if hasattr(lyr, "renderer") else None
        renderer_dump = renderer.dump() if renderer is not None and hasattr(renderer, "dump") else ""
        labels_on = lyr.labelsEnabled() if hasattr(lyr, "labelsEnabled") else False
        snap[lid] = (lyr.name(), count, lyr.crs().authid() if lyr.crs().isValid() else "", renderer_dump, labels_on)
    return snap


def format_diff(before, after):
    """Format added/removed/modified layer names between two snapshots."""
    added = [after[k][0] for k in after if k not in before]
    removed = [before[k][0] for k in before if k not in after]
    changed = [after[k][0] for k in after if k in before and after[k] != before[k]]
    parts = []
    if added:
        parts.append("added: " + ", ".join(added))
    if removed:
        parts.append("removed: " + ", ".join(removed))
    if changed:
        parts.append("modified: " + ", ".join(changed))
    return "[Project diff] " + "; ".join(parts) if parts else ""

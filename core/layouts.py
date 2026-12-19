"""Print layout inspection and broken layer-reference checks."""
from qgis.core import (
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsPrintLayout,
    QgsReadWriteContext,
)
from qgis.PyQt.QtXml import QDomDocument


def list_layouts(project):
    """Return print layout names in ``project``."""
    mgr = project.layoutManager()
    if mgr is None:
        return []
    return [lt.name() for lt in mgr.printLayouts()]


def _resolve_layout(project, name):
    mgr = project.layoutManager()
    layout = mgr.layoutByName(name) if mgr is not None else None
    if not isinstance(layout, QgsPrintLayout):
        avail = list_layouts(project)
        avail_str = ", ".join(avail) if avail else "none"
        raise KeyError(f"Layout '{name}' not found. Available: {avail_str}")
    return layout


def _map_pinned_layer_ids(map_item):
    """Return ordered pinned layer IDs from a map item's LayerSet, including missing ones."""
    doc = QDomDocument()
    elem = doc.createElement("LayoutItem")
    doc.appendChild(elem)
    map_item.writeXml(elem, doc, QgsReadWriteContext())
    ids = []
    seen = set()
    layer_sets = elem.elementsByTagName("LayerSet")
    if layer_sets.count() > 0:
        nodes = layer_sets.item(0).toElement().elementsByTagName("Layer")
        for idx in range(nodes.count()):
            lid = nodes.item(idx).toElement().attribute("id")
            if lid and lid not in seen:
                seen.add(lid)
                ids.append(lid)
    for lyr in map_item.layers():
        if lyr is not None:
            lid = lyr.id()
            if lid and lid not in seen:
                seen.add(lid)
                ids.append(lid)
    return ids


def _inspect_map_item(item, project_layers):
    keep_layer_set = bool(item.keepLayerSet())
    follow_theme = ""
    if hasattr(item, "followVisibilityPreset") and item.followVisibilityPreset():
        follow_theme = item.followVisibilityPresetName() or ""
    pinned_ids = _map_pinned_layer_ids(item) if keep_layer_set else []
    layers = []
    missing = []
    for lid in pinned_ids:
        lyr = project_layers.get(lid)
        if lyr is not None:
            layers.append({"id": lid, "name": lyr.name()})
        else:
            missing.append(lid)
    return {
        "id": item.id(),
        "name": item.displayName(),
        "keep_layer_set": keep_layer_set,
        "layers": layers,
        "follow_canvas": not keep_layer_set and not bool(follow_theme),
        "linked_theme": follow_theme,
        "missing": missing,
    }


def _inspect_legend_item(item, project_layers):
    linked = item.linkedMap()
    linked_map = (linked.displayName() or linked.id()) if linked is not None else None
    missing = []
    seen = set()
    model = item.model()
    root = model.rootGroup() if model is not None else None
    if root is not None:
        for node in root.findLayers():
            lid = node.layerId()
            if lid and lid not in project_layers and lid not in seen:
                seen.add(lid)
                missing.append(lid)
    return {
        "id": item.id(),
        "name": item.displayName(),
        "auto_update": bool(item.autoUpdateModel()),
        "linked_map": linked_map,
        "missing": missing,
    }


def layout_info(project, name):
    """Return structured metadata for print layout ``name``."""
    layout = _resolve_layout(project, name)
    project_layers = project.mapLayers()
    maps = []
    legends = []
    missing = []
    seen_missing = set()

    for item in layout.items():
        if isinstance(item, QgsLayoutItemMap):
            entry = _inspect_map_item(item, project_layers)
            maps.append(entry)
            for lid in entry["missing"]:
                if lid not in seen_missing:
                    seen_missing.add(lid)
                    missing.append(lid)
        elif isinstance(item, QgsLayoutItemLegend):
            entry = _inspect_legend_item(item, project_layers)
            legends.append(entry)
            for lid in entry["missing"]:
                if lid not in seen_missing:
                    seen_missing.add(lid)
                    missing.append(lid)

    return {
        "name": layout.name(),
        "maps": maps,
        "legends": legends,
        "missing": missing,
    }


def format_layout_info(info):
    """Format a layout_info() dict into a short human-readable block."""
    lines = [f"Layout: {info['name']}"]
    for m in info["maps"]:
        label = m["name"] or m["id"] or "(unnamed)"
        id_part = f" id={m['id']}" if m["id"] else ""
        parts = [f"keepLayerSet={m['keep_layer_set']}"]
        if m["keep_layer_set"]:
            pinned = ", ".join(f"{l['name']} ({l['id']})" for l in m["layers"]) or "none"
            parts.append(f"layers=[{pinned}]")
        if m["linked_theme"]:
            parts.append(f"theme={m['linked_theme']}")
        else:
            parts.append(f"followCanvas={m['follow_canvas']}")
        lines.append(f"  map '{label}'{id_part}: " + " ".join(parts))
        for lid in m["missing"]:
            lines.append(f"  WARNING: layout '{info['name']}' map '{label}' references missing layer id {lid}")
    for leg in info["legends"]:
        label = leg["name"] or leg["id"] or "(unnamed)"
        id_part = f" id={leg['id']}" if leg["id"] else ""
        linked = leg["linked_map"] or "none"
        lines.append(
            f"  legend '{label}'{id_part}: autoUpdate={leg['auto_update']} linkedMap='{linked}'"
        )
        for lid in leg["missing"]:
            lines.append(f"  WARNING: layout '{info['name']}' legend '{label}' references missing layer id {lid}")
    return "\n".join(lines)


def format_missing_layout_warnings(project):
    """Return WARNING lines for any broken layer references across all print layouts."""
    warnings = []
    for name in list_layouts(project):
        info = layout_info(project, name)
        for m in info["maps"]:
            label = m["name"] or m["id"] or "(unnamed)"
            for lid in m["missing"]:
                warnings.append(
                    f"WARNING: layout '{info['name']}' map '{label}' references missing layer id {lid}"
                )
        for leg in info["legends"]:
            label = leg["name"] or leg["id"] or "(unnamed)"
            for lid in leg["missing"]:
                warnings.append(
                    f"WARNING: layout '{info['name']}' legend '{label}' references missing layer id {lid}"
                )
    return warnings

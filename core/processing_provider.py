"""QGIS Processing provider exposing project inspection and safe downloads."""
import json

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsFeatureSink,
    QgsFileDownloader,
    QgsGeometry,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputNumber,
    QgsProcessingOutputString,
    QgsProcessingFeatureSource,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterString,
    QgsProcessingProvider,
    QgsProject,
    QgsUnitTypes,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QEventLoop, QUrl
from qgis.utils import iface

from .constants import MAX_STATE_FIELDS as _MAX_STATE_FIELDS, MAX_VALIDATION_SAMPLES
from .geoutil import utm_epsg
from .layerinfo import collect_layer_info, fmt_extent as _fmt_extent

# These algorithms must see invalid geometries instead of aborting on them.
_SKIP_VALIDITY = (
    QgsProcessingFeatureSource.Flag.FlagSkipGeometryValidityChecks
    if hasattr(QgsProcessingFeatureSource, "Flag")
    else QgsProcessingFeatureSource.FlagSkipGeometryValidityChecks
)


class ProjectStateAlgorithm(QgsProcessingAlgorithm):
    def name(self):
        return "project_state"

    def displayName(self):
        return "Inspect live project state"

    def createInstance(self):
        return ProjectStateAlgorithm()

    def initAlgorithm(self, config=None):
        self.addOutput(QgsProcessingOutputString("STATE", "Project state JSON"))

    def processAlgorithm(self, parameters, context, feedback):
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        active = iface.activeLayer() if iface is not None else None
        canvas = iface.mapCanvas() if iface is not None else None

        layers = []
        for layer_id, layer in project.mapLayers().items():
            node = root.findLayer(layer_id) if root is not None else None
            layers.append(collect_layer_info(layer, node=node))

        layouts = [lt.name() for lt in project.layoutManager().printLayouts()] if project.layoutManager() else []
        state = {
            "project_path": project.fileName(),
            "is_dirty": project.isDirty(),
            "crs": project.crs().authid() if project.crs().isValid() else "",
            "ellipsoid": project.ellipsoid(),
            "distance_units": QgsUnitTypes.encodeUnit(project.distanceUnits()),
            "area_units": QgsUnitTypes.encodeUnit(project.areaUnits()),
            "active_layer_id": active.id() if active is not None else "",
            "canvas_extent": _fmt_extent(canvas.extent()) if canvas is not None else None,
            "layouts": layouts,
            "layers": layers,
        }
        return {"STATE": json.dumps(state, ensure_ascii=False)}


class DownloadFileAlgorithm(QgsProcessingAlgorithm):
    def name(self):
        return "download_file"

    def displayName(self):
        return "Download file via QGIS network"

    def createInstance(self):
        return DownloadFileAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString("URL", "URL"))
        self.addParameter(QgsProcessingParameterFileDestination("OUTPUT", "Output file"))

    def processAlgorithm(self, parameters, context, feedback):
        url = self.parameterAsString(parameters, "URL", context)
        output = self.parameterAsFileOutput(parameters, "OUTPUT", context)
        loop = QEventLoop()
        errors = []
        downloader = QgsFileDownloader(QUrl(url), output)
        downloader.downloadError.connect(lambda errs: errors.extend(errs))
        downloader.downloadExited.connect(loop.quit)
        feedback.canceled.connect(downloader.cancelDownload)
        loop.exec()
        if errors:
            raise QgsProcessingException("; ".join(errors))
        return {"OUTPUT": output}


class ValidateLayerAlgorithm(QgsProcessingAlgorithm):
    """Report geometry/CRS problems of a vector layer without changing it."""

    _MAX_SAMPLES = MAX_VALIDATION_SAMPLES

    def name(self):
        return "validate_layer"

    def displayName(self):
        return "Validate vector layer (geometry and CRS report)"

    def createInstance(self):
        return ValidateLayerAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", "Input layer", [QgsProcessing.TypeVector]))
        self.addOutput(QgsProcessingOutputString("REPORT", "Validation report JSON"))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, "INPUT", context)
        if source is None:
            raise QgsProcessingException("Input layer could not be read.")
        crs = source.sourceCrs()
        total = max(0, source.featureCount())
        null_geom = empty_geom = invalid = 0
        canceled = False
        samples = []
        for i, feat in enumerate(source.getFeatures(QgsFeatureRequest(), _SKIP_VALIDITY)):
            if feedback.isCanceled():
                canceled = True
                break
            if total:
                feedback.setProgress(100.0 * i / total)
            geom = feat.geometry()
            if geom is None or geom.isNull():
                null_geom += 1
            elif geom.isEmpty():
                empty_geom += 1
            elif not geom.isGeosValid():
                invalid += 1
                if len(samples) < self._MAX_SAMPLES:
                    errs = geom.validateGeometry()
                    samples.append({"fid": feat.id(), "error": errs[0].what() if errs else "invalid geometry"})
        problems = []
        if not crs.isValid():
            problems.append("Layer has no valid CRS.")
        elif crs.isGeographic():
            problems.append(
                "CRS is geographic (degrees): reproject with qgis_code:prepare_metric_layer "
                "before distance/area work."
            )
        if null_geom:
            problems.append(f"{null_geom} features have NULL geometry.")
        if empty_geom:
            problems.append(f"{empty_geom} features have empty geometry.")
        if invalid:
            problems.append(
                f"{invalid} features have invalid geometry: fix with qgis_code:prepare_metric_layer (FIX_GEOMETRIES)."
            )
        if canceled:
            problems.append("Validation was canceled before completing.")
        report = {
            "feature_count": total,
            "geometry": QgsWkbTypes.displayString(source.wkbType()),
            "crs": crs.authid() if crs.isValid() else "",
            "is_geographic": bool(crs.isValid() and crs.isGeographic()),
            "null_geometry": null_geom,
            "empty_geometry": empty_geom,
            "invalid_geometry": invalid,
            "invalid_samples": samples,
            "canceled": canceled,
            "ok": not problems,
            "problems": problems,
        }
        return {"REPORT": json.dumps(report, ensure_ascii=False)}


def _coerce_geometry_type(geom, target_type, want_multi):
    """Convert a repaired geometry to ``target_type`` (and multi-part if ``want_multi``), or return None."""
    if geom is None or geom.isNull() or geom.isEmpty():
        return None
    if QgsWkbTypes.flatType(geom.wkbType()) == QgsWkbTypes.GeometryCollection or geom.type() != target_type:
        parts = [
            p
            for p in geom.asGeometryCollection()
            if p is not None and not p.isNull() and not p.isEmpty() and p.type() == target_type
        ]
        if not parts:
            return None
        if len(parts) == 1:
            geom = parts[0]
        else:
            flat_parts = [
                sub
                for p in parts
                for sub in (p.asGeometryCollection() if p.isMultipart() else [p])
                if sub is not None and not sub.isNull() and not sub.isEmpty()
            ]
            geom = QgsGeometry.collectGeometry(flat_parts)
    if geom is None or geom.isNull() or geom.isEmpty() or geom.type() != target_type:
        return None
    if want_multi and not geom.isMultipart():
        geom.convertToMultiType()
    return geom


class PrepareMetricLayerAlgorithm(QgsProcessingAlgorithm):
    """Copy a layer into a metric CRS (auto UTM when none is given) and optionally repair geometries."""

    def name(self):
        return "prepare_metric_layer"

    def displayName(self):
        return "Prepare metric layer (reproject + fix geometries)"

    def createInstance(self):
        return PrepareMetricLayerAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", "Input layer", [QgsProcessing.TypeVector]))
        self.addParameter(QgsProcessingParameterCrs("TARGET_CRS", "Target CRS (empty = auto UTM)", optional=True))
        self.addParameter(
            QgsProcessingParameterBoolean("FIX_GEOMETRIES", "Repair invalid geometries", defaultValue=True)
        )
        self.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Metric layer"))
        self.addOutput(QgsProcessingOutputString("CRS", "CRS used"))
        self.addOutput(QgsProcessingOutputNumber("SKIPPED_FEATURES", "Skipped features"))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, "INPUT", context)
        if source is None:
            raise QgsProcessingException("Input layer could not be read.")
        src_crs = source.sourceCrs()
        if not src_crs.isValid():
            raise QgsProcessingException("Input layer has no valid CRS; assign one first.")
        target = self.parameterAsCrs(parameters, "TARGET_CRS", context)
        if not target.isValid():
            if src_crs.isGeographic() or src_crs.mapUnits() != QgsUnitTypes.DistanceMeters:
                extent = source.sourceExtent()
                if extent is None or extent.isNull() or extent.isEmpty():
                    raise QgsProcessingException(
                        "Cannot determine auto UTM CRS for an empty layer; specify TARGET_CRS."
                    )
                wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
                to_wgs = QgsCoordinateTransform(src_crs, wgs84, context.transformContext())
                center = to_wgs.transform(extent.center())
                lon = 180.0 if center.x() == 180.0 else ((center.x() + 180.0) % 360.0) - 180.0
                lat = max(-90.0, min(90.0, center.y()))
                target = QgsCoordinateReferenceSystem(f"EPSG:{utm_epsg(lon, lat)}")
            else:
                target = src_crs  # already metric
        fix = self.parameterAsBool(parameters, "FIX_GEOMETRIES", context)
        out_wkb = QgsWkbTypes.multiType(source.wkbType()) if fix else source.wkbType()
        sink, dest_id = self.parameterAsSink(
            parameters, "OUTPUT", context, source.fields(), out_wkb, target
        )
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        xform = QgsCoordinateTransform(src_crs, target, context.transformContext())
        needs_transform = src_crs != target
        target_type = QgsWkbTypes.geometryType(out_wkb)
        want_multi = QgsWkbTypes.isMultiType(out_wkb)
        skipped = 0
        total = max(0, source.featureCount())
        for i, feat in enumerate(source.getFeatures(QgsFeatureRequest(), _SKIP_VALIDITY)):
            if feedback.isCanceled():
                raise QgsProcessingException("Canceled")
            if total:
                feedback.setProgress(100.0 * i / total)
            geom = feat.geometry()
            if geom is not None and not geom.isNull():
                if needs_transform:
                    res = geom.transform(xform)
                    if res != 0:
                        raise QgsProcessingException(f"Failed to transform feature {feat.id()}.")
                if fix and not geom.isEmpty() and not geom.isGeosValid():
                    fixed = geom.makeValid()
                    coerced = _coerce_geometry_type(fixed, target_type, want_multi)
                    if coerced is None:
                        skipped += 1
                        continue
                    geom = coerced
                feat.setGeometry(geom)
            if not sink.addFeature(feat, QgsFeatureSink.FastInsert):
                raise QgsProcessingException(f"Failed to write feature {feat.id()} to output.")
        if skipped:
            feedback.pushWarning(f"Skipped {skipped} feature(s) with no matching geometry after repair.")
        return {"OUTPUT": dest_id, "CRS": target.authid(), "SKIPPED_FEATURES": skipped}


class QgisCodeProcessingProvider(QgsProcessingProvider):
    def id(self):
        return "qgis_code"

    def name(self):
        return "QGIS_code"

    def loadAlgorithms(self):
        self.addAlgorithm(ProjectStateAlgorithm())
        self.addAlgorithm(DownloadFileAlgorithm())
        self.addAlgorithm(ValidateLayerAlgorithm())
        self.addAlgorithm(PrepareMetricLayerAlgorithm())

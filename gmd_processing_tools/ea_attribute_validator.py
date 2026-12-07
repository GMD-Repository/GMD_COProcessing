r"""EA Attribute Validator - checks the attribute fields of loaded EA layers against the correct EA fields.

Compares the attribute fields of every ticked EA layer (GeoPackages loaded in QGIS) with the
correct EA attribute fields coded in EXPECTED_FIELDS below.

Parameters:
  - EA layer(s) to check     tick list of loaded vector layers (Select All)
  - Strict field order       also require the same order as EXPECTED_FIELDS

Result:
  - A scratch layer 'EA Attribute Inconsistencies' with one row per inconsistent field
    (Missing / Extra / Wrong order). Empty when every layer is consistent.
  - A message box: "All layers are consistent" or "Not consistent" with the layer names.

How to run:
  - From the GMD CO Processing panel: select the script and click 'Run'.
  - From the QGIS menu: GMD CO Processing > EA Tools > EA Attribute Validator.

Ported from validate_ea.py (standalone CLI).
"""

# Menu / panel entry (read by the GMD CO Processing plugin)
TOOL_NAME = "EA Attribute Validator"
TOOL_GROUP = "EA Tools"
TOOL_ICON = "icons/ea_tools.svg"

from qgis.core import (
    QgsApplication,
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterMultipleLayers,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtWidgets import QApplication

import processing

# The correct EA attribute fields, in order (edit here if the schema changes)
EXPECTED_FIELDS = [
    "map_uuid", "geocode", "region", "province", "city_mun", "barangay",
    "ean", "name", "code", "hhcount", "bldgcount", "sy", "new_ean",
    "hh_count", "bldg_count", "ea_type", "eacount", "remarks",
]

NON_ATTR_FIELDS = {"fid", "geom", "geometry", "geom_point", "shape", "globalid"}
OUTPUT_NAME = "EA Attribute Inconsistencies"


# ─────────────────── engine (no Qt) ───────────────────

def attribute_fields(layer):
    """Field names of a layer, in order, minus the non-attribute ones."""
    return [f.name() for f in layer.fields() if f.name().lower() not in NON_ATTR_FIELDS]


def compare_fields(found, expected, strict_order=True):
    """List of (field, issue, expected_pos, found_pos) - empty when consistent. Positions are 1-based."""
    issues = []
    exp_pos = {f: i + 1 for i, f in enumerate(expected)}
    fnd_pos = {f: i + 1 for i, f in enumerate(found)}
    for f in expected:
        if f not in fnd_pos:
            issues.append((f, "Missing", exp_pos[f], None))
    for f in found:
        if f not in exp_pos:
            issues.append((f, "Extra", None, fnd_pos[f]))
    if strict_order and not issues and found != list(expected):
        for f in expected:
            if exp_pos[f] != fnd_pos[f]:
                issues.append((f, "Wrong order", exp_pos[f], fnd_pos[f]))
    return issues


def output_fields():
    fields = QgsFields()
    for name, typ, length in (("layer", QVariant.String, 254), ("source", QVariant.String, 254),
                              ("field", QVariant.String, 100), ("issue", QVariant.String, 20),
                              ("expected_pos", QVariant.Int, 0), ("found_pos", QVariant.Int, 0)):
        fields.append(QgsField(name, typ, len=length))
    return fields


# ─────────────────── Processing algorithm ───────────────────

class EAAttributeValidator(QgsProcessingAlgorithm):

    LAYERS = 'LAYERS'
    STRICT_ORDER = 'STRICT_ORDER'
    OUTPUT = 'OUTPUT'

    def __init__(self):
        super().__init__()
        self.bad_layers = []
        self.checked = 0

    def name(self):
        return 'ea_attribute_validator'

    def displayName(self):
        return 'EA Attribute Validator'

    def shortHelpString(self):
        return ("Checks the attribute fields of every ticked EA layer against the correct EA "
                "fields, in order:\n" + ", ".join(EXPECTED_FIELDS) + "\n\n"
                "fid / geom / geometry / geom_point / shape / globalid are ignored.\n\n"
                "A layer is CONSISTENT when it has exactly those fields (and, with Strict field "
                "order ticked, in the same order).\n\n"
                "Output: a scratch layer 'EA Attribute Inconsistencies' with one row per "
                "inconsistent field - layer, source, field, issue (Missing / Extra / Wrong order), "
                "expected_pos, found_pos. It is empty when every layer is consistent.\n\n"
                "When the run ends a message says either that all layers are consistent, or "
                "that they are not consistent and which layers.\n\n"
                "Nothing is edited or moved.")

    def createInstance(self):
        return EAAttributeValidator()

    def flags(self):
        # Fields are read from the loaded layers: run on the main thread.
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterMultipleLayers(
            self.LAYERS, 'EA layer(s) to check', QgsProcessing.TypeVector))
        self.addParameter(QgsProcessingParameterBoolean(
            self.STRICT_ORDER, 'Strict field order (same order as the correct fields)', defaultValue=True))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTPUT, OUTPUT_NAME, QgsProcessing.TypeVector,
            createByDefault=True, defaultValue=QgsProcessing.TEMPORARY_OUTPUT))

    def processAlgorithm(self, parameters, context, feedback):
        layers = self.parameterAsLayerList(parameters, self.LAYERS, context)
        if not layers:
            raise QgsProcessingException("Tick at least one EA layer to check.")
        strict = self.parameterAsBool(parameters, self.STRICT_ORDER, context)

        expected = list(EXPECTED_FIELDS)

        sink, dest_id = self.parameterAsSink(parameters, self.OUTPUT, context, output_fields(),
                                             QgsWkbTypes.NoGeometry, layers[0].crs())
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")

        feedback.pushInfo(f"Expected fields ({len(expected)}): {', '.join(expected)}")
        feedback.pushInfo(f"Strict field order: {strict}")
        feedback.pushInfo("-" * 60)

        self.bad_layers = []
        self.checked = 0
        total = len(layers)
        for i, layer in enumerate(layers, 1):
            if feedback.isCanceled():
                break
            self.checked += 1
            source = layer.source().split("|")[0]
            issues = compare_fields(attribute_fields(layer), expected, strict)
            if issues:
                self.bad_layers.append(layer.name())
                feedback.pushInfo(f"NOT CONSISTENT  {layer.name()}")
                for field, issue, epos, fpos in issues:
                    feedback.pushInfo(f"    {issue:<11} {field}")
                    feat = QgsFeature()
                    feat.setAttributes([layer.name(), source, field, issue, epos, fpos])
                    sink.addFeature(feat, QgsFeatureSink.FastInsert)
            else:
                feedback.pushInfo(f"CONSISTENT      {layer.name()}")
            feedback.setProgress(100.0 * i / total)

        feedback.pushInfo("-" * 60)
        feedback.pushInfo(f"Checked: {self.checked}   Not consistent: {len(self.bad_layers)}")
        return {self.OUTPUT: dest_id, 'NOT_CONSISTENT': len(self.bad_layers)}

    def postProcessAlgorithm(self, context, feedback):
        _show_result(self.checked, self.bad_layers)
        return {}


def _show_result(checked, bad_layers):
    """Pop-up with the result (only when QGIS has a window)."""
    try:
        from qgis.utils import iface
        parent = iface.mainWindow() if iface is not None else None
    except ImportError:
        parent = None
    if parent is None:
        return
    from qgis.PyQt.QtWidgets import QMessageBox
    if not bad_layers:
        QMessageBox.information(parent, "EA Attribute Validator",
                                f"All {checked} layer(s) are consistent with the correct EA fields.\n\n"
                                f"The '{OUTPUT_NAME}' layer is empty.")
    else:
        names = "\n".join(f"  • {n}" for n in bad_layers[:30])
        more = f"\n  … and {len(bad_layers) - 30} more" if len(bad_layers) > 30 else ""
        QMessageBox.warning(parent, "EA Attribute Validator",
                            f"NOT CONSISTENT: {len(bad_layers)} of {checked} layer(s).\n\n"
                            f"{names}{more}\n\n"
                            f"See the '{OUTPUT_NAME}' layer for the inconsistent fields.")


# ─────────────────── entry point ───────────────────

def open_dialog():
    """Open the EA Attribute Validator Processing dialog."""
    try:
        from qgis.utils import iface
        if iface is None or iface.mainWindow() is None:
            print("The EA Attribute Validator dialog requires the QGIS graphical interface.")
            return
    except (ImportError, AttributeError):
        print("The EA Attribute Validator dialog requires the QGIS graphical interface.")
        return

    # Restore the wait cursor set by the GMD CO Processing panel
    try:
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
    except Exception:
        pass

    alg = EAAttributeValidator()
    provider = QgsApplication.processingRegistry().providerById("script")
    if provider is not None:
        alg.setProvider(provider)
    alg.initAlgorithm()
    processing.execAlgorithmDialog(alg)


# When dragged onto QGIS / "Run Script", QGIS itself opens the dialog for the class it finds.
_RUN_BY_QGIS_SCRIPT_RUNNER = "__name__" not in globals()

if __name__ == "__main__" and not _RUN_BY_QGIS_SCRIPT_RUNNER:
    open_dialog()

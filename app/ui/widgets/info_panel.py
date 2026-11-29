"""Panneau « Informations asset » (colonne de droite)."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QLabel, QListWidget, QVBoxLayout, QWidget


class InfoPanel(QWidget):
    FIELDS = [("asset", "Asset"), ("backend", "Backend"), ("run", "Run"), ("triangles", "Triangles"),
              ("vertices", "Sommets"), ("dimensions", "Dimensions"), ("materials", "Matériaux"),
              ("textures", "Textures"), ("uv", "UV"), ("color", "Couleur"), ("pbr", "PBR"),
              ("alpha", "Alpha"), ("size", "Taille fichier"), ("fidelity", "Silhouette / image"), ("score", "Score indicatif"), ("blender", "Blender")]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        title = QLabel("<b>Informations asset</b>")
        lay.addWidget(title)
        form = QFormLayout()
        self.labels: dict[str, QLabel] = {}
        for key, label in self.FIELDS:
            v = QLabel("—")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setWordWrap(True)
            self.labels[key] = v
            form.addRow(label + " :", v)
        lay.addLayout(form)
        lay.addWidget(QLabel("<b>Avertissements</b>"))
        self.warnings = QListWidget()
        self.warnings.setWordWrap(True)
        lay.addWidget(self.warnings, 1)
        self.setMinimumWidth(260)

    def clear(self) -> None:
        for v in self.labels.values():
            v.setText("—")
        self.warnings.clear()

    def display(self, asset: str, backend: str, run: str, report: dict[str, Any] | None, blender: str) -> None:
        self.clear()
        self.labels["asset"].setText(asset)
        self.labels["backend"].setText(backend)
        self.labels["run"].setText(run)
        self.labels["blender"].setText(blender)
        if not report:
            return
        b = report["bounds"]
        uvs = "détectées" if report["has_uvs"] else "absentes"
        color = {"vertex_color": "couleurs de sommets", "texture": "texture", "constant": "constante"}[report["color_source"]]
        alpha = ", ".join(sorted({m["alpha_mode"] for m in report["materials"]})) or "OPAQUE"
        vals = {
            "triangles": f"{report['triangle_count']:,}".replace(",", " "),
            "vertices": f"{report['vertex_count']:,}".replace(",", " "),
            "dimensions": f"{b['x']:.3f} × {b['y']:.3f} × {b['z']:.3f}",
            "materials": str(report["material_count"]), "textures": str(report["texture_count"]),
            "uv": uvs, "color": color, "pbr": report["pbr_status"], "alpha": alpha,
            "size": f"{report['file_size_mb']:.2f} Mo",
            "fidelity": (f"IoU {report['fidelity']['iou']:.3f} (optimisée sur 24 orientations, recadrage et "
                         f"normalisation 160 px)" if report.get("fidelity") else "—"),
            "score": f"{report['quality']['quality_score']}/100 "
                     f"(mesh {report['quality']['scores']['mesh_integrity']}, "
                     f"matériau {report['quality']['scores']['material_completeness']})",
        }
        for k, v in vals.items():
            self.labels[k].setText(v)
        for w in report["warnings"]:
            self.warnings.addItem("• " + w)

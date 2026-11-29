"""Contrôle des opérations du nettoyage conservateur, dans Blender (bpy requis) :
    blender -b --factory-startup --python tests/blender/check_guard.py
Vérifie qu'une opération AUTOMATIQUE qui crée un défaut local est annulée (état restauré), qu'une opération
EXPLICITE est gardée mais signalée, et qu'une baisse du total ne masque pas un défaut nouveau."""
import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app" / "integrations" / "blender" / "templates"))
import l3d_review  # noqa: E402


def touching_cubes():
    """Deux cubes distincts qui se touchent par une face (sommets superposés, aucune arête partagée)."""
    bm = bmesh.new()
    for dx in (0.0, 1.0):
        bmesh.ops.create_cube(bm, size=1.0, matrix=__import__("mathutils").Matrix.Translation((dx, 0, 0)))
    return bm


def merge(b):
    bmesh.ops.remove_doubles(b, verts=b.verts, dist=1e-6)


failures = []
bm = touching_cubes()
ops, report = [], {"warnings": []}
faces0 = len(bm.faces)
bm = l3d_review.run_operation(bm, ops, report, "merge_auto", True, False, {}, merge)
if ops[-1]["status"] != "annulée" or len(bm.verts) != 16 or len(bm.faces) != faces0:
    failures.append(f"automatique : attendu annulée et 16 sommets, obtenu {ops[-1]['status']} / {len(bm.verts)}")
if not report["warnings"]:
    failures.append("automatique : avertissement manquant")

bm2 = touching_cubes()
ops2, report2 = [], {"warnings": []}
bm2 = l3d_review.run_operation(bm2, ops2, report2, "merge_explicite", True, True, {}, merge)
if ops2[-1]["status"] != "exécutée — défauts introduits" or len(bm2.verts) != 12:
    failures.append(f"explicite : attendu appliquée et signalée, obtenu {ops2[-1]['status']} / {len(bm2.verts)}")

# baisse globale qui masquerait un défaut local : supprimer un bord ouvert et en créer un autre ailleurs
bm3 = bmesh.new()
bmesh.ops.create_grid(bm3, x_segments=2, y_segments=2, size=1.0)       # surface ouverte (bords)
bmesh.ops.create_cube(bm3, size=0.5, matrix=__import__("mathutils").Matrix.Translation((3, 0, 0)))
ops3, report3 = [], {"warnings": []}


def swap(b):
    b.faces.ensure_lookup_table()
    grid = [f for f in b.faces if f.calc_center_median().x < 2]
    bmesh.ops.delete(b, geom=grid, context="FACES")                      # retire les bords de la grille
    cube = [f for f in b.faces if f.calc_center_median().x > 2]
    bmesh.ops.delete(b, geom=cube[:1], context="FACES_ONLY")             # ouvre le cube : 4 bords nouveaux


bm3 = l3d_review.run_operation(bm3, ops3, report3, "swap_auto", True, False, {}, swap)
if ops3[-1]["status"] != "annulée":
    failures.append(f"défaut local masqué par la baisse du total : {ops3[-1]}")

print("L3D_TEST", "OK" if not failures else "ÉCHEC " + " | ".join(failures), flush=True)
sys.exit(1 if failures else 0)

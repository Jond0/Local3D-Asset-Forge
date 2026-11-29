"""Grille de structure tirée d'un solide CAO (« Guider TRELLIS.2 par la CAO »)."""
import numpy as np
import trimesh

from app.geometry.structure_grid import GRID_RES, cad_shell_grid, grid_coords, shell_grid, write_grid


def test_frame_and_framing():
    # boîte 1 (x) × 0,5 (y, haut) × 0,25 (z, vers l'observateur) : grille [x, -z, y], plus grande dimension = 64 cases
    box = trimesh.creation.box((1.0, 0.5, 0.25))
    c = grid_coords(np.asarray(box.vertices))
    ext = c.max(0) - c.min(0)
    assert np.allclose(ext, [64, 16, 32])
    assert np.allclose((c.max(0) + c.min(0)) / 2, 32)
    # +z du GLB (face avant) → petits indices de l'axe 1 de la grille
    front = c[np.asarray(box.vertices)[:, 2] > 0][:, 1]
    assert front.max() < 32


def test_shell_not_filled():
    box = trimesh.creation.box((1.0, 0.5, 0.5))
    g = shell_grid(box.vertices, box.faces)
    assert g.shape == (GRID_RES,) * 3 and g.dtype == bool
    assert g[:, 16, 32].any()                       # paroi traversée
    assert not g[32, 32, 32]                        # centre vide : coque seulement
    assert g.sum() < 0.5 * 64 * 32 * 32             # loin d'un volume plein


def test_large_triangles_leave_no_holes():
    # deux triangles géants (un carré) : toutes les cases du plan sont touchées
    v = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], float)
    f = np.array([[0, 1, 2], [0, 2, 3]])
    g = shell_grid(v, f)
    plane = g.any(axis=1)                           # axe 1 = -z : le plan z = 0 est une couche
    assert plane.sum() == 64 * 64


def test_cad_glb_roundtrip(tmp_path):
    box = trimesh.creation.box((1.0, 0.6, 0.1))
    glb = tmp_path / "parts.glb"
    box.export(glb)
    g = cad_shell_grid(glb)
    sha = write_grid(g, tmp_path / "grid.npy")
    assert len(sha) == 64 and np.array_equal(np.load(tmp_path / "grid.npy"), g)

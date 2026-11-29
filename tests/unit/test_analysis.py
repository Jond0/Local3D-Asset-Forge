"""Analyse IA : extraction du JSON et recommandations (sans modèle)."""
from app.services.analysis_service import _extract_json, recommend


def test_extract_json_tolerant():
    text = 'Voici :\n```json\n{"object": "rosace", "symmetry": "radiale", "thin_parts": false,}\n```'
    assert _extract_json(text) == {"object": "rosace", "symmetry": "radiale", "thin_parts": False}


def test_recommend_relief_symmetric():
    r = recommend({"category": "ornement", "form": "relief", "symmetry": "bilaterale",
                   "symmetry_axis": "vertical", "view": "face", "thin_parts": True})
    assert r["preset"] == "ornement_relief"
    assert r["mesh"]["symmetrize"] == "x"
    assert "target_resolution" not in r["params"]
    r = recommend({"category": "statue", "form": "ronde_bosse", "thin_parts": True})
    assert r["preset"] == "organique_sculpture" and r["params"]["target_resolution"] == 1536


def test_recommend_round_object():
    r = recommend({"category": "ornement", "form": "ronde_bosse", "symmetry": "aucune", "view": "trois_quarts",
                   "background": "complexe"})
    assert r["preset"] == "ornement_volutes"
    assert "symmetrize" not in r["mesh"]
    assert any("détourage" in n for n in r["notes"])
    assert recommend({"category": "meuble", "form": "ronde_bosse"})["preset"] == "objet_dur"

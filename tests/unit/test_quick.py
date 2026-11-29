"""Écran Rapide : usages (config/usages.toml) résolus sur les pré-réglages, étapes, recommandation."""
from app.services import preset_service
from app.services.blender_service import load_profiles
from app.services.quick_service import ETAPES, etapes, load_usages, recommend, resolve


def test_usages_references_valides():
    usages, presets, profiles = load_usages(), preset_service.load_presets(), load_profiles()
    assert "batiment" in usages and next(iter(usages)) == "batiment"
    for uid, u in usages.items():
        assert u["preset"] in presets, uid
        r = resolve(uid, usages, presets)
        assert r["blender_profile"] in profiles, uid
        assert r["exports"] and all(e.startswith(".") for e in r["exports"])
        assert u.get("label") and u.get("description") and u.get("duree")


def test_resolve_complete_le_preset():
    usages = {"x": {"label": "X", "preset": "p", "blender_profile": "standard", "image": {"size": 768},
                    "params": {"quality": "élevée"}, "pieces": True, "murs_plans": True}}
    presets = {"p": {"backend": "trellis2", "blender_profile": "jeu_leger", "image": {"size": 1024, "margin": 0.1},
                     "params": {"quality": "standard", "seed": 1}, "mesh": {"poly_budget": 5}}}
    r = resolve("x", usages, presets)
    assert r["backend"] == "trellis2" and r["blender_profile"] == "standard"
    assert r["image"] == {"size": 768, "margin": 0.1}
    assert r["params"] == {"quality": "élevée", "seed": 1} and r["mesh"] == {"poly_budget": 5}
    assert etapes(r) == ["projet", "image", "generation", "blender", "pieces", "murs", "export"]
    assert set(etapes(r)) <= set(ETAPES)
    r["pieces"] = False
    assert "pieces" not in etapes(r) and "murs" not in etapes(r)


def test_recommandation():
    usages = load_usages()
    assert recommend(None, usages) == (None, "")
    assert recommend({"category": "architecture", "form": "ronde_bosse", "object": "maison"}, usages)[0] == "batiment"
    assert recommend({"category": "statue", "form": "relief"}, usages)[0] == "relief"
    assert recommend({"category": "meuble", "form": "ronde_bosse"}, usages)[0] == "jeu"
    assert recommend({"category": "inconnue", "form": "ronde_bosse"}, usages) == (None, "")

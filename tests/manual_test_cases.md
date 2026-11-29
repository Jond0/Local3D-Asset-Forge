# Jeu de tests manuel V1

Collection figée : `tests/fixtures/images/` (+ `manifest.json` avec SHA-256). Ne pas modifier sans versionner.
Exécution rapide d'un cas : `Local3DAssetForge.exe --selftest <image>` puis vérifier la grille.

## Images (§22)

| # | Catégorie | Fichier | Statut |
|---|---|---|---|
| 1 | Objet simple, fond transparent | 01_suzanne_rgba.png (rendu Blender) | ✅ testé 2026-10-01 |
| 2 | Objet organique / multi-couleurs | 02_champignon_rgba.png (rendu Blender) | ✅ testé 2026-10-01 |
| 3 | Statue | à fournir | ☐ |
| 4 | Chaussure / accessoire | à fournir | ☐ |
| 5 | Objet mécanique | à fournir | ☐ |
| 6 | Roche | à fournir | ☐ |
| 7 | Meuble | à fournir | ☐ |
| 8 | Bâtiment simple | à fournir | ☐ |
| 9 | Objet brillant | à fournir | ☐ |
| 10 | Objet translucide | à fournir | ☐ |
| 11 | Objet très fin | à fournir | ☐ |
| 12 | Plusieurs parties | à fournir | ☐ |
| 13 | Image sombre | à fournir | ☐ |
| 14 | Basse résolution | à fournir | ☐ |
| 15 | Fond chargé / objet coupé | à fournir | ☐ |

## Grille par image

- [ ] projet créé · [ ] image copiée dans `source/original` · [ ] workflow sauvegardé (`workflow.api.json`)
- [ ] job démarré · [ ] fichiers récupérés (`raw_native.obj`, `raw.glb`) · [ ] GLB analysé (`mesh_report.json`)
- [ ] Blender importe · [ ] `.blend` sauvegardé · [ ] matériau visible · [ ] couleurs/textures reconnectées
- [ ] logs présents · [ ] en cas d'échec : message compréhensible (cause + action + job_id + log)

## Résultats 2026-10-01 (RTX 4070, ComfyUI 0.38.0, Blender 5.2.1)

| Image | Génération | Triangles | Blender Standard | VJ léger (GLB) | Total |
|---|---|---|---|---|---|
| Suzanne | 6,2 s | 118 356 | ✅ v001 | ✅ 40 000 tri, couleurs OK | 20,3 s (exécutable) |
| Champignon | 10,7 s | 149 468 | ✅ v001 | — | 17,9 s |

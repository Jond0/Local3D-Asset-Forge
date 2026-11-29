# 5. Exporter vers Blender ou l'impression 3D

## Ouvrir dans Blender

Depuis le mode Rapide (« Ouvrir dans Blender ») ou l'étape Blender du parcours complet. Blender 5.2 est détecté
automatiquement ; sinon, indiquez-le dans les Paramètres.

![Paramètres : Blender](img/parametres.png)

## Choisir un format

À l'étape **Export** :

| Format | Pour quoi faire |
|---|---|
| GLB | Jeu, web, visionneuses 3D ; matériau embarqué, textures seulement si elles ont été générées (voir plus bas). |
| FBX | Unreal, Unity, Cinema 4D, 3ds Max, Maya. |
| STL | Impression 3D : géométrie seule, sans couleur. |

![Étape Export](img/export.png)

Les fichiers sont écrits dans `<projet>/exports/<format>/`.

## Couleurs et textures

Par défaut, le modèle est une **forme seule** : géométrie sans couleur, GLB sans texture. C'est le cas en mode
⚡ Rapide et pour les exemples du dépôt. Les textures (couleur / PBR) sont une option du parcours complet : à l'étape
Génération, avec **TRELLIS.2 — Qualité PBR**, cochez « Générer les textures (couleur / PBR) » (environ 1 min de plus
par génération). TripoSR — Rapide donne, lui, des couleurs par sommet. Les profils Blender « Jeu léger » et
« Retopologie quads (précis) » cuisent une normal map (le relief) sur des UV dépliées, jamais la couleur.

## Pour l'impression 3D

1. Au traitement Blender, choisissez le profil « Impression 3D » (maillage fermé).
2. Exportez en STL.
3. Ouvrez le STL dans votre logiciel de découpe (slicer) et vérifiez l'échelle : elle se règle là-bas.

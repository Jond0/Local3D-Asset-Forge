# 2. Première génération avec le mode Rapide

Le mode **⚡ Rapide** est l'écran d'accueil : une photo, un usage, un clic. Comptez 5 à 15 minutes selon l'usage.

![Écran Rapide](img/rapide.png)

## Pas à pas

1. **Choisir une photo.** Un seul objet entier, net, sur fond simple de préférence (voir
   [Bien préparer sa photo](04-bien-preparer-sa-photo.md)). Laissez « Nouveau projet (nommé d'après la photo) ».
2. **Ce que vous voulez en faire.** Dès que ComfyUI est prêt, l'IA regarde la photo et coche l'usage recommandé
   (marqué ★) ; vous pouvez en choisir un autre : bâtiment en pièces, objet pour jeu (low-poly), objet détaillé
   pour rendu, personnage / animal / sculpture, ornement / bas-relief, impression 3D.
3. **Créer mon modèle 3D.** Tout s'enchaîne avec l'avancement étape par étape. « Annuler » est possible à tout moment.

![Résultat d'une génération terminée : le vase en céramique dans la vue 3D](img/resultat-rapide.png)

## Important : libérez la carte graphique

Pendant la création, fermez les jeux et logiciels gourmands en carte graphique. Si une autre application utilise la
carte, la génération peut devenir **3 à 15 fois plus lente**. Vérifiez dans le Gestionnaire des tâches, onglet
Performance › GPU. Voir le [dépannage](../troubleshooting.md).

## À la fin

- **Ouvrir dans Blender** ;
- **Ouvrir le dossier des fichiers** (`<projet>/exports/<format>/`) ;
- **Voir le détail / retoucher** : passe au parcours complet ([tutoriel 3](03-parcours-complet.md)).

Chaque génération est conservée dans le projet comme une « révision » : vous pouvez en refaire d'autres et les comparer.

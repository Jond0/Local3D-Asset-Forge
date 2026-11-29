# 3. Le parcours complet pas à pas

Pour garder la main sur chaque réglage. Les onglets du haut suivent l'ordre : Projet, Image, Génération, Blender,
Export, plus le Journal et les Paramètres.

## 1. Projet

Créez ou ouvrez un projet : un dossier qui regroupe vos images, vos générations et vos exports.

![Étape Projet](img/projet.png)

## 2. Image

Importez votre photo. Vous pouvez détourer (enlever le fond), améliorer le contraste et la netteté, agrandir avec
l'IA ou estimer un relief. Voir [Bien préparer sa photo](04-bien-preparer-sa-photo.md).

![Étape Image](img/image.png)

## 3. Génération

Choisissez un générateur dans la liste et ses réglages (un pré-réglage de départ est proposé), puis **Générer**.
Chaque essai crée une révision (par exemple « révision 3 »). Vous pouvez demander plusieurs essais pour choisir.

![Étape Génération : TRELLIS.2 sélectionné, statuette générée affichée](img/generation.png)

- **Multi-vues** : fournir face, dos et profils donne une forme plus fidèle.
- **Expérimental** : « Séparer en pièces (IA) » et « Guider par la CAO ». SAM 3.1, qui affine les contours des
  pièces, est facultatif et s'installe à la main : [tutoriel 7](07-sam-facultatif.md).

## 4. Blender

Nettoyage du maillage : réparation, simplification, retopologie en quadrilatères, préparation pour le jeu ou
l'impression. L'onglet **Comparer et valider** met côte à côte le brut et la version traitée avant de valider.

![Étape Blender](img/blender.png)

## 5. Export

Choisissez le format (GLB, FBX, STL...) et exportez : les fichiers vont dans `<projet>/exports/<format>/`.

![Étape Export](img/export.png)

## Journal

Le journal liste ce qui a été fait et les erreurs éventuelles ; il sert aussi à un signalement
([tutoriel 6](06-signaler-un-probleme.md)).

![Journal](img/journal.png)

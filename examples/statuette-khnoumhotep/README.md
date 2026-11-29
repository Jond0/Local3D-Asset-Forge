# Statuette de Khnoumhotep

*Cas : Figurine / statuette.*

![Photo de départ, puis deux vues du modèle 3D généré](apercu.png)

À gauche la photo de départ, au centre la vue de face du modèle, à droite sa vue de côté (rendu gris uni, Blender).

## L'objet

Une statuette égyptienne en pierre sombre représentant un scribe assis, photographiée par le Metropolitan Museum of Art sur fond neutre.

## Photo de départ

- Titre : « Statuette of Khnumhotep 01 »
- Auteur : The Metropolitan Museum of Art (Open Access)
- Licence : **CC0** (domaine public)
- Page d'origine : https://commons.wikimedia.org/wiki/File:Statuette_of_Khnumhotep_01.jpg
- Modification : aucune (photo d'origine, 1200 px), simplement ré-encodée en JPEG.

La liste complète des sources est dans [`../SOURCES.md`](../SOURCES.md).

## Réglages utilisés

- Écran **⚡ Rapide**, un nouveau projet créé à partir de la photo.
- Usage proposé par l'application : Personnage, animal, sculpture (identique). Usage choisi : **Personnage, animal, sculpture**. Dans la capture automatique de l'application, la vue 3D était encore vide au moment de la prise ; l'aperçu ci-dessous est donc rendu à partir du GLB.
- Générateur : TRELLIS.2 (préréglage de l'usage « organique »).
- Machine : carte graphique NVIDIA RTX 4070 (12 Go), Blender 5.2, aucun autre programme lourd sur la carte graphique.

## Résultat

- Durée de création (de la photo au fichier exporté) : **10 min 16 s**.
- Taille du modèle : environ **400 000 triangles** (GLB de 16 Mo, sans texture : forme seule, sans couleur).
- Le fichier GLB n'est pas dans ce dépôt (trop lourd) : il est joint à la page des
  [Releases](../../../../releases) sous le nom `statuette-khnoumhotep.glb`.

## Ce qui a bien fonctionné

Visage, perruque, main sur la poitrine et socle sont reconnaissables ; le profil (vue de côté) est cohérent alors que la photo n'en montre que la face.

## Ce qui l'est moins

Le dos et le profil sont inventés par l'IA. L'application signale environ 2000 arêtes non manifold et 100 arêtes de bord (petits trous) : à réparer avant une impression 3D.

Ces résultats sont ceux d'une seule génération : en relançant, l'IA peut donner un résultat un peu différent.

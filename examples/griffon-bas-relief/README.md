# Bas-relief de griffon

*Cas : Ornement / bas-relief.*

![Photo de départ, puis deux vues du modèle 3D généré](apercu.png)

À gauche la photo de départ, au centre la vue de face du modèle, à droite sa vue de côté (rendu gris uni, Blender).

## L'objet

Un bas-relief en pierre sculptée (cathédrale Saint-Dimitri, Vladimir) représentant un griffon : un relief vu de face.

## Photo de départ

- Titre : « Griffin bas-relief on Dmitrievsky Cathedral 2 »
- Auteur : Bulgar CHV
- Licence : **CC0** (domaine public)
- Page d'origine : https://commons.wikimedia.org/wiki/File:Griffin_bas-relief_on_Dmitrievsky_Cathedral_2.jpg
- Modification : aucune (photo d'origine, petite : 514 x 512 px).

La liste complète des sources est dans [`../SOURCES.md`](../SOURCES.md).

## Réglages utilisés

- Écran **⚡ Rapide**, un nouveau projet créé à partir de la photo.
- Usage proposé par l'application : Ornement / bas-relief (identique). Usage choisi : **Ornement / bas-relief**.
- Générateur : Relief depuis l'image (carte de profondeur, sans TRELLIS.2).
- Machine : carte graphique NVIDIA RTX 4070 (12 Go), Blender 5.2, aucun autre programme lourd sur la carte graphique.

## Résultat

- Durée de création (de la photo au fichier exporté) : **1 min 52 s**.
- Taille du modèle : environ **500 000 triangles** (GLB de 12 Mo, sans texture : forme seule, sans couleur). Un fichier STL est aussi produit.
- Le fichier GLB n'est pas dans ce dépôt (trop lourd) : il est joint à la page des
  [Releases](../../../../releases) sous le nom `griffon-bas-relief.glb`.

## Ce qui a bien fonctionné

Le plus rapide des exemples. Les deux animaux, les ailes, la queue et les plis du relief sont bien reproduits, le dos est plat comme attendu pour un relief à mouler.

## Ce qui l'est moins

Le contour est irrégulier en bas (là où le relief rejoint le fond de pierre) et la photo, très petite, limite la finesse des détails. Vu de côté, le relief est mince : c'est normal pour ce mode.

Ces résultats sont ceux d'une seule génération : en relançant, l'IA peut donner un résultat un peu différent.

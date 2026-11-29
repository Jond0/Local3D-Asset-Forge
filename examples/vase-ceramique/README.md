# Vase en céramique

*Cas : Objet manufacturé.*

![Photo de départ, puis deux vues du modèle 3D généré](apercu.png)

À gauche la photo de départ, au centre la vue de face du modèle, à droite sa vue de côté (rendu gris uni, Blender).

## L'objet

Un vase en céramique tournée à glaçure mouchetée, photographié seul sur fond blanc : un cas d'école pour un objet dur et symétrique.

## Photo de départ

- Titre : « Bulb vase Bay Keramik West Germany model nr. 650-21 »
- Auteur : SIryn
- Licence : **CC0** (domaine public)
- Page d'origine : https://commons.wikimedia.org/wiki/File:Bulb_vase_Bay_Keramik_West_Germany_model_nr._650-21.jpg
- Modification : redimensionnée à 1600 px puis ré-encodée en JPEG.

La liste complète des sources est dans [`../SOURCES.md`](../SOURCES.md).

## Réglages utilisés

- Écran **⚡ Rapide**, un nouveau projet créé à partir de la photo.
- Usage proposé par l'application : Objet pour jeu (low-poly). Usage choisi : **Objet détaillé pour rendu**. L'application avait proposé « Objet pour jeu » ; nous avons imposé « rendu » pour garder le maximum de détail.
- Générateur : TRELLIS.2 (préréglage de l'usage « rendu »).
- Machine : carte graphique NVIDIA RTX 4070 (12 Go), Blender 5.2, aucun autre programme lourd sur la carte graphique.

## Résultat

- Durée de création (de la photo au fichier exporté) : **15 min 10 s**.
- Taille du modèle : environ **300 000 triangles** (GLB de 7,4 Mo, sans texture : forme seule, sans couleur).
- Le fichier GLB n'est pas dans ce dépôt (trop lourd) : il est joint à la page des
  [Releases](../../../../releases) sous le nom `vase-ceramique.glb`.

## Ce qui a bien fonctionné

La forme générale est très fidèle : panse, col évasé, pied, symétrie.

## Ce qui l'est moins

Le modèle est visiblement facetté (les pans se voient sur la panse) et la glaçure mouchetée d'origine n'y figure pas : le modèle n'a pas de couleur (GLB sans texture). 445 arêtes non manifold sont signalées par l'application. C'est aussi l'exemple le plus long (15 min) sur la carte utilisée.

Ces résultats sont ceux d'une seule génération : en relançant, l'IA peut donner un résultat un peu différent.

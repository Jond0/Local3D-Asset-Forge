# Statuette de Roma ou Virtus

*Cas : Personnage / sculpture.*

![Photo de départ, puis deux vues du modèle 3D généré](apercu.png)

À gauche la photo de départ, au centre la vue de face du modèle, à droite sa vue de côté (rendu gris uni, Blender).

## L'objet

Une statuette romaine en bronze (musée Getty) représentant Roma ou Virtus, debout, un bras levé, photographiée de face sur fond neutre.

## Photo de départ

- Titre : « Statuette of Roma or Virtus, front - Getty Museum (84.AB.671) »
- Auteur : J. Paul Getty Museum
- Licence : **CC0** (domaine public)
- Page d'origine : https://commons.wikimedia.org/wiki/File:Statuette_of_Roma_or_Virtus,_front_-_Getty_Museum_(84.AB.671).jpg
- Modification : redimensionnée à 1600 px sur le grand côté puis ré-encodée en JPEG.

La liste complète des sources est dans [`../SOURCES.md`](../SOURCES.md).

## Réglages utilisés

- Écran **⚡ Rapide**, un nouveau projet créé à partir de la photo.
- Usage proposé par l'application : Personnage, animal, sculpture (identique). Usage choisi : **Personnage, animal, sculpture**.
- Générateur : TRELLIS.2 (préréglage de l'usage « organique »).
- Machine : carte graphique NVIDIA RTX 4070 (12 Go), Blender 5.2, aucun autre programme lourd sur la carte graphique.

## Résultat

- Durée de création (de la photo au fichier exporté) : **2 min 47 s**.
- Taille du modèle : environ **400 000 triangles** (GLB de 12 Mo, sans texture : forme seule, sans couleur).
- Le fichier GLB n'est pas dans ce dépôt (trop lourd) : il est joint à la page des
  [Releases](../../../../releases) sous le nom `statuette-roma.glb`.

## Ce qui a bien fonctionné

Casque, drapé et pose sont fidèles ; le résultat est rapide pour une pièce aussi fine.

## Ce qui l'est moins

Les parties fines souffrent : la jambe gauche est amincie et cassée vers la cheville, les doigts sont grossiers. L'application signale 544 arêtes non manifold et 102 arêtes de bord.

Ces résultats sont ceux d'une seule génération : en relançant, l'IA peut donner un résultat un peu différent.

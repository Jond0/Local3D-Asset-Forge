# 1. Installer l'application et l'IA

Durée : surtout du téléchargement. L'IA représente environ 25 Go ; comptez de 30 min (fibre rapide) à plus de 2 h
(connexion à ~3 Mo/s). Le téléchargement reprend là où il s'est arrêté. Prévoyez environ 40 Go libres.

## Avant de commencer

Vérifiez la configuration minimum : carte graphique NVIDIA RTX avec 8 Go de mémoire vidéo (12 Go recommandés),
pilote NVIDIA 580 ou plus récent, 16 Go de mémoire vive. L'assistant vérifie tout cela pour vous (voir plus bas).

## Étape 1 : l'installateur

1. Téléchargez `Local3D-Setup-0.12.0.exe` depuis la page « Releases » du dépôt GitHub.
2. Lancez-le. Windows peut afficher un avertissement car le programme n'est pas signé : choisissez « Informations
   complémentaires » puis « Exécuter quand même » si vous faites confiance à la source.
3. L'installation se fait pour votre compte uniquement (pas de droits administrateur).
4. Laissez cochée l'option **Blender 5.2** si vous ne l'avez pas : il est installé via `winget` (environ 400 Mo) et
   Windows peut demander une confirmation.

## Étape 2 : l'installation de l'IA

À la fin, l'assistant « Installer l'IA sur cet ordinateur » s'ouvre. Vous pouvez aussi le rouvrir plus tard :
Paramètres › « Installer / compléter l'IA sur cet ordinateur ».

![Assistant d'installation de l'IA](img/installer-ia.png)

- Le cadre **Matériel** indique si votre ordinateur est suffisant.
- Choisissez le dossier d'installation (par défaut, le disque qui a le plus de place).
- Les composants cochés sont téléchargés depuis leurs sources officielles (Hugging Face, GitHub), avec reprise après
  une coupure et vérification d'intégrité. La base et l'analyse IA de l'image sont obligatoires ; les autres
  (multi-vues, TripoSR) sont facultatifs.
- La licence de chaque composant est indiquée sous son nom. Le bouton **Licences des composants…** affiche le détail,
  sans connexion (fichier `THIRD_PARTY_LICENSES.md`, installé avec l'application).
- Cliquez **Installer** et patientez. Vous pouvez relancer l'assistant à tout moment pour compléter ou réparer.

## Étape 3 : premier lancement

Lancez Local3D Asset Forge. L'écran ⚡ Rapide s'ouvre. En bas à droite, la barre d'état indique si ComfyUI (le moteur
d'IA) est « En ligne » et si Blender est détecté. Au début, ComfyUI peut être « Hors ligne » : l'application le
démarre à la demande (Paramètres › « Démarrer ComfyUI maintenant »).

![Paramètres](img/parametres.png)

![Écran Rapide (ici avec une photo déjà choisie)](img/rapide.png)

Prochaine étape : [première génération](02-premiere-generation-rapide.md).

Un souci ? Voir le [dépannage](../troubleshooting.md).

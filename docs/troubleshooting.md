# Dépannage

## FAQ

**C'est très lent (3 à 15 fois plus lent que d'habitude).** Une autre application utilise sans doute la carte
graphique (un jeu, un autre logiciel 3D, un navigateur avec accélération...). La mémoire vidéo partagée fait déborder
l'IA dans la mémoire système. Ouvrez le Gestionnaire des tâches (Ctrl+Maj+Échap) › Performance › GPU, repérez
l'application qui consomme, fermez-la, puis relancez la génération.

**Comment signaler un problème ?** Aide › Signaler un problème... (voir `docs/tutoriels/06-signaler-un-probleme.md`).

## Tableau des symptômes

| Symptôme | Cause probable | Action |
|---|---|---|
| ComfyUI « Hors ligne » | ComfyUI non lancé ou autre port | Lancer ComfyUI (README) ; vérifier l'adresse dans Paramètres |
| « Configuration incomplète : Nœud TripoSRSampler — absent » | Nœud non installé / ComfyUI non redémarré | `docs/installation.md` §2, redémarrer ComfyUI |
| « Modèle — triposr_model_tf5.ckpt absent » | Checkpoint non converti ou mal placé | `scripts/convert_triposr_ckpt.py` (installation §3) |
| `Error(s) in loading state_dict for TSR` | Checkpoint original utilisé avec transformers ≥ 5 | Utiliser le checkpoint converti `_tf5` |
| Objet gris / informe | Masque non inversé (workflow modifié) ou image non détourée | Garder `InvertMask` ; importer un PNG RGBA détouré |
| Mesh vide | Seuil trop haut | Baisser « Seuil de densité » (ex. 15–20) |
| `CUDA out of memory` | VRAM occupée (Blender/Octane ouverts) | Fermer les applis GPU, baisser la résolution géométrie |
| Couleurs délavées dans un GLB importé à la main | OBJ natif converti sans sRGB→linéaire | Utiliser `raw.glb` produit par l'application |
| Blender « non compatible » | Version < 5.2 sélectionnée | Paramètres → Détecter → choisir 5.2.x |
| Exécutable : `DLL load failed while importing _ssl` | libcrypto d'un autre logiciel embarquée au build | Le `.spec` force les DLL OpenSSL de Python ; reconstruire |
| Générations soudain 2 à 3× plus lentes | VRAM fragmentée après un manque de mémoire | L'application libère la VRAM après un OOM ; sinon redémarrer ComfyUI |
| Multi-vues : objet tourné | Convention d'orientation du générateur | Compensée automatiquement (demi-tour) ; vérifier que gauche / droite ne sont pas inversées |
| Taches noires / fragments avec la carte de hauteur | Displacement réel sur des UV très découpées | Laisser « Displacement réel » décoché (relief en bump), ou retopologie QuadriFlow |
| Premier run lent / accès réseau | Le nœud TripoSR lit `facebook/dino-vitb16/config.json` (Hugging Face) | Normal au premier chargement ; ensuite cache local |

Logs : `<projet>/logs/*.jsonl` ; hors projet : `%APPDATA%\Local3DAssetForge\logs\`. Diagnostic complet :
`Local3DAssetForge.exe --selftest <image.png>`.

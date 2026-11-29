# Installation (Windows, GPU NVIDIA)

> Pas à pas illustré : [tutoriel 1](tutoriels/01-installer.md).

## 0. Installation automatique (recommandée)

`Local3D-Setup-<version>.exe` installe l'application et, au choix, l'IA **sur cet ordinateur** (ComfyUI + modèles,
~25 Go installés par l'application : `Local3DAssetForge.exe --install-ai`) ou l'IA **d'un autre ordinateur**
(Tailscale). Configuration minimum de l'IA locale : carte NVIDIA RTX 8 Go (12 recommandés), pilote ≥ 580,
16 Go de RAM, ~40 Go libres. Durée : de 30 min (fibre rapide) à plus de 2 h (connexion à ~3 Mo/s) ; le téléchargement reprend là où il
s'est arrêté. Sources, tailles et SHA-256 : `app/services/ai_install.py`.
Les sections suivantes décrivent l'installation manuelle (ce que fait l'installateur).

Commandes réellement exécutées pendant le Sprint 0.

## 1. ComfyUI portable

1. Télécharger `ComfyUI_windows_portable_nvidia.7z` (release v0.38.0) depuis
   https://github.com/Comfy-Org/ComfyUI/releases et l'extraire dans `<dossier-ia>\` (7-Zip) →
   `<dossier-ia>\ComfyUI_windows_portable\`.
2. Lancement (sans le `pause` du .bat) :
   ```
   cd <dossier-ia>\ComfyUI_windows_portable
   .\python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --listen 127.0.0.1 --port 8188 --disable-auto-launch
   ```
   L'application peut lancer cette commande elle-même (Paramètres → « Démarrer ComfyUI »).

## 2. Nœud TripoSR

```
cd <dossier-ia>\ComfyUI_windows_portable\ComfyUI\custom_nodes
git clone https://github.com/flowtyone/ComfyUI-Flowty-TripoSR
cd <dossier-ia>\ComfyUI_windows_portable
.\python_embeded\python.exe -m pip install omegaconf trimesh scikit-image imageio
```
Ne **pas** exécuter `pip install -r requirements.txt` du nœud (versions de 2024 qui rétrogradent ComfyUI).

## 3. Modèle TripoSR

```
curl.exe -L -o <dossier-ia>\downloads\triposr_model.ckpt https://huggingface.co/stabilityai/TripoSR/resolve/main/model.ckpt
<dossier-ia>\ComfyUI_windows_portable\python_embeded\python.exe <dossier-du-depot>\scripts\convert_triposr_ckpt.py ^
    <dossier-ia>\downloads\triposr_model.ckpt ^
    <dossier-ia>\ComfyUI_windows_portable\ComfyUI\models\checkpoints\triposr_model_tf5.ckpt
```
SHA-256 attendu de l'original : `429E2C6B22A0923967459DE24D67F05962B235F79CDE6B032AA7ED2FFCD970EE`.
Au premier lancement, le nœud télécharge `config.json` de `facebook/dino-vitb16` (Hugging Face), puis fonctionne hors ligne.

## 3 bis. TRELLIS.2 (PBR, UV) et détourage IA BiRefNet — nœuds natifs ComfyUI ≥ 0.38

Aucun nœud à installer. Modèles (≈ 8,5 Go, licence MIT, sans compte Hugging Face) à placer dans `ComfyUI/models/` :

| Fichier | Dossier | Source |
|---|---|---|
| `trellis_2_int8_convrot.safetensors` (5,0 Go) | `diffusion_models/` | huggingface.co/Comfy-Org/TRELLIS.2 |
| `trellis_2_shape_vae_bf16.safetensors` (1,0 Go) | `vae/` | huggingface.co/Comfy-Org/TRELLIS.2 |
| `trellis_2_texture_vae_bf16.safetensors` (0,9 Go) | `vae/` | huggingface.co/Comfy-Org/TRELLIS.2 |
| `dino_v3_L_naf_fp32.safetensors` (1,2 Go) | `clip_vision/` | huggingface.co/Comfy-Org/Pixal3D (DINOv3 de Meta : licence DINOv3) |
| `birefnet.safetensors` (0,4 Go) | `background_removal/` | huggingface.co/Comfy-Org/BiRefNet |

URL : `https://huggingface.co/<dépôt>/resolve/main/<dossier>/<fichier>`. Mesuré sur RTX 4070 12 Go :
TRELLIS.2 @1024 ≈ 3,5 min (premier run, chargement compris) ; BiRefNet ≈ 4 s.

## 3 ter. Multi-vues et agrandissement IA

| Fichier | Dossier | Source | Licence |
|---|---|---|---|
| `pixal3d_multiview_int8_convrot.safetensors` (5,3 Go) | `diffusion_models/` | huggingface.co/Comfy-Org/Pixal3D | MIT |
| `RealESRGAN_x4plus.pth` (64 Mo) | `upscale_models/` | github.com/xinntao/Real-ESRGAN (release v0.1.0) | BSD-3 |

Mesuré (RTX 4070 12 Go, ComfyUI fraîchement démarré) : TRELLIS.2 @1024 ≈ 2 min à chaud / 3 min 15 à froid ;
@1536 + remaillage 1024 ≈ 3 min 30 ; remaillage 1536 = manque de VRAM ; Pixal3D 4 vues ≈ 5 min à froid.

## 3 quater. Relief depuis l'image

`moge_3_vitl_fp16.safetensors` (706 Mo, MIT) → `ComfyUI/models/geometry_estimation/`
(huggingface.co/Comfy-Org/MoGe, dossier `geometry_estimation`). Dépendance application : `OpenEXR` (lecture
de la profondeur 32 bits). Mesuré : ~10 s par relief 1024 px.

## 3 quinquies. Analyse IA de l'image (optionnelle)

`qwen3vl_4b_fp8_scaled.safetensors` (≈ 5 Go, Apache-2.0) → `ComfyUI/models/text_encoders/`
(huggingface.co/Comfy-Org/Qwen3-VL, dossier `text_encoders`). Nœuds natifs `CLIPLoader` + `TextGenerate`
(ComfyUI récent). Sans ce fichier, le bouton « Analyser l'image » affiche simplement qu'il est indisponible.

## 3 sexies. Mode avancé — supprimé en 0.11

Le dessin des côtés cachés par Flux.2 Klein inventait le dos et déformait les proportions ; il a été retiré. Les fichiers `flux-2-klein-4b-fp8.safetensors` et `flux2-vae.safetensors` déjà téléchargés ne servent plus et peuvent être supprimés (≈ 4,4 Go). Pour le dos : importez une vraie photo, utilisez « Dos = miroir de la face » (objets plats) ou « Dos plat » (Blender).

## 3 septies. Autre ordinateur (portable) — IA de l'ordinateur principal

Installer `Local3D-Setup-<version>.exe` (case « Installer Blender »), puis suivre le guide installé
(menu Démarrer › « Guide : utiliser l'IA de l'ordinateur principal », source `packaging/guide_acces_distant.html`) :
Tailscale sur les deux machines, « Partager » sur l'ordinateur principal, « Sur un autre ordinateur » sur le portable.

## 3 octies. SAM 3.1 (facultatif, installation manuelle)

Poids à accès restreint : jamais téléchargés par l'application. Procédure : [tutoriel 7](tutoriels/07-sam-facultatif.md)
(`sam3.1_multiplex_fp16.safetensors` → `ComfyUI/models/checkpoints/`).

## 4. Application (développement)

```
cd <dossier-du-depot>
uv python install 3.12
uv sync
uv run python -m app
```

## 5. Exécutable

```
uv run pyinstaller packaging\Local3DAssetForge.spec --noconfirm
dist\Local3DAssetForge\Local3DAssetForge.exe
```

## 6. Blender

Blender 5.2.1 est détecté automatiquement (registre, `Program Files\Blender Foundation\Blender *`, PATH).
Un autre chemin peut être choisi dans Paramètres.

# Licences des composants tiers

Local3D Asset Forge est publié sous licence **MIT** (code de l'application uniquement).

**Règle de l'application : aucun poids de modèle n'est redistribué.** L'installateur d'IA
(`app/services/ai_install.py`) télécharge chaque fichier, sur l'ordinateur de l'utilisateur, depuis un hébergement
public gratuit (Hugging Face, GitHub). Un composant n'est conservé que si son usage gratuit est permis (Union
européenne comprise) et si son téléchargement ne demande ni compte ni accès sur demande.

Les fichiers de modèles viennent surtout de ré-hébergements de l'organisation **Comfy-Org** sur Hugging Face
(fichiers reconditionnés pour ComfyUI). Pour chaque composant, on consigne la licence d'origine et celle annoncée par
le ré-hébergement. La licence d'origine fait foi. Vérifié le 2026-11-29 sur les fiches Hugging Face et les dépôts
GitHub cités. Ce document n'est pas un avis juridique.

Verdicts : **retenu** (conforme à la règle), **retenu sous réserve** (conforme, point à surveiller), **optionnel**
(non installé par l'application), **retiré**. Un générateur a été retiré en 0.12.0 : voir « Non inclus » à la fin
de ce document.

## base

Composant obligatoire : ComfyUI, TRELLIS.2, encodeur DINOv3, détourage, estimation du relief, agrandissement,
encodeur de structure. Les éléments sont détaillés ci-dessous.

| Fichier | Origine | Licence d'origine | Ré-hébergement | Verdict |
|---|---|---|---|---|
| TRELLIS.2 (diffusion, VAE de forme, VAE de texture) | [microsoft/TRELLIS.2-4B](https://huggingface.co/microsoft/TRELLIS.2-4B) | MIT | [Comfy-Org/TRELLIS.2](https://huggingface.co/Comfy-Org/TRELLIS.2), MIT, libre d'accès | retenu |
| `dino_v3_L_naf_fp32` (encodeur d'images) | DINOv3 de Meta ([licence](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md)), avec sur-échantillonnage NAF ([valeoai/NAF](https://github.com/valeoai/NAF), code Apache-2.0) | DINOv3 License | [Comfy-Org/Pixal3D](https://huggingface.co/Comfy-Org/Pixal3D) (dossier `clip_vision`), étiqueté MIT, libre d'accès | retenu sous réserve |
| `birefnet` (détourage) | [ZhengPeng7/BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet) | MIT | [Comfy-Org/BiRefNet](https://huggingface.co/Comfy-Org/BiRefNet), MIT, libre d'accès | retenu |
| `moge_3_vitl_fp16` (relief) | [microsoft/MoGe](https://github.com/microsoft/MoGe) | code MIT ; poids [Ruicheng/moge-2-vitl](https://huggingface.co/Ruicheng/moge-2-vitl) en MIT (fiche du modèle de base) | [Comfy-Org/MoGe](https://huggingface.co/Comfy-Org/MoGe), MIT, libre d'accès | retenu |
| `RealESRGAN_x4plus.pth` (agrandissement) | [xinntao/Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN), version v0.1.0 | BSD-3-Clause (dépôt ; la fiche ne précise pas la licence des poids) | téléchargé directement depuis GitHub | retenu |
| `ss_enc_conv3d_16l8_fp16` (encodeur de structure) | [microsoft/TRELLIS-image-large](https://huggingface.co/microsoft/TRELLIS-image-large) | MIT | aucun, directement chez Microsoft | retenu |

**Réserve sur DINOv3.** La licence DINOv3 est propre à Meta. Elle accorde un droit mondial et gratuit d'usage, de
copie et de modification, sans réserve géographique : l'entité contractante est Meta Platforms Ireland Limited pour
l'EEE et la Suisse, donc l'Union européenne n'est pas exclue. Elle interdit les usages contraires aux lois, aux
contrôles à l'exportation, les usages militaires, nucléaires ou d'armement, et la rétro-ingénierie ; elle impose de
joindre la licence en cas de redistribution. Les poids officiels `facebook/dinov3` sont à accès restreint sur Hugging
Face, mais le fichier téléchargé par Local3D vient du ré-hébergement Comfy-Org, libre d'accès, qui l'étiquette MIT
alors qu'il dérive de DINOv3 : l'étiquette du ré-hébergement semble inexacte, et la licence DINOv3 s'applique. Le
fichier n'étant pas redistribué par Local3D, la règle (usage gratuit, UE comprise, sans compte) est satisfaite. Le
risque est la disparition ou le verrouillage du ré-hébergement. Décision finale à confirmer par le propriétaire du
projet.

**ComfyUI.** [Comfy-Org/ComfyUI](https://github.com/Comfy-Org/ComfyUI), GPL-3.0. Archive portable téléchargée par
l'installateur depuis les versions GitHub, non redistribuée. Retenu.

**7-Zip.** [7zr.exe](https://www.7-zip.org/license.txt), utilisé pour extraire l'archive ComfyUI. GNU LGPL 2.1 ou
supérieure, avec des parties BSD et une restriction unRAR ; usage gratuit, y compris en entreprise. Téléchargé depuis
GitHub, non redistribué. Retenu.

## multiview

Pixal3D multi-vues (`pixal3d_multiview_int8_convrot`).

- Origine : [TencentARC/Pixal3D](https://huggingface.co/TencentARC/Pixal3D), licence **MIT**, libre d'accès, aucune
  restriction territoriale annoncée. Les composants tiers (TRELLIS.2, Direct3D-S2, TRELLIS) gardent leurs licences
  d'origine, listées dans un fichier NOTICE du dépôt.
- Ré-hébergement : [Comfy-Org/Pixal3D](https://huggingface.co/Comfy-Org/Pixal3D), MIT, libre d'accès.
- Verdict : **retenu**.

## analysis

Analyse d'image Qwen3-VL 4B (`qwen3vl_4b_fp8_scaled`).

- Origine : Qwen3-VL-4B-Instruct de Qwen (Alibaba), licence **Apache-2.0**.
- Ré-hébergement : [Comfy-Org/Qwen3-VL](https://huggingface.co/Comfy-Org/Qwen3-VL), Apache-2.0, libre d'accès.
- Verdict : **retenu**.

## triposr

TripoSR (aperçu rapide, ancien) : poids et nœud ComfyUI.

- Poids : [stabilityai/TripoSR](https://huggingface.co/stabilityai/TripoSR), **MIT**, libre d'accès (entraîné sur
  un sous-ensemble d'Objaverse, CC-BY).
- Nœud : [flowtyone/ComfyUI-Flowty-TripoSR](https://github.com/flowtyone/ComfyUI-Flowty-TripoSR), **GPL-3.0**,
  téléchargé à une révision figée, non redistribué ; compatible avec ComfyUI (GPL-3.0).
- Verdict : **retenu**.

## Bibliothèques incluses dans l'application

Contrairement aux modèles, ces bibliothèques sont **redistribuées** : l'installateur publié sur la page des Releases
les contient sous forme binaire. Leurs textes de licence sont joints dans le dossier d'installation, sous
`_internal\licenses` : fichiers fournis par chaque paquet, plus les textes GNU LGPL-3.0, GPL-3.0 et LGPL-2.1. Le dépôt
source ne contient que le code de Local3D, et three.js (voir le tableau).

**Qt et PySide6 (LGPL-3.0).** L'interface utilise Qt 6, dont Qt WebEngine, à travers PySide6 et shiboken6 6.11,
sous licence GNU LGPL-3.0, sans modification. Ce sont des bibliothèques partagées, livrées en fichiers séparés : les
DLL Qt et les modules PySide6 (`_internal\PySide6`, `_internal\shiboken6` dans le dossier d'installation) sont
remplaçables par une version compatible, modifiée ou non. Sources : [Qt](https://download.qt.io/official_releases/qt/)
et [Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/). Qt WebEngine inclut Chromium et ses composants,
sous leurs propres licences (BSD et autres) : [licences de Qt WebEngine](https://doc.qt.io/qt-6/qtwebengine-licensing.html).

| Bibliothèque | Rôle | Licence | Lien |
|---|---|---|---|
| PySide6, shiboken6 (Qt 6, dont Qt WebEngine) | interface, visionneuse 3D | LGPL-3.0 (voir ci-dessus) | [doc.qt.io](https://doc.qt.io/qtforpython-6/licenses.html) |
| CadQuery | construction CAO | Apache-2.0 | [github.com/CadQuery/cadquery](https://github.com/CadQuery/cadquery) |
| OCP (`cadquery-ocp`) | liaison Python d'Open CASCADE | Apache-2.0 | [github.com/CadQuery/OCP](https://github.com/CadQuery/OCP) |
| Open CASCADE Technology (OCCT), dans `cadquery-ocp` | noyau géométrique | LGPL-2.1 avec l'exception Open CASCADE | [dev.opencascade.org](https://dev.opencascade.org/resources/licensing) |
| Bibliothèques d'images de `cadquery-ocp` (FreeImage, OpenEXR, libpng, libjpeg, libtiff, libwebp, zlib…) | lecture et écriture d'images | leurs propres licences (FreeImage Public License, BSD, zlib…) | dépôts respectifs |
| VTK | dépendance de CadQuery | BSD-3-Clause | [vtk.org](https://vtk.org/) |
| casadi | dépendance de CadQuery | LGPL-3.0 | [github.com/casadi/casadi](https://github.com/casadi/casadi) |
| NLopt (`nlopt`) | dépendance de CadQuery | MIT ; LGPL-2.1 ou ultérieure pour une partie des algorithmes | [github.com/stevengj/nlopt](https://github.com/stevengj/nlopt) |
| ezdxf | dépendance de CadQuery (DXF) | MIT | [github.com/mozman/ezdxf](https://github.com/mozman/ezdxf) |
| NumPy | calcul | BSD-3-Clause (avec des parties 0BSD, MIT, Zlib, CC0) | [numpy.org](https://numpy.org/) |
| SciPy | calcul | BSD-3-Clause | [scipy.org](https://scipy.org/) |
| scikit-image | traitement d'images | BSD-3-Clause | [scikit-image.org](https://scikit-image.org/) |
| NetworkX | graphes (dépendance) | BSD-3-Clause | [networkx.org](https://networkx.org/) |
| trimesh | maillages | MIT | [github.com/mikedh/trimesh](https://github.com/mikedh/trimesh) |
| Pillow | images | MIT-CMU (HPND) | [python-pillow.org](https://python-pillow.org/) |
| OpenEXR (module Python) | profondeur 32 bits du relief | BSD-3-Clause | [openexr.com](https://openexr.com/) |
| pygltflib | fichiers GLB | MIT | [gitlab.com/dodgyville/pygltflib](https://gitlab.com/dodgyville/pygltflib) |
| httpx, httpcore, idna | ComfyUI, téléchargements | BSD-3-Clause | [python-httpx.org](https://www.python-httpx.org/) |
| h11, anyio | réseau (dépendances) | MIT | [github.com/python-hyper/h11](https://github.com/python-hyper/h11), [github.com/agronholm/anyio](https://github.com/agronholm/anyio) |
| certifi | certificats racine | MPL-2.0 | [github.com/certifi/python-certifi](https://github.com/certifi/python-certifi) |
| websocket-client | suivi de ComfyUI | Apache-2.0 | [github.com/websocket-client/websocket-client](https://github.com/websocket-client/websocket-client) |
| pydantic, pydantic-core | configuration, projets | MIT | [docs.pydantic.dev](https://docs.pydantic.dev/) |
| platformdirs, tomli-w | dossiers, configuration | MIT | [github.com/tox-dev/platformdirs](https://github.com/tox-dev/platformdirs), [github.com/hukkin/tomli-w](https://github.com/hukkin/tomli-w) |
| psutil | mémoire vive | BSD-3-Clause | [github.com/giampaolo/psutil](https://github.com/giampaolo/psutil) |
| nvidia-ml-py (`pynvml`) | carte graphique | BSD | [pypi.org/project/nvidia-ml-py](https://pypi.org/project/nvidia-ml-py/) |
| Autres dépendances : fontTools, PyYAML, marshmallow, dataclasses-json, more-itertools, pyparsing, runtype, setuptools, annotated-types, typing-inspection, typing-inspect, mypy-extensions, lazy-loader, Pygments, packaging, multimethod, typing-extensions | dépendances indirectes | MIT, sauf lazy-loader (BSD-3-Clause), Pygments (BSD-2-Clause), packaging (Apache-2.0 ou BSD-2-Clause), multimethod (Apache-2.0), typing-extensions (PSF-2.0) | textes dans `_internal\licenses` |
| three.js (`app/ui/resources/viewer`) | visionneuse 3D | MIT | [github.com/mrdoob/three.js](https://github.com/mrdoob/three.js) (texte : `LICENSE_three.txt`) |
| Python 3.12 (interpréteur et bibliothèque standard) | exécution | PSF-2.0 | [docs.python.org](https://docs.python.org/3/license.html) |
| Lanceur PyInstaller | démarrage de l'exécutable | GPL-2.0 avec l'exception de PyInstaller (redistribution permise) | [pyinstaller.org](https://pyinstaller.org/en/stable/license.html) |
| Microsoft Visual C++ (VCRUNTIME140, MSVCP140) | bibliothèques d'exécution Windows | licence de redistribution de Microsoft | [learn.microsoft.com](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) |

## Autres éléments

### sam3 (SAM 3.1, optionnel)

Non installé par l'application. Les poids [facebook/sam3.1](https://huggingface.co/facebook/sam3.1) sont à accès
restreint (compte Hugging Face et acceptation des conditions de Meta, licence « other »). Ils ne respectent donc pas
la règle d'installation automatique. Verdict : **optionnel, installation manuelle** par l'utilisateur, sous sa propre
responsabilité.

### blender

Blender est utilisé comme programme externe (modules `bpy`) et non redistribué par Local3D. Licence **GPL-3.0 ou
supérieure** ; usage gratuit, y compris commercial. Verdict : **retenu**.

### Non inclus : licence excluant l'Union européenne

TripoSG (retiré en 0.12.0) et Hunyuan3D ne sont ni inclus ni proposés : le code de TripoSG dérive de HunyuanDiT et Hunyuan3D est un modèle Tencent Hunyuan, tous deux sous une licence Tencent Hunyuan qui ne s'applique pas dans l'Union européenne.

# 7. Installer SAM 3.1 (facultatif)

SAM 3.1 (Meta) détoure les pièces d'un objet sur une image. Il sert à deux fonctions **expérimentales** :
« Séparer en pièces (IA) » (étape Blender, case « Contours SAM 3.1 ») et le générateur « Objet manufacturé —
pièces CAO (angles vifs) » en mode photo. Sans lui, ces fonctions marchent quand même en **mode cadres seuls** :
les contours des pièces sont moins précis.

L'application ne l'installe pas elle-même : ses poids sont à **accès restreint** sur Hugging Face. C'est à vous de
demander l'accès et d'accepter la licence de Meta. Cette installation est facultative et se fait sous votre propre
responsabilité (voir `THIRD_PARTY_LICENSES.md`).

## 1. Demander l'accès

1. Créez un compte gratuit sur <https://huggingface.co> (ou connectez-vous).
2. Ouvrez la page des poids officiels, <https://huggingface.co/facebook/sam3.1>, lisez les conditions (licence SAM
   de Meta) et demandez l'accès. La réponse peut prendre un moment.

## 2. Télécharger le bon fichier

L'application attend exactement ce fichier, au format ComfyUI :

`sam3.1_multiplex_fp16.safetensors` (environ 1,75 Go)

Il est publié dans le dépôt Hugging Face `Comfy-Org/sam3.1` (version reconditionnée pour ComfyUI des poids de
Meta, sous la même licence). Si ce dépôt demande lui aussi un accès, demandez-le de la même façon. Ne renommez pas
le fichier.

## 3. Placer le fichier

Le fichier va dans le dossier de l'IA installée par l'application, celui indiqué dans **Paramètres › Dossier
ComfyUI** (il se termine par `ComfyUI_windows_portable`). Placez-le dans le sous-dossier :

`ComfyUI\models\checkpoints\`

Chemin complet obtenu : `<Dossier ComfyUI>\ComfyUI\models\checkpoints\sam3.1_multiplex_fp16.safetensors`.

Si l'IA tourne sur un autre ordinateur (Paramètres › « Sur un autre ordinateur »), faites cette installation sur
cet autre ordinateur.

## 4. Vérifier

1. Redémarrez ComfyUI : fermez l'application en acceptant d'arrêter ComfyUI, puis relancez-la (ComfyUI redémarre
   tout seul).
2. Ouvrez l'étape **Génération** du parcours complet et choisissez « Objet manufacturé — pièces CAO (angles vifs) ».
3. Dans **Outils**, cliquez **Tester la configuration** : la ligne « SAM 3.1 (mode photo) » doit indiquer
   **présent**. Si elle indique « absent », vérifiez le nom exact du fichier et son dossier.

Avec la case « Contours SAM 3.1 » cochée, « Séparer en pièces (IA) » n'affiche plus l'avertissement « mode
cadres seuls ».

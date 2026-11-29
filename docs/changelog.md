# Changelog

## 0.12.0 — version publique

- **Textes neutres** : plus de référence à une machine ou à un chemin personnels (contrôle `app/core/public_check.py`
  dans les tests). L'accès à distance via Tailscale reste disponible, présenté comme « un autre ordinateur ».
- **Analyse IA incluse** dans l'installation de base (composant `analysis`, Qwen3-VL).
- **Fonctions expérimentales signalées** : « Séparer en pièces (IA) » et « Guider par la CAO » portent la mention
  « Expérimental » et une infobulle (peut échouer ; vos retours aident). Sans SAM 3.1 : mode cadres seuls,
  installation manuelle décrite dans le tutoriel 7 (`docs/tutoriels/07-sam-facultatif.md`), vers lequel
  renvoient les messages de l'application.
- **Premier lancement** : si l'IA n'est pas installée sur cet ordinateur, l'application propose de l'installer ;
  l'installation finie, ComfyUI démarre et les Paramètres affichent la nouvelle configuration (« Démarrer ComfyUI
  maintenant » ne peut plus l'effacer).
- **Dossier de données** : `LOCAL3D_DATA_DIR` regroupe configuration, projets, journaux et dossier de l'IA (un
  avertissement est journalisé s'il est inutilisable).
- **Signaler un problème** (menu Aide) : crée dans `Documents\Local3D` un zip anonymisé (version, matériel,
  journaux ; images du projet seulement si la case est cochée) à joindre soi-même à une Issue GitHub. Chemins,
  noms d'utilisateur et d'ordinateur, adresses du réseau local et de Tailscale sont masqués ; rien n'est envoyé.
- **Licences** : code de l'application sous licence MIT. `THIRD_PARTY_LICENSES.md` consigne la licence de chaque
  modèle téléchargé et des bibliothèques incluses dans l'installateur ; l'assistant d'installation de l'IA affiche
  la licence de chaque composant et le détail (bouton « Licences des composants… ») ; les textes de licence des
  bibliothèques sont joints à l'installation (`_internal\licenses`).
- **Tutoriels et exemples** : 7 tutoriels illustrés (`docs/tutoriels`, dont l'installation facultative de SAM 3.1)
  et 4 exemples réels (`examples/` : photos CC0, réglages, durées, limites ; GLB joints à la Release).
- **Textures** : les textes (usages, préréglages, fiches des générateurs, tutoriels, exemples) disent que le modèle
  est par défaut une forme sans couleur ; les textures PBR restent une option du parcours complet (TRELLIS.2,
  « Générer les textures »).
- **Soutien Buy Me a Coffee** : menu Aide › « Soutenir le projet », fenêtre À propos et README (facultatif, l'application reste gratuite).
- **Générateur par défaut** d'un projet neuf : TRELLIS.2, installé d'office (au lieu de TripoSR, non installé par défaut) ; un projet existant garde son générateur.
- **Cartes de moins de 12 Go** : le conseil de l'application propose de réduire la résolution de TRELLIS.2 ou
  d'utiliser TripoSR — Rapide (composant facultatif de l'installation de l'IA).
- **Générateur « Forme fidèle » retiré** (application, installation de l'IA, installateur) : son code dérive d'un
  modèle publié sous une licence qui ne s'applique pas dans l'Union européenne (détail dans `THIRD_PARTY_LICENSES.md`).
  Un projet qui l'utilisait s'ouvre normalement : ses résultats restent consultables et l'écran Génération propose
  un générateur disponible. Une installation de l'IA déjà faite n'est pas modifiée. Les entrées « Prochainement »
  de la liste des générateurs ne citent plus de modèle sous cette licence.

## 0.11.0 — en cours — formes plus nettes

- **Écran « ⚡ Rapide »** (2026-11-02, ouvert au démarrage) : une photo, un usage, un bouton « Créer mon modèle 3D ».
  L'application enchaîne projet, détourage et préparation, génération, nettoyage Blender, version validée, découpe en
  pièces et murs plans (selon l'usage) puis exports. Six usages (`config/usages.toml`) : Bâtiment en pièces, Objet
  pour jeu, Objet détaillé pour rendu, Personnage / sculpture, Ornement / bas-relief, Impression 3D ; l'analyse IA de
  la photo propose l'usage. Le parcours détaillé (onglets 1 à 5) reste disponible pour retoucher
  (`docs/rapide.md`). Autotest : `--selftest-quick <photo> <dossier_parent> <usage> <captures>`.
- **Murs en grandes faces planes** (2026-11-02, case cochée par défaut de « Séparer en pièces ») : chaque façade d'un
  mur devient un seul polygone plat, le relief des pierres est cuit en normal map, poutres et appuis restent en
  surcouche ; le mur d'origine reste masqué dans le .blend. Maison run_016 : 6 519 faces → 4 + 91.
- **Séparer en pièces : cadres Qwen seuls par défaut** (méthode de la référence de l'utilisateur, plus de fenêtres
  trouvées) ; SAM 3.1 en option (« Contours SAM 3.1 »).

- **Séparer en pièces (IA)** (2026-11-02, étape Blender, onglet « Comparer et valider ») : le CLEAN d'une version
  est découpé en un objet Blender par pièce (toit, mur, porte, fenêtre…), rangé par collection ; .blend et GLB
  `_pieces`, rendus de contrôle colorés. Qwen3-VL nomme les pièces sur la photo et les repère sur 10 vues, SAM 3.1 en
  donne les contours ; rien n'est ajouté ni supprimé. Propositions à vérifier (`docs/pieces_ia.md`, limites connues).
  Autotest : `--selftest-pieces <copie_de_projet> <run> <version> <captures>`.
- **Retopologie quads (QuadriFlow) fiable** (2026-11-02) : un échec de QuadriFlow n'est plus silencieux (il livrait
  le remaillage voxel brut : 1,8 M triangles sur une maison au lieu de 40 000). Calcul dans des Blender séparés avec
  délai de 2 min ; sinon décimation au budget de polygones, avec avertissement dans le rapport.

- **Guider TRELLIS.2 par la CAO** (2026-10-24, proposition validée `docs/plan_guidage_cao_trellis2.md`) :
  - Case **« Guider par la CAO »** dans les réglages de TRELLIS.2 (décochée par défaut) et liste **« Solide CAO »**
    (runs Formes CAO construits du projet, « révision N (run_xxx) ») : la forme suit le solide (proportions,
    profondeur, ouvertures), le relief et la texture suivent la photo.
  - **« Liberté laissée à l'IA »** (réglage avancé) : 0,3 par défaut, de 0,1 à 0,5.
  - Raccourci **« Générer avec TRELLIS.2 (guidé) »** quand le run affiché est un solide construit (après « Construire ») :
    prépare les réglages, ne lance rien.
  - L'application calcule la grille de la coque du solide et l'envoie à ComfyUI comme la photo (local ou distant) ;
    nœuds `local3d_structure` et encodeur MIT de 119 Mo installés avec le composant de base. Traçabilité dans
    `generation.json` (`guidage_cao`). Case décochée : flux envoyé identique octet pour octet à avant.
  - Mesures à l'appui : `docs/research/essai-structure-trellis2.md` (écart au solide 0,47–0,79 % contre 1,3–5,4 % en
    libre). Autotest : `--selftest-guide <copie_de_projet> <run_cad> <captures>`.
- **TRELLIS.2, repli du remaillage** : manque de mémoire au remaillage à 768 (défaut) → nouvel essai à 512 au lieu d'un
  échec (mesuré : téléviseur c5).

- **Formes CAO, suggestions de l'IA et zones à retravailler** (2026-10-20) :
  - **Suggestions IA** : l'IA d'analyse locale (Qwen3-VL 4B) propose les pièces de l'image, objet par objet pour une
    planche de pièces sur fond uni.
  - **+ Zone IA** (rectangle tracé) et **Retravailler (IA)** (autour d'une forme) : l'IA n'examine qu'une zone, en
    2 à 9 s.
  - **Les suggestions sont des formes proposées, au rôle à confirmer**. Leur contour est recalé sur les pixels quand
    c'est possible, sinon la boîte de l'IA est gardée et marquée approximative. Rien n'est validé automatiquement.
  - **Zones IA** avec un état (à vérifier, vérifiée, à retravailler). « Relancer l'IA… » (autre tirage, indication
    facultative) ne remplace que les suggestions intactes de la zone : le reste du travail n'est pas touché.
  - Une demande = une étape d'annulation. Mémoire vidéo rendue à la fermeture. Travail CAO : additions
    (`zones_ia`, origine `ia`), toujours v1.
  - Voir `docs/suggestions_ia.md`. Mesures à l'appui : essais du 2026-10-19 (4B contre 8B, image entière, objet,
    zone).

- **Refonte de l'interface** (branche `feat/ui-refonte`, maquette approuvée le 2026-10-14) : barre d'étapes
  Projet → Image → Génération → Blender → Export, Journal et Paramètres en utilitaires ; panneau latéral
  redimensionnable à sections (essentiel ouvert, avancé replié, valeurs et activation inchangées) ; action
  principale toujours visible (« Générer » n'est plus coupé à 1280 × 720). Génération : étagère à 3 actions +
  menu, « Optimiser » devenu « Essayer des variantes… ». Blender : onglets Inspecter / Traiter / Comparer et
  valider, en-tête run / version / statut / source. Export : contenu réellement détecté (plus de « textures PBR
  incluses » sans texture). Journal : vue d'événements + mode brut. Préréglages : puce compacte et aperçu des
  changements avant application. Workflows, requêtes, `blender_job.json` et exports identiques à 87d50e7
  (instantané de contrat).
- **Pièces CAO, arrondi des arêtes et étape Blender** (2026-10-19) : « Arrondi des arêtes » arrondit désormais les
  arêtes horizontales du dos, de la face avant ET du dessus des reliefs (auparavant seulement le niveau le plus haut et
  le plus bas : avec un relief, la face avant restait vive) ; rayon plafonné à 45 % de la plus petite hauteur
  (épaisseur, relief, creux), signalé ; si OpenCascade refuse l'ensemble, les boucles d'arêtes sont ajoutées une à
  une (jamais à moitié) et les refus sont signalés (run « partiel »). La valeur affichée dans le panneau est celle
  des constructions lancées depuis « Formes CAO… ». Étape Blender « pièces CAO » : faces planes regroupées en
  polygones (dissolution limitée < 1°, `planar_dissolve_deg`) avant le lissage par angle, pour un Biseau manuel libre.
  Limites : congés CAO → GLB bien plus dense, et quelques arêtes « pincées » aux raccords de congés ; congés CAO et
  Biseau Blender sont deux alternatives, à ne pas cumuler.
- **Pièces CAO, GLB retouchable dans Blender** (2026-10-19, suite de la campagne de tests) : GLB à sommets soudés,
  sans doublons ni triangles dégénérés, **sans normales** (un glTF ne garde qu'une normale par sommet et ne porte pas
  d'arêtes vives) : Blender importe un maillage relié, le Biseau s'applique directement ; faces planes exactes,
  surfaces courbes à facettes tant qu'elles ne sont pas lissées par angle (l'étape Blender « pièces CAO » le fait et
  marque les arêtes vives). Limite : faces planes triangulées (le glTF n'a pas de polygones), d'où un biseau bridé
  près des coins arrondis. Ergonomie : libellé d'état remis à « Prêt. » au changement de projet (D1) ; zoom molette
  ancré sous le curseur dans Formes CAO (D3) ; rectangle ajusté avec la largeur sur le côté le plus horizontal, angle
  dans ]−45°, 45°] et orientation affichée (D4).
- **Formes CAO… : parcours « formes simples » intégré** (2026-10-18, depuis le prototype `experiments/formes_simples`,
  gelé) : menu « Formes CAO… » de l'étape Génération (générateur pièces CAO) → *Analyser la photo sélectionnée…*
  (image de l'étape Image : préparation enregistrée ou originale, affichée avec son empreinte ; analysée une fois),
  *Modifier la description du run affiché* (aucune analyse), *Reprendre un travail enregistré…*, *Importer un travail
  du prototype…*. Propositions à vérifier, corrections à la souris (poignées), ajout ellipse / rectangle,
  remplacement par une primitive, symétrique à confirmer, rôles (volume, ouverture, creux, relief, détail, indéterminé),
  validation, exclusion, annuler / rétablir, épaisseurs et calibration B2, ébauche 3D hors run marquée périmée après
  modification, travail enregistrable sans construire (`metadata/cad_travaux/`), construction d'une nouvelle version
  dans un nouveau run (cad_design v3 additif). Construction CAO seulement : rien ne guide TRELLIS.
  Détail : docs/integration_formes_simples.md.
- Diagnostic de la cassette en mode pièces CAO « planche » : docs/diagnostic_cassette_cao.md.
- **Pièces CAO** : la planche lit la source de l'étape Image ; garde-fou de complexité ; opérations ratées signalées ; description `cad_design.json` validée (îlots, imbrications, épaisseur unique, seuils relatifs) ; rejeu sans réanalyse ; fenêtre « Formes CAO… » (exclusions propagées, épaisseurs, calibration, révisions). Détail : docs/plan_cao_evolution.md.

- Stabilisation du nettoyage conservateur : ombrage gardé tel qu'importé ; maillage réécrit seulement s'il a changé
  (un attribut `sharp_edge` était perdu sur TRELLIS.2) ; rapport par opération (demandée / exécutée / ignorée /
  annulée / avertissement) ; vérification « CLEAN identique au RAW » (positions, faces, orientation, attributs,
  lissage, rendus) ; constat des composants fermés internes (nature indéterminée). Bandeau de l'étape Blender :
  constat descriptif au lieu de la recommandation « Réparation organique IA » ; l'analyse ne recommande plus de
  réparation ni de remaillage. Avertissement avant de valider une version avec défauts introduits.
- **Correctif du nettoyage conservateur** : plus aucune soudure automatique (la fusion à 1e-6 créait des
  défauts sur la cassette générée par « Forme fidèle » (générateur retiré en 0.12.0)) ; par défaut : diagnostic complet + suppression de la géométrie sans faces,
  annulée si elle créait un défaut (contrôle par position, opération par opération) ; fusion, dissolution des
  dégénérés et réorientation des faces deviennent des opérations explicites, signalées si elles créent des
  défauts. Réorientation étudiée sur la cassette : 3 448 faces, toutes dans 6 coques internes, rendus identiques.
  Messages de fin précis, sans suggestion destructive ; RAW libellé comme tel dans l'export.
- **Phase 2, premier incrément** : profil Blender « Nettoyage conservateur » (par défaut pour « Forme fidèle » (générateur retiré en 0.12.0)) ; analyses
  avant / après pour tous les profils ; RAW aligné et masqué dans le `.blend` ; comparaison RAW / CLEAN dans le
  viewer et à caméra fixe ; aperçus de contrôle comparables ; rejeter / réhabiliter / revenir à une version ;
  importer un mesh retouché (GLB) comme nouvelle version ; contrat `blender_job.json` 1.1 (sorties vérifiées,
  RAW protégé par empreinte). Détails : docs/plan_phase2_blender.md.
- Bouton « Libérer » du générateur « Forme fidèle » (générateur retiré en 0.12.0) (étape Génération) : libère le modèle gardé en
  mémoire ; refusé pendant une génération.
- Silhouette / image : libellé exact (« IoU optimisée sur 24 orientations, après recadrage et normalisation à
  160 px ») et traces enregistrées par run (`silhouette/`).
- Correction : tolérances relatives du traitement Blender calculées sur des dimensions périmées (taille d'avant
  normalisation).
- **Nouveau générateur « Forme fidèle »** (retiré en 0.12.0, voir cette version), nœud ComfyUI local livré avec
  l'application. Géométrie seule, ≈ 40–50 s, 5,7 Go de VRAM (mesuré sur la cassette, meilleur
  candidat testé sur cet objet ; à juger sur les vôtres). Sortie native conservée telle quelle (`raw_native.glb`,
  `raw.glb` = copie, aucune réduction) ; version simplifiée facultative (`raw_simplified.glb`, journalisée).
  TRELLIS.2 reste disponible, réglages inchangés.
- Installateur de l'IA : composant « Forme fidèle » (3 bibliothèques ajoutées à ComfyUI à versions figées, liste des
  paquets sauvegardée avant, poids vérifiés par SHA-256 ; procédure de retour arrière documentée).
- Feuille de route des phases suivantes : docs/roadmap.md.
- **Bouton « Optimiser… »** (étagère des runs) : essaie des variantes d'un résultat dans un temps choisi (3, 10 ou
  30 min), les note et sélectionne la meilleure (★). Variantes : extractions plus nettes refaites depuis la surface
  IA enregistrée, sans relancer l'IA (26–35 s chacune, mesuré), puis nouvelles seeds. Juge local : silhouette vs
  photo + propreté du maillage ; classement affiché et enregistré (`metadata/optimisation_<run>.json`). Ne rend
  jamais les formes plus arrondies. Le classement des « essais » multiples utilise le même juge.
- TRELLIS.2 / Pixal3D : la surface IA est enregistrée dans la sortie ComfyUI (2 s / 221 Mo à 1024, 6 s / 620 Mo à
  1536 ; les 6 plus récentes gardées ; option « Garder la surface IA »).
- Aide du niveau « brut » corrigée : mesuré sur la cassette, il casse le maillage (10 400 arêtes non-manifold,
  1 264 fragments).
- HoloPart évalué puis écarté (10 min de GPU, pièces non fermées et fragmentées).
- **Remaillage jusqu'à ×48 plus rapide** : l'entrée est réduite à 2 M sommets avant le remaillage. Mesuré sur la
  cassette à 1536 : « très net » 995 s → 21 s, « net » 20 s → 12 s, et l'écart à la forme générée est égal ou
  meilleur (arêtes > 60° : 23 % → 30 %). Détails : [research/remaillage-rapide.md](research/remaillage-rapide.md).
- **Nouveau générateur « Objet manufacturé — pièces CAO (angles vifs) »** (CadQuery / OpenCascade, local, CPU) :
  - *planche de pièces* (vue éclatée, fond uni ou transparent) : une pièce par contour, lignes redressées,
    cercles exacts, perçages ; ~3 s ; mesuré sur une planche Gemini : 12 pièces fermées, 3 164 faces,
    silhouette fidèle à 89 % ;
  - *photo + maillage IA* : coque au contour de la photo, pièces repérées par SAM 3.1 (ComfyUI, mots « objet:nombre »),
    épaisseur et profondeurs mesurées sur le dernier maillage IA du projet ;
  - arêtes vives par défaut (arrondi en option), sortie STEP (CAO éditable) + GLB avec un objet nommé par pièce,
    sommets non fusionnés (angles nets à l'affichage).
- **Blender, profil « Pièces CAO »** : les pièces restent des objets séparés (`OBJ_<asset>_<pièce>`), sans fusion ni
  remaillage ; placement commun, arêtes vives (lissage sous 30°), matériau commun éditable, aperçu, .blend, GLB.
- Formulaire des générateurs : champs texte.
- Mode photo : **orientation déduite du maillage** (24 orientations testées, silhouette la plus proche de la photo) :
  TRELLIS.2 pose un objet plat couché, Pixal3D le tourne ; les pièces sortent debout, face à la caméra. Option
  « Retourner face / dos » pour les objets symétriques. Un matériau par pièce (teinte distincte, éditable).
- Vérifié de bout en bout (services de l'application) : planche → 12 pièces en 3 s, Blender 3,5 s, 12 objets dans le
  .blend et le GLB ; photo → TRELLIS.2 « net » 3 min 11 → CAO mesurée + SAM 3.1 8 s → Blender 3,3 s, 12 pièces.
- **Plus de limite de durée pour la génération** : le « délai max. » (900 s) coupait les générations longues ;
  il est supprimé des Paramètres. L'attente s'arrête seulement si ComfyUI reste injoignable plus de 2 min, si la
  tâche disparaît de sa file (ComfyUI redémarré) ou sur « Annuler ». Testé (génération simulée de 40 min).
- **Estimation du temps refaite** : durée attendue par étape **et par régime de réglages** (résolution, remaillage,
  recollage, textures), médiane des 5 dernières mesures (un run ralenti ne fausse plus tout), étape en cours qui
  s'allonge si elle déborde au lieu de rester bloquée à 95 %. Historique initial tiré des runs déjà faits.
  Mesuré : le remaillage seul va de 15 s (« net », 1024) à 426–1194 s (« très net », 1536).
- **L'auto-test ne modifie plus la configuration** de l'utilisateur (dossier des projets par défaut, projets
  récents) : il les remplaçait par ses propres dossiers de test.
- **Netteté des formes** (TRELLIS.2 et Pixal3D multi-vues) : doux · **net** (défaut) · très net · brut ·
  personnalisé. Cause de l'aspect « fondu » mesurée : le remaillage appliquait 20 passes de lissage (le maximum ;
  l'aide du nœud ComfyUI en conseille 2–3), sans placement QEF des arêtes vives, et lissait toutes les normales.
  Sur l'ornement de test, arêtes > 60° : 2,97 % → 4,84 % en « net » (≈ +15 s), 8,2 % en « brut »
  (≈ +2 min). Détails : [plan_v0.11_ui_nettete.md](plan_v0.11_ui_nettete.md).
- Réglages fins dans « Avancé » (lissage, arêtes vives QEF, recollage à la forme générée, angle des normales),
  appliqués en netteté « personnalisé ». Valeurs effectives dans `generation.json` (`metadata.extraction`) ;
  la netteté figure dans le nom du run (`…_net`).
- Pré-réglages « Ornement » et « Objet dur » en « très net » ; un pré-réglage personnel d'avant 0.11 qui fixait un
  lissage passe en « personnalisé » (son réglage est respecté).
- Auto-test : attend que ComfyUI soit prêt avant de générer (il échouait si l'application venait de le démarrer).
- **Interface inspirée de Material Forge** : thème graphite + accent cyan (palette et feuille de style recopiées,
  aucune dépendance), étapes en onglets en haut, **viewer au centre** avec l'**étagère des runs** dessous
  (vignettes 3D capturées au premier affichage, pastille d'état, netteté, triangles ; détails en infobulle),
  panneau **Réglages / Infos asset** à droite. Projet, Image, Journal et Paramètres gardent toute la largeur.
- **Comparer A/B** : le run affiché reste A, le run cliqué ensuite s'affiche à sa droite (même caméra, même mode
  d'affichage : ombré, argile, fil de fer, normales…).
- Panneau latéral : options longues raccourcies (texte complet en infobulle), formulaires qui passent à la ligne.
- Viewer : cadrage refait quand un modèle a été chargé pendant que la vue était masquée.
- **Viewer : modèles fantômes corrigés.** En sélectionnant ou supprimant des runs rapidement, un modèle texturé
  encore en chargement restait dans la scène, superposé au suivant (« forme intérieure issue d'une autre génération »).
  Seul le dernier chargement demandé est désormais affiché (reproduit : 6 modèles superposés → 1). Défaut antérieur à
  la 0.11 ; les fichiers GLB n'étaient pas touchés.
- **Nouvelle image = nouvel objet** : l'import réinitialise l'analyse IA, les vues générées (mode avancé) et les
  vues gauche / dos / droite. Avant, celles de l'image précédente restaient attachées au projet et pouvaient partir
  en génération multi-vues avec le nouvel objet. Les fichiers restent sur disque.
- **Mode avancé supprimé** (dessin des côtés cachés par Flux.2 Klein) : le dos était inventé et les proportions
  changeaient (cassette de test redessinée presque carrée, vue acceptée à 0,43 de similarité). Retiré de l'écran Image,
  de l'installation de l'IA (−4,4 Go) et du diagnostic distant. Les anciens projets s'ouvrent toujours.
- **Dos = miroir de la face** (Vues supplémentaires) : pour les objets plats dont le dos ressemble à la face
  retournée (cassette, médaille, carte), la vue de dos de Pixal3D multi-vues est la face préparée en miroir. Rien
  n'est inventé ; « Dos plat » (Blender) et l'import d'une vraie photo restent disponibles.

## 0.10.0 — 2026-10-10 — installateur complet, à donner à n'importe qui

- **Installateur** : page « Où tournera l'IA ? » — **sur cet ordinateur** (ComfyUI + modèles), **sur un autre
  ordinateur** (Tailscale + adresse) ou **plus tard**. Choix par défaut selon la carte graphique détectée
  (nvidia-smi) ; IA locale sans la configuration minimum → avertissement détaillé, confirmation demandée.
  L'adresse de l'autre ordinateur n'est plus pré-remplie (installateur distribuable).
- **Installation de l'IA locale** (fin de l'installateur, menu Démarrer, ou Paramètres › « Installer / compléter
  l'IA sur cet ordinateur ») : contrôle du matériel (carte NVIDIA, mémoire vidéo, pilote ≥ 580 pour CUDA 13,
  mémoire vive, place disque), composants à cocher (base 9,8 Go obligatoire ; Pixal3D 5,6 ; analyse Qwen3-VL 5,2 ;
  mode avancé Flux.2 4,4 ; TripoSR 1,7), téléchargement depuis GitHub / Hugging Face **avec reprise** et
  **vérification SHA-256**, extraction de ComfyUI v0.38.0 (7-Zip), nœud TripoSR + dépendances + conversion du
  checkpoint, puis l'application est réglée pour démarrer ce ComfyUI. Relançable pour compléter ou réparer.
- Vérifié en réel : installation complète dans un dossier vierge (6 min 30, fichiers lourds déjà présents),
  puis génération TripoSR et TRELLIS.2 + traitement Blender réussis sur ce ComfyUI.

## 0.9.2 — 2026-10-10 — installateur complet pour le portable

- L'installateur installe tout ce qu'il faut sur un poste sans ComfyUI : application, **Blender 5.2** et
  **Tailscale** (via winget, seulement s'ils manquent), et règle l'application sur **l'IA de l'ordinateur principal**.
- Page « IA de l'ordinateur principal » : adresse pré-remplie l'adresse Tailscale du poste principal (mémorisée pour les mises à jour) ;
  option cochée d'office quand le dossier ComfyUI portable est absent.
- `Local3DAssetForge.exe --use-remote <adresse>` : passe en mode distant sans ouvrir l'interface
  (les autres réglages sont conservés).

## 0.9.1 — 2026-10-10 — projets entre plusieurs PC

- **Ouvrir un projet copié** (Google Drive, zip, clé USB) : `project.json` est aussi cherché dans les
  sous-dossiers (2 niveaux), par ex. `test1-2026…-001\test1\` après extraction d'un zip Google Drive.
- **Création de projet** : test d'écriture réel du dossier parent (« Accès contrôlé aux dossiers » de Windows
  peut bloquer Documents) ; tout refus d'écriture propose un autre dossier au lieu d'échouer.
- Message clair si le nom du projet est vide.

## 0.9.0 — 2026-10-02 — installateur et IA à distance

- **Installateur Windows** `Local3D-Setup-<version>.exe` (Inno Setup, sans droits administrateur) : raccourcis,
  désinstallation (config et projets conservés), installation optionnelle de **Blender 5.2** via winget.
  Construction : `scriptsuild_installer.ps1`.
- **IA sur un autre ordinateur** (Paramètres › « Où tourne l'IA ? ») : le portable utilise le ComfyUI de l'ordinateur principal,
  à la maison comme à l'extérieur via **Tailscale** (réseau privé chiffré). « Tester la connexion » affiche la
  carte graphique distante, la latence et les générateurs disponibles.
- **Partage sécurisé côté ordinateur principal** : ComfyUI écoute sur 127.0.0.1 + l'adresse Tailscale seulement (jamais
  0.0.0.0 : invisible d'Internet et du Wi-Fi) ; règle de pare-feu limitée aux adresses Tailscale (plage privée Tailscale).
- Dossier des projets par défaut `Documents\Local3DProjects` sur une machine sans disque D:.
- Guide « utiliser l'IA de l'ordinateur principal » installé avec l'application (menu Démarrer et Paramètres).

## 0.8.0 — 2026-10-02 — mode avancé : comprendre l'objet et dessiner son dos

- Étape Image, « Compréhension de l'image » : choix entre **Reconnaître la forme** (rapide, 0.7.0) et
  **Avancé** (100 % local) :
  1. **Fiche de l'objet** (Qwen3-VL) : identité, parties, profondeur estimée, description des côtés cachés ;
  2. **Planche de rotation** dessinée par **Flux.2 Klein 4B** (Apache-2.0) à partir de la photo et de la fiche,
     découpée automatiquement (détection des objets dans la planche) ;
  3. **Auto-vérification** : Qwen3-VL dit d'où la caméra regarde chaque vue, et une vue trop semblable à la face
     (copie) est refusée puis refaite avec une autre seed ;
  4. vignettes à valider (« Refaire », « Utiliser »), puis **« Utiliser ces vues »** : copie dans les vues
     supplémentaires et pré-réglage multi-vues (Pixal3D).
- Mesuré (Suzanne, une seule photo) : TRELLIS seul fidélité **72** → face + dos généré **96**, arrière du crâne
  et oreilles corrects. Les profils sont souvent des trois-quarts que Pixal3D prend pour du 90° (côtés déformés) :
  ils sont proposés en option « expérimental », seul le dos est généré par défaut.
- Inutile pour un relief ou un objet plat ajouré (fenêtre : le dos dessiné bouche les jours) : l'analyse
  « forme » oriente vers le relief dans ce cas et suggère le mode avancé pour les objets en ronde-bosse.
- La fiche peut se tromper sur le « dos plat » : rien n'est imposé au traitement Blender.
- Outil de vérification `scripts/render_turntable.py` (rendu Blender face / gauche / dos / droite).

## 0.7.0 — 2026-10-02 — reconnaissance de la forme

- **Score de fidélité de silhouette** (0–100) pour chaque essai : le modèle est projeté (3 axes × 4 rotations ×
  miroir) et comparé au masque de l'image (IoU). Colonne « Fidélité » dans les résultats, avertissement sous 60 %,
  et **classement des essais multiples par fidélité** (2 × fidélité − 0,5 × défauts).
  Mesuré : relief 96, multi-vues 95, fenêtre 94–96 ; ornement TRELLIS 41 (forme réinterprétée).
- **Analyse IA de l'image** (Qwen3-VL 4B, local, Apache-2.0) dans l'étape Image : objet, description, relief ou
  ronde-bosse, symétrie, parties fines, vue, fond, matériau. **« Appliquer la recommandation »** choisit le
  pré-réglage, la résolution (1536 si parties fines) et la symétrie. Analyse enregistrée dans le projet.
- **Symétrisation** dans Blender (garder la moitié droite ou gauche, recopiée en miroir) : liste « Symétrie »
  de l'étape Blender, appliquée après la réparation et avant le remaillage / budget.

## 0.6.0 — 2026-10-02 — précision et budget de polygones

- **Géométrie seule par défaut** (TRELLIS.2 / Pixal3D) : branche texture retirée du workflow
  (passe texture, décodage, UV, cuisson) → à froid 3 min 17 → **1 min 54** (−42 %). Textures activables.
- **Nouveau générateur « Relief depuis l'image »** (MoGe-3 ViT-L, MIT, natif ComfyUI) : profondeur EXR 32 bits,
  1 sommet par pixel (≈ 1 mm pour 1 m à 1024 px), maillage **étanche** face avant + flancs + dos plat, ~10 s.
  Réglages : profondeur du relief, épaisseur du fond, lissage, renforcement du micro-relief, densité.
- **Budget de polygones par profil** : adaptatif (QEM, depuis le maillage HD), voxel fermé + adaptatif, quads
  (QuadriFlow) ; **écart mesuré** au maillage de référence (moyenne / 95 % / max en mm) affiché par version.
  Mesuré : relief 1 M → 40 000 triangles, écart moyen 0,034 mm ; TRELLIS HD 1,6 M → 300 000, 0,016 mm.
- Profils : Standard 300 k, Rendu Blender 800 k, VJ léger 40 k + normal map, Jeu 10 k quads, Retopologie quads
  40 k, Réparation 400 k, nouveaux **Impression 3D** (voxel fermé 400 k) et **Relief fin** (500 k).
- Aucune couleur cuite par défaut (option « Cuire aussi la couleur ») ; la normal map reste disponible.
- Pré-réglage **« Ornement / bas-relief (Relief depuis l'image) »**.

## 0.5.0 — 2026-10-02 — niveau de détail

- **Maillage HD conservé** (TRELLIS.2 : sortie du remaillage avant décimation, ~4 M faces) : Blender y cuit
  normal map et carte de hauteur → le détail n'est plus perdu par la décimation.
- **Haute résolution** mesurée sur RTX 4070 12 Go : 1536 + remaillage 1024 OK (~3 min 30) ; remaillage 1536 =
  manque de VRAM. **Repli automatique** sur des réglages plus légers en cas de manque de VRAM.
- **Plusieurs essais** (seeds consécutives) classés automatiquement (qualité − défauts), meilleur sélectionné ★.
- **Agrandissement IA** de l'image source (Real-ESRGAN ×2 / ×4, BSD-3, alpha conservée) ; avertissement si
  l'objet fait moins de 600 px ; recadrage TRELLIS plus serré dans le pré-réglage Ornement.
- **Décimation QEM** préservant arêtes vives et crêtes (par défaut).
- **Carte de hauteur** cuite depuis le maillage HD (Geometry Nodes : distance signée) : relief d'ombrage par
  défaut ; **displacement réel** optionnel (UV propres requises, retopologie quads).
- **Projection de l'image source** sur la face avant avec réglages d'alignement des UV (décalage, échelle,
  angle, intensité) — option, utile quand la photo et le modèle se superposent bien.
- **Dos plat** (case à cocher + profondeur) : coupe l'arrière inventé et le ferme par un plan (reliefs muraux).
- **Multi-vues** : nouveau générateur « Pixal3D multi-vues » (MIT, natif ComfyUI) conditionné par face +
  gauche / dos / droite (vues importées dans l'étape Image).
- **Export « modèle seul »** : géométrie sans matériaux, textures ni couleurs (caméras et lumières jamais exportées).

## 0.4.0 — 2026-10-01

- **Avancement réel** de la génération : pourcentage, étape en cours (Structure, Forme, Détails, Texture, UV,
  Cuisson…), temps écoulé et restant estimé. Les durées de chaque étape sont mesurées à chaque run et affinent
  l'estimation suivante (`timings.json` dans le run et dans %APPDATA%).
- Étapes **Génération** et **Résultats** fusionnées (réglages + avancement | runs, aperçu 3D au-dessus).
- **Optimisation mesurée** (RTX 4070, TRELLIS.2, même image) : 4 min 30 → **1 min 39** :
  modèles gardés en VRAM entre générations (libération seulement avant une cuisson Blender),
  cuisson de l'occlusion ambiante optionnelle (désactivée, −22 s), relance identique servie par le cache ComfyUI.
- **Export libre** : source (génération brute ou version Blender validée) + extension : .glb, .gltf, .fbx, .obj,
  .usdz, .stl, .ply ; textures copiées / embarquées ; historique des fichiers exportés.
- Interface : thème sombre unifié (accent bleu), boutons principaux, onglets, barre de progression, navigation.

## 0.3.0 — 2026-10-01

- **Pré-réglages** (barre au-dessus des étapes) : image + générateur + profil Blender + options maillage en un clic,
  avec conseils pour l'image source ; 7 fournis (essai rapide, TripoSR qualité, ornement / volutes fines,
  sculpture organique, objet dur, décor VJ, asset de jeu) + pré-réglages personnels enregistrables.
- **Profil « Réparation organique IA »** : copies `OBJ_<asset>_RAW` et `_CLEAN_vNNN` (+ `_REMESH_vNNN`), fusion par
  distance très faible, suppression des arêtes/sommets isolés et faces dégénérées, découpe optionnelle des lambeaux
  non-manifold, bouchage, normales vers l'extérieur, rapport avant / après / final. « Préserver couleurs et UV »
  interdit le remaillage ; sinon couleurs reprojetées (transfert ou cuisson automatique).
- **Diagnostic topologique** dans le rapport de mesh : arêtes non-manifold, bords, faces dégénérées, minceur,
  score de défauts 0–100 et recommandation (jamais de remaillage automatique).
- Voxel remesh + décimation appliquée sur la copie REMESH avant UV / cuisson.
- Viewer : mode « Orientation des faces » (bleu / rouge) et option « Faces arrière ».
- Runs nommés d'après leurs réglages (`run_003_res256_thr25`, `run_009_seed42_r1024_standard_f200k`).
- Export du GLB nettoyé réservé aux versions **validées** (étape Blender).
- TRELLIS.2 : lissage du remaillage et suppression des coques internes réglables.
- **Correctif important** : la suppression des petits éléments recolle d'abord les coutures UV de l'import glTF
  (sinon des morceaux de surface étaient supprimés → trous, surtout avec TRELLIS.2).

## 0.2.0 — 2026-10-01

- Correctif : bouton « Générer » resté grisé après import d'une image.
- Image : réglages complets (détourage fond uni / **BiRefNet IA local** / aucun, tolérance, seuil, bord, trous,
  plus grand objet, zone d'intérêt tracée à la souris, marge, rotation libre, miroir, contraste auto, luminosité,
  contraste, saturation, gamma, netteté, débruitage, taille, fond) ; aperçu en direct ; réglages enregistrés
  dans project.json et `<image>.prep.json`.
- Nouveau backend **TRELLIS.2 — Qualité PBR** (natif ComfyUI, MIT) : UV + base color/metallic/roughness/normal/AO, seed.
- Blender : remaillage voxel / **QuadriFlow**, bouchage des trous, lissage, **UV Smart Project**, **cuisson Cycles GPU**
  (basecolor + normal map high-poly → low-poly), mesh IA d'origine conservé ; profil « Retopologie + textures ».
- Étude : docs/etat_de_l_art.md.

## 0.1.0 — 2026-10-01 (version de test)

- Sprint 0 : ComfyUI v0.38.0 portable, TripoSR (checkpoint converti transformers 5), workflow API validé.
- Projets portables versionnés (`run_NNN`, `vNNN`), écriture atomique, reprise après fermeture.
- Import / contrôle / préparation d'image (couverture, alpha, flou, sombre, coupé, multi-objets).
- Backend TripoSR via ComfyUI (HTTP + WebSocket, repli /history), annulation, délai max, erreurs typées.
- Conversion OBJ → GLB (couleurs sRGB → linéaire), analyse GLB + score indicatif mesurable.
- Blender 5.2.1 headless : nettoyage, normalisation, décimation non destructive, matériau Cycles/Eevee
  (Color Attribute → NG_PBR), scène d'aperçu, rendu, `.blend` + GLB nettoyé, 5 profils.
- Interface PySide6 FR : 7 étapes + paramètres, viewer three.js hors ligne, statuts ComfyUI/Blender/GPU, logs en direct.
- Exécutable PyInstaller (onedir) + auto-test `--selftest`.
- Hors V1 : modèles sous licence excluant l'UE, autres backends, Octane, text-to-3D, FBX/OBJ.

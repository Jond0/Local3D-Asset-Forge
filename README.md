# Local3D Asset Forge

**Transformez une photo en modèle 3D, gratuitement et sur votre propre ordinateur.**
Local3D Asset Forge est une application Windows qui génère un modèle 3D à partir d'une photo (ou de plusieurs),
le nettoie avec Blender et l'exporte pour le jeu vidéo, le rendu ou l'impression 3D. Tout tourne en local :
aucun abonnement, aucun service payant, aucune photo envoyée sur Internet.

Cette version est une **préversion publique** : elle est faite pour être essayée, et vos retours sont précieux
(voir « Donner son avis »).

## De la photo au modèle 3D

Quatre exemples réels, réalisés avec le mode ⚡ Rapide à partir de photos du domaine public (CC0) : à gauche la photo
de départ, à droite le résultat (photo, vue de face et vue de côté du modèle 3D obtenu).

<table>
  <tr><th>Photo de départ</th><th>Résultat</th></tr>
  <tr>
    <td align="center"><a href="examples/vase-ceramique/"><img src="examples/vase-ceramique/source.jpg" width="220" alt="Photo d'un vase en céramique"></a><br>Vase en céramique</td>
    <td align="center"><a href="examples/vase-ceramique/"><img src="examples/vase-ceramique/apercu.png" width="520" alt="Le vase en céramique, modèle 3D généré"></a></td>
  </tr>
  <tr>
    <td align="center"><a href="examples/statuette-roma/"><img src="examples/statuette-roma/source.jpg" width="220" alt="Photo d'une statuette de Roma ou Virtus"></a><br>Statuette de Roma ou Virtus</td>
    <td align="center"><a href="examples/statuette-roma/"><img src="examples/statuette-roma/apercu.png" width="520" alt="La statuette de Roma ou Virtus, modèle 3D généré"></a></td>
  </tr>
  <tr>
    <td align="center"><a href="examples/statuette-khnoumhotep/"><img src="examples/statuette-khnoumhotep/source.jpg" width="220" alt="Photo d'une statuette de Khnoumhotep"></a><br>Statuette de Khnoumhotep</td>
    <td align="center"><a href="examples/statuette-khnoumhotep/"><img src="examples/statuette-khnoumhotep/apercu.png" width="520" alt="La statuette de Khnoumhotep, modèle 3D généré"></a></td>
  </tr>
  <tr>
    <td align="center"><a href="examples/griffon-bas-relief/"><img src="examples/griffon-bas-relief/source.jpg" width="220" alt="Photo d'un bas-relief de griffon"></a><br>Bas-relief de griffon</td>
    <td align="center"><a href="examples/griffon-bas-relief/"><img src="examples/griffon-bas-relief/apercu.png" width="520" alt="Le bas-relief de griffon, modèle 3D généré"></a></td>
  </tr>
</table>

Réglages, durée et limites de chaque exemple : voir [`examples/`](examples/).

## L'interface en images

<table>
  <tr>
    <td width="50%" align="center"><img src="docs/tutoriels/img/rapide.png" alt="Écran Rapide"><br><sub>⚡ Rapide : une photo, un usage, un clic.</sub></td>
    <td width="50%" align="center"><img src="docs/tutoriels/img/resultat-rapide.png" alt="Résultat dans l'écran Rapide"><br><sub>Le modèle terminé s'affiche en 3D, avec ses fichiers.</sub></td>
  </tr>
  <tr>
    <td width="50%" align="center"><img src="docs/tutoriels/img/generation.png" alt="Étape Génération"><br><sub>Génération : TRELLIS.2 et ses réglages.</sub></td>
    <td width="50%" align="center"><img src="docs/tutoriels/img/blender.png" alt="Étape Blender, Comparer et valider"><br><sub>Blender : « Comparer et valider » les versions.</sub></td>
  </tr>
  <tr>
    <td width="50%" align="center"><img src="docs/tutoriels/img/export.png" alt="Étape Export"><br><sub>Export : GLB, FBX ou STL, fichiers produits.</sub></td>
    <td width="50%" align="center"><img src="docs/tutoriels/img/image.png" alt="Étape Image"><br><sub>Image : détourage et préparation de la photo.</sub></td>
  </tr>
</table>

## À quoi ça sert

- créer un objet 3D à partir d'une photo, sans connaître la 3D : mode **⚡ Rapide** (une photo, un usage, un clic) ;
- garder la main avec le parcours complet : Projet, Image, Génération, Blender, Export, Journal ;
- comparer plusieurs essais côte à côte et choisir le meilleur (« Comparer et valider ») ;
- exporter en GLB, FBX ou STL, ou ouvrir le résultat dans Blender.

Par défaut, le modèle obtenu est une **forme sans couleur** (géométrie seule, GLB sans texture), comme dans les
exemples ci-dessus. Les textures (couleur / PBR) sont une option du parcours complet : étape Génération,
TRELLIS.2, case « Générer les textures (couleur / PBR) ».

Fonctions **expérimentales** (signalées comme telles dans l'application) : « Séparer en pièces (IA) » et
« Guider par la CAO ». Elles peuvent donner des résultats inégaux.

## Exemples

Photo de départ, réglages et aperçu du résultat pour chaque exemple (détails dans [`examples/`](examples/)) :

- [**Vase en céramique**](examples/vase-ceramique/) : objet manufacturé, 15 min 10 s ;
- [**Bas-relief de griffon**](examples/griffon-bas-relief/) : ornement / bas-relief, 1 min 52 s ;
- [**Statuette de Khnoumhotep**](examples/statuette-khnoumhotep/) : figurine / statuette, 10 min 16 s ;
- [**Statuette de Roma ou Virtus**](examples/statuette-roma/) : personnage / sculpture, 2 min 47 s.

## Testé sur une installation neuve

Le 29 novembre 2026, l'installateur 0.12.0 a été vérifié sur l'ordinateur de développement, dans une installation
neuve et isolée : dossiers vides, IA téléchargée depuis zéro. Une autre installation était présente à côté ; elle
n'a pas été utilisée.

- **matériel de test** : carte graphique NVIDIA GeForce RTX 4070, 12 Go de mémoire vidéo ;
- **installation de l'IA depuis zéro** : 33,1 Go téléchargés et installés en 3 h 27, sans erreur (somme de contrôle
  vérifiée pour chaque fichier) ; le temps dépend surtout du débit de connexion (environ 3 Mo/s ici). Ce total
  comprenait un générateur facultatif retiré depuis (environ 8 Go) : l'installation par défaut fait maintenant
  environ 25 Go ;
- **les 4 exemples en mode ⚡ Rapide** :

| Photo | Usage | Durée | Pic de mémoire vidéo |
|---|---|---|---|
| Bas-relief de griffon | Relief | 4 min 23 s | 6,5 Go |
| Statuette de Khnoumhotep | Organique | 12 min 13 s | 10,8 Go |
| Statuette de Roma ou Virtus | Organique | 4 min 33 s | 7,8 Go |
| Vase en céramique | Rendu | 11 min 23 s | 11,7 Go |

Ces durées diffèrent de celles de la section « Exemples » : ce sont deux séries de générations distinctes, et la
durée varie d'un essai à l'autre et selon la charge de la carte graphique.

- **autotest complet avec TRELLIS.2** (photo du vase, projet neuf, génération puis traitement Blender) : réussi, en
  environ 11 min 30 s au total (génération 5 min 45 s, Blender 5 min 17 s), pic de mémoire vidéo 9,9 Go.

Les durées dépendent de la carte graphique (et de ce qu'elle fait d'autre pendant la création) : sur une carte moins
puissante ou déjà occupée, comptez plus long.

## Configuration minimum

Pour l'IA sur votre ordinateur :

- carte graphique NVIDIA RTX (série 20 ou plus récente) avec 8 Go de mémoire vidéo (12 Go recommandés) ;
- pilote NVIDIA 580 ou plus récent ;
- 16 Go de mémoire vive (32 Go recommandés) ;
- environ 40 Go libres sur le disque (selon les composants) et une connexion Internet.

Sans carte NVIDIA, vous pouvez utiliser l'IA d'un autre ordinateur (Paramètres › « Où tourne l'IA ? »).

## Installer en 3 étapes

1. **Télécharger** `Local3D-Setup-0.12.0.exe` depuis la page « Releases » du dépôt et le lancer (installation pour
   l'utilisateur courant). Laissez cochée l'option Blender 5.2 si vous ne l'avez pas.
2. **Installer l'IA** : à la fin, l'assistant télécharge ComfyUI et les modèles (environ 25 Go ; compter de 30 min
   avec une fibre rapide à plus de 2 h avec une connexion à ~3 Mo/s ; le téléchargement reprend là où il s'est
   arrêté). Vous pouvez le relancer plus tard depuis les Paramètres.
3. **Lancer** Local3D Asset Forge, choisir une photo dans l'écran ⚡ Rapide, puis « Créer mon modèle 3D ».

Détails : [installation](docs/installation.md) et [tutoriel 1](docs/tutoriels/01-installer.md).

## Tutoriels

1. [Installer l'application et l'IA](docs/tutoriels/01-installer.md)
2. [Première génération avec le mode Rapide](docs/tutoriels/02-premiere-generation-rapide.md)
3. [Le parcours complet pas à pas](docs/tutoriels/03-parcours-complet.md)
4. [Bien préparer sa photo](docs/tutoriels/04-bien-preparer-sa-photo.md)
5. [Exporter vers Blender ou l'impression 3D](docs/tutoriels/05-exporter-blender-impression.md)
6. [Signaler un problème](docs/tutoriels/06-signaler-un-probleme.md)
7. [Installer SAM 3.1 (facultatif)](docs/tutoriels/07-sam-facultatif.md)

En cas de souci (génération lente, ComfyUI hors ligne...) : [dépannage](docs/troubleshooting.md).

## Licences

Le code de l'application est publié sous licence **MIT** (voir [LICENSE](LICENSE)). Aucun modèle d'IA n'est
redistribué : ils sont téléchargés depuis leur source officielle, avec leur propre licence, listée dans
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## Soutenir le projet

Local3D Asset Forge est gratuit, open source, et il le restera : pas d'abonnement, pas de version payante. Je
l'ai développé en y consacrant beaucoup de temps et j'aimerais pouvoir continuer. Si l'application vous est utile
et que vous le souhaitez, vous pouvez m'offrir un café : <https://buymeacoffee.com/jond0>. C'est entièrement
facultatif. Soutenir un projet ouvert fait toujours plaisir, dans un monde où tout se paie cher ou par
abonnement. Un avis, une Issue ou un partage de vos résultats est aussi une très bonne façon de m'aider.

## Donner son avis

Un bug, une idée, un résultat étonnant ? Ouvrez une Issue :
<https://github.com/Jond0/Local3D-Asset-Forge/issues/new/choose>.
Dans l'application, **Aide › Signaler un problème...** crée un rapport anonymisé (version, matériel, journaux ;
vos images seulement si vous le cochez) dans vos Documents : rien n'est envoyé automatiquement, vous le joignez
vous-même à l'Issue. Pour contribuer, voir [CONTRIBUTING.md](CONTRIBUTING.md).

## English summary

Local3D Asset Forge is a free Windows app that turns a photo into a 3D model entirely on your own PC (no paid
service, no upload). It needs an NVIDIA RTX GPU (8 GB VRAM minimum, 12 GB recommended), driver 580+, 16 GB RAM
and about 40 GB of disk space. Install with `Local3D-Setup-0.12.0.exe`, let the AI installer download ComfyUI and
the models, then use the "Rapide" screen: pick a photo, pick a use, one click. The README shows real photo-to-3D examples and screenshots of the interface, and the results of a fresh-install test (RTX 4070 12 GB: 33.1 GB of AI components installed in 3 h 27 min, including an optional generator since removed; the four examples generated in 4 to 12 minutes each). Results can be refined in Blender
and exported as GLB, FBX or STL. The UI is in French. Code under the MIT licence; third-party model licences in
`THIRD_PARTY_LICENSES.md`. This is a public preview: feedback is welcome through GitHub Issues
(<https://github.com/Jond0/Local3D-Asset-Forge/issues/new/choose>). The app is and will stay free, with no
subscription; if you like it and wish to support its development, you can buy me a coffee (optional):
<https://buymeacoffee.com/jond0>.

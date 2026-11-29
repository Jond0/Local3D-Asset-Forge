"""Découpe d'une version traitée en pièces nommées (toit, mur, porte…) : un objet Blender par pièce.

Chaîne (essai du 2026-11-02, docs/pieces_ia.md) :
1. Blender (l3d_pieces.py, passe « rendus ») : 10 vues grises + 10 images d'identifiants de faces + géométrie.
2. Qwen3-VL 4B : types de pièces sur la photo du run, puis un cadre par exemplaire sur chaque vue grise.
3. SAM 3.1 : un masque par type sur chaque vue (facultatif : sans SAM, les cadres seuls décident).
4. Vote au pixel : types « surface » (grands cadres : toit, mur) = masque SAM ; types « détail » = masque SAM limité
   aux cadres Qwen du même type ; diffusion de face en face freinée aux arêtes vives ; faces jamais vues → rôle de la
   face étiquetée la plus proche ; morceaux de moins de MIN_FACES_MORCEAU faces → rôle du voisin dominant.
5. Blender (passe « découpe ») : un objet par rôle (par exemplaire pour les détails), .blend + GLB + contrôles.
Tout est local. Les rôles sont des propositions : rien n'est supprimé, la somme des pièces est le maillage d'origine.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from app.core.config import MachineConfig
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import atomic_write_json, blender_templates_dir
from app.core.version import SAM_GUIDE_URL
from app.domain.project import ProcessingRecord, RunRecord
from app.integrations.blender.runner import run_headless
from app.services.project_service import ProjectService

PROMPT_TYPES = """A 3D artist will split a 3D model of the MAIN object in this image into separate objects, one per kind
of part (for a house: roof, walls, door...). List these part TYPES.
Answer ONLY with one JSON object, no markdown:
{"object": "short name in French",
 "part_types": [{"name_fr": "short French name", "name_en": "short English name", "count": number of visible instances}]}
Rules: the main body comes first; one entry per TYPE, not per instance; at most 10 types; only parts with a real
3D shape (no painted patterns, no textures)."""

# Invite courte : une version longue (règles, gabarit JSON détaillé) fait répondre Qwen3-VL 4B par un texte VIDE sur
# 6 vues sur 10 (mesuré le 2026-11-02), la courte répond.
PROMPT_BOITES = ('Detect each {types} of the main object in this image, one box per visible instance. '
                 'Return JSON {{"boxes":[{{"label":...,"bbox_2d":[x1,y1,x2,y2]}}]}} with coordinates 0-1000.')
SAMPLING = {"sampling_mode": "on", "sampling_mode.temperature": 0.2, "sampling_mode.top_k": 20,
            "sampling_mode.top_p": 0.9, "sampling_mode.min_p": 0.05, "sampling_mode.repetition_penalty": 1.15,
            "sampling_mode.seed": 1234}
SAM_MODEL = "sam3.1_multiplex_fp16.safetensors"
SAM_SEUIL = 0.4
MURS = ("wall", "walls", "facade", "wall panel")   # types traités par « murs plans »
DIFFUSION_ITER = 40
ALPHA = 0.8               # part des voisins dans la mise à jour (le reste : votes d'origine de la face)
DURETE = 8                # poids d'une arête = max(0, cos)^DURETE : les arêtes vives freinent la diffusion
POIDS_SAM = 3.0           # un masque SAM (par vue) face à la répartition des cadres Qwen (somme 1 par face)
SURFACE_BOITE = 0.1       # type « surface » si son cadre Qwen médian dépasse cette part de l'image
MASQUE_MAX = 0.5          # masque SAM rejeté au-delà de cette part de l'image (fond, vue entière)
MIN_FACES_MORCEAU = 120   # en dessous (rapporté à 40 000 faces), un morceau prend le rôle de son voisin dominant


def normaliser(lab: str, labels: list[str]) -> str | None:
    """« walls » → « wall » : le modèle met souvent le pluriel."""
    lab = lab.strip().lower()
    for cand in (lab, lab[:-1] if lab.endswith("s") else lab, lab[:-2] if lab.endswith("es") else lab):
        if cand in labels:
            return cand
    return None


def lire_identifiants(path: Path) -> np.ndarray:
    """Image d'identifiants → indice de face par pixel (-1 = fond)."""
    a = np.asarray(Image.open(path).convert("RGB")).astype(np.int64)
    return ((a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]) - 1


def part_dans(face: np.ndarray, region: np.ndarray, pixels: np.ndarray, nf: int) -> np.ndarray:
    """Part des pixels visibles de chaque face qui tombent dans `region` (0 à 1)."""
    ok = (face >= 0) & region
    return np.bincount(face[ok], minlength=nf) / np.maximum(pixels, 1)


def voter(vues: list[dict], boites: list[dict], masques: dict, labels: list[str], nf: int,
          dossier: Path) -> tuple[np.ndarray, dict]:
    aires = {lab: [] for lab in labels}
    for b in boites:
        for x in b["boites"]:
            x1, y1, x2, y2 = x["bbox_2d"]
            aires[x["label"]].append((x2 - x1) * (y2 - y1) / 1e6)
    surface = {lab: bool(a) and float(np.median(a)) > SURFACE_BOITE for lab, a in aires.items()}
    cadres = np.zeros((nf, len(labels)))
    sam = np.zeros((nf, len(labels)))
    vu = np.zeros(nf, bool)
    rejetes = 0
    for v, b in zip(vues, boites):
        face = lire_identifiants(dossier / v["identifiants"]).ravel()
        h, w = Image.open(dossier / v["identifiants"]).size[::-1]
        pixels = np.bincount(face[face >= 0], minlength=nf)
        vu |= pixels > 0
        yy, xx = np.divmod(np.arange(h * w), w)
        xs, ys = xx * 1000 / w, yy * 1000 / h
        dans_cadre = {}
        for x in b["boites"]:
            x1, y1, x2, y2 = x["bbox_2d"]
            r = (xs >= x1) & (xs <= x2) & (ys >= y1) & (ys <= y2)
            surf = max((x2 - x1) * (y2 - y1) / 1e6, 1e-4)
            k = labels.index(x["label"])
            cadres[:, k] += part_dans(face, r, pixels, nf) / np.sqrt(surf)   # cadre petit = indice plus précis
            dans_cadre[k] = dans_cadre.get(k, np.zeros(h * w, bool)) | r
        for k, lab in enumerate(labels):
            chemin = masques.get((v["image"], lab))
            if not chemin:
                continue
            m = np.asarray(Image.open(chemin).convert("L").resize((w, h))).ravel() > 127
            if m.mean() > MASQUE_MAX:
                rejetes += 1
                continue
            if not surface[lab]:
                m = m & dans_cadre.get(k, np.zeros(h * w, bool))
            sam[:, k] += part_dans(face, m, pixels, nf)
    votes = POIDS_SAM * sam + cadres / np.maximum(cadres.sum(1, keepdims=True), 1e-9)
    return votes, {"surface": surface, "faces_vues": int(vu.sum()), "masques_rejetes": rejetes}


def diffuser(votes: np.ndarray, geo: dict, nf: int) -> np.ndarray:
    somme = votes.sum(1, keepdims=True)
    vu = somme[:, 0] > 0
    p0 = np.where(vu[:, None], votes / np.maximum(somme, 1e-9), 0)
    a, b = geo["paires"][:, 0], geo["paires"][:, 1]
    w = np.maximum(geo["cos_paires"], 0) ** DURETE
    W = coo_matrix((np.r_[w, w], (np.r_[a, b], np.r_[b, a])), shape=(nf, nf)).tocsr()
    deg = np.maximum(np.asarray(W.sum(1)).ravel(), 1e-9)[:, None]
    p = p0.copy()
    for _ in range(DIFFUSION_ITER):
        p = np.where(vu[:, None], (1 - ALPHA) * p0 + ALPHA * (W @ p) / deg, (W @ p) / deg)
    etiq = p.argmax(1)
    porte = p.sum(1) > 1e-6
    if porte.any() and not porte.all():
        _, j = cKDTree(geo["centre"][porte]).query(geo["centre"][~porte])
        etiq[~porte] = etiq[porte][j]
    return etiq


def nettoyer(etiq: np.ndarray, paires: np.ndarray, nf: int, seuil: int, passes: int = 6) -> tuple[np.ndarray, int]:
    """Morceaux connexes d'un même rôle sous `seuil` faces → rôle le plus présent sur leur bord."""
    etiq = etiq.copy()
    a, b = paires[:, 0], paires[:, 1]
    absorbes = 0
    for _ in range(passes):
        meme = etiq[a] == etiq[b]
        g = coo_matrix((np.ones(meme.sum()), (a[meme], b[meme])), shape=(nf, nf))
        _, comp = connected_components(g, directed=False)
        taille = np.bincount(comp)
        petits = np.nonzero(taille < seuil)[0]
        if len(petits) == 0:
            break
        bord = ~meme
        change = 0
        for c in petits[np.argsort(taille[petits])]:
            dedans = comp == c
            sel = bord & (dedans[a] ^ dedans[b])
            voisins = np.where(dedans[a[sel]], etiq[b[sel]], etiq[a[sel]])
            if len(voisins):
                etiq[dedans] = np.bincount(voisins).argmax()
                change += 1
        absorbes += change
        if change == 0:
            break
    return etiq, absorbes


class PiecesService:
    def __init__(self, project: ProjectService, cfg: MachineConfig) -> None:
        self.ps = project
        self.cfg = cfg

    def split(self, run: RunRecord, rec: ProcessingRecord, *, cancel: threading.Event,
              on_line: Callable[[str], None] = lambda l: None, contours_sam: bool = False,
              murs_plans: bool = False) -> ProcessingRecord:
        """contours_sam : masques SAM 3.1 en plus des cadres Qwen (fausse porte évitée, mais fenêtres de lucarne
        perdues sur la maison run_016). Par défaut : cadres Qwen seuls, préférés par l'utilisateur (2026-11-02).
        murs_plans : les pièces « mur » deviennent une face plane par façade (relief cuit en normal map), les saillies
        restent en surcouche ; le mur découpé d'origine reste masqué dans le .blend."""
        if not self.cfg.blender_executable or not Path(self.cfg.blender_executable).exists():
            raise L3DError(ErrorCategory.BLENDER_NOT_FOUND, "Blender n'est pas configuré.")
        glb = self.ps.abs(rec.clean_glb)
        if not glb or not glb.exists():
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, f"GLB de la version {rec.version} introuvable.")
        t0 = time.perf_counter()
        temps: dict[str, float] = {}
        avert: list[str] = []
        vdir = self.ps.abs(rec.job_file or rec.report or rec.clean_glb).parent
        dossier = vdir / "pieces"
        if dossier.exists():
            shutil.rmtree(dossier)
        (dossier / "controle").mkdir(parents=True)
        script = dossier / "l3d_pieces.py"
        shutil.copy2(blender_templates_dir() / "l3d_pieces.py", script)   # instantané du script exécuté
        stem = f"{self.ps.project.asset_slug}_{run.run_id}_{rec.version}_pieces"
        blend = self.ps.root / "blender" / "scenes" / f"{stem}.blend"
        glb_out = self.ps.root / "blender" / "exports" / f"{stem}.glb"

        def etape(nom: str) -> None:
            if cancel.is_set():
                raise L3DError(ErrorCategory.CANCELLED, "Découpe en pièces annulée.")
            on_line(f"L3D_STEP {nom}")

        etape("rendus")
        self._blender({"passe": "rendus", "glb": str(glb), "dossier": str(dossier), "resolution": 768,
                       "rapport": str(dossier / "rapport_rendus.json")}, dossier / "job_rendus.json", cancel, on_line)
        vues = json.loads((dossier / "vues.json").read_text(encoding="utf-8"))
        nf = vues["faces"]
        temps["rendus_s"] = round(time.perf_counter() - t0, 1)

        from app.services.analysis_service import ask_vlm_json
        url = self.cfg.comfyui_url
        etape("types")
        t = time.perf_counter()
        photo = self._photo(run) or dossier / vues["vues"][0]["image"]
        rep = ask_vlm_json(Path(photo), PROMPT_TYPES, url, self.ps.project.project_id, cancel, max_length=900,
                           free=False)
        types = [p for p in rep.get("part_types", []) if p.get("name_en") and p.get("name_fr")]
        labels, noms = [], []
        for p in types:
            en = p["name_en"].strip().lower()
            if en and en not in labels:
                labels.append(en)
                nom = p["name_fr"].strip().capitalize() or en.capitalize()
                noms.append(nom if nom not in noms else f"{nom}_{len(noms) + 1}")
        if len(labels) < 2:
            raise L3DError(ErrorCategory.COMFYUI_API_ERROR, "L'analyse n'a pas trouvé plusieurs types de pièces.",
                           cause=json.dumps(rep, ensure_ascii=False)[:500],
                           suggestion="L'objet est peut-être d'un seul tenant ; la découpe n'apporte rien ici.")
        temps["types_s"] = round(time.perf_counter() - t, 1)
        on_line(f"L3D_INFO types : {', '.join(noms)}")

        etape("cadres")
        t = time.perf_counter()
        boites = self._cadres(vues["vues"], labels, dossier, url, cancel)
        temps["cadres_s"] = round(time.perf_counter() - t, 1)
        illisibles = sum(1 for b in boites if b["erreur"])
        if illisibles:
            avert.append(f"{illisibles} vue(s) sur {len(boites)} sans réponse lisible de l'analyse.")

        masques: dict = {}
        t = time.perf_counter()
        try:
            if contours_sam:
                etape("masques")
                masques = self._masques(vues["vues"], labels, dossier, url, cancel)
        except L3DError as exc:
            if exc.category == ErrorCategory.CANCELLED:
                raise
            avert.append(f"Masques SAM 3.1 indisponibles ({exc.message}) : mode cadres seuls "
                         f"(contours moins précis) ; installation manuelle (facultative) de SAM 3.1 : {SAM_GUIDE_URL}")
        temps["masques_s"] = round(time.perf_counter() - t, 1)
        self._liberer(url)

        etape("vote")
        t = time.perf_counter()
        with np.load(dossier / "geometrie.npz") as z:
            geo = {k: z[k] for k in z.files}
        votes, info = voter(vues["vues"], boites, masques, labels, nf, dossier)
        etiq = diffuser(votes, geo, nf)
        seuil = max(20, int(round(MIN_FACES_MORCEAU * nf / 40000)))
        etiq, absorbes = nettoyer(etiq, geo["paires"], nf, seuil)
        np.savez(dossier / "etiquettes.npz", face_label=etiq.astype(np.int32))
        temps["vote_s"] = round(time.perf_counter() - t, 2)

        etape("decoupe")
        detail = [not info["surface"][lab] and k > 0 for k, lab in enumerate(labels)]
        murs = [n for n, lab in zip(noms, labels) if murs_plans and lab in MURS]
        rapport = self._blender({"passe": "decoupe", "glb": str(glb), "dossier": str(dossier), "noms": noms,
                                 "detail": detail, "collection": f"{self.ps.project.asset_slug}_pieces",
                                 "blend": str(blend), "glb_pieces": str(glb_out),
                                 "rapport": str(dossier / "rapport_decoupe.json"), "murs": murs},
                                dossier / "job_decoupe.json", cancel, on_line)
        temps["total_s"] = round(time.perf_counter() - t0, 1)
        resume = {"version": rec.version, "source_glb": self.ps.rel(glb), "objet": rep.get("object"),
                  "types": [{"nom": n, "en": l, "surface": info["surface"][l]} for n, l in zip(noms, labels)],
                  "faces": nf, "faces_vues": info["faces_vues"], "masques_sam": bool(masques),
                  "methode": "sam+qwen" if contours_sam else "qwen",
                  "masques_rejetes": info["masques_rejetes"], "morceaux_absorbes": absorbes,
                  "compte": {n: int((etiq == k).sum()) for k, n in enumerate(noms)},
                  "objets": rapport.get("objets", []), "murs_plans": rapport.get("murs_plans", []),
                  "exportes": rapport.get("exportes"), "boites": boites, "temps": temps, "avertissements": avert,
                  "blend": self.ps.rel(blend), "glb": self.ps.rel(glb_out)}
        atomic_write_json(dossier / "pieces.json", resume)
        rec.pieces_blend = self.ps.rel(blend)
        rec.pieces_glb = self.ps.rel(glb_out)
        rec.pieces_report = self.ps.rel(dossier / "pieces.json")
        self.ps.save()
        LOG.info("pieces_service", "pieces_completed", channel="blender",
                 data={"run_id": run.run_id, "version": rec.version, "objets": len(resume["objets"]),
                       "temps": temps})
        return rec

    # ------------------------------------------------------------------------------------------------------------
    def _blender(self, job: dict, job_file: Path, cancel: threading.Event, on_line) -> dict:
        atomic_write_json(job_file, job)
        code, lines = run_headless(self.cfg.blender_executable, job_file.parent / "l3d_pieces.py", job_file,
                                   timeout_s=self.cfg.blender_timeout_s, cancel=cancel,
                                   on_line=lambda l: l.startswith("L3D_STEP") and on_line(l))
        (job_file.parent / f"blender_{job['passe']}.log").write_text("\n".join(lines), encoding="utf-8")
        try:
            rapport = json.loads(Path(job["rapport"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rapport = {"status": "failed", "error": {"message": f"code de sortie {code}"}}
        if code != 0 or rapport.get("status") != "completed":
            err = rapport.get("error", {})
            raise L3DError(ErrorCategory.BLENDER_PROCESS_FAILED, "La découpe en pièces a échoué dans Blender.",
                           cause=err.get("message", ""), original=err.get("traceback", "\n".join(lines[-40:])),
                           step=job["passe"], log_path=self.ps.rel(job_file.parent / f"blender_{job['passe']}.log"))
        return rapport

    def _photo(self, run: RunRecord) -> str | None:
        rd = self.ps.abs(run.run_dir)
        hits = sorted(rd.glob("input.*")) if rd else []
        return str(hits[0]) if hits else None

    def _cadres(self, vues: list[dict], labels: list[str], dossier: Path, url: str,
                cancel: threading.Event) -> list[dict]:
        from app.services.analysis_service import ask_vlm_json
        types = ", ".join(labels[:-1]) + f" and {labels[-1]}"
        prompt = PROMPT_BOITES.format(types=types)
        boites = []
        for v in vues:
            if cancel.is_set():
                raise L3DError(ErrorCategory.CANCELLED, "Découpe en pièces annulée.")
            bx, err = [], None
            for essai in (None, SAMPLING):       # glouton, puis tirage (graine fixe) si la réponse est illisible
                try:
                    r = ask_vlm_json(dossier / v["image"], prompt, url, self.ps.project.project_id, cancel,
                                     max_length=1500, free=False, sampling=essai)
                    bx, err = r.get("boxes", []), None
                    break
                except L3DError as exc:
                    if exc.category == ErrorCategory.CANCELLED:
                        raise
                    err = exc.message
            gardees = []
            for b in bx if isinstance(bx, list) else []:
                lab = normaliser(str(b.get("label", "")), labels) if isinstance(b, dict) else None
                bb = b.get("bbox_2d") if lab else None
                if not isinstance(bb, list) or len(bb) != 4:
                    continue
                try:
                    x1, y1, x2, y2 = (float(c) for c in bb)
                except (TypeError, ValueError):
                    continue
                gardees.append({"label": lab, "bbox_2d": [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]})
            boites.append({"vue": v["image"], "erreur": err, "boites": gardees})
        return boites

    def _masques(self, vues: list[dict], labels: list[str], dossier: Path, url: str,
                 cancel: threading.Event) -> dict:
        from app.integrations.comfyui.client import ComfyClient
        out = dossier / "masques"
        out.mkdir(exist_ok=True)
        masques = {}
        c = ComfyClient(url, timeout=120)
        try:
            for v in vues:
                stem = Path(v["image"]).stem
                nom = c.upload_image(dossier / v["image"], f"local3d/{self.ps.project.project_id[:8]}")
                wf: dict[str, Any] = {"1": {"class_type": "LoadImage", "inputs": {"image": nom}},
                                      "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SAM_MODEL}}}
                for k, lab in enumerate(labels):
                    b = 10 + 10 * k
                    wf[str(b)] = {"class_type": "CLIPTextEncode", "inputs": {"text": lab, "clip": ["2", 1]}}
                    wf[str(b + 1)] = {"class_type": "SAM3_Detect", "inputs": {
                        "model": ["2", 0], "image": ["1", 0], "conditioning": [str(b), 0], "threshold": SAM_SEUIL,
                        "refine_iterations": 2, "individual_masks": False}}
                    wf[str(b + 2)] = {"class_type": "MaskToImage", "inputs": {"mask": [str(b + 1), 0]}}
                    wf[str(b + 3)] = {"class_type": "SaveImage", "inputs": {
                        "images": [str(b + 2), 0], "filename_prefix": f"local3d_pieces/{stem}_{k:02}_"}}
                res = c.wait(c.submit(wf), timeout_s=900, cancel=cancel)
                for o in res.outputs:
                    for k, lab in enumerate(labels):
                        if f"{stem}_{k:02}_" in o["filename"]:
                            masques[(v["image"], lab)] = c.download(o, out / f"{stem}_{k:02}.png")
        finally:
            c.close()
        return masques

    def _liberer(self, url: str) -> None:
        try:
            from app.integrations.comfyui.client import ComfyClient
            c = ComfyClient(url)
            c.free_memory()
            c.close()
        except Exception:
            pass   # libération de mémoire vidéo : utile, jamais bloquante

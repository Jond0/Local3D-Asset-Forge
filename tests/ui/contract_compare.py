"""Compare deux instantanés de contrat (référence / branche) produits par contract_snapshot.py.

Seuls les champs VOLATILS listés ci-dessous sont neutralisés ; tout le reste (modèles, chemins d'image source,
chemins de maillage, réglages, sorties attendues) est comparé tel quel. Les chemins ne sont PAS exclus : le dossier
de travail est recréé à l'identique, ils doivent donc être égaux.

Usage : <python> tests/ui/contract_compare.py ref.json branche.json   → code 0 si identiques, 1 sinon.
"""
import json
import sys

# clé → raison. Une valeur sous l'une de ces clés est remplacée par « <volatil> », où qu'elle soit.
VOLATILE_KEYS = {
    "job_id": "identifiant de tâche horodaté, nouveau à chaque clic",
    "project_id": "identifiant aléatoire du projet recréé à chaque instantané",
}
# fragments de texte dérivés d'un champ volatil : le sous-dossier d'envoi ComfyUI « local3d/<8 premiers caractères
# de project_id>/ ». Seul ce préfixe est remplacé ; le nom de fichier de l'image envoyée reste comparé.
VOLATILE_PREFIX_LEN = 8


def normalize(node, project_id: str):
    if isinstance(node, dict):
        return {k: ("<volatil>" if k in VOLATILE_KEYS else normalize(v, project_id)) for k, v in node.items()}
    if isinstance(node, list):
        return [normalize(v, project_id) for v in node]
    if isinstance(node, str) and project_id:
        return node.replace(project_id, "<project_id>").replace(
            f"local3d/{project_id[:VOLATILE_PREFIX_LEN]}/", "local3d/<project_id8>/")
    return node


def diff(a, b, path="", out=None):
    out = [] if out is None else out
    if type(a) is not type(b):
        out.append(f"{path}: {a!r} ≠ {b!r}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: {'absent de la référence' if k not in a else 'absent de la branche'}")
            else:
                diff(a[k], b[k], f"{path}/{k}", out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: longueur {len(a)} ≠ {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append(f"{path}: {a!r} ≠ {b!r}")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ref, new = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
    a = normalize(ref, ref.get("project_id", ""))
    b = normalize(new, new.get("project_id", ""))
    print("Champs neutralisés :", ", ".join(f"{k} ({why})" for k, why in VOLATILE_KEYS.items()),
          f"+ préfixe local3d/<project_id[:{VOLATILE_PREFIX_LEN}]>/")
    print("  image :", "comparé" if a.get("image") and b.get("image") else "ABSENT d’un côté")
    for section in ("generation", "blender"):
        for name in sorted(set(a.get(section, {})) | set(b.get(section, {}))):
            ok = name in a[section] and name in b[section]
            missing = [k for k in ("workflow", "job") if ok and k in a[section][name] and a[section][name][k] is None]
            print(f"  {section}/{name} : {'comparé' if ok else 'ABSENT d’un côté'}"
                  f"{' — RIEN CAPTURÉ' if missing else ''}")
    print("Stabilité (branche) :", b.get("stability"))
    problems = diff(a, b)
    if any(v is not True for v in b.get("stability", {}).values()):
        problems.append("stabilité : un réglage a changé en naviguant / repliant / redimensionnant")
    if problems:
        print(f"DIFFÉRENCES ({len(problems)}) :")
        for p in problems[:200]:
            print("  ", p)
        return 1
    print("IDENTIQUES : aucune différence de contrat hors champs volatils listés.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Convertit le checkpoint TripoSR (2024) vers les noms de couches ViT de transformers >= 5.

Pourquoi : ComfyUI portable embarque transformers 5.x, où ViTModel a renommé ses couches
(encoder.layer.N.attention.attention.query → layers.N.attention.q_proj, etc.). Le nœud
ComfyUI-Flowty-TripoSR charge le state_dict brut et échoue (192 clés manquantes / inattendues).
On ne modifie ni le nœud ni les dépendances de ComfyUI : on écrit un NOUVEAU checkpoint,
l'original reste intact.

Usage (avec le Python embarqué de ComfyUI, qui possède torch) :
    <dossier-comfyui>\\python_embeded\\python.exe scripts\\convert_triposr_ckpt.py \\
        <model.ckpt> <triposr_model_tf5.ckpt>
"""
import re
import sys

import torch

RULES = [
    (r"\.encoder\.layer\.(\d+)\.attention\.attention\.query\.", r".layers.\1.attention.q_proj."),
    (r"\.encoder\.layer\.(\d+)\.attention\.attention\.key\.", r".layers.\1.attention.k_proj."),
    (r"\.encoder\.layer\.(\d+)\.attention\.attention\.value\.", r".layers.\1.attention.v_proj."),
    (r"\.encoder\.layer\.(\d+)\.attention\.output\.dense\.", r".layers.\1.attention.o_proj."),
    (r"\.encoder\.layer\.(\d+)\.intermediate\.dense\.", r".layers.\1.mlp.fc1."),
    (r"\.encoder\.layer\.(\d+)\.output\.dense\.", r".layers.\1.mlp.fc2."),
    (r"\.encoder\.layer\.(\d+)\.layernorm_before\.", r".layers.\1.layernorm_before."),
    (r"\.encoder\.layer\.(\d+)\.layernorm_after\.", r".layers.\1.layernorm_after."),
]


def rename(key: str) -> str:
    for pattern, repl in RULES:
        new, n = re.subn(pattern, repl, key)
        if n:
            return new
    return key


def main(src: str, dst: str) -> None:
    state = torch.load(src, map_location="cpu", weights_only=True)
    out, renamed = {}, 0
    for k, v in state.items():
        nk = rename(k)
        renamed += nk != k
        out[nk] = v
    leftovers = [k for k in out if ".encoder.layer." in k]
    if leftovers:
        raise SystemExit(f"Clés non converties : {leftovers[:5]}…")
    torch.save(out, dst)
    print(f"OK : {renamed} clés renommées sur {len(out)} -> {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

"""Nœuds ComfyUI « Local3D structure » : guider TRELLIS.2 par un solide Formes CAO.

Installés par Local3D Asset Forge (composant « base »). L'application calcule la grille 64³ de la coque du solide
(app/geometry/structure_grid.py) et l'envoie dans le dossier d'entrée de ComfyUI, comme la photo :
- L3D Load Structure : grille .npy (dossier d'entrée) → VOXEL ;
- L3D Encode Structure : VOXEL 64³ → latent de structure de TRELLIS.2, à donner au KSampler de structure avec
  denoise < 1 (le modèle part de la forme du solide au lieu du bruit pur).
Encodeur : `ss_enc_conv3d_16l8_fp16` de microsoft/TRELLIS-image-large (MIT), même famille que le décodeur de
structure chargé par ComfyUI (aller-retour encodeur → décodeur exact, mesuré). Aucun service réseau ajouté.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

import comfy.model_management
import comfy.utils
import folder_paths
from comfy_api.latest import Types

MODEL_DIR = "local3d"
ENCODER_FILE = "ss_enc_conv3d_16l8_fp16.safetensors"
GRID_RES = 64
folder_paths.add_model_folder_path(MODEL_DIR, str(Path(folder_paths.models_dir) / MODEL_DIR))
# configuration de l'encodeur (ss_enc_conv3d_16l8_fp16.json de TRELLIS-image-large)
ENCODER_ARGS = {"in_channels": 1, "latent_channels": 8, "num_res_blocks": 2, "num_res_blocks_middle": 2,
                "channels": [32, 128, 512]}


class _ChannelLayerNorm(nn.LayerNorm):
    def forward(self, x):
        return super().forward(x.permute(0, 2, 3, 4, 1)).permute(0, 4, 1, 2, 3)


class _ResBlock3d(nn.Module):
    def __init__(self, ch):
        super().__init__()
        self.norm1, self.norm2 = _ChannelLayerNorm(ch), _ChannelLayerNorm(ch)
        self.conv1 = nn.Conv3d(ch, ch, 3, padding=1)
        self.conv2 = nn.Conv3d(ch, ch, 3, padding=1)

    def forward(self, x):
        h = self.conv1(F.silu(self.norm1(x)))
        return self.conv2(F.silu(self.norm2(h))) + x


class _Down(nn.Module):
    def __init__(self, a, b):
        super().__init__()
        self.conv = nn.Conv3d(a, b, 2, stride=2)

    def forward(self, x):
        return self.conv(x)


class SparseStructureEncoder(nn.Module):
    """Même architecture et mêmes noms de poids que trellis.models.sparse_structure_vae.SparseStructureEncoder."""

    def __init__(self, in_channels, latent_channels, num_res_blocks, channels, num_res_blocks_middle=2):
        super().__init__()
        self.input_layer = nn.Conv3d(in_channels, channels[0], 3, padding=1)
        self.blocks = nn.ModuleList()
        for i, ch in enumerate(channels):
            self.blocks.extend(_ResBlock3d(ch) for _ in range(num_res_blocks))
            if i < len(channels) - 1:
                self.blocks.append(_Down(ch, channels[i + 1]))
        self.middle_block = nn.Sequential(*[_ResBlock3d(channels[-1]) for _ in range(num_res_blocks_middle)])
        self.out_layer = nn.Sequential(_ChannelLayerNorm(channels[-1]), nn.SiLU(),
                                       nn.Conv3d(channels[-1], latent_channels * 2, 3, padding=1))

    def forward(self, x):
        h = self.input_layer(x)
        for b in self.blocks:
            h = b(h)
        h = self.out_layer(self.middle_block(h))
        return h.chunk(2, dim=1)[0]          # moyenne de la loi a posteriori (pas de tirage : reproductible)


_ENCODER: dict[str, SparseStructureEncoder] = {}


def _encoder(name: str) -> SparseStructureEncoder:
    path = folder_paths.get_full_path(MODEL_DIR, name)
    if path is None:
        raise FileNotFoundError(f"Encodeur de structure absent : models/{MODEL_DIR}/{name} "
                                "(Local3D : « Installer l'IA locale », composant de base).")
    if path not in _ENCODER:
        enc = SparseStructureEncoder(**ENCODER_ARGS)
        sd = comfy.utils.load_torch_file(path)
        enc.load_state_dict({k: v.float() for k, v in sd.items()}, strict=True)
        _ENCODER[path] = enc.eval()
    return _ENCODER[path]


class L3DLoadStructure:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"grid": ("STRING", {"default": "",
                                                 "tooltip": "Grille .npy 64³ dans le dossier d'entrée de ComfyUI."})}}

    RETURN_TYPES = ("VOXEL",)
    FUNCTION = "run"
    CATEGORY = "local3d"

    def run(self, grid):
        path = folder_paths.get_annotated_filepath(grid)
        data = np.load(path, allow_pickle=False)
        if data.shape != (GRID_RES,) * 3:
            raise ValueError(f"Grille de structure {GRID_RES}³ attendue, reçu {data.shape} ({grid})")
        return (Types.VOXEL(torch.from_numpy(data.astype(np.float32)).unsqueeze(0)),)

    @classmethod
    def VALIDATE_INPUTS(cls, grid):
        if not grid or not Path(folder_paths.get_annotated_filepath(grid)).exists():
            return f"Grille introuvable dans le dossier d'entrée : {grid}"
        return True


class L3DEncodeStructure:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"voxel": ("VOXEL",),
                             "encoder_name": ("STRING", {"default": ENCODER_FILE})}}

    RETURN_TYPES = ("LATENT",)
    FUNCTION = "run"
    CATEGORY = "local3d"

    def run(self, voxel, encoder_name):
        grid = voxel.data.float()
        if grid.shape[-1] != GRID_RES:
            raise ValueError(f"L3D Encode Structure attend une grille {GRID_RES}³, reçu {tuple(grid.shape)}")
        dev = comfy.model_management.get_torch_device()
        enc = _encoder(encoder_name).to(dev)
        try:
            with torch.no_grad():
                z = enc(grid.unsqueeze(1).to(dev)).float().cpu()          # [B, 8, 16, 16, 16]
        finally:
            enc.to("cpu")                                                 # 119 Mo : rendus aussitôt
        lat = torch.zeros(z.shape[0], 32, 16, 16, 16)                    # format de EmptyTrellis2LatentStructure
        lat[:, :8] = z
        return ({"samples": lat, "type": "trellis2"},)


NODE_CLASS_MAPPINGS = {"L3DLoadStructure": L3DLoadStructure, "L3DEncodeStructure": L3DEncodeStructure}
NODE_DISPLAY_NAME_MAPPINGS = {"L3DLoadStructure": "L3D Load Structure", "L3DEncodeStructure": "L3D Encode Structure"}

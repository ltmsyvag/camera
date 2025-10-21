#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PhaseUNet 推理脚本（v4 中心 280×280 亮度矩阵版）

主要改动：
1. encode_window280
   - 从 1024×1024 灰度 tif 中截取中心 280×280
   - ch0 : intensity (= 0/1)
     ch1 : Σ sin(2^i π u)
     ch2 : Σ cos(2^i π v)
2. decode_weighting_window
   - 将 280×280 相对权重矩阵乘回原 1024×1024 稀疏图
"""

import os
# import time
# import random
# import math
import cv2
import re
import numpy as np
import torch
# import torch.nn as nn
import tifffile as tiff
# import matplotlib.pyplot as plt
from glob import glob
# from PIL import Image
from tqdm import tqdm
from pathlib import Path
# from packaging import version
# from torchvision import transforms
from typing import Optional, Sequence, Dict, List, Tuple
# from torch.utils.data import Subset, DataLoader, Dataset
from .phase_unet import PhaseUNet

def natural_key_from(tif_root: Path, p: Path):
    """
    对 p 的相对路径做自然排序键：
    '.../0001/2.tif' < '.../0001/10.tif' < '.../0002/1.tif'
    """
    # 用相对路径排序，可跨多级目录；统一为正斜杠，便于 split
    s = str(p.relative_to(tif_root)).replace("\\", "/")
    # 按数字/非数字切分，数字段转 int，其余转小写字符串
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def rotate_u8_clockwise(img_u8: np.ndarray, deg: float) -> np.ndarray:
    """顺时针旋转 img_u8（H×W, uint8），保持尺寸不变"""
    if deg % 360 == 0:
        return img_u8
    h, w = img_u8.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -float(deg), 1.0)  # OpenCV 正角度为逆时针，所以取负值=顺时针
    rot = cv2.warpAffine(
        img_u8, M, (w, h),
        flags=cv2.INTER_NEAREST,     # 保持0/255不插值出灰阶
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0
    )
    return rot


# ------------------------------------------------------------
# 0. 全局常量
# ------------------------------------------------------------
IMG_PIX = 1024       # 输入 tif 尺寸
WIN_PIX = 280        # 280 × 280 中心窗口
K_FREQ = 4           # 多频阶数（保持与训练一致）

# ------------------------------------------------------------
# 1. 加载模型
# ------------------------------------------------------------
def build_model(model_path: str | Path):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = PhaseUNet(in_channels=3, out_channels=1).to(device)
    ckpt = torch.load(model_path, map_location=device)
    model.load_state_dict(ckpt["model"])
    model.eval()
    return model, device

# ------------------------------------------------------------
# 2-A. 编码函数
# ------------------------------------------------------------
def _center_coords() -> Tuple[np.ndarray, np.ndarray]:
    half = WIN_PIX // 2
    c = IMG_PIX // 2
    y = np.arange(c - half, c + half, dtype=np.int32)
    x = np.arange(c - half, c + half, dtype=np.int32)
    return y, x

def encode_window280(img: np.ndarray, k_freq: int = K_FREQ) -> Tuple[torch.Tensor, Tuple[np.ndarray, np.ndarray]]:
    if img.shape != (IMG_PIX, IMG_PIX):
        raise ValueError(f"期望输入尺寸 {IMG_PIX}×{IMG_PIX}，得到 {img.shape}")
    
    y_coords, x_coords = _center_coords()
    window = img[y_coords[0]:y_coords[-1]+1, x_coords[0]:x_coords[-1]+1]
    intensity = window.astype(np.float32) / 255.0

    h, w = intensity.shape
    u = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    v = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    pos_x, pos_y = np.zeros((h, w), np.float32), np.zeros((h, w), np.float32)

    for i in range(k_freq):
        freq = (2 ** i) * np.pi
        pos_x += np.sin(freq * u)
        pos_y += np.cos(freq * v)

    pos_x /= k_freq
    pos_y /= k_freq
    inp = np.stack([intensity, pos_x, pos_y], axis=0)
    tensor = torch.from_numpy(inp).unsqueeze(0)
    return tensor, (y_coords, x_coords)

# ------------------------------------------------------------
# 2-B. 解码函数
# ------------------------------------------------------------
def decode_weighting_window(relative_matrix: np.ndarray, target_image: str | np.ndarray,
                            coords_yx: Tuple[np.ndarray, np.ndarray], threshold: int = 127) -> np.ndarray:
    if isinstance(target_image, str):
        sparse_img = cv2.imread(target_image, cv2.IMREAD_GRAYSCALE).astype(np.float32)
        if sparse_img is None:
            raise FileNotFoundError(target_image)
    else:
        sparse_img = target_image.astype(np.float32)

    weighted_img = sparse_img.copy()
    y_coords, x_coords = coords_yx

    coords = np.argwhere(sparse_img > threshold)
    if coords.size == 0:
        return weighted_img

    in_win = (
        (coords[:, 0] >= y_coords[0]) & (coords[:, 0] <= y_coords[-1]) &
        (coords[:, 1] >= x_coords[0]) & (coords[:, 1] <= x_coords[-1])
    )
    coords_win = coords[in_win]
    if coords_win.size == 0:
        return weighted_img

    row_idx = coords_win[:, 0] - y_coords[0]
    col_idx = coords_win[:, 1] - x_coords[0]
    weights = relative_matrix[row_idx, col_idx].astype(np.float32)
    weighted_img[coords_win[:, 0], coords_win[:, 1]] *= weights
    return weighted_img

# ------------------------------------------------------------
# 3. 单张推理
# ------------------------------------------------------------
def infer_once(model, device: torch.device, tif_path: str | Path, threshold: int = 127) -> np.ndarray:
    img = tiff.imread(str(tif_path))
    if img.ndim == 3:
        img = img[:, :, 0]
    if img.shape != (IMG_PIX, IMG_PIX):
        raise ValueError(f"{tif_path} 尺寸 {img.shape} ≠ {IMG_PIX}×{IMG_PIX}")

    inp_tensor, coords_yx = encode_window280(img)
    inp_tensor = inp_tensor.to(device)

    with torch.no_grad():
        pred = model(inp_tensor)
    relative = pred.squeeze().cpu().numpy()

    weighted_img = decode_weighting_window(relative, img, coords_yx, threshold)
    return weighted_img.astype(np.float32)

# ------------------------------------------------------------
# 4. 批量推理
# ------------------------------------------------------------
def _calculate_batch_size(num_files: int) -> int:
    if num_files <= 1:
        return 1
    for bs in [32, 16, 8, 4, 2]:
        if num_files >= bs:
            return bs
    return 2

def safe_remove(path: Path):
    try:
        os.remove(str(path))
        print(f"[DEL] {path}")
    except Exception as e:
        print(f"[WARN] 删除失败 {path}: {e}")


def batch_infer(model, device, 
                lst_canvases: List[np.ndarray], 
                # tif_root: str | Path, 
                # out_root: str | Path = "./pred_imgs",
                # suffix: str = "_pred", 
                threshold: int = 127, rotate_deg: float = 90.) -> List[np.ndarray]:
    # tif_root = Path(tif_root).resolve()
    # out_root = Path(out_root).resolve()
    # tif_paths = sorted(tif_root.rglob("*.tif"),
    #                    key=lambda p: natural_key_from(tif_root, p))

    matlab_inputs = []
    # if not tif_paths:
    #     raise RuntimeError(f"No .tif found in {tif_root}")

    batch_size = _calculate_batch_size(len(lst_canvases))
    print(f"Found {len(lst_canvases)} tif images. Using batch size: {batch_size}")

    for i in tqdm(range(0, len(lst_canvases), batch_size), ncols=80, desc="Batch Inference"):
        # print(f'######## i = {i}')
        path_chunk = lst_canvases[i:i + batch_size]
        tensor_list, coords_list, img_list = [], [], []

        # 预先把本批次需要的图像读入内存，避免后续删除时句柄占用
        valid_imgs_log = []
        for img in path_chunk:
            try:
                # img = tiff.imread(str(p))
                if img.ndim == 3:
                    img = img[:, :, 0]
                if img.shape != (IMG_PIX, IMG_PIX):
                    print(f"[SKIP] Incorrect dimensions {img.shape}")
                    continue
                inp_tensor, coords_yx = encode_window280(img)
                tensor_list.append(inp_tensor)
                coords_list.append(coords_yx)
                img_list.append(img)
                valid_imgs_log.append(True)
            except Exception as e:
                print(f"err in the mid of batch_infer {e}")

        if not tensor_list:
            continue

        batch_tensor = torch.cat(tensor_list, dim=0).to(device)

        with torch.no_grad():
            pred_batch = model(batch_tensor)
        relative_batch = pred_batch.cpu()

        # 逐个样本：保存 → 删除输入
        for j, _ in enumerate(valid_imgs_log):
            # print(f'################# j = {j}')
            try:
                relative_matrix = relative_batch[j].squeeze().numpy()
                weighted_img = decode_weighting_window(
                    relative_matrix, img_list[j], coords_list[j], threshold
                )

                # rel = p.relative_to(tif_root)
                # out_dir = out_root
                # out_dir.mkdir(parents=True, exist_ok=True)
                # out_path = out_dir / f"{i}_{j}_ppred.tif"

                # 建议：确保8位保存（体积更小、兼容性好）
                arr_u8 = np.ascontiguousarray(np.clip(weighted_img, 0, 255).astype(np.uint8))
                arr_u8 = rotate_u8_clockwise(arr_u8, rotate_deg)   # ← 顺时针旋转
                matlab_inputs.append(arr_u8)
                # tiff.imwrite(
                #     out_path,
                #     arr_u8,
                #     photometric="minisblack",
                #     metadata=None,
                #     compression="deflate",
                #     predictor=True
                # )

                # —— 成功写出后，删除源 tif —— #
                # safe_remove(p)

            except Exception as e:
                print(f"err at the end of batch_infer {e}")
                # 出错时不删除，避免数据丢失

    return matlab_inputs
# ------------------------------------------------------------
# 5. CLI
# ------------------------------------------------------------

def pre_compensate(lst_canvases: List[np.ndarray],
                #    out_root="./data/comp_path",
                   ckpt_path='./hungary_module/checkpoints/phase_net_best.pth',rotate_deg: float = 0.0):
    model, device = build_model(ckpt_path)
    return batch_infer(model, device, lst_canvases,
                # out_root
                )

if __name__ == "__main__":
    print(_calculate_batch_size(29))
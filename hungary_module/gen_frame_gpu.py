# import os
import time
import torch
import numpy as np
import tifffile as tiff
from scipy.optimize import linear_sum_assignment
from typing import Dict, List
from pathlib import Path
from tqdm import tqdm
from typing import List

# 确保PyTorch使用的是GPU
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
if torch.cuda.is_available():
    print(f"CUDA is available. Using device: {torch.cuda.get_device_name(DEVICE)}")
else:
    print("Warning: CUDA not found. Running on CPU.")


def read_target_points_from_image_(img_path: str | Path) -> np.ndarray:
    """
    从单通道 .tif 图像读取目标点阵坐标。

    返回
    points : np.ndarray, shape=(N, 2)
        每行一个 (x, y) 坐标，x 为列号，y 为行号，均为 float。
    """
    # 1. 读入灰度图；若是多页 tif，只取第一页
    img = tiff.imread(str(img_path))
    if img.ndim > 2:
        img = img[0]
    # 2. 找到像素值为 255 的位置（允许 >128 的阈值更稳健）
    mask = img >= 255
    ys, xs = np.nonzero(mask)          # 行在前、列在后
    # 3. 组装 (x, y) 坐标；如需取像素中心可加 0.5
    points = np.stack([xs, ys], axis=1).astype(float)
    return points

def read_target_points_from_image(img: np.ndarray) -> np.ndarray:
    """
    haiteng update for disk-free data pipeline
    从单通道 .tif 图像读取目标点阵坐标。

    返回
    points : np.ndarray, shape=(N, 2)
        每行一个 (x, y) 坐标，x 为列号，y 为行号，均为 float。
    """
    # 1. 读入灰度图；若是多页 tif，只取第一页
    if img.ndim > 2:
        img = img[0]
    # 2. 找到像素值为 255 的位置（允许 >128 的阈值更稳健）
    mask = img >= 255
    ys, xs = np.nonzero(mask)          # 行在前、列在后
    # 3. 组装 (x, y) 坐标；如需取像素中心可加 0.5
    points = np.stack([xs, ys], axis=1).astype(float)
    return points


# 合成运动过程中间帧
def export_timesteps_to_tif(
    all_paths: Dict[str, List[np.ndarray]],
    initial_points: np.ndarray,
    canvas_size: int = 1024,
    out_dir: str | Path = "./data/path",
    dtype: np.dtype = np.uint8,
    on_value: int = 255,
    frames: str | int = "all",   # ← 新增：控制导出帧数
) -> None:
    """
    根据 all_paths 生成每个时间步完整的点阵 tif 图像序列。

    Parameters
    ----------
    all_paths : dict
        {grid_id: [np.ndarray(T, 2), ...]}  运动原子的轨迹集合。
    initial_points : np.ndarray, shape=(N, 2)
        所有原始原子的位置；用于识别静止原子。
    canvas_size : int
        画布宽、高（像素）。
    out_dir : str | Path
        输出文件夹；自动创建。
    dtype : numpy dtype
        图像数据类型；默认 uint8。
    on_value : int
        有原子处写入的像素值；默认 255。
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 识别静止原子 ----------
    #   把所有轨迹起点取整后放进 moving_set
    moving_set = set()
    for paths in all_paths.values():
        for traj in paths:
            start_xy = tuple(np.round(traj[0]).astype(int))
            moving_set.add(start_xy)

    #   initial_points 取整后落到静止集合
    static_pts = []
    for pt in initial_points:
        ipt = tuple(np.round(pt).astype(int))
        if ipt not in moving_set:
            static_pts.append(ipt)
    static_pts = np.array(static_pts, dtype=int)

    # ---------- 2. 统计最大帧数 ----------
    T_max = 1
    flat_paths = []
    for paths in all_paths.values():
        for traj in paths:
            flat_paths.append(traj)
            if len(traj) > T_max:
                T_max = len(traj)
    if T_max == 0:
        raise ValueError("all_paths 为空，无法导出。")

    # ---------- 2.5 解析 frames ----------
    if isinstance(frames, str):
        if frames.lower() == "all":
            num_frames = T_max
        elif frames.isdigit():
            num_frames = int(frames)
        else:
            raise ValueError(f"frames 必须是 'all' 或正整数，收到: {frames}")
    else:
        num_frames = int(frames)

    if num_frames <= 0:
        raise ValueError("frames 必须是正整数或 'all'")
    num_frames = min(num_frames, T_max)

    # ---------- 3. 逐帧写入 ----------
    for t in range(num_frames):  # ← 只导出指定数量的帧
        canvas = np.zeros((canvas_size, canvas_size), dtype=dtype)

        # 3.1 静止原子
        if static_pts.size:
            ys, xs = static_pts[:, 1], static_pts[:, 0]
            canvas[ys, xs] = on_value

        # 3.2 运动原子
        for traj in flat_paths:
            idx = min(t, len(traj) - 1)        # 超出轨迹长度则保持终点
            pos = np.round(traj[idx]).astype(int)
            x, y = pos
            # 边界安全检查
            if 0 <= x < canvas_size and 0 <= y < canvas_size:
                canvas[y, x] = on_value

        # 3.3 保存
        # tif_name = out_dir / f"{t + 1}.tif"
        # tiff.imwrite(tif_name, canvas)
    # —— 强制 uint8 再写入 —— #
        canvas_u8 = np.ascontiguousarray(canvas, dtype=np.uint8)
        tif_name = out_dir / f"{t + 1}.tif"
        tiff.imwrite(
            tif_name,
            canvas_u8,
            photometric="minisblack",
            metadata=None,
            compression=None  # 需要更小可改 "deflate"/"lzw"
        )
    print(f"导出完毕，共 {num_frames} 帧（总轨迹长度 {T_max}），保存于 {out_dir.resolve()}")

def export_timesteps(
    all_paths: Dict[str, List[np.ndarray]],
    initial_points: np.ndarray,
    canvas_size: int = 1024,
    # out_dir: str | Path = "./data/path",
    dtype: np.dtype = np.uint8,
    on_value: int = 255,
    frames: str | int = "all",   # ← 新增：控制导出帧数
) -> List[np.ndarray]:
    """
    haiteng update for disk-free data pipeline

    根据 all_paths 生成每个时间步完整的点阵 tif 图像序列。

    Parameters
    ----------
    all_paths : dict
        {grid_id: [np.ndarray(T, 2), ...]}  运动原子的轨迹集合。
    initial_points : np.ndarray, shape=(N, 2)
        所有原始原子的位置；用于识别静止原子。
    canvas_size : int
        画布宽、高（像素）。
    out_dir : str | Path
        输出文件夹；自动创建。
    dtype : numpy dtype
        图像数据类型；默认 uint8。
    on_value : int
        有原子处写入的像素值；默认 255。
    """
    # out_dir = Path(out_dir)
    # out_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 识别静止原子 ----------
    #   把所有轨迹起点取整后放进 moving_set
    moving_set = set()
    for paths in all_paths.values():
        for traj in paths:
            start_xy = tuple(np.round(traj[0]).astype(int))
            moving_set.add(start_xy)

    #   initial_points 取整后落到静止集合
    static_pts = []
    for pt in initial_points:
        ipt = tuple(np.round(pt).astype(int))
        if ipt not in moving_set:
            static_pts.append(ipt)
    static_pts = np.array(static_pts, dtype=int)

    # ---------- 2. 统计最大帧数 ----------
    T_max = 1
    flat_paths = []
    for paths in all_paths.values():
        for traj in paths:
            flat_paths.append(traj)
            if len(traj) > T_max:
                T_max = len(traj)
    if T_max == 0:
        raise ValueError("all_paths 为空，无法导出。")

    # ---------- 2.5 解析 frames ----------
    if isinstance(frames, str):
        if frames.lower() == "all":
            num_frames = T_max
        elif frames.isdigit():
            num_frames = int(frames)
        else:
            raise ValueError(f"frames 必须是 'all' 或正整数，收到: {frames}")
    else:
        num_frames = int(frames)

    if num_frames <= 0:
        raise ValueError("frames 必须是正整数或 'all'")
    num_frames = min(num_frames, T_max)

    # ---------- 3. 逐帧写入 ----------
    lst_canvases = []
    for t in range(num_frames):  # ← 只导出指定数量的帧
        canvas = np.zeros((canvas_size, canvas_size), dtype=dtype)

        # 3.1 静止原子
        if static_pts.size:
            ys, xs = static_pts[:, 1], static_pts[:, 0]
            canvas[ys, xs] = on_value

        # 3.2 运动原子
        for traj in flat_paths:
            idx = min(t, len(traj) - 1)        # 超出轨迹长度则保持终点
            pos = np.round(traj[idx]).astype(int)
            x, y = pos
            # 边界安全检查
            if 0 <= x < canvas_size and 0 <= y < canvas_size:
                canvas[y, x] = on_value

        # 3.3 保存
        # tif_name = out_dir / f"{t + 1}.tif"
        # tiff.imwrite(tif_name, canvas)
    # —— 强制 uint8 再写入 —— #
        canvas_u8 = np.ascontiguousarray(canvas, dtype=np.uint8)
        # tif_name = out_dir / f"{t + 1}.tif"
        # tiff.imwrite(
        #     tif_name,
        #     canvas_u8,
        #     photometric="minisblack",
        #     metadata=None,
        #     compression=None  # 需要更小可改 "deflate"/"lzw"
        # )
        lst_canvases.append(canvas_u8)
    # print(f"导出完毕，共 {num_frames} 帧（总轨迹长度 {T_max}），保存于 {out_dir.resolve()}")
    return lst_canvases

class PathPlannerGPU:
    """
    一个使用GPU加速的路径规划器。
    所有密集的坐标计算都在PyTorch中以向量化方式在GPU上执行。
    """
    def __init__(self, initial_points: np.ndarray, target_points: np.ndarray, 
                 canvas_size: int = 1024, grid_num: int = 4):
        
        self.canvas_size = canvas_size
        self.grid_num = grid_num
        self.grid_size = canvas_size // grid_num

        # 1. 将数据加载到GPU
        self.initial_points = torch.from_numpy(initial_points).float().to(DEVICE)
        self.target_points = torch.from_numpy(target_points).float().to(DEVICE)
        
        # 2. 生成网格定义
        self.grid_cells = self._generate_grid_cells()
        
        print(f"Initialized with {len(self.initial_points)} initial points and {len(self.target_points)} target points.")

    def _generate_grid_cells(self):
        # 此函数计算量小，无需GPU
        grid_cells = []
        for gx in range(self.grid_num):
            for gy in range(self.grid_num):
                grid_cells.append({
                    "id": gy * self.grid_num + gx,
                    "x_min": gx * self.grid_size,
                    "y_min": gy * self.grid_size,
                    "x_max": (gx + 1) * self.grid_size,
                    "y_max": (gy + 1) * self.grid_size,
                })
        return grid_cells

    def _assign_points_to_grids_gpu(self, points: torch.Tensor) -> torch.Tensor:
        """GPU优化的网格分配"""
        # 利用整除直接计算网格索引，极快
        grid_x = (points[:, 0] // self.grid_size).long()
        grid_y = (points[:, 1] // self.grid_size).long()
        # 将二维网格索引转换为一维ID
        grid_ids = grid_y * self.grid_num + grid_x
        return grid_ids

    def _compute_grid_stats_gpu(self, initial_grid_ids: torch.Tensor, target_grid_ids: torch.Tensor):
        """GPU优化的网格统计"""
        num_grids = self.grid_num * self.grid_num
        
        # 使用bincount高效统计每个网格的点数
        initial_counts = torch.bincount(initial_grid_ids, minlength=num_grids)
        target_counts = torch.bincount(target_grid_ids, minlength=num_grids)
        
        grid_stats = {}
        for i in range(num_grids):
            grid_stats[i] = {
                'initial': initial_counts[i].item(),
                'target': target_counts[i].item(),
                # 找到属于该网格的点的原始索引
                'initial_idx': torch.where(initial_grid_ids == i)[0],
                'target_idx': torch.where(target_grid_ids == i)[0]
            }
        return grid_stats

    def _tetris_dispatch_hybrid(self, initial_points: torch.Tensor, grid_stats: dict):
        """
        混合调度：CPU控制逻辑，GPU加速碰撞检测。
        由于该算法逻辑是串行的，完全GPU化很困难，但可以加速其最耗时的部分。
        """
        new_points = initial_points.clone()
        dispatch_map = []
        dispatched_indices = set()

        deficit_grids = [g for g, stat in grid_stats.items() if stat['initial'] < stat['target']]
        surplus_grids = [g for g, stat in grid_stats.items() if stat['initial'] > stat['target']]
        
        # 简单的供需匹配（可以优化为更复杂的匹配）
        for def_id in deficit_grids:
            needed = grid_stats[def_id]['target'] - grid_stats[def_id]['initial']
            
            for _ in range(needed):
                # 选择目标点作为移动终点
                if len(grid_stats[def_id]['target_idx']) == 0: continue
                target_coord = self.target_points[grid_stats[def_id]['target_idx'][0]]

                # 从最近的盈余网格寻找源点
                best_src_idx = -1
                min_dist = float('inf')
                
                found_in_surplus = None
                for sur_id in surplus_grids:
                    avail_indices = [i for i in grid_stats[sur_id]['initial_idx'].tolist() if i not in dispatched_indices]
                    if not avail_indices: continue

                    # 在GPU上批量计算距离
                    surplus_points = new_points[avail_indices]
                    dists = torch.norm(surplus_points - target_coord, dim=1)
                    
                    if dists.min() < min_dist:
                        min_dist = dists.min()
                        best_src_idx = avail_indices[dists.argmin()]
                        found_in_surplus = sur_id

                if best_src_idx != -1:
                    # 更新点的位置 (注意：这里简化了路径规划，实际应使用无碰撞路径)
                    src_idx_tensor = torch.tensor(best_src_idx, device=DEVICE)
                    path = torch.stack([new_points[src_idx_tensor], target_coord]) # 简化为直线
                    
                    new_points[src_idx_tensor] = target_coord
                    dispatched_indices.add(best_src_idx)
                    dispatch_map.append((best_src_idx, target_coord.cpu().numpy(), path.cpu().numpy()))

                    # 更新统计数据
                    grid_stats[found_in_surplus]['initial'] -= 1
                    grid_stats[def_id]['initial'] += 1
                    
        return new_points, dispatch_map

    def _hungarian_match_gpu(self, initial_points: torch.Tensor, grid_stats: dict):
        """GPU优化的匈牙利匹配"""
        match_results = {}
        for g_id, stat in grid_stats.items():
            if stat['target'] == 0 or stat['initial'] == 0:
                continue

            # 从全局张量中获取当前网格的点
            initials = initial_points[stat['initial_idx']]
            targets = self.target_points[stat['target_idx']]
            
            # 1. 在GPU上高效计算成本矩阵
            cost_matrix_gpu = torch.cdist(initials, targets, p=2)

            # 2. 将成本矩阵移至CPU以供scipy使用
            cost_matrix_cpu = cost_matrix_gpu.cpu().numpy()
            
            # 3. 在CPU上运行匈牙利算法求解器
            row_ind, col_ind = linear_sum_assignment(cost_matrix_cpu)
            
            match_results[g_id] = {
                'initial_indices': stat['initial_idx'][row_ind],
                'target_indices': stat['target_idx'][col_ind],
                'initials': initials[row_ind],
                'targets': targets[col_ind]
            }
        return match_results

    def _plan_paths_gpu(self, match_results: dict, max_step: float = 1.0, max_iter: int = 100):
        """
        混合路径规划：GPU生成初始路径，CPU执行高效的碰撞避免。
        """
        # ===================================================================
        # Part 1: GPU BATCH PATH GENERATION (您的代码中已经很快的部分)
        # ===================================================================
        all_starts, all_ends, g_map = [], [], {}
        path_idx = 0
        for g_id, result in match_results.items():
            if result['initials'].numel() == 0:
                continue
            num_paths_in_grid = result['initials'].shape[0]
            all_starts.append(result['initials'])
            all_ends.append(result['targets'])
            g_map[g_id] = slice(path_idx, path_idx + num_paths_in_grid)
            path_idx += num_paths_in_grid
        
        if not all_starts:
            return {}
        
        starts_tensor = torch.cat(all_starts, dim=0)
        ends_tensor = torch.cat(all_ends, dim=0)

        directions = ends_tensor - starts_tensor
        distances = torch.norm(directions, dim=1)
        directions = directions / (distances.unsqueeze(1) + 1e-9)
    
        num_steps = torch.ceil(distances / max_step).int()
        max_len = num_steps.max().item() if len(num_steps) > 0 and num_steps.max() > 0 else 1

        time_steps = torch.arange(max_len, device=DEVICE).float()
        paths_tensor = starts_tensor.unsqueeze(1) + time_steps.view(1, -1, 1) * max_step * directions.unsqueeze(1)

        end_mask = (time_steps.view(1, -1) * max_step) > distances.view(-1, 1)
        paths_tensor[end_mask] = ends_tensor.unsqueeze(1).expand(-1, max_len, -1)[end_mask]
    
        # ===================================================================
        # Part 2: Transfer to CPU and convert to original data structure
        # ===================================================================
        # 将Tensor转为NumPy数组列表，以匹配您原始代码的输入格式
        flat_paths = [p.cpu().numpy() for p in paths_tensor]

        # ===================================================================
        # Part 3: CPU COLLISION OPTIMIZATION (使用您原来的、高效的逻辑)
        # ===================================================================
        print("Optimizing path collisions on CPU (using original efficient logic)...")
    
        # 补齐所有轨迹到同样长度 (与您原始代码一致)
        maxlen = 0
        if flat_paths:
           maxlen = max(len(p) for p in flat_paths) if flat_paths else 0
           for i in range(len(flat_paths)):
               if len(flat_paths[i]) < maxlen:
                   last = flat_paths[i][-1]
                   pad = np.tile(last, (maxlen - len(flat_paths[i]), 1))
                   flat_paths[i] = np.vstack([flat_paths[i], pad])

        # 直接使用您原来的循环
        for _ in tqdm(range(max_iter), desc="Collision Iterations"):
            collision_found = False
            for t in range(maxlen):
                pos_dict = {}
                for i, p in enumerate(flat_paths):
                    # 使用 p[t] 而非 p[min(t, len(p)-1)] 因为已经补齐
                    key = tuple(np.round(p[t], 4))
                    if key in pos_dict:
                        collision_found = True
                        if t + 1 < maxlen:
                            # 暂停一帧
                            flat_paths[i][t + 1:] = flat_paths[i][t:-1]
                    else:
                        pos_dict[key] = i
            if not collision_found:
                print(f"Collision optimization converged after {_ + 1} iterations.")
                break
            
        # ===================================================================
        # Part 4: Convert back to the required dictionary format
        # ===================================================================
        new_all_paths = {}
        for g_id, path_slice in g_map.items():
            new_all_paths[g_id] = flat_paths[path_slice]
        
        return new_all_paths

    def run(self, max_step: float = 1.0): # 添加 max_step 参数
        """执行完整的路径规划流程"""
        # 分配点到网格
        initial_grid_ids = self._assign_points_to_grids_gpu(self.initial_points)
        target_grid_ids = self._assign_points_to_grids_gpu(self.target_points)
        
        # 统计
        grid_stats = self._compute_grid_stats_gpu(initial_grid_ids, target_grid_ids)
        
        # 调度 (使用混合模式)
        # 注意：为简化，此处的调度逻辑比您原始的要简单。重点是展示如何加速。
        print("Running Tetris Dispatch...")
        dispatched_points, dispatch_map = self._tetris_dispatch_hybrid(self.initial_points, grid_stats)
        
        # 重新统计调度后的点
        dispatched_grid_ids = self._assign_points_to_grids_gpu(dispatched_points)
        dispatched_stats = self._compute_grid_stats_gpu(dispatched_grid_ids, target_grid_ids)

        # 匹配
        print("Running Hungarian Match...")
        match_results = self._hungarian_match_gpu(dispatched_points, dispatched_stats)

        # 路径规划
        print("Planning Paths...")
        # 将 max_step 传递给路径规划函数
        all_paths = self._plan_paths_gpu(match_results, max_step=max_step)

        return dispatched_points, match_results, all_paths, dispatch_map


# 修改主函数 frame_generation_gpu
def frame_generation_gpu_(
    init_image_path,
    target_image_path,
    output_path="./data/path_gpu",
    only_matched: bool = False,
    frames: str | int = "all",            # ← 新增：同上
):
    """
    使用GPU加速的主函数 (已修正)
    """
    initial_points_np = read_target_points_from_image(init_image_path)
    target_points_np = read_target_points_from_image(target_image_path)
    
    start_time = time.time()
    
    planner = PathPlannerGPU(
        initial_points=initial_points_np,
        target_points=target_points_np,
        canvas_size=1024,
        grid_num=4
    )
    
    # 注意：这里我们将 max_step 设置为 1.0 以匹配原始CPU代码的行为
    dispatched_points_gpu, match_results, all_paths, dispatch_map = planner.run(max_step=1.0)

    end_time = time.time()
    print(f"GPU路径匹配运行时长: {end_time - start_time:.3f} 秒")

    print("Exporting frames...")
    
    # 【关键补充】处理 only_matched 逻辑
    if only_matched:
        # 仅保留那些参与了匹配的初始点作为“静止点”背景
        matched_initial_indices = set()
        for result in match_results.values():
            # .tolist() is needed to add tensor indices to a set
            matched_initial_indices.update(result['initial_indices'].cpu().tolist())
        
        # 确保索引是有效的
        if matched_initial_indices:
            points_for_export = dispatched_points_gpu[list(matched_initial_indices)].cpu().numpy()
        else:
            points_for_export = np.array([])
    else:
        # 使用调度后的所有点作为背景
        points_for_export = dispatched_points_gpu.cpu().numpy()

    export_timesteps_to_tif(
        all_paths=all_paths,
        initial_points=points_for_export,
        canvas_size=1024,
        out_dir=output_path,
        frames=frames                      # ← 透传
    )

def frame_generation_gpu(
    init_image,
    tgt_image,
    # output_path="./data/path_gpu",
    only_matched: bool = False,
    frames: str | int = "all",            # ← 新增：同上
)-> List[np.ndarray]:
    """
    haiteng update for disk-free data pipeline
    使用GPU加速的主函数 (已修正)
    """
    initial_points_np = read_target_points_from_image(init_image)
    target_points_np = read_target_points_from_image(tgt_image)
    
    # start_time = time.time()
    
    planner = PathPlannerGPU(
        initial_points=initial_points_np,
        target_points=target_points_np,
        canvas_size=1024,
        grid_num=4
    )
    
    # 注意：这里我们将 max_step 设置为 1.0 以匹配原始CPU代码的行为
    dispatched_points_gpu, match_results, all_paths, dispatch_map = planner.run(max_step=1.0)

    # end_time = time.time()
    # print(f"GPU路径匹配运行时长: {end_time - start_time:.3f} 秒")

    print("Exporting frames...")
    
    # 【关键补充】处理 only_matched 逻辑
    if only_matched:
        # 仅保留那些参与了匹配的初始点作为“静止点”背景
        matched_initial_indices = set()
        for result in match_results.values():
            # .tolist() is needed to add tensor indices to a set
            matched_initial_indices.update(result['initial_indices'].cpu().tolist())
        
        # 确保索引是有效的
        if matched_initial_indices:
            points_for_export = dispatched_points_gpu[list(matched_initial_indices)].cpu().numpy()
        else:
            points_for_export = np.array([])
    else:
        # 使用调度后的所有点作为背景
        points_for_export = dispatched_points_gpu.cpu().numpy()

    # export_timesteps_to_tif(
    #     all_paths=all_paths,
    #     initial_points=points_for_export,
    #     canvas_size=1024,
    #     out_dir=output_path,
    #     frames=frames                      # ← 透传
    # )
    return export_timesteps(
        all_paths=all_paths,
        initial_points=points_for_export,
        canvas_size=1024,
        # out_dir=output_path,
        frames=frames                      # ← 透传
    )
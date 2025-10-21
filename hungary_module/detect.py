import numpy as np
# import cv2
# import imageio.v2 as imageio


def image_process(
    image, nx, ny, x0, y0, x1, y1, x2, y2, x3, y3,
    rec_x, rec_y, count_threshold,
    gap_pixels=0,
    out_tif_path=None,
    point_value=255
):
    """
    改进版光镊掩模生成与原子判断 + 点阵间距插入 + 1024x1024 居中零填充并保存TIF

    新增参数:
    - gap_pixels: 非负整数。用于在检测结果的相邻点之间插入的空像素数量。
                  例如 ny=10 且 gap_pixels=2，则最终行方向尺寸为 10 + (10-1)*2 = 28。
    - out_tif_path: 若提供路径，则会将插入间距后的点阵图像居中 zero-padding 成 1024×1024，
                    并保存为该路径（.tif）。
    - point_value: 输出点阵中“点”的强度值（默认255）。背景为0。

    返回:
    - mask: 与输入图像同尺寸的3×3掩模合集（0/1）
    - atom_array: (ny, nx) 的0/1阵列，表示检测结果
    - lattice_img: 插入间距后的点阵图像（uint8，值为0或point_value）
    - padded_1024: 若 out_tif_path 非空，返回 1024×1024 的居中零填充图（uint8）；否则为 None
    """
    image = image.astype(float)

    mask = np.zeros_like(image, dtype=np.uint8)
    atom_array = np.zeros((ny, nx), dtype=np.uint8)

    # 基矢增量计算
    dx_xi = (x2 - x1) / (nx - 1) if nx > 1 else 0.0
    dy_xi = (y2 - y1) / (nx - 1) if nx > 1 else 0.0
    dx_yi = (x3 - x1) / (ny - 1) if ny > 1 else 0.0
    dy_yi = (y3 - y1) / (ny - 1) if ny > 1 else 0.0

    H, W = image.shape

    for i in range(nx):  # i -> x方向索引（列）
        for j in range(ny):  # j -> y方向索引（行）
            # 计算左上角坐标（接近 MATLAB 的 round 与 1-based 转 0-based）
            x = x0 + round(j * dx_yi + i * dx_xi)
            y = y0 + round(j * dy_yi + i * dy_xi)

            # 目标子块范围（3×3，对应 rec_x=2, rec_y=2）
            x_end = x + rec_x + 1
            y_end = y + rec_y + 1

            # 边界保护（注意原代码里 mask 用了 y-1:x-1 的区域）
            if x_end > W or y_end > H or x < 1 or y < 1:
                continue

            # 设置掩模区域（-1 因为原始写法偏移了 1）
            mask[y-1:y_end-1, x-1:x_end-1] = 1

            # 原子存在判断（背景减法与线性转换保持你原来的写法）
            # 注：原注释里“220为背景噪声”与代码中的 800 不一致，这里按代码保持 800
            cell = (image[y:y_end, x:x_end] - 800) / 0.9 * 0.1
            if np.sum(cell) > count_threshold:
                atom_array[j, i] = 1
            else:
                atom_array[j, i] = 0

    # === (1) 按 gap_pixels 在相邻点之间插入空像素，生成点阵图像 ===
    lattice_img = atom_array_to_spaced_image(atom_array, gap_pixels, point_value=point_value)

    # === (2) 以 ny×nx 总阵列为中心，做 zero-padding 成 1024×1024，并保存 TIF（可选）===
    # padded_1024 = None
    padded_1024 = center_pad_to_1024(lattice_img)
    # if out_tif_path is not None:
    #     # 保存为 TIF（灰度）
    #     imageio.imwrite(out_tif_path, padded_1024.astype(np.uint8))

    return mask, atom_array, lattice_img, padded_1024


def atom_array_to_spaced_image(atom_array, gap_pixels, point_value=255):
    """
    将 (ny, nx) 的 0/1 阵列变为带间距的点阵图像：
    相邻点之间插入 gap_pixels 个 0 像素。
    点本身为单像素（值=point_value）；背景为0。
    """
    ny, nx = atom_array.shape
    gap = int(gap_pixels)
    if gap < 0:
        raise ValueError("gap_pixels 必须是非负整数")

    # 计算插入后的尺寸
    out_h = ny + (ny - 1) * gap if ny > 0 else 0
    out_w = nx + (nx - 1) * gap if nx > 0 else 0

    lattice = np.zeros((out_h, out_w), dtype=np.uint8)

    # 将 1 的位置映射到插入后的网格点 (j*(gap+1), i*(gap+1))
    step = gap + 1
    ys, xs = np.nonzero(atom_array)
    for j, i in zip(ys, xs):
        yy = j * step
        xx = i * step
        lattice[yy, xx] = point_value

    return lattice


def center_pad_to_1024(img):
    """
    将任意二维数组 img 居中零填充/对齐为 1024×1024。
    若 img 尺寸大于 1024×1024，抛出错误，提示调整 gap 或阵列大小。
    """
    h, w = img.shape
    target = 1024
    if h > target or w > target:
        raise ValueError(
            f"带间距后的尺寸为 {h}x{w}，已超过 1024×1024。请减小 gap_pixels 或减小阵列大小。"
        )
    pad_top = (target - h) // 2
    pad_bottom = target - h - pad_top
    pad_left = (target - w) // 2
    pad_right = target - w - pad_left
    padded = np.pad(img, ((pad_top, pad_bottom), (pad_left, pad_right)), mode='constant', constant_values=0)
    return padded


# ================== 验证测试 ==================
def test_corrected():
    # 创建带有特征点的测试图像
    test_img = np.zeros((256, 256), dtype=np.uint16)
    test_img[9:12, 99:102] = 1000
    test_img[99:102, 9:12] = 1500

    mask, atoms, lattice, padded = image_process(
        image=test_img,
        nx=10, ny=10,
        x0=9, y0=9,
        x1=10, y1=10,
        x2=100, y2=10,
        x3=10, y3=100,
        rec_x=2, rec_y=2,
        count_threshold=50,
        gap_pixels=2,                          # 新增：相邻点插入空像素个数
        out_tif_path='output_1024x1024.tif',   # 新增：保存路径（TIF）
        point_value=255
    )

    print("原子阵列检测结果（ny×nx，0/1）:\n", atoms)
    print("插入间距后的尺寸:", lattice.shape)
    print("输出 1024×1024 是否生成：", padded is not None)

    # 可视化
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 4, figsize=(18, 4))
    ax[0].imshow(test_img, cmap='gray');       ax[0].set_title('input')
    ax[1].imshow(mask, cmap='gray');           ax[1].set_title('3x3 mask (sum)')
    ax[2].imshow(lattice, cmap='gray');        ax[2].set_title(f'spaced lattice (gap={2})')
    ax[3].imshow(padded, cmap='gray');         ax[3].set_title('center padded to 1024')
    for a in ax: a.axis('off')
    plt.tight_layout(); plt.show()


# if __name__ == "__main__":
#     test_corrected()

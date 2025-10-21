#%%
import matlab.engine
import numpy as np
from PIL import Image
from .gen_frame_gpu import frame_generation_gpu
from .inference import pre_compensate
from .detect import image_process
import tifffile
import time
import torch
import torch.fft as tfft
from typing import List, Tuple
import multiprocessing.connection





def hungary_frame_to_moves(frame, tgt_arr) -> List[np.ndarray]:
    _,_,_, init_arr = image_process(
            image=frame,
            nx=2, ny=10,
            x0=171, y0=126,
            x1=172, y1=127,
            x2=182, y2=126,
            x3=178, y3=216,
            rec_x=2, rec_y=2,
            count_threshold=20,
            gap_pixels=8,                 # 相邻点插入空像素个数
            # out_tif_path=INIT_IMAGE_PATH, # 保存路径（TIF）
            point_value=255)

    lst_canvases = frame_generation_gpu(init_arr, tgt_arr, 
                                        only_matched=True, frames='all')

    phase_conv_inputs = pre_compensate(lst_canvases)
    # print(type(phase_conv_inputs))
    # print(type(phase_conv_inputs[0]))
    return phase_conv_inputs

def hungary_frame_to_masks(
        frame, tgt_arr, arr_correct, arr_origin,
        conn: multiprocessing.connection.Connection,
        eng : matlab.engine.matlabengine.MatlabEngine | None = None,
        py_return_list: bool = False,
        ) -> Tuple[None|List[np.ndarray], float, float]:
    
    t0 = time.time()
    phase_conv_inputs = hungary_frame_to_moves(frame, tgt_arr)
    n_masks = len(phase_conv_inputs)
    time_hungary = time.time() - t0

    t0 = time.time()
    if eng:
        lst_masks = eng.wgs_matlab(arr_origin, phase_conv_inputs, arr_correct)
        lst_masks =  [np.array(elm) for elm in lst_masks]
        time_mask_conv = time.time() - t0
        # return lst_masks, time_hungary, time_mask_conv
    else:
        lst_masks = wgs_gpu_arrays(arr_origin, phase_conv_inputs, arr_correct, conn, return_list = py_return_list) # if py_return_list is False, the lst_masks is empty, the func sends masks directly to artiq one-by-one
        time_mask_conv = time.time() - t0
    return lst_masks, n_masks, time_hungary, time_mask_conv
        


def _to_tensor(arr: np.ndarray, device, dtype=torch.float32) -> torch.Tensor:
    return torch.from_numpy(arr).to(device=device, dtype=dtype, non_blocking=True)

def _fftshift2(x: torch.Tensor) -> torch.Tensor:
    return torch.fft.fftshift(x, dim=(-2, -1))

@torch.no_grad()
def wgs_gpu_arrays(
    origin_phase_gray: np.ndarray,
    tif_list: List[np.ndarray],
    correction_gray: np.ndarray,
    conn: multiprocessing.connection.Connection,
    return_list = False,
    iters: int = 20,
    a: float = 0.9,              # threshold factor; larger ⇒ update more
    beta: float = 0.5,           # gg exponent (sqrt-like)
    realx: float = 1.28,
    realy: float = 1.28,
    sigma: float = 0.4,
    use_cuda_if_available: bool = True,
)-> None | List[np.ndarray]:
    """
    Pure-array API (no file I/O). Returns a list of uint8 (1024x1272).
    origin_phase_gray: (1024,1024) uint8/float in 0..255
    tif_list: list of (1024,1024) target intensity arrays
    correction_gray: (1024,1272) uint8/float in 0..255
    """
    H, W = 1024, 1024
    assert origin_phase_gray.shape == (H, W), f"origin_phase_gray must be (1024,1024), got {origin_phase_gray.shape}"
    assert correction_gray.shape == (H, 1272), f"correction must be (1024,1272), got {correction_gray.shape}"
    for i, t in enumerate(tif_list):
        if t.shape != (H, W):
            raise ValueError(f"tif_list[{i}] must be (1024,1024), got {t.shape}")

    device = torch.device('cuda' if (use_cuda_if_available and torch.cuda.is_available()) else 'cpu')

    # Gaussian input amplitude (sqrt of intensity)
    x = np.linspace(realx / W, realx, W, dtype=np.float64)
    y = np.linspace(realy / H, realy, H, dtype=np.float64)
    X, Y = np.meshgrid(x, y)
    x0, y0 = realx / 2.0, realy / 2.0
    res = ((X - x0) ** 2 + (Y - y0) ** 2) / (sigma ** 2)
    amp_in_np = np.sqrt(np.exp(-res)).astype(np.float32)

    amp_in = _to_tensor(amp_in_np, device)
    correction_t = _to_tensor(correction_gray.astype(np.float32), device)

    # origin phase (0..255 → 0..2π)
    origin_phase_gray = origin_phase_gray.astype(np.float32)
    phase_prev = _to_tensor(origin_phase_gray, device) * (2.0 * np.pi / 255.0)
    
    if return_list:
        out_list = []
    else:
        conn.send(len(tif_list))

    for intensity_np in tif_list:
        intensity_np = intensity_np.astype(np.float64)
        # target amplitude: sqrt(intensity) is more stable
        Amplitude_np = np.sqrt(np.maximum(intensity_np, 0.0))
        s = Amplitude_np.sum()
        if s <= 0:
            Amplitude_np = np.sqrt(intensity_np + 1e-12)
            s = Amplitude_np.sum()
            if s <= 0:
                raise ValueError("Target intensity is all zeros.")
        Amplitude_np = (Amplitude_np / s).astype(np.float32)

        Amplitude = _to_tensor(Amplitude_np, device)
        mask = Amplitude > 0

        g0 = amp_in * torch.exp(1j * phase_prev)
        g0 = g0.to(torch.complex64)

        for _ in range(iters):
            phase_interval = torch.angle(g0)

            g0s = _fftshift2(g0)
            G0 = tfft.fft2(g0s)
            G0 = _fftshift2(G0)

            absG0 = torch.abs(G0)
            sum_abs = torch.sum(absG0)
            G0 = torch.where(sum_abs > 0, G0 / sum_abs, G0)

            ang = torch.exp(1j * torch.angle(G0))

            denom_abs = absG0.clone()
            denom_abs = torch.where(denom_abs == 0, torch.ones_like(denom_abs), denom_abs)
            ratio = (Amplitude / denom_abs).clamp_(0.2, 5.0)
            ratio = ratio.pow(beta).to(torch.complex64)
            gg = torch.where(mask, ratio, torch.ones_like(ratio))

            G0_new = gg * Amplitude.to(torch.complex64) * ang
            g0_new = tfft.ifft2(_fftshift2(G0_new))
            g0_new = _fftshift2(g0_new)

            ang_interval = torch.angle(g0_new)
            delta = torch.abs(ang_interval - phase_interval)
            delta = torch.remainder(delta, 2.0 * np.pi)
            keep_old = delta >= (a * 2.0 * np.pi)
            ang_used = torch.where(keep_old, phase_interval, ang_interval)

            g0 = amp_in * torch.exp(1j * ang_used)

        phase_final = torch.remainder(torch.angle(g0), 2.0 * np.pi)
        phase_prev = phase_final

        top = torch.cat([phase_final, phase_final], dim=1)
        bottom = torch.cat([phase_final, phase_final], dim=1)
        interval = torch.cat([top, bottom], dim=0)
        aaa = interval[:H, :1272]

        gray = torch.remainder(aaa, 2.0 * np.pi) * (255.0 / (2.0 * np.pi))
        out = torch.remainder(gray + correction_t, 255.0)
        out_np = out.detach().cpu().numpy().astype(np.uint8)
        if return_list:
            out_list.append(out_np)
        else:
            conn.send(out_np)
    if return_list:
        return out_list

# eng = matlab.engine.start_matlab()
# eng.exit()
#%%
if __name__ == '__main__':
    my_test_frame = tifffile.imread(r'D:\codes\预补偿代码_haiteng\camframe_29moves.tif')
    tgt_arr = tifffile.imread(r'D:\codes\预补偿代码_haiteng\target_arr.tif')
    arr_correct = np.array(Image.open(r'Z:\实验数据\2025\10月\10.9data\correction.bmp'))
    arr_origin = np.array(Image.open(r'Z:\实验数据\2025\10月\10.9data\0_10241024.bmp'))
    
    result1 = hungary_frame_to_masks(my_test_frame, tgt_arr, arr_correct, arr_origin)
    for i, (im1, im2) in enumerate(zip(result1, result2)):
        tifffile.imwrite(f'{i }_im1.tif', im1)

        tifffile.imwrite(f'{i }_im2.tif', im2)
    # print(im1.dtype)
    # print(im2.dtype)
    # ax.imshow(im1)
    # fig, ax = plt.subplots()
    # ax.imshow(im2)
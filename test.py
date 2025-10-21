#%%
from hungary_module import hungary_frame_to_masks
import tifffile
from PIL import Image
import numpy as np
import matlab.engine

my_test_frame = tifffile.imread(r'D:\codes\预补偿代码_haiteng\camframe_29moves.tif')
tgt_arr = tifffile.imread(r'D:\codes\预补偿代码_haiteng\target_arr.tif')
arr_correct = np.array(Image.open(r'Z:\实验数据\2025\10月\10.9data\correction.bmp'))
arr_origin = np.array(Image.open(r'Z:\实验数据\2025\10月\10.9data\0_10241024.bmp'))

eng = matlab.engine.start_matlab()
eng.addpath('hungary_module')
lst_masks, n_masks, hungary_time, mask_conv_time = hungary_frame_to_masks(
    my_test_frame, tgt_arr, arr_correct, arr_origin, 
    conn = None, py_return_list=True)
eng.exit()
#%%
for i, im in enumerate(lst_masks):
    tifffile.imwrite(f'{i }_im1.tif', im)

    # tifffile.imwrite(f'{i }_im2.tif', im2)

print(hungary_time)
print(mask_conv_time)
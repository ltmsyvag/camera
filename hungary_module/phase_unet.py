import torch
import torch.nn as nn
import torch.nn.init as init

# ---------------------- 基础卷积块 ---------------------- #
def conv_block(cin, cout, k=3, groups=1):
    pad = k // 2
    return nn.Sequential(
        nn.Conv2d(cin, cout, k, padding=pad, bias=False, groups=groups),
        nn.BatchNorm2d(cout),
        nn.LeakyReLU(negative_slope=0.02, inplace=True),

        nn.Conv2d(cout, cout, k, padding=pad, bias=False, groups=groups),
        nn.BatchNorm2d(cout),
        nn.LeakyReLU(negative_slope=0.02, inplace=True)
    )


# --------------------------- PhaseNet-Lite (UNet-like) --------------------------- #
class PhaseUNet(nn.Module):
    """
    1    ── conv_block 32ch ── c1
    │                         ↑
    2    ── conv_block 64ch ── c2 ─┐
    │                         ↑   │  skip
    3    ── conv_block 128ch ── c3 │
    │                             │
    4    ── conv_block 64ch  ←─ concat(c3,c2)  ── d2
    5    ── conv_block 32ch  ←─ concat(d2,c1)  ── d1
    out  ── 1×1 conv  → Pred
    * 全程不改变分辨率；仅 channel 变化 & 两次 skip concat
    """

    def __init__(self,
                 in_channels: int = 1,
                 out_channels: int = 1,
                 base_ch: int = 32,
                 use_tanh_head: bool = False):
        super().__init__()

        self.enc1 = conv_block(in_channels,  base_ch)          # 32
        self.enc2 = conv_block(base_ch,      base_ch * 2)      # 64
        self.enc3 = conv_block(base_ch * 2,  base_ch * 4)      # 128

        # decoder (same spatial size, concat skip)
        self.dec2 = conv_block(base_ch * 4 + base_ch * 2, base_ch * 2, groups=4)
        self.dec1 = conv_block(base_ch * 2 + base_ch,     base_ch,     groups=4)

        self.head = nn.Conv2d(base_ch, out_channels, 1)
        self.use_tanh_head = use_tanh_head
        self.apply(self._init_weights)

    # ------------------- helpers ------------------- #
    @staticmethod
    def _init_weights(m):
        if isinstance(m, nn.Conv2d):
            alpha = 0.02                               # 你的 negative_slope
            init.kaiming_uniform_(m.weight,
                                  a=alpha,             # or param=alpha
                                  mode="fan_in",
                                  nonlinearity="leaky_relu")

    # ------------------- forward ------------------- #
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        c1 = self.enc1(x)                # B,32,32,32
        c2 = self.enc2(c1)               # B,64,32,32
        c3 = self.enc3(c2)               # B,128,32,32

        d2 = self.dec2(torch.cat([c3, c2], dim=1))   # B,64,32,32
        d1 = self.dec1(torch.cat([d2, c1], dim=1))   # B,32,32,32

        out = self.head(d1)              # B,1,32,32
        if self.use_tanh_head:
            out = 0.35 * torch.tanh(out) + 1
        return out

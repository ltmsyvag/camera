function out_put_list = wgs_matlab(origin_phase,tif_list,correction)
    origin_phase = double(origin_phase);
    for i = 1:length(tif_list)
        tif_list{i} = double(tif_list{i});
    end
    correction = double(correction);
    %--------------生成高斯光-------------------
    realx = 1.28;
    realy = 1.28;
    sizex = 1024;
    sizey = 1024;
    x = linspace(realx/sizex,realx,sizex);
        y = linspace(realy/sizey,realy,sizey);
        [X,Y] = meshgrid(x,y);
        x0 = 1.28/2;                     % center
        y0 = 1.28/2;                     % center
        sigma = 0.4;                         % beam waist radius
        A = 1;                      % peak of the beam 
        res = ((X-x0).^2 + (Y-y0).^2)./(sigma^2);
        input_intensity =sqrt(A  * exp(-res));%代入的是振幅，所以要对光强I开方
    a=0.8;
    out_put_list = cell(length(tif_list),1);
    for n_gs = 1:length(tif_list)
        %--------------GS算法-------------------
        intensity=tif_list{n_gs};  % 获取图像完整的路径名以及读取文件
        Amplitude = intensity/sum(intensity,"all");    %归一化
        if n_gs ==1
            phase = double(origin_phase)/255*2*pi;
        else
            phase = bbb; %以上一次的输出相图作为初始迭代的条件
        end
        g0_GS = input_intensity.*exp(1i*phase);            %GS算法初始复振幅分布
        index=find(Amplitude~=0);
        len=length(index);
        gg=ones(sizex,sizey);
        itera  = 20;
        for n = 1:itera    %设置最大迭代次数 
        %  GS算法n
           phase_interval = angle(g0_GS);
           g0_GS=fftshift(g0_GS);
           G0_GS = fft2(g0_GS);   %傅立叶变换到频域
           G0_GS=fftshift(G0_GS);
           G0_GS=G0_GS/sum(abs(G0_GS),'all');
           ang=G0_GS./abs(G0_GS);
           for jj=1:1:len
               gg(index(jj))=(Amplitude(index(jj))/abs(G0_GS(index(jj))))^1*gg(index(jj));
           end
           G0_GSNew = gg.*Amplitude.*ang; %取相位值,频域作全预期幅值约束，相位全息图
           G0_GSNew=fftshift(G0_GSNew);
           g0_GSNew = ifft2(G0_GSNew);      %逆傅里叶变换返回空域
           g0_GSNew=fftshift(g0_GSNew);
           ang_interval = angle(g0_GSNew);
           matirx_interval=abs(ang_interval-phase_interval);
           index_interval = find(matirx_interval>=a*2*pi);
           ang_interval(index_interval)=phase_interval(index_interval);
           g0_GS=input_intensity.*exp(1i*ang_interval); %直接用初始振幅约束，不做改变

        end
        phase=angle(g0_GS);
        bbb=mod(phase,2*pi);
        interval=[phase,phase;
            phase,phase];
        aaa=interval(1:1024,1:1272);
        holo=uint8(mod(mod(aaa,2*pi)*255/(2*pi) + correction,255));
        out_put_list{n_gs} = holo;
    end
end
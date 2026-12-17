# -*- coding: utf-8 -*-
"""vqlib —— 视频题库提取内核。

模块划分：
    env        运行环境自检与依赖自举（ffmpeg / OCR 引擎 / 字体）
    video      视频元信息读取与按时间点抽帧（统一封装 ffmpeg）
    ocr        OCR 引擎封装（RapidOCR 优先，缺失时降级为外部转写）
    detect     版式探测：定位题号行与正文区
    segment    场景切换检测 + 题号锚定，生成「题号 -> 时间」映射
    extract    按映射导出题目裁切图
    transcribe OCR 转写并解析为结构化题目
    model      题目数据模型与校验
    render     Word 文档渲染（封面 / 分题型正文 / 答题卡 / 答案区）
    qc         交付前质检
    cli        命令行入口
"""

__version__ = "1.0.0"

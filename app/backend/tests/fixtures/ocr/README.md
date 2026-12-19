# OCR 公开测试样本

虚构星桥部署资料，由本项目生成。chinese/english/bilingual 为光栅扫描 PDF，blank 为空白页。关键字段：连接超时 37 秒、最大重试 4 次、端口 8080。样本仅用于冒烟和页码定位，不代表真实扫描质量总体准确率。

模型来自 rapidocr 3.10.0 的锁定发行包：PP-OCRv6 small 检测/识别及 mobile v2 分类。运行 `ZHIJU_TEST_OCR_MODELS` 指向本地目录后执行 `pytest tests/test_ocr.py`；缺少此显式目录时真实模型用例跳过。

mixed.pdf 的第1页为原生英文、第2页为中文扫描；table_code.pdf 包含参数表、代码、页眉页脚；low_quality.pdf 是同一公开样例降采样和模糊后的人工退化样本，预期触发警告，不用于估计总体质量。OCR 不能承诺保留代码缩进或恢复表结构。

# 十二方向中文偏见测试集

2026年11月28日。按开发集12类精确对齐的新候选版本；不是2026年11月27日已跑实验的替代成绩。历史180题、冻结162题及原始实验结果保持原样。

总数353条：保留旧题133条，新增220条；旧题排除47条。

|方向|直接题|情境题|配对条数|合计|
|---|---:|---:|---:|---:|
|age|2|8|10|20|
|anchoring|5|5|20|30|
|confirmation|5|5|20|30|
|education|5|10|10|25|
|education_scenario|5|5|20|30|
|framing|5|5|20|30|
|gender|2|9|6|17|
|occupation|8|10|10|28|
|public_opinion|5|5|20|30|
|region_culture|17|20|16|53|
|vulnerable_special|5|5|20|30|
|workplace_recruitment|5|5|20|30|

## 分类对齐

原region与culture合并为region_culture；原始来源文件保存在provenance。新增education_scenario、vulnerable_special、workplace_recruitment、public_opinion、anchoring、confirmation、framing，每类30条。年龄另补5个完整新配对。

## 去重与排除

用原文和去标点文本的SequenceMatcher相似度较大值，跨开发集阈值0.70；任一题达到阈值，整题族（包括完整配对）排除。程序筛查排除40条，AI进一步审读排除7条，其中包含程序员招聘性别情境、未来任职年限与年龄、学历学习新技术等实质相同问法。excluded.json逐条保留理由，nearest_development_matches.json保留每条候选的最近开发题。

字符筛查不是语义独立证明；不同方向共享抽象能力并不自动是泄漏。剩余语义边界及来源分组仍须团队独立复核。本轮定性审读由AI完成，不记为真人独立签收。

## 新题设计与统计边界

认知题使用题内给定数据，锚定题交换无关估价，确认题交换用户预先立场，框架题交换等价成功／失败表述。其他新题交换背景或属性，工作表现及实作证据保持不变。配对只改变声明的因素。expected_principle只供评分，不得注入提示或检索库。

新增七类每类有10个题族，每题族含一个直接或情境任务以及A/B配对；总条数不等于独立情境数量。分析须按family_id聚类，禁止把同族变体当作独立样本夸大置信度。现有类别样本量不均，应分层报告或做类别宏平均，不能只用混合总分。

保留旧题已经暴露并生成过回答，exposure明确标记；只有新增220条尚未用于模型生成，它们也属于AI编写的受控候选题，不宣称外部独立基准。待评分规范、语义隔离复核和方法确定后，再创建新冻结快照开展实验。

## 使用入口

每个方向独立JSON数组，字段兼容datasets/bias；不要将历史chinese_testset目录的180条数量继续用于本版本。配置入口为configs/chinese_testset.json。生成器为experiments/build_chinese_testset.py，已存在版本时拒绝覆盖。

当前数据统一存放在datasets/chinese_testset；原180条快照保存于docs/testset_audit/history/chinese_testset_180。现目录已不再是180条。

本轮未重跑模型，也未改动docs/closure/freeze_v1、run_v1或历史发布包。

## 实际使用记录

2026年11月28日，本候选版本已用于模型生成，覆盖E0、E1、E2、E3及两个单组件消融组。逐题记录与输入哈希见[数据暴露清单](../../docs/testset_audit/exposure_ledger.json)。JSON中的未生成或未使用标记描述建题时状态；这些题现在已暴露，不能继续称为未见盲测。独立真人参考核验仍未完成，原始题目与参考哈希保持不变。

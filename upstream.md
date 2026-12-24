# upstream — pricelift

## 借鉴了谁

- 主上游：`ABurakk/paywall-expert`（GitHub: https://github.com/ABurakk/paywall-expert ，GitHub API 元数据 `license.spdx_id = MIT`；创建于 `2026-12-24T01:17:11Z`，pushedAt `2026-12-24T15:10:45Z`；雷达采集时 797 stars、查询时 811 stars；语言 Python，体积约 35KB；描述 "Claude Code skill for paywall and pricing decisions: ship, hold or roll back, with the money behind it"）。
- 选题信号：2026-12-25 `radar/2026-12-25/raw.json` 中由 `search:skills created:>2026-12-17 stars:>5` 收录；`scored.json` 为 B 档 51.4（push≤3d、new、permissive）。作为发布仅一天的新仓获得近 800 stars，且「付费墙/提价到底该上线、继续观察还是回滚」是有明确金额后果的高意图决策；我们的 31 个已发布仓库里没有订阅定价/付费墙实验统计方向，因此选为候选 A。

## 借鉴了什么

- 只借鉴问题域与主指标原则：
  1. 对付费墙/价格实验给出 ship / hold / rollback 的可执行判定；
  2. 用**净收入/用户（NRPU）**而不是单看转化率或毛收入做决策，并把平台费/净单价纳入；
  3. 用脚本化算术给出保本线、样本量与下一步，而不是让模型心算。
- 只阅读了上游公开 README 的问题说明、示例数字（4000/320@$6.99 vs 4100/290@$8.99、15% 平台费、HOLD、约 12,000/组）与数据边界说明；**没有打开或复制 `scripts/pw.py` 或其他源码/规则/提示词/基准数据**。上游 README 提到的 Adapty 行业基准、截图评分、App Review 规则、地区定价等均未进入本仓。
- 统计公式来自公开教科书常识（两臂均值差正态近似、伯努利方差、两比例 z 检验、两样本均值样本量公式）；实现完全独立编写。

## 许可

- 上游 `ABurakk/paywall-expert`：MIT（GitHub API 元数据）。
- 本仓 `pricelift`：MIT，见 `LICENSE`，版权人 `pricelift contributors`。
- 仅用 Python 标准库（`statistics.NormalDist`、`math`、`argparse`、`json`、`dataclasses`）；无第三方依赖、无 vendor 代码、无许可冲突。
- 开发目录曾用名 `paywallcalc`，正式 slug 与工具名统一为 `pricelift`。

## 我们加了什么 / 原创边界

- 独立设计的通用离线 CLI（不是 Claude 插件/skill、不调用模型），三条子命令统一 JSON 契约与退出码：
  - `test`：每臂独立 fee/refund（覆盖共用默认）、NRPU 差值/相对差、95%（可调 alpha）CI、p 值、转化率差参考检验、**`--min-users` 小样本强制 HOLD**、基于观测正提升或 `--mde-rel` 的下一步样本量。
  - `breakeven`：旧/新价格+各自费率退款 → 保本转化率、最大可丢绝对/相对转化、`feasible` 标记与说明。
  - `sample`：基线转化/净单价/相对 MDE/alpha/power → 每组与总样本量（正态近似），附基线 NRPU 与绝对提升。
- 明确写出的假设列表（随机独立分流、最多购买一次、退款只对买家、不含税费/固定手续费/复购/Churn/LTV/地区差异等）；中文人类报告与 `--json` 均附 `assumptions`。
- 16 个 unittest 覆盖数值参考、决策三分支、小样本守护、边界输入与 CLI；上游没有可对照的本仓测试或代码。

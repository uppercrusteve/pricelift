# pricelift [![CI](https://github.com/uppercrusteve/pricelift/actions/workflows/ci.yml/badge.svg)](https://github.com/uppercrusteve/pricelift/actions/workflows/ci.yml)

把订阅付费墙 A/B 实验、涨价保本线和样本量规划算清楚的确定性离线 CLI：以**净收入/用户（NRPU）**为主指标给出 SHIP / HOLD / ROLLBACK，不靠模型心算。

> **TL;DR (English):** pricelift is a zero-dependency, offline Python CLI for subscription pricing and paywall decisions. `test` compares two randomized arms on net revenue per user (NRPU), with a confidence interval, p-value, small-sample guardrail and SHIP/HOLD/ROLLBACK verdict; `breakeven` computes how much conversion a price increase can lose before revenue per user drops; `sample` estimates users per arm needed to detect a relative NRPU lift. It is deterministic arithmetic under explicit assumptions, not a forecast, a pricing benchmark, or financial advice.

## 做什么

- **`test`：两组分流实验的 NRPU 决策**
  - 输入每个 arm 的用户数、买家数、价格，以及平台/支付费率 `fee`（如 0.15=15%）和买家退款比例 `refund`；净单价 = `price × (1-fee) × (1-refund)`，NRPU = `转化率 × 净单价`。
  - 计算 NRPU 差值、相对提升、双侧置信区间（默认 95%）、p 值；另外展示转化率差与双比例 z 检验（只作参考，不主导决策）。
  - 决策规则：新 NRPU 更高且置信区间下限 > 0 → `SHIP`；更低且上限 < 0 → `ROLLBACK`；其余 → `HOLD`。**每组用户少于 `--min-users`（默认 100）时，无论区间多显著都强制 `HOLD`**，避免小样本过早下结论。
  - `HOLD`/下一步会按观测到的正提升（若不可用则用 `--mde-rel`，默认 10%）估算还需要多少用户/arm。
- **`breakeven`：涨价保本线**
  - 输入旧/新价格、旧转化率与新旧费率/退款比例；算出保持旧 NRPU 所需的新转化率、最多可丢的绝对/相对转化率；若所需转化率 >100% 标记不可行。
- **`sample`：样本量规划**
  - 输入基线转化率、价格、费率/退款与希望检出的相对 NRPU 提升 `--mde-rel`、`--alpha`、`--power`；输出两组等分时每组/总用户数（正态近似）。

## 怎么跑

```bash
# 1) 旧 $6.99 → 新 $8.99，旧转化率 8%，平台费 15%：新转化率不低于多少才不亏
python pricelift.py breakeven --old-price 6.99 --new-price 8.99 --old-conv 0.08 --fee 0.15
# -> 保本新转化率 6.22%，最多可丢绝对 1.78% / 相对 22.25%

# 2) 付费墙提价 A/B：旧 4000 人 320 买家 @$6.99，新 4100 人 290 买家 @$8.99，平台费 15%
python pricelift.py test --old-users 4000 --old-buyers 320 --old-price 6.99 --new-users 4100 --new-buyers 290 --new-price 8.99 --fee 0.15
# -> HOLD：新 NRPU 更高(+13.7%)，但 95% CI 跨 0；下一步每组约需 9,602 用户

# 3) 为检出相对 NRPU 提升 10% 需要多少用户/组（基线转化 8%，$8.99，费率 15%，power 80%）
python pricelift.py sample --conv 0.08 --price 8.99 --fee 0.15 --mde-rel 0.10 --power 0.8
# -> 每组 18,053，总计 36,106

# 机器可读 / 自定义 / 每臂不同费率
python pricelift.py test --old-users 4000 --old-buyers 320 --old-price 6.99 --new-users 4100 --new-buyers 290 --new-price 8.99 --fee 0.15 --json
python pricelift.py test --old-users 1000 --old-buyers 100 --old-price 10 --new-users 1000 \
  --new-buyers 160 --new-price 10 --old-fee 0.1 --new-fee 0.12 --old-refund 0.02 --new-refund 0.05
```

零第三方依赖，Python 3.9+（只用标准库 `statistics.NormalDist` / `math` / `argparse` / `json`）。退出码：`0` 计算完成（SHIP/HOLD/ROLLBACK 都算完成，决策看输出里的 `decision`）；`2` 输入/参数错误。`--json` 输出包含 `decision`/`reason`/`comparison`（CI、p 值、标准误、差值与相对差）/`next`/`assumptions` 等。`--currency` 只影响人类可读报告里的货币符号（默认 `$`）。

```bash
python -m unittest discover -s . -t .     # 16 个 unittest
```

## 口径与公式（便于审计与复算）

- `净单价 = price × (1 - fee) × (1 - refund)`；`NRPU = (buyers / users) × 净单价`。
- 把每个用户的收入看成 0 或净单价的伯努利变量：均值 `c × net`，样本均值方差 `c(1-c)net² / (n-1)`；两臂独立 → 差值标准误 `sqrt(var_old + var_new)`，差值 CI = `Δ ± z_{1-α/2} × SE`；p 值用正态近似双侧。
- `breakeven_conversion = old_conv × old_net / new_net`；`max_abs_drop = old_conv - breakeven_conversion`。
- `sample`：`n_per_arm = ceil(2 (z_{1-α/2} + z_{power})² × c(1-c) × net² / (mde_rel × c × net)²)`（下限 2）；使用基线方差，未做有限总体校正。
- `test` 的下一步样本量使用同样公式，提升目标优先取观测到的正相对提升，否则取 `--mde-rel`。

## CI

GitHub Actions 在 `push`、`pull_request`、`workflow_dispatch` 时，用 Python 3.10、3.12、3.13 跑同一套 16 个 unittest；`permissions: contents: read`、单 job `timeout-minutes: 10`、concurrency 对同一 ref 取消旧运行（`.github/workflows/ci.yml`）。上面的 badge 即该工作流状态。

## 诚实边界

- **只是给定假设下的算术，不是预测或因果推断**：假定两组是随机、独立分流；每个用户最多买一次，退款只发生在买家上并退回其净收入；不建模税费、支付固定手续费（30¢ 等）、汇率、地区定价、试用到期差异、复购/续订、Churn、LTV、长期留存、品牌与竞争反应、样本污染或延迟转化。
- **正态近似**：NRPU 用 0/净单价的伯努利分布近似，p 值与 CI 用大样本正态近似（不是 bootstrap/Bayesian/精确检验）；极端转化率（接近 0 或 100%）、极小样本或强偏态收入下区间不可靠。小样本由 `--min-users` 强制 HOLD 兜底，但这不等于统计保证。
- **转化率差是参考项**：双比例 z 检验只用于展示，主决策始终看 NRPU；不要因为转化率下降/上升就忽略净收入，也不要只看收入差忽略 CI。
- **样本量是规划近似**：两样本均值双侧正态近似，未做序贯/多重比较/分组校正，也未预留数据质量损耗；真实实验请按实验平台/统计同学口径并做功效分析复核。
- **不包含行业基准/市场数据**：没有内置"合理转化率/价格"基准，也不评估付费墙文案、截图、App Review 风险或地区定价；输入数字必须来自你自己的账单/实验数据。不是财务、法律或定价建议。
- 浮点显示四舍五入到 2–4 位，边界值可能因小数精度略有差异；所有计算确定性可复算。

## 上游

- 问题域来自 2026-12-25 nightshift 雷达（`radar/2026-12-25/raw.json` 219 条、`scored.json` 219 条，A/B/C = 12/97/110）的 `ABurakk/paywall-expert`（GitHub API 元数据 MIT，雷达时 797 stars、查询时 811 stars，创建于 2026-12-24，B 档 51.4，描述 "Claude Code skill for paywall and pricing decisions: ship, hold or roll back, with the money behind it"）。其公开 README 展示了「旧 4000 人 320 买家 @$6.99，新 4100 人 290 买家 @$8.99，扣 15% 平台费 → HOLD；NRPU 优先而非转化率」的案例，并提到内置脚本化计算器。
- 本仓仅借鉴「用脚本化算术做付费墙提价/降价决策」这一问题域；**未读取或复制其 `scripts/pw.py` 代码**，也没有复用其 Adapty 行业基准数据、文案或 App Store 专题规则。本工具为独立编写的通用订阅/SaaS 离线 CLI（不是 Claude 插件/skill），在模型、CLI 形态、JSON 输出和检查项上均为原创实现。详见 `upstream.md`。

## 许可

MIT，见 `LICENSE`。代码、测试与文档为本仓原创。

## 原创

- 纯标准库零依赖实现：`test`（两臂 NRPU 差异检验、置信区间、p 值、小样本强制 HOLD、下一步样本量）、`breakeven`（涨价保本转化率与最大可丢转化）、`sample`（功效/样本量规划）。
- 自己设计的命令行与 JSON 契约：`--json`、`--currency`、`--alpha`、`--min-users`、`--mde-rel`、`--power`、每臂独立 `--old-fee/--new-fee/--old-refund/--new-refund`（覆盖共用 `--fee/--refund`）；三条子命令统一 `InputError` 与退出码 2。
- 可读的中文报告给出结论、原因、两臂转化/净单价/NRPU、差值 CI、转化率参考检验、下一步每组所需用户与模型假设列表。
- 16 个 unittest 覆盖：指标公式与 fee/refund、README 案例 HOLD 数值（Δ、CI、p、下一步 9,602）、明确 SHIP/ROLLBACK、小样本强制 HOLD、相等臂/零买家、退款翻转方向、alpha 对区间宽度影响、参数校验、保本线提价/降价/不可行/费率退款、样本量参考值与单调性、CLI JSON/人工输出/货币符号/每臂覆盖、非法输入退出码 2、格式化输出。

[paywallcalc]: 目录在开发中曾用名，已统一为 `pricelift`。

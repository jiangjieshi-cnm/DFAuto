# 事故复盘：58 个战地医疗箱绕过价格底线整批挂出（2026-11-22）

## 一、事实

- 用户底线：战地医疗箱单价 **≥ 200,000**（`sell_plan.targets[].min_unit_price`）。
- 实际成交：58 个按表单默认价 **181,341** 挂出并成交。
- 资金侧对上账：交易行收益领取后余额 186,000,000 → **196,449,705**，
  增量约 10.45M ≈ 58 × 181,341 × 0.95（扣 5% 手续费）。
- 14:52 复查：高级医药箱（node 2）横6/竖1 已空，库存清零，与"已全部卖出"一致。

## 二、根因（两处叠加，缺一不会出事）

1. **底线从未传下去**
   `custom_sell.execute_list` 里写死 `minp = 0`，调用
   `flows.market_sell(..., min_unit_price=0)`。
   `flows.sell_price_band()` 里 `floor = max(base, min_unit_price)` →
   `floor` 退化成"在售最低价/表单默认价"，200,000 这条业务底线完全没参与判断。
2. **数量语义是"全部"**
   `SellEntry.qty = 0` 表示"按表单可售上限全卖"，58 个一次性打包。

再叠加一层认知盲点：旧的 `sell_plan`（`check_sell_price` 里那套 20 万触发价）
在 11-22 已被 `sell_plan.enabled=false` 停用，由 `custom_sell` 接管；
但 `custom_sell` 是**另一条代码路径**，没有复用旧链的底线，于是"配置里有底线、
实际没人执行"。

## 三、修复

- `custom_sell.price_floors(cfg)`：底线来源优先级
  1. `custom_sell.min_unit_price`（本层显式配置，现配 200,000）
  2. `sell_plan.targets[].min_unit_price`（**即使 sell_plan 停用也照用**，
     它表达的是"低于这个价我不卖"，与哪条链去卖无关）
- `custom_sell.floor_for(name, floors)`：归一化匹配（去符号/空白/「全新」后缀）。
- `execute_list` 把 `minp` 真正传进 `market_sell`；低于底线时 `market_sell`
  返回 `price_below_min`、**关表单、不挂单、不改价、不重试**，日志写明
  "保留库存等价，不是失败"。
- 回归测试 `tests/test_custom_sell_floor.py`（5 项）锁住：
  底线解析、显式配置优先、传参链路、`price_below_min` 不重试。

## 四、验证

- 单测：`tests.test_custom_sell_floor` 全过；全量离线套件 62 脚本全过。
- 实跑（15:23-15:48）：`floor_for("战地医疗箱") = 200000` 实测解析正确；
  本轮 3 条清单均因位置不符提前跳过，未进入定价段（库存已空/位置漂移）。

## 五、副作用与待决

- 医疗箱近 3 天最低价 **184,176 < 200,000**。底线生效后，除非价格回到 20 万，
  否则有货也不挂。符合"宁可留着也不白菜价"的口径，但等于长期不出货。
  可选：把底线调到 185,000，或维持 200,000 等价格回升。
- TTV / 背心目前底线为 0，只受"相对在售最低价崩塌 45%"那道闸保护。

## 六、同批变更：原木木板固定价格上限 5,000

`custom_craft.price_cap_overrides` 新增，优先级 **固定覆盖 > 动态算法 > 静态 caps**：

```yaml
custom_craft:
  price_cap_overrides:
    原木木板: 5000
```

原因：基础价约 4,000，动态上限算出 4,083，实机 4,200 就被拦（13:07 任务 blocked）。
实跑验证（15:27）：上限 5,000 下按 4,200 买入成功，购买记录 T1 核验
`qty 4 → 5`、`price 4200`、`delta=True`。

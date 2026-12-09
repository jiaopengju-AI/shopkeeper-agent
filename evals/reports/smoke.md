# 编排与安全回归

- 断言：24/24 通过

- PASS guard 拒绝 DELETE
- PASS guard 拒绝 UPDATE
- PASS guard 拒绝多语句
- PASS guard 拒绝 SLEEP
- PASS guard 拒绝未登记表
- PASS guard 自动补 LIMIT（SELECT * FROM fact_order LIMIT 100）
- PASS guard 保留已有 LIMIT
- PASS guard 允许 CTE
- PASS guard 拒绝 INTO OUTFILE
- PASS 字段入口数 98（98）
- PASS 指标入口数 8（8）
- PASS 入口 id 确定性
- PASS 入口按类型可统计
- PASS 当前元数据 0 error
- PASS AOV 口径错配能被拦住（指标 AOV 看起来是金额类，但依赖字段 fact_order.order_quantity 的描述是「订单中商品的购买数量。」，请确认口径）
- PASS 华北地区→华北
- PASS 第一季度→Q1
- PASS Q1→第一季度
- PASS 扩展保留原词且去重
- PASS 索引幂等（重复写入不膨胀）（98 vs 98）
- PASS 坏 SQL 不执行（[]）
- PASS 坏 SQL 触发兜底错误（SQL 连续 2 次修正仍未通过校验：SQL_GUARD: 解析失败: Required keyword: 'expre）
- PASS 坏 SQL 无结果事件
- PASS 修正次数不超过上限 2（2）

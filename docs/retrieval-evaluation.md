# 客服知识检索验证

本地 SQLite 演示库，使用 seed-demo 的四篇生效知识、本地 BGE-M3 与 BGE-Reranker。直接调用检索，无外部模型、品类或主题限定。以去重且通过证据过滤的文章为单位，期望文章排第一才算首位正确。负例只有空结果算通过。仅衡量文章匹配，无法证明回复完整性、订单业务正确性或线上解决率。

| 样本组 | 首位正确 | Recall@3 | MRR | 无依据误答 |
|---|---:|---:|---:|---:|
| 固定集改动前 | 12/17 | 70.59% | 0.7059 | 0/7 |
| 固定集改动后 | 17/17 | 100% | 1.0000 | 0/7 |
| 独立扩展集 | 9/12 | 75% | 0.7500 | 0/6 |

固定集参与调优，同一组数据在临时 PostgreSQL 上也通过了严格门槛。独立扩展集在调优后另行选取，保留未通过样本。三条漏答涉及退货截止时间、申请入口和账号下购买记录缺失。需要核对入口说明是否充分，并在新语料中加入相近政策和不同品类的干扰文章。

## 固定集

| 样本 | 提问 | 预期文章 | 改动前 | 改动后 |
|---|---|---|---|---|
| kb-1 | 签收后如何申请退货？ | return-policy | return-policy | return-policy |
| kb-2 | 七天无理由从哪天开始算？ | return-policy | 无命中 | return-policy |
| kb-3 | 不喜欢，退货要准备什么材料？ | return-policy | 无命中 | return-policy |
| kb-4 | 签收后多少天内可以申请退货 | return-policy | return-policy | return-policy |
| kb-5 | 买回来不合适，怎么退回去 | return-policy | 无命中 | return-policy |
| kb-6 | 会员积分和满减如何使用？ | member-offer | member-offer | member-offer |
| kb-7 | 最近有什么优惠？ | member-offer | 无命中 | member-offer |
| kb-8 | 现在有满减活动吗？ | member-offer | member-offer | member-offer |
| kb-9 | 会员买东西有折扣吗 | member-offer | member-offer | member-offer |
| kb-10 | 推荐一款五百以内的手表，顺便查物流，最近有什么优惠？ | member-offer | 无命中 | member-offer |
| kb-11 | 下单后在哪里查物流？ | tracking-guide | tracking-guide | tracking-guide |
| kb-12 | 怎么查快递？ | tracking-guide | tracking-guide | tracking-guide |
| kb-13 | 我想看包裹到哪儿了，要在哪儿看 | tracking-guide | tracking-guide | tracking-guide |
| kb-14 | 在哪能看到运单号 | tracking-guide | tracking-guide | tracking-guide |
| kb-15 | 为什么没有看到我的订单？ | account-orders | account-orders | account-orders |
| kb-16 | 切换账号后订单不见了 | account-orders | account-orders | account-orders |
| kb-17 | 明明下单了怎么找不到订单 | account-orders | account-orders | account-orders |
| kb-18 | 明天北京下雨吗 | 应拒答 | 无命中 | 无命中 |
| kb-19 | 可以开发票吗 | 应拒答 | 无命中 | 无命中 |
| kb-20 | 能用比特币付款吗 | 应拒答 | 无命中 | 无命中 |
| kb-21 | 保修期是几年 | 应拒答 | 无命中 | 无命中 |
| kb-22 | 有没有线下维修网点 | 应拒答 | 无命中 | 无命中 |
| kb-23 | 积分可以兑换机票吗 | 应拒答 | 无命中 | 无命中 |
| kb-24 | 怎么注销账号 | 应拒答 | 无命中 | 无命中 |

## 独立扩展集

| 样本 | 提问 | 预期文章 | 实际首位 |
|---|---|---|---|
| check-1 | 退货需要附上配件吗 | return-policy | return-policy |
| check-2 | 签收第几天就不给退了 | return-policy | 无命中 |
| check-3 | 退货申请入口在哪儿 | return-policy | 无命中 |
| check-4 | 满299能减多少 | member-offer | member-offer |
| check-5 | 所有商品都能参加满减吗 | member-offer | member-offer |
| check-6 | 会员能参加哪些促销 | member-offer | member-offer |
| check-7 | 在哪个页面能看物流进度 | tracking-guide | tracking-guide |
| check-8 | 如何找到快递单号 | tracking-guide | tracking-guide |
| check-9 | 为什么刚发货还没物流更新 | tracking-guide | tracking-guide |
| check-10 | 找不到刚下的单了 | account-orders | account-orders |
| check-11 | 登录后看不见购买记录 | account-orders | account-orders |
| check-12 | 为什么账号下面没有买过的东西 | account-orders | 无命中 |
| check-13 | 订单怎么开电子发票 | 应拒答 | 无命中 |
| check-14 | 退货运费由谁承担 | 应拒答 | 无命中 |
| check-15 | 耳机在保修期内可以免费换新吗 | 应拒答 | 无命中 |
| check-16 | 快递丢件赔偿金额怎么算 | 应拒答 | 无命中 |
| check-17 | 会员可以免费升级吗 | 应拒答 | 无命中 |
| check-18 | 优惠券过期可以补发吗 | 应拒答 | 无命中 |

可在 [运行说明](../README.md#客服质量与检索回归) 查阅复测命令。样本为人工编写的测试问题，没有使用真实顾客对话。

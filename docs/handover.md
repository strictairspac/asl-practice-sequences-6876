# 晚课交班簿

晚课只有一名巡课助教，要在两间教室（旧版手形练习 / 新版手形练习）之间安排巡课。
交班簿按「练习单」而不是「动作」统计退练：一张单上哪怕几个动作都退练，也只算一张
退练单。所有比例用精确分数推导，展示时才转浮点，避免整数相除把比例差显示成零。

## 老师核对的字段

| 键 | 中文列名 | 含义 |
| --- | --- | --- |
| `old_withdrawn_sheets` | 旧版退练单数 | 旧版教室已交回单中的退练单数 |
| `new_withdrawn_sheets` | 新版退练单数 | 新版教室已交回单中的退练单数 |
| `difference_pp` | 相差百分点 | 新版退练比例 − 旧版退练比例，单位百分点 |
| `higher_room` | 较高班 | 当前退练比例较高的教室，持平时为 `null` |
| `departure` | 出发时点 | `now`（赶开场手形指导）或 `wait`（等末单收齐） |
| `target_room` | 目的班 | 立即出发时的目的教室；需等待时为 `null` |
| `completion_higher_room` | 末单报完成时较高班 | 末单报完成情景下的较高班 |
| `withdrawal_higher_room` | 末单报退练时较高班 | 末单报退练情景下的较高班 |
| `flips` | 末单退练是否翻转较高班 | 两种情景的较高班是否不同 |

报告里还带一份 `labels` 映射，把每个键对应到上面的中文列名，便于终端直接照表核对。

## 题目场景的数值

- 旧版：领 2000 张，全部交回，1 张退练 → 退练比例 0.05%。
- 新版：领 2001 张，已交回 2000 张（1 张退练），第 2001 张是待收末单。
- 末单未收 / 报完成时：

  ```text
  相差百分点 = (1/2001 − 1/2000) × 100 ≈ -0.000024987506…
  较高班 = 旧版教室
  ```

- 末单报退练时（新版变成 2 张退练）：

  ```text
  相差百分点 = (2/2001 − 1/2000) × 100 ≈ +0.049950024987…
  较高班 = 新版教室
  ```

两种情景较高班不同（`flips=true`），因此交班簿在末单收齐前给出 `departure=wait`、
`target_room=null`：现在出发可能派错班，等五分钟收齐后再出发，串联动作时进班。
末单一旦入账，较高班确定，`departure` 立即变成 `now` 并指向确定的目的班。

## 巡课安排规则

1. 差别不会翻转（两种情景较高班相同）→ `now` 出发到当前较高班，赶开场指导。
2. 差别会翻转 → `wait`，等末单收齐再出发，避免把人派到随后变低的那班。

## 幂等与并发

- 回执表主键是 `(session, room, sheet_no)`，同一张单的退练回执断线重试只落一条，
  从存储层保证「同一张单的退练只生效一次」。
- 写回执必须带 `Idempotency-Key`（CLI 用 `--key`）。同 actor + 同 key 重放返回同一
  业务结果且 `recorded=false`；同 key 换内容会被拒绝。
- 读报告在单个只读事务里完成，等价于一份 WAL 快照。两位老师同时查阅时，同一次交班
  结果里的退练单数和比例差必然对得上。
- 实测两班各两位老师（4 个并发读者）持续查阅，第 95 百分位耗时约 50 毫秒，
  低于 250 毫秒上限；见 `benchmarks/handover_latency.py`。

## 命令行

```sh
# 一键跑通题目完整时序（含断线重试断言），使用独立临时库
python3 -m app.handover.cli demo

# 固定库上的分步操作
python3 -m app.handover.cli --db data/handover.sqlite3 seed
python3 -m app.handover.cli --db data/handover.sqlite3 report
python3 -m app.handover.cli --db data/handover.sqlite3 receipt \
    --room 新版教室 --sheet 2001 --state withdrawn --key retry-2001
python3 -m app.handover.cli --db data/handover.sqlite3 open examples/handover-open.json
```

## HTTP 接口

复用主应用的三角色令牌（环境变量 `CATALOG_VIEWER_TOKEN` / `CATALOG_EDITOR_TOKEN` /
`CATALOG_PUBLISHER_TOKEN`）。

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/handover/healthz` | 公开 | 健康检查 |
| GET | `/handover/report?session=...` | viewer | 读取交班结果 |
| POST | `/handover/receipt` | editor/publisher | 登记一张单的回执，需 `Idempotency-Key` |
| POST | `/handover/open` | editor/publisher | 按 JSON 开班 |

启动服务：

```sh
python3 -m app.handover.cli --db data/handover.sqlite3 serve --port 8010
```

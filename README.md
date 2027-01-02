# search-first-gate 先查闸门

保证「不依赖用户、先自己查」：答题/汇报前先登记问题，强制记录已做的
搜索/查源动作；没有至少一条搜索记录，`check` 失败并拒绝放行；
有记录才 PASS，且每次 check 存档审计日志、可查。

```bash
search-first-gate ask "绿色双联画谁画的" --label art
# -> session=20270101-180441-art-54fd8ff3
search-first-gate check <session>          # 无记录: FAIL 退出码1 拒绝放行
# 先自己搜索/查源后登记:
search-first-gate log <session> \
  --query "Cezanne et nous 赵无极 向塞尚致敬" \
  --source "https://news.artnet.com/..." \
  --excerpt "Zao Wou-Ki's luminous green-hued 2005 Homage to Cezanne"
search-first-gate check <session>          # PASS 退出码0
search-first-gate audit                    # 列全部 check 存档
# 清单模式:
search-first-gate check-file questions.json
# [{"question":"...","searches":[{"query":"...","source":"...","excerpt":"..."}]}]
```

渠道规则：用户点名平台时，别的渠道代替不了。
`ask "小红书看看埃及电话卡"` 自动识别 required channel=xiaohongshu
（也认微信→wechat、邮箱/邮件→email），或显式声明
`ask "..." --channel xiaohongshu`（可重复/逗号分隔）。
`log ... --channel xiaohongshu` 记录实际渠道；`check` 时 required
channel 未被有效记录覆盖则 FAIL。无声明、问题未点名平台时行为不变。

规则：
- 记录三字段 query/source/excerpt 缺一不可；excerpt 归一化（NFKC+空白折叠）
  后至少 8 字符、至少 4 个字母数字/汉字、不得与 query 相同，零宽/控制字符
  先剔除再计长，防凑数。完全相同的记录不重复计数（log 与 check-file 均去重）。
- 并发安全：log/check 对 session 加 flock，load→save 全程持锁不丢记录；
  session id 带随机后缀并 O_EXCL 创建，同秒同题不覆盖。
- `check` 对存量记录重新校验：手工篡改/清空记录后 check 仍 FAIL。
- PASS 后再 `log` 新记录，状态回 `open`，须重新 check（旧 PASS 作废）。
- 状态与审计默认存 `~/workspace/search-first-gate-log/`
  （`SEARCH_FIRST_GATE_DIR` 可改）；每次 check 往 `audit.jsonl` 追加一行
  （时间、session、问题 SHA-256、有效记录数、PASS/FAIL、原因）。
- session id 只允许 `[A-Za-z0-9._-]` 且不含 `..`，防路径穿越；
  打印字段转义（repr），换行不能伪造输出行。
- 退出码：0 PASS；1 闸门 FAIL（无/坏记录）；2 用法错误；
  3 输入/环境错误（session 不存在/损坏、坏 JSON、写盘失败）。
  未预期异常最外层兜底退出 3、不打印 traceback。

诚实边界：本工具无法强制 agent 调用它，也无法证明搜索真的发生过、
摘录真的来自所写来源。它保证的是「没有搜索记录就过不了 check」+
「用没用可审计」。摘录是否支持结论，请配合
[verify-gate](https://github.com/Alex-agent-muse/verify-gate) 核实。

测试（无 pytest 也可直接跑）：`python3 tests/test_search_first_gate.py`

MIT License.

# 指令表

## 当前终端指令

共享 CLI（chat_local.py）：`/help` 帮助、`/status` 本机会话状态、`/new` 新会话（保留旧记录）、`/sessions` 最近会话、`/archived` 归档列表、`/use ID` 切换、`/archive ID` 归档、`/delete ID` 删除会话及关联记忆、`/memory` 查看记忆、`/cancel` 停止生成、`/exit` 退出；生成期间 Ctrl+C 停止本轮。恢复归档和编辑记忆可在网页完成。

独立 CLI（run.cmd / run.sh，不同步网页）：

`/help` 显示帮助；`/new` 清空会话；`/status` 显示本入口状态；`/tools` 查看能力；`/workspace` 列出资料；`/exit` 退出。
Ctrl+C 在模型生成期间取消本轮，不保留部分回答；在输入提示符处退出。

## 将来接 C 线的命名能力（当前全部未实现）

| 候选工具 | 用途 | 接入时需要的约束 |
| --- | --- | --- |
| navigation.list_points | 列出 C 线维护的点位 | 使用 C 线权威点位表和地图标识 |
| navigation.go_to_point | 前往已命名点位 | 参数只能是点位 ID；C 线就绪检查；返回任务 ID |
| navigation.get_status | 查询是否到达 | 区分已受理、执行中、成功、失败、取消 |
| navigation.cancel | 取消当前导航 | 可在生成期间独立调用；由 C 线定义停车语义 |

C 线已有 `rover go A` 一类入口。但工具接入不能把模型文本拼接成 shell，也不能把收到命令回执当作已经到达。
实际工具需要版本明确的 C 线状态、取消与执行接口；当前仅保留设计资料。

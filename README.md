# 清河社区电影馆耳机口述服务

编排员从讲稿冻结场次提示，接待员给听众登记耳机和分组，放映员据查单结果安排补播。夜班以已查实的播放记录封册。馆台与耳机端分别使用 SQLite 保存各自状态，通过 `127.0.0.1` 上的 JSON HTTP 交接。样例中，耳机库提交的流水代表听众实际收到的口述。

## 运行

使用 Python 3.11 标准库。在项目根目录运行演示和标准回归入口。

```sh
python3 -B demo.py
python3 -B check_project.py
```

标准回归入口由运行平台提供。直接运行同一套测试可用 `python3 -B -m unittest discover -s tests -t . -v`。演示默认使用临时目录，可用 `python3 -B demo.py --directory ./practice` 保存两库。请用空目录开始练习。重开相同练习库时，演示按冻结输入和原号重领，存在的分组保留接待员的修改。演示输出讲稿排序、重叠投递后的原播次、待核结果及原册读回值。

## 场次流程

1. 用 `VenueDesk.freeze(screening, script)` 冻结有序讲稿。每条包含 `beat` 和 `text`。拍位为非负整数，0 有效，同拍按稿内位置排序，提示任次从 1 分配。空稿、空白文案、缺失或非法拍位拒绝。文案原样保存。相同有序原稿重领原清单，修改已冻结原稿返回 `manifest_conflict`。
2. 用 `desk.set_group(screening, group_id, members)` 登记或替换当前组。每项包含字符串 `listener`、`receiver` 及可选布尔值 `active`，省略时有效。组内听众唯一，同场当前耳机关联互斥。同一听众在各组共用当前绑定。提交失败保留原名单及绑定。可以登记空组。改组只改本组成员关系和本次提交的耳机关联。
3. 用 `desk.submit(screening, cue, dispatch_id, group_id)` 受理派发，返回固定目标、已核事实和待核听众。原号在场次内绑定提示任次和组号，改组或封册后仍可同参重领，异参返回 `dispatch_conflict`。未知任次、空有效名单和封场后新单均拒绝，原号未被占用。`desk.list_tasks(screening, dispatch_id)` 查看原任务及其投递状态。
4. 用 `desk.deliver(screening, dispatch_id, listener)` 逐位投递。耳机端以场次、提示任次和听众决定实际首播。同文案的不同任次可分别播放。重投原任务或投递合法重叠任务均复用已提交的事实，接收地址和首播派发号保留实际播出时的值。投递状态与已核人数分别保存。
5. 投递失答可能发生在提交前或提交后。`desk.recover(screening, dispatch_id, listener)` 查回该任务，尚未提交时返回 `None`。`desk.resume(screening, dispatch_id, listener=None)` 按原任务先查回再重投，逐项核回。已经确认的任务跳过。调用遇到传输错误时可续办本单，也可办理其他单。需要分次交付回报时可给 `deliver` 或 `recover` 传入 `reconcile=False`，随后显式调用 `desk.accept_receipt(screening, receipt)`。
6. `desk.get_order(screening, dispatch_id)` 按原单快照列出 `targets`、`verified` 和 `pending`，`complete` 表示待核名单已空。馆台查证回报的场次、冻结提示、首播原单中的听众和耳机，以及耳机端已提交事实。错场、无法查证及冲突回报拒绝。相同事实可填上各张相关单的该位听众，重复入账保持原值。
7. 用 `desk.close_screening(screening)` 封册。仍有待核时返回 `pending_listeners` 和按单列出的欠听名单。全部核齐时固定册号和逐条播序，已知场次没有受理单可封空册。`desk.get_book(book_id)` 和重复封册均可按原号读回，未知册号返回 `unknown_book`。

馆台接口由 `reconciliation.desk.VenueDesk` 提供，构造参数为馆台数据库路径和 `dispatch.http_client.PlaybackClient`。场次号、组号、派发号、听众和耳机使用非空字符串。业务拒绝抛出带 `code`、`status` 和可选 `details` 的 `BusinessError`。HTTP 响应不可用时抛出 `TransportUnknown`。馆台写入和封册在本地事务执行，耳机端的首播与原任务结果绑定在另一库的同一事务执行。

## 耳机 HTTP 接口

可以单独启动耳机服务，馆台连到同一端口。

```sh
python3 -B -m playback.http_api --database ./playback.sqlite3 --port 8081
```

`POST /tasks` 接收 `screening`、`dispatch_id`、`listener`、`cue`、`receiver` 和 `text`。调用方使用馆台受理后持久化的任务。`GET /receipts/task?screening=evening&dispatch_id=A&listener=1` 按该任务读回已提交结果。`GET /receipts/playback?screening=evening&sequence=1` 按实播序查证。成功回报含 `screening`、`sequence`、`cue`、`listener`、`receiver`、`text` 和 `first_dispatch`。未提交或无法找到的回报返回 404，任务同号异参返回 409。

## 回归覆盖

- `tests/test_program.py` 覆盖同拍排序、同参重领和非法原稿的原状保留。
- `tests/test_audience.py` 覆盖跨组耳机冲突、重复成员及共享绑定的持久化。
- `tests/test_delivery.py` 通过环回 HTTP 验证正常派发、名单快照、首播归属、回包分次核回、失答和重开、回报隔离及同文案不同任次。夹具可在提交前后分别切断真实 HTTP 响应。
- `tests/test_closing.py` 验证全部受理单的封册门槛、与新单并发时的事务结果、按实播序保存及重开查册。
- `tests/test_join.py` 覆盖耳机接句：合播/分播两种口径的 `word_refs` 精确值、后句先到 202、同耳机插话与其他听众隔离、伪引用 409、失答原号续办、重开领原执、409 失格/改参、封册门槛与新册出处、旧册原格式。

## 耳机接句（submit_join）

`desk.submit_join(screening, join_id, first_dispatch, second_dispatch, listener)` 为一场一位听众的两张相邻原单（冻结任次相差一，同拍相邻亦可）登记接句。两单在受理时为该听众固定的耳机（`order_targets` 快照）必须相同；两句均至少两词、以单个半角空格分词且前句末词与后句首词逐字相同；登记时两项提示对该听众均未实播。成功结果含 `screening`、`join_id`、`first_dispatch`、`second_dispatch`、`listener`、`receiver`、`policy`（`combine` 合播或 `separate` 分播）。口径由馆台/耳机服务的 `join_policy` 参数或 `QINGHE_JOIN_POLICY`/`JOIN_POLICY` 环境变量公布（默认 `combine`），也可在调用时以 `policy=` 覆盖。

接句在耳机端 `POST /joins` 持久化后，馆台断联仍可经原入口 `POST /tasks` 投递：后句先到返回 HTTP 202（馆台以 `BusinessError.status == 202` 读取）且无实声；合播在前句首播时合并两句、共词只响一次并同时兑现两单首执；分播仅在后句紧接本听众同一耳机的前句实声时省首词，同耳机插话隔开则念完整后句，其他听众的声音不影响。接句任务回执与 `GET /receipts/task` 额外返回 `join_id`、`dispatch_id` 和按本任务词序排列的 `word_refs`（元素为 `[实声序, 词位]`）。两张原单分别凭耳机保存首执与实声词位核回，核齐才可封册；新册 `records` 仍按实声序每段一条，并附 `joins`（接句号、口径、两单各自 `word_refs`），无接句的旧册仍为原回执列表格式。

`join_demo.py` 按原题演练清河场 A/B 接句（含 202、分次核回、同耳机插话伪引用拒收、C 改送另一听众、重开读册），并输出 `POINTWISE_JOIN_SCENARIO`：

```sh
python3 -B join_demo.py --directory ./practice-join --policy separate
```

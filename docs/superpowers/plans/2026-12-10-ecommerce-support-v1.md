# 多 Agent 电商智能客服系统开工方案

> **v1.1 范围修订（当前实现）**：首版主题为“电商智能客服 Agent”，不包含公开注册、购物车、结算和支付。顾客端提供登录、服务台、在线客服、商品/物流卡片、工单跟踪和只读商品库；账号由种子和运营流程提供。商品库用于给 Agent 推荐和商品卡片提供上下文，不作为独立经营商城。图片匹配仍属第二阶段能力，当前已提前实现。助手消息附带 Agent 处理轨迹（意图、工具调用、状态、耗时），用于演示、验收和排查。

## 1. 首版范围与技术选型

面向单店铺，在同一个 Vue 3 应用中交付顾客端和后台。顾客端提供登录、服务台、文本客服、商品卡片、物流卡片、工单跟踪和只读商品库。后台按权限提供运营维护和客服工作台。运营维护支持商品、订单、物流及知识库管理，客服工作台支持队列、认领、回复和结案。退款、取消订单和修改收货地址由人工按现有业务流程处理，系统记录处理结果。图片识别与商品匹配归入第二阶段。

以 **顾客 `customer`、客服 `staff`、管理员 `admin`** 三类账号启动。顾客必须登录后才能访问会话。首版账号由开发种子和运营流程提供。客服可以浏览待认领工单的脱敏摘要及自己负责的工单。管理员可以查看全部工单、指定负责人和维护业务数据。

| 层 | 首版选型与职责 |
| --- | --- |
| 前端 | Vue 3、TypeScript、Vite、Vue Router。顾客端与后台共用前端工程，后端执行身份与权限校验。 |
| API | Flask 按业务 Blueprint 划分，Pydantic 校验请求和模型输出，SQLAlchemy 管理事务，Alembic 管理迁移。 |
| 对话 | LangGraph `StateGraph` 编排。模型用于识别意图、提取条件和整理证据。查单、资格计算、建单及状态流转走 Python 业务服务。 |
| 数据与任务 | PostgreSQL 保存业务数据和对话任务。Flask API 接收回合，独立 Python worker 执行图，Vue 通过 REST 轮询结果。首版启动一个 worker，认领逻辑支持并发。 |
| 数据接入 | 商品、订单、运单和政策先由种子数据、后台维护。订单和物流服务提供独立查询接口，接真实商城或承运商时替换其内部数据来源。界面按来源展示物流更新时间。 |

选用短请求提交加轮询，页面刷新或 API 请求结束后，回合仍可由 worker 完成。单体 Flask 保留各模块调用边界，避免为首版拆分部署服务。采用 PostgreSQL 中的回合表作为任务队列，用行锁认领并跳过已锁定的任务。 [PostgreSQL 行锁与队列说明](https://www.postgresql.org/docs/current/sql-select.html)

## 2. Agent 分工与工具契约

| 节点 | 读入 | 输出与权限 |
| --- | --- | --- |
| Router Agent | 本轮文本、最近会话消息、上轮待补问字段 | 输出 `intents[]`、`order_no`、`product_filters`、`policy_topic`、`missing_fields[]`。支持 `product`、`order_tracking`、`faq`、`return_policy`、`return_request`、`ticket_status`、`human_handoff`、`unknown`。允许多意图。 |
| Product Agent | 商品需求和筛选条件 | 提取或补问预算、品类、规格。调用 `catalog.search(filters)` 返回候选 SKU、价格和库存，按与需求的匹配程度推荐。 |
| Order 节点 | 服务端顾客身份、订单号 | 调用 `orders.get_owned_order(actor_id, order_no)`，需要物流时调用 `orders.get_tracking(actor_id, order_no)`。权限由订单服务校验，订单及物流字段由工具提供。 |
| Knowledge Agent | 政策主题、检索词、查询时点 | 调用 `knowledge.retrieve(topic, terms, as_of)` 返回最多 3 条已发布且适用的文本片段、版本号和引用标题。证据不足时返回 `NO_EVIDENCE`。 |
| After-sale 节点 | 已核验订单、用户诉求 | 调用 `after_sales.evaluate(order, policy_version)` 做结构化规则判断，输出 `eligible`、`ineligible` 或 `manual_review` 及原因。明确申请或明确要求人工时，可产出建单提议 `ticket_proposal`。 |
| Ticket 节点 | 顾客身份、工单编号或当前会话 | 调用 `tickets.get_owned_ticket(actor_id, ticket_no)` 或查询本会话可见工单。实际建单由回合收尾事务调用 `tickets.open_or_reuse`。 |
| Reply 节点 | 工具证据、待补问字段、建单提议 | 生成简短导语、追问和引用。SKU 价格、订单状态、预计送达时间及工单编号由服务端按结构化结果渲染。 |

`product_filters` 包含可选的 `terms[]`、`category`、`brand`、`attributes`、`max_price_cents`。通用退货问题走 `faq`，查某单退货资格走 `return_policy`，明确提交申请走 `return_request`。服务返回统一结果 `{status, data, evidence_refs}`。`status` 使用 `OK`、`EMPTY`、`NOT_FOUND`、`NO_EVIDENCE`、`UNAVAILABLE`。工具服务校验参数、当前账号和业务权限。模型只接收各节点所需的最少字段，用户输入及检索到的文档作为业务数据处理。

Router 使用结构化输出。节点按「已有明确意图、能否执行、权限和数据是否齐全」确定分支。缺一项关键信息时只追问该项，其余可执行分支照常处理。首版每轮执行最多 3 类业务分支。每类至多执行一次，优先处理订单核验、明确人工诉求和售后申请。超出范围的诉求在回复里请用户继续确认。 [LangGraph 路由与条件边](https://docs.langchain.com/oss/python/langgraph/workflows-agents#routing)

## 3. 对话流程与状态

```mermaid
flowchart TD
    A[Vue 提交一轮消息] --> B[Flask 校验身份与会话归属]
    B --> C[保存用户消息和回合任务]
    C --> D[Worker 认领回合]
    D --> E[Router 提取意图与字段]
    E --> F[执行可用分支并收集缺失信息]
    F --> G[汇总证据和建单提议]
    G --> H[事务内按需建单并写入回复]
    H --> I[Vue 取得回复与状态卡片]
```

**会话上下文**由服务端维护。`conversations.context_json` 保存 `active_order_id` 和一个 `pending`，其字段为 `kind`、`missing_fields`、`order_id`、`prompt_turn_id`、`expires_at`。`kind` 为 `order_lookup`、`return_request` 或 `product_search`。顾客补充单号或说「就这单」时，优先使用本轮明确提供的单号，其次使用有效上下文。每次业务读取都重新核验归属。跨主题或出现新单号时刷新待补问状态。待办默认 15 分钟过期。顾客单独回复「确认」时，由服务端核对 `prompt_turn_id` 指向上一条已完成的机器人回合、待办未过期，且该回合已明确询问相同动作。

**图状态**包含 `turn_id`、`conversation_id`、本轮文本、本轮用户消息之前最近 8 条可见消息、路由结果、业务证据、缺失字段、建单提议和回复草稿。可信的 `actor_id` 从任务关联的已认证顾客身份加载，通过图的运行时上下文传入。一次回合至多生成一个建单提议。若存在多项请求，按已确认的售后、物流、通用人工咨询依次选择，并提示用户确认剩余事项。回合使用 PostgreSQL checkpointer，`thread_id` 取 `turn_id:attempt_no`。每次重跑从业务库保存的回合输入重建，避免混用失败尝试的中间状态。业务库负责用户可见的聊天记录和工单状态。 [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence) · [LangGraph Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

### 3.1 收消息与执行回合

1. 前端为一条用户消息生成 `client_message_id`。API 在同一事务插入 `chat_turns` 和用户消息，返回 `202`。同一会话、同一 ID、同一文本返回原回合。重复 ID 携带不同文本返回 `409 IDEMPOTENCY_CONFLICT`。同一会话只允许一条 `queued` 或 `running` 回合。第二条新消息返回 `409 TURN_IN_PROGRESS` 和当前回合 ID，前端展示处理中。
2. worker 在短事务锁定待处理回合，原子更新为 `running`、递增 `attempt_no` 并设置 `lease_until`。提交后执行图，外部调用期间释放数据库事务。首版默认单次执行时间预算 45 秒、租约 60 秒，外部调用超时受剩余预算约束。超时或进程中止时，租约到期的回合最多再认领一次，耗尽后标记 `failed`。
3. 回合收尾事务先锁会话行，再锁回合行并检查状态、当前 `attempt_no` 和租约。检查通过后按需建单、写消息、更新会话上下文及回合终态。任何一步失败都回滚。旧尝试失去租约后提交无效。回合终态为 `completed` 或 `failed`。一轮中某项查不到但能返回有效回答时走 `completed`，各分支在回复中分别说明结果。
4. Vue 在页面活跃且有进行中回合时每 1 秒读取一次回合状态，终态后增量拉取消息。重新进入会话时恢复在途回合，并拉取工单更新及人工回复。会话打开且有未处理工单时每 10 秒刷新工单状态及新消息。技术失败时展示可重试提示，点击「重新发送」提交新 `client_message_id`。网络请求没有收到响应时用原 `client_message_id` 重发。

### 3.2 业务处理顺序

| 用户输入或业务情况 | 预期流程 |
| --- | --- |
| 「推荐一款 500 元以内的手表」 | 转换预算为分值并筛选可售 SKU，按匹配程度返回至多 5 个候选。无匹配时询问是否放宽条件。 |
| 「`ORD001` 到哪了？还没到的话我想退」 | 先核验归属与物流，再给出适用政策或可确认的资格。条件性表达触发确认问题。无订单权限时使用通用提示，可继续回答适用的店铺政策。 |
| 「有什么优惠」「如何退货」 | 读取查询时点有效的政策。按主题和适用范围过滤，再按标题、别名及正文匹配排序。缺少证据时说明当前无法核实。某笔订单优惠金额以业务系统计算结果为准，首版提供通用活动说明。 |
| 「帮我给这单申请退货」 | 使用已核验的订单，按业务配置检查状态和窗口。符合条件时提交售后工单，卡片显示「已提交，待审核」。规则明确不符合时给出依据及转人工选项。缺少规则、状态有争议或用户要求人工时转对应队列。 |
| 「转人工」「上一张工单怎么样了」 | 前者提交或复用人工咨询工单。后者按工单编号或当前会话查询，候选多张时让用户选。 |
| 物流读取失败或模型失败 | 物流失败只影响该分支，仍可返回有依据的其他答复。路由模型失败时用明确意图规则处理已知入口，其他情况提供可选业务入口。回复模型失败时按工具结果回退到模板。 |

退货政策的文本和结构化规则用同一个发布版本。通用 FAQ 查询当前生效版本。首版资格验证约定按 `order.placed_at` 查购买时适用的已发布版本，再用当前订单状态和妥投时间计算退货窗口。`return_rule` 使用 `eligible_order_statuses` 和正整数 `window_hours_after_delivery`。已知状态不在允许列表中或已过窗口时返回 `ineligible`。允许状态下，`delivered_at ≤ now ≤ delivered_at + window_hours_after_delivery` 时返回 `eligible`。政策、状态或计算所需时间不完整时返回 `manual_review`。上线前需用实际店铺规则确认版本选择方式和资格字段。首版覆盖整单、单运单和店铺通用退货规则，单件及其他例外交人工处理。

## 4. 人工工单流程

```mermaid
stateDiagram-v2
    [*] --> pending: 已建单
    pending --> in_progress: 客服认领或管理员指派
    in_progress --> in_progress: 回复或管理员改派
    in_progress --> resolved: 记录处理结果并结案
    resolved --> [*]
```

- **创建。** 请求类别为 `general`、`after_sale` 或 `logistics`，用于客服队列过滤。保存服务端生成的工单编号、顾客及订单引用、本轮证据引用和诉求摘要。按「会话 + 类别 + 订单」复用仍开放的工单，没有订单时使用固定空值。复用时追加内部事件，顾客得到已有工单编号。关闭后新的明确申请进入新工单。
- **认领与指派。** 客服认领待受理工单时将自己写为负责人。管理员可以向启用的客服指派或改派。所有操作以 `expected_version` 作为更新条件。两人同时认领时只有一个更新成功，另一个收到 `409 VERSION_CONFLICT` 后刷新。
- **沟通。** 已认领工单由负责人或管理员回复。顾客可以在原会话打开尚未结案的工单卡片补充信息，工单消息带 `ticket_id` 并在原会话显示。顾客补充消息进入工单时间线，自动客服仍可处理同会话里单独发起的其他问题。
- **结案。** 负责人或管理员提交 `resolution`，同一事务持久化结案状态、事件和顾客可见回复。`resolved` 工单可查阅。若需要再次处理，用户可发起新工单。
- **原子性。** 工单写入、关联事件和用户可见消息由业务服务在同一事务管理。事务涉及多类记录时，按会话、回合、工单的顺序加锁。工单属于异步业务流程，等待人工时聊天回合已完成。后续若新增必须等待审批后接着运行的图节点，可通过 `interrupt()` 和持久化 checkpointer 实现暂停与恢复。 [LangGraph 人工中断机制](https://docs.langchain.com/oss/python/langgraph/interrupts)

## 5. 数据库设计

使用 PostgreSQL。业务主键为 UUID，面向顾客展示的订单号和工单号独立唯一。时间字段用 `timestamptz`，接口采用 ISO 8601。金额用整数分，首版币种 `CNY`。下表中的外键默认必填，`?` 表示可空，创建时间和可变记录的更新时间使用 `created_at`、`updated_at`。状态使用 `CHECK` 约束或枚举。

| 表 | 核心字段 | 约束及用途 |
| --- | --- | --- |
| `users` | `id`、`login_name`、`password_hash`、`display_name`、`role`、`is_active` | 唯一 `login_name`。角色 `customer`、`staff`、`admin`。 |
| `products` | `id`、`sku`、`name`、`category`、`brand?`、`attributes_json`、`price_cents`、`stock_qty`、`status` | 一行一个 SKU。`sku` 唯一，金额及库存非负。`status` 为 `active` 或 `inactive`，检索过滤下架及无库存商品。 |
| `orders` | `id`、`order_no`、`customer_id`、`status`、`placed_at`、`total_cents` | `customer_id` 指向 `users`。全局唯一 `order_no`，索引 `(customer_id, placed_at)`。状态 `processing`、`shipped`、`delivered`、`cancelled`。 |
| `order_items` | `id`、`order_id`、`product_id`、`sku_snapshot`、`name_snapshot`、`quantity`、`unit_price_cents` | `quantity > 0`。售后以订单行快照为准，商品采用下架保留引用。 |
| `shipments` | `id`、`order_id`、`carrier`、`tracking_no`、`status`、`last_location?`、`last_event_at?`、`eta_at?`、`delivered_at?`、`source`、`synced_at` | `order_id` 唯一。按单运单设计。状态 `pending`、`in_transit`、`delivered`、`exception`。`synced_at` 记录数据来源最近一次更新时间。 |
| `kb_articles` | `id`、`article_key`、`topic` | `article_key` 唯一。为同一条 FAQ 或政策提供稳定身份。退货规则的键为 `return-policy`。 |
| `kb_article_versions` | `id`、`article_id`、`version_no`、`title`、`body`、`aliases_json`、`scope_json`、`return_rule_json?`、`status`、`effective_from?`、`effective_to?`、`published_at?`、`editor_id` | 唯一 `(article_id, version_no)`。`draft` 或 `published`。已发布正文与规则只读，修订创建新版本。发布时锁定文章，在同一事务用当前时间关闭上个版本的时段并激活新版本。有效区间左闭右开，空的结束时间表示持续有效。`scope_json` 支持店铺通用或指定品类，检索按已知品类匹配。 |
| `conversations` | `id`、`customer_id`、`context_json`、`next_message_seq`、`last_message_at?` | 索引 `(customer_id, last_message_at)`。`context_json` 提供跨轮业务指代，锁定会话行后分配消息序号。 |
| `chat_turns` | `id`、`conversation_id`、`client_message_id`、`input_hash`、`status`、`attempt_no`、`lease_until?`、`started_at?`、`finished_at?`、`error_code?` | 唯一 `(conversation_id, client_message_id)`。部分唯一约束保证同会话最多一个活动回合。索引 `(status, created_at)` 和 `running` 上的 `lease_until`。 |
| `messages` | `id`、`conversation_id`、`seq`、`turn_id?`、`ticket_id?`、`sender_user_id?`、`role`、`text`、`payload_json` | 唯一 `(conversation_id, seq)`。角色 `customer`、`assistant`、`staff`。按 `(turn_id, role)` 保证每回合最多一条顾客输入和一条机器人回复，约束仅适用于有 `turn_id` 的消息。 |
| `tickets` | `id`、`ticket_no`、`conversation_id`、`customer_id`、`order_id?`、`source_turn_id`、`kind`、`case_key`、`status`、`assignee_id?`、`summary`、`evidence_refs_json`、`version`、`resolution?`、`resolved_at?` | `ticket_no` 与 `source_turn_id` 分别唯一。开放状态下 `case_key` 部分唯一，`case_key` 按会话、类别和订单生成。索引 `(status, kind, created_at)` 供队列筛选。 |
| `ticket_events` | `id`、`ticket_id`、`event_type`、`actor_user_id?`、`old_status?`、`new_status?`、`message_id?`、`request_id?`、`details_json` | 事件包括 `created`、`reused`、`assigned`、`replied`、`resolved`。按 `(ticket_id, created_at)` 查询。回复类事件在 `(ticket_id, actor_user_id, request_id)` 做部分唯一约束，防止重试重复发言。 |

订单、工单及消息创建时用同一事务维护外键关联的归属。顾客读取时从服务端身份过滤，越权与不存在使用相同的 `404`。FAQ 版本、物流和商品引用保留记录 ID 及查询时点。运营数据、对话记录、图快照各自使用独立的可访问范围。日志记录 `request_id`、`turn_id`、路由、节点耗时、工具结果码及模型用量，公开卡片和模型输入排除收货地址、电话号码等非必要字段。

## 6. HTTP API

统一前缀 `/api/v1`。同源 Cookie 会话使用 `HttpOnly`、`SameSite=Lax`，HTTPS 下启用 `Secure`。写请求用 `X-CSRF-Token` 请求头提交 token。服务端从登录会话加载有效账号和权限。JSON 错误用 `{ "error": { "code": "...", "message": "..." }, "request_id": "..." }`。可恢复的冲突可在 `error` 内带 `details`。HTTP 状态使用 `400` 参数错误、`401` 未登录、`403` 功能权限不足、`404` 资源不可见、`409` 状态或幂等冲突、`429` 限流、`503` 服务暂不可用。列表默认每页 20 条、最多 100 条。消息用 `after_seq` 增量分页，其他列表返回 `{items, next_cursor}`，用 `cursor` 和 `limit` 读取后续页。

### 6.1 登录与顾客端

| 方法与路径 | 请求与结果 |
| --- | --- |
| `GET /auth/csrf` | 返回 `csrf_token`，为登录及后续写请求建立 CSRF 上下文。 |
| `POST /auth/login` | `{login_name, password}`，签发会话并返回 `{user, csrf_token}`。 |
| `GET /auth/me`、`POST /auth/logout` | 返回当前账号或退出当前会话。 |
| `GET /conversations`、`POST /conversations` | 列出本人会话，或创建空会话并返回 `201` 和 `conversation_id`。 |
| `GET /conversations/{id}` | 返回会话元数据及 `active_turn_id`，刷新页面时重新挂载轮询。 |
| `GET /conversations/{id}/messages?after_seq=0&limit=50` | 按 `seq` 升序返回 `{items, next_after_seq, has_more}`。在工单视图可按 `ticket_id` 过滤，但仍检查归属。 |
| `POST /conversations/{id}/turns` | `{client_message_id, text}`。首次 `202`，幂等重放 `200`，返回 `{turn_id, status, user_message_id, assistant_message_id}`。`assistant_message_id` 在 `completed` 前为 `null`。 |
| `GET /conversations/{id}/turns/{turn_id}` | 返回同上和可空的 `error_code`。仅终态失败时含错误码。 |
| `GET /tickets`、`GET /tickets/{ticket_no}` | 查询本人的工单列表或工单状态、类别、更新时间及可见处理结果。 |
| `POST /tickets/{ticket_no}/replies` | `{request_id, text}`，顾客补充信息。首次 `201` 与消息 ID，重复相同请求返回已有消息。 |

公开只读商品库，供服务台和商品卡片提供上下文，不涉及注册、下单或支付：

| 方法与路径 | 请求与结果 |
| --- | --- |
| `GET /store/categories` | 返回在售品类及数量。 |
| `GET /store/products?q=&category=&sort=&offset=&limit=` | 返回在售商品分页，支持搜索、品类、价格区间和排序。 |
| `GET /store/products/{sku}` | 返回商品详情、属性和同类推荐。 |

### 6.2 客服工作台与管理员

| 方法与路径 | 请求与结果 |
| --- | --- |
| `GET /staff/tickets?status=pending&kind=after_sale` | 查询脱敏待受理队列，也支持查看本人负责的工单。管理员可查询全部。 |
| `GET /staff/tickets/{ticket_no}` | 按角色返回工单、版本、证据摘要和允许查看的工单事件。已分配工单的详细信息面向负责人和管理员。 |
| `POST /staff/tickets/{ticket_no}/actions` | `{action, expected_version, assignee_id?, resolution?}`。`claim` 供客服认领，`assign` 供管理员指派或改派，`resolve` 供负责人及管理员结案。成功返回工单最新状态及版本。 |
| `POST /staff/tickets/{ticket_no}/replies` | `{request_id, text}`。负责人或管理员回复，返回消息 ID，在顾客原会话展示。 |
| `GET /admin/products`、`POST /admin/products`、`PATCH /admin/products/{id}` | 查询 SKU、创建或维护价格、库存及上下架状态。创建返回 `201`。 |
| `GET /admin/orders`、`POST /admin/orders`、`PATCH /admin/orders/{id}` | 查询订单及明细、创建种子之外的演示订单、更新处理状态。订单归属和成交明细在创建时写入。 |
| `PUT /admin/orders/{id}/shipment` | 创建或更新单运单快照，接收承运商、运单号、物流状态、位置及最近事件、妥投、预计送达时间。来源和同步时间由服务端记录。 |
| `GET /admin/kb/articles`、`POST /admin/kb/articles`、`GET /admin/kb/articles/{id}/versions` | 查询、建立政策或 FAQ，查看历史版本。 |
| `POST /admin/kb/articles/{id}/versions`、`PATCH /admin/kb/articles/{id}/versions/{version_id}` | 创建或修改草稿的标题、正文、检索别名、范围和结构化规则。 |
| `POST /admin/kb/articles/{id}/versions/{version_id}/publish` | 发布已通过校验的草稿，立即生效并返回版本号和生效时间。 |

所有消息 `text` 去除首尾空白后须为 1–2,000 字符。`client_message_id` 和回复请求体的 `request_id` 都由调用端生成 UUID。重复回复在鉴权后先查询已有回复，再校验工单当前状态。重复 ID 携带不同内容时返回 `409 IDEMPOTENCY_CONFLICT`。错误响应的 `request_id` 由服务端生成，用于查询本次 HTTP 请求日志。消息 `payload_json` 对外通过下列 `payload` 结构返回。前端按 `type` 渲染，文本按纯文本显示。

```json
{
  "id": "77ea9db1-ebe1-4634-bdea-297037d9e57c",
  "seq": 12,
  "role": "assistant",
  "text": "这笔订单正在运输中。需要我帮你提交售后申请吗？",
  "payload": {
    "blocks": [
      {
        "type": "tracking",
        "order_no": "ORD001",
        "status": "in_transit",
        "last_location": "广州转运中心",
        "last_event_at": "2026-12-10T02:30:00Z",
        "eta_at": null,
        "source": "manual",
        "synced_at": "2026-12-10T03:00:00Z"
      }
    ],
    "citations": []
  }
}
```

`blocks` 首版另外支持 `product`（`sku`、`name`、`price_cents`、`currency`、`in_stock`）及 `ticket`（`ticket_no`、`kind`、`status`）。引用 `citations[]` 含 `article_key`、`title`、`version_no`、`effective_from`。历史卡片是该条消息生成时的快照，打开工单详情时取当前状态。助手消息的 `payload.trace` 保存本次回合的意图、路由方式、工具节点状态和耗时，以及证据数量、业务动作和工单号，用于服务台展示和问题排查。

## 7. 第一版开发顺序

每批次交付一个可独立验收的流程。目录为新项目建议布局，可以先建立 Flask 和 Vue 的最小工程，再随纵向场景扩展。

| 顺序 | 要实现的工作 | 对应目录 | 该批次完成条件 |
| --- | --- | --- | --- |
| 1. 启动与权限 | Flask 工厂、配置管理、PostgreSQL 连接、Alembic、登录及角色、Vue 路由骨架、种子账号和错误协议。提供 `DATABASE_URL`、`SECRET_KEY` 和模型配置示例。 | `backend/app/`、`backend/migrations/`、`backend/tests/`、`frontend/src/router/` | 空库能迁移和灌入数据，顾客与管理员登录后分别进入对应入口，顾客访问后台 API 得到 `403`。 |
| 2. 业务查询和后台维护 | SKU、订单明细、运单、FAQ 与版本管理。优先完成查询服务和规则计算，再建维护页面。 | `backend/app/catalog/`、`backend/app/orders/`、`backend/app/knowledge/`、`backend/app/after_sales/`、`frontend/src/admin/` | `ORD001` 能查到种子物流，另一位顾客无权读取。后台发布新活动后，当前查询只命中生效版本。 |
| 3. 文本客服纵向打通 | 会话、消息、任务表及 worker。先用固定路由与模板跑通一个查单回合，再接 LangGraph Router、商品、FAQ 和多意图。实现顾客端轮询与卡片。 | `backend/app/chat/`、`backend/app/conversation_graph/`、`frontend/src/customer/` | 支持重复提交复用、页面刷新恢复，以及同一轮「查物流 + 退货咨询」。模型失败时有可预期的模板回复。 |
| 4. 售后和人工闭环 | 接入售后规则服务，完成建单提议与原子落库、客服认领和回复、工单状态及原会话结案消息。 | `backend/app/after_sales/`、`backend/app/tickets/`、`frontend/src/staff/`、`frontend/src/customer/` | 顾客提交申请，客服认领、回复和结案，顾客在原会话能查到整个过程。同一诉求重试只产生一张活动工单。 |
| 5. 回归与演示 | 将并发、权限、失败恢复、版本生效和稳定演示数据写入验收。记录端到端和模型调用耗时。 | `backend/tests/`、`frontend/` | 从空库完成迁移和种子初始化，运行后端测试和前端构建，跑通上述顾客、客服、运营三类流程。 |

**本地运行约定。** 第一批次建立 `backend/pyproject.toml`、`backend/alembic.ini`、`backend/app/__init__.py`、`frontend/package.json` 和 `frontend/vite.config.ts`。在 `backend/` 下提供 `alembic upgrade head`、`flask --app app:create_app seed-demo` 和 `flask --app app:create_app run` 三个入口。第三批次增加 `flask --app app:create_app run-worker`，并把 checkpointer 初始化纳入数据库启动流程。在 `frontend/` 下用 `npm run dev` 启动页面，由 Vite 将 `/api/v1` 代理到 Flask。用 `pytest` 和 `npm run build` 做交付检查。并发与部分唯一索引相关的集成验收使用 PostgreSQL。

**演示种子**至少包含两个顾客、两位客服、一位管理员、可售及下架 SKU、两个顾客各自的订单、带运单与无轨迹订单、现行与过期优惠各一条，以及一份带结构化规则的退货政策。`ORD001` 归第一个顾客，另一个顾客的订单号用于验证权限边界。模型测试用可注入的固定输出，真实模型只在演示账户和脱敏数据上联调。

### 首版验收用例

| 验收项 | 必须达到的结果 |
| --- | --- |
| 查单和多轮 | 顾客查本人 `ORD001`，再说「这单能退吗」，系统引用同笔已核验订单和适用政策。问法属于资格咨询时，流程只读。 |
| 多意图与缺信息 | 一轮同时问物流和优惠时返回两项结果。没有订单号时可先回答优惠，并追问单号。 |
| 产品与政策准确 | 推荐只含可售且符合预算的商品。过期优惠和发布中的草稿在当前问答中均不可命中。明确的否定结论、证据缺失和工具失败有对应的用户表述。 |
| 越权 | 另一个顾客查 `ORD001`、直接访问其他会话或工单，均得不到业务数据。后台写入仅管理员可用。 |
| 回合重试与恢复 | 提交响应丢失后用原 `client_message_id` 重发，只保留一条用户消息。worker 中断且租约过期后可恢复。旧尝试迟到提交产生零条额外消息或工单。 |
| 工单并发 | 两位客服同时认领，一位成功、一位收到冲突。顾客及客服多次重放相同回复请求，在原会话只显示一次。 |
| 售后闭环 | 用户明确申请后收到已落库工单编号。负责人回复和结案后，顾客可见处理结果，工单和消息状态一致。 |
| 服务台与轨迹 | 顾客登录后进入服务台，可直接发起快捷咨询并看到最近订单、进行中工单和最近会话。助手消息可展开 Agent 处理轨迹，显示意图、工具状态和耗时；未登录用户不能读取订单或工单。 |

首版记录业务结果正确率、错误转人工率、自动解决率、以及从提交到回合终态的 P95 时长。回归集为每条样例标注预期路由、证据和应有的业务动作。自动解决率采用顾客确认或人工标注，未确认回合单独统计。首次联调先记录基线，再根据演示与试用量设目标。

## 8. 第二阶段图片匹配

扩展消息输入，增加经过身份校验的图片上传和 `attachment_id`，让 Router 支持图片商品意图。视觉模型提取品类、品牌和可见规格后，复用首版 `catalog.search` 与商品卡片。识别模糊时返回待确认的候选或补拍提示。先用商家商品图和顾客拍摄图做评测，记录 Top-3 SKU 命中率，再依据评测决定是否使用图像向量检索。该阶段复用首版会话、商品和订单权限模型。

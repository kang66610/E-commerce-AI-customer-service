# 千姬商城客服

Vue 3、Flask、PostgreSQL 和 LangGraph 电商智能客服系统。顾客从服务台进入在线客服、查看订单和工单。客服在工作台认领、回复和结案。管理员可维护商品、订单、物流和知识库，并查看经营数据看板。

## Windows 本地启动

需要 Python 3.11+、Node.js 22.12+ 和本机 PostgreSQL。在项目根目录打开 PowerShell。当前工作区的便携版数据库使用 `127.0.0.1:55432`，数据库名为 `support_demo`，数据目录为 `.runtime/pgdata-operations`。如果工作区尚未准备便携版，可以使用本机已有的 PostgreSQL，并在 `.env` 中配置 `DATABASE_URL`。数据库账号需能运行迁移和创建 `support_graph` 模式。

### 1. 初始化数据库和依赖

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    $secret = python -c 'import secrets; print(secrets.token_hex(32))'
    (Get-Content '.env.example' -Raw).Replace('SECRET_KEY=', "SECRET_KEY=$secret") |
        Set-Content '.env' -Encoding utf8
}
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e './backend[dev]'
if (Test-Path -LiteralPath '.runtime/start-native-db.py') {
    .\.venv\Scripts\python.exe .runtime\start-native-db.py
}
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m flask --app app:create_app seed-demo
..\.venv\Scripts\python.exe -m flask --app app:create_app seed-operations
..\.venv\Scripts\python.exe -m alembic check
Pop-Location
Push-Location frontend
npm.cmd ci
Pop-Location
```

新库应到达迁移 `0019`。启用知识库向量检索前，数据库账号需要能执行 `CREATE EXTENSION vector`（迁移 `0016` 会自动尝试）。两个初始化命令可以重复运行。`seed-demo` 提供基础账号、商品目录、四笔基础订单和知识库。`seed-operations` 追加 90 笔相互关联的经营订单及配送、客服、工单、售后和评测记录。已有数据库先停止 API 和 Worker，执行 `alembic upgrade head` 后再启动。

### 2. 启动三个进程

每个终端从项目根目录开始，分别执行下列命令。

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m flask --app app:create_app run --host 127.0.0.1 --port 5000
```

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m flask --app app:create_app run-worker
```

```powershell
Set-Location frontend
npm.cmd run dev
```

浏览器打开 [本地顾客服务台](http://127.0.0.1:5173/)。未登录也可以浏览商品库。登录入口在 [登录页](http://127.0.0.1:5173/login)，本地验收账号见下方表格。`/api/v1/health` 可确认 API 和数据库连通。worker 首次启动时会建立 LangGraph 检查点，并输出 `Text support worker ready`。发送消息后一直停在「正在查询」时，先检查 worker 进程及其 `DATABASE_URL` 是否与 Flask 一致。

#### Worker 并发

PostgreSQL 下每个常驻 Worker 默认并行处理 4 个独立会话。通过 `CHAT_WORKER_CONCURRENCY` 或 `run-worker --concurrency 4` 调整，范围为 1 到 8。命令行优先，设置为 1 可恢复串行处理。`--once` 每次只领取一轮，SQLite 保持串行。健康检查的 online 统计进程心跳，单进程开启 4 个并发名额时通常显示 1。

同一会话只能有一个排队或执行中的回合。重复提交相同消息编号会复用原回合，另一条消息在当前回合结束前会收到 HTTP 409，浏览器保留草稿。扩容时需要同时考虑模型接口限额、数据库连接和本地检索负载。每个并发名额使用独立的 PostgreSQL 检查点连接。详见[并发实测与复测方法](docs/worker-concurrency.md)。

### 3. 登录账号

默认密码为 `DemoShop!2026`。也可在第一次执行 `seed-demo` 前通过 `.env` 的 `DEMO_PASSWORD` 设置。演示不同账号时使用不同浏览器或独立浏览器配置文件。

| 角色 | 账号 | 登录后 |
| --- | --- | --- |
| 顾客 | `customer1`、`customer2` | 顾客服务台、商品库、在线客服、我的订单、帮助中心。`customer1` 的 `ORD001` 有物流轨迹，`ORD002` 暂无轨迹。 |
| 客服 | `staff1`、`staff2` | 客服工作台，可认领待受理工单、回复和结案。 |
| 管理员 | `admin` | 数据看板、商品管理、订单与物流、FAQ 与政策。 |

## 经营数据看板

管理员登录后从侧栏进入「数据看板」。页面支持最近 7、30、90 天或自定义范围，按北京时间汇总，并在页面可见时每 15 秒读取数据库。订单金额排除已取消订单，退款按首次确认退款的日期统计。库存和知识库展示当前状态，订单、运单、工单及售后状态展示所选范围内记录的当前状态。CSV 包含每日明细、状态分布和评测指标。

经营趋势支持折线图和柱状图切换，选择日期可查看具体数值。订单、运单、工单、售后和客服状态可以用环形图查看占比，也可以切换为横向条形图。品类、知识库与评测场景按数量比较。

初始化的经营数据适合验证图表、报表和业务流程，不计入正式上线门槛。真实回合完成评审后，可以在 `backend/` 运行下列命令，把人工标签导入数据库供看板使用。

```powershell
..\.venv\Scripts\python.exe -m flask --app app:create_app import-support-labels support-review.json
```

## 演示流程

| 步骤 | 操作 | 预期结果 |
| --- | --- | --- |
| 运营维护 | 用 `admin` 新建一个可售商品，调整价格、库存和 SKU 属性。在订单与物流中打开 `ORD001`，更新最新物流节点。在 FAQ 与政策中创建一条配送说明，先保存草稿，再发布新版。 | 顾客目录显示更新后的价格，`customer1` 查询 `ORD001` 可见最新节点。帮助中心只检索当前生效的版本，管理员可查看此前版本。 |
| 多轮客服 | 用 `customer1` 提问「推荐一款五百元以内的手表，顺便查物流，最近有什么优惠？」再回复「ORD001」和「这单能退吗？」 | 首轮返回商品、优惠与订单号追问，接着查询物流并引用适用的退货政策。刷新页面可继续原对话。 |
| 售后与重复提交 | 用 `customer2` 发送「我要申请退货」，补充「单号是 ORD003」，在多件商品的追问中回复一项 SKU。另开对话申请同一件商品的退货。 | 同一顾客、订单和商品共用未结案的售后工单。订单里另一件商品可以单独申请。 |
| 换货与查询另一单 | 用 `customer2` 发送「耳机右耳没声，我想换货，顺便查另一单 ORD004」，再回复已签收订单的订单号和 SKU。另开对话发送「查换货进度」。 | 物流节点可先显示 ORD004 的查询结果，换货节点继续核对商品。客服审核和改派沿用同一条售后记录，顾客可跨对话查进度。 |
| 人工闭环 | 两名客服同时认领。受理人查看交接信息并请求补充，管理员可改派。顾客在工单卡片提交说明或图片凭证，客服回复后结案。 | 一人认领成功，另一人看到冲突提示。补充后恢复处理中，结案结果可在原对话和关联对话查看，仍需处理时可重新打开。 |
| 权限 | 用 `customer1` 查询归属 `customer2` 的 `ORD003`。用普通客服访问商品后台。 | 顾客看不到他人订单详情，客服无法访问管理员后台。 |

在已经运行多日的数据库里演示退货时，如果 `ORD003` 的签收时间已超出政策窗口，可以用管理员为 `customer2` 新建订单，在物流表单将状态设为「已送达」并填写当日签收时间，然后使用新订单号演示。

本地路由是默认模式。需要启用模型辅助识别时，在 `.env` 配置 `CHAT_MODEL` 与 `CHAT_MODEL_API_KEY`，如使用兼容接口再设置 `CHAT_MODEL_BASE_URL`，随后重启 worker。路由请求先替换可识别的订单号、电话、邮箱、姓名和地址。默认直接显示业务结果。如需额外生成回复导语，设置 `CHAT_MODEL_COMPOSE=1` 后重启 Worker，导语请求仅发送意图和执行状态。检索改写从历史消息提取限定的主题词，检索日志会脱敏。规则不能覆盖任意格式的个人信息。需要完全禁止外部模型调用时，在 API 和 Worker 设置 `MODEL_OFFLINE=1` 并重启。外部图片识别默认关闭，开启后图片内容可能包含个人信息。商品价格、库存、物流和政策正文由业务数据生成。模型缺失、超时或返回错误时使用本地路由和模板回复。

MiMo 可通过 `CHAT_MODEL_THINKING=disabled` 关闭思考模式，设置为 `enabled` 可开启。留空时使用模型默认配置。修改后重启 worker。 [MiMo 思考模式文档](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/other/deep-thinking)

## 空库回归

在项目根目录执行。先安装后端开发依赖和前端依赖，并准备好带 pgvector 的 PostgreSQL、Edge 和本地模型。脚本默认使用 `.runtime/postgres/embedded_postgres/pginstall`，也可用 `--pg-home` 指定带 bin、lib 和 share 的安装目录。只在本地回环地址启动临时集群。PostgreSQL 专项和浏览器测试分别迁移、初始化独立数据库，测试进程退出后清理集群。浏览器测试使用本地路由。存在 `.runtime/vision-samples/keyboard.jpg` 时自动执行图片测试，也可以指定 `TEST_VISION_IMAGE`。

```powershell
$env:MODEL_OFFLINE = '1'
$env:TEST_BROWSER_CHANNEL = 'msedge'
$testTemp = Join-Path (Resolve-Path '.runtime').Path ('pytest-' + [Guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q backend/tests --ignore=backend/tests/test_postgres_acceptance.py --basetemp $testTemp
.\.venv\Scripts\python.exe scripts/acceptance.py
```

`--suite postgres` 和 `--suite browser` 可以分别复测。手动运行 PostgreSQL 专项时只给 `TEST_POSTGRES_URL` 传入专用验收库，浏览器测试需使用另一个新库。两组测试会修改相同的演示订单。

前端类型检查和生产构建在 `frontend/` 执行 `npm.cmd run build`。手动浏览器回归在独立空库执行迁移和 `seed-demo`，仅为此库启动 API 与常驻 Worker。用 `API_PROXY_TARGET` 指向该 API，启动前端后设置 `TEST_BASE_URL` 并运行 `npm.cmd run test:e2e -- --workers=1`。

分类首次请求使用 JSON 模式，超时参数为 4 秒。空响应、格式校验失败、超时或连接错误会触发一次工具调用重试，超时参数为 3 秒。两次失败后使用本地规则。追踪中的 `router.attempt` 记录尝试顺序、格式、耗时及异常类型。参见[多轮对话实测记录](docs/dialogue-latency.md)。

### 真实模型多轮对话回归

在已启动的开发环境中，使用保留初始订单和会员政策的测试账号。确认 Worker 启动日志显示 `Classifier: configured model`，并关闭离线模式。在 `frontend/` 下执行以下命令。测试会产生模型费用并保存客服对话，不提交订单变更。

```powershell
$env:TEST_LIVE_DIALOGUE = '1'
$env:TEST_BROWSER_CHANNEL = 'msedge'
try {
    npm.cmd run test:e2e -- dialogue.spec.ts --workers=1
} finally {
    Remove-Item Env:TEST_LIVE_DIALOGUE
}
```

两条用例分别验证多笔订单的查询范围与政策切换、商品列表指代与跨账户隔离。每个会话都检查至少一次模型识别。纯编号补充、明确的序号追问可由规则直接解析。离线测试 `backend/tests/test_dialogue.py` 另行覆盖误分类、过期确认、信息补全和模型上下文边界。

## 生产运行检查

- `GET /api/v1/health` 检查 API 和数据库。`GET /api/v1/health/workers` 报告在线进程、积压和租约状态。常驻 Worker 每轮任务之间约每 10 秒更新一次。70 秒无心跳、队列等待达到 60 秒或存在过期租约时返回 503 和告警代码，管理员看板同步提示。可将该接口接入外部告警系统。
- 聊天页的转人工按钮直接请求 `POST /api/v1/conversations/{id}/handoff`。API 在同一事务内终止未完成回合、清除待确认操作并创建或复用人工工单。即使 Worker 停止，已登录顾客仍可向人工提交问题。
- 取消订单、修改地址和申请退款需要确认卡片或完整确认短语。确认仅对对应会话的上一条提示和订单版本有效，15 分钟后过期。普通“确认”不能授权这三种操作。
- 已核验付款的订单取消后进入待退款。管理员先核对原支付渠道是否已有退款，防止重复退款。在支付平台处理后，到订单详情录入 Stripe Refund ID。系统只查询并核对回执，不发起真实扣款或退款。取消后补录支付也会进入待退款。迁移 0017 将历史已取消且有实付金额的订单标为待核验，需核实历史回执。只有全额退款成功才记入经营报表。

浏览器用例覆盖三种账号、运营维护、顾客对话和完整工单流程，并模拟服务已接收请求但浏览器丢失响应。PostgreSQL 专项用例覆盖重复提交、跨账号访问、过期租约回收、迟到写入、建单后写回复失败回滚，以及重试耗尽后重新发送。运行普通 `pytest -q` 时使用 SQLite 完成轻量测试，设置 `TEST_POSTGRES_URL` 会同时执行 PostgreSQL 专项测试。

回合提交到完成的耗时取 `chat_turns.finished_at - chat_turns.created_at`。Worker 日志记录单次尝试运行时间。启用模型辅助路由后，日志也会记录分类调用耗时和失败回退。在线客服通过 SSE 展示工具处理进度，重连时使用事件编号续读，并通过回合接口轮询确认最终状态。正文与工单变更在同一事务提交。

工单从创建时起计首次人工回复时限，普通 30 分钟，优先 10 分钟。认领和改派保留原时限，发给顾客的人工回复、补充请求或结案结果记录首次响应。超时在客服队列标记，可使用首响筛选查看。

## 承运商轨迹和商品售后

1. 在 API 的 `.env` 配置 `EASYPOST_API_KEY`，在 EasyPost 创建或找到与真实运单对应的 Tracker。管理员在订单页保存运单号，再输入 `trk_...` 并点击「同步承运商轨迹」。管理员可以再次点击核对最新轨迹。顾客端和 Agent 读取同一份已核实快照。同步失败时保留上次轨迹，运输中的运单超过 24 小时未同步会显示提示。 [EasyPost Tracker 文档](https://docs.easypost.com/docs/trackers)
2. 顾客申请退货后生成独立的商品售后单。客服审核后，顾客在原对话的工单详情填寄回运单号，客服验收后由管理员审批退款金额。售后进度会在关联对话回传，工单结案与售后状态分别记录。
3. 在 API 的 `.env` 配置 `STRIPE_API_KEY`，管理员在订单页核对 `pi_...`。支付记录的币种应为 CNY，`metadata.order_no` 应为系统订单号。商家计算的整单优惠用 `metadata.discount_cents` 保存，实付加优惠须等于系统商品合计。本流程按已核实的实付比例分摊整单优惠，并同时限制商品和订单累计退款金额。
4. 批准退款金额后，由管理员在 Stripe 执行退款。退款记录的 `metadata.return_case_id` 使用工作台展示的售后单 ID。回到工作台录入 `re_...` 并核对回执。只有支付单号、售后单 ID、金额、币种、环境和退款状态全部匹配时，顾客端才会显示 Stripe 确认的退款结果。 [Stripe 支付查询](https://docs.stripe.com/api/payment_intents/retrieve) · [Stripe 退款查询](https://docs.stripe.com/api/refunds/retrieve)

换货使用同一售后记录的审核、寄回和验收流程。验收后由受理客服登记换出商品的运单，确认完成后顾客会看到换货结果。

### 条件售后和动态规划

普通咨询沿用快速路由。条件换货或按购买时间查询售后并搭配商品推荐时，Planner 生成目标，Executor 执行白名单工具，Verifier 检查结果，Replanner 根据证据添加后续任务。换货初步条件明确不满足且顾客要求备选方案时才检查退货资格。推荐根据商品目录中的价格与参数比较。

动态工具阶段最多 8 个执行与校验步骤、5 次工具调用，预算 5 秒，模型费用为零。售后申请须在对应对话回复「确认换货」或「确认退货」。确认有效期 15 分钟并绑定上一条回复，提交前由业务模块重新核对订单商品和资格。

政策问答展示引用的具体版本和适用范围。订单资格按下单时生效的政策和订单项品类判断。新订单保存下单时的品类，旧订单在迁移时用现有目录回填。存在多件商品且适用不同政策时，顾客可以指定 SKU。订单实际优惠和实付取自核实过的支付记录。

### 2026-12-10 验收记录

在独立 PostgreSQL 18.6 空库应用 `0001` 至 `0004`，并核对第二次初始化前后的记录编号及数量。15 项后端功能测试、5 项 PostgreSQL 专项测试和 8 项 Edge 浏览器测试通过。前端构建和 Compose 配置校验通过。

本次浏览器验收包含 8 个在首次尝试完成的回合。提交到数据库完成的中位数为 147 ms，P95 为 240 ms。该样本使用本地路由，时间包含队列等待和处理，浏览器轮询渲染耗时另计。

## 图片找商品

顾客在「在线客服」点击「添加图片」，选一张 5 MB 以内的静态 JPG、PNG 或 WebP，确认预览后发送。可以只发送图片，也可以同时补充预算或品类。系统按照片中的品类查找至多三个在售商品，在原对话显示照片和商品卡片。照片特征不够清楚时，会请顾客确认品类或补拍正面。历史图片通过当前会话的权限访问。

在项目根目录准备本机 CPU 识别模型。首次下载约 156 MB，后续运行识别时使用本地文件。

```powershell
.\.venv\Scripts\python.exe -m pip install -e './backend[dev,vision]'
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m flask --app app:create_app setup-vision
Pop-Location
```

安装完成后重启 Flask 和 `run-worker`。本地模型默认放在 `.runtime/vision-clip`，也可以通过 `.env` 的 `VISION_MODEL_DIR` 指定。使用 MiMo 识图时，先显式设置 `ALLOW_REMOTE_IMAGES=1`，将 `VISION_MODEL` 设为 `mimo-v2.6-flash`，即可复用 `CHAT_MODEL_BASE_URL`、`CHAT_MODEL_API_KEY` 和 `CHAT_MODEL_THINKING`。例如 `CHAT_MODEL_THINKING=disabled` 会同时关闭文本路由和图片识别的思考模式。模型接收经缩放并移除元数据的图片。视觉接口调用失败时自动回退到本地模型。 [MiMo 图像理解文档](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/multimodal-understanding/image-understanding)

如已有进程占用 `5000`，可将本项目 Flask 启动命令改为 `--port 5001`，并在运行 Vite 前设置 `$env:API_PROXY_TARGET = 'http://127.0.0.1:5001'`。浏览器仍访问 `5173`。

图片浏览器用例使用一张公开的机械键盘照片。将 `TEST_VISION_IMAGE` 设置为该照片的本地绝对路径后，可以在 `frontend/` 执行 `npm.cmd run test:e2e -- tests/image-chat.spec.ts`。 [验收用键盘照片](https://commons.wikimedia.org/wiki/File:Keychron_K4_mechanical_keyboard.jpg)

### 图片识别验收

本机 CLIP 通过实际上传接口、LangGraph 和 PostgreSQL 验收。4 张公开商品照片的 Top-3 同品类参考 SKU 命中为 3/4。键盘、耳机和手表正面照直接返回对应候选。充电器照片触发品类确认，回复「配件」后返回 `QJ-004`。手表侧背面照和非商品照片均给出澄清提示。这里的参考 SKU 来自店内同类商品，照片与样例规模适用于功能验证。 [键盘](https://commons.wikimedia.org/wiki/File:Keychron_K4_mechanical_keyboard.jpg) · [耳机](https://commons.wikimedia.org/wiki/File:Sony_Headphones_(40476165073).jpg) · [手表正面](https://commons.wikimedia.org/wiki/File:Apple_Watch_Series_4_Extract.png) · [充电器](https://commons.wikimedia.org/wiki/File:Wireless_Charger_white_front.jpg) · [手表侧背面](https://commons.wikimedia.org/wiki/File:Apple_Watch_Series_4_40mm_space_gray_Aluminum.jpg)

## 知识库与混合检索

知识库保存版本化政策，支持批量导入说明书和售后政策，并对顾客问题做检索增强回答。链路为：Query Rewrite → 主题、品类、生效时间过滤 → BM25 关键词召回 + BGE-M3 向量召回（PostgreSQL + pgvector）→ RRF 融合 → BGE-Reranker 精排 → 证据充分性判断。有依据时返回政策正文，并附标题、版本号、生效时间和检索轨迹；证据不足时明确说明并建议转人工。模型文件缺失或 `RAG_ENABLED=0` 时自动退回原有关键词检索。

### 准备模型与索引

```powershell
.\.venv\Scripts\python.exe -m pip install -e './backend[dev,rag]'
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m flask --app app:create_app setup-rag
..\.venv\Scripts\python.exe -m flask --app app:create_app reindex-kb
Pop-Location
```

`setup-rag` 下载两份量化 ONNX 模型，共约 1.1 GB：BGE-M3 约 570 MB，BGE-Reranker-v2-M3 约 570 MB，默认放在 `.runtime/rag-bge-m3` 和 `.runtime/rag-bge-reranker`。首次加载约 2 秒，之后查询在 CPU 上运行。删除模型目录或设置 `RAG_ENABLED=0` 即可停用向量与精排。

`.env` 可选配置：`RAG_ENABLED`、`RAG_QUERY_REWRITE`（默认开启，使用 `CHAT_MODEL` 改写问题）、`RAG_EMBEDDING_MODEL_DIR`、`RAG_RERANKER_MODEL_DIR`。相似度与精排阈值见 `create_app` 中的 `RAG_MIN_VECTOR_SCORE` 与 `RAG_MIN_RERANK_SCORE`。

### 后台功能

管理员在「知识库」中可使用四个页签：

| 页签 | 功能 |
| --- | --- |
| 条目与版本 | 维护政策草稿、发布版本、查看生效历史和分段向量状态。 |
| 文档导入 | 批量上传 TXT、Markdown、PDF、DOCX，解析后预览分段，确认后保存为草稿并进入审核发布流程。 |
| 检索调试 | 输入问题后查看改写后的查询、BM25/向量/RRF/精排候选与分数、过滤条件、耗时和最终证据判断。 |
| 质量数据 | 近 30 天检索次数、知识命中率、有据回答率、平均耗时、未命中问题排行和失效知识提醒。 |

统计口径：命中率 = 返回证据的检索次数 / 全部检索次数；有据回答率 = 有依据回答次数 / 全部检索次数；未命中问题按查询文本聚合。失效提醒覆盖发布时间超过 180 天、近 90 天无命中或尚未发布的条目。

检索日志写入 `kb_retrieval_logs`，分块与向量写入 `kb_chunks`。发布或编辑版本会自动重建分块并生成向量；批量导入的文档默认是草稿，需在「条目与版本」中发布后才会进入检索。

## 客服质量与检索回归

管理员打开“客服质量”或 `/admin/quality`，按回合 ID 查看从排队、上下文、路由、模型与工具、检索、组织回复到事务提交的记录。每次 Worker 尝试分开保留。嵌套步骤时间包含在父步骤内，不要相加。重试的排队列显示自提交至当次认领的累计等待。追踪按回合存储在本地数据库，记录步骤名、状态、耗时、文章键和版本等信息。原始工具参数和异常消息不写入追踪。人工接管显示为单独回合。进程突然退出时，未完成的尝试可能只保留认领信息，下一次认领将标记过期。历史回合没有补造追踪。

1. 顾客在客服回复下选择已解决或未解决。反馈可以更改，不直接替代人工审核标签。
2. 管理员选择“待排查”查看未解决、失败、降级或无证据等回合。历史输入和回复经规则脱敏后展示，仍需人工核对。
3. 把知识问题整理为独立、无个人信息的问题，选取预期文章键或“应当拒答”，保存并回归。每个回合最多保留一个样本，编辑后可重测，也可移出。回放不提交对话、不执行订单工具、不调用外部查询改写、不写入经营检索日志。
4. 在 `backend/` 运行下列命令。第一条用于带本地 BGE 模型的演示知识库，第二条评估独立扩展样本，第三条重新评估当前库人工收录的样本并更新最近一次结果。

```powershell
..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-rag --dataset tests/fixtures/retrieval.json --gate
..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-rag --dataset tests/fixtures/retrieval_holdout.json
..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-rag --reviewed --gate
```

输出 JSON 包含首位命中率、Recall@3、MRR、负例错误回答数及各样本的实际文章键、版本、检索模式、耗时和诊断。每题一个期望文章键，负例用 null。正例指标按通过证据过滤、按文章去重后的前三条计算，空分母为 null。严格门槛要求样本非空、正例全部首位正确、负例全部无命中。可同时传入文件和已审核样本，ID 需唯一。验收脚本在专用 PostgreSQL 库检查固定集，浏览器全量验收后还会重放在浏览器测试库中收录的样本。原有业务评测另行运行。

## 标注评测

在 `backend/` 执行 `..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-support <标注文件.json>`。标注文件是回合记录数组。`correct` 标记业务结果是否正确，`expected_escalation` 和 `escalated` 分别记录预期与实际转人工，`resolved` 由顾客确认或人工标注，`latency_ms` 为提交至完成的毫秒数。图片样本可以提供 `expected_sku` 与按返回顺序排列的 `skus`。无标注解决结果的回合单独统计，分母为零时输出 `null`。

```powershell
..\.venv\Scripts\python.exe -m flask --app app:create_app export-support-evidence --hours 168 --limit 500 |
    Set-Content -Encoding utf8 support-review.json
..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-support support-review.json --gate
```

导出包含回合 ID、工具路由、证据版本 ID、完成耗时和可用的人工首响时间。需人工标注 `scenario`、`correct`、`critical`、`expected_escalation` 和 `repeat_contact`。重复咨询按顾客因同一问题再次求助标注，观测窗口未结束时留空。Worker 的结构化日志按同一个 `turn_id` 记录排队、模型分类和工具耗时。

上线门槛要求每条样本 ID 唯一，商品、物流、政策、多意图、售后、人工、故障恢复和权限各有至少 3 条标注。整体业务正确率至少 95%，至少 30 条，关键样本至少 5 条且零失败。至少 5 条应转人工样本且零漏转，至少 5 条实际转人工样本且误转率不超过 15%。至少 10 条已核实重复咨询结果且重复率不超过 20%。回合 P95 上限 10 秒，至少 30 条。人工首响 P95 上限 30 分钟，至少 5 条。样本不足或任一项不达标时，命令返回退出码 1 并列出原因。

公开照片能验证品类识别、同类商品推荐和模糊图处理。正式的 SKU 评测需要商家的 SKU 对应商品图，以及有真实 SKU 标签的顾客拍摄图，用来覆盖同品类不同型号、光线和视角变化、遮挡与无匹配场景。

MiMo JSON 模式复测增加了一张公开音箱照片。五张商品样片各自的同品类参考 SKU 均进入 Top 3。七张样片中六张符合预先标注的预期，手表侧背面样片在预期澄清时返回了同类候选。 [JBL GO4 音箱照片，TaurusEmerald，CC BY-SA 4.0](https://commons.wikimedia.org/wiki/File:JBL_GO4_Speaker.jpg)

阶段设计见[开工方案](docs/superpowers/plans/2026-12-10-ecommerce-support-v1.md)。

## 客服工具注册与审计

客服快速路由和动态任务规划通过统一注册表调用商品查询、商品对比、历史订单、物流、实付与售后资格。读取工具按登录顾客核实范围，采用输入与输出 Schema、单次预算及有限重试。连续失败触发 Worker 进程内 30 秒熔断，冷却后允许一次试探调用。读取不缓存订单、库存或售后结果。

售后申请仅对明确的顾客指令或已绑定的确认回合生效，按回合做幂等控制，业务模块继续按订单商品复用处理中工单。地址修改、取消订单和退款申请属于高风险操作，经顾客确认后由 Worker 在业务事务中执行。实际退款仍由支付平台处理，管理员核验回执。

管理员可以通过 `GET /api/v1/admin/tools` 查看工具清单和 Schema，通过 `GET /api/v1/admin/tools/audit` 查看调用状态、耗时、尝试次数与成本。审计保留账号和回合关联，局部查询结果和顾客原文不写入审计表。

## 顾客偏好与会话记忆

顾客可在[个性化偏好](http://127.0.0.1:5173/customer/preferences)开启或关闭个性化，并查看、添加、修改和删除按品类保存的预算、用途、佩戴偏好和尺码。默认关闭。开启后，客服只保存识别到的明确长期偏好，并记录来源、置信度和 180 天有效期。关闭后，后续对话停止读取和自动保存偏好，现有条目仍可查看和删除。

短期记忆保留最近对话和当前任务。会话摘要只保留最近商品品类和有限的意图标签，供同一会话继续推荐时参考。历史订单、售后、库存和退款状态通过业务工具查询。个性化偏好优先用于补足当前请求缺失的条件，商品规格以目录标注为准。

### 可选的商城演示数据

仅在本地演示库初始化完成后，在 `backend/` 运行 `..\.venv\Scripts\python.exe -m flask --app app:create_app seed-market`。整批采用事务导入，已存在 ORDZM 订单时跳过。重启 API 后打开商品目录。

- `backend/app/market.txt` 包含 70 款商品。QJ-M 编号对应 DummyJSON 商品 ID，本地 WebP 的来源见 `frontend/public/goods/SOURCES.txt`。图片仅用于本地展示，商用前需核验授权。价格、规格、中文说明及库存为演示设定，未核实市场报价。
- 千姬 3C 目录由 `seed-demo` 写入约 300 款键盘、耳机、手表、音箱和配件。已有演示库可再执行 `enrich-catalog`，刷新名称、售价、描述，并补齐 ORD3C 模拟销量。首页主推 `QJ-001`、`QJ-002`、`QJ-003`、`QJ-005`。目录搜索会匹配名称、描述和规格。3C 商品图来源见 `frontend/public/goods/CATALOG-SOURCES.txt`。
- 480 个禁用登录的模拟账号，以及 customer1、customer2 各 6 单，共 2,400 笔 ORDZM 历史订单。运单前缀 QJDEMO。金额及物流均为模拟，不请求支付或承运商接口，不扣减现有库存。
- 销量为已发货及已送达的累计件数，未扣除售后退货。模拟订单计入看板和 CSV，不能作为实际营收凭据。该命令只用于演示环境。

### Supervisor 多智能体协作

顾客消息由 Worker 消费。LangGraph 路由识别意图后，Supervisor 按依赖分轮派发任务，多个独立节点通过 `Send` 并行执行。每个并发分支有独立的 Flask 应用上下文和数据库会话。Verifier 校验结果后合并证据并决定是否再调度，Reply 按业务优先级组织答复。普通咨询保留每轮最多三类业务的限制。图片识别可以追加委派商品专家。历史购买与售后组合请求使用带步数、调用数和时间预算的规划流程。

- 在顾客聊天中发送「查一下 ORD001 物流，推荐 500 元内的耳机，再看看会员优惠」可观察多分支执行。「查 ORD001 物流，再推荐同类商品」会先查本人订单，商品品类唯一时再传递给商品专家。存在多种品类时需要补充信息。
- 订单、商品和政策专家可用已配置的聊天模型对允许的查询或候选排序。模型接收脱敏问题和限定的工具名称、商品摘要或政策标题，只能返回序号。模型异常或序号越界时保留业务排序。规则专家负责确认、授权与交接等流程。高风险操作仍在最终事务中校验本人订单、确认内容和记录版本。
- 商品、订单和工单查询暂不可用时，在调度时间允许的情况下最多追加一次重试。拒绝访问、无结果和写操作不自动重试。已通过核验的其他分支保留。
- 管理端「客服质量」中选择回合，点击拓扑中的专家查看其调用和耗时。在「经营数据看板」查看统计期间内的模型用量。轨迹按执行尝试保存，不回填历史用量，不记录模型输入输出正文。旧记录仍可查看原始阶段。
- `CHAT_MODEL` 和 `VISION_MODEL` 各有 `_INPUT_CNY_PER_M`、`_CACHED_CNY_PER_M`、`_OUTPUT_CNY_PER_M` 三项费率，单位为元/百万 Token。未配置输入输出费率时，仅对 api.xiaomimimo.com 的 mimo-v2.6-flash 使用[小米公开参考价](https://mimo.mi.com/platform/docs/zh-CN/price)，普通输入 1、命中缓存 0.02、输出 2。未返回缓存量时按普通输入估算，费率或用量缺失时不估价。套餐、折扣和实际扣费以服务商账单为准。调整费率后重启 Worker，仅影响新记录。
- 升级无需新增数据库表。重启 API 和 Worker，原有 `MODEL_OFFLINE=1` 仍可关闭远程模型。可在 backend 下执行 `python -m pytest tests/test_supervisor.py` 检查并行、委派、权限与计量。

# 千姬商城客服

Vue 3、Flask、PostgreSQL 和 LangGraph 电商智能客服系统。顾客从服务台进入在线客服、查看订单与工单，并浏览商品库；客服在工作台认领、回复和结案；管理员维护商品、订单、物流和知识库版本。首版账号由种子和运营流程提供。

## Windows 本地启动

需要 Python 3.11+、Node.js 22.12+ 和 PostgreSQL。在项目根目录打开 PowerShell。使用 Docker 时先启动 Docker Desktop，再执行 `docker compose up -d --wait db`。使用已有 PostgreSQL 时，在 `.env` 填写对应的 `DATABASE_URL`，数据库账号需能运行迁移和创建 `support_graph` 模式。

### 1. 初始化数据库和依赖

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    $secret = python -c 'import secrets; print(secrets.token_hex(32))'
    (Get-Content '.env.example' -Raw).Replace('SECRET_KEY=', "SECRET_KEY=$secret") |
        Set-Content '.env' -Encoding utf8
}
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e './backend[dev]'
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m flask --app app:create_app seed-demo
..\.venv\Scripts\python.exe -m alembic check
Pop-Location
Push-Location frontend
npm.cmd ci
Pop-Location
```

新库应到达迁移 `0007`。种子命令可以重复运行。空库初始化后有五个账号、六个演示 SKU、三百个生成 SKU、四笔订单、三条运单和五条知识条目，聊天与工单由顾客操作产生。生成 SKU 覆盖五个品类并带颜色、连接、轴体、表带等属性，便于目录分页和属性筛选演示。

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

浏览器打开 [本地顾客服务台](http://127.0.0.1:5173/)；未登录也可以浏览商品库，登录入口在 [登录页](http://127.0.0.1:5173/login)，演示账号列在登录页和下方表格中。`/api/v1/health` 可确认 API 和数据库连通。worker 首次启动时会建立 LangGraph 检查点，并输出 `Text support worker ready`。发送消息后一直停在「正在查询」时，先检查 worker 进程及其 `DATABASE_URL` 是否与 Flask 一致。

### 3. 登录账号

默认密码为 `DemoShop!2026`。也可在第一次执行 `seed-demo` 前通过 `.env` 的 `DEMO_PASSWORD` 设置。演示不同账号时使用不同浏览器或独立浏览器配置文件。

| 角色 | 账号 | 登录后 |
| --- | --- | --- |
| 顾客 | `customer1`、`customer2` | 顾客服务台、商品库、在线客服、我的订单、帮助中心。`customer1` 的 `ORD001` 有物流轨迹，`ORD002` 暂无轨迹。 |
| 客服 | `staff1`、`staff2` | 客服工作台，可认领待受理工单、回复和结案。 |
| 管理员 | `admin` | 商品管理、订单与物流、FAQ 与政策。 |

## 演示流程

| 步骤 | 操作 | 预期结果 |
| --- | --- | --- |
| 运营维护 | 用 `admin` 新建一个可售商品，调整价格、库存和 SKU 属性。在订单与物流中打开 `ORD001`，更新最新物流节点。在 FAQ 与政策中创建一条配送说明，先保存草稿，再发布新版。 | 顾客目录显示更新后的价格，`customer1` 查询 `ORD001` 可见最新节点。帮助中心只检索当前生效的版本，管理员可查看此前版本。 |
| 多轮客服 | 用 `customer1` 提问「推荐一款五百元以内的手表，顺便查物流，最近有什么优惠？」再回复「ORD001」和「这单能退吗？」 | 首轮返回商品、优惠与订单号追问，接着查询物流并引用适用的退货政策。刷新页面可继续原对话。 |
| 售后与重复提交 | 用 `customer2` 发送「我要申请退货」，补充「单号是 ORD003」，再发「可以帮我给 ORD003 申请退货吗？」 | 已签收订单进入人工审核，同一会话、同类别和同一订单复用未结案的工单编号。另开会话点「转人工」可提交人工咨询。 |
| 人工闭环 | `staff1` 和 `staff2` 同时打开同一工单并点「认领工单」。受理人发送回复，`customer2` 在工单卡片补充信息。客服刷新队列后填写处理结果并结案。 | 一人认领成功，另一人看到冲突提示。顾客原对话显示认领、人工回复和结案结果。 |
| 权限 | 用 `customer1` 查询归属 `customer2` 的 `ORD003`。用普通客服访问商品后台。 | 顾客看不到他人订单详情，客服无法访问管理员后台。 |

在已经运行多日的数据库里演示退货时，如果 `ORD003` 的签收时间已超出政策窗口，可以用管理员为 `customer2` 新建订单，在物流表单将状态设为「已送达」并填写当日签收时间，然后使用新订单号演示。

本地路由是默认模式。需要启用模型辅助识别和回复导语时，在 `.env` 配置 `CHAT_MODEL` 与 `CHAT_MODEL_API_KEY`，如使用兼容接口再设置 `CHAT_MODEL_BASE_URL`，随后重启 worker。外部模型接收当前顾客文本和候选商品品类，文本中的订单号会先被替换。商品价格、库存、物流和政策正文由业务数据生成。模型缺失、超时或返回错误时使用本地路由和模板回复。

MiMo 可通过 `CHAT_MODEL_THINKING=disabled` 关闭思考模式，设置为 `enabled` 可开启。留空时使用模型默认配置。修改后重启 worker。 [MiMo 思考模式文档](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/other/deep-thinking)

## 空库回归

创建独立的 PostgreSQL 空库，例如使用 `docker compose exec -T db createdb -U support_demo support_check`。在 `backend/` 执行下列命令。故障注入用例会直接控制回合的认领和执行，在开启检查库的常驻 worker 前运行。

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://support_demo:support_demo@127.0.0.1:55432/support_check'
$env:TEST_POSTGRES_URL = $env:DATABASE_URL
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m alembic current
..\.venv\Scripts\python.exe -m alembic check
..\.venv\Scripts\python.exe -m flask --app app:create_app seed-demo
..\.venv\Scripts\python.exe -m flask --app app:create_app seed-demo
New-Item -ItemType Directory -Path '..\.runtime' -Force | Out-Null
$testTemp = Join-Path (Resolve-Path '..\.runtime').Path ('pytest-' + [Guid]::NewGuid().ToString('N'))
..\.venv\Scripts\python.exe -m pytest -q --basetemp $testTemp
```

使用同一个 `DATABASE_URL`，在两个终端分别启动检查库的 Flask 和 worker。Flask 启动命令使用 `--port 5002`。worker 使用 `run-worker --local-routing`，保证文本回归使用本地路由。然后在 `frontend/` 启动检查用的 Vite。

```powershell
$env:API_PROXY_TARGET = 'http://127.0.0.1:5002'
npm.cmd run dev -- --port 5174
```

另开 `frontend/` 终端构建并运行浏览器测试。已有 Edge 时设置 `$env:TEST_BROWSER_CHANNEL = 'msedge'`，默认 Chromium 可用 `npx.cmd playwright install chromium` 安装。

```powershell
$env:TEST_BASE_URL = 'http://127.0.0.1:5174'
npm.cmd run build
npm.cmd run test:e2e -- --workers=1
```

浏览器用例覆盖三种账号、运营维护、顾客对话和完整工单流程，并模拟服务已接收请求但浏览器丢失响应。PostgreSQL 专项用例覆盖重复提交、跨账号访问、过期租约回收、迟到写入、建单后写回复失败回滚，以及重试耗尽后重新发送。运行普通 `pytest -q` 时使用 SQLite 完成轻量测试，设置 `TEST_POSTGRES_URL` 会同时执行 PostgreSQL 专项测试。

回合提交到完成的耗时取 `chat_turns.finished_at - chat_turns.created_at`。worker 日志记录单次尝试运行时间。启用模型辅助路由后，日志也会记录分类调用耗时和失败回退。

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

安装完成后重启 Flask 和 `run-worker`。本地模型默认放在 `.runtime/vision-clip`，也可以通过 `.env` 的 `VISION_MODEL_DIR` 指定。使用 MiMo 时，将 `VISION_MODEL` 设为 `mimo-v2.6-flash`，即可复用 `CHAT_MODEL_BASE_URL`、`CHAT_MODEL_API_KEY` 和 `CHAT_MODEL_THINKING`。例如 `CHAT_MODEL_THINKING=disabled` 会同时关闭文本路由和图片识别的思考模式。模型接收经缩放并移除元数据的图片。视觉接口调用失败时自动回退到本地模型。 [MiMo 图像理解文档](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/multimodal-understanding/image-understanding)

如已有进程占用 `5000`，可将本项目 Flask 启动命令改为 `--port 5001`，并在运行 Vite 前设置 `$env:API_PROXY_TARGET = 'http://127.0.0.1:5001'`。浏览器仍访问 `5173`。

图片浏览器用例使用一张公开的机械键盘照片。将 `TEST_VISION_IMAGE` 设置为该照片的本地绝对路径后，可以在 `frontend/` 执行 `npm.cmd run test:e2e -- tests/image-chat.spec.ts`。 [验收用键盘照片](https://commons.wikimedia.org/wiki/File:Keychron_K4_mechanical_keyboard.jpg)

### 图片识别验收

本机 CLIP 通过实际上传接口、LangGraph 和 PostgreSQL 验收。4 张公开商品照片的 Top-3 同品类参考 SKU 命中为 3/4。键盘、耳机和手表正面照直接返回对应候选。充电器照片触发品类确认，回复「配件」后返回 `QJ-004`。手表侧背面照和非商品照片均给出澄清提示。这里的参考 SKU 来自店内同类商品，照片与样例规模适用于功能验证。 [键盘](https://commons.wikimedia.org/wiki/File:Keychron_K4_mechanical_keyboard.jpg) · [耳机](https://commons.wikimedia.org/wiki/File:Sony_Headphones_(40476165073).jpg) · [手表正面](https://commons.wikimedia.org/wiki/File:Apple_Watch_Series_4_Extract.png) · [充电器](https://commons.wikimedia.org/wiki/File:Wireless_Charger_white_front.jpg) · [手表侧背面](https://commons.wikimedia.org/wiki/File:Apple_Watch_Series_4_40mm_space_gray_Aluminum.jpg)

## 标注评测

在 `backend/` 执行 `..\.venv\Scripts\python.exe -m flask --app app:create_app evaluate-support <标注文件.json>`。标注文件是回合记录数组。`correct` 标记业务结果是否正确，`expected_escalation` 和 `escalated` 分别记录预期与实际转人工，`resolved` 由顾客确认或人工标注，`latency_ms` 为提交至完成的毫秒数。图片样本可以提供 `expected_sku` 与按返回顺序排列的 `skus`。无标注解决结果的回合单独统计，分母为零时输出 `null`。

公开照片能验证品类识别、同类商品推荐和模糊图处理。正式的 SKU 评测需要商家的 SKU 对应商品图，以及有真实 SKU 标签的顾客拍摄图，用来覆盖同品类不同型号、光线和视角变化、遮挡与无匹配场景。

MiMo JSON 模式复测增加了一张公开音箱照片。五张商品样片各自的同品类参考 SKU 均进入 Top 3。七张样片中六张符合预先标注的预期，手表侧背面样片在预期澄清时返回了同类候选。 [JBL GO4 音箱照片，TaurusEmerald，CC BY-SA 4.0](https://commons.wikimedia.org/wiki/File:JBL_GO4_Speaker.jpg)

阶段设计见[开工方案](docs/superpowers/plans/2026-12-10-ecommerce-support-v1.md)。

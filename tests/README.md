# qtcloud-org 端到端测试方案

按已定的两份规格——Studio 界面规格（页面骨架、五个页面、四种页面模板、交互与响应式）与 Provider 接口规格（数据实体、图约束、并发控制、访问分级、审计留痕）——建立三层验收体系。

测试对象是同一套数据在两个边界上的行为：Provider 只出数据实体，Studio 只做呈现与交互，二者通过 HTTP / JSON 契约连接。测试不以截图或页面文案的细节为断言，而以契约字段、状态变化与业务闭环结果为断言。

## 目录

计划中的测试组成（与同族应用的 tests/ 惯例一致，使用 pytest，Python ≥ 3.12）：

- `test_provider.py` — Provider API 契约测试：基于内存参考 Provider 起本地 HTTP 服务，逐项断言接口、字段、权限、图约束、并发与审计。
- `test_studio.py` — Studio 页面集成测试：Flutter 桌面/Web 自动化，以语义树、稳定 Key 与控件状态断言为主（Xvfb + 截图 + OCR/模板匹配仅作降级参考；缺少工具时自动跳过），覆盖五个页面、交互与响应式。
- `test_e2e_flow.py` — 端到端业务闭环测试：经同一 HTTP 契约跑通六条业务闭环，验证数据、留痕与权限边界一致。
- `fixtures/` — 组织 / 部门 / 岗位 / 成员 / 分组 / 汇报关系 / 变更记录模拟数据。
- `utils/` — `provider.py`：内存参考 Provider（按 Provider 规格实现的测试替身，起本地 HTTP 服务）与规格化客户端；后续真实 Provider 落地时替换同一客户端入口。

## 环境与夹具

| 组件 | 说明 |
|------|------|
| Provider | 内存参考 Provider（`tests/utils/provider.py`，`memory` 存储），每例重置夹具 |
| 认证 mock | 签发三类身份：匿名、普通登录用户（非 admin）、管理员（`role=admin`）；提供固定有效 token |
| 成员状态上游 mock | 模拟人事云写入成员 `departed` 变更 |
| Studio | 连接本地 Provider，覆盖桌面（≥1024px）、中屏（768–1023px）、窄屏（<768px）三档视口 |
| 夹具数据 | 一个联盟 → 公司 + 实训基地 → 多班级；每班级含部门树（代表大会居顶）、岗位、成员（含兼任与重名成员）、分组、汇报关系链、飞书与本地变更记录样本 |

所有接口断言包含脱敏检查：响应中不出现邮箱、手机号、客户名与链接。

## 第一层：Provider API 契约测试

### 基础与访问分级

| 用例 | 断言 |
|------|------|
| 健康检查与版本 | `GET /healthz` 返回 200 与 `status=ok`；`GET /version` 返回服务名与版本 |
| 公开读 | 匿名可读 `/organizations`、`/organizations/{id}`、`/departments`、`/positions`；响应不含任何人员信息 |
| 内部读 | 匿名读 `/members`、`/groups`、`/report-relations`、`/change-records`、`/monitor/status` 回 401；普通登录用户（非 admin）读 200 |
| 管理员写 | 普通登录用户 POST / PUT / DELETE 回 403；管理员成功 |
| 凭据无效 | 无效 token 读内部接口回 401 |

### 组织、部门、岗位

| 用例 | 断言 |
|------|------|
| 组织列表与归档 | `GET /organizations` 只返回 active 组织，按 `order` 排序，`parentId` 成树；归档组织不出现 |
| 组织新建与模板复制 | `POST /organizations` 带 `templateId` 时复制模板的部门与分组；同父重名回 409 |
| 组织归档护栏 | 有未归档下级时 `DELETE /organizations/{id}` 回 409；无下级时回 204 且转入归档 |
| 组织上级成环 | 调整上级形成环回 400 `parent cycle detected` |
| 部门新建与归属校验 | 跨组织 `parentId` 回 400 `parent department mismatch`；同组织重名回 409 |
| 部门删除护栏 | 有子部门回 409 `department has children`；有岗位回 409 `department has positions`；有 active 汇报关系回 409 `department has report relations` |
| 岗位编制约束 | `headcount` 小于 `filled` 回 400 `headcount below filled`；`filled` 只读 |
| 岗位删除护栏 | 有 active 任职回 409 `position has members`；有 active 汇报关系回 409 `position has report relations` |

### 成员台账与分页

| 用例 | 断言 |
|------|------|
| 成员只读 | `/members` 无写方法；`GET /members/{id}` 附最近 20 条变更摘要 |
| 分页封套 | 响应为 `{"items": [...], "nextCursor": ...}`；遍历分页合并结果等于全量且无重复 |
| 游标不透明 | `cursor` 不使用客户端可解析的偏移量；篡改游标回 400 `invalid cursor` |
| 快照翻页稳定性 | 读完第一页后分别插入、修改（含改名触发排序键变化）、删除成员，再用旧 `nextCursor` 继续遍历：本次遍历结果与初始快照一致，不重复、不遗漏；重新从头遍历可见新变化 |
| 游标过期 | 设置短快照有效期，过期后使用旧游标回 400 `cursor expired`，需重新开始遍历 |
| 过滤与搜索 | `organizationId`、`departmentId`、`status` 过滤生效；`q` 只匹配姓名、不区分大小写 |
| 稳定排序 | `sort=name` 时同姓名按 `id` 升序；`sort=updatedAt` 时同时间按 `id` 升序；翻页不重不漏 |
| 修改成员无入口 | 对 `/members/{id}` 的 PUT / DELETE 回 405 |

### 分组

| 用例 | 断言 |
|------|------|
| memberIds 正式路径 | 用 `memberIds` 创建分组成功，响应回显 id 列表 |
| memberNames 原子解析 | 所有名字均匹配才生效；一个名字不存在回 400 `member not found: <name>` 且分组未创建 |
| 重名拒绝 | 姓名对应多个成员回 400 `ambiguous member name: <name>`，不自动绑定 |
| 参数互斥 | 同时传 `memberIds` 与 `memberNames` 回 400 `memberIds and memberNames are mutually exclusive` |
| 同组织重名 | 分组名同组织内唯一，重复回 409 |

### 汇报关系图

| 用例 | 断言 |
|------|------|
| 节点归属 | `member`、`position`、`department` 任一目标跨组织回 400 `reporting node mismatch` |
| 自环 | 边两端为同一节点回 400 `self reporting relation` |
| 环路（整图） | A→B、B→C 后写入 C→A 回 400 `reporting cycle detected`；局部链路检查无法发现的跨链环路同样被拒 |
| PUT 排除自身 | 更新既有关系（改目标）时不把自身判为环路；仍拒绝真正成环 |
| 重复 active | 同一 `(memberId, positionId)` 第二条 active 关系回 409 `active report relation already exists` |
| 多岗位独立节点 | 同一成员兼任两个岗位，各建一条关系成功；两条链互不合并；仅其一成环时只拒该条 |
| 解除关系留痕 | `DELETE /report-relations/{id}` 回 204 且生成变更记录 |

### 变更记录与写入留痕

| 用例 | 断言 |
|------|------|
| 来源筛选 | `source=feishu` 与 `source=local` 各自只返回对应来源；缺省返回两者；`feishu` 包含外部同步（飞书名册、群消息、本人私信、人事云成员事件），`local` 仅工作台编辑 |
| 排序与分页稳定 | `timestamp` 倒序，同时间按 `id` 倒序；连续翻页不重复、不遗漏 |
| 快照翻页稳定性 | 翻页期间插入/修改/删除记录不影响本次快照遍历；新遍历可见变化；过期游标回 400 |
| 写操作自动留痕 | 组织、部门、岗位、分组、汇报关系的每次 POST / PUT / DELETE 生成一条 `source=local` 记录，响应含 `changeRecordId` |
| 客户端不可直写 | 直接 `POST /change-records` 回 405 |
| 脱敏 | 变更记录与成员响应中不出现邮箱、手机号、客户名、链接 |

### 并发控制（ETag）

| 用例 | 断言 |
|------|------|
| 单资源 GET 带 ETag | 单资源 GET 响应头有资源级 `ETag`；列表响应无 ETag（不存在表级 ETag） |
| PUT If-Match 成功 | 带当前 ETag 提交成功，返回新 ETag 且与旧值不同 |
| PUT If-Match 过期 | 旧 ETag 提交回 412，资源内容未被修改 |
| PUT 缺少 If-Match | 不带 `If-Match` 的 PUT 回 428 `precondition required`，资源内容未被修改 |
| DELETE ETag 校验 | 带过期 `If-Match` 回 412；不带 `If-Match` 回 428；带当前 ETag 回 204 |
| POST 无 ETag 校验 | POST 不接受 `If-Match`，返回 201 与新资源 ETag |

### 成员事件与离职联动事务

| 用例 | 断言 |
|------|------|
| 事件入口权限 | `POST /member-events` 匿名回 401、普通登录用户回 403、管理员或人事云服务凭据回 200 |
| 参数校验 | 缺 `eventId` 回 400 `eventId is required`；成员不存在回 404 `member not found`；`status` 非 `departed` 回 400 `unsupported member status` |
| 原子停用与留痕 | 推送 `departed` 事件：成员状态更新、相关 active 汇报关系置 `active=false`、追加一条 `source=feishu` 变更记录，三者同时可见；响应含 `deactivatedRelations` 与 `changeRecordId` |
| 事务失败回滚 | 注入留痕写入失败：成员状态、关系停用与事件去重记录一并回滚，不出现「关系停了但没有记录」 |
| ETag 同步变化 | 联动后相关成员与关系资源的 ETag 更新 |
| 事件幂等 | 同一 `eventId` 重复推送回 200 且 `applied=false`，不重复停用、不重复写记录；重启服务后重复同一 `eventId` 仍幂等（去重随存储持久化） |

## 第二层：Studio 页面集成测试

| 用例 | 断言 |
|------|------|
| 页面骨架 | 五个导航项常驻；切换导航只替换主区域；主区域顺序为类别标签 → 标题 → 说明 → 主要操作 → 业务内容 |
| 总览纯入口 | 只有四行文字入口，不含数据卡片与目录卡片；点击进入对应页 |
| 组织间汇报 | 金字塔图呈现联盟 → 公司/基地 → 班级；节点带类型标签；已归档组织不出现；点击节点跳到成员台账 |
| 组织内汇报 | 切换当前组织后重绘；代表大会节点品牌色描边；连接线带方向；点击部门方进入对应成员台账 |
| 成员台账 | 左侧部门导航 + 右侧表格；未选部门显示提示；点行打开 360px 详情抽屉；新增分组对话框校验必填 |
| 职位监测 | 双页签互斥显示；四列审计日志按时间倒序；空列表显示空态不显示 `0` |
| 全局状态与操作提示 | 顶栏状态圆点 + 文字常驻；操作提示出现在主区域右上、替换式、不排队堆叠 |
| 并发冲突 412 | 编辑提交遇 412：提示「数据已被其他人修改」，展示原始版本 / 当前修改 / 服务端最新三份差异；确认后按最新数据重新构造请求并带新 ETag 成功 |
| 自动化定位方式 | 导航项、主要操作、结构图节点、表格行、页签、抽屉、错误提示均能通过语义树与稳定 Key 定位；不依赖 OCR 或模板匹配作为主断言 |
| 快照翻页 | 限制页大小遍历成员与变更记录，中途并发写入不影响本次遍历快照 |
| 权限反馈 | 未登录读内部数据跳登录；普通用户写操作提示需要管理员权限 |
| 响应式 | 桌面（≥1024px）侧栏 224px + 360px 抽屉；中屏侧栏折叠 64px + 抽屉覆盖；窄屏导航抽屉 + 单列表格 + 全屏详情；全程无横向滚动条 |

## 第三层：Studio + Provider 端到端闭环

每条场景从 Studio 界面发起或从上游事件触发，最终同时检查 Provider 数据与 Studio 呈现。

### 场景 1：组织调整完整闭环

1. 管理员在 Studio 新建班级（带模板），Provider 复制模板部门与分组；
2. 新建部门、新建岗位、调整编制；
3. 设置负责人并建立汇报关系；
4. 成员台账对应部门出现该成员与任职；
5. 职位监测 `本地编辑留痕` 出现上述每一步的完整记录；
6. 相关资源 ETag 依次变化。

### 场景 2：离职联动

1. 人事云 mock 调用 `POST /member-events` 推送 `departed` 事件（带 `eventId`），重复推送同一 `eventId` 只生效一次；
2. 职位监测 `飞书职位变动` 页签（`source=feishu`）出现关系停用记录（脱敏）；
3. 成员台账成员状态变为离职；
4. 组织内汇报图不再显示该成员的 active 关系。

### 场景 3：并发编辑冲突

1. 会话 A 读取岗位并开始编辑；
2. 会话 B 修改并提交成功；
3. 会话 A 用旧 ETag 提交遇 412；
4. Studio 展示三版本差异，用户确认后基于最新数据重新提交成功；
5. 职位监测两条修改均留痕。

### 场景 4：汇报关系非法写入

1. 在两节点间已有汇报链时尝试写入反向关系，Studio 显示环路错误；
2. 尝试删除仍被汇报关系引用的岗位，Studio 显示删除护栏提示；
3. 两次失败均未产生变更记录，数据保持一致。

### 场景 5：分组重名与权限边界

1. 用重名成员姓名导入分组，Studio 显示歧义错误，分组未创建；
2. 用 `memberIds` 创建同一分组成功，成员台账显示分组；
3. 匿名访问内部页面/接口被拒，普通登录用户可读不可写，管理员写成功。

### 场景 6：公开与内部数据边界

1. 匿名读取组织、部门、岗位结构成功；
2. 匿名读取成员、分组、汇报关系、变更记录、监测状态被拒；
3. 公开响应与内部响应均通过脱敏断言。

## 验收判定

- 逐项核对规格与断言一致：ETag 资源级且 PUT / DELETE 必带 `If-Match`（缺 428 / 过期 412）、分页快照语义、成员事件带 `eventId` 幂等、审计来源 `feishu`（含人事云事件）与 `local` 两分；
- 三层用例全部通过，无跳过（环境缺 GUI 工具时的显式跳过除外）；
- 每条 Provider 规格规则至少对应一条契约断言，错误码与错误信息逐字断言；
- 每条端到端场景结束时同时核对 Provider 数据、变更记录与 Studio 呈现三处一致；
- 用例之间互不共享状态：每例重建内存存储并重载夹具；
- 连续跑两次结果一致（分页与排序用例防抖动）。

## 运行

```bash
uv run pytest -q
```

按层运行：

```bash
uv run pytest tests/test_provider.py -v
uv run pytest tests/test_studio.py -v
uv run pytest tests/test_e2e_flow.py -v
```

## 实施顺序

1. 先落 Provider 契约测试与夹具，覆盖图约束、ETag、离职联动与三档权限；
2. 再落 Studio 页面集成测试，先验 Design Tokens 与页面骨架；
3. 最后落六条端到端闭环场景，作为整体验收门槛。

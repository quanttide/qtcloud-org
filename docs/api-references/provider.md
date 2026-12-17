# Provider API 参考

qtcloud-org provider 的 HTTP 接口清单，供组织云 Studio 消费：组织间汇报、组织内汇报、成员台账、职位监测四类页面共用同一组数据。服务端只出数据实体，不做前端视图适配——结构图布局、表格列宽、抽屉组装属应用侧职责。

## 基址与约定

| 项 | 值 |
|----|----|
| 生产基址 | `https://api.quanttide.com/qtcloud-org` |
| 本地联调 | `http://localhost:8080` |
| 请求与响应 | JSON，`Content-Type: application/json` |
| 成功状态 | 读 200，创建 201，删除 204 |
| 失败响应 | `{"error": "..."}` + HTTP 状态码 |
| 公开读 | 无 token，仅结构数据：`/healthz`、`/version`、`/organizations`、`/departments`、`/positions` |
| 内部读 | 需登录（任一有效用户 token，不要求 `role=admin`）：`/members`、`/members/{id}`、`/groups`、`/report-relations`、`/change-records`、`/monitor/status` |
| 写接口 | 需管理员，`Authorization: Bearer <token>`，经 qtcloud-auth 核对且 `role=admin`；`POST /member-events` 另接受人事云服务凭据 |
| ETag | 资源级（该资源规范 JSON 的 SHA-256）；单资源 GET 带 ETag，列表响应不带；PUT / DELETE 必须带 `If-Match`，缺失回 428，不匹配回 412；详情见下方「ETag 与并发控制」 |
| 存储 | 由 `QTCLOUD_ORG_STORE` 选择：`memory`（默认，测试用）或 `oss`（生产，每表一个对象） |
| 脱敏 | 所有接口不返回邮箱、手机号、客户名与链接；公开读不含任何人员信息；内部读仍只保留姓名、职务与工作内容 |

公开读只出组织结构，任何互联网用户可读；成员、分组、汇报关系与变更记录属内部数据，须登录后读取（任一有效用户身份即可，不要求管理员），且同样脱敏。所有 GET 子资源均归入对应档案：`/organizations/{id}` 属公开读。

错误码含义：

| 状态码 | 含义 |
|--------|------|
| 400 | 参数非法、路径非法或引用不存在 |
| 401 | 未登录或凭据无效 |
| 403 | 非管理员 |
| 404 | 资源不存在 |
| 409 | 名称冲突、重复关系或删除护栏拦截 |
| 412 | `If-Match` 与当前资源 ETag 不一致 |
| 428 | PUT / DELETE 缺失 `If-Match` |
| 502 | 上游不可用（如认证服务、飞书同步） |

## 分页与快照语义

列表类接口（`/members`、`/change-records`）采用统一分页封套 `{"items": [...], "nextCursor": "..."}`，`nextCursor` 为 `null` 表示没有下一页。

- **游标**：不透明字符串，服务端编码数据结构，客户端不解析、不构造；篡改游标回 400 `invalid cursor`。
- **快照分页**：游标绑定开始遍历时的数据版本（快照）。一次完整遍历里，新增、更新、删除均不改变已处理出来的一致性视图，不重复、不遗漏；快照有效期 15 分钟，过期回 400 `cursor expired`，客户端需从头开始新一次遍历（新遍历能看到期间发生的变化）。
- **排序稳定**：成员名单按 `name` 或 `updatedAt` 排序时以 `id` 作为第二排序键；变更记录按 `timestamp` 倒序时以 `id` 倒序作为第二排序键。

## 端点

| 方法 | 路径 | 访问 | 说明 |
|------|------|------|------|
| GET | `/healthz` | 公开 | 健康检查 |
| GET | `/version` | 公开 | 服务名与版本 |
| GET | `/monitor/status` | 内部 | 飞书监测全局状态（顶栏状态） |
| GET | `/organizations` | 公开 | 组织列表（组织间汇报数据源） |
| GET | `/organizations/{id}` | 公开 | 单个组织 |
| POST | `/organizations` | 管理员 | 新建组织（可复制模板） |
| PUT | `/organizations/{id}` | 管理员 | 改名、调整上级、调整类型、归档 |
| DELETE | `/organizations/{id}` | 管理员 | 归档组织（有下级时 409） |
| GET | `/departments` | 公开 | 部门列表（组织内汇报数据源） |
| POST | `/departments` | 管理员 | 新建部门 |
| PUT | `/departments/{id}` | 管理员 | 改名、调整上级、设负责人 |
| DELETE | `/departments/{id}` | 管理员 | 删除部门（有子部门、岗位或汇报关系时 409） |
| GET | `/positions` | 公开 | 岗位列表 |
| POST | `/positions` | 管理员 | 新建岗位 |
| PUT | `/positions/{id}` | 管理员 | 修改岗位 |
| DELETE | `/positions/{id}` | 管理员 | 删除岗位（仍挂在成员名下或存在汇报关系时 409） |
| GET | `/members` | 内部 | 成员列表（分页） |
| GET | `/members/{id}` | 内部 | 成员详情 |
| GET | `/groups` | 内部 | 分组列表 |
| POST | `/groups` | 管理员 | 新建分组 |
| PUT | `/groups/{id}` | 管理员 | 修改分组 |
| DELETE | `/groups/{id}` | 管理员 | 删除分组 |
| GET | `/report-relations` | 内部 | 汇报关系列表 |
| POST | `/report-relations` | 管理员 | 新建汇报关系 |
| PUT | `/report-relations/{id}` | 管理员 | 修改汇报关系 |
| DELETE | `/report-relations/{id}` | 管理员 | 解除汇报关系 |
| GET | `/change-records` | 内部 | 变更记录（职位监测数据源，分页，支持来源筛选） |
| GET | `/change-records/{id}` | 内部 | 单条变更记录 |
| POST | `/member-events` | 服务 | 消费人事云成员状态事件（离职联动，幂等） |

## 辅助接口

### GET /healthz

```json
{"status": "ok"}
```

### GET /version

```json
{"service": "qtcloud-org-provider", "version": "v0.1.0-alpha.1"}
```

### GET /monitor/status

返回顶栏全局状态：持续运行状态，不是某次操作的结果。

```json
{
  "state": "syncing",
  "label": "飞书实时监测中",
  "lastSyncedAt": "2026-12-17T04:08:00Z",
  "pending": 0
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `state` | string | `syncing` / `idle` / `paused` / `error` |
| `label` | string | 顶栏展示文案 |
| `lastSyncedAt` | string | 最近一次同步完成时间，ISO 8601 UTC |
| `pending` | integer | 待处理变动条数 |

## 组织（组织间汇报）

### GET /organizations

返回全部未归档组织，按 `parentId` 成树，同层按 `order` 升序。`status=archived` 的组织默认不返回（对齐「已撤销组织不在图中」）。

```bash
curl https://api.quanttide.com/qtcloud-org/organizations
```

```json
[
  {
    "id": "org_alliance",
    "name": "联盟",
    "type": "alliance",
    "parentId": null,
    "status": "active",
    "order": 0
  },
  {
    "id": "org_company",
    "name": "公司",
    "type": "company",
    "parentId": "org_alliance",
    "tag": "子公司",
    "status": "active",
    "order": 0
  },
  {
    "id": "org_base",
    "name": "实训基地",
    "type": "base",
    "parentId": "org_alliance",
    "tag": "母公司",
    "status": "active",
    "order": 1
  },
  {
    "id": "org_class_1",
    "name": "班级一",
    "type": "class",
    "parentId": "org_base",
    "status": "active",
    "order": 0
  }
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 组织标识 |
| `name` | string | 组织名称 |
| `type` | string | `alliance` / `company` / `base` / `class` |
| `parentId` | string \| null | 上级组织；联盟为 `null` |
| `tag` | string \| 缺省 | 类型标签，`子公司` / `母公司`，仅公司、基地带 |
| `status` | string | `active` / `archived` |
| `order` | integer | 同层排序 |

### GET /organizations/{id}

返回单个组织，字段同上；不存在返回 404 `organization not found`。

### POST /organizations

```json
{
  "name": "班级二",
  "type": "class",
  "parentId": "org_base",
  "templateId": "org_class_1"
}
```

| 参数 | 必填 | 说明 |
|------|------|------|
| `name` | 是 | 同一 `parentId` 下唯一，冲突回 409 |
| `type` | 是 | `alliance` / `company` / `base` / `class` |
| `parentId` | 是（联盟除外） | 上级组织须存在且未归档 |
| `templateId` | 否 | 复制该组织的内部结构（可复制性）：部门与分组按模板创建 |

### PUT /organizations/{id}

可改 `name`、`parentId`、`type`、`order`、`status`。`status` 由 `active` 改 `archived` 即归档，归档后不出现在 `/organizations`。

| 错误 | 状态码 | 说明 |
|------|--------|------|
| `organization not found` | 404 | 组织不存在 |
| `name already exists: <name>` | 409 | 同父下名称冲突 |
| `parent organization not found` | 400 | 上级不存在 |
| `parent cycle detected` | 400 | 调整上级形成环 |

### DELETE /organizations/{id}

组织不做物理删除，等价于置 `status=archived`，成功返回 204；有未归档下级组织时返回 409 `organization has children`。

## 部门（组织内汇报）

### GET /departments

```bash
curl "https://api.quanttide.com/qtcloud-org/departments?organizationId=org_base"
```

```json
[
  {
    "id": "dept_congress",
    "organizationId": "org_base",
    "name": "代表大会",
    "parentId": null,
    "leaderId": null,
    "status": "active",
    "order": 0
  },
  {
    "id": "dept_governance",
    "organizationId": "org_base",
    "name": "治理与决策机构",
    "parentId": "dept_congress",
    "leaderId": "mem_001",
    "status": "active",
    "order": 0
  }
]
```

| 查询参数 | 必填 | 说明 |
|----------|------|------|
| `organizationId` | 是 | 所属组织；未知组织回 404 |

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 部门标识 |
| `organizationId` | string | 所属组织 |
| `name` | string | 部门名称，同组织内唯一 |
| `parentId` | string \| null | 上级部门；顶层（如代表大会）为 `null` |
| `leaderId` | string \| null | 负责人成员 id |
| `status` | string | `active` / `archived` |
| `order` | integer | 同层排序 |

### POST /departments

```json
{"organizationId": "org_base", "name": "运营部门", "parentId": "dept_congress"}
```

`name` 必填且同组织内唯一（409），`parentId` 须属于同一组织（400 `parent department mismatch`）。

### PUT /departments/{id}

可改 `name`、`parentId`、`leaderId`、`order`、`status`。调整上级形成环回 400 `parent cycle detected`。

### DELETE /departments/{id}

删除护栏：有未归档子部门回 409 `department has children`；有未归档岗位回 409 `department has positions`；有 active 汇报关系指向该部门回 409 `department has report relations`。

## 岗位

### GET /positions

查询参数 `departmentId`（必填）与 `status`（可选：`active` / `frozen`）。

```json
[
  {
    "id": "pos_001",
    "departmentId": "dept_governance",
    "name": "负责人",
    "headcount": 1,
    "filled": 1,
    "status": "active"
  }
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 岗位标识 |
| `departmentId` | string | 所属部门 |
| `name` | string | 岗位名称 |
| `headcount` | integer | 编制数，≥1 |
| `filled` | integer | 已占用数，由成员任职派生，只读 |
| `status` | string | `active` / `frozen`（冻结后不再新任职） |

### POST /positions · PUT /positions/{id}

可写 `name`、`departmentId`、`headcount`、`status`。`headcount` 不得小于当前 `filled`（400 `headcount below filled`）。

### DELETE /positions/{id}

删除护栏：仍挂在成员名下（存在 active 任职）回 409 `position has members`；存在 active 汇报关系指向该岗位回 409 `position has report relations`。

## 成员

### GET /members

返回成员及其兼任岗位，只读——入职、离职、交接等流程归人事云，组织云只消费结果。分页返回，响应为列表封套 `{"items": [...], "nextCursor": "..."}`（`nextCursor` 为 `null` 表示没有下一页）。

| 查询参数 | 必填 | 说明 |
|----------|------|------|
| `organizationId` | 否 | 按所属组织过滤 |
| `departmentId` | 否 | 按主部门过滤 |
| `status` | 否 | `active` / `departed` |
| `q` | 否 | 关键词，只匹配成员姓名，不区分大小写 |
| `sort` | 否 | `name`（默认，按姓名升序，同姓名按 `id` 升序）/ `updatedAt`（最近核对优先，同时间按 `id` 升序） |
| `limit` | 否 | 每页条数，默认 50，最大 200 |
| `cursor` | 否 | 不透明游标，取上一页返回的 `nextCursor`，首页不传；快照语义见「分页与快照语义」 |

```bash
curl "https://api.quanttide.com/qtcloud-org/members?departmentId=dept_governance&q=张三&limit=50"
```

```json
{
  "items": [
    {
      "id": "mem_001",
      "name": "张三",
      "status": "active",
      "departmentId": "dept_governance",
      "organizationId": "org_base",
      "positions": [
        {"id": "pos_001", "name": "负责人", "departmentName": "治理与决策机构"}
      ],
      "groups": [
        {"id": "grp_001", "name": "分组一", "duty": "课程研发"}
      ],
      "duty": "名册职责与近期工作内容摘要",
      "source": "组织名册",
      "updatedAt": "2026-12-16T08:00:00Z"
    }
  ],
  "nextCursor": null
}
```

`items` 内字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 成员标识 |
| `name` | string | 姓名 |
| `status` | string | `active` / `departed` |
| `departmentId` | string | 主部门 |
| `organizationId` | string | 所属组织 |
| `positions` | array | 任职岗位（兼任 = 多项），每项含 `id`、`name`、`departmentName` |
| `groups` | array | 所在分组，每项含 `id`、`name`、`duty` |
| `duty` | string | 工作内容（来自名册与近期说明） |
| `source` | string | 来源：`组织名册` / `群消息` / `私信` / `自填` |
| `updatedAt` | string | 最近核对时间，ISO 8601 UTC |

### GET /members/{id}

返回单个成员，字段同上，并附 `changeRecords` 最近 20 条与该成员相关的变更记录摘要；不存在回 404 `member not found`。

## 分组

班级下的分组由同学自行填写。

### GET /groups

查询参数 `organizationId`（必填）。返回该组织全部分组。

```json
[
  {
    "id": "grp_001",
    "organizationId": "org_class_1",
    "name": "课程组",
    "duty": "课程研发",
    "memberIds": ["mem_001", "mem_002"],
    "updatedAt": "2026-12-17T02:00:00Z"
  }
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 分组标识 |
| `organizationId` | string | 所属组织 |
| `name` | string | 分组名称，同组织内唯一 |
| `duty` | string | 分组职责或内容，可空串 |
| `memberIds` | array | 成员 id 列表 |
| `updatedAt` | string | 最近更新时间 |

### POST /groups

```json
{"organizationId": "org_class_1", "name": "课程组", "duty": "课程研发", "memberNames": ["张三", "李四"]}
```

`name` 必填且同组织内唯一（409）。正式客户端一律使用 `memberIds`；`memberNames` 仅为便捷导入，与 `memberIds` 二选一。`memberNames` 采用全量原子解析：所有名字都解析成功后才创建/修改分组，任一失败则整个请求不生效（不部分成功）。

| 情况 | 状态码 | 错误信息 |
|------|--------|----------|
| 姓名无对应该组织未归档成员 | 400 | `member not found: <name>` |
| 姓名对应多个未归档成员（重名） | 400 | `ambiguous member name: <name>` |
| 同时传 `memberIds` 与 `memberNames` | 400 | `memberIds and memberNames are mutually exclusive` |

### PUT /groups/{id} · DELETE /groups/{id}

`PUT` 可改 `name`、`duty`、`memberIds` / `memberNames`；`DELETE` 成功后 204。

## 汇报关系

### GET /report-relations

查询参数 `organizationId`（必填）与 `active`（可选，默认 `true`）。一人多岗时每个岗位各自一条关系，链路可追溯。

```json
[
  {
    "id": "rel_001",
    "organizationId": "org_base",
    "memberId": "mem_001",
    "positionId": "pos_001",
    "reportsToType": "department",
    "reportsToId": "dept_congress",
    "active": true
  }
]
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `reportsToType` | string | `member` / `position` / `department` |
| `reportsToId` | string | 对应类型的对象 id |
| `active` | boolean | 关系是否生效 |

### 图节点与边定义

汇报关系是一张有向图，节点身份如下：

| 节点 | 身份 | 说明 |
|------|------|------|
| 成员节点 | `member` + `memberId` | 用于 `reportsToType=member` |
| 岗位节点 | `position` + `positionId` | 用于 `reportsToType=position` |
| 部门节点 | `department` + `departmentId` | 用于 `reportsToType=department` |

每条关系是一条边：从「任职节点」`(memberId, positionId)` 指向目标节点 `(reportsToType, reportsToId)`。同一成员兼任多个岗位时，各岗位是独立的岗位节点，不得因为 `memberId` 相同而合并节点。

### 图关系约束（汇报关系）

写入时在**同一组织内全部 active 关系构成的整图**上统一校验（不只看本次写入的局部链路）：

- 节点存在且属于同一组织，否则 400 `reporting node mismatch`；
- 禁止自环（边两端为同一节点），否则 400 `self reporting relation`；
- 禁止环路（A 向 B 汇报且 B 经任一链路向 A 汇报），写前全图检测，否则 400 `reporting cycle detected`；
- 同一 `(memberId, positionId)` 同时只允许一条 `active` 关系，重复回 409 `active report relation already exists`；
- `PUT` 更新关系时，环路检测与重复校验均排除当前关系自身；
- 多岗位：同一成员可因不同岗位各有一条汇报链，各链独立校验、独立展示，互不合并。

### 删除与离任处理

- 岗位存在 active 汇报关系时不可删（409 `position has report relations`）；部门存在 active 汇报关系时不可删（409 `department has report relations`）；护栏检查该对象是否出现在任一 active 关系的两端（岗位：源端 `positionId` 或目标端 `reportsToType=position`；部门：目标端 `reportsToType=department`）；
- 成员状态由人事云权威维护：人事云通过 `POST /member-events` 推送 `departed` 事件（带 `eventId`），Provider 消费该事件时于**同一事务**内完成三件事：更新成员状态、将该成员相关的 active 汇报关系置 `active=false`、追加一条 `source=feishu` 的变更记录；不同步停用关系或不同步留痕视为事务失败，整体回滚；
- 汇报关系本身用 `DELETE` 解除，解除同样留痕。

### POST /member-events

人事云向 Provider 推送成员状态事件，由 Provider 消费并联动停用汇报关系。访问档为服务：需管理员 `Authorization: Bearer <token>` 或人事云服务凭据。

```json
{
  "eventId": "hr.member.departed:mem_001:2026-12-17T04:00:00Z",
  "memberId": "mem_001",
  "status": "departed",
  "occurredAt": "2026-12-17T04:00:00Z"
}
```

| 参数 | 必填 | 说明 |
|------|------|------|
| `eventId` | 是 | 上游事件唯一标识，幂等键；缺失回 400 `eventId is required` |
| `memberId` | 是 | 成员 id，不存在回 404 `member not found` |
| `status` | 是 | 目前只接受 `departed`，其他值回 400 `unsupported member status` |
| `occurredAt` | 是 | 事件发生时间，ISO 8601 UTC |

成功响应 200：

```json
{
  "eventId": "hr.member.departed:mem_001:2026-12-17T04:00:00Z",
  "applied": true,
  "deactivatedRelations": 2,
  "changeRecordId": "chg_101"
}
```

- **幂等**：Provider 持久化已消费的 `eventId`（去重存储）；同一 `eventId` 重复推送返回 200 与首次结果一致、`applied=false`，不重复停用关系、不重复写留痕；
- **事务**：成员状态更新、关系停用、变更记录写入与 `eventId` 落库在同一事务提交，任一步失败整体回滚；
- **ETag**：事务提交后成员与受影响关系的 ETag 同步更新。

### POST /report-relations · PUT /report-relations/{id} · DELETE /report-relations/{id}

写入时按上述图关系约束校验，非法回 400 / 409；成功创建回 201，解除回 204，并附 `changeRecordId`。

## 变更记录（职位监测）

### GET /change-records

查询参数：

| 参数 | 说明 |
|------|------|
| `source` | `feishu`（外部同步来源：飞书名册、群消息、本人私信、人事云成员事件）/ `local`（工作台编辑），缺省返回两者 |
| `objectType` | `organization` / `department` / `position` / `member` / `group` / `reportRelation` |
| `objectId` | 指定对象 |
| `since` | ISO 8601，只返回该时间之后 |
| `limit` | 默认 50，最大 200 |
| `cursor` | 不透明游标，取上一页返回的 `nextCursor`，首页不传；快照语义见「分页与快照语义」 |

按 `timestamp` 倒序分页返回，同一时间按 `id` 倒序作为稳定排序键（连续翻页不重复、不遗漏）。`source=feishu` 为外部同步来源（含飞书名册、群消息、本人私信与人事云成员事件），`source=local` 为工作台编辑；飞书侧记录只保留职位与职务相关信息，已脱敏（不含邮箱、客户名、链接等）。

```bash
curl "https://api.quanttide.com/qtcloud-org/change-records?source=local&limit=20"
```

```json
{
  "items": [
    {
      "id": "chg_001",
      "source": "local",
      "objectType": "position",
      "objectId": "pos_001",
      "objectName": "负责人",
      "field": "headcount",
      "oldValue": "1",
      "newValue": "2",
      "summary": "负责人编制由 1 调为 2",
      "authorId": "mem_009",
      "timestamp": "2026-12-17T04:10:00Z",
      "approval": "auto",
      "commitId": null
    }
  ],
  "nextCursor": null
}
```

`items` 内字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 变更记录标识 |
| `source` | string | `feishu`（外部同步，含人事云成员事件）/ `local`（工作台编辑） |
| `objectType` | string | 被改对象类型 |
| `objectId` | string | 被改对象 id |
| `objectName` | string | 被改对象名称（列表「对象」列） |
| `field` | string | 字段名 |
| `oldValue` | string \| null | 旧值 |
| `newValue` | string \| null | 新值 |
| `summary` | string | 一句话变更说明 |
| `authorId` | string | 操作者成员 id；飞书侧为 `system` |
| `timestamp` | string | 发生时间，ISO 8601 UTC |
| `approval` | string | `pending` / `approved` / `rejected` / `auto`（工作台编辑固定 `auto`） |
| `commitId` | string \| null | 数据层提交 id，未接 git 时为 `null` |

### GET /change-records/{id}

返回单条记录，字段同上；不存在回 404 `change record not found`。

## 写入留痕

组织、部门、岗位、分组、汇报关系的所有写操作（POST / PUT / DELETE）自动追加一条 `source=local` 的变更记录，返回体附 `changeRecordId`；客户端不需要也不允许直接写入 `/change-records`。

## ETag 与并发控制

| 项 | 规则 |
|----|------|
| 范围 | 资源级：单个资源（组织、部门、岗位、成员、分组、汇报关系）的规范 JSON 的 SHA-256；不使用表级 ETag；列表响应不带 ETag |
| 读 | 单资源 GET（`/organizations/{id}`、`/members/{id}` 等）返回 `ETag` 响应头；PUT 成功后返回新资源的 `ETag` |
| PUT | 必须带 `If-Match`：缺失回 428 `precondition required`；与当前资源 ETag 一致才执行，否则 412；不提供免校验覆盖 |
| DELETE | 必须带 `If-Match`：缺失回 428 `precondition required`；不一致回 412；资源不存在回 404 |
| POST | 不校验 ETag（创建新资源无并发基线），返回 201 与新资源 `ETag` |
| 导入 / 迁移 | 走同样的规则：逐条 POST 或先 GET 拿当前 ETag 再 PUT，不存在绕过并发保护的特殊通道 |
| 联动写入 | 离职事件处理、删除归档、自动留痕等在多表同时写入时，于同一事务内提交（关系表、成员表、变更记录表、事件去重表原子一致）；事务提交后相关资源 ETag 随之变化，不存在只改关系未写审计的中间状态 |

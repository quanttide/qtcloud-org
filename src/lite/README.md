# 量潮组织云 Lite

量潮组织云 Lite：组织管理档案的公开展示端——组织架构、部门设置、职级体系、治理架构与人物名单，一站看全。

Web 形态，React + Vite + TypeScript + vitest + eslint，遵循同族 `qtclass-lite` 惯例；2026-12-02 整体承接 qtorg 站点（`qtorg/src/site` 全量迁入），`org.quanttide.com` 随之下线。

## 开发

```bash
npm install
npm run dev      # 本地预览
npm run build    # tsc + vite 构建
npm run lint
npm test
```

## 结构

```
src/
├── data/people.ts     # 人物与组织单一事实源（组织 / 人物 / 职务 / 学术履历）
├── components/        # OrgTree / DepartmentCard / RankTable / PersonCard
├── pages/             # Home / Orgs / 各组织页（qtalliance、qttech、qtacademy、qtinstitute）/ People / PersonDetail
├── App.tsx            # 外壳：品牌 + 导航（首页 / 组织 / 人物）
└── App.test.tsx       # 冒烟 + 人事数据断言
```

## 页面

- `/`：首页（组织卡 + 核心人物）
- `/orgs`：组织列表
- `/orgs/qtalliance`、`/orgs/qttech`、`/orgs/qtacademy`、`/orgs/qtinstitute`：组织页（结构、部门、职级、治理、人物区块）
- `/people`、`/people/:personId`：人物总览与详情（职务按组织分组、学术履历）
- 旧路由 `/qttech` 等自动重定向到 `/orgs/...`

## 数据面

`src/data/people.ts` 是页面唯一数据源；职务的事实源是组织档案 `data/profile` 各组织 title.md——档案改职务时同步 `people.ts`。

## 部署

链路：推送 `lite/*` tag → GitHub Actions（本包构建）→ OSS 桶 `qtcloud-org-lite` → CDN `lite.org.cloud.quanttide.com`。

- 流水线：`.github/workflows/deploy-lite.yml`（只由 tag 触发，不设手动触发）
- 基础设施：`../../manifests/terraform/lite.tf`（桶）+ `cdn.tf`（CDN 域名、强制 HTTPS、DNS CNAME）；证书 acme.sh 单域名续期自动重绑
- 上线记录：`lite/v0.1.0-alpha.1`（2026-11-03，名单首切片）；`lite/v0.1.0`（整体承接站点全量页面）

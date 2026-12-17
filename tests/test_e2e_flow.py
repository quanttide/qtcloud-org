"""端到端业务闭环：按规格验证组织调整、离职联动、并发冲突、非法写入、分组重名与权限边界。

场景从 Page/API 边界发起，结束时同时核对数据、变更记录与权限边界；
Studio 界面断言由 test_studio.py 承担（需新界面落地并提供稳定 Key）。
"""
from tests.utils.provider import Client


def test_scenario_1_org_adjustment_closed_loop(client):
    """组织调整完整闭环：新建班级（模板）→ 部门 → 岗位 → 编制 → 负责人关系 → 台账 → 留痕 → ETag。"""
    org_resp = client.post("/organizations", json={
        "name": "班级三", "type": "class", "parentId": "org_base",
        "templateId": "org_class_1",
    })
    assert org_resp.status_code == 201
    org = org_resp.json()
    copied = client.get(f"/departments?organizationId={org['id']}", token=None).json()
    assert len(copied) >= 2
    etag_org_before = client.etag(f"/organizations/{org['id']}", token=None)

    # 在已有成员的班级里新建部门、岗位、编制与汇报关系
    dept = client.post("/departments", json={
        "organizationId": "org_class_1", "name": "项目组",
    }).json()
    pos = client.post("/positions", json={
        "departmentId": dept["id"], "name": "项目负责人", "headcount": 1,
    }).json()
    etag_pos = client.etag(f"/positions/{pos['id']}", token=None)
    updated = client.put(f"/positions/{pos['id']}", json={"headcount": 2},
                         headers={"If-Match": etag_pos})
    assert updated.status_code == 200

    member = client.get("/members/mem_004", token="user-token").json()
    rel = client.post("/report-relations", json={
        "organizationId": "org_class_1", "memberId": member["id"], "positionId": pos["id"],
        "reportsToType": "department", "reportsToId": dept["id"],
    })
    assert rel.status_code == 201

    # 成员台账可见任职与关系
    view = client.get("/members/mem_004", token="user-token").json()
    assert view["id"] == member["id"]
    relations = client.get("/report-relations", token="user-token",
                           params={"organizationId": "org_class_1"}).json()
    assert any(r["positionId"] == pos["id"] for r in relations)

    # 每步写操作都有本地留痕
    local = client.get("/change-records", token="user-token",
                       params={"source": "local"}).json()["items"]
    summaries = " ".join(r["summary"] for r in local)
    for word in ("新建组织", "新建部门", "新建岗位", "修改岗位", "新增汇报关系"):
        assert word in summaries

    assert client.etag(f"/organizations/{org['id']}", token=None) == etag_org_before


def test_scenario_2_member_departure_linkage(client):
    """离职联动：人事云事件幂等 → 停用关系 → 成员台账离职 → 飞书职位变动页签来源记录。"""
    event = {"eventId": "hr.departed:mem_001:v1", "memberId": "mem_001",
             "status": "departed", "occurredAt": "2026-12-17T04:00:00Z"}
    first = client.post("/member-events", token="hr-token", json=event)
    assert first.status_code == 200 and first.json()["applied"] is True
    again = client.post("/member-events", token="hr-token", json=event)
    assert again.status_code == 200 and again.json()["applied"] is False

    # 成员台账：状态变为离职
    assert client.get("/members/mem_001", token="user-token").json()["status"] == "departed"

    # 组织内汇报图数据：active 关系不再包含 rel_001
    active = client.get("/report-relations", token="user-token",
                        params={"organizationId": "org_base", "active": "true"}).json()
    assert all(r["id"] != "rel_001" for r in active)

    # 职位监测：飞书职位变动页签（source=feishu）出现且仅出现一次停用留痕
    feishu = client.get("/change-records", token="user-token",
                        params={"source": "feishu"}).json()["items"]
    stops = [r for r in feishu if r["objectId"] == "mem_001" and r["field"] == "status"]
    assert len(stops) == 1
    assert stops[0]["summary"].startswith("成员离职")


def test_scenario_3_concurrent_edit_conflict(client):
    """并发编辑：A 读 → B 改 → A 旧 ETag 412 → 基于最新重提成功 → 两条留痕。"""
    etag_a = client.etag("/departments/dept_governance", token=None)
    original = client.get("/departments/dept_governance", token=None).json()

    # 会话 B 先提交
    r_b = client.put("/departments/dept_governance", json={"name": "治理与决策部"},
                     headers={"If-Match": etag_a})
    assert r_b.status_code == 200
    latest = client.get("/departments/dept_governance", token=None).json()

    # 会话 A 用旧 ETag 提交
    r_a = client.put("/departments/dept_governance", json={"name": original["name"] + "A版"},
                     headers={"If-Match": etag_a})
    assert r_a.status_code == 412

    # 用户确认后基于最新数据重建提交（带最新 ETag）成功
    rebuilt = dict(latest, name="治理与决策机构（终版）")
    r_retry = client.put("/departments/dept_governance", json=rebuilt,
                         headers={"If-Match": client.etag("/departments/dept_governance", token=None)})
    assert r_retry.status_code == 200
    assert client.get("/departments/dept_governance", token=None).json()["name"] == "治理与决策机构（终版）"

    recs = client.get("/change-records", token="user-token",
                      params={"objectId": "dept_governance", "source": "local"}).json()["items"]
    summaries = [r["summary"] for r in recs]
    assert any("治理与决策部" in s for s in summaries)
    assert any("终版" in s for s in summaries)


def test_scenario_4_illegal_relations_and_delete_guard(client):
    """非法汇报写入被拒且无留痕；删除护栏提示。"""
    before = client.get("/change-records", token="user-token").json()["items"]

    # 成环
    etag = client.etag("/report-relations/rel_001")
    r = client.put("/report-relations/rel_001", json={
        "reportsToType": "member", "reportsToId": "mem_002",
    }, headers={"If-Match": etag})
    assert r.status_code == 400
    assert r.json()["error"] == "reporting cycle detected"

    # 删除仍被引用的部门
    etag = client.etag("/departments/dept_governance", token=None)
    r = client.delete("/departments/dept_governance", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "department has positions"

    after = client.get("/change-records", token="user-token").json()["items"]
    assert len(after) == len(before)


def test_scenario_5_group_ambiguity_and_permission_boundary(client):
    """分组重名拒绝 → memberIds 建组成功；匿名被拒、普通用户可读不可写、管理员写成功。"""
    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "重名测试组", "memberNames": ["张三"],
    })
    assert r.status_code == 400
    assert r.json()["error"] == "ambiguous member name: 张三"

    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "重名测试组", "memberIds": ["mem_003"],
    })
    assert r.status_code == 201
    groups = client.get("/groups", token="user-token",
                        params={"organizationId": "org_class_1"}).json()
    assert any(g["id"] == r.json()["id"] and g["memberIds"] == ["mem_003"] for g in groups)

    assert client.get("/groups?organizationId=org_class_1", token=None).status_code == 401
    assert client.post("/groups", token="user-token", json={
        "organizationId": "org_class_1", "name": "越权组", "memberIds": [],
    }).status_code == 403
    assert client.post("/groups", token="admin-token", json={
        "organizationId": "org_class_1", "name": "管理员组", "memberIds": [],
    }).status_code == 201


def test_scenario_6_public_internal_data_boundary(client):
    """公开结构可匿名读且无人员信息；内部数据匿名被拒且整体脱敏。"""
    for path in (
        "/organizations", "/organizations/org_base",
        "/departments?organizationId=org_base",
        "/positions?departmentId=dept_governance",
    ):
        r = client.get(path, token=None)
        assert r.status_code == 200
        assert "张三" not in r.text and "李四" not in r.text

    for path in (
        "/members", "/members/mem_001",
        "/groups?organizationId=org_class_1",
        "/report-relations?organizationId=org_base",
        "/change-records", "/monitor/status",
    ):
        assert client.get(path, token=None).status_code == 401
        internal = client.get(path, token="user-token")
        assert internal.status_code == 200
        for token in ("@", "mailto:", "http://", "https://", "客户名"):
            assert token not in internal.text

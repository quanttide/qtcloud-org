"""Provider API 契约测试：按 provider 规格逐条断言接口、字段、权限、图约束、并发与审计。"""
import time

import pytest

from tests.utils.provider import Provider, ProviderServer, Client

SENSITIVE = ("@", "mailto:", "http://", "https://", "客户名", "身份证")


def assert_no_sensitive(resp):
    text = resp.text
    for token in SENSITIVE:
        assert token not in text, f"响应含敏感内容 {token}: {text[:200]}"


# ── 基础与访问分级 ─────────────────────────────────────────────────────


def test_healthz_and_version(client):
    r = client.get("/healthz", token=None)
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    r = client.get("/version", token=None)
    assert r.status_code == 200
    assert r.json()["service"] == "qtcloud-org-provider"
    assert "version" in r.json()


def test_public_read_without_token(client):
    for path in (
        "/organizations",
        "/organizations/org_base",
        "/departments?organizationId=org_base",
        "/positions?departmentId=dept_governance",
    ):
        r = client.get(path, token=None)
        assert r.status_code == 200, path
        assert_no_sensitive(r)
        body = r.text
        assert "张三" not in body and "李四" not in body


def test_internal_read_requires_login_but_not_admin(client):
    paths = (
        "/members",
        "/members/mem_001",
        "/groups?organizationId=org_class_1",
        "/report-relations?organizationId=org_base",
        "/change-records",
        "/monitor/status",
    )
    for path in paths:
        assert client.get(path, token=None).status_code == 401
        assert client.get(path, token="user-token").status_code == 200
        assert client.get(path, token="admin-token").status_code == 200


def test_admin_writes_require_admin_and_invalid_token(client):
    body = {"organizationId": "org_base", "name": "新部门"}
    r = client.post("/departments", token=None, json=body)
    assert r.status_code == 401

    r = client.post("/departments", token="user-token", json=body)
    assert r.status_code == 403

    r = client.post("/departments", token="admin-token", json=body)
    assert r.status_code == 201

    r = client.get("/members", token="bogus-token")
    assert r.status_code == 401


# ── 组织 ─────────────────────────────────────────────────────────────


def test_organization_list_active_only_and_tree(client):
    r = client.get("/organizations", token=None)
    assert r.status_code == 200
    items = r.json()
    ids = [o["id"] for o in items]
    assert "org_old" not in ids
    by_id = {o["id"]: o for o in items}
    assert by_id["org_company"]["parentId"] == "org_alliance"
    assert by_id["org_base"]["tag"] == "母公司"
    assert by_id["org_company"]["tag"] == "子公司"


def test_organization_create_and_template_copy(client):
    before = client.get("/departments?organizationId=org_class_1", token=None).json()
    r = client.post("/organizations", json={
        "name": "班级三", "type": "class", "parentId": "org_base",
        "templateId": "org_class_1",
    })
    assert r.status_code == 201
    org = r.json()
    assert org["changeRecordId"]
    after = client.get(f"/departments?organizationId={org['id']}", token=None).json()
    assert len(after) == len(before)
    assert {d["name"] for d in after} == {d["name"] for d in before}

    dup = client.post("/organizations", json={
        "name": "班级三", "type": "class", "parentId": "org_base",
    })
    assert dup.status_code == 409
    assert dup.json()["error"].startswith("name already exists")


def test_organization_archive_guard_and_delete(client):
    etag = client.etag("/organizations/org_base", token=None)
    r = client.delete("/organizations/org_base", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "organization has children"

    etag = client.etag("/organizations/org_old", token=None)
    r = client.delete("/organizations/org_old", headers={"If-Match": etag})
    assert r.status_code == 204
    listed = [o["id"] for o in client.get("/organizations", token=None).json()]
    assert "org_old" not in listed


def test_organization_parent_cycle(client):
    etag = client.etag("/organizations/org_alliance", token=None)
    r = client.put("/organizations/org_alliance",
                   json={"parentId": "org_class_1"},
                   headers={"If-Match": etag})
    assert r.status_code == 400
    assert r.json()["error"] == "parent cycle detected"


# ── 部门与岗位 ────────────────────────────────────────────────────────


def test_department_create_scope_and_duplicate(client):
    r = client.post("/departments", json={
        "organizationId": "org_base", "name": "跨组织部门", "parentId": "dept_c1_top",
    })
    assert r.status_code == 400
    assert r.json()["error"] == "parent department mismatch"

    r = client.post("/departments", json={
        "organizationId": "org_base", "name": "治理与决策机构",
    })
    assert r.status_code == 409


def test_department_delete_guardrails(client):
    # 有子部门
    etag = client.etag("/departments/dept_congress", token=None)
    r = client.delete("/departments/dept_congress", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "department has children"

    # 有岗位
    etag = client.etag("/departments/dept_governance", token=None)
    r = client.delete("/departments/dept_governance", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "department has positions"

    # 有汇报关系指向
    created = client.post("/departments", json={
        "organizationId": "org_base", "name": "临时部门", "parentId": "dept_congress",
    }).json()
    rel = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_001", "positionId": "pos_002",
        "reportsToType": "department", "reportsToId": created["id"],
    })
    assert rel.status_code == 201
    etag = client.etag(f"/departments/{created['id']}", token=None)
    r = client.delete(f"/departments/{created['id']}", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "department has report relations"


def test_position_headcount_and_delete_guardrails(client):
    etag = client.etag("/positions/pos_001", token=None)
    r = client.put("/positions/pos_001", json={"headcount": 0}, headers={"If-Match": etag})
    assert r.status_code == 400
    assert r.json()["error"] == "headcount below filled"

    r = client.delete("/positions/pos_001", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "position has members"

    # 释放一个源端后再造指向岗位的 active 关系
    rel_etag = client.etag("/report-relations/rel_002", token="user-token")
    assert client.delete("/report-relations/rel_002",
                         headers={"If-Match": rel_etag}).status_code == 204
    pos = client.post("/positions", json={
        "departmentId": "dept_governance", "name": "新岗位", "headcount": 1,
    }).json()
    rel = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_002", "positionId": "pos_002",
        "reportsToType": "position", "reportsToId": pos["id"],
    })
    assert rel.status_code == 201
    etag = client.etag(f"/positions/{pos['id']}", token=None)
    r = client.delete(f"/positions/{pos['id']}", headers={"If-Match": etag})
    assert r.status_code == 409
    assert r.json()["error"] == "position has report relations"


# ── 成员台账与分页 ────────────────────────────────────────────────────


def test_members_readonly_and_detail(client):
    etag = client.etag("/members/mem_001", token="user-token")
    assert client.put("/members/mem_001", json={"name": "改名"},
                      headers={"If-Match": etag}).status_code == 405
    assert client.delete("/members/mem_001",
                         headers={"If-Match": etag}).status_code == 405

    r = client.get("/members/mem_001", token="user-token")
    assert r.status_code == 200
    view = r.json()
    assert view["positions"][0]["id"] == "pos_001"
    assert view["positions"][0]["departmentName"] == "治理与决策机构"
    assert isinstance(view["changeRecords"], list)
    assert_no_sensitive(r)


def test_members_pagination_envelope_and_traversal(client):
    page1 = client.get("/members", token="user-token", params={"limit": 2})
    assert page1.status_code == 200
    data = page1.json()
    assert set(data.keys()) == {"items", "nextCursor"}
    assert len(data["items"]) == 2
    assert data["nextCursor"]

    all_items = client.paginate("/members", token="user-token", limit=2)
    assert len(all_items) == 5
    assert len({m["id"] for m in all_items}) == 5


def test_members_cursor_invalid_and_filters(client):
    r = client.get("/members", token="user-token", params={"cursor": "not-a-cursor"})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid cursor"

    r = client.get("/members", token="user-token", params={"q": "张"})
    names = [m["name"] for m in r.json()["items"]]
    assert names == ["张三", "张三"]

    r = client.get("/members", token="user-token", params={"q": "课程"})
    assert r.json()["items"] == []

    r = client.get("/members", token="user-token", params={"status": "departed"})
    assert r.json()["items"] == []


def test_members_stable_sort(client):
    items = client.paginate("/members", token="user-token", sort="name", limit=2)
    assert [(m["name"], m["id"]) for m in items] == [
        ("张三", "mem_001"), ("张三", "mem_003"), ("李四", "mem_002"),
        ("王五", "mem_004"), ("赵六", "mem_005"),
    ]
    items = client.paginate("/members", token="user-token", sort="updatedAt", limit=2)
    assert [m["id"] for m in items] == ["mem_002", "mem_001", "mem_005", "mem_004", "mem_003"]


def test_members_snapshot_paging_isolation(server, client):
    first = client.get("/members", token="user-token",
                       params={"sort": "name", "limit": 2}).json()
    snapshot_ids = [m["id"] for m in first["items"]]

    # 翻页期间：改排序键（改名）、新增、删除
    provider = server.provider
    provider.members["mem_005"]["name"] = "AAA"
    provider.members["mem_009"] = {
        "id": "mem_009", "name": "阿七", "status": "active",
        "departmentId": "dept_c1_business", "organizationId": "org_class_1",
        "positions": [], "duty": "新成员", "source": "组织名册",
        "updatedAt": "2026-12-17T00:00:00Z",
    }
    del provider.members["mem_004"]

    rest = []
    cursor = first["nextCursor"]
    while cursor:
        r = client.get("/members", token="user-token",
                       params={"sort": "name", "limit": 2, "cursor": cursor})
        assert r.status_code == 200
        rest.extend(r.json()["items"])
        cursor = r.json()["nextCursor"]
    # 本次遍历仍是初始快照：5 条全在，无重复
    merged = [m["id"] for m in first["items"]] + [m["id"] for m in rest]
    assert len(merged) == 5 and len(set(merged)) == 5

    # 重新遍历看到变化
    fresh = client.paginate("/members", token="user-token", sort="name", limit=10)
    fresh_ids = {m["id"] for m in fresh}
    assert "mem_009" in fresh_ids and "mem_004" not in fresh_ids


def test_members_cursor_expired(server, client):
    provider = server.provider
    provider.snapshot_ttl = 0.05
    first = client.get("/members", token="user-token", params={"limit": 2}).json()
    assert first["nextCursor"]
    time.sleep(0.08)
    r = client.get("/members", token="user-token",
                   params={"limit": 2, "cursor": first["nextCursor"]})
    assert r.status_code == 400
    assert r.json()["error"] == "cursor expired"


# ── 分组 ─────────────────────────────────────────────────────────────


def test_groups_member_ids_path(client):
    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "宣传组", "duty": "宣传",
        "memberIds": ["mem_004", "mem_005"],
    })
    assert r.status_code == 201
    assert r.json()["memberIds"] == ["mem_004", "mem_005"]
    assert r.json()["changeRecordId"]


def test_groups_member_names_atomic_and_ambiguous(client):
    before = client.get("/groups", token="user-token",
                        params={"organizationId": "org_class_1"}).json()

    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "竞赛组",
        "memberNames": ["李四", "查无此人"],
    })
    assert r.status_code == 400
    assert r.json()["error"] == "member not found: 查无此人"

    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "竞赛组", "memberNames": ["张三"],
    })
    assert r.status_code == 400
    assert r.json()["error"] == "ambiguous member name: 张三"

    after = client.get("/groups", token="user-token",
                       params={"organizationId": "org_class_1"}).json()
    assert len(after) == len(before)

    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "竞赛组",
        "memberIds": ["mem_004"], "memberNames": ["李四"],
    })
    assert r.status_code == 400
    assert r.json()["error"] == "memberIds and memberNames are mutually exclusive"


def test_groups_duplicate_name(client):
    r = client.post("/groups", json={
        "organizationId": "org_class_1", "name": "课程组", "memberIds": [],
    })
    assert r.status_code == 409


# ── 汇报关系图 ────────────────────────────────────────────────────────


def test_relation_node_mismatch_and_self(client):
    r = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_001", "positionId": "pos_001",
        "reportsToType": "department", "reportsToId": "dept_c1_top",
    })
    assert r.status_code == 400
    assert r.json()["error"] == "reporting node mismatch"

    r = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_002", "positionId": "pos_002",
        "reportsToType": "member", "reportsToId": "mem_002",
    })
    assert r.status_code == 400
    assert r.json()["error"] == "self reporting relation"

    r = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_001", "positionId": "pos_001",
        "reportsToType": "position", "reportsToId": "pos_001",
    })
    assert r.status_code == 400
    assert r.json()["error"] == "self reporting relation"


def test_relation_cycle_whole_graph(client):
    # rel_001: 张三→代表大会；rel_002: 李四→张三。把 rel_001 改成→李四即整图成环
    etag = client.etag("/report-relations/rel_001")
    r = client.put("/report-relations/rel_001", json={
        "reportsToType": "member", "reportsToId": "mem_002",
    }, headers={"If-Match": etag})
    assert r.status_code == 400
    assert r.json()["error"] == "reporting cycle detected"

    # 跨链成环：新增 pos 后建立 张三→李四，经 李四→张三 成环
    pos = client.post("/positions", json={
        "departmentId": "dept_governance", "name": "兼任岗", "headcount": 1,
    }).json()
    r = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_001", "positionId": pos["id"],
        "reportsToType": "member", "reportsToId": "mem_002",
    })
    assert r.status_code == 400
    assert r.json()["error"] == "reporting cycle detected"


def test_relation_put_excludes_self(client):
    etag = client.etag("/report-relations/rel_002")
    r = client.put("/report-relations/rel_002", json={
        "reportsToType": "department", "reportsToId": "dept_secretariat",
    }, headers={"If-Match": etag})
    assert r.status_code == 200
    assert r.json()["reportsToId"] == "dept_secretariat"


def test_relation_duplicate_active_and_multi_position(client):
    r = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_001", "positionId": "pos_001",
        "reportsToType": "member", "reportsToId": "mem_002",
    })
    assert r.status_code == 409
    assert r.json()["error"] == "active report relation already exists"

    pos_a = client.post("/positions", json={
        "departmentId": "dept_governance", "name": "岗位A", "headcount": 1,
    }).json()
    pos_b = client.post("/positions", json={
        "departmentId": "dept_governance", "name": "岗位B", "headcount": 1,
    }).json()
    r1 = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_002", "positionId": pos_a["id"],
        "reportsToType": "department", "reportsToId": "dept_congress",
    })
    r2 = client.post("/report-relations", json={
        "organizationId": "org_base", "memberId": "mem_002", "positionId": pos_b["id"],
        "reportsToType": "department", "reportsToId": "dept_secretariat",
    })
    assert r1.status_code == 201 and r2.status_code == 201
    items = client.get("/report-relations", token="user-token",
                       params={"organizationId": "org_base"}).json()
    chains = [x for x in items if x["memberId"] == "mem_002" and x["positionId"] in (pos_a["id"], pos_b["id"])]
    assert len(chains) == 2


def test_relation_delete_records_change(client):
    etag = client.etag("/report-relations/rel_002", token="user-token")
    r = client.delete("/report-relations/rel_002", headers={"If-Match": etag})
    assert r.status_code == 204
    recs = client.get("/change-records", token="user-token", params={
        "source": "local", "objectId": "rel_002"}).json()["items"]
    assert any(x["field"] == "*" and x["summary"] == "解除汇报关系" for x in recs)


# ── 变更记录与写入留痕 ────────────────────────────────────────────────


def test_change_records_source_and_sort(client):
    feishu = client.get("/change-records", token="user-token", params={"source": "feishu"}).json()
    assert feishu["items"] and all(r["source"] == "feishu" for r in feishu["items"])
    local = client.get("/change-records", token="user-token", params={"source": "local"}).json()
    assert local["items"] and all(r["source"] == "local" for r in local["items"])
    both = client.get("/change-records", token="user-token").json()
    assert len(both["items"]) == len(feishu["items"]) + len(local["items"])

    recs = both["items"]
    keys = [(r["timestamp"], r["id"]) for r in recs]
    assert keys == sorted(keys, reverse=True)


def test_change_records_pagination_snapshot(client):
    first = client.get("/change-records", token="user-token", params={"limit": 1}).json()
    assert first["nextCursor"]
    client.post("/departments", json={"organizationId": "org_base", "name": "快照期间新部门"})
    cursor = first["nextCursor"]
    seen = [r["id"] for r in first["items"]]
    while cursor:
        r = client.get("/change-records", token="user-token",
                       params={"limit": 1, "cursor": cursor})
        data = r.json()
        seen.extend(x["id"] for x in data["items"])
        cursor = data["nextCursor"]
    assert len(seen) == 2 and len(set(seen)) == 2


def test_write_operations_auto_record(client):
    r = client.post("/departments", json={"organizationId": "org_base", "name": "审计部门"})
    assert r.status_code == 201
    cid = r.json()["changeRecordId"]
    recs = client.get("/change-records", token="user-token", params={"objectId": r.json()["id"]}).json()["items"]
    assert any(x["id"] == cid and x["source"] == "local" for x in recs)

    r = client.put("/departments/" + r.json()["id"],
                   json={"name": "审计部门二"},
                   headers={"If-Match": client.etag("/departments/" + r.json()["id"], token=None)})
    assert r.status_code == 200 and r.json()["changeRecordId"]


def test_change_records_not_directly_writable(client):
    r = client.post("/change-records", json={"summary": "伪造记录"})
    assert r.status_code == 405


def test_change_records_redaction(client):
    for path in ("/members", "/change-records", "/groups?organizationId=org_class_1"):
        assert_no_sensitive(client.get(path, token="user-token"))


# ── 并发控制（ETag）──────────────────────────────────────────────────


def test_etag_headers_single_vs_list(client):
    r = client.get("/departments/dept_governance", token=None)
    assert r.headers.get("ETag")
    r = client.get("/departments?organizationId=org_base", token=None)
    assert "ETag" not in r.headers
    r = client.get("/members", token="user-token")
    assert "ETag" not in r.headers


def test_put_if_match_flow(client):
    etag = client.etag("/departments/dept_governance", token=None)
    r = client.put("/departments/dept_governance", json={"name": "治理机构"},
                   headers={"If-Match": etag})
    assert r.status_code == 200
    new_etag = r.headers.get("ETag")
    assert new_etag and new_etag != etag

    stale = client.put("/departments/dept_governance", json={"name": "旧ETag改名"},
                       headers={"If-Match": etag})
    assert stale.status_code == 412
    assert client.get("/departments/dept_governance", token=None).json()["name"] == "治理机构"

    missing = client.put("/departments/dept_governance", json={"name": "无ETag改名"})
    assert missing.status_code == 428
    assert missing.json()["error"] == "precondition required"


def test_delete_etag_flow(client):
    etag = client.etag("/groups/grp_001", token="user-token")
    assert client.delete("/groups/grp_001").status_code == 428
    assert client.delete("/groups/grp_001", headers={"If-Match": "deadbeef"}).status_code == 412
    assert client.delete("/groups/grp_001", headers={"If-Match": etag}).status_code == 204


def test_post_returns_etag_without_precondition(client):
    r = client.post("/departments", json={"organizationId": "org_base", "name": "新部门POST"},
                    headers={"If-Match": "anything"})
    assert r.status_code == 201
    assert r.headers.get("ETag")


# ── 成员事件与离职联动事务 ────────────────────────────────────────────


def _event(event_id="evt-001", member_id="mem_001"):
    return {"eventId": event_id, "memberId": member_id,
            "status": "departed", "occurredAt": "2026-12-17T04:00:00Z"}


def test_member_event_permissions(client):
    assert client.post("/member-events", token=None, json=_event("e-anon")).status_code == 401
    assert client.post("/member-events", token="user-token", json=_event("e-user")).status_code == 403
    assert client.post("/member-events", token="admin-token", json=_event("e-admin")).status_code == 200
    r = client.post("/member-events", token="hr-token", json=_event("e-hr", "mem_002"))
    assert r.status_code == 200


def test_member_event_validation(client):
    assert client.post("/member-events", json={"memberId": "mem_001", "status": "departed"}
                       ).json()["error"] == "eventId is required"
    assert client.post("/member-events", json=_event("e-x", "mem_404")).status_code == 404
    assert client.post("/member-events", json={
        "eventId": "e-y", "memberId": "mem_001", "status": "active"}).status_code == 400


def test_member_event_atomic_and_audit(client):
    member_etag = client.etag("/members/mem_001", token="user-token")
    rel_etag = client.etag("/report-relations/rel_001", token="user-token")

    r = client.post("/member-events", json=_event())
    assert r.status_code == 200
    data = r.json()
    assert data["applied"] is True
    assert data["deactivatedRelations"] == 1
    assert data["changeRecordId"]

    assert client.get("/members/mem_001", token="user-token").json()["status"] == "departed"
    rel = client.get("/report-relations", token="user-token",
                     params={"organizationId": "org_base", "active": "false"}).json()
    assert any(x["id"] == "rel_001" for x in rel)

    recs = client.get("/change-records", token="user-token",
                      params={"source": "feishu", "objectId": "mem_001"}).json()["items"]
    assert any(x["id"] == data["changeRecordId"] and x["summary"].startswith("成员离职")
               for x in recs)

    assert client.etag("/members/mem_001", token="user-token") != member_etag
    assert client.etag("/report-relations/rel_001", token="user-token") != rel_etag


def test_member_event_rollback_on_failure(server, client):
    provider = server.provider
    provider.fail_next_member_event = True
    before = client.get("/change-records", token="user-token").json()["items"]
    r = client.post("/member-events", json=_event("evt-fail"))
    assert r.status_code == 500

    assert client.get("/members/mem_001", token="user-token").json()["status"] == "active"
    active = client.get("/report-relations", token="user-token",
                        params={"organizationId": "org_base"}).json()
    assert any(x["id"] == "rel_001" for x in active)
    after = client.get("/change-records", token="user-token").json()["items"]
    assert len(after) == len(before)

    # 回滚后事件未落库，重试成功
    retry = client.post("/member-events", json=_event("evt-fail"))
    assert retry.status_code == 200 and retry.json()["applied"] is True


def test_member_event_idempotent(client):
    first = client.post("/member-events", json=_event("evt-dup")).json()
    assert first["applied"] is True
    count = len(client.get("/change-records", token="user-token",
                           params={"source": "feishu"}).json()["items"])
    second = client.post("/member-events", json=_event("evt-dup")).json()
    assert second["eventId"] == "evt-dup"
    assert second["applied"] is False
    count2 = len(client.get("/change-records", token="user-token",
                            params={"source": "feishu"}).json()["items"])
    assert count2 == count


def test_monitor_status_shape(client):
    r = client.get("/monitor/status", token="user-token")
    data = r.json()
    assert data["state"] in ("syncing", "idle", "paused", "error")
    assert {"label", "lastSyncedAt", "pending"} <= set(data.keys())

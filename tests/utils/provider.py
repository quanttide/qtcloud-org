"""内存参考 Provider —— 按 provider 规格实现的测试替身与测试服务器。

真实 Provider 落地后可通过 QTCLOUD_ORG_PROVIDER_URL 指向真实服务；未配置时
测试起本文件的参考实现（memory 存储），逐条验证规格。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

TOKENS = {
    "admin-token": ("admin", "mem_admin"),
    "user-token": ("user", "mem_user"),
    "hr-token": ("service", "hr"),
}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _etag(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Provider:
    def __init__(self):
        self.reset()

    def reset(self):
        self.organizations = {o["id"]: o for o in _load("organizations.json")}
        self.departments = {d["id"]: d for d in _load("departments.json")}
        self.positions = {p["id"]: p for p in _load("positions.json")}
        self.members = {m["id"]: m for m in _load("members.json")}
        self.groups = {g["id"]: g for g in _load("groups.json")}
        self.relations = {r["id"]: r for r in _load("report_relations.json")}
        self.change_records = {c["id"]: c for c in _load("change_records.json")}
        self.monitor = _load("monitor.json")
        self.events: dict[str, dict] = {}
        self.snapshots: dict[str, dict] = {}
        self.snapshot_ttl = 900.0
        self.fail_next_member_event = False
        self._seq = {"org": 100, "dept": 100, "pos": 100, "grp": 100,
                     "rel": 100, "chg": 100, "snap": 0}

    # ── helpers ─────────────────────────────────────────────────────────
    def _next_id(self, prefix: str, kind: str) -> str:
        self._seq[kind] += 1
        n = self._seq[kind]
        if kind == "chg":
            return f"{prefix}_{n:04d}"
        return f"{prefix}_{n}"

    def _record(self, source, object_type, object_id, object_name, field,
                old, new, summary, author_id, ts=None):
        cid = self._next_id("chg", "chg")
        rec = {
            "id": cid,
            "source": source,
            "objectType": object_type,
            "objectId": object_id,
            "objectName": object_name,
            "field": field,
            "oldValue": old,
            "newValue": new,
            "summary": summary,
            "authorId": author_id,
            "timestamp": ts or _now(),
            "approval": "auto",
            "commitId": None,
        }
        self.change_records[cid] = rec
        return cid

    def _check_etag(self, obj, headers):
        if_match = headers.get("If-Match")
        if not if_match:
            raise ApiError(428, "precondition required")
        if if_match.strip('"') != _etag(obj):
            raise ApiError(412, "precondition failed")

    def _check_name_unique(self, collection, name, scope_key=None, scope_value=None, exclude=None, msg="name already exists"):
        for item in collection.values():
            if item.get("id") == exclude:
                continue
            if item.get("name") != name:
                continue
            if scope_key and item.get(scope_key) != scope_value:
                continue
            if item.get("status") == "archived":
                continue
            raise ApiError(409, f"{msg}: {name}")

    def _active_children(self, org_id):
        return [o for o in self.organizations.values()
                if o.get("parentId") == org_id and o.get("status") != "archived"]

    def _member_view(self, m):
        positions = []
        for pid in m.get("positions", []):
            p = self.positions.get(pid)
            if not p:
                continue
            d = self.departments.get(p["departmentId"])
            positions.append({"id": p["id"], "name": p["name"],
                              "departmentName": d["name"] if d else ""})
        groups = []
        for g in self.groups.values():
            if m["id"] in g.get("memberIds", []):
                groups.append({"id": g["id"], "name": g["name"], "duty": g["duty"]})
        return {
            "id": m["id"], "name": m["name"], "status": m["status"],
            "departmentId": m["departmentId"], "organizationId": m["organizationId"],
            "positions": positions, "groups": groups,
            "duty": m["duty"], "source": m["source"], "updatedAt": m["updatedAt"],
        }

    # ── pagination ──────────────────────────────────────────────────────
    def _encode_cursor(self, sid, offset):
        raw = json.dumps({"sid": sid, "o": offset}, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _decode_cursor(self, cursor):
        try:
            pad = "=" * (-len(cursor) % 4)
            obj = json.loads(base64.urlsafe_b64decode(cursor + pad))
            return obj["sid"], int(obj["o"])
        except Exception:
            raise ApiError(400, "invalid cursor")

    def _paginate(self, items, query):
        limit = int(query.get("limit", [50])[0])
        if limit < 1 or limit > 200:
            raise ApiError(400, "invalid limit")
        cursor = query.get("cursor", [None])[0]
        if cursor:
            sid, offset = self._decode_cursor(cursor)
            snap = self.snapshots.get(sid)
            if not snap:
                raise ApiError(400, "invalid cursor")
            if snap["expires"] < time.monotonic():
                raise ApiError(400, "cursor expired")
            items = snap["items"]
        else:
            sid = str(self._seq["snap"])
            self._seq["snap"] += 1
            self.snapshots[sid] = {"items": copy.deepcopy(items),
                                   "expires": time.monotonic() + self.snapshot_ttl}
            offset = 0
        page = items[offset:offset + limit]
        next_cursor = (self._encode_cursor(sid, offset + limit)
                       if offset + limit < len(items) else None)
        return {"items": page, "nextCursor": next_cursor}

    # ── graph ───────────────────────────────────────────────────────────
    def _validate_relation(self, body, exclude_id=None):
        for key in ("organizationId", "memberId", "positionId",
                    "reportsToType", "reportsToId"):
            if not body.get(key):
                raise ApiError(400, f"{key} is required")
        org_id = body["organizationId"]
        member = self.members.get(body["memberId"])
        position = self.positions.get(body["positionId"])
        if not member or not position:
            raise ApiError(400, "reporting node mismatch")
        if member.get("organizationId") != org_id:
            raise ApiError(400, "reporting node mismatch")
        dept = self.departments.get(position["departmentId"])
        if not dept or dept.get("organizationId") != org_id:
            raise ApiError(400, "reporting node mismatch")
        ttype, tid = body["reportsToType"], body["reportsToId"]
        if ttype == "member":
            target = self.members.get(tid)
        elif ttype == "position":
            target = self.positions.get(tid)
        elif ttype == "department":
            target = self.departments.get(tid)
            if target and target.get("organizationId") != org_id:
                target = None
        else:
            raise ApiError(400, "reporting node mismatch")
        if not target:
            raise ApiError(400, "reporting node mismatch")
        if ttype == "member" and tid == body["memberId"]:
            raise ApiError(400, "self reporting relation")
        if ttype == "position" and tid == body["positionId"]:
            raise ApiError(400, "self reporting relation")
        for rel in self.relations.values():
            if not rel.get("active") or rel.get("id") == exclude_id:
                continue
            if rel["organizationId"] != org_id:
                continue
            if rel["memberId"] == body["memberId"] and rel["positionId"] == body["positionId"]:
                raise ApiError(409, "active report relation already exists")
        if self._has_cycle(org_id, body, exclude_id):
            raise ApiError(400, "reporting cycle detected")

    def _has_cycle(self, org_id, candidate, exclude_id):
        edges = []
        for rel in self.relations.values():
            if not rel.get("active") or rel.get("id") == exclude_id:
                continue
            if rel["organizationId"] != org_id:
                continue
            edges.append((rel["memberId"], rel["positionId"],
                          rel["reportsToType"], rel["reportsToId"]))
        edges.append((candidate["memberId"], candidate["positionId"],
                      candidate["reportsToType"], candidate["reportsToId"]))
        source = (candidate["memberId"], candidate["positionId"])

        def outgoing(key):
            out = []
            if key[0] == "source":
                _, mid, pid = key
                for (m, p, tt, ti) in edges:
                    if m == mid and p == pid:
                        out.append((tt, ti))
            elif key[0] == "member":
                for (m, p, tt, ti) in edges:
                    if m == key[1]:
                        out.append(("source", m, p))
            elif key[0] == "position":
                for (m, p, tt, ti) in edges:
                    if p == key[1]:
                        out.append(("source", m, p))
            return out

        start = ("source", source[0], source[1])
        target = (candidate["reportsToType"], candidate["reportsToId"])
        seen = {target}
        queue = [target]
        while queue:
            cur = queue.pop()
            if cur == start:
                return True
            for nxt in outgoing(cur):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return False

    # ── dispatch ────────────────────────────────────────────────────────
    def handle(self, method, path, query, headers, body):
        ident = None
        auth = headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
            if token not in TOKENS:
                raise ApiError(401, "unauthorized")
            ident = TOKENS[token]
        if path == "/healthz" and method == "GET":
            return 200, {"status": "ok"}, {}
        if path == "/version" and method == "GET":
            return 200, {"service": "qtcloud-org-provider", "version": "v0.1.0-alpha.1"}, {}
        if path == "/monitor/status":
            self._require_internal(ident)
            if method != "GET":
                raise ApiError(405, "method not allowed")
            return 200, self.monitor, {}
        if path == "/member-events":
            if method != "POST":
                raise ApiError(405, "method not allowed")
            return self._post_member_events(ident, body)
        segs = [unquote(s) for s in path.strip("/").split("/") if s]
        if not segs:
            raise ApiError(404, "not found")
        resource = segs[0]
        rid = segs[1] if len(segs) > 1 else None
        if resource == "organizations":
            return self._organizations(method, rid, query, headers, body, ident)
        if resource == "departments":
            return self._departments(method, rid, query, headers, body, ident)
        if resource == "positions":
            return self._positions(method, rid, query, headers, body, ident)
        if resource == "members":
            return self._members(method, rid, query, ident)
        if resource == "groups":
            return self._groups(method, rid, query, headers, body, ident)
        if resource == "report-relations":
            return self._relations(method, rid, query, headers, body, ident)
        if resource == "change-records":
            return self._change_records(method, rid, query, ident)
        raise ApiError(404, "not found")

    def _require_internal(self, ident):
        if not ident:
            raise ApiError(401, "unauthorized")

    def _require_admin(self, ident):
        if not ident:
            raise ApiError(401, "unauthorized")
        if ident[0] != "admin":
            raise ApiError(403, "forbidden")

    # ── organizations ───────────────────────────────────────────────────
    def _organizations(self, method, rid, query, headers, body, ident):
        if rid is None:
            if method == "GET":
                return 200, [o for o in sorted(self.organizations.values(),
                                               key=lambda x: (x.get("parentId") or "", x["order"], x["id"]))
                             if o.get("status") != "archived"], {}
            if method == "POST":
                self._require_admin(ident)
                for key in ("name", "type"):
                    if not body.get(key):
                        raise ApiError(400, f"{key} is required")
                parent_id = body.get("parentId")
                if body["type"] != "alliance":
                    parent = self.organizations.get(parent_id) if parent_id else None
                    if not parent or parent.get("status") == "archived":
                        raise ApiError(400, "parent organization not found")
                self._check_name_unique(self.organizations, body["name"],
                                        scope_key="parentId", scope_value=parent_id)
                oid = self._next_id("org", "org")
                org = {"id": oid, "name": body["name"], "type": body["type"],
                       "parentId": parent_id, "status": "active",
                       "order": body.get("order", 0)}
                if body["type"] in ("company", "base"):
                    org["tag"] = body.get("tag") or ("子公司" if body["type"] == "company" else "母公司")
                self.organizations[oid] = org
                template_id = body.get("templateId")
                if template_id:
                    self._copy_template(template_id, oid)
                cid = self._record("local", "organization", oid, org["name"], "*", None, None,
                                   f"新建组织 {org['name']}", ident[1])
                resp = dict(org)
                resp["changeRecordId"] = cid
                return 201, resp, {"ETag": _etag(org)}
            raise ApiError(405, "method not allowed")
        org = self.organizations.get(rid)
        if not org:
            raise ApiError(404, "organization not found")
        if method == "GET":
            return 200, org, {"ETag": _etag(org)}
        if method == "PUT":
            self._require_admin(ident)
            self._check_etag(org, headers)
            new_parent = body.get("parentId", org.get("parentId"))
            if new_parent == rid:
                raise ApiError(400, "parent cycle detected")
            if new_parent:
                cur = self.organizations.get(new_parent)
                while cur:
                    if cur["id"] == rid:
                        raise ApiError(400, "parent cycle detected")
                    cur = self.organizations.get(cur.get("parentId")) if cur.get("parentId") else None
            name = body.get("name", org["name"])
            self._check_name_unique(self.organizations, name,
                                    scope_key="parentId", scope_value=new_parent, exclude=rid)
            old = copy.deepcopy(org)
            for k in ("name", "parentId", "type", "order", "status", "tag"):
                if k in body:
                    org[k] = body[k]
            cid = self._record("local", "organization", rid, org["name"], "*",
                               json.dumps(old, ensure_ascii=False), json.dumps(org, ensure_ascii=False),
                               f"修改组织 {org['name']}", ident[1])
            resp = dict(org)
            resp["changeRecordId"] = cid
            return 200, resp, {"ETag": _etag(org)}
        if method == "DELETE":
            self._require_admin(ident)
            self._check_etag(org, headers)
            if self._active_children(rid):
                raise ApiError(409, "organization has children")
            org["status"] = "archived"
            self._record("local", "organization", rid, org["name"], "status",
                         "active", "archived", f"归档组织 {org['name']}", ident[1])
            return 204, None, {}
        raise ApiError(405, "method not allowed")

    def _copy_template(self, template_id, new_org_id):
        tpl = self.organizations.get(template_id)
        if not tpl:
            raise ApiError(400, "template not found")
        dept_map = {}
        for d in list(self.departments.values()):
            if d["organizationId"] != template_id:
                continue
            nid = self._next_id("dept", "dept")
            nd = copy.deepcopy(d)
            nd["id"] = nid
            nd["organizationId"] = new_org_id
            nd["parentId"] = dept_map.get(d.get("parentId"), None)
            dept_map[d["id"]] = nid
            self.departments[nid] = nd
        for g in list(self.groups.values()):
            if g["organizationId"] != template_id:
                continue
            ng = copy.deepcopy(g)
            ng["id"] = self._next_id("grp", "grp")
            ng["organizationId"] = new_org_id
            ng["name"] = g["name"]
            self.groups[ng["id"]] = ng

    # ── departments ─────────────────────────────────────────────────────
    def _departments(self, method, rid, query, headers, body, ident):
        if rid is None:
            if method == "GET":
                org_id = query.get("organizationId", [None])[0]
                if not org_id or org_id not in self.organizations:
                    raise ApiError(404, "organization not found")
                items = [d for d in self.departments.values()
                         if d["organizationId"] == org_id and d.get("status") != "archived"]
                items.sort(key=lambda x: (x.get("parentId") or "", x["order"], x["id"]))
                return 200, items, {}
            if method == "POST":
                self._require_admin(ident)
                org_id = body.get("organizationId")
                if not org_id or org_id not in self.organizations:
                    raise ApiError(400, "organization not found")
                if not body.get("name"):
                    raise ApiError(400, "name is required")
                parent_id = body.get("parentId")
                if parent_id:
                    parent = self.departments.get(parent_id)
                    if not parent or parent["organizationId"] != org_id:
                        raise ApiError(400, "parent department mismatch")
                self._check_name_unique(self.departments, body["name"],
                                        scope_key="organizationId", scope_value=org_id)
                did = self._next_id("dept", "dept")
                dept = {"id": did, "organizationId": org_id, "name": body["name"],
                        "parentId": parent_id, "leaderId": body.get("leaderId"),
                        "status": "active", "order": body.get("order", 0)}
                self.departments[did] = dept
                cid = self._record("local", "department", did, dept["name"], "*", None, None,
                                   f"新建部门 {dept['name']}", ident[1])
                resp = dict(dept)
                resp["changeRecordId"] = cid
                return 201, resp, {"ETag": _etag(dept)}
            raise ApiError(405, "method not allowed")
        dept = self.departments.get(rid)
        if not dept:
            raise ApiError(404, "department not found")
        if method == "GET":
            return 200, dept, {"ETag": _etag(dept)}
        if method == "PUT":
            self._require_admin(ident)
            self._check_etag(dept, headers)
            parent_id = body.get("parentId", dept.get("parentId"))
            if parent_id:
                parent = self.departments.get(parent_id)
                if not parent or parent["organizationId"] != dept["organizationId"]:
                    raise ApiError(400, "parent department mismatch")
                cur = parent
                while cur:
                    if cur["id"] == rid:
                        raise ApiError(400, "parent cycle detected")
                    cur = self.departments.get(cur.get("parentId")) if cur.get("parentId") else None
            if "name" in body:
                self._check_name_unique(self.departments, body["name"],
                                        scope_key="organizationId",
                                        scope_value=dept["organizationId"], exclude=rid)
            old = copy.deepcopy(dept)
            for k in ("name", "parentId", "leaderId", "order", "status"):
                if k in body:
                    dept[k] = body[k]
            cid = self._record("local", "department", rid, dept["name"], "*",
                               json.dumps(old, ensure_ascii=False), json.dumps(dept, ensure_ascii=False),
                               f"修改部门 {dept['name']}", ident[1])
            resp = dict(dept)
            resp["changeRecordId"] = cid
            return 200, resp, {"ETag": _etag(dept)}
        if method == "DELETE":
            self._require_admin(ident)
            self._check_etag(dept, headers)
            if any(d.get("parentId") == rid and d.get("status") != "archived"
                   for d in self.departments.values()):
                raise ApiError(409, "department has children")
            if any(p["departmentId"] == rid and p.get("status") != "archived"
                   for p in self.positions.values()):
                raise ApiError(409, "department has positions")
            if any(r.get("active") and r["reportsToType"] == "department"
                   and r["reportsToId"] == rid for r in self.relations.values()):
                raise ApiError(409, "department has report relations")
            self._record("local", "department", rid, dept["name"], "*", None, None,
                         f"删除部门 {dept['name']}", ident[1])
            del self.departments[rid]
            return 204, None, {}
        raise ApiError(405, "method not allowed")

    # ── positions ───────────────────────────────────────────────────────
    def _positions(self, method, rid, query, headers, body, ident):
        if rid is None:
            if method == "GET":
                dept_id = query.get("departmentId", [None])[0]
                if not dept_id or dept_id not in self.departments:
                    raise ApiError(404, "department not found")
                items = [p for p in self.positions.values() if p["departmentId"] == dept_id]
                status = query.get("status", [None])[0]
                if status:
                    items = [p for p in items if p["status"] == status]
                items.sort(key=lambda x: x["id"])
                return 200, items, {}
            if method == "POST":
                self._require_admin(ident)
                dept_id = body.get("departmentId")
                if not dept_id or dept_id not in self.departments:
                    raise ApiError(400, "department not found")
                if not body.get("name"):
                    raise ApiError(400, "name is required")
                headcount = int(body.get("headcount", 1))
                if headcount < 1:
                    raise ApiError(400, "invalid headcount")
                pid = self._next_id("pos", "pos")
                pos = {"id": pid, "departmentId": dept_id, "name": body["name"],
                       "headcount": headcount, "filled": 0,
                       "status": body.get("status", "active")}
                self.positions[pid] = pos
                cid = self._record("local", "position", pid, pos["name"], "*", None, None,
                                   f"新建岗位 {pos['name']}", ident[1])
                resp = dict(pos)
                resp["changeRecordId"] = cid
                return 201, resp, {"ETag": _etag(pos)}
            raise ApiError(405, "method not allowed")
        pos = self.positions.get(rid)
        if not pos:
            raise ApiError(404, "position not found")
        if method == "GET":
            return 200, pos, {"ETag": _etag(pos)}
        if method == "PUT":
            self._require_admin(ident)
            self._check_etag(pos, headers)
            if "headcount" in body and int(body["headcount"]) < pos["filled"]:
                raise ApiError(400, "headcount below filled")
            old = copy.deepcopy(pos)
            for k in ("name", "departmentId", "headcount", "status"):
                if k in body:
                    pos[k] = int(body[k]) if k == "headcount" else body[k]
            cid = self._record("local", "position", rid, pos["name"], "*",
                               json.dumps(old, ensure_ascii=False), json.dumps(pos, ensure_ascii=False),
                               f"修改岗位 {pos['name']}", ident[1])
            resp = dict(pos)
            resp["changeRecordId"] = cid
            return 200, resp, {"ETag": _etag(pos)}
        if method == "DELETE":
            self._require_admin(ident)
            self._check_etag(pos, headers)
            if any(m.get("status") == "active" and rid in m.get("positions", [])
                   for m in self.members.values()):
                raise ApiError(409, "position has members")
            if any(r.get("active") and (r["positionId"] == rid or
                                        (r["reportsToType"] == "position" and r["reportsToId"] == rid))
                   for r in self.relations.values()):
                raise ApiError(409, "position has report relations")
            self._record("local", "position", rid, pos["name"], "*", None, None,
                         f"删除岗位 {pos['name']}", ident[1])
            del self.positions[rid]
            return 204, None, {}
        raise ApiError(405, "method not allowed")

    # ── members ─────────────────────────────────────────────────────────
    def _members(self, method, rid, query, ident):
        self._require_internal(ident)
        if rid is None:
            if method != "GET":
                raise ApiError(405, "method not allowed")
            items = list(self.members.values())
            org_id = query.get("organizationId", [None])[0]
            if org_id:
                items = [m for m in items if m["organizationId"] == org_id]
            dept_id = query.get("departmentId", [None])[0]
            if dept_id:
                items = [m for m in items if m["departmentId"] == dept_id]
            status = query.get("status", [None])[0]
            if status:
                items = [m for m in items if m["status"] == status]
            q = query.get("q", [None])[0]
            if q:
                ql = q.strip().lower()
                items = [m for m in items if ql in m["name"].lower()]
            sort = query.get("sort", ["name"])[0]
            if sort == "updatedAt":
                items.sort(key=lambda m: (m["updatedAt"], m["id"]), reverse=True)
            elif sort == "name":
                items.sort(key=lambda m: (m["name"], m["id"]))
            else:
                raise ApiError(400, "invalid sort")
            views = [self._member_view(m) for m in items]
            return 200, self._paginate(views, query), {}
        if method == "GET":
            m = self.members.get(rid)
            if not m:
                raise ApiError(404, "member not found")
            view = self._member_view(m)
            recs = [r for r in self.change_records.values()
                    if r.get("objectId") == rid or r.get("authorId") == rid]
            recs.sort(key=lambda r: (r["timestamp"], r["id"]), reverse=True)
            view["changeRecords"] = recs[:20]
            return 200, view, {"ETag": _etag(view)}
        raise ApiError(405, "method not allowed")

    # ── groups ──────────────────────────────────────────────────────────
    def _resolve_group_members(self, body, org_id):
        has_ids = "memberIds" in body and body["memberIds"] is not None
        has_names = "memberNames" in body and body["memberNames"] is not None
        if has_ids and has_names:
            raise ApiError(400, "memberIds and memberNames are mutually exclusive")
        if has_ids:
            ids = list(body["memberIds"])
            for mid in ids:
                if mid not in self.members:
                    raise ApiError(400, f"member not found: {mid}")
            return ids
        if has_names:
            resolved = []
            for name in body["memberNames"]:
                matches = [m for m in self.members.values()
                           if m["name"] == name and m["status"] != "departed"]
                if not matches:
                    raise ApiError(400, f"member not found: {name}")
                if len(matches) > 1:
                    raise ApiError(400, f"ambiguous member name: {name}")
                resolved.append(matches[0]["id"])
            return resolved
        return []

    def _groups(self, method, rid, query, headers, body, ident):
        if rid is None:
            if method == "GET":
                self._require_internal(ident)
                org_id = query.get("organizationId", [None])[0]
                if not org_id or org_id not in self.organizations:
                    raise ApiError(404, "organization not found")
                items = [g for g in self.groups.values() if g["organizationId"] == org_id]
                items.sort(key=lambda g: g["id"])
                return 200, items, {}
            if method == "POST":
                self._require_admin(ident)
                org_id = body.get("organizationId")
                if not org_id or org_id not in self.organizations:
                    raise ApiError(400, "organization not found")
                if not body.get("name"):
                    raise ApiError(400, "name is required")
                self._check_name_unique(self.groups, body["name"],
                                        scope_key="organizationId", scope_value=org_id)
                member_ids = self._resolve_group_members(body, org_id)
                gid = self._next_id("grp", "grp")
                grp = {"id": gid, "organizationId": org_id, "name": body["name"],
                       "duty": body.get("duty", ""), "memberIds": member_ids,
                       "updatedAt": _now()}
                self.groups[gid] = grp
                cid = self._record("local", "group", gid, grp["name"], "*", None, None,
                                   f"新建分组 {grp['name']}", ident[1])
                resp = dict(grp)
                resp["changeRecordId"] = cid
                return 201, resp, {"ETag": _etag(grp)}
            raise ApiError(405, "method not allowed")
        grp = self.groups.get(rid)
        if not grp:
            raise ApiError(404, "group not found")
        if method == "GET":
            self._require_internal(ident)
            return 200, grp, {"ETag": _etag(grp)}
        if method == "PUT":
            self._require_admin(ident)
            self._check_etag(grp, headers)
            if "name" in body:
                self._check_name_unique(self.groups, body["name"],
                                        scope_key="organizationId",
                                        scope_value=grp["organizationId"], exclude=rid)
            old = copy.deepcopy(grp)
            if "name" in body:
                grp["name"] = body["name"]
            if "duty" in body:
                grp["duty"] = body["duty"]
            if "memberIds" in body or "memberNames" in body:
                grp["memberIds"] = self._resolve_group_members(body, grp["organizationId"])
            grp["updatedAt"] = _now()
            cid = self._record("local", "group", rid, grp["name"], "*",
                               json.dumps(old, ensure_ascii=False), json.dumps(grp, ensure_ascii=False),
                               f"修改分组 {grp['name']}", ident[1])
            resp = dict(grp)
            resp["changeRecordId"] = cid
            return 200, resp, {"ETag": _etag(grp)}
        if method == "DELETE":
            self._require_admin(ident)
            self._check_etag(grp, headers)
            self._record("local", "group", rid, grp["name"], "*", None, None,
                         f"删除分组 {grp['name']}", ident[1])
            del self.groups[rid]
            return 204, None, {}
        raise ApiError(405, "method not allowed")

    # ── report relations ────────────────────────────────────────────────
    def _relations(self, method, rid, query, headers, body, ident):
        if rid is None:
            if method == "GET":
                self._require_internal(ident)
                org_id = query.get("organizationId", [None])[0]
                if not org_id or org_id not in self.organizations:
                    raise ApiError(404, "organization not found")
                active = query.get("active", ["true"])[0] == "true"
                items = [r for r in self.relations.values()
                         if r["organizationId"] == org_id and bool(r.get("active")) == active]
                items.sort(key=lambda r: r["id"])
                return 200, items, {}
            if method == "POST":
                self._require_admin(ident)
                self._validate_relation(body)
                rel_id = self._next_id("rel", "rel")
                rel = {"id": rel_id, "organizationId": body["organizationId"],
                       "memberId": body["memberId"], "positionId": body["positionId"],
                       "reportsToType": body["reportsToType"],
                       "reportsToId": body["reportsToId"], "active": True}
                self.relations[rel_id] = rel
                cid = self._record("local", "reportRelation", rel_id, rel_id, "*", None, None,
                                   "新增汇报关系", ident[1])
                resp = dict(rel)
                resp["changeRecordId"] = cid
                return 201, resp, {"ETag": _etag(rel)}
            raise ApiError(405, "method not allowed")
        rel = self.relations.get(rid)
        if not rel:
            raise ApiError(404, "report relation not found")
        if method == "GET":
            self._require_internal(ident)
            return 200, rel, {"ETag": _etag(rel)}
        if method == "PUT":
            self._require_admin(ident)
            self._check_etag(rel, headers)
            candidate = {**rel, **{k: body[k] for k in body if k in (
                "organizationId", "memberId", "positionId", "reportsToType", "reportsToId")}}
            self._validate_relation(candidate, exclude_id=rid)
            old = copy.deepcopy(rel)
            rel.update({k: candidate[k] for k in (
                "memberId", "positionId", "reportsToType", "reportsToId")})
            cid = self._record("local", "reportRelation", rid, rid, "*",
                               json.dumps(old, ensure_ascii=False), json.dumps(rel, ensure_ascii=False),
                               "修改汇报关系", ident[1])
            resp = dict(rel)
            resp["changeRecordId"] = cid
            return 200, resp, {"ETag": _etag(rel)}
        if method == "DELETE":
            self._require_admin(ident)
            self._check_etag(rel, headers)
            self._record("local", "reportRelation", rid, rid, "*", None, None,
                         "解除汇报关系", ident[1])
            del self.relations[rid]
            return 204, None, {}
        raise ApiError(405, "method not allowed")

    # ── change records ──────────────────────────────────────────────────
    def _change_records(self, method, rid, query, ident):
        self._require_internal(ident)
        if rid is None:
            if method != "GET":
                raise ApiError(405, "method not allowed")
            items = list(self.change_records.values())
            source = query.get("source", [None])[0]
            if source:
                items = [r for r in items if r["source"] == source]
            object_type = query.get("objectType", [None])[0]
            if object_type:
                items = [r for r in items if r["objectType"] == object_type]
            object_id = query.get("objectId", [None])[0]
            if object_id:
                items = [r for r in items if r["objectId"] == object_id]
            since = query.get("since", [None])[0]
            if since:
                items = [r for r in items if r["timestamp"] > since]
            items.sort(key=lambda r: (r["timestamp"], r["id"]), reverse=True)
            return 200, self._paginate(items, query), {}
        if method == "GET":
            rec = self.change_records.get(rid)
            if not rec:
                raise ApiError(404, "change record not found")
            return 200, rec, {"ETag": _etag(rec)}
        raise ApiError(405, "method not allowed")

    # ── member events ───────────────────────────────────────────────────
    def _post_member_events(self, ident, body):
        if not ident:
            raise ApiError(401, "unauthorized")
        if ident[0] not in ("admin", "service"):
            raise ApiError(403, "forbidden")
        event_id = body.get("eventId")
        if not event_id:
            raise ApiError(400, "eventId is required")
        if event_id in self.events:
            stored = dict(self.events[event_id])
            stored["applied"] = False
            return 200, stored, {}
        member_id = body.get("memberId")
        member = self.members.get(member_id)
        if not member:
            raise ApiError(404, "member not found")
        if body.get("status") != "departed":
            raise ApiError(400, "unsupported member status")
        snapshot = copy.deepcopy((self.members, self.relations, self.change_records,
                                  self.events, self._seq))
        try:
            if self.fail_next_member_event:
                self.fail_next_member_event = False
                raise RuntimeError("injected failure")
            old_status = member["status"]
            member["status"] = "departed"
            deactivated = 0
            for rel in self.relations.values():
                if rel.get("active") and rel.get("memberId") == member_id:
                    rel["active"] = False
                    deactivated += 1
            cid = self._record("feishu", "member", member_id, member["name"], "status",
                               old_status, "departed",
                               f"成员离职，停用汇报关系 {deactivated} 条", "system",
                               ts=body.get("occurredAt") or _now())
            resp = {"eventId": event_id, "applied": True,
                    "deactivatedRelations": deactivated, "changeRecordId": cid}
            self.events[event_id] = resp
        except Exception:
            (self.members, self.relations, self.change_records,
             self.events, self._seq) = snapshot
            raise ApiError(500, "member event failed")
        return 200, resp, {}


# ── HTTP server harness ─────────────────────────────────────────────────

class ProviderServer:
    def __init__(self, provider: Provider | None = None):
        self.provider = provider or Provider()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                length = int(self.headers.get("Content-Length", 0) or 0)
                raw = self.rfile.read(length) if length else b""
                body = {}
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        self._send(400, {"error": "invalid json"}, {})
                        return
                try:
                    status, payload, headers = outer.provider.handle(
                        self.command, parsed.path, query, self.headers, body)
                except ApiError as e:
                    status, payload, headers = e.status, {"error": e.message}, {}
                self._send(status, payload, headers)

            def _send(self, status, payload, headers):
                data = b"" if payload is None else json.dumps(
                    payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                if payload is not None:
                    self.send_header("Content-Type", "application/json")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Client:
    """规格化客户端：默认管理员身份，可切换身份。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def request(self, method, path, token="admin-token", **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return requests.request(method, self.base_url + path, headers=headers,
                                timeout=10, **kwargs)

    def get(self, path, token="admin-token", **kw):
        return self.request("GET", path, token=token, **kw)

    def post(self, path, token="admin-token", json=None, **kw):
        return self.request("POST", path, token=token, json=json, **kw)

    def put(self, path, token="admin-token", json=None, headers=None, **kw):
        return self.request("PUT", path, token=token, json=json, headers=headers, **kw)

    def delete(self, path, token="admin-token", headers=None, **kw):
        return self.request("DELETE", path, token=token, headers=headers, **kw)

    def etag(self, path, token="admin-token"):
        r = self.get(path, token=token)
        return r.headers.get("ETag")

    def paginate(self, path, token="admin-token", **params):
        items = []
        cursor = None
        while True:
            q = dict(params)
            if cursor is not None:
                q["cursor"] = cursor
            r = self.get(path, token=token, params=q)
            assert r.status_code == 200, r.text
            data = r.json()
            items.extend(data["items"])
            cursor = data["nextCursor"]
            if not cursor:
                return items

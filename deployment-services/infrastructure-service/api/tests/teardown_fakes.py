"""A fake cloud REST surface for the GCP and Azure TeardownPort tests: list endpoints (plain, paged by
a key, or GCP aggregated), item GET/DELETE by URL, a few verbs, and failure switches. Requests are
recorded so tests can assert order and that read-only methods never mutate."""
import json
from types import SimpleNamespace


def _response(status, body=None, text=None):
    content = json.dumps(body).encode() if body is not None else b""
    return SimpleNamespace(status_code=status, content=content, text=text if text is not None else content.decode(),
                           json=lambda: body)


class FakeCloud:
    def __init__(self):
        self.lists = {}
        self.items = {}
        self.requests = []
        self.in_use = {}
        self.deny = set()
        self.list_status = {}
        self.posts = {}
        self.statuses = {}
        self.on_delete = {}
        # Page every plain list after this many items: "gcp" answers nextPageToken, "arm" nextLink.
        self.page_size = None
        self.page_style = "gcp"

    def collection(self, url, key, aggregated=False):
        self.lists[url] = {"key": key, "aggregated": aggregated, "urls": []}

    def add(self, list_url, url, item, scope=None):
        if list_url is not None:
            self.lists[list_url]["urls"].append((url, scope))
        self.items[url] = item
        return url

    def gone(self, url):
        return url not in self.items

    def request(self, method, url, params=None, json=None, timeout=None, headers=None):
        self.requests.append((method, url, dict(params or {}), json))
        base = url.split("?", 1)[0]
        if (method, base) in self.deny or (method, "*") in self.deny:
            return _response(403, text='{"error": {"code": 403, "status": "PERMISSION_DENIED"}}')
        if self.statuses.get((method, base)):
            status, text = self.statuses[(method, base)].pop(0)
            return _response(status, text=text)
        if method == "GET" and base in self.lists:
            status = self.list_status.get(base)
            if status:
                return _response(status[0], text=status[1])
            spec = self.lists[base]
            live = [(u, scope) for u, scope in spec["urls"] if u in self.items]
            if spec["aggregated"]:
                grouped = {}
                for u, scope in live:
                    grouped.setdefault(scope, {spec["key"]: []})[spec["key"]].append(self.items[u])
                return _response(200, {"items": grouped})
            items = [self.items[u] for u, _ in live]
            if not self.page_size:
                return _response(200, {spec["key"]: items})
            token = (params or {}).get("pageToken") or (url.split("$skiptoken=", 1)[1] if "$skiptoken=" in url else "0")
            start = int(token)
            page = {spec["key"]: items[start:start + self.page_size]}
            if start + self.page_size < len(items):
                nxt = str(start + self.page_size)
                if self.page_style == "gcp":
                    page["nextPageToken"] = nxt
                else:
                    page["nextLink"] = f"{base}?$skiptoken={nxt}"
            return _response(200, page)
        if method == "POST" and base in self.posts:
            return self.posts[base](json)
        if url not in self.items and base not in self.items:
            return _response(404, text='{"error": {"code": 404, "status": "NOT_FOUND"}}')
        target = url if url in self.items else base
        if method == "GET":
            return _response(200, self.items[target])
        if method == "DELETE":
            if self.in_use.get(target, 0) > 0:
                self.in_use[target] -= 1
                return _response(400, text='{"error": {"errors": [{"reason": "resourceInUseByAnotherResource"}]}}')
            del self.items[target]
            for gone in self.on_delete.get(target, ()):
                self.items.pop(gone, None)
            return _response(200, {"status": "DONE"})
        return _response(200, {})

    def mutations(self):
        return [(m, u) for m, u, _p, _b in self.requests if m != "GET"]

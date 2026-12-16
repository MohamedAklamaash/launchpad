#!/usr/bin/env python3
"""Stand-in `kubectl` with a tiny cluster model, for test_k8s_teardown_script.sh. Not shipped.

State is one JSON file ($FAKE_CLUSTER_STATE/cluster.json):
  namespace: {"name", "phase", "labels"} or null
  objects:   [{"kind", "name", "finalizers"}]      everything in the namespace
  services:  [{"name", "type"}]                    Services in the namespace
  pvcs:      [{"name", "size", "volume"}]
  pvs:       [{"name", "size", "policy", "phase", "claim_ns", "static"}]
  cluster:   ["kind/name", ...]                    cluster-scoped objects carrying the selector label
  stuck:     true -> deleting the namespace leaves it Terminating (a finalizer nobody removes)
  discovery: ["ns/serviceaccount", ...] subjects of ClusterRoleBinding launchpad-discovery, or absent
Every call's argv is appended to calls.log; mutating calls also to mutations.log.
"""
import json
import os
import sys

STATE = os.environ["FAKE_CLUSTER_STATE"]
PATH = os.path.join(STATE, "cluster.json")
argv = sys.argv[1:]
with open(os.path.join(STATE, "calls.log"), "a") as log:
    log.write(" ".join(argv) + "\n")
state = json.load(open(PATH))

namespace_flag = None
args = []
i = 0
while i < len(argv):
    if argv[i] in ("-n", "--context"):
        if argv[i] == "-n":
            namespace_flag = argv[i + 1]
        i += 2
        continue
    args.append(argv[i])
    i += 1


def save():
    json.dump(state, open(PATH, "w"), indent=1)


def mutation():
    with open(os.path.join(STATE, "mutations.log"), "a") as log:
        log.write(" ".join(argv) + "\n")


def not_found(what):
    sys.stderr.write(f'Error from server (NotFound): {what} not found\n')
    sys.exit(1)


def ns():
    return state.get("namespace")


def flag(name):
    return args[args.index(name) + 1] if name in args else ""


def out(text):
    sys.stdout.write(text)
    sys.exit(0)


if args[:2] == ["config", "current-context"]:
    out("kind-acme\n")
if os.environ.get("FAKE_CLUSTER_UNREACHABLE") == "1":
    sys.stderr.write("Unable to connect to the server\n")
    sys.exit(1)

verb = args[0]
jsonpath = flag("-o")

if verb == "get":
    what = args[1]
    if what == "namespace":
        name = args[2]
        if name == "kube-system":
            out("namespace/kube-system")
        current = ns()
        if not current or current["name"] != name:
            not_found(f'namespaces "{name}"')
        if "status.phase" in jsonpath:
            out(current["phase"])
        if "managed-by" in jsonpath:
            out(current["labels"].get("app.kubernetes.io/managed-by", ""))
        if "launchpad" in jsonpath and "infra" in jsonpath:
            out(current["labels"].get("launchpad.dev/infra", ""))
        if "conditions" in jsonpath:
            out("NamespaceFinalizersRemaining: Some content in the namespace has finalizers remaining: "
                "example.com/hold in 1 resource instances\n" if current["phase"] == "Terminating" else "")
        out(f"namespace/{name}")
    if what == "services":
        if "LoadBalancer" in jsonpath:
            out("".join(s["name"] + "\n" for s in state["services"] if s["type"] == "LoadBalancer"))
    if what == "persistentvolumeclaims":
        out("".join(f'{c["name"]} {c["size"]} {c["volume"]}\n' for c in state["pvcs"]))
    if what == "persistentvolumes":
        if "claimRef" in jsonpath:
            out("".join(f'{v["name"]} {v["size"]} {v["policy"]} {v["phase"]}\n'
                        for v in state["pvs"] if v["claim_ns"] == jsonpath.split('namespace=="')[1].split('"')[0]))
        out("".join(f'persistentvolume/{v["name"]}\n' for v in state["pvs"]))
    if what == "clusterrolebinding" and args[2] == "launchpad-discovery":
        if "discovery" not in state:
            not_found('clusterrolebindings.rbac.authorization.k8s.io "launchpad-discovery"')
        out("".join(subject + "\n" for subject in state["discovery"]))
    if what == "persistentvolume":
        volume = next((v for v in state["pvs"] if v["name"] == args[2]), None)
        if not volume:
            not_found(f'persistentvolumes "{args[2]}"')
        if "csi" in jsonpath:
            out(f'disk.csi.example.com vol-{volume["name"]}')
        out(f"persistentvolume/{volume['name']}")
    if "-l" in args and "-A" not in args:
        out("".join(o + "\n" for o in state["cluster"]))
    if "-A" in args:
        out("".join(f'{o["ns"]} {o["kind"]}/{o["name"]}\n' for o in state.get("elsewhere", [])))
    if namespace_flag:
        if not ns() or ns()["name"] != namespace_flag:
            out("")
        if "finalizers" in jsonpath:
            out("".join(f'{o["kind"]}/{o["name"]}: {json.dumps(o["finalizers"])}\n'
                        for o in state["objects"] if o.get("finalizers")))
        objects = [f'{o["kind"].lower()}/{o["name"]}' for o in state["objects"]]
        objects += [f'service/{s["name"]}' for s in state["services"]]
        objects += [f'persistentvolumeclaim/{c["name"]}' for c in state["pvcs"]]
        out("".join(o + "\n" for o in objects))
    sys.stderr.write(f"fake kubectl: unexpected get: {argv}\n")
    sys.exit(3)

if verb == "delete":
    mutation()
    what = args[1]
    if what == "namespace":
        current = ns()
        if not current:
            not_found(f'namespaces "{args[2]}"')
        if state.get("stuck"):
            current["phase"] = "Terminating"
        else:
            state["namespace"] = None
            state["objects"], state["services"] = [], []
            for claim in state["pvcs"]:
                for volume in state["pvs"]:
                    if volume["name"] == claim["volume"]:
                        volume["phase"] = "Released"
            state["pvcs"] = []
            state["pvs"] = [v for v in state["pvs"] if not (v["phase"] == "Released" and v["policy"] == "Delete")]
        save()
        out(f'namespace "{args[2]}" deleted\n')
    if what == "service":
        state["services"] = [s for s in state["services"] if s["name"] != args[2]]
        save()
        out(f'service "{args[2]}" deleted\n')
    if what == "serviceaccount":
        state["objects"] = [o for o in state["objects"] if o["kind"] not in ("ServiceAccount", "Role", "RoleBinding")
                            and not (o["kind"] == "Secret" and o["name"].startswith("launchpad-"))]
        save()
        out(f'serviceaccount "{args[2]}" deleted\n')
    if what == "clusterrolebinding,clusterrole":
        state.pop("discovery", None)
        save()
        out(f'clusterrolebinding.rbac.authorization.k8s.io "{args[2]}" deleted\n')
    if what in ("rolebinding,role", "secret"):
        out("")
    if "/" in what:
        state["cluster"] = [o for o in state["cluster"] if o != what]
        save()
        out(f'{what} deleted\n')
    sys.stderr.write(f"fake kubectl: unexpected delete: {argv}\n")
    sys.exit(3)

if verb == "patch" and args[1] == "persistentvolume":
    mutation()
    volume = next(v for v in state["pvs"] if v["name"] == args[2])
    volume["policy"] = "Delete"
    if not volume.get("static"):
        state["pvs"].remove(volume)
    save()
    out(f'persistentvolume/{args[2]} patched\n')

sys.stderr.write(f"fake kubectl: unexpected call: {argv}\n")
sys.exit(3)

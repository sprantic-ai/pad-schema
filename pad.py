#!/usr/bin/env python3
"""pad — check a process-and-data model and draw its views.

    python3 pad.py check MODEL.yaml        # the rules JSON Schema cannot express (README.md, "Rules")
    python3 pad.py check MODEL.yaml --bpmn DIAGRAM.bpmn [--bpmn …]
                                           # and whether the diagram agrees with the model (README.md, "Checks, both ways")
    python3 pad.py views MODEL.yaml        # Markdown with the derived views (lineage, access, uses, …)

MODEL may be YAML (needs PyYAML) or JSON. Structural validation against pad.schema.json is separate
(any 2020-12 validator); this script assumes the document passed it. It checks the references
across the document, the pattern's rules, access rights, and every field mapping against its
contract's schema (relative schema paths resolve from the model's folder). Exit 1 on errors.
"""
import json
import os
import sys


def load(path):
    with open(path, encoding="utf-8") as f:
        if path.endswith((".yaml", ".yml")):
            import yaml
            return yaml.safe_load(f)
        return json.load(f)


def camel(k):
    a = k.split("-")
    return a[0] + "".join(x.title() for x in a[1:])


# ───────────────────────────────────────────────────────── contract schemas

class Schemas:
    """Resolves 'file.yaml#/pointer' references and field paths in them."""

    def __init__(self, base):
        self.base, self.docs = base, {}

    def doc(self, path):
        full = os.path.normpath(os.path.join(self.base, path))
        if full not in self.docs:
            self.docs[full] = load(full) if os.path.exists(full) else None
        return self.docs[full], full

    def resolve(self, ref, ctx=None):
        """→ (schema node, its document path) or (None, reason)."""
        if not ref or ref == "todo":
            return None, "todo"
        if ref.startswith(("http://", "https://")):
            return None, "remote"
        path, _, ptr = ref.partition("#")
        if path:
            node, full = self.doc(path)
        else:
            node, full = self.docs.get(ctx), ctx
        if node is None:
            return None, f"{path} not found"
        for part in [p for p in ptr.split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or part not in node:
                return None, f"{ref}: pointer not found"
            node = node[part]
        return node, full

    def deref(self, node, full):
        for _ in range(20):
            if not (isinstance(node, dict) and "$ref" in node):
                break
            r = node["$ref"]
            node, full = self.resolve(r, full) if r.startswith("#") else self.resolve(r)
        return node, full

    def props(self, node, full):
        node, full = self.deref(node, full)
        out = {}
        if not isinstance(node, dict):
            return out
        for k, v in (node.get("properties") or {}).items():
            out[k] = (v, full)
        for comb in ("allOf", "anyOf", "oneOf"):
            for sub in node.get(comb) or []:
                out.update(self.props(sub, full))
        return out

    def has(self, ref, path):
        """True / False, or None when the schema cannot be read."""
        node, full = self.resolve(ref)
        if node is None:
            return None
        if path == ".":
            return True
        for seg in path.split("."):
            arr = seg.endswith("[]")
            name = seg[:-2] if arr else seg
            p = self.props(node, full)
            if name not in p:
                return False
            node, full = p[name]
            if arr:
                node, full = self.deref(node, full)
                node = (node or {}).get("items")
        return True

    def fields(self, ref):
        node, full = self.resolve(ref)
        return set(self.props(node, full)) if node is not None else None


def pairs(mapping):
    """Mapping → [(memory key, [candidate field paths])]."""
    if not mapping:
        return []
    if isinstance(mapping, list):
        return [(k, [k, camel(k)]) for k in mapping]
    return [(k, [v]) for k, v in mapping.items()]


def keys_of(mapping):
    return [k for k, _ in pairs(mapping)]


# ───────────────────────────────────────────────────────── helpers

def objs(m):
    return m.get("objects") or {}


def procs(m):
    return m.get("processes") or {}


def processors(m):
    return m.get("processors") or {}


def steps(m):
    for pk, p in procs(m).items():
        for s in p.get("steps") or []:
            yield pk, s


def step_of(m, carrier):
    p = procs(m).get(carrier.get("process"))
    if not p:
        return None
    return next((s for s in p.get("steps") or [] if s.get("id") == carrier.get("step")), None)


def out_of_scope(m, c):
    return "processor" in c and (processors(m).get(c["processor"]) or {}).get("scope") == "out"


def carrier_label(m, c):
    if "processor" in c:
        pr = processors(m).get(c["processor"], {})
        return f"{'⛔ out of scope: ' if pr.get('scope') == 'out' else ''}processor {pr.get('name', c['processor'])}"
    s = step_of(m, c) or {}
    return f"step {s.get('name', c.get('step'))}"


def canonical(o):
    return [k for k, p in (o.get("ports") or {}).items() if p.get("canonical")]


COLL = {"query": "queries", "command": "commands", "event": "events"}


def operation(o, kind, name):
    return ((o or {}).get(COLL[kind]) or {}).get(name)


def provider_of(o, op):
    return (op or {}).get("provider") or (o or {}).get("provider") or {}


def message_of(m, ext, key):
    return (((m.get("externals") or {}).get(ext) or {}).get("messages") or {}).get(key)


def by_hand(m, c):
    return bool(c) and "processor" not in c and not (step_of(m, c) or {}).get("automated")


# ───────────────────────────────────────────────────────── check

def check(m, base="."):
    errors, warnings, notes = [], [], []
    E, W, N = errors.append, warnings.append, notes.append
    S = Schemas(base)
    roles = m.get("roles") or {}
    systems = m.get("systems") or {}
    externals = m.get("externals") or {}
    O = objs(m)

    def role(ref, where):
        if ref not in roles:
            E(f"{where}: role '{ref}' is not in roles")

    def system(ref, where):
        if ref and ref not in systems:
            E(f"{where}: system '{ref}' is not in systems")

    def obj(ref, where):
        if ref not in O:
            E(f"{where}: object '{ref}' is not in objects")
            return None
        return O[ref]

    def op(u, kind, where):
        o = obj(u.get("object"), where)
        if o is None:
            return None, None
        x = operation(o, kind, u.get(kind))
        if x is None:
            E(f"{where}: {u['object']} has no {kind} '{u.get(kind)}'")
        return o, x

    def carrier(c, where):
        if "processor" in c:
            if c["processor"] not in processors(m):
                E(f"{where}: processor '{c['processor']}' is not in processors")
        elif step_of(m, c) is None:
            E(f"{where}: step {c.get('process')}/{c.get('step')} does not exist")

    def lax(o):
        return (o or {}).get("status", "draft") in ("stub", "draft")

    def schema_ref(ref, where, loose):
        """A schema reference must resolve; 'todo' is a note on stub/draft objects, else a warning."""
        if ref is None:
            return
        if ref == "todo":
            (N if loose else W)(f"{where}: schema is todo")
            return
        node, why = S.resolve(ref)
        if node is None and why != "remote":
            E(f"{where}: schema {why}")

    def mapped(mapping, ref, where, o=None, side="fields"):
        """Memory ↔ contract fields: the consumer's half (expects), resolved against the schema."""
        for mk, cands in pairs(mapping):
            if ref is None:
                (N if lax(o) else W)(f"{where}: maps '{mk}' but the contract has no {side} schema")
                continue
            res = [S.has(ref, c) for c in cands]
            if any(r is None for r in res):
                continue                         # todo, remote or unreadable: reported elsewhere
            if not any(res):
                E(f"{where}: field '{cands[-1]}' (for memory '{mk}') is not in {ref}")

    for k, s in systems.items():
        if s.get("steward"):
            role(s["steward"], f"systems.{k}.steward")

    domains = m.get("domains") or {}
    for dk, dm in domains.items():
        for r in dm.get("roles") or []:
            role(r, f"domains.{dk}.roles")

    def domain(ref, where, needed):
        if ref is None:
            if domains and needed:
                W(f"{where}: no domain")
            return
        if ref not in domains:
            E(f"{where}: domain '{ref}' is not in domains")

    for ek, e in externals.items():
        for mk, msg in (e.get("messages") or {}).items():
            payload = (msg.get("contract") or {}).get("payload")
            if not payload:
                W(f"externals.{ek}.messages.{mk}: no contract payload")
            schema_ref(payload, f"externals.{ek}.messages.{mk}.payload", False)

    # objects
    for ok, o in O.items():
        w = f"objects.{ok}"
        if o.get("owner"):
            role(o["owner"], f"{w}.owner")
        if o.get("party") and o["party"] not in externals:
            E(f"{w}.party: external '{o['party']}' is not in externals")
        domain(o.get("domain"), w, needed=not o.get("party"))
        ver, st = o.get("version"), o.get("status")
        if ver and not str(ver).split(".")[0].isdigit():
            E(f"{w}: version '{ver}' is not semver (major.minor.patch)")
        elif ver:
            major = int(str(ver).split(".")[0])
            if st in ("stub", "draft") and major >= 1:
                W(f"{w}: version {ver} while {st} — before it is agreed an object is 0.x (semver: initial development)")
            if st in ("agreed", "live") and major == 0:
                W(f"{w}: version {ver} while {st} — the first agreed version is 1.0.0")
        elif st in ("agreed", "live", "deprecated"):
            N(f"{w}: {st} but no version")
        pv = o.get("provider") or {}
        system(pv.get("system"), f"{w}.provider")
        if o.get("party") and pv.get("scope") != "external":
            N(f"{w}: kept by {o['party']} but its provider is not marked scope: external")
        ports = o.get("ports") or {}
        canon = canonical(o)
        if len(canon) != 1:
            E(f"{w}: needs exactly one canonical port, has {len(canon)} ({', '.join(canon) or 'none'})")
        for pk, p in ports.items():
            pw = f"{w}.ports.{pk}"
            system(p.get("system"), pw)
            schema_ref(p.get("schema"), f"{pw}.schema", lax(o))
            if p.get("canonical"):
                if p.get("derivedFrom") or p.get("keptBy"):
                    E(f"{pw}: the canonical port is the fact; it has no derivedFrom or keptBy")
            else:
                src = p.get("derivedFrom")
                if src is None:
                    E(f"{pw}: a derived port names its source (derivedFrom)")
                elif src not in canon:
                    E(f"{pw}: derivedFrom '{src}' is not the canonical port of {ok}")
                if p.get("keptBy"):
                    carrier(p["keptBy"], f"{pw}.keptBy")
                elif p.get("kind") != "events":       # an events port is the owner's own outbox
                    W(f"{pw}: derived port without keptBy — nobody keeps it in step with {src}")
            if p.get("kind") in ("record", "file", "document", "paper", "physical") \
                    and not p.get("system") and not p.get("place") and pv.get("scope") != "external":
                N(f"{pw}: no system or place named — ask where it is kept")
        if o.get("summary"):
            cs = (ports.get(canon[0]) or {}).get("schema") if len(canon) == 1 else None
            fs = S.fields(cs) if cs else None
            if fs is None:
                W(f"{w}.summary: the canonical port has no readable schema to check the fields against")
            for f in o["summary"]:
                if fs is not None and f not in fs:
                    E(f"{w}.summary: field '{f}' is not in the canonical port's schema")
                if (o.get("pii") or {}).get(f) in ("personal", "business-confidential"):
                    E(f"{w}.summary: '{f}' is {(o.get('pii') or {})[f]} and must not leave with a reference")

        lc = o.get("lifecycle")
        states = set((lc or {}).get("states") or {})
        if lc and lc.get("initial") not in states:
            E(f"{w}.lifecycle.initial: '{lc.get('initial')}' is not a state")
        events = o.get("events") or {}
        for kind, coll in COLL.items():
            for xk, x in (o.get(coll) or {}).items():
                xw = f"{w}.{coll}.{xk}"
                c = x.get("contract") or {}
                for r in x.get("roles") or []:
                    role(r, f"{xw}.roles")
                system((x.get("provider") or {}).get("system"), f"{xw}.provider")
                for side in ("request", "response", "payload"):
                    schema_ref(c.get(side), f"{xw}.{side}", lax(o))
                if c.get("reply") and c["reply"].get("event") not in events:
                    E(f"{xw}.reply: '{c['reply'].get('event')}' is not an event of {ok}")
                if kind == "command" and provider_of(o, x).get("kind") == "human-proxy" \
                        and c.get("interaction", "sync") != "async":
                    W(f"{xw}: served by a human proxy but its contract is sync — a person answers later")
                if kind == "command" and x.get("compensatedBy") and x["compensatedBy"] not in (o.get("commands") or {}):
                    E(f"{xw}.compensatedBy: '{x['compensatedBy']}' is not a command of {ok}")
                if kind == "command":
                    for st in (x.get("from") or []) + ([x["to"]] if x.get("to") else []):
                        if st not in states:
                            E(f"{xw}: state '{st}' is not in the lifecycle of {ok}")
                    for ev in x.get("emits") or []:
                        if ev not in events:
                            E(f"{xw}: emits '{ev}', which is not an event of {ok} (an object announces only its own events)")
                if kind == "event" and x.get("state") and x["state"] not in states:
                    E(f"{xw}: state '{x['state']}' is not in the lifecycle of {ok}")
        for rk, r in (o.get("references") or {}).items():
            if "/" not in r.get("ref", ""):
                obj(r.get("ref"), f"{w}.references.{rk}")

    def contract_side(o, x, side, where):
        c = (x or {}).get("contract")
        if x is not None and not c:
            (N if lax(o) else W)(f"{where}: used without a contract")
            return None
        return (c or {}).get(side)

    # processes
    for pk, p in procs(m).items():
        w = f"processes.{pk}"
        role(p.get("owner"), f"{w}.owner")
        case = obj((p.get("caseKey") or {}).get("object"), f"{w}.caseKey")
        pd = p.get("domain")
        domain(pd, w, needed=True)
        droles = set((domains.get(pd) or {}).get("roles") or [])
        if pd in domains:
            if case and case.get("domain") and case["domain"] != pd:
                W(f"{w}: its case object {p['caseKey']['object']} belongs to domain {case['domain']}, the process to {pd} "
                  f"— a process lives in the domain of what it is about")
            if p.get("owner") not in droles:
                W(f"{w}: owner {p.get('owner')} does not work in domain {pd}")
        memory = p.get("memory") or {}
        written, read, filled_by = set(), set(), {}

        def mem_keys(mapping, where, give):
            for mk in keys_of(mapping):
                if mk not in memory:
                    E(f"{where}: memory '{mk}' is not in the process's memory")
            (read if give else written).update(keys_of(mapping))

        case_obj = (p.get("caseKey") or {}).get("object")
        case_mem = {k for k, v in memory.items() if (v.get("caches") or {}).get("object") == case_obj}

        def awaited(a, where):
            if "event" in a:
                o, x = op(a, "event", where)
                if a.get("correlate") == "none":
                    if a.get("object") == case_obj:
                        W(f"{where}: {a['object']}.{a['event']} is about the case itself — correlate by the case, not as a broadcast")
                    for mk in set(keys_of(a.get("into"))) & case_mem:
                        E(f"{where}: a broadcast cannot tell the case its key — '{mk}' must not come from it")
                if x is not None and a.get("into"):
                    mapped(a["into"], contract_side(o, x, "payload", where), f"{where}.into", o, "payload")
                for mk in keys_of(a.get("into")):
                    filled_by.setdefault(mk, set()).add(a["object"])
            elif "message" in a:
                if a.get("from") not in externals:
                    E(f"{where}: external '{a.get('from')}' is not in externals")
                    return
                msg = message_of(m, a["from"], a["message"])
                if msg is None:
                    E(f"{where}: {a['from']} has no message '{a['message']}'")
                    return
                if msg.get("direction") != "in":
                    E(f"{where}: message '{a['message']}' goes out to {a['from']}; it cannot be awaited")
                mapped(a.get("into"), (msg.get("contract") or {}).get("payload"), f"{where}.into", None, "payload")
            mem_keys(a.get("into"), where, False)

        if p.get("trigger"):
            if p["trigger"].get("correlate"):
                N(f"{w}.trigger: correlate has no meaning on a trigger — a trigger starts a new case")
            awaited(p["trigger"], f"{w}.trigger")
        for mk, it in memory.items():
            if it.get("caches"):
                op(it["caches"], "query", f"{w}.memory.{mk}.caches")
            schema_ref(it.get("schema"), f"{w}.memory.{mk}.schema", False)
        seen = set()
        for s in p.get("steps") or []:
            sw = f"{w}.steps.{s.get('id')}"
            if s.get("id") in seen:
                E(f"{sw}: step id used twice")
            seen.add(s.get("id"))
            role(s.get("role"), f"{sw}.role")
            if droles and s.get("role") not in droles:
                W(f"{sw}: done by {s.get('role')}, who does not work in domain {pd} — this is another domain's work inside "
                  f"this process (a 'BPM monolith'); let that domain's own process do it, started by a command or an event")
            for a in s.get("awaits") or []:
                awaited(a, f"{sw}.awaits")
            for x in s.get("sends") or []:
                if x.get("to") not in externals:
                    E(f"{sw}.sends: external '{x.get('to')}' is not in externals")
                    continue
                msg = message_of(m, x["to"], x.get("message"))
                if msg is None:
                    E(f"{sw}.sends: {x['to']} has no message '{x.get('message')}'")
                    continue
                if msg.get("direction") != "out":
                    E(f"{sw}.sends: message '{x['message']}' comes in from {x['to']}; it cannot be sent")
                mapped(x.get("from"), (msg.get("contract") or {}).get("payload"), f"{sw}.sends.{x['message']}.from", None, "payload")
                mem_keys(x.get("from"), f"{sw}.sends", True)
            commanded = set()
            for u in s.get("uses") or []:
                kind = "query" if "query" in u else "command"
                uw = f"{sw}.uses {u.get('object')}.{u.get(kind)}"
                o, x = op(u, kind, uw)
                mem_keys(u.get("from"), uw, True)
                mem_keys(u.get("into"), uw, False)
                if x is None:
                    continue
                allowed = x.get("roles")
                if allowed and s.get("role") not in allowed:
                    E(f"{uw}: role {s.get('role')} may not use it (roles: {', '.join(allowed)})")
                c = x.get("contract") or {}
                req = contract_side(o, x, "request", uw)
                if u.get("from"):
                    mapped(u["from"], req, f"{uw}.from", o, "request")
                if u.get("into"):
                    if c.get("interaction") == "async":
                        ev = operation(o, "event", (c.get("reply") or {}).get("event"))
                        mapped(u["into"], ((ev or {}).get("contract") or {}).get("payload"), f"{uw}.into", o, "reply payload")
                    else:
                        mapped(u["into"], c.get("response"), f"{uw}.into", o, "response")
                for mk in keys_of(u.get("into")):
                    filled_by.setdefault(mk, set()).add(u["object"])
                if kind == "command":
                    commanded.add(u["object"])
                    if o.get("kind") == "master":
                        N(f"{sw}: changes master data ({u['object']}.{u['command']})")
            if len(commanded) > 1:
                owners = {(O.get(c) or {}).get("owner") for c in commanded}
                cons = s.get("consistency")
                if not cons:
                    W(f"{sw}: commands {len(commanded)} objects ({', '.join(sorted(commanded))}) — "
                      f"say how it behaves when one command is refused (consistency: atomic | compensated | retried)")
                elif cons == "atomic" and len(owners) > 1:
                    W(f"{sw}: atomic across {len(owners)} owners ({', '.join(sorted(map(str, owners)))}) — "
                      f"one transaction cannot span owners; use compensated or retried")
                elif cons == "compensated":
                    cmds = [u for u in s.get("uses") or [] if "command" in u]
                    for u in cmds[:-1]:                    # the last one needs no undo: nothing follows it
                        x = operation(O.get(u["object"]), "command", u["command"])
                        if x is not None and not x.get("compensatedBy"):
                            E(f"{sw}: consistency compensated, but {u['object']}.{u['command']} has no compensatedBy")
            mem = s.get("memory") or {}
            for mk in (mem.get("reads") or []) + (mem.get("writes") or []):
                if mk not in memory:
                    E(f"{sw}.memory: '{mk}' is not in the process's memory")
            written.update(mem.get("writes") or [])
            read.update(mem.get("reads") or [])
            if not s.get("uses") and not s.get("awaits") and not s.get("sends") and not mem:
                N(f"{sw}: touches no data and waits for nothing")
        for mk, it in memory.items():
            if mk not in written:
                W(f"{w}.memory.{mk}: nothing puts it into memory (no 'into', no step writes it)")
            elif mk not in read:
                N(f"{w}.memory.{mk}: put into memory but never handed on ('from') or read")
            home = (it.get("caches") or {}).get("object")
            if home and home not in filled_by.get(mk, set()):
                W(f"{w}.memory.{mk}: caches {home}, but no operation or event of {home} puts it into memory")

    # processors
    for xk, x in processors(m).items():
        w = f"processors.{xk}"
        if x.get("owner"):
            role(x["owner"], f"{w}.owner")
        if x.get("party") and x["party"] not in externals:
            E(f"{w}.party: external '{x['party']}' is not in externals")
        out = x.get("scope") == "out"
        if out:
            N(f"{w}: out of scope — a known dependency, not within reach"
              f"{' (run by ' + x['party'] + ')' if x.get('party') else ''}")
        for c in x.get("consumes") or []:
            op(c, "event", f"{w}.consumes")
        for r in x.get("reads") or []:
            op(r, "query", f"{w}.reads")
        for a in x.get("acts") or []:
            o, cmd = op(a, "command", f"{w}.acts")
            if out or not o:
                continue
            if o.get("owner") != x.get("owner"):
                E(f"{w}.acts: {a['object']} is owned by {o.get('owner')}, the processor by {x.get('owner')} — "
                  f"a processor acts only for the owner of what it writes to")
            if cmd and cmd.get("roles") and x.get("owner") not in cmd["roles"]:
                E(f"{w}.acts: {x.get('owner')} may not use {a['object']}.{a['command']}")
        for kp in x.get("keeps") or []:
            o = obj(kp.get("object"), f"{w}.keeps")
            if o is None:
                continue
            port = (o.get("ports") or {}).get(kp.get("port"))
            if port is None:
                E(f"{w}.keeps: {kp['object']} has no port '{kp.get('port')}'")
            elif port.get("canonical"):
                E(f"{w}.keeps: {kp['object']}.{kp['port']} is canonical — a processor keeps derived ports only")
            elif port.get("keptBy") != {"processor": xk}:
                W(f"{w}.keeps: {kp['object']}.{kp['port']} does not name this processor in keptBy")
            if not out and o.get("owner") != x.get("owner"):
                E(f"{w}.keeps: {kp['object']} is owned by {o.get('owner')}, the processor by {x.get('owner')}")

    # lineage
    for i, e in enumerate(m.get("lineage") or []):
        w = f"lineage[{i}] {'+'.join(e.get('from') or [])} → {e.get('to')}"
        for f in e.get("from") or []:
            obj(f, w)
        obj(e.get("to"), w)
        c = e.get("by") or {}
        carrier(c, f"{w}.by")
        if e.get("to") in (e.get("from") or []):
            E(f"{w}: an object does not derive from itself — use a derived port")
        if out_of_scope(m, c):
            continue                                  # known, not within reach: no further claims
        if e.get("kind") == "decision" and "processor" in c:
            E(f"{w}: a decision is carried by a step; a processor decides nothing")
        if "processor" in c:
            x = processors(m).get(c["processor"])
            if x:
                consumed = {a.get("object") for a in x.get("consumes") or []}
                wrote = {a.get("object") for a in (x.get("acts") or []) + (x.get("keeps") or [])}
                if not consumed & set(e.get("from") or []):
                    W(f"{w}: processor {c['processor']} consumes no event of {', '.join(e.get('from') or [])}")
                if e.get("to") not in wrote:
                    W(f"{w}: processor {c['processor']} does not act on {e.get('to')}")
        else:
            s = step_of(m, c)
            if s:
                touched = {u.get("object") for u in s.get("uses") or []} | \
                          {a.get("object") for a in s.get("awaits") or [] if "event" in a}
                commanded = {u.get("object") for u in s.get("uses") or [] if "command" in u}
                for f in e.get("from") or []:
                    if f not in touched:
                        W(f"{w}: step {c.get('step')} neither queries nor awaits {f}")
                if e.get("to") not in commanded:
                    W(f"{w}: step {c.get('step')} sends no command to {e.get('to')}")

    # coverage
    awaited_ev, consumed_ev, used_cmd, used_obj = set(), set(), set(), set()
    for pk, p in procs(m).items():
        used_obj.add((p.get("caseKey") or {}).get("object"))
    for _, s in steps(m):
        for a in s.get("awaits") or []:
            if "event" in a:
                awaited_ev.add((a["object"], a["event"]))
                used_obj.add(a["object"])
        for u in s.get("uses") or []:
            used_obj.add(u.get("object"))
            if "command" in u:
                used_cmd.add((u["object"], u["command"]))
    for x in processors(m).values():
        for a in x.get("consumes") or []:
            consumed_ev.add((a["object"], a["event"]))
            used_obj.add(a["object"])
        for a in x.get("acts") or []:
            used_cmd.add((a["object"], a["command"]))
            used_obj.add(a["object"])
    lineage_obj = {o for e in m.get("lineage") or [] for o in (e.get("from") or []) + [e.get("to")]}
    for ok, o in O.items():
        if ok not in used_obj and ok not in lineage_obj:
            W(f"objects.{ok}: no step or processor uses it and it is in no lineage edge")
        for ek in o.get("events") or {}:
            if (ok, ek) not in awaited_ev | consumed_ev:
                N(f"objects.{ok}.events.{ek}: nobody awaits or consumes it")
        undo = {x.get("compensatedBy") for x in (o.get("commands") or {}).values()}
        for ck in o.get("commands") or {}:
            if (ok, ck) not in used_cmd and ck not in undo:   # a compensation is sent by the saga, not by a step
                N(f"objects.{ok}.commands.{ck}: no step or processor sends it")
    return errors, warnings, notes


# ───────────────────────────────────────────────────────── views

def mid(k):
    return "o_" + k.replace("-", "_")


def views(m):
    O, out = objs(m), []
    roles = m.get("roles") or {}
    externals = m.get("externals") or {}

    def rname(r):
        return roles.get(r, {}).get("name", r)

    def ename(e):
        return externals.get(e, {}).get("name", e)

    out.append(f"# {m.get('title', m.get('id'))} — views\n")
    out.append("Generated by `pad.py views` from the model; do not edit.\n")

    # lineage
    out.append("## Lineage\n")
    out.append("Solid: decision (a step). Dashed: derivation. ✋ a derivation still done by hand. "
               "⛔ a dependency we know of but cannot reach. Dashed boxes: objects outside our scope.\n")
    out.append("```mermaid\nflowchart LR")
    for ok, o in O.items():
        who = rname(o.get("owner")) if o.get("owner") else ename(o.get("party"))
        out.append(f'  {mid(ok)}["{o.get("name", ok)}<br/><small>{who}</small>"]')
    for e in m.get("lineage") or []:
        c = e.get("by") or {}
        hand = e.get("kind") == "derivation" and by_hand(m, c)
        label = f'{e.get("carries")} · {"✋ " if hand else ""}{carrier_label(m, c)}'.replace('"', "'")
        arrow = "-->" if e.get("kind") == "decision" else "-.->"
        for f in e.get("from") or []:
            out.append(f'  {mid(f)} {arrow}|"{label}"| {mid(e.get("to"))}')
    for ok, o in O.items():
        if (o.get("provider") or {}).get("scope") == "external":
            out.append(f"  style {mid(ok)} stroke-dasharray: 4 4")
    out.append("```\n")

    # access: how each object is reached, and its operations
    out.append("## Access and contracts\n")
    out.append("Per object: who serves it, the ports it can be reached through, and each operation's contract.\n")
    used_by = {}
    for pk, s in steps(m):
        for u in s.get("uses") or []:
            k = "query" if "query" in u else "command"
            used_by.setdefault((u["object"], k, u[k]), []).append(s["id"])
        for a in s.get("awaits") or []:
            if "event" in a:
                used_by.setdefault((a["object"], "event", a["event"]), []).append(s["id"])
    for xk, x in processors(m).items():
        for a in x.get("consumes") or []:
            used_by.setdefault((a["object"], "event", a["event"]), []).append(xk)
        for a in x.get("acts") or []:
            used_by.setdefault((a["object"], "command", a["command"]), []).append(xk)

    def short(r):
        return r.split("#/$defs/")[-1] if r else "—"

    for ok, o in O.items():
        pv = o.get("provider") or {}
        who = f"owner {rname(o['owner'])}" if o.get("owner") else f"kept by {ename(o.get('party'))}"
        out.append(f"### {o.get('name', ok)} · {o.get('status', 'draft')}{' · v' + str(o['version']) if o.get('version') else ''}\n")
        out.append(f"{who} · provider **{pv.get('kind', '—')}**{' (external)' if pv.get('scope') == 'external' else ''}"
                   f"{' · ' + pv['ref'] if pv.get('ref') else ''}"
                   f"{' · key: ' + o['key']['description'] if o.get('key') else ''}\n")
        ports = ", ".join(f"{pk} ({p.get('kind')}{', canonical' if p.get('canonical') else ''})"
                          for pk, p in (o.get("ports") or {}).items())
        out.append(f"Ports: {ports or '—'}\n")
        rows = []
        for kind, coll in COLL.items():
            for xk, x in (o.get(coll) or {}).items():
                c = x.get("contract") or {}
                prov = f" via {x['provider']['kind']}" if x.get("provider") else ""
                inter = c.get("interaction", "sync") if kind != "event" else "—"
                if c.get("interaction") == "async":
                    inter += f" → {c['reply']['event']}"
                ins = short(c.get("request")) if kind != "event" else "—"
                outs = short(c.get("response")) if kind != "event" else short(c.get("payload"))
                ver = f" v{c['version']}" if c.get("version") else ""
                rows.append(f"| {kind} | {xk}{ver}{prov} | {inter} | {', '.join(x.get('roles') or []) or '—'} | {ins} | {outs} | "
                            f"{', '.join(dict.fromkeys(used_by.get((ok, kind, xk), []))) or '—'} |")
        if rows:
            out.append("| Kind | Operation | Interaction | Roles | Request | Response / payload | Used by |")
            out.append("|---|---|---|---|---|---|---|")
            out.extend(rows)
        out.append("")

    # data per step
    out.append("## Data per step\n")
    out.append("What a step takes from outside, what it writes or sends, and what it exchanges with the "
               "process memory (in BPMN not drawn: the task's input and output mappings).\n")
    out.append("| Step | Role | From outside | Writes / sends | Memory in → | → memory out |")
    out.append("|---|---|---|---|---|---|")

    def tag(ok):
        k = O.get(ok, {}).get("kind", "transactional")
        return f"{ok} «master»" if k == "master" else (f"{ok} «derived»" if k == "derived" else ok)

    def dedup(xs):
        return "<br>".join(dict.fromkeys(xs)) or "—"

    for pk, s in steps(m):
        outside, writes, mem_in, mem_out = [], [], [], []
        for a in s.get("awaits") or []:
            if "event" in a:
                outside.append(f"⚡ {tag(a['object'])}.{a['event']}")
            elif "message" in a:
                outside.append(f"✉ {a['message']} ({a['from']})")
            else:
                outside.append(f"⏱ {a['schedule']}")
            mem_out += keys_of(a.get("into"))
        for u in s.get("uses") or []:
            if "query" in u:
                outside.append(f"{tag(u['object'])}.{u['query']}")
            else:
                writes.append(f"{tag(u['object'])}.{u['command']}")
            mem_in += keys_of(u.get("from"))
            mem_out += keys_of(u.get("into"))
        for x in s.get("sends") or []:
            writes.append(f"✉ {x['message']} → {x['to']}")
            mem_in += keys_of(x.get("from"))
        mem = s.get("memory") or {}
        mem_in += mem.get("reads") or []
        mem_out += mem.get("writes") or []
        out.append(f"| {s.get('name')} | {rname(s.get('role'))}{' ⚙' if s.get('automated') else ''} | "
                   f"{dedup(outside)} | {dedup(writes)} | {dedup(mem_in)} | {dedup(mem_out)} |")
    out.append("\n⚡ event · ✉ message · ⏱ schedule · ⚙ automated step\n")

    # events
    out.append("## Event mesh\n")
    out.append("Steps wake the one case the event is about, unless marked *broadcast*: then every waiting case reacts.\n")
    out.append("| Event | Announced by | Awaited by steps | Consumed by processors |")
    out.append("|---|---|---|---|")
    for ok, o in O.items():
        for ek in o.get("events") or {}:
            waiting = [f"{pk}/{s.get('id')}{' (broadcast)' if a.get('correlate') == 'none' else ''}" for pk, s in steps(m)
                       for a in s.get("awaits") or [] if a.get("object") == ok and a.get("event") == ek]
            cons = [xk for xk, x in processors(m).items()
                    if any(a.get("object") == ok and a.get("event") == ek for a in x.get("consumes") or [])]
            out.append(f"| {ok}.{ek} | {o.get('owner') or o.get('party')} | {', '.join(waiting) or '—'} | {', '.join(cons) or '—'} |")
    out.append("")

    # responsibility
    out.append("## Responsibility\n")
    out.append("| Role | Owns objects | Does steps | Owns processes and processors |")
    out.append("|---|---|---|---|")
    for rk, r in roles.items():
        owns = [o.get("name", ok) for ok, o in O.items() if o.get("owner") == rk]
        does = [s.get("name") for _, s in steps(m) if s.get("role") == rk]
        runs = [p.get("name", pk) for pk, p in procs(m).items() if p.get("owner") == rk] + \
               [x.get("name", xk) for xk, x in processors(m).items() if x.get("owner") == rk]
        out.append(f"| {r.get('name', rk)} | {', '.join(owns) or '—'} | {', '.join(does) or '—'} | {', '.join(runs) or '—'} |")
    out.append("")

    # out of scope
    oos = [(xk, x) for xk, x in processors(m).items() if x.get("scope") == "out"]
    if oos:
        out.append("## Out of scope\n")
        out.append("Dependencies we know of but cannot reach: who runs them, and which edges they carry.\n")
        for xk, x in oos:
            edges = [f"{' + '.join(e['from'])} → {e['to']}" for e in m.get("lineage") or []
                     if (e.get("by") or {}).get("processor") == xk]
            run_by = ename(x["party"]) if x.get("party") else rname(x.get("owner"))
            out.append(f"- **{x.get('name', xk)}** (run by {run_by}): {', '.join(edges) or 'no edge'}. {x.get('description', '')}")
        out.append("")

    # automation candidates
    out.append("## Candidates for automation\n")
    out.append("Derivations carried by hand: the result follows from the input, yet a person does it in a step.\n")
    rows = []
    for e in m.get("lineage") or []:
        c = e.get("by") or {}
        if e.get("kind") == "derivation" and by_hand(m, c):
            rows.append(f"- {' + '.join(e.get('from'))} → {e.get('to')}: {e.get('carries')} ({carrier_label(m, c)})")
    for ok, o in O.items():
        for pk, p in (o.get("ports") or {}).items():
            c = p.get("keptBy") or {}
            if by_hand(m, c):
                rows.append(f"- port {ok}.{pk} kept from {p.get('derivedFrom')} by hand ({carrier_label(m, c)})")
    out.extend(rows or ["- none"])
    out.append("")
    return "\n".join(out)


# ───────────────────────────────────────────────────────── pad ↔ BPMN

BPMN_NS = {"bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
           "zeebe": "http://camunda.org/schema/zeebe/1.0",
           "pad": "https://github.com/sprantic-ai/pad-schema"}
ACTIVITIES = ("task", "userTask", "serviceTask", "sendTask", "receiveTask", "manualTask", "scriptTask",
              "businessRuleTask", "callActivity", "subProcess")
EVENTS = ("startEvent", "intermediateCatchEvent", "boundaryEvent")


def _local(el):
    return el.tag.rsplit("}", 1)[-1]


def check_bpmn(m, path):
    """Compare a BPMN file with the model. Structure: errors (a person decides which side is right).
    The data a task shows (stores, states, pad:use, io mappings, correlation): warnings (the model is right)."""
    import xml.etree.ElementTree as ET
    errors, warnings, notes = [], [], []
    E, W, N = errors.append, warnings.append, notes.append
    ns = BPMN_NS
    root = ET.parse(path).getroot()
    f = os.path.basename(path)
    O, P, R, X = objs(m), procs(m), m.get("roles") or {}, m.get("externals") or {}

    # data stores → objects: itemDefinition structureRef "pad:<model>#<object>", else the store's name
    items = {i.get("id"): i.get("structureRef", "") for i in root.findall("bpmn:itemDefinition", ns)}
    by_name = {o.get("name"): k for k, o in O.items()}
    store_obj = {}
    for ds in root.findall("bpmn:dataStore", ns):
        ref = items.get(ds.get("itemSubjectRef"), "")
        ok = ref.split("#", 1)[1] if ref.startswith("pad:") and "#" in ref else by_name.get(ds.get("name"))
        if ok not in O:
            E(f"{f}: data store '{ds.get('name') or ds.get('id')}' is no object of the model")
        store_obj[ds.get("id")] = ok

    # messages → what they mean in pad
    ext_msg = {}
    for xk, x in X.items():
        for mk, msg in (x.get("messages") or {}).items():
            ext_msg[msg.get("name", mk)] = (xk, mk)
            ext_msg[mk] = (xk, mk)
    messages = {}
    for el in root.findall("bpmn:message", ns):
        name = el.get("name") or ""
        sub = el.find("bpmn:extensionElements/zeebe:subscription", ns)
        key = sub.get("correlationKey") if sub is not None else None
        if "." in name and name.split(".", 1)[0] in O:
            ok, ek = name.split(".", 1)
            if ek not in (O[ok].get("events") or {}):
                E(f"{f}: message '{name}': {ok} has no event '{ek}'")
            messages[el.get("id")] = (("event", ok, ek), key)
        elif name in ext_msg:
            messages[el.get("id")] = (("message",) + ext_msg[name], key)
        else:
            E(f"{f}: message '{name}' is neither an object's event (<object>.<event>) nor an external's message")
            messages[el.get("id")] = (None, key)

    signals = {}
    for el in root.findall("bpmn:signal", ns):
        name = el.get("name") or ""
        ok, _, ek = name.partition(".")
        if ok in O and ek in (O[ok].get("events") or {}):
            signals[el.get("id")] = ("event", ok, ek)
        else:
            E(f"{f}: signal '{name}' is no object's event (<object>.<event>)")
            signals[el.get("id")] = None

    seen = set()
    for proc in root.findall("bpmn:process", ns):
        pk = proc.get("id")
        if pk not in P:
            E(f"{f}: process '{pk}' is not in the model")
            continue
        seen.add(pk)
        p = P[pk]
        w = f"{f} › {pk}"
        vt = proc.find("bpmn:extensionElements/zeebe:versionTag", ns)
        vt = vt.get("value") if vt is not None else None
        if p.get("version") and vt != p["version"]:
            W(f"{w}: zeebe:versionTag is {vt or 'missing'}, the process is version {p['version']}")
        elif vt and not p.get("version"):
            W(f"{w}: zeebe:versionTag {vt}, the process has no version in the model")
        STEPS = {s["id"]: s for s in p.get("steps") or []}
        nodes = {el.get("id"): el for el in proc.iter() if el.tag.startswith(f"{{{ns['bpmn']}}}") and _local(el) in ACTIVITIES + EVENTS + (
            "endEvent", "intermediateThrowEvent", "exclusiveGateway", "parallelGateway", "inclusiveGateway",
            "eventBasedGateway", "complexGateway")}
        refs = {el.get("id"): el for el in proc.iter(f"{{{ns['bpmn']}}}dataStoreReference")}
        for rid, el in refs.items():
            if el.get("dataStoreRef") not in store_obj:
                E(f"{w}: data store reference '{el.get('name') or rid}' points to no data store of an object")

        # lanes → roles: id = role key, id ends in _<roleCamel>, or name = role name
        lane_of = {}
        for lane in proc.iter(f"{{{ns['bpmn']}}}lane"):
            lid, lname = lane.get("id") or "", (lane.get("name") or "").strip().lower()
            rk = next((r for r, ro in R.items() if lid == r or lid.endswith("_" + camel(r))
                       or lname == str(ro.get("name", "")).strip().lower()), None)
            if rk is None:
                E(f"{w}: lane '{lane.get('name') or lid}' is no role of the model")
            for ref in lane.findall("bpmn:flowNodeRef", ns):
                lane_of[ref.text.strip()] = rk

        # case key: the memory key that caches the case object
        case_obj = (p.get("caseKey") or {}).get("object")
        case_key = next((k for k, v in (p.get("memory") or {}).items()
                         if (v.get("caches") or {}).get("object") == case_obj), None)

        # every activity is a step, every step has a node
        for nid, el in nodes.items():
            if _local(el) in ACTIVITIES and nid not in STEPS:
                E(f"{w}: {_local(el)} '{nid}' ({el.get('name')}) is no step of the process")
        for sid, s in STEPS.items():
            sw = f"{w} › {sid}"
            el = nodes.get(sid)
            if el is None:
                E(f"{sw}: step has no task in the diagram")
                continue
            if lane_of and lane_of.get(sid) != s.get("role"):
                E(f"{sw}: in lane {lane_of.get(sid)}, but the step is done by {s.get('role')}")
            want_auto = bool(s.get("automated"))
            if want_auto and _local(el) == "userTask" or not want_auto and _local(el) in ("serviceTask", "scriptTask"):
                W(f"{sw}: is a {_local(el)}, but the step is {'automated' if want_auto else 'done by a person'}")

            # data shown: stores read and written, states
            reads, writes = set(), set()
            for a in el.findall("bpmn:dataInputAssociation", ns):
                for src in a.findall("bpmn:sourceRef", ns):
                    r = refs.get(src.text.strip())
                    if r is not None:
                        reads.add(store_obj.get(r.get("dataStoreRef")))
            for a in el.findall("bpmn:dataOutputAssociation", ns):
                t = a.find("bpmn:targetRef", ns)
                r = refs.get(t.text.strip()) if t is not None else None
                if r is not None:
                    st = r.find("bpmn:dataState", ns)
                    writes.add((store_obj.get(r.get("dataStoreRef")), st.get("name") if st is not None else None))
            uses = s.get("uses") or []
            want_r = {u["object"] for u in uses if "query" in u}
            want_w = {(u["object"], (operation(O.get(u["object"]), "command", u["command"]) or {}).get("to"))
                      for u in uses if "command" in u}
            for ok in sorted(want_r - reads):
                W(f"{sw}: reads {ok}, but no association from its store into the task")
            for ok in sorted(reads - want_r):
                W(f"{sw}: the diagram reads {ok}, the step has no query on it")
            for ok, st in sorted(want_w - writes, key=str):
                W(f"{sw}: writes {ok}{f' [{st}]' if st else ''}, but no association to such a store")
            for ok, st in sorted(writes - want_w, key=str):
                W(f"{sw}: the diagram writes {ok}{f' [{st}]' if st else ''}, the step has no such command")

            # pad extension elements
            ext = el.find("bpmn:extensionElements", ns)
            if ext is not None and ext.find("pad:use", ns) is not None:
                have = {(u.get("object"), "query" if u.get("query") else "command", u.get("query") or u.get("command"))
                        for u in ext.findall("pad:use", ns)}
                want = {(u["object"], "query" if "query" in u else "command", u.get("query") or u.get("command")) for u in uses}
                for x in sorted(want - have):
                    W(f"{sw}: pad:use {x[0]} {x[1]}={x[2]} missing")
                for x in sorted(have - want):
                    W(f"{sw}: pad:use {x[0]} {x[1]}={x[2]} is not in the model")
                c = ext.find("pad:consistency", ns)
                if (c.get("mode") if c is not None else None) != s.get("consistency"):
                    W(f"{sw}: pad:consistency is {c.get('mode') if c is not None else 'missing'}, the model says {s.get('consistency')}")

            # io mappings
            want_in, want_out = set(), set()
            for u in uses + (s.get("sends") or []):
                for k, cand in pairs(u.get("from")):
                    want_in.add((f"={camel(k)}", camel(k) if cand[-1] in (".", k) else cand[-1]))
                for k, cand in pairs(u.get("into")):
                    want_out.add((f"={camel(k) if cand[-1] in ('.', k) else cand[-1]}", camel(k)))
            for k in (s.get("memory") or {}).get("reads") or []:
                want_in.add((f"={camel(k)}", camel(k)))
            for k in (s.get("memory") or {}).get("writes") or []:
                want_out.add((f"={camel(k)}", camel(k)))
            io = ext.find("zeebe:ioMapping", ns) if ext is not None else None
            if io is None and (want_in or want_out):
                W(f"{sw}: the step maps {len(want_in)} inputs and {len(want_out)} outputs, the task has no zeebe:ioMapping")
            elif io is not None:
                have_in = {(x.get("source"), x.get("target")) for x in io.findall("zeebe:input", ns)}
                have_out = {(x.get("source"), x.get("target")) for x in io.findall("zeebe:output", ns)}
                for src, tgt in sorted(want_in - have_in):
                    W(f"{sw}: input {tgt} ← {src} missing")
                for src, tgt in sorted(have_in - want_in):
                    W(f"{sw}: input {tgt} ← {src} is not in the model's mappings")
                for src, tgt in sorted(want_out - have_out):
                    W(f"{sw}: output {tgt} ← {src} missing")
                for src, tgt in sorted(have_out - want_out):
                    W(f"{sw}: output {tgt} ← {src} is not in the model's mappings")

        # awaits ↔ catching nodes; correlation
        catches = []   # (node, meaning, correlation key, "message" | "signal") — catching nodes only
        throws = []    # (node, meaning): end and intermediate throw events
        for el in nodes.values():
            if _local(el) in ("endEvent", "intermediateThrowEvent"):
                for d in el.findall("bpmn:messageEventDefinition", ns):
                    throws.append((el, messages.get(d.get("messageRef"), (None, None))[0]))
                for d in el.findall("bpmn:signalEventDefinition", ns):
                    throws.append((el, signals.get(d.get("signalRef"))))
                continue
            for d in el.findall("bpmn:messageEventDefinition", ns):
                catches.append((el, *messages.get(d.get("messageRef"), (None, None)), "message"))
            if _local(el) == "receiveTask" and el.get("messageRef"):
                catches.append((el, *messages.get(el.get("messageRef"), (None, None)), "message"))
            for d in el.findall("bpmn:signalEventDefinition", ns):
                catches.append((el, signals.get(d.get("signalRef")), None, "signal"))
        t = p.get("trigger") or {}
        trigger_mean = ("event", t.get("object"), t["event"]) if "event" in t else \
                       ("message", t.get("from"), t["message"]) if "message" in t else None
        # a throw event makes an object's event visible; the event itself comes from a command (rule 3)
        emitted = {("event", u["object"], ev) for s in STEPS.values() for u in s.get("uses") or [] if "command" in u
                   for ev in ((operation(O.get(u["object"]), "command", u["command"]) or {}).get("emits") or [])}
        for el, mean in throws:
            if mean and mean[0] == "event" and mean not in emitted:
                W(f"{w}: '{el.get('name') or el.get('id')}' throws {'.'.join(mean[1:])}, but no step of the process uses a "
                  f"command that emits it — only the object announces its events")
        caught = {}
        for _, mean, _, how in catches:
            if mean:
                caught.setdefault(mean, set()).add(how)
        wanted = set()
        for sid, s in STEPS.items():
            for a in s.get("awaits") or []:
                if "event" in a:
                    mean = ("event", a.get("object"), a["event"])
                elif "message" in a:
                    mean = ("message", a.get("from"), a["message"])
                else:
                    continue
                wanted.add(mean)
                want = "signal" if a.get("correlate") == "none" else "message"
                name = ".".join(mean[1:])
                if mean not in caught:
                    E(f"{w} › {sid}: awaits {name}, but no event or receive task catches it")
                elif want not in caught[mean]:
                    E(f"{w} › {sid}: awaits {name} " + ("as a broadcast (correlate: none), but it is caught as a message, which wakes one case only"
                                                         if want == "signal" else "for its case, but it is caught as a signal, which wakes every case"))
        for el, mean, key, how in catches:
            if mean and mean not in wanted and mean != trigger_mean:
                E(f"{w}: '{el.get('name') or el.get('id')}' catches {'.'.join(mean[1:])}, which no step awaits")
            if how == "message" and _local(el) != "startEvent" and mean and case_key:
                want_key = f"={camel(case_key)}"
                if mean[0] == "message":   # an external's message correlates by its own reference, which must be in memory
                    if key is None or key.lstrip("=") not in {camel(k) for k in (p.get("memory") or {})}:
                        W(f"{w}: '{el.get('name') or el.get('id')}' correlates by {key}, which is no memory key of the process")
                elif key != want_key:
                    W(f"{w}: '{el.get('name') or el.get('id')}' correlates by {key}, the case key is {want_key}")

        # reachability from the start events
        succ = {}
        for sf in proc.findall("bpmn:sequenceFlow", ns):
            succ.setdefault(sf.get("sourceRef"), []).append(sf.get("targetRef"))
        for b in proc.iter(f"{{{ns['bpmn']}}}boundaryEvent"):
            succ.setdefault(b.get("attachedToRef"), []).append(b.get("id"))
        todo = [n for n, el in nodes.items() if _local(el) == "startEvent"]
        reach = set(todo)
        while todo:
            for t in succ.get(todo.pop(), []):
                if t not in reach:
                    reach.add(t); todo.append(t)
        for sid in STEPS:
            if sid in nodes and sid not in reach:
                W(f"{w} › {sid}: not reachable from a start event")
    for pk in P:
        if pk not in seen:
            N(f"{f}: process {pk} is not in this diagram")
    return errors, warnings, notes


def main(argv):
    args, diagrams = argv[1:], []
    while "--bpmn" in args:
        i = args.index("--bpmn")
        if i + 1 >= len(args):
            print(__doc__.strip(), file=sys.stderr)
            return 2
        diagrams.append(args[i + 1]); del args[i:i + 2]
    if len(args) != 2 or args[0] not in ("check", "views") or diagrams and args[0] != "check":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    m = load(args[1])
    if args[0] == "views":
        print(views(m))
        return 0
    errors, warnings, notes = check(m, os.path.dirname(os.path.abspath(args[1])))
    for d in diagrams:
        e, w_, n = check_bpmn(m, d)
        errors += e; warnings += w_; notes += n
    for label, items in (("error", errors), ("warning", warnings), ("note", notes)):
        for t in items:
            print(f"{label}: {t}")
    print(f"{len(errors)} errors, {len(warnings)} warnings, {len(notes)} notes")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

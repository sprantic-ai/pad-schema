# pad — process and data

A pattern, a JSON Schema and a checker for describing how a business **keeps** its facts, **acts**
on them and **derives** one from another, in a way that is independent of any one company or
system.

> **Objects hold the facts. Processes decide. Processors derive.
> Every fact has one home; every change has one carrier; every exchange has a contract.**

| File | What it is |
|---|---|
| `pad.schema.json` | JSON Schema (draft 2020-12) for one model document |
| `pad.py` | `check`: the rules the schema cannot express, access rights and field mappings · `views`: the views derived from a model |
| `examples/field-service.yaml` | a worked example: a small repair business, from request to cash |
| `examples/field-service.contracts.yaml` | its contracts: one JSON Schema per request, response, event and message |
| `examples/field-service.views.md` | its generated views |
| `examples/field-service.bpmn` | its process as BPMN for Camunda 8.10; lints clean |
| `examples/field-service.svg` | that diagram, rendered with bpmn-js |
| `LICENSE` | MIT |

## The meta-model

```mermaid
classDiagram
  direction LR
  class Role
  class Domain {
    roles
  }
  class System
  class External {
    messages: in | out + contract
  }
  class Object {
    kind: master | transactional | derived
    domain: Domain
    owner: Role | party: External
    key, status
    pii, retention, egress, slo
  }
  class Provider {
    kind: system | api | business-service | data-product | human-proxy
    scope: internal | external
  }
  class Port {
    kind: api | events | file | document | record | paper | physical
    canonical | derivedFrom
    ref, schema
  }
  class Lifecycle {
    initial
    states
  }
  class Query {
    roles
  }
  class Command {
    roles
    from, to: State
    emits: Event
    compensatedBy: Command
  }
  class Event {
    state
  }
  class Contract {
    interaction: sync | async
    request, response, payload
    reply: Event
    promises, sla
  }
  class Reference {
    ref
    label: live | snapshot
  }
  class Process {
    owner: Role
    domain: Domain
    caseKey: Object
  }
  class Memory {
    caches?: Query
    schema?
  }
  class Step {
    role: Role
    automated
    consistency: atomic | compensated | retried
  }
  class Mapping {
    memory key → contract field
  }
  class Processor {
    owner: Role | party: External
    scope: in | out
  }
  class Edge {
    carries
    kind: decision | derivation
  }

  Object "1" *-- "0..1" Provider
  Object "1" *-- "1..*" Port
  Object "1" *-- "0..1" Lifecycle
  Object "1" *-- "*" Query
  Object "1" *-- "*" Command
  Object "1" *-- "*" Event
  Object "1" *-- "*" Reference
  Reference --> Object
  Query ..> Contract
  Command ..> Contract
  Event ..> Contract
  External ..> Contract : per message
  Port --> System : held in
  Provider --> System

  Process "1" *-- "1..*" Step
  Process "1" *-- "*" Memory
  Process --> Object : caseKey
  Step --> Role : done by
  Step ..> Query : uses
  Step ..> Command : uses
  Step ..> Event : awaits
  Step ..> External : awaits / sends message
  Step ..> Mapping : from / into
  Mapping --> Memory
  Mapping --> Contract

  Processor ..> Event : consumes
  Processor ..> Command : acts
  Processor ..> Port : keeps (derived)

  Edge --> Object : from 1..*, to
  Edge --> Step : by
  Edge --> Processor : by
```

## The elements

| Element | What it is |
|---|---|
| **Role** | who answers for something. Functions, never people's names. |
| **Domain** | a business domain (a value stream, a bounded context): the roles that work in it. It owns its objects and its processes. |
| **System** | where data physically lives: a program, a file store, a mailbox. Its steward operates it; it owns nothing. |
| **External** | a party outside the model: a customer, a bank, a supplier. It sends and receives **messages**, each with a direction and a contract. |
| **Object** | a thing the business keeps regardless of any process; it outlives every case. Its **owner** (a role) or, outside our scope, the **party** that keeps it. Its **key** (what identifies one instance, a pattern, who assigns it), its **status** (stub → draft → agreed → live → deprecated → retired), **pii** per field, retention, egress policy and SLO, a lifecycle, and its **kind**: `master` (reference data kept outside the processes that read it), `transactional` (business data the processes create and change) or `derived` (computed from other objects, kept by a processor). |
| ↳ **Provider** | who serves the object's interface: a `system` accessed directly, an `api`, a `business-service`, a `data-product`, or a `human-proxy` that passes the data to and from people. Its **scope** says whether it is within our reach. An operation may name its own provider. |
| ↳ **Port** | a way to get at the data, a data product's *output port*: `api`, `events`, `file`, `document`, plus the non-digital `record` (used through a program's screens), `paper` and `physical`. Exactly one is **canonical** (the fact); the others are **derived** from it, each naming its source and what keeps it in step. |
| ↳ **Query / Command / Event** | the interface: a query answers and changes nothing; a command is the only way the object changes, `roles` says who may issue it and `compensatedBy` names the command that undoes it; an event is what the object announces about its own lifecycle. |
| ↳ **Contract** | the agreement on one operation, event or message: `request`, `response`, `payload` as schema references; `interaction` sync or async (with the `reply` event that carries the result); promises with their verifiers; SLA. |
| ↳ **Reference** | a field holding another object's key, `live` (the current value) or `snapshot` (kept with the record when written). May point to `<model>/<object>` of another model. |
| **Process** | an ordered set of acts for one case, in one domain: the domain of its case object. Has a case key (the correlation key) and its own memory. |
| ↳ **Step** | one act: who does it, what it awaits (an event, a message, a schedule), which operations it uses (several are fine), which messages it sends, and for each, the **mapping** between process memory and the contract's fields: `from` (handed in) and `into` (given back). A step that commands several objects says how it behaves when one is refused: its **consistency**. |
| ↳ **Memory** | what only the process needs: where the case stands, what someone said, the numbers it carries forward. Optionally the schema of its value, or the query of the object it caches. |
| **Processor** | reacts to events with no case behind it. Consumes events, then sends commands or keeps derived ports. **Out of scope** (`scope: out`): a dependency we know exists but cannot reach. |
| **Lineage edge** | objects *from* give rise to or go into object *to*: what travels, whether it is a **decision** or a **derivation**, and its **carrier**. |

### Contracts: the process never knows who answers

Every exchange between a process and its data goes through a contract: a query, a command, an
awaited event, a message in or out. The step binds to `object › operation` and maps its memory to
the contract's fields; it never names a system. What stands behind the contract can therefore be
any of these, and can change without touching the process:

| Provider | Example | What the contract must say |
|---|---|---|
| `system` | the planner, used directly | request and response |
| `api` | the ERP's invoice API | request and response |
| `business-service` | a quote service with its own rules | request, response, the events it publishes |
| `data-product` | the supplier's catalogue, outside our scope | the schema of what it offers; `scope: external` |
| `human-proxy` | the technician app, which asks a person and returns the answer | `interaction: async`, the `reply` event, an SLA in business terms |

`pad.py check` resolves every mapping against the contract's schema: a mapping is the consumer's
half of the contract. A renamed field fails the check instead of failing in production. It warns when a human proxy's contract is synchronous, and when an operation is used
without a contract. On `stub` and `draft` objects these are only notes, and `todo` schemas are
allowed there.

### Versions

The model and every element in it may carry a `version`: roles, domains, systems, externals,
objects, processes, processors, and each contract and port. All use **Semantic Versioning 2.0**
(`1.4.0`, `2.0.0-rc.1`), read from the side of those who use the element:

| | Object, contract, port | Process, processor | Role, domain, system, external, model |
|---|---|---|---|
| **major** | a user breaks: a field removed or renamed, a state or command gone | a new instance behaves differently for those around it: other events, other commands | a change of responsibility or scope |
| **minor** | something added: a field, a command, an event | a step added that changes nothing outside | something added |
| **patch** | a correction: a description, a promise worded better | a correction | a correction |

An event's version is its contract's. An object's version moves with its interface; a contract may
also carry its own, where one operation changes on its own (the invoice's `issue` in the example).
Before an object is agreed (`stub`, `draft`) it is `0.x`, the first agreed version is `1.0.0`;
`pad.py check` warns where status and version disagree and notes agreed objects without a version.
In BPMN, a process's version is its `zeebe:versionTag`.

### Step or processor?

| | Step | Processor |
|---|---|---|
| Triggered by | the process: the previous step, a gateway, a wait | an object's event |
| Knows the case | yes: instance, history, memory | no: only the event and the objects it touches, by key |
| Waits, decides, escalates | yes, with a role behind it | no: same input, same output |
| Answers for it | the step's role | the owner of the object it writes to |
| Coordination | orchestration | choreography |

**The test for a lineage edge:** does someone decide, price, approve or sign, or does the result
simply follow from the input? A *decision* is carried by a step. A *derivation* is carried by a
processor, or by a step while it is still done by hand. That case is a candidate for automation,
and the views list it.

**Out of scope.** Some dependencies between objects are known but not within our reach: the
supplier's catalogue sync that changes our price list, a partner's system that fills a table.
They are processors with `scope: out` and a `party` instead of an owner. They carry their
lineage edges, are listed in the views, and are exempt from the processor rules: we cannot
promise what they do.

### One process per domain

A process is domain logic and belongs to the domain of what it is about, as in Bernd Ruecker's
rule that a workflow model is owned by the team that owns the domain. A process that does other
domains' work as its own steps grows into a "BPM monolith". Instead, domains hand a case over through
their objects: the service process approves the report; the report's `approved` event starts
finance's invoicing process; the invoice's `paid` event wakes the service process, which closes
the case. Neither process knows the other: each knows only the other domain's objects and events.

`pad.py check` warns when a process's case object belongs to another domain, and when a step is
done by a role that does not work in the process's domain.

### When a step commands several objects

A step is a unit of work. When it commands more than one object and one command is refused, it says
what happens (`consistency`):

| | Meaning | Requires |
|---|---|---|
| `atomic` | all or nothing in one transaction | one owner: a transaction cannot span owners |
| `compensated` | the commands done so far are undone (a saga inside the step) | `compensatedBy` on every command but the last |
| `retried` | each command is idempotent and retried until it succeeds | — |

In the example, matching a payment records it and marks the invoice paid; if the invoice cannot
be marked paid, the payment is released again (`payment.record` → `payment.release`).
Orchestration across steps (compensating a whole process) stays in the process model.

### One case or every case?

An awaited event normally wakes **the one case it is about**: the event's payload carries the case
key, and only that case reacts (`correlate: case`, the default). Some events are not about any one
case but matter to many: the price list changed, a service was suspended. A step awaits these with
`correlate: none`: a **broadcast**, and every case waiting at that point reacts. In the example,
each open quote is re-checked when prices change, and the customer gets it again.

A broadcast cannot tell a case who it is: what it brings must not fill the case key, and an event
of the case object itself is always correlated by the case.

### Memory or lifecycle?

If something changes an object's lifecycle, it is a **command** on that object. If only the process
needs to know it, it is **process memory**. A message from outside lands in the process first;
the process then decides whether it leads to a command. Example: the customer's reply to a quote is
recorded by the step, which sends `quote.accept`. The dunning level stays in memory.

## Rules

Where each rule is enforced: **S** the schema, **C** `pad.py check`, **—** by review only.

| # | Rule | |
|---|---|---|
| 1 | **One home per fact.** Each object has exactly one canonical port; every other port is derived and names its canonical source. | S/C |
| 2 | **Object or port?** A new object only where owner, promises or retention differ; otherwise it is a port of an existing one. | — |
| 3 | **Objects change only through their own commands**, and only the object announces its events (`emits` names the object's own events). | S/C |
| 4 | **Every exchange has a contract.** Every operation, awaited event and message a process uses has one; every mapping names fields that exist in it. | C |
| 5 | **Access is declared.** A step may use a command only if its role is in the command's `roles`; the same for processors and their owner. | C |
| 6 | **One process per domain.** A process lives in the domain of its case object, and its steps are done by that domain's roles; other domains are reached through their objects. | C |
| 7 | **Say what happens on refusal.** A step that commands several objects has a `consistency`; `atomic` only within one owner, `compensated` only with `compensatedBy`. | C |
| 8 | **Every lineage edge has exactly one carrier**; a decision is carried by a step, never by an in-scope processor. | S/C |
| 9 | **A processor decides nothing**: deterministic, idempotent by event id, no case state. It acts only on objects its owner owns and keeps only derived ports. Out-of-scope processors are exempt. | C (ownership), — (determinism) |
| 10 | **Processes hold no master data.** Memory may cache a fact (`caches` names the query of its home), never be its only home. | C (cache refs), — |
| 11 | **Memory or lifecycle**, as above. | — |
| 12 | **One key**: the process instance, the awaited events and the processors' state are keyed by the case object's key. | — |
| 13 | **Systems never talk to systems.** All integration goes through an object's contract; replacing a provider changes no step. | — |
| 14 | **Nothing personal leaves by reference.** A `summary` field must exist in the canonical port's schema and must not be `personal` or `business-confidential`. | C |
| 15 | **Nothing guessed.** What nobody has said goes to `openQuestions`; a port without system or place is reported. | C |

`pad.py check` also checks every reference across the document (roles, systems, externals,
messages and their direction, objects, states, operations, ports, steps, processors, memory keys).
It warns where a carrier does not touch the objects of its edge, where a derived port has no
`keptBy`, and where an object is used by nothing. It notes events nobody awaits, commands nobody
sends (except compensations), and steps that change master data.

## Views

`pad.py views MODEL` writes Markdown with:

- **Lineage**: objects and edges (Mermaid). Solid edges are decisions, dashed edges are derivations; ✋ marks derivations done by hand, ⛔ dependencies out of scope; dashed boxes are objects outside our scope.
- **Access and contracts**: for each object, its provider, its ports, and each operation with its interaction, roles, request and response schemas, and the steps and processors that use it.
- **Data per step**: what each step takes from outside, writes or sends, and moves in and out of memory.
- **Event mesh**: each event, who announces it, the steps that await it and the processors that consume it.
- **Responsibility**: each role with the objects it owns, the steps it does, and the processes and processors it owns.
- **Out of scope**: the dependencies we know of but cannot reach.
- **Candidates for automation**: derivations and derived ports kept by hand.

## Usage

```sh
# structure — any 2020-12 validator, e.g.
check-jsonschema --schemafile pad.schema.json model.json
# rules, references, access and contract fields (PyYAML for .yaml)
python3 pad.py check examples/field-service.yaml
# views
python3 pad.py views examples/field-service.yaml > examples/field-service.views.md
# and whether the diagram agrees with the model
python3 pad.py check examples/field-service.yaml --bpmn examples/field-service.bpmn
# the diagram on its own (env flake: bpmnlint + camunda-compat 8.10, like Camunda Modeler)
bpmnlint examples/field-service.bpmn
```

Ajv: compile with `ajv/dist/2020` and `ajv-formats`, and set `strictRequired: false` and
`allowUnionTypes: true`. Both are strict-mode style rules, not schema errors.

## Mapping to BPMN

pad and a BPMN model describe the same process from two sides and are joined by ids. Neither
generates the other.

| | Owned by pad | Owned by BPMN |
|---|---|---|
| **Data** | objects, contracts, providers, ports, systems, references, lineage, processors | — |
| **Process** | which step uses, awaits or sends what; process memory and its mappings | order, branches, loops, timers, compensation, layout |
| **Shared, joined by key** | role, external, message, step, object, event | lane, pool, message, task, data store |

**What the diagram shows: who acts, and which business data each act reads and writes.** Nothing
else of the data model is drawn:

| pad | BPMN 2.0 | Drawn |
|---|---|---|
| role | `lane`, id = role key | yes |
| external | collapsed `participant`; its messages are `messageFlow`, named after the message | yes |
| step | task, id = step id; `automated` → `serviceTask`, otherwise `userTask` | yes |
| **query** (read from outside) | `dataStoreReference` with an input association into the task, named `Object · query` (`«master»` for master data) | yes, directly **above** the task |
| **command** (written) | `dataStoreReference` with an output association from the task, named `Object · command [state]`; `dataState` = the state the object is in afterwards | yes, directly **below** the task |
| object | global `dataStore`; `itemDefinition.structureRef` = `pad:<model>#<object>` | through its references |
| awaits an object's event | message catch event, message `<object>.<event>`, correlated by the case key | yes |
| awaits an object's event with `correlate: none` | **signal** catch event, signal `<object>.<event>`: it wakes every waiting case | yes |
| awaits / sends an external message | message catch event, or `messageFlow` from the task to the pool | yes |
| awaits a schedule | timer event | yes |
| the exact operations | `extensionElements`: `pad:use`, `pad:send` | properties only |
| memory key | process variable | **no**: properties only |
| `from` / `into` | the element's input and output mappings (`zeebe:ioMapping`), field by field | **no**: properties only |
| process / case key | `process`; the case key is the messages' `correlationKey` | — |
| process `version` | the process's `zeebe:versionTag` | — |
| provider, contract, port, system | — | **no**: the diagram never shows storage, transport or who serves |
| processor, lineage | — | **no**: no case behind them; a lineage edge carried by a step can be derived from the task's reads and writes |

An object that one step reads and another writes gets **two references** to the same `dataStore`,
one for each direction, so a reference is always either a read or a write.

**Memory is modelled but not drawn.** Process variables are a modelling artefact: a reader of the
diagram does not need them, and drawing them doubled the symbols. In pad they matter all the more:
`from` and `into` are each step's interface to its contracts, and they decide whether one part of
a process can be connected to another.

- A data store is **never** filled from memory: memory reaches an object only as the request of a command.
- **Correlation**: an object's event is correlated by the case key (`request-number` in the example), unless it is awaited as a broadcast (a signal, see *One case or every case?*).
  A message from outside carries its own reference, which must already be in memory (the bank's
  payment: `invoice-number`).
- What a message brings goes **into memory** first. Whether it changes an object is then the step's decision, made through a command.

**A task may use several operations.** A step is a business act, not an atomic write: an automated
business sequence (check, price, book, create, file) is one task, and its inner order is the
implementation's, not the diagram's. So BPMN's single `operationRef` is not used. Its
`consistency` goes into `pad:consistency`.

**One pool per process, and so per domain.** The hand-over between domains is drawn as a message
flow from the task whose command raises the event to the event that starts or wakes the other
process. In Camunda that is a message named `<object>.<event>`, correlated by the receiving
process's case key, which the event's payload carries (the invoice carries the request number).

**Checks, both ways**: `pad.py check MODEL --bpmn FILE` (several `--bpmn` allowed). Neither file is
changed; a difference is reported, and its level says who has to act:

| Difference | Level | Fix in |
|---|---|---|
| a task that is no step, a step with no task (joined by id: task id = step id) | error | either; a person decides which is right |
| a task in the lane of another role than its step's | error | either |
| a message that is neither `<object>.<event>` nor an external's message, a signal that is no `<object>.<event>`, or an unknown event | error | either |
| an awaited event or message with no catching event or receive task, or a catching event that neither a step nor the process's trigger awaits | error | either |
| an end or throw event raising an object's event that no step of the process emits through a command (rule 3: only the object announces its events) | warning | either |
| a broadcast (`correlate: none`) caught as a message, or a case event caught as a signal | error | either: one case or every case reacts |
| a data store that is no object; a lane that is no role; a process not in the model | error | either |
| stores read or written, `[state]`, `pad:use`, `pad:consistency`, `zeebe:ioMapping` not as the model says | warning | the diagram: the model holds the contracts |
| an object event correlated by something other than the case key; an external's message by no memory key | warning | the diagram |
| `serviceTask` for a step done by a person, `userTask` for an automated one | warning | either |
| a step not reachable from a start event | warning | the diagram |
| a `zeebe:versionTag` other than the process's `version` | warning | the diagram |
| order, gateways, timers, layout | — | the diagram alone decides |

Errors exit with 1, so a merge or a deployment can wait until both sides agree. Lanes are joined to
roles by id (`<role>` or `…_<roleCamel>`) or by name; data stores to objects by
`itemDefinition structureRef="pad:<model>#<object>"` or by name. Processes of the model that the
file does not contain are only noted: one model may be drawn in several files.

### The example diagram

`examples/field-service.bpmn` follows these conventions and is executable on Camunda 8.10. The
user tasks reference forms (`forms/<step>`) that do not exist: Camunda 8.10 expects every user
task to name a form, and forms are outside pad. The diagram was laid out by a script from the pad
model and a short list of the control flow; since then it is kept in step by the two-way check.

## Standards it maps onto

| pad | Standard |
|---|---|
| Object, Step/Processor, Role, Edge | W3C **PROV-O**: `Entity`, `Activity`, `Agent`, `wasDerivedFrom` + `wasGeneratedBy` |
| Object, Port | **DPROD** data product, output ports |
| Contract | **ODCS** (data contract body); schemas are JSON Schema |
| Process, Step | **BPMN** |
| Event | **CloudEvents** (envelope; `contract.payload` is the data schema) |

None of these standards has the `decision | derivation` split on a lineage edge, and DPROD has no
term for commands.

## Out of scope (for now)

- **Control flow.** Branches, loops, timers and compensation belong in the process model; `steps` is only the usual order.
- **Tracking processes** (Ruecker's "track before you manage"): a process that only observes a chain of processors, and a check for chains nobody observes.
- **Quality rules and SLOs as data**: contracts reference schemas and state promises; their bodies follow ODCS.
- **Several models.** References may point to `<model>/<object>`, but they are not resolved or checked.
- **Reuse of process parts** and their connectability.

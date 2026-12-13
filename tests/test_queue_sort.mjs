import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../ui_panel.html", import.meta.url), "utf8");
const names = [
  "esc", "queueStatusLabel", "queueTaskProgressLabel", "setQueueSortOrder",
  "queueTasksForView", "setQueueView", "toggleQueueView", "clearQueueView", "cancelQueueTask", "sortedQueueTasks", "renderQueue", "toggleQueueRunHistory", "handleQueueDrop",
  "crmOrderUrl", "crmOrderLinkHtml", "crmOrderTextHtml",
];
const functions = names.map((name) => {
  let start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0, `Missing dashboard function ${name}`);
  if (source.slice(start - 6, start) === "async ") start -= 6;
  const end = source.indexOf("\n}", start) + 2;
  return source.slice(start, end);
}).join("\n");
const globals = [
  "queueVisible", "queuePayload", "queueView", "queueSortOrders", "queueExpandedTaskId", "queueDragTaskId",
].map((name) => source.match(new RegExp(`^let ${name} = .*;`, "m"))[0]).join("\n");

function dashboard() {
  const queueButtonClasses = new Map();
  const elements = {
    tabBtnQueue: {
      textContent: "Queue",
      classList: {
        toggle: (name, enabled) => queueButtonClasses.set(name, enabled),
        contains: (name) => queueButtonClasses.get(name) === true,
      },
    },
    queueList: {innerHTML: ""},
    queueSortSelect: {value: ""},
    queueViewToggle: {
      firstElementChild: {textContent: ""},
      setAttribute(name, value) { this[name] = value; },
    },
  };
  const context = vm.createContext({
    document: { getElementById: (id) => elements[id] || null },
    applyPlatformCapabilities() {},
    queueTimeText: () => "",
    conciseAutomationFailureMessage: (message) => message,
    queueRunHistoryHtml: () => "Repeat run details",
    api: () => { throw new Error("Sorting must not call the server"); },
  });
  vm.runInContext(`${globals}\n${functions}`, context);
  return { context, elements };
}

function task(id, status, minute, extra = {}) {
  return {
    id, label: id, status, activated_at: `2026-10-23T10:${minute}:00-04:00`, ...extra,
  };
}

function renderedIds(elements) {
  return Array.from(elements.queueList.innerHTML.matchAll(/data-task-id='([^']+)'/g), (match) => match[1]);
}

const tasks = [
  task("running", "running", "10"),
  task("waiting-old", "queued", "20", { position: 1 }),
  task("waiting-new", "queued", "40", { position: 2 }),
  task("scheduled", "idle", "30"),
  task("error-old", "failed", "05"),
  task("error-new", "failed", "15"),
  task("done", "completed", "00", { completed_at: "2026-10-23T12:00:00-04:00" }),
  task("canceled", "canceled", "25"),
];
const latest = ["waiting-new", "scheduled", "canceled", "waiting-old", "error-new", "running", "error-old", "done"];

test("the Queue sort control defaults to latest first and sorts by queued time", () => {
  const select = source.match(/<select\b[^>]*\bid='queueSortSelect'[\s\S]*?<\/select>/)[0];
  assert.match(source, /<label\b[^>]*for='queueSortSelect'>Sort<\/label>/);
  assert.match(select, /onchange='setQueueSortOrder\(this.value\)'/);
  assert.match(select, /<option value='latest' selected>Latest first<\/option>/);
  assert.match(select, /<option value='oldest'>Oldest first<\/option>/);
  assert.match(select, /<option value='errors'>Errors first<\/option>/);
  const { context, elements } = dashboard();
  context.renderQueue({ tasks });
  assert.equal(elements.queueSortSelect.value, "latest");
  assert.deepEqual(renderedIds(elements), latest);
});

test("Reorder batches offer View orders in every queue state including successful runs", () => {
  for (const status of ['queued', 'running', 'completed', 'failed', 'canceled']) {
    const {context,elements}=dashboard();
    context.renderQueue({tasks:[task('batch',status,'10',{task_type:'crm.reorder_batch',label:'Reorder Stock — 2 orders'})]});
    assert.match(elements.queueList.innerHTML,/View orders/);
    assert.match(elements.queueList.innerHTML,/openQueueTaskReport\('batch'\)/);
  }
});

test("changing the control immediately sorts oldest or errors first and survives refresh", () => {
  const { context, elements } = dashboard();
  const payload = { tasks, queued: tasks.filter((row) => row.status === "queued") };
  const original = structuredClone(payload);
  context.renderQueue(payload);
  context.setQueueSortOrder("oldest");
  assert.equal(elements.queueSortSelect.value, "oldest");
  assert.deepEqual(renderedIds(elements), latest.toReversed());
  context.setQueueSortOrder("errors");
  const expected = ["error-new", "error-old", ...latest.filter((id) => !id.startsWith("error-"))];
  assert.equal(elements.queueSortSelect.value, "errors");
  assert.deepEqual(renderedIds(elements), expected);
  context.renderQueue({ ...payload, tasks: tasks.toReversed() });
  assert.deepEqual(renderedIds(elements), expected);
  assert.deepEqual(payload, original, "Display sorting must preserve the server's queue order");
  context.setQueueSortOrder("unknown");
  assert.equal(elements.queueSortSelect.value, "latest");
  assert.deepEqual(renderedIds(elements), latest);
});

test("equal or unavailable timestamps keep a stable order and timezone offsets are respected", () => {
  const { context } = dashboard();
  const rows = [
    task("missing", "completed", "00", { activated_at: null }),
    task("first-tie", "completed", "00"),
    task("invalid", "completed", "00", { activated_at: "unavailable" }),
    task("second-tie", "completed", "00"),
    task("newest", "completed", "00", { activated_at: "2026-10-23T14:01:00Z" }),
  ];
  for (const mode of ["latest", "oldest", "errors"]) {
    const sorted = Array.from(context.sortedQueueTasks(rows, mode), (row) => row.id);
    const dated = mode === "oldest" ? ["first-tie", "second-tie", "newest"] : ["newest", "first-tie", "second-tie"];
    assert.deepEqual(sorted, [...dated, "missing", "invalid"]);
  }
});

test("sorting preserves task actions, queue positions, and expanded repeat history", () => {
  const { context, elements } = dashboard();
  context.renderQueue({ tasks: [
    ...tasks,
    task("repeat", "idle", "35", { queue_mode: "repeat" }),
    task("retry", "failed", "45", { retryable: true }),
  ] });
  context.toggleQueueRunHistory("repeat");
  for (const mode of ["oldest", "errors", "latest"]) {
    context.setQueueSortOrder(mode);
    const html = elements.queueList.innerHTML;
    assert.ok(html.includes("Repeat run details"));
    assert.ok(html.includes("retryAutomationQueueTask('retry', this)"));
    assert.ok(html.includes("deleteQueueTask('retry')"));
    assert.ok(html.includes("cancelQueueTask('waiting-new')"));
    assert.match(html, /#1 waiting-old/);
    assert.match(html, /#2 waiting-new/);
  }
});

test("drag reordering uses execution order regardless of the selected display sort", async () => {
  for (const mode of ["latest", "oldest", "errors"]) {
    const { context } = dashboard();
    const queued = [task("a", "queued", "10"), task("b", "queued", "20"), task("c", "queued", "30")];
    const payload = { tasks: [...queued], queued };
    context.renderQueue(payload);
    context.setQueueSortOrder(mode);
    const calls = [];
    context.api = async (url, options) => {
      calls.push({ url, body: JSON.parse(options.body) });
      return payload;
    };
    vm.runInContext("queueDragTaskId = 'c';", context);
    await context.handleQueueDrop({
      preventDefault() {}, currentTarget: { getAttribute: () => "a" },
    });
    assert.deepEqual(calls, [{ url: "/api/queue/reorder", body: { task_ids: ["c", "a", "b"], view: "manual" } }]);
    assert.deepEqual(queued.map((row) => row.id), ["a", "b", "c"]);
  }
});

test("an empty queue stays empty in every sort mode", () => {
  const { context, elements } = dashboard();
  for (const mode of ["latest", "oldest", "errors"]) {
    context.setQueueSortOrder(mode);
    assert.match(elements.queueList.innerHTML, /No queued automations yet/);
  }
});

test("one toggle switches Manual and Routine while keeping independent sorting and clearing", async () => {
  assert.match(source, /id='queueViewToggle'[^>]+onclick='toggleQueueView\(\)'/);
  const {context, elements} = dashboard();
  const payload = {tasks: [
    task("manual", "queued", "10"),
    task("routine-a", "idle", "20", {queue_mode: "routine"}),
    task("routine-b", "idle", "30", {queue_mode: "routine"}),
  ]};
  context.renderQueue(payload);
  context.setQueueSortOrder("oldest");
  assert.deepEqual(renderedIds(elements), ["manual"]);
  assert.equal(elements.queueViewToggle.firstElementChild.textContent, "Manual");
  assert.equal(elements.queueViewToggle.title, "Switch to Routine queue");
  context.toggleQueueView();
  assert.equal(elements.queueViewToggle.firstElementChild.textContent, "Routine");
  assert.equal(elements.queueViewToggle.title, "Switch to Manual queue");
  assert.equal(elements.queueSortSelect.value, "latest");
  assert.deepEqual(renderedIds(elements), ["routine-b", "routine-a"]);
  assert.match(elements.queueList.innerHTML, /deleteQueueTask\('routine-a'\)">Remove/);
  context.setQueueSortOrder("errors");
  const calls = [];
  context.setStatus = () => {};
  context.api = async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return payload;
  };
  context.confirm = () => false;
  await context.clearQueueView();
  assert.deepEqual(calls, []);
  context.confirm = message => message.includes("Routine");
  await context.clearQueueView();
  assert.deepEqual(calls, [["/api/queue/clear", {view: "routine"}]]);
  context.toggleQueueView();
  assert.equal(elements.queueViewToggle.firstElementChild.textContent, "Manual");
  assert.equal(elements.queueSortSelect.value, "oldest");
  context.toggleQueueView();
  assert.equal(elements.queueSortSelect.value, "errors");
});

test("both views can cancel a running Routine, and only Routine offers Remove", async () => {
  const {context, elements} = dashboard();
  const running = task("active-routine", "running", "15", {queue_mode: "routine"});
  const idle = task("idle-routine", "idle", "20", {queue_mode: "routine"});
  const manual = task("manual", "queued", "10");
  const payload = {tasks: [running, idle, manual], running_tasks: [running]};
  context.renderQueue(payload);
  assert.deepEqual(renderedIds(elements), ["active-routine", "manual"]);
  assert.match(elements.queueList.innerHTML, /Cancel this Routine run/);
  assert.match(elements.queueList.innerHTML, /cancelQueueTask\('active-routine'\)/);
  assert.doesNotMatch(elements.queueList.innerHTML, /deleteQueueTask\('active-routine'\)/);

  let confirmation;
  context.confirm = message => { confirmation = message; return false; };
  await context.clearQueueView();
  assert.match(confirmation, /Running Manual entries will stay in the queue/);
  assert.match(confirmation, /active Routine run will stop/);
  assert.match(confirmation, /schedule will stay active/);

  context.toggleQueueView();
  await context.clearQueueView();
  assert.match(confirmation, /Running Routine entries will stay in the queue/);
  assert.deepEqual(renderedIds(elements), ["idle-routine", "active-routine"]);
  assert.match(elements.queueList.innerHTML, /cancelQueueTask\('active-routine'\)/);
  assert.match(elements.queueList.innerHTML, /deleteQueueTask\('active-routine'\)">Remove/);

  const calls = [];
  const stopping = {...running, cancel_requested: true};
  context.api = async (url, options) => {
    calls.push([url, options.method]);
    return {...payload, tasks: [stopping, idle, manual], running_tasks: [stopping]};
  };
  context.refreshAutomationStatusesAfterQueueChange = async () => {};
  for (const view of ["manual", "routine"]) {
    context.setQueueView(view);
    context.renderQueue(payload);
    await context.cancelQueueTask(running.id);
    assert.match(elements.queueList.innerHTML, /Cancel requested/);
    assert.doesNotMatch(elements.queueList.innerHTML, /cancelQueueTask\('active-routine'\)/);
  }
  assert.deepEqual(calls, Array(2).fill(["/api/queue/active-routine/cancel", "POST"]));

  context.renderQueue({tasks: [{...running, status: "idle"}, idle, manual], running_tasks: []});
  assert.deepEqual(renderedIds(elements), ["idle-routine", "active-routine"]);
  assert.doesNotMatch(elements.queueList.innerHTML, /cancelQueueTask\('active-routine'\)/);
  context.toggleQueueView();
  assert.deepEqual(renderedIds(elements), ["manual"]);
});

test("the Queue button counts active Manual entries in either view", () => {
  const {context, elements} = dashboard();
  const routines = ["running", "queued", "idle"].map((status) =>
    task(`routine-${status}`, status, "15", {queue_mode: "routine"}));
  const manual = [
    task("manual-running", "running", "10"),
    task("manual-queued", "queued", "10"),
    task("manual-scheduled", "idle", "10", {queue_mode: "scheduled"}),
    task("manual-repeat", "idle", "10", {queue_mode: "repeat"}),
  ];
  const finished = tasks.filter((row) => ["completed", "failed", "canceled"].includes(row.status));
  const button = elements.tabBtnQueue;
  const render = (rows) => context.renderQueue({
    tasks: rows,
    queued_count: rows.filter((row) => row.status === "queued").length,
    running_count: rows.filter((row) => row.status === "running").length,
    idle_count: rows.filter((row) => row.status === "idle").length,
  });
  for (const view of ["manual", "routine"]) {
    context.setQueueView(view);
    render([...routines, ...manual, ...finished]);
    assert.equal(button.textContent, "Queue (4)");
    assert.equal(button.classList.contains("has-items"), true);
    render([...routines, ...finished]);
    assert.equal(button.textContent, "Queue");
    assert.equal(button.classList.contains("has-items"), false);
  }
});

const config = document.querySelector("#settings");
if (config) {
  const mode = config.elements.asr_mode;
  const updateMode = () =>
    document.querySelectorAll("[data-mode]").forEach((el) => {
      el.hidden = el.dataset.mode !== mode.value;
    });
  updateMode();
  mode.addEventListener("change", updateMode);
  const csrfBody = () => new URLSearchParams({ csrf: config.elements.csrf.value });
  const sectionActions = ".test, #load-models, #model-picker select";

  async function postForm(path, body) {
    const response = await fetch(path, { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.message || "请求失败，请刷新页面后重试。");
    return data;
  }

  async function saveGroup(section) {
    const body = csrfBody();
    body.set("group", section.dataset.settingsGroup);
    for (const field of section.querySelectorAll("input[name], select[name]")) {
      if (!field.disabled && (field.type !== "checkbox" || field.checked)) {
        body.set(field.name, field.value);
      }
    }
    const { saved } = await postForm("/settings", body);
    for (const [name, present] of Object.entries(saved)) {
      const secret = config.elements[name];
      const clear = config.elements["clear_" + name];
      if (body.has(name) && secret.value === body.get(name)) secret.value = "";
      secret.placeholder = present ? "已保存，留空沿用" : "待填写";
      if (clear.checked === body.has(clear.name)) clear.checked = false;
      clear.closest("label").hidden = !present;
    }
  }

  async function saveAndRun(section, output, run) {
    if (section.dataset.busy) return;
    section.dataset.busy = "true";
    const actions = section.querySelectorAll(sectionActions);
    actions.forEach((action) => { action.disabled = true; });
    output.textContent = "正在保存设置…";
    let saved = false;
    try {
      await saveGroup(section);
      saved = true;
      output.textContent = "已保存，正在执行…";
      const message = await run();
      if (message) output.textContent = "已保存 · " + message;
    } catch (error) {
      output.textContent = (saved ? "已保存 · " : "保存失败 · ") + error.message;
    } finally {
      delete section.dataset.busy;
      actions.forEach((action) => { action.disabled = false; });
    }
  }

  const apiFields = document.querySelector("#model-api-fields");
  const model = config.elements.model;
  const provider = config.elements.provider;
  const loadModels = document.querySelector("#load-models");
  const modelSection = loadModels.closest("[data-settings-group]");
  const picker = document.querySelector("#model-picker");
  const choices = picker.querySelector("select");
  const modelsResult = document.querySelector("#result-models");
  const modelConnection = ["provider", "base_url", "api_key", "clear_api_key"];
  let modelRequest = 0;
  const resetModels = () => {
    modelRequest++;
    const local = provider.value === "codex_cli";
    apiFields.hidden = local;
    apiFields.querySelectorAll("input").forEach((el) => { el.disabled = local; });
    model.placeholder = local ? "留空使用 Codex 默认模型" : "填写服务商提供的模型 ID";
    picker.hidden = true;
    choices.replaceChildren();
    modelsResult.textContent = "";
  };

  function showModels(models) {
    if (!models.length) return;
    const local = provider.value === "codex_cli";
    choices.replaceChildren(new Option(local ? "使用 Codex 默认模型" : "请选择模型", ""));
    for (const id of models) choices.add(new Option(id, id));
    if (local && model.value && !models.includes(model.value)) choices.add(new Option(model.value, model.value));
    choices.value = local || models.includes(model.value) ? model.value : "";
    picker.hidden = false;
  }

  async function readModels(body, request) {
    const { models, message } = await postForm("/test/models", body);
    if (request !== modelRequest) return "";
    showModels(models);
    return message;
  }

  async function previewLocalModels() {
    const request = modelRequest;
    const body = csrfBody();
    body.set("provider", "codex_cli");
    modelsResult.textContent = "正在读取模型列表…";
    try {
      const message = await readModels(body, request);
      if (message) modelsResult.textContent = message;
    } catch (error) {
      if (request === modelRequest) modelsResult.textContent = error.message;
    }
  }

  choices.addEventListener("change", () => {
    if (!choices.value && provider.value !== "codex_cli") return;
    model.value = choices.value;
    saveAndRun(modelSection, modelsResult, () => "模型已更新");
  });
  loadModels.addEventListener("click", () => {
    const request = ++modelRequest;
    saveAndRun(modelSection, modelsResult, () => readModels(csrfBody(), request));
  });
  config.addEventListener("input", (event) => {
    if (!modelConnection.includes(event.target.name)) return;
    resetModels();
    if (event.target === provider && provider.value === "codex_cli") previewLocalModels();
  });
  resetModels();
  if (provider.value === "codex_cli") previewLocalModels();

  const douyinAction = document.querySelector("#douyin-action");
  douyinAction.addEventListener("click", async () => {
    const testing = douyinAction.dataset.action === "test";
    const output = document.querySelector("#result-douyin");
    douyinAction.disabled = true;
    output.textContent = testing
      ? "正在测试收藏读取…"
      : "请在抖音官方窗口完成手机号验证，然后打开收藏页…";
    try {
      const path = testing ? "/test/source" : "/settings/douyin/connect";
      const { message } = await postForm(path, csrfBody());
      if (!testing) {
        const cookie = config.elements.cookie;
        const clear = config.elements.clear_cookie;
        cookie.value = "";
        cookie.placeholder = "已保存，留空沿用";
        clear.checked = false;
        clear.closest("label").hidden = false;
        douyinAction.dataset.action = "test";
        douyinAction.textContent = "测试收藏读取";
      }
      output.textContent = message;
    } catch (error) {
      if (testing) {
        douyinAction.dataset.action = "login";
        douyinAction.textContent = "重新登录";
      }
      output.textContent = testing ? "测试失败，请重新登录。 " + error.message : error.message;
    } finally {
      douyinAction.disabled = false;
    }
  });

  config.querySelectorAll(".test").forEach((button) => {
    button.addEventListener("click", () => {
      const kind = button.dataset.kind;
      const out = document.querySelector("#result-" + kind);
      const section = button.closest("[data-settings-group]");
      saveAndRun(section, out, async () => {
        const { message } = await postForm("/test/" + kind, csrfBody());
        return message;
      });
    });
  });
}
const notificationMenu = document.querySelector(".notification-menu");
if (notificationMenu) {
  document.addEventListener("click", (event) => {
    if (!event.composedPath().includes(notificationMenu)) notificationMenu.open = false;
  });
  notificationMenu.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && notificationMenu.open) {
      notificationMenu.open = false;
      notificationMenu.querySelector("summary").focus();
    }
  });
}

const range = document.querySelector(".range-picker");
if (range) {
  const form = range.closest("form");
  const { start, end, time } = form.elements;
  const summary = range.querySelector("summary");
  const display = range.querySelector("#range-display");
  const labels = range.querySelector(".calendar-labels");
  const months = range.querySelector(".calendar-months");
  const today = range.dataset.today;
  const daysOfWeek = ["一", "二", "三", "四", "五", "六", "日"];
  const formatDate = (date) => date.toISOString().slice(0, 10);
  const atDate = (value) => new Date(value + "T00:00:00Z");
  const firstOfMonth = (value) => atDate(value.slice(0, 7) + "-01");
  let shownMonth = firstOfMonth(start.value || end.value || today);
  range.querySelector(".range-calendar").hidden = false;
  range.querySelector(".range-presets").hidden = false;

  function drawCalendar() {
    labels.replaceChildren();
    months.replaceChildren();
    for (let offset = 0; offset < 2; offset++) {
      const month = new Date(shownMonth);
      month.setUTCMonth(month.getUTCMonth() + offset);
      const label = document.createElement("span");
      label.textContent = month.getUTCFullYear() + " 年 " + (month.getUTCMonth() + 1) + " 月";
      labels.append(label);

      const grid = document.createElement("div");
      grid.className = "calendar-grid";
      for (const name of daysOfWeek) {
        const weekday = document.createElement("span");
        weekday.className = "calendar-weekday";
        weekday.textContent = name;
        grid.append(weekday);
      }

      const day = new Date(month);
      const leading = (month.getUTCDay() + 6) % 7;
      for (let i = 0; i < leading; i++) grid.append(document.createElement("span"));
      while (day.getUTCMonth() === month.getUTCMonth()) {
        const date = formatDate(day);
        const button = document.createElement("button");
        const selected = date === start.value || date === end.value;
        button.type = "button";
        button.dataset.date = date;
        button.textContent = day.getUTCDate();
        button.setAttribute("aria-label", date);
        button.setAttribute("aria-pressed", String(selected));
        if (start.value && end.value && date >= start.value && date <= end.value) {
          button.classList.add("in-range");
        }
        if (date === today) button.setAttribute("aria-current", "date");
        grid.append(button);
        day.setUTCDate(day.getUTCDate() + 1);
      }
      months.append(grid);
    }
  }

  function updateRange(dateChanged = false) {
    if (dateChanged && (start.value || end.value)) time.value = "";
    display.textContent = start.value || end.value
      ? (start.value || "不限起始") + " 至 " + (end.value || "不限结束")
      : "开始日期  至  结束日期";
    drawCalendar();
  }

  range.addEventListener("toggle", () => {
    if (range.open) updateRange();
  });
  range.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.month) {
      shownMonth.setUTCMonth(shownMonth.getUTCMonth() + Number(button.dataset.month));
      drawCalendar();
    } else if (button.dataset.date) {
      const date = button.dataset.date;
      if (start.value && !end.value) {
        [start.value, end.value] = [start.value, date].sort();
      } else {
        start.value = date;
        end.value = "";
      }
      updateRange(true);
      months.querySelector('[data-date="' + date + '"]')?.focus();
    } else if (button.hasAttribute("data-days")) {
      const preset = button.dataset.days;
      if (preset === "") {
        start.value = "";
        end.value = "";
      } else {
        const first = atDate(today);
        first.setUTCDate(first.getUTCDate() - (preset === "0" ? 1 : Number(preset) - 1));
        start.value = formatDate(first);
        end.value = preset === "0" ? start.value : today;
        shownMonth = firstOfMonth(start.value);
      }
      updateRange(true);
    }
  });
  for (const input of [start, end]) {
    input.addEventListener("change", () => {
      if (input.value) shownMonth = firstOfMonth(input.value);
      updateRange(true);
    });
  }
  time.addEventListener("change", () => {
    if (time.value === "unknown") {
      start.value = "";
      end.value = "";
      updateRange();
    }
  });
  document.addEventListener("click", (event) => {
    if (range.open && !event.composedPath().includes(range)) range.open = false;
  });
  range.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && range.open) {
      range.open = false;
      summary.focus();
    }
  });
}
const run = document.querySelector("#run");
if (run?.dataset.state === "running") {
  const timer = setInterval(async () => {
    try {
      const response = await fetch("/status");
      const { run: latest } = await response.json();
      if (latest?.state !== "running") {
        clearInterval(timer);
        location.reload();
      } else run.querySelector("[data-run-message]").textContent = latest.message;
    } catch {
      /* Retry on the next poll. */
    }
  }, 2500);
}
document.querySelectorAll("form.linked").forEach((form) => {
  form.addEventListener("submit", () => {
    window.addEventListener("focus", () => location.reload(), { once: true });
  });
});

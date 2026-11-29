const config = document.querySelector("#settings");
if (config) {
  const mode = config.elements.asr_mode;
  const updateMode = () =>
    document.querySelectorAll("[data-mode]").forEach((el) => {
      el.hidden = el.dataset.mode !== mode.value;
    });
  updateMode();
  mode.addEventListener("change", updateMode);
  let edited = false;
  config.addEventListener("input", () => {
    edited = true;
  });
  config.querySelectorAll(".test").forEach((button) => {
    button.addEventListener("click", async () => {
      const kind = button.dataset.kind;
      const out = document.querySelector("#result-" + kind);
      if (edited) {
        out.textContent = "请先保存修改，再测试已保存的配置。";
        return;
      }
      button.disabled = true;
      out.textContent = "测试中…";
      try {
        const res = await fetch("/test/" + kind, {
          method: "POST",
          body: new URLSearchParams({ csrf: config.elements.csrf.value }),
        });
        out.textContent = (await res.json()).message;
      } catch {
        out.textContent = "测试未完成，请检查本地服务。";
      }
      button.disabled = false;
    });
  });
}
document.querySelectorAll("form.filters").forEach((form) => {
  form.addEventListener("formdata", (e) => {
    const fallback = form.querySelector("[data-fallback]");
    if (fallback && !e.formData.get("day"))
      e.formData.set("day", fallback.value);
  });
});
const run = document.querySelector("#run");
if (run?.dataset.state === "running") {
  const timer = setInterval(async () => {
    try {
      const response = await fetch("/status");
      const { run: latest } = await response.json();
      if (latest?.state !== "running") {
        clearInterval(timer);
        location.reload();
      } else run.querySelector("span").textContent = latest.message;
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

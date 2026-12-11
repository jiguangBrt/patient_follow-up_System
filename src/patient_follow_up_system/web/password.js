(() => {
  function bind(input, button, label = "密码") {
    if (!input || !button) return;
    button.type = "button";
    button.setAttribute("aria-controls", input.id);
    const render = visible => {
      input.type = visible ? "text" : "password";
      button.setAttribute("aria-label", `${visible ? "隐藏" : "显示"}${label}`);
      button.setAttribute("aria-pressed", String(visible));
      if (!button.querySelector?.("svg")) button.textContent = visible ? "隐藏密码" : "显示密码";
    };
    button.onclick = () => render(input.type === "password");
    render(input.type === "text");
    return () => render(false);
  }

  function dialog(title, includeCurrent) {
    const element = document.createElement("dialog");
    element.className = "team-dialog";
    const heading = document.createElement("h2");
    heading.textContent = title;
    const form = document.createElement("form");
    form.className = "password-dialog-form";
    const error = document.createElement("p");
    error.className = "status error hidden";
    error.setAttribute("role", "alert");
    const fields = {};
    const definitions = [
      ...(includeCurrent ? [["current", "当前密码", "current-password"]] : []),
      ["next", "新密码", "new-password"],
      ["confirm", "确认新密码", "new-password"],
    ];
    definitions.forEach(([key, text, autocomplete]) => {
      const label = document.createElement("label");
      label.textContent = text;
      const input = document.createElement("input");
      input.type = "password";
      input.required = true;
      input.minLength = key === "current" ? 1 : 8;
      input.maxLength = 128;
      input.autocomplete = autocomplete;
      const toggle = document.createElement("button");
      toggle.className = "secondary";
      bind(input, toggle, text);
      label.append(input, toggle);
      form.append(label);
      fields[key] = input;
    });
    const actions = document.createElement("div");
    actions.className = "password-dialog-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "secondary";
    cancel.textContent = "取消";
    cancel.onclick = () => element.close();
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.textContent = "确认";
    actions.append(cancel, submit);
    form.append(error, actions);
    element.append(heading, form);
    document.body.append(element);
    element.onclose = () => element.remove();
    return {element, form, fields, error, submit};
  }

  async function request(token, path, body) {
    const response = await AppPaths.fetch(path, {
      method: "POST",
      headers: {"Content-Type": "application/json", Authorization: `Bearer ${token}`},
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "密码操作失败，请检查输入。");
    return data;
  }

  function change(token, role) {
    const view = dialog("修改本人密码", true);
    view.element.showModal();
    view.form.onsubmit = async event => {
      event.preventDefault();
      view.error.classList.add("hidden");
      if (view.fields.next.value !== view.fields.confirm.value) {
        view.error.textContent = "两次输入的新密码不一致。";
        view.error.classList.remove("hidden");
        return;
      }
      view.submit.disabled = true;
      try {
        await request(token, "/auth/password", {
          current_password: view.fields.current.value,
          new_password: view.fields.next.value,
        });
        view.element.close();
        AppSession.logout(role);
      } catch (error) {
        view.error.textContent = error.message;
        view.error.classList.remove("hidden");
        view.submit.disabled = false;
      }
    };
  }

  function reset({token, path, name, onSuccess}) {
    const view = dialog(`重置${name}的密码`, false);
    view.element.showModal();
    view.form.onsubmit = async event => {
      event.preventDefault();
      view.error.classList.add("hidden");
      if (view.fields.next.value !== view.fields.confirm.value) {
        view.error.textContent = "两次输入的新密码不一致。";
        view.error.classList.remove("hidden");
        return;
      }
      view.submit.disabled = true;
      try {
        await request(token, path, {password: view.fields.next.value});
        view.element.close();
        onSuccess?.();
      } catch (error) {
        view.error.textContent = error.message;
        view.error.classList.remove("hidden");
        view.submit.disabled = false;
      }
    };
  }

  window.AppPassword = {bind, change, reset};
})();

document.addEventListener("DOMContentLoaded", () => {
  const btn = document.getElementById("wx-open-chat");
  const mount = document.getElementById("wx-chat-mount");
  if (!btn || !mount) return;

  let loaded = false;

  btn.addEventListener("click", async () => {
    if (!loaded) {
      const res = await fetch(btn.dataset.chatUrl, { credentials: "same-origin" });
      if (!res.ok) return;
      mount.innerHTML = await res.text();
      loaded = true;
    }

    const root = mount.querySelector("#wx-chat");
    const drawer = mount.querySelector(".wx-drawer");
    if (root && drawer) {
      root.classList.add("is-open");
      drawer.hidden = false;
      mount.querySelector('.wx-bar input[name="message"]')?.focus();
    }
  });
});
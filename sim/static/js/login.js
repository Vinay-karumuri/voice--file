(function () {
  "use strict";

  const ROLE_COPY = {
    user: {
      badge: "User Portal",
      title: "User Login",
      subtitle: "Sign in as a Field Sales Representative to log visits, upload audio, and draft follow-ups.",
      btn: "Sign in as User",
      permTitle: "User Portal Access",
      perms: [
        "Record & upload voice notes, run AI extraction",
        "Browse master clients & test customer matching",
        "Log & update visits, draft EN/TE follow-up messages",
      ],
    },
    admin: {
      badge: "Admin Portal",
      title: "Admin Login",
      subtitle: "Sign in as an Administrator to manage user accounts, client corrections, and all visit records.",
      btn: "Sign in as Admin",
      permTitle: "Admin Portal Privileges",
      perms: [
        "Full access to User workflows & analytics",
        "Edit or revert manual master client corrections",
        "Delete visits/drafts & manage User / Admin accounts",
      ],
    },
  };

  const tabs = Array.from(document.querySelectorAll(".role-tab"));
  const roleInput = document.getElementById("selectedRole");
  const roleBadge = document.getElementById("roleBadge");
  const formTitle = document.getElementById("formTitle");
  const formSubtitle = document.getElementById("formSubtitle");
  const submitBtn = document.getElementById("submitBtn");
  const submitBtnText = document.getElementById("submitBtnText");
  const permTitle = document.getElementById("permTitle");
  const permList = document.getElementById("permList");
  const errorBox = document.getElementById("loginError");
  const form = document.getElementById("loginForm");
  const pwInput = document.getElementById("passwordInput");
  const togglePwBtn = document.getElementById("togglePwBtn");

  function setRole(role) {
    const valid = role === "admin" ? "admin" : "user";
    const info = ROLE_COPY[valid];
    roleInput.value = valid;

    tabs.forEach((tab) => {
      const active = tab.dataset.role === valid;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });

    roleBadge.className = `role-badge ${valid}`;
    roleBadge.textContent = info.badge;
    formTitle.textContent = info.title;
    formSubtitle.textContent = info.subtitle;
    submitBtn.className = `submit-btn ${valid}`;
    submitBtnText.textContent = info.btn;
    permTitle.textContent = info.permTitle;
    permList.innerHTML = info.perms.map((p) => `<li>${p}</li>`).join("");
    errorBox.classList.add("hidden");
  }

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => setRole(tab.dataset.role));
  });

  togglePwBtn.addEventListener("click", () => {
    const isPw = pwInput.type === "password";
    pwInput.type = isPw ? "text" : "password";
    togglePwBtn.setAttribute("aria-label", isPw ? "Hide password" : "Show password");
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errorBox.classList.add("hidden");
    const username = document.getElementById("usernameInput").value.trim();
    const password = pwInput.value;
    const role = roleInput.value;
    const remember = document.getElementById("rememberCheckbox").checked;

    submitBtn.disabled = true;
    submitBtnText.textContent = "Signing in...";

    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password, role, remember }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        errorBox.textContent = data.error || "Sign in failed. Please check your credentials.";
        errorBox.classList.remove("hidden");
        submitBtn.disabled = false;
        submitBtnText.textContent = ROLE_COPY[role].btn;
        return;
      }
      window.location.href = data.redirect || "/";
    } catch {
      errorBox.textContent = "Unable to reach the server. Please make sure Flask is running.";
      errorBox.classList.remove("hidden");
      submitBtn.disabled = false;
      submitBtnText.textContent = ROLE_COPY[role].btn;
    }
  });

  setRole(document.body.dataset.initialRole || "user");
})();

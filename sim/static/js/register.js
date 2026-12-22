(function () {
  "use strict";

  const form = document.getElementById("registerForm");
  const fullNameInput = document.getElementById("fullNameInput");
  const usernameInput = document.getElementById("usernameInput");
  const pwInput = document.getElementById("passwordInput");
  const confirmInput = document.getElementById("confirmPasswordInput");
  const togglePwBtn = document.getElementById("togglePwBtn");
  const strengthBar = document.getElementById("pwStrengthBar");
  const strengthLabel = document.getElementById("pwStrengthLabel");
  const errBox = document.getElementById("registerError");
  const okBox = document.getElementById("registerSuccess");
  const submitBtn = document.getElementById("registerBtn");
  const submitText = document.getElementById("registerBtnText");

  togglePwBtn.addEventListener("click", () => {
    const isPw = pwInput.type === "password";
    pwInput.type = isPw ? "text" : "password";
    confirmInput.type = isPw ? "text" : "password";
    togglePwBtn.setAttribute("aria-label", isPw ? "Hide password" : "Show password");
  });

  pwInput.addEventListener("input", () => {
    const v = pwInput.value;
    if (!v) {
      strengthBar.style.width = "0%";
      strengthLabel.textContent = "";
      return;
    }
    let score = 0;
    if (v.length >= 6) score += 1;
    if (v.length >= 10) score += 1;
    if (/[A-Z]/.test(v) && /[a-z]/.test(v)) score += 1;
    if (/[0-9]/.test(v)) score += 1;
    if (/[^A-Za-z0-9]/.test(v)) score += 1;

    if (score <= 1) {
      strengthBar.style.width = "28%";
      strengthBar.style.background = "#e11d48";
      strengthLabel.textContent = "Weak";
      strengthLabel.style.color = "#e11d48";
    } else if (score <= 3) {
      strengthBar.style.width = "64%";
      strengthBar.style.background = "#f59e0b";
      strengthLabel.textContent = "Fair";
      strengthLabel.style.color = "#b45309";
    } else {
      strengthBar.style.width = "100%";
      strengthBar.style.background = "#10b981";
      strengthLabel.textContent = "Strong";
      strengthLabel.style.color = "#047857";
    }
  });

  function showError(msg) {
    okBox.classList.add("hidden");
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errBox.classList.add("hidden");
    okBox.classList.add("hidden");

    const full_name = fullNameInput.value.trim();
    const username = usernameInput.value.trim().toLowerCase();
    const password = pwInput.value;
    const confirm_password = confirmInput.value;

    if (password !== confirm_password) {
      showError("Passwords do not match. Please re-enter them carefully.");
      return;
    }

    submitBtn.disabled = true;
    submitText.textContent = "Creating Account...";

    try {
      const resp = await fetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ full_name, username, password, confirm_password }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        showError(data.error || "Could not create account. Please try again.");
        submitBtn.disabled = false;
        submitText.textContent = "Create User Account";
        return;
      }

      okBox.textContent = data.message || "Account created! Redirecting to login...";
      okBox.classList.remove("hidden");
      form.reset();
      strengthBar.style.width = "0%";
      strengthLabel.textContent = "";

      setTimeout(() => {
        window.location.href = data.redirect || "/login?role=user&registered=1";
      }, 900);
    } catch {
      showError("Unable to reach the server. Please make sure Flask is running.");
      submitBtn.disabled = false;
      submitText.textContent = "Create User Account";
    }
  });
})();

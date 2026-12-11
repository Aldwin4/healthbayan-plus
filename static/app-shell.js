(function () {
  "use strict";

  function ready(fn) {
    if (document.readyState !== "loading") {
      fn();
    } else {
      document.addEventListener("DOMContentLoaded", fn);
    }
  }

  function buildLink(label, href, active) {
    var a = document.createElement("a");
    a.className = "app-sidebar-link" + (active ? " is-active" : "");
    a.href = href;
    if (active) a.setAttribute("aria-current", "page");
    var dot = document.createElement("span");
    dot.className = "app-sidebar-dot";
    dot.setAttribute("aria-hidden", "true");
    a.appendChild(dot);
    a.appendChild(document.createTextNode(label));
    return a;
  }

  function isActive(href) {
    var path = href.split("#")[0];
    if (!path) return false;
    var here = window.location.pathname.replace(/\/+$/, "") || "/";
    if (path === "/homepage" || path === "/admin/homepage") return here === path;
    return here === path || here.indexOf(path + "/") === 0;
  }

  function buildToggle() {
    var button = document.createElement("button");
    button.type = "button";
    button.id = "sidebarToggleBtn";
    button.className = "nav-toggle-btn";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "appSidebar");
    button.setAttribute("aria-label", "Open navigation menu");
    for (var i = 0; i < 3; i++) {
      var line = document.createElement("span");
      line.className = "nav-toggle-line";
      line.setAttribute("aria-hidden", "true");
      button.appendChild(line);
    }
    return button;
  }

  function initSupervisedChat(isAdmin) {
    if (document.getElementById("hbChatFab")) return;

    var STORAGE_KEY = "hb_supervised_chat_v1";
    var state = { messages: [], patientId: "" };
    var patientsById = {};
    var sending = false;

    try {
      var savedRaw = window.sessionStorage.getItem(STORAGE_KEY);
      if (savedRaw) {
        var saved = JSON.parse(savedRaw);
        if (saved && Array.isArray(saved.messages)) {
          state.messages = saved.messages.filter(function (m) {
            return (
              m &&
              typeof m.content === "string" &&
              m.content.trim() &&
              (m.role === "user" || m.role === "assistant")
            );
          });
        }
        if (saved && saved.patientId != null) {
          state.patientId = String(saved.patientId);
        }
      }
    } catch (err) {
      state = { messages: [], patientId: "" };
    }

    function persist() {
      try {
        window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
      } catch (err) {}
    }

    function escapeHtml(value) {
      return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function formatText(value) {
      var safe = escapeHtml(value || "").trim();
      safe = safe.replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
      safe = safe.replace(/\n/g, "<br>");
      return safe;
    }

    function categoryLabel(value) {
      var key = String(value || "").toLowerCase();
      if (key === "child") return "Child";
      if (key === "maternal") return "Maternal";
      if (key === "elderly") return "Elderly";
      if (key === "adult") return "Adult";
      return key ? key.charAt(0).toUpperCase() + key.slice(1) : "Unknown";
    }

    function mount() {
      if (document.getElementById("hbChatFab")) return;

      var fab = document.createElement("button");
      fab.type = "button";
      fab.id = "hbChatFab";
      fab.className = "hb-chat-fab";
      fab.setAttribute("aria-controls", "hbChatPanel");
      fab.setAttribute("aria-expanded", "false");
      fab.setAttribute("aria-label", "Open supervised AI chat");
      fab.innerHTML =
        '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-6.6L9 21.4V17H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm2 4v2h12V7H6zm0 4v2h8v-2H6z"/></svg>';

      var panel = document.createElement("section");
      panel.id = "hbChatPanel";
      panel.className = "hb-chat-panel";
      panel.setAttribute("role", "dialog");
      panel.setAttribute("aria-label", "Supervised AI chat");
      panel.hidden = true;
      panel.innerHTML =
        '<div class="hb-chat-head">' +
        '<div class="hb-chat-head-title"><strong>Supervised AI Chat</strong><span>BHW screening assistant</span></div>' +
        '<div class="hb-chat-head-actions">' +
        '<button type="button" class="hb-chat-icon-btn" id="hbChatReset" aria-label="Start new conversation" title="New conversation">&#8634;</button>' +
        '<button type="button" class="hb-chat-icon-btn" id="hbChatClose" aria-label="Close chat" title="Close">&#215;</button>' +
        "</div>" +
        "</div>" +
        '<div class="hb-chat-patient">' +
        '<label for="hbChatPatient">Patient context</label>' +
        '<select id="hbChatPatient"><option value="">No patient selected</option></select>' +
        '<p class="hb-chat-patient-meta" id="hbChatPatientMeta">Select a patient to include age, category, and latest vitals.</p>' +
        "</div>" +
        '<div class="hb-chat-messages" id="hbChatMessages" role="log" aria-live="polite"></div>' +
        '<div class="hb-chat-compose">' +
        '<textarea id="hbChatInput" rows="1" placeholder="Ask a screening question..."></textarea>' +
        '<button type="button" class="hb-chat-send" id="hbChatSend">Send</button>' +
        "</div>" +
        '<p class="hb-chat-disclaimer">AI support only. The BHW remains responsible for clinical decisions.</p>';

      document.body.appendChild(panel);
      document.body.appendChild(fab);

      var messagesEl = panel.querySelector("#hbChatMessages");
      var patientSelect = panel.querySelector("#hbChatPatient");
      var patientMeta = panel.querySelector("#hbChatPatientMeta");
      var input = panel.querySelector("#hbChatInput");
      var sendBtn = panel.querySelector("#hbChatSend");
      var resetBtn = panel.querySelector("#hbChatReset");
      var closeBtn = panel.querySelector("#hbChatClose");

      function scrollToBottom() {
        messagesEl.scrollTop = messagesEl.scrollHeight;
      }

      function updatePatientMeta() {
        var selected = patientsById[patientSelect.value];
        if (!selected) {
          patientMeta.textContent =
            "Select a patient to include age, category, and latest vitals.";
          return;
        }
        var bits = [];
        if (selected.age !== null && selected.age !== undefined && selected.age !== "") {
          bits.push("Age " + selected.age);
        }
        bits.push(categoryLabel(selected.patient_category));
        if (selected.sex) bits.push(selected.sex);
        patientMeta.textContent = "Context: " + bits.join(" \u2022 ");
      }

      function renderMessages() {
        messagesEl.innerHTML = "";
        if (!state.messages.length) {
          var intro = document.createElement("div");
          intro.className = "hb-chat-msg hb-chat-msg--system";
          intro.textContent =
            "Supervised screening assistant. Select a patient for vitals-aware guidance. The BHW remains responsible for all clinical decisions.";
          messagesEl.appendChild(intro);
          return;
        }
        state.messages.forEach(function (message) {
          var bubble = document.createElement("div");
          bubble.className =
            "hb-chat-msg " +
            (message.role === "assistant"
              ? "hb-chat-msg--assistant"
              : "hb-chat-msg--user");
          bubble.innerHTML = formatText(message.content);
          messagesEl.appendChild(bubble);
        });
        scrollToBottom();
      }

      function setOpen(open) {
        panel.hidden = !open;
        fab.setAttribute("aria-expanded", String(open));
        if (open) {
          input.focus();
          scrollToBottom();
        }
      }

      function sendMessage() {
        var text = input.value.trim();
        if (!text || sending) return;
        state.messages.push({ role: "user", content: text });
        state.messages = state.messages.slice(-20);
        input.value = "";
        persist();
        renderMessages();

        sending = true;
        sendBtn.disabled = true;
        var typing = document.createElement("div");
        typing.className = "hb-chat-typing";
        typing.textContent = "Thinking...";
        messagesEl.appendChild(typing);
        scrollToBottom();

        fetch("/api/ai/supervised-chat", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            messages: state.messages,
            patient_id: state.patientId || null,
          }),
        })
          .then(function (res) {
            return res.json().then(function (data) {
              return { ok: res.ok, status: res.status, data: data };
            });
          })
          .then(function (result) {
            sending = false;
            sendBtn.disabled = false;
            if (typing.parentNode) typing.parentNode.removeChild(typing);
            if (result.status === 401) {
              window.location.href = isAdmin ? "/admin/login" : "/user/login";
              return;
            }
            if (!result.ok || !result.data || result.data.status !== "ok") {
              var errorEl = document.createElement("div");
              errorEl.className = "hb-chat-msg hb-chat-msg--system";
              errorEl.textContent =
                (result.data && result.data.message) ||
                "Could not get a reply. Please try again.";
              messagesEl.appendChild(errorEl);
              scrollToBottom();
              return;
            }
            state.messages.push({
              role: "assistant",
              content: result.data.reply || "",
            });
            state.messages = state.messages.slice(-20);
            persist();
            renderMessages();
          })
          .catch(function () {
            sending = false;
            sendBtn.disabled = false;
            if (typing.parentNode) typing.parentNode.removeChild(typing);
            var errorEl = document.createElement("div");
            errorEl.className = "hb-chat-msg hb-chat-msg--system";
            errorEl.textContent = "Network error. Please try again.";
            messagesEl.appendChild(errorEl);
            scrollToBottom();
          });
      }

      function loadPatients() {
        var url = isAdmin
          ? "/api/admin/patients?limit=200"
          : "/api/bhw/patients?limit=200";
        fetch(url, { credentials: "same-origin" })
          .then(function (res) {
            return res.ok ? res.json() : null;
          })
          .then(function (data) {
            if (!data || data.status !== "ok" || !Array.isArray(data.patients)) {
              return;
            }
            data.patients.forEach(function (patient) {
              var id = String(patient.id);
              patientsById[id] = patient;
              var option = document.createElement("option");
              option.value = id;
              var name =
                [patient.first_name, patient.last_name]
                  .filter(Boolean)
                  .join(" ") || "Patient #" + id;
              var label = name + " \u2014 " + categoryLabel(patient.patient_category);
              if (patient.age !== null && patient.age !== undefined && patient.age !== "") {
                label += " \u2022 " + patient.age + " y/o";
              }
              option.textContent = label;
              patientSelect.appendChild(option);
            });
            if (state.patientId && patientsById[state.patientId]) {
              patientSelect.value = state.patientId;
            } else if (state.patientId) {
              state.patientId = "";
              persist();
            }
            updatePatientMeta();
          })
          .catch(function () {});
      }

      fab.addEventListener("click", function () {
        setOpen(panel.hidden);
      });
      closeBtn.addEventListener("click", function () {
        setOpen(false);
      });
      resetBtn.addEventListener("click", function () {
        state.messages = [];
        persist();
        renderMessages();
        input.focus();
      });
      patientSelect.addEventListener("change", function () {
        state.patientId = patientSelect.value;
        persist();
        updatePatientMeta();
      });
      sendBtn.addEventListener("click", sendMessage);
      input.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          sendMessage();
        }
      });
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !panel.hidden) setOpen(false);
      });

      renderMessages();
      loadPatients();
    }

    fetch("/api/auth/status", { credentials: "same-origin" })
      .then(function (res) {
        return res.ok ? res.json() : null;
      })
      .then(function (data) {
        var role = String((data && data.role) || "").toUpperCase();
        var adminOk = Boolean(isAdmin && data && data.admin_logged_in);
        if (!adminOk && role !== "BHW") return;
        mount();
      })
      .catch(function () {
        if (isAdmin) mount();
      });
  }

  ready(function () {
    var body = document.body;
    if (!body || !body.classList.contains("page-home")) return;

    var isAdmin = body.classList.contains("page-admin-home");

    var links = isAdmin
      ? [
          ["Dashboard", "/admin/homepage"],
          ["Patients", "/admin/patients"],
          ["Monitoring visits", "/admin/monitoring-records"],
          ["Geographical report", "/admin/reports/geographical-health"],
          ["Announcements", "/admin/announcements"],
        ]
      : [
          ["Dashboard", "/homepage"],
          ["Patients", "/bhw/patients"],
          ["Monitoring visits", "/bhw/monitoring-records"],
          ["Geographical report", "/bhw/reports/geographical-health"],
          ["Immunization", "/bhw/immunizations"],
          ["Announcements", "/homepage#userAnnouncementCard"],
          ["Settings", "/user/settings"],
          ["Profile", "/user/profile"],
        ];

    var aside = document.createElement("aside");
    aside.className = "app-sidebar";
    aside.id = "appSidebar";
    aside.setAttribute("aria-label", "Main navigation");
    aside.setAttribute("aria-hidden", "true");

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "app-sidebar-close";
    closeBtn.setAttribute("aria-label", "Close navigation menu");
    var closeMark = document.createElement("span");
    closeMark.setAttribute("aria-hidden", "true");
    closeMark.textContent = "\u00d7";
    closeBtn.appendChild(closeMark);
    aside.appendChild(closeBtn);

    var nav = document.createElement("nav");
    nav.className = "app-sidebar-nav";
    links.forEach(function (item) {
      nav.appendChild(buildLink(item[0], item[1], isActive(item[1])));
    });
    aside.appendChild(nav);

    var logout = document.createElement("a");
    logout.className = "app-sidebar-logout";
    logout.href = isAdmin ? "/admin/logout" : "/logout";
    logout.textContent = "Log out";
    aside.appendChild(logout);

    body.insertBefore(aside, body.firstChild);
    body.classList.add("app-has-sidebar");

    var backdrop = document.createElement("div");
    backdrop.className = "app-sidebar-backdrop";
    backdrop.hidden = true;
    backdrop.setAttribute("aria-hidden", "true");
    aside.parentNode.insertBefore(backdrop, aside.nextSibling);

    var navInner = document.querySelector(".site-header .nav-inner");
    var toggle = document.getElementById("sidebarToggleBtn");
    if (!toggle && navInner) {
      toggle = buildToggle();
      var toolbar =
        navInner.querySelector(".home-nav-right, .nav-admin-toolbar") ||
        navInner;
      toolbar.appendChild(toggle);
    }

    function setSidebar(open) {
      aside.classList.toggle("is-open", open);
      aside.setAttribute("aria-hidden", String(!open));
      backdrop.hidden = !open;
      body.classList.toggle("app-sidebar-open", open);
      if (toggle) {
        toggle.classList.toggle("is-open", open);
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute(
          "aria-label",
          open ? "Close navigation menu" : "Open navigation menu",
        );
      }
    }

    function toggleSidebar() {
      setSidebar(!aside.classList.contains("is-open"));
    }

    if (toggle) toggle.addEventListener("click", toggleSidebar);
    closeBtn.addEventListener("click", function () {
      setSidebar(false);
    });
    backdrop.addEventListener("click", function () {
      setSidebar(false);
    });
    nav.addEventListener("click", function (e) {
      if (e.target.closest("a")) setSidebar(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && aside.classList.contains("is-open")) {
        setSidebar(false);
      }
    });

    // Remove the legacy floating menu, keeping any notification panel visible
    // by moving it into the shared top bar.
    var dock = document.querySelector(".home-menu-dock");
    if (dock) {
      var notifPanel = dock.querySelector(".notif-panel");
      var header = document.querySelector(".site-header");
      if (notifPanel && header) {
        notifPanel.classList.add("notif-panel--topbar");
        header.appendChild(notifPanel);
      }
      dock.parentNode.removeChild(dock);
    }
    var menuBackdrop = document.querySelector(".home-menu-backdrop");
    if (menuBackdrop) menuBackdrop.parentNode.removeChild(menuBackdrop);

    // The sidebar owns primary navigation; hide duplicate top-bar links.
    document.querySelectorAll(".nav-admin-link").forEach(function (el) {
      el.style.display = "none";
    });

    initSupervisedChat(isAdmin);
  });
})();

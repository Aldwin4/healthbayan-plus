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

  ready(function () {
    var body = document.body;
    if (!body || !body.classList.contains("page-home")) return;

    var isAdmin = body.classList.contains("page-admin-home");

    var links = isAdmin
      ? [
          ["Dashboard", "/admin/homepage"],
          ["Patients", "/admin/patients"],
          ["Monitoring visits", "/admin/monitoring-records"],
          ["Announcements", "/admin/announcements"],
        ]
      : [
          ["Dashboard", "/homepage"],
          ["Patients", "/bhw/patients"],
          ["Monitoring visits", "/bhw/monitoring-records"],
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
  });
})();

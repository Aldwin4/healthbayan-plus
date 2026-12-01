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
    aside.setAttribute("aria-label", "Main navigation");

    var brand = document.createElement("a");
    brand.className = "app-sidebar-brand";
    brand.href = isAdmin ? "/admin/homepage" : "/homepage";
    var mark = document.createElement("span");
    mark.className = "app-sidebar-mark";
    mark.setAttribute("aria-hidden", "true");
    brand.appendChild(mark);
    var brandText = document.createElement("span");
    brandText.textContent = "HealthBayan";
    brand.appendChild(brandText);
    aside.appendChild(brand);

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

    // Remove the floating burger menu (and its logout entry).
    var dock = document.querySelector(".home-menu-dock");
    if (dock) dock.parentNode.removeChild(dock);
    var backdrop = document.querySelector(".home-menu-backdrop");
    if (backdrop) backdrop.parentNode.removeChild(backdrop);

    // The sidebar now owns primary navigation; hide duplicate top-bar links.
    document.querySelectorAll(".nav-admin-link").forEach(function (el) {
      el.style.display = "none";
    });
  });
})();

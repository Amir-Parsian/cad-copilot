/* CAD Copilot: runs before the other scripts, in old browsers too (ES5 only in this file).
 *
 * Supported browsers: Chrome/Edge 90+, Firefox 90+, Safari 14.1+ (macOS 10.14+, iOS 14.5+). The other
 * scripts use ES2020 syntax (?. and ??) and no API newer than Safari 14.1, except <dialog>, which
 * Safari has only from 15.4: this file stands in for it. tests/test_portability.py checks that the
 * scripts keep to this.
 *
 * If the app still cannot start (an older browser, a script that did not load), this file shows
 * what went wrong instead of an empty page. */
(function () {
  "use strict";

  // ------------------------------------------------------------------ <dialog> before Safari 15.4
  var nativeDialog = typeof window.HTMLDialogElement === "function" &&
    typeof window.HTMLDialogElement.prototype.showModal === "function";
  var modals = [];  // open modal dialogs, the top one last

  function fire(dialog, type, cancelable) {
    var event = document.createEvent("Event");
    event.initEvent(type, false, !!cancelable);
    return dialog.dispatchEvent(event);
  }

  function focusIn(dialog) {
    var target = dialog.querySelector("[autofocus]") ||
      dialog.querySelector("input:not([type=hidden]):not([disabled]), select:not([disabled]), " +
                           "textarea:not([disabled]), button:not([disabled]), [href], [tabindex]:not([tabindex='-1'])");
    if (target && target.focus) target.focus();
  }

  function upgrade(dialog) {
    if (dialog.showModal || dialog.__copilotDialog) return;
    dialog.__copilotDialog = true;
    dialog.className += " dialog-polyfill";
    var backdrop = null;
    var returnFocus = null;
    Object.defineProperty(dialog, "open", {
      configurable: true,
      get: function () { return dialog.hasAttribute("open"); },
      set: function (value) { if (value) dialog.setAttribute("open", ""); else dialog.removeAttribute("open"); }
    });
    dialog.returnValue = "";
    dialog.show = function () {
      if (!dialog.open) dialog.setAttribute("open", "");
    };
    dialog.showModal = function () {
      if (dialog.open) return;
      returnFocus = document.activeElement;
      backdrop = document.createElement("div");
      backdrop.className = "dialog-polyfill-backdrop";
      // a click on the backdrop is a click on the dialog itself, as with ::backdrop
      backdrop.addEventListener("click", function (e) {
        e.stopPropagation();
        dialog.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
      });
      dialog.parentNode.insertBefore(backdrop, dialog);
      dialog.setAttribute("open", "");
      dialog.classList.add("dialog-polyfill-modal");
      modals.push(dialog);
      focusIn(dialog);
    };
    dialog.close = function (value) {
      if (!dialog.open) return;
      if (value !== undefined) dialog.returnValue = String(value);
      dialog.removeAttribute("open");
      dialog.classList.remove("dialog-polyfill-modal");
      if (backdrop && backdrop.parentNode) backdrop.parentNode.removeChild(backdrop);
      backdrop = null;
      var i = modals.indexOf(dialog);
      if (i >= 0) modals.splice(i, 1);
      if (returnFocus && returnFocus.focus && document.contains(returnFocus)) returnFocus.focus();
      returnFocus = null;
      setTimeout(function () { fire(dialog, "close", false); }, 0);
    };
  }

  if (!nativeDialog) {
    var dialogs = document.getElementsByTagName("dialog");
    for (var d = 0; d < dialogs.length; d++) upgrade(dialogs[d]);
    // Esc cancels the top modal dialog, unless the page handled the key itself
    window.addEventListener("keydown", function (e) {
      var top = modals[modals.length - 1];
      if (!top || e.defaultPrevented || (e.key !== "Escape" && e.key !== "Esc")) return;
      e.preventDefault();
      if (fire(top, "cancel", true)) top.close();
    });
  }

  // ------------------------------------------------------------------ the app did not start
  var problems = [];
  function note(text) {
    if (text && problems.indexOf(text) < 0) problems.push(text);
  }
  window.addEventListener("error", function (e) {
    var el = e.target;
    if (el && el !== window && el.tagName === "SCRIPT") {
      note("Could not load " + el.src);
    } else if (e.message) {
      note(e.message + (e.filename ? " (" + e.filename.split("/").pop() + ":" + e.lineno + ")" : ""));
    }
  }, true);
  window.addEventListener("unhandledrejection", function (e) {
    var reason = e.reason;
    note(reason && reason.message ? reason.message : String(reason));
  });

  function showFailure() {
    var box = document.createElement("div");
    box.className = "boot-failure";
    box.setAttribute("role", "alert");
    var title = document.createElement("h1");
    title.textContent = "CAD Copilot could not start in this browser";
    var text = document.createElement("p");
    text.textContent = "It needs a current browser: Chrome, Edge or Firefox (version 90 or newer), or Safari 14.1 " +
      "or newer. Update this browser or open this address in another one. If this keeps happening, reload " +
      "the page or start CAD Copilot again.";
    box.appendChild(title);
    box.appendChild(text);
    if (problems.length) {
      var details = document.createElement("pre");
      details.textContent = problems.join("\n");
      box.appendChild(details);
    }
    document.body.appendChild(box);
  }

  // Scripts with "defer" run before DOMContentLoaded, so by then app.js has started (or failed to).
  document.addEventListener("DOMContentLoaded", function () {
    if (!window.CopilotReady) showFailure();
  });
})();

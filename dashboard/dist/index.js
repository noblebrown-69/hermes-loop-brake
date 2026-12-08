/* Loop Brake dashboard — plain IIFE, React from the dashboard SDK. v0.2.1
   Read-only: limits and recent trips for the profile it serves (all profiles on opt-in). No remote assets. */
(function () {
  "use strict";
  var SDK = window.__HERMES_PLUGIN_SDK__;
  var React = SDK.React;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback;
  var C = SDK.components || {};
  var Button = C.Button || "button";
  var fetchJSON = SDK.fetchJSON;
  var API = "/api/plugins/loop-brake";

  function el(type, props) {
    var kids = Array.prototype.slice.call(arguments, 2);
    return React.createElement.apply(React, [type, props || null].concat(kids));
  }

  function withProfile(path) {
    var profile = "";
    try { profile = (new URLSearchParams(window.location.search || "").get("profile") || "").trim(); }
    catch (e) { profile = ""; }
    if (!profile) return path;
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "profile=" + encodeURIComponent(profile);
  }

  function when(ts) {
    if (!ts) return "—";
    return String(ts).replace("T", " ").slice(0, 19);
  }

  function limitText(n) { return n === null || n === undefined ? "—" : (n === 0 ? "off" : String(n)); }

  function Banner() {
    var s = useState(null), src = s[0], setSrc = s[1];
    var f = useState(false), failed = f[0], setFailed = f[1];
    useEffect(function () {
      var url = null, live = true;
      var load = SDK.authedFetch ? SDK.authedFetch(withProfile(API + "/banner")) : fetch(withProfile(API + "/banner"));
      load.then(function (res) {
        if (!res || !res.ok) throw new Error("banner");
        return res.blob();
      }).then(function (blob) {
        if (!live) return;
        url = URL.createObjectURL(blob);
        setSrc(url);
      }).catch(function () { if (live) setFailed(true); });
      return function () { live = false; if (url) URL.revokeObjectURL(url); };
    }, []);
    var showArt = src && !failed;
    return el("figure", { className: "tcl-hero" + (showArt ? " has-art" : "") },
      showArt ? el("img", { className: "tcl-hero-img", src: src, alt: "Loop Brake: a stuck bot gets stopped, then reports." })
        : el("div", { className: "tcl-hero-fallback" },
            el("span", { className: "tcl-ring", "aria-hidden": "true" }),
            el("p", { className: "tcl-kicker" }, "Loop Brake"),
            el("h2", { className: "tcl-title" }, "A stuck bot stops, then reports.")));
  }

  function Pill(props) {
    return el("div", { className: "tcl-pill" },
      el("span", { className: "tcl-pill-k" }, props.label),
      el("span", { className: "tcl-pill-v" + (props.tone ? " " + props.tone : "") }, props.value),
      props.sub ? el("span", { className: "tcl-pill-s" }, props.sub) : null);
  }

  function Card(props) {
    return el("section", { className: "tcl-card" },
      el("header", { className: "tcl-card-h" },
        el("h3", null, props.title),
        props.hint ? el("span", { className: "tcl-muted" }, props.hint) : null),
      props.children);
  }

  function LimitsTable(props) {
    var rows = props.rows || [];
    if (!rows.length) return el("p", { className: "tcl-muted" }, "No profiles found.");
    return el("table", { className: "tcl-table" },
      el("thead", null, el("tr", null,
        el("th", null, "Profile"), el("th", null, "Plugin"),
        el("th", { className: "num" }, "Calls / turn"), el("th", { className: "num" }, "Repeat stop"),
        el("th", { className: "num" }, "Trips"), el("th", { className: "num" }, "Refused"), el("th", null, "Last trip"))),
      el("tbody", null, rows.map(function (r) {
        var on = r.enabled === true ? el("span", { className: "tcl-tag on" }, "on")
          : (r.enabled === false ? el("span", { className: "tcl-tag off" }, "off") : el("span", { className: "tcl-tag off" }, "?"));
        var over = (r.override || []).length ? " *" : "";
        return el("tr", { key: r.profile },
          el("td", null, el("span", { className: "tcl-mono" }, r.profile)),
          el("td", null, on),
          el("td", { className: "num" }, limitText(r.max_calls_per_turn) + (r.override && r.override.indexOf("max_calls_per_turn") >= 0 ? " *" : "")),
          el("td", { className: "num" }, limitText(r.repeat_limit) + (r.override && r.override.indexOf("repeat_limit") >= 0 ? " *" : "")),
          el("td", { className: "num" + (r.trips ? " tcl-trips-n" : "") }, String(r.trips || 0)),
          el("td", { className: "num" }, String(r.refused || 0)),
          el("td", null, el("span", { className: "tcl-mono" }, when(r.last_trip))));
      })));
  }

  function TripsTable(props) {
    var rows = props.rows || [];
    if (!rows.length) return el("p", { className: "tcl-muted" }, "No trips in this window. Nothing has been stopped.");
    return el("table", { className: "tcl-table" },
      el("thead", null, el("tr", null,
        el("th", null, "Time"), el("th", null, "Bot"), el("th", null, "Tool"), el("th", null, "Why"), el("th", null, "Reason"))),
      el("tbody", null, rows.map(function (t, i) {
        return el("tr", { key: i },
          el("td", null, el("span", { className: "tcl-mono" }, when(t.ts))),
          el("td", null, el("span", { className: "tcl-mono" }, t.profile || "?")),
          el("td", null, el("span", { className: "tcl-mono" }, t.tool || "?")),
          el("td", null, el("span", { className: "tcl-tag " + (t.kind || "") }, t.kind === "repeat" ? "repeat" : (t.kind === "budget" ? "budget" : "other"))),
          el("td", null, t.reason || ""));
      })));
  }

  function LimitsPage() {
    var o = useState(null), data = o[0], setData = o[1];
    var e = useState(null), err = e[0], setErr = e[1];
    var b = useState(false), busy = b[0], setBusy = b[1];

    var refresh = useCallback(function () {
      setBusy(true);
      return fetchJSON(withProfile(API + "/overview"))
        .then(function (r) { setData(r); setErr(null); })
        .catch(function (x) { setErr(String((x && x.message) || x)); })
        .finally(function () { setBusy(false); });
    }, []);

    useEffect(function () { refresh(); }, [refresh]);

    if (!data && !err) {
      return el("div", { className: "tcl-page tcl-loading", role: "status" },
        el("span", { className: "tcl-ring small", "aria-hidden": "true" }), " Reading Loop Brake…");
    }

    var d = data || {};
    var defaults = d.defaults || {};
    var mode = d.mode || {};
    var by = d.by_kind || {};
    var profiles = d.profiles || [];
    var tripped = profiles.filter(function (p) { return p.trips > 0; }).length;

    return el("div", { className: "tcl-page" },
      el("div", { className: "tcl-top" },
        el(Banner),
        el("div", { className: "tcl-side" },
          el("p", { className: "tcl-kicker" }, "Loop Brake"),
          el("h2", { className: "tcl-title" }, "A stuck bot stops, then reports."),
          el("p", { className: "tcl-lede" },
            "A per-turn tool-call budget and a repeat stop. When either trips, the turn ends and the bot writes a short report instead of looping."),
          el("p", { className: "tcl-meta" },
            "v", d.version || "?", " · default ", el("code", null, limitText(defaults.max_calls_per_turn)), " calls per turn · stop at ",
            el("code", null, limitText(defaults.repeat_limit)), " identical calls"),
          mode.name ? el("div", { className: "tcl-mode" + (mode.name === "core-halt" ? " halt" : ""), title: mode.reason || "" },
            "Stop behaviour: ", el("b", null, mode.name === "core-halt" ? "ends the turn" : (mode.name === "refuse-only" ? "refuses further calls" : "decided at first trip"))) : null,
          mode.text ? el("p", { className: "tcl-muted" }, mode.text) : null,
          el("div", { className: "tcl-actions" },
            el(Button, { className: "tcl-btn", variant: "outline", size: "sm", onClick: refresh, disabled: busy },
              busy ? "Refreshing…" : "Refresh")),
          err ? el("p", { className: "tcl-error", role: "alert" }, err) : null)),
      el("div", { className: "tcl-pills" },
        el(Pill, { label: "Trips", value: String(d.total_trips || 0), tone: d.total_trips ? "warn" : "good", sub: "last " + (d.days || 7) + " days" }),
        el(Pill, { label: "Repeat stops", value: String(by.repeat || 0), sub: "identical calls in a row" }),
        el(Pill, { label: "Budget stops", value: String(by.budget || 0), sub: "per-turn budget used up" }),
        el(Pill, { label: "Bots tripped", value: String(tripped), sub: d.scope === "all-profiles" ? "of " + profiles.length + " profiles" : "this profile only" })),
      el("div", { className: "tcl-grid" },
        el(Card, { title: d.scope === "all-profiles" ? "Limits and trips per profile" : "Limits and trips: this profile",
                   hint: d.scope === "all-profiles" ? "* = overridden in that profile's config" : "* = overridden in this profile's config; all-profiles view is opt-in" },
          el(LimitsTable, { rows: profiles })),
        el(Card, { title: "Recent trips", hint: "tool names and reasons only, never arguments" },
          el(TripsTable, { rows: d.recent || [] }))),
      el("footer", { className: "tcl-footer" }, "FIVE IDENTICAL CALLS · THEN A REPORT · NEVER SILENCE"));
  }

  window.__HERMES_PLUGINS__.register("loop-brake", LimitsPage);
})();

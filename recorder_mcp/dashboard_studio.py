"""Sanctuary Vault & Transcript Studio Dashboard for Roshi's Recorder MCP.

Provides a unified local-first web application at ``https://roshi.recorder.local/`` with:
1. Vault & Transcript Studio: browse/search all vaulted recordings, stream audio via HTTP 206
   Range requests, highlight any text span to play just that audio segment (and cut clips),
   toggle between Speaker-by-Speaker Diarization and 25-line Court-Reporter Style views,
   download linked Court PDF/DOCX/TXT/MD/SRT/VTT exports, and edit transcripts inline or via
   Find & Replace / Rename Speaker with automatic multi-version sync.
2. Accounts & Live Auto-Sync: add/remove Google Recorder accounts (isolated browser profiles),
   manage default/labels/silent refresh, inspect session heartbeat health, see which accounts
   auto-sync new recordings as they happen vs. vault-only sources, and control live auto-sync.
3. Hosting & LAN Exposure: Local Only vs. opt-in Intranet (LAN) with Bearer auth.
4. Privacy & Vault Health: non-destructive chain-of-custody and Sanctuary runtime telemetry.
"""

from __future__ import annotations

import html as _html


def render_studio_dashboard_html(
    *,
    service_name: str,
    canonical_url: str,
    local_hostname: str,
    server_manager_url: str,
    cli_name: str,
    version: str,
    install_widget_html: str,
) -> str:
    """Render the self-contained Roshi Sanctuary Vault & Transcript Studio HTML."""
    title_esc = _html.escape(service_name)
    canon_esc = _html.escape(canonical_url)
    host_esc = _html.escape(local_hostname)
    sm_esc = _html.escape(server_manager_url)
    cli_esc = _html.escape(cli_name)
    ver_esc = _html.escape(version)

    # Use explicit token replacement instead of f-string brace escaping so JS/CSS stays crisp.
    template = _DASHBOARD_HTML_TEMPLATE
    replacements = {
        "__TITLE__": title_esc,
        "__CANONICAL_URL__": canon_esc,
        "__LOCAL_HOSTNAME__": host_esc,
        "__SERVER_MANAGER_URL__": sm_esc,
        "__CLI_NAME__": cli_esc,
        "__VERSION__": ver_esc,
        "__INSTALL_WIDGET__": install_widget_html,
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


_DASHBOARD_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>__TITLE__ — Vault &amp; Transcript Studio</title>
  <link rel="icon" type="image/png" href="/assets/logo.png">
  <link rel="manifest" href="/manifest.webmanifest">
  <meta name="theme-color" content="#08101c">
  <style>
    :root {
      color-scheme: dark;
      --bg: #08101c;
      --bg-2: #0d1829;
      --card: rgba(15, 25, 42, 0.90);
      --card-solid: #0f192a;
      --border: rgba(212, 168, 83, 0.24);
      --border-soft: rgba(148, 163, 184, 0.16);
      --gold: #d4a853;
      --gold-soft: rgba(212, 168, 83, 0.14);
      --cyan: #38bdf8;
      --cyan-soft: rgba(56, 189, 248, 0.14);
      --green: #34d399;
      --green-soft: rgba(52, 211, 153, 0.15);
      --amber: #f59e0b;
      --amber-soft: rgba(245, 158, 11, 0.16);
      --danger: #f87171;
      --text: #eef3fb;
      --muted: #94a3b8;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Courier New", monospace;
    }
    * { box-sizing: border-box; }
    * { scrollbar-width: auto; scrollbar-color: rgba(212,168,83,0.46) rgba(8,16,28,0.72); }
    *::-webkit-scrollbar { width: 10px; height: 10px; }
    *::-webkit-scrollbar-track { background: rgba(8,16,28,0.72); border-radius: 999px; }
    *::-webkit-scrollbar-thumb { background: rgba(212,168,83,0.44); border-radius: 999px; border: 2px solid rgba(8,16,28,0.72); }
    *::-webkit-scrollbar-thumb:hover { background: rgba(212,168,83,0.68); }
    ::selection { background: rgba(56, 189, 248, 0.34); color: #ffffff; }
    :where(a, button, input, select, textarea, summary, [tabindex]):focus-visible {
      outline: 2px solid var(--cyan);
      outline-offset: 2px;
    }
    .skip-link {
      position: absolute;
      top: -64px;
      inset-inline-start: 14px;
      z-index: 950;
      padding: 7px 14px;
      border-radius: 8px;
      background: var(--gold);
      color: #060d18;
      font-weight: 700;
      font-size: 0.85rem;
      text-decoration: none;
      box-shadow: 0 4px 16px rgba(0, 0, 0, 0.5);
      transition: top 120ms ease;
    }
    .skip-link:focus, .skip-link:focus-visible {
      top: 10px;
      text-decoration: none;
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; scroll-behavior: auto !important; }
    }
    html, body {
      margin: 0;
      padding: 0;
      background: radial-gradient(circle at top right, rgba(56,189,248,0.09), transparent 44%),
                  radial-gradient(circle at top left, rgba(212,168,83,0.11), transparent 48%),
                  var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      min-height: 100vh;
    }
    a { color: var(--cyan); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .mono { font-family: var(--mono); }
    .muted { color: var(--muted); font-size: 0.86rem; line-height: 1.5; }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }

    /* Concept C Far-Left Vertical Icon Rail + Main Shell */
    .app-shell {
      display: flex;
      min-height: 100vh;
      width: 100%;
    }
    .icon-rail {
      width: 58px;
      flex-shrink: 0;
      background: linear-gradient(180deg, rgba(10, 18, 32, 0.98), rgba(7, 13, 24, 0.99));
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 12px 0 12px;
      gap: 10px;
      z-index: 30;
    }
    .rail-brand-btn {
      width: 40px;
      height: 40px;
      padding: 2px;
      border-radius: 12px;
      background: rgba(212, 168, 83, 0.10);
      border: 1px solid rgba(212, 168, 83, 0.35);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
    }
    .rail-brand-btn img { width: 32px; height: 32px; object-fit: contain; }
    .icon-rail [role="tablist"] {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      width: 100%;
      padding: 6px 0;
    }
    .icon-rail [role="tab"] {
      position: relative;
      width: 44px;
      height: 44px;
      padding: 0;
      border: 1px solid transparent;
      border-radius: 11px;
      justify-content: center;
      color: var(--muted);
      background: transparent;
    }
    .icon-rail [role="tab"]:hover {
      color: var(--text);
      background: rgba(255, 255, 255, 0.05);
      border-color: var(--border-soft);
    }
    .icon-rail [role="tab"][aria-selected="true"] {
      color: var(--gold);
      background: rgba(212, 168, 83, 0.15);
      border-color: rgba(212, 168, 83, 0.48);
      box-shadow: inset 3px 0 0 var(--gold);
    }
    .icon-rail [role="tab"] svg { width: 20px; height: 20px; stroke: currentColor; fill: none; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
    .icon-rail .tab-badge {
      position: absolute;
      top: -4px;
      right: -5px;
      font-size: 0.62rem;
      padding: 1px 5px;
      min-width: 18px;
      text-align: center;
      border-radius: 999px;
      background: #1e293b;
      border: 1px solid rgba(212, 168, 83, 0.45);
      color: #fde68a;
      line-height: 1.2;
    }
    .rail-bottom {
      margin-top: auto;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 6px 0 2px;
    }
    .icon-rail .rail-bottom .pill,
    .icon-rail .rail-status-btn {
      width: 38px;
      height: 30px;
      padding: 0 !important;
      border-radius: 9px;
      justify-content: center;
      font-size: 0.66rem;
      gap: 0;
      overflow: hidden;
      flex-shrink: 0;
    }
    .icon-rail .rail-bottom .pill .rail-mini-lbl,
    .icon-rail .rail-status-btn .rail-mini-lbl { display: none !important; }
    .rail-add-btn {
      width: 38px;
      height: 38px;
      padding: 0;
      border-radius: 11px;
      justify-content: center;
      font-size: 1.15rem;
      font-weight: 800;
    }
    .app-main {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-direction: column;
    }
    .wrap { width: 100%; max-width: 1920px; margin: 0 auto; padding: 14px 18px 36px; }
    @media (max-width: 980px) {
      .app-shell { flex-direction: column; }
      .icon-rail {
        width: 100%;
        flex-direction: row;
        padding: 8px 12px;
        border-right: 0;
        border-bottom: 1px solid var(--border);
        overflow-x: auto;
      }
      .icon-rail [role="tablist"] { flex-direction: row; width: auto; padding: 0; }
      .rail-bottom { margin-top: 0; margin-left: auto; flex-direction: row; width: auto; padding: 0; }
    }

    /* Top Sanctuary Bar */
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
      margin-bottom: 14px;
      padding: 12px 16px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .brand img { width: 42px; height: 42px; object-fit: contain; }
    .brand h1 { margin: 0; font-size: 1.18rem; color: var(--gold); letter-spacing: 0.01em; }
    .brand .sub { font-size: 0.80rem; color: var(--muted); margin-top: 2px; }
    .topbar-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

    .pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 5px 12px;
      border-radius: 999px;
      font-weight: 700;
      font-size: 0.74rem;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      border: 1px solid transparent;
    }
    .pill.local { background: var(--green-soft); color: var(--green); border-color: rgba(52,211,153,0.38); }
    .pill.intranet { background: var(--amber-soft); color: var(--amber); border-color: rgba(245,158,11,0.42); }
    .pill.live { background: var(--cyan-soft); color: var(--cyan); border-color: rgba(56,189,248,0.42); cursor: pointer; }
    .pill.idle { background: rgba(148,163,184,0.12); color: var(--muted); border-color: rgba(148,163,184,0.28); cursor: pointer; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; box-shadow: 0 0 8px currentColor; }

    /* Accessible WAI-ARIA Tabs (border-bottom active indicator, zero layout shift) */
    .tabs-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      border-bottom: 1px solid var(--border-soft);
      margin-bottom: 16px;
    }
    [role="tablist"] {
      display: flex;
      gap: 4px;
      flex-wrap: wrap;
    }
    [role="tab"] {
      appearance: none;
      background: transparent;
      color: var(--muted);
      border: 0;
      border-bottom: 2px solid transparent;
      border-radius: 8px 8px 0 0;
      padding: 10px 16px;
      font-size: 0.90rem;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 7px;
      transition: color 0.14s ease, border-color 0.14s ease, background 0.14s ease;
    }
    [role="tab"]:hover { color: var(--text); background: rgba(255,255,255,0.03); }
    [role="tab"][aria-selected="true"] {
      color: var(--gold);
      border-bottom-color: var(--gold);
      background: rgba(212, 168, 83, 0.08);
    }
    [role="tab"]:focus-visible { outline: 2px solid var(--cyan); outline-offset: -2px; }
    .tab-badge {
      font-size: 0.72rem;
      padding: 1px 7px;
      border-radius: 999px;
      background: rgba(148,163,184,0.16);
      color: var(--text);
      font-weight: 700;
    }
    [role="tab"][aria-selected="true"] .tab-badge {
      background: rgba(212,168,83,0.22);
      color: var(--gold);
    }
    [role="tabpanel"][hidden] { display: none !important; }

    /* Buttons & Inputs */
    button, .btn {
      appearance: none;
      border: 1px solid var(--border);
      background: rgba(212, 168, 83, 0.12);
      color: var(--text);
      padding: 8px 13px;
      border-radius: 9px;
      font-weight: 600;
      font-size: 0.84rem;
      cursor: pointer;
      transition: transform 0.08s ease, background 0.15s ease, border-color 0.15s ease;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      text-decoration: none;
    }
    button:hover, .btn:hover { background: rgba(212, 168, 83, 0.22); border-color: var(--gold); text-decoration: none; box-shadow: 0 2px 10px rgba(0,0,0,0.28); }
    button:active { scale: 0.98; }
    button:disabled { opacity: 0.52; cursor: not-allowed; }
    button.primary { background: linear-gradient(135deg, #d4a853, #b98934); color: #08101c; border-color: #e4be6e; }
    button.primary:hover { filter: brightness(1.07); }
    button.cyan { background: var(--cyan-soft); border-color: rgba(56,189,248,0.45); color: #c7ecff; }
    button.cyan:hover { background: rgba(56,189,248,0.25); }
    button.green { background: var(--green-soft); border-color: rgba(52,211,153,0.45); color: #a7f3d0; }
    button.green:hover { background: rgba(52,211,153,0.26); }
    button.danger { background: rgba(248,113,113,0.14); border-color: rgba(248,113,113,0.42); color: #fecaca; }
    button.danger:hover { background: rgba(248,113,113,0.26); }
    button.ghost { background: rgba(255,255,255,0.03); border-color: var(--border-soft); color: var(--muted); }
    button.ghost:hover { color: var(--text); border-color: var(--border); }
    button.sm, .btn.sm { padding: 5px 10px; font-size: 0.78rem; border-radius: 7px; }
    button.xs, .btn.xs { padding: 3px 8px; font-size: 0.73rem; border-radius: 6px; }

    input[type="text"], input[type="search"], input[type="password"], input[type="number"], select, textarea {
      background: #070e18;
      border: 1px solid rgba(148,163,184,0.28);
      color: var(--text);
      padding: 8px 11px;
      border-radius: 9px;
      font-size: 0.86rem;
      font-family: inherit;
    }
    input:focus, select:focus, textarea:focus {
      outline: none;
      border-color: var(--cyan);
      box-shadow: 0 0 0 2px rgba(56,189,248,0.16);
    }

    /* Cards & Grids */
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 15px;
      padding: 18px;
      box-shadow: 0 12px 32px rgba(0,0,0,0.34);
    }
    .card h2 {
      margin: 0 0 12px;
      font-size: 1.02rem;
      color: var(--gold);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: wrap;
    }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; margin-bottom: 16px; }
    .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; }
    .kpi { background: rgba(8,16,28,0.68); border: 1px solid var(--border-soft); border-radius: 10px; padding: 10px 12px; }
    .kpi .k { font-size: 0.71rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi .v { font-size: 1.08rem; font-weight: 700; margin-top: 4px; color: var(--text); }
    .toast { margin-top: 8px; font-size: 0.84rem; color: var(--green); min-height: 1.2em; }
    .toast.err { color: var(--danger); }

    /* Zen Mokugyo Loader */
    .mokugyo-loader {
      display: none;
      align-items: center;
      gap: 12px;
      padding: 9px 14px;
      border-radius: 12px;
      background: rgba(15, 25, 42, 0.94);
      border: 1px solid var(--border);
      margin-bottom: 12px;
    }
    .mokugyo-loader.active { display: flex; }
    .mokugyo-stage { position: relative; width: 42px; height: 42px; flex-shrink: 0; }
    .mokugyo-body {
      position: absolute; bottom: 2px; left: 4px; width: 34px; height: 34px;
      object-fit: contain; animation: mokugyo-resonate 1.05s ease-in-out infinite;
    }
    .mokugyo-mallet {
      position: absolute; top: 0; right: 0; width: 28px; height: 28px;
      object-fit: contain; transform-origin: 82% 82%;
      animation: mallet-tap 1.05s ease-in-out infinite;
    }
    .mokugyo-ripple {
      position: absolute; top: 6px; left: 9px; width: 22px; height: 22px; border-radius: 50%;
      border: 2px solid var(--gold); opacity: 0; animation: ripple-out 1.05s ease-out infinite;
    }
    .mokugyo-ripple.r2 { border-color: var(--cyan); animation-delay: 0.18s; }
    @keyframes mallet-tap {
      0%, 100% { transform: rotate(22deg); }
      38% { transform: rotate(-18deg); }
      52% { transform: rotate(12deg); }
    }
    @keyframes mokugyo-resonate {
      0%, 34%, 100% { transform: scale(1); }
      40% { transform: scale(1.06, 0.95); }
      56% { transform: scale(0.99, 1.02); }
    }
    @keyframes ripple-out {
      0%, 36% { transform: scale(0.5); opacity: 0; }
      44% { opacity: 0.8; }
      100% { transform: scale(1.9); opacity: 0; }
    }

    /* Auth Gate */
    .auth-gate {
      display: none;
      margin-bottom: 16px;
      padding: 14px 16px;
      border-radius: 12px;
      background: rgba(245,158,11,0.12);
      border: 1px solid rgba(245,158,11,0.42);
    }

    /* Compact Global Live Sync Progress Strip (visible on every tab without pushing content below the fold) */
    .sync-banner {
      display: none;
      margin-bottom: 12px;
      padding: 10px 14px;
      border-radius: 13px;
      background: linear-gradient(135deg, rgba(15, 25, 42, 0.96), rgba(10, 22, 38, 0.96));
      border: 1px solid rgba(56, 189, 248, 0.48);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.36);
    }
    .sync-banner.visible { display: block; }
    .sync-banner.completed { border-color: rgba(52, 211, 153, 0.44); }
    .sync-banner.failed { border-color: rgba(248, 113, 113, 0.52); }
    .sync-banner-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    .sync-banner-left { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }
    .sync-banner-title { font-size: 0.88rem; font-weight: 700; color: var(--gold); }
    .sync-banner-sub { font-size: 0.78rem; color: #dbeafe; margin-top: 1px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .sync-pills { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .sync-stat {
      font-size: 0.72rem; font-weight: 700; padding: 2px 8px; border-radius: 999px;
      background: rgba(148, 163, 184, 0.14); color: var(--text);
    }
    .sync-stat.new { background: var(--cyan-soft); color: var(--cyan); }
    .sync-stat.ok { background: var(--green-soft); color: var(--green); }
    .sync-stat.err { background: rgba(248, 113, 113, 0.18); color: #fca5a5; }
    .sync-bar-track {
      margin-top: 8px;
      height: 5px;
      border-radius: 999px;
      background: rgba(148, 163, 184, 0.16);
      overflow: hidden;
    }
    .sync-bar-fill {
      height: 100%;
      width: 0%;
      border-radius: 999px;
      background: linear-gradient(90deg, var(--gold), var(--cyan));
      transition: width 0.3s ease;
    }
    .sync-bar-fill.indeterminate {
      width: 35%;
      animation: sync-slide 1.2s ease-in-out infinite;
    }
    @keyframes sync-slide {
      0% { transform: translateX(-110%); }
      100% { transform: translateX(310%); }
    }
    .sync-log {
      margin-top: 8px;
      max-height: 120px;
      overflow-y: auto;
      padding: 8px 10px;
      border-radius: 9px;
      background: rgba(5, 10, 18, 0.82);
      border: 1px solid var(--border-soft);
      font-family: var(--mono);
      font-size: 0.74rem;
      line-height: 1.48;
      color: #cbd5e1;
      white-space: pre-wrap;
    }

    /* Per-Account Progress & Activity Timeline */
    .acct-progress-wrap {
      margin-top: 8px;
      max-width: 380px;
    }
    .acct-progress-head {
      display: flex;
      justify-content: space-between;
      font-size: 0.73rem;
      color: var(--muted);
      margin-bottom: 4px;
    }
    .acct-progress-track {
      height: 5px;
      border-radius: 999px;
      background: rgba(148,163,184,0.16);
      overflow: hidden;
    }
    .acct-progress-fill {
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, var(--gold), var(--green));
      transition: width 0.3s ease;
    }
    .acct-progress-fill.syncing {
      background: linear-gradient(90deg, var(--cyan), var(--gold));
    }
    .watcher-countdown-wrap {
      margin-top: 10px;
      padding: 9px 12px;
      border-radius: 10px;
      background: rgba(56,189,248,0.08);
      border: 1px solid rgba(56,189,248,0.28);
      display: none;
    }
    .watcher-countdown-wrap.visible { display: block; }
    .activity-feed {
      display: flex;
      flex-direction: column;
      gap: 6px;
      max-height: 260px;
      overflow-y: auto;
    }
    .activity-row {
      display: grid;
      grid-template-columns: 74px 72px minmax(0, 1fr);
      gap: 10px;
      align-items: baseline;
      padding: 7px 10px;
      border-radius: 9px;
      background: rgba(8,16,28,0.68);
      border: 1px solid var(--border-soft);
      font-size: 0.79rem;
    }
    .activity-time { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); }
    .activity-badge {
      font-size: 0.67rem; font-weight: 700; text-transform: uppercase;
      padding: 2px 7px; border-radius: 999px; text-align: center;
      background: rgba(148,163,184,0.16); color: var(--muted);
    }
    .activity-badge.new { background: var(--cyan-soft); color: var(--cyan); }
    .activity-badge.ok, .activity-badge.live { background: var(--green-soft); color: var(--green); }
    .activity-badge.error { background: rgba(248,113,113,0.18); color: #fca5a5; }
    .activity-body { min-width: 0; }
    .activity-title { color: var(--text); font-weight: 600; }
    .activity-detail { color: var(--muted); font-size: 0.74rem; margin-top: 1px; }
    .rules-strip {
      margin-top: 10px;
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      align-items: center;
    }
    .rule-chip {
      font-size: 0.74rem;
      padding: 3px 9px;
      border-radius: 999px;
      background: rgba(212,168,83,0.12);
      border: 1px solid rgba(212,168,83,0.34);
      color: #fde68a;
    }

    /* Vault & Transcript Studio 3-Column Resizable & Minimizable Layout */
    .studio-grid {
      --left-pane-w: 292px;
      --right-pane-w: 274px;
      display: grid;
      grid-template-columns: var(--left-pane-w) 6px minmax(0, 1fr) 6px var(--right-pane-w);
      gap: 0;
      align-items: stretch;
    }
    /* Explicit column pinning prevents CSS Grid auto-placement from shifting .studio-pane into a 0px track! */
    @media (min-width: 981px) {
      .studio-grid > .explorer { grid-column: 1; grid-row: 1; }
      .studio-grid > #resizer-left { grid-column: 2; grid-row: 1; }
      .studio-grid > .studio-pane { grid-column: 3; grid-row: 1; }
      .studio-grid > #resizer-right { grid-column: 4; grid-row: 1; }
      .studio-grid > .inspector-rail { grid-column: 5; grid-row: 1; }
    }
    .studio-grid[data-left-collapsed="true"] {
      grid-template-columns: 0px 0px minmax(0, 1fr) 6px var(--right-pane-w);
    }
    .studio-grid[data-right-collapsed="true"] {
      grid-template-columns: var(--left-pane-w) 6px minmax(0, 1fr) 0px 0px;
    }
    .studio-grid[data-left-collapsed="true"][data-right-collapsed="true"],
    body[data-view-mode="theater"] .studio-grid,
    body[data-view-mode="immersive"] .studio-grid {
      grid-template-columns: 0px 0px minmax(0, 1fr) 0px 0px !important;
    }
    .studio-grid[data-left-collapsed="true"] .explorer,
    .studio-grid[data-left-collapsed="true"] #resizer-left,
    body[data-view-mode="theater"] .explorer,
    body[data-view-mode="theater"] #resizer-left,
    body[data-view-mode="immersive"] .explorer,
    body[data-view-mode="immersive"] #resizer-left {
      display: none !important;
    }
    .studio-grid[data-right-collapsed="true"] .inspector-rail,
    .studio-grid[data-right-collapsed="true"] #resizer-right,
    body[data-view-mode="theater"] .inspector-rail,
    body[data-view-mode="theater"] #resizer-right,
    body[data-view-mode="immersive"] .inspector-rail,
    body[data-view-mode="immersive"] #resizer-right {
      display: none !important;
    }
    body[data-view-mode="immersive"] .icon-rail {
      display: none !important;
    }
    .pane-resizer {
      position: relative;
      width: 6px;
      cursor: col-resize;
      background: transparent;
      flex-shrink: 0;
      z-index: 12;
      transition: background 0.14s ease;
    }
    .pane-resizer::after {
      content: "";
      position: absolute;
      top: 18px;
      bottom: 18px;
      left: 2px;
      width: 2px;
      border-radius: 999px;
      background: rgba(148, 163, 184, 0.14);
      transition: background 0.14s ease, box-shadow 0.14s ease;
    }
    .pane-resizer:hover::after,
    .pane-resizer:focus-visible::after,
    .pane-resizer.dragging::after {
      background: var(--gold);
      box-shadow: 0 0 10px rgba(212, 168, 83, 0.55);
    }
    body.is-resizing {
      user-select: none !important;
      cursor: col-resize !important;
    }
    .layout-ctrl-group {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      padding: 2px;
      border-radius: 9px;
      background: rgba(8, 16, 28, 0.72);
      border: 1px solid var(--border-soft);
    }
    .layout-ctrl-btn {
      padding: 4px 8px;
      font-size: 0.73rem;
      border-radius: 6px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
    }
    .layout-ctrl-btn:hover { color: var(--text); background: rgba(255,255,255,0.06); border-color: transparent; box-shadow: none; }
    .layout-ctrl-btn.active {
      color: var(--gold);
      background: rgba(212, 168, 83, 0.16);
      border-color: rgba(212, 168, 83, 0.42);
    }
    .immersive-exit-pill {
      display: none;
      position: fixed;
      top: 12px;
      right: 16px;
      z-index: 90;
      padding: 6px 12px;
      border-radius: 999px;
      background: rgba(8, 16, 28, 0.92);
      border: 1px solid var(--gold);
      color: #fde68a;
      font-size: 0.76rem;
      font-weight: 700;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.52);
      backdrop-filter: blur(8px);
    }
    body[data-view-mode="immersive"] .immersive-exit-pill { display: inline-flex; }

    @media (max-width: 1180px) {
      .studio-grid { grid-template-columns: 270px 6px minmax(0, 1fr) 0px 0px; }
      .studio-grid .inspector-rail, .studio-grid #resizer-right { display: none; }
    }
    @media (max-width: 980px) {
      .studio-grid { grid-template-columns: 1fr !important; gap: 12px; }
      .pane-resizer { display: none !important; }
      .studio-grid .inspector-rail { display: flex !important; }
    }

    /* Desktop Full-Viewport Matched Split-Pane (Zero Outer Page Scroll, Maximum Vertical Reading Area) */
    @media (min-width: 981px) {
      body.vault-workspace-mode {
        height: 100dvh;
        overflow: hidden;
      }
      body.vault-workspace-mode .app-shell {
        height: 100dvh;
        overflow: hidden;
      }
      body.vault-workspace-mode .app-main {
        height: 100dvh;
        overflow: hidden;
      }
      body.vault-workspace-mode .wrap {
        height: 100dvh;
        display: flex;
        flex-direction: column;
        padding: 10px 12px 10px;
        overflow: hidden;
      }
      /* Concept C: Reclaim full top header height on desktop Vault mode (brand + nav live in 58px left icon rail) */
      body.vault-workspace-mode .topbar {
        display: none;
      }
      body.vault-workspace-mode .mokugyo-loader,
      body.vault-workspace-mode .sync-banner,
      body.vault-workspace-mode .global-tx-banner,
      body.vault-workspace-mode .auth-gate,
      body.vault-workspace-mode .status-toast-strip {
        flex-shrink: 0;
      }
      body.vault-workspace-mode #panel-vault {
        flex: 1;
        min-height: 0;
        display: flex;
        flex-direction: column;
      }
      body.vault-workspace-mode .studio-grid {
        flex: 1;
        min-height: 0;
        align-items: stretch;
      }
      body.vault-workspace-mode .explorer,
      body.vault-workspace-mode .studio-pane,
      body.vault-workspace-mode .inspector-rail {
        height: 100%;
        max-height: none;
        min-height: 0;
      }
      body.vault-workspace-mode #studio-active {
        flex: 1;
        min-height: 0;
        display: flex;
        flex-direction: column;
        overflow: hidden;
      }
      body.vault-workspace-mode .transcript-scroll-wrap {
        flex: 1;
        min-height: 0;
        overflow-y: auto;
      }
    }
    .quick-filter-row {
      display: flex;
      gap: 4px;
      flex-wrap: wrap;
    }
    .qf-chip {
      padding: 3px 8px;
      border-radius: 999px;
      font-size: 0.71rem;
      font-weight: 700;
      border: 1px solid var(--border-soft);
      background: rgba(8, 16, 28, 0.72);
      color: var(--muted);
      cursor: pointer;
    }
    .qf-chip:hover { color: var(--text); border-color: rgba(212, 168, 83, 0.45); }
    .qf-chip.active { background: rgba(212, 168, 83, 0.18); color: #fde68a; border-color: var(--gold); }
    .qf-chip.qf-danger.active { background: rgba(239, 68, 68, 0.22); color: #fecaca; border-color: rgba(248, 113, 113, 0.62); }

    /* Right Collapsible Forensics, Talk-Time, Exports & Tags Inspector Rail (Concept C) */
    .inspector-rail {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 15px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .inspector-head {
      padding: 10px 12px;
      border-bottom: 1px solid var(--border-soft);
      background: rgba(8, 16, 28, 0.56);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-shrink: 0;
    }
    .inspector-title { font-size: 0.86rem; font-weight: 700; color: var(--gold); letter-spacing: 0.02em; }
    .inspector-scroll {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 11px 12px 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .insp-card {
      background: rgba(8, 16, 28, 0.64);
      border: 1px solid var(--border-soft);
      border-radius: 11px;
      padding: 10px 11px;
    }
    .insp-card-title {
      font-size: 0.73rem;
      font-weight: 700;
      color: var(--gold);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 8px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
    }
    .talktime-bar {
      display: flex;
      width: 100%;
      height: 11px;
      border-radius: 999px;
      overflow: hidden;
      background: rgba(148, 163, 184, 0.14);
      margin-bottom: 8px;
      gap: 2px;
    }
    .talktime-seg { height: 100%; cursor: pointer; transition: opacity 0.14s ease; }
    .talktime-seg:hover { opacity: 0.82; }
    .talktime-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 4px 6px;
      border-radius: 7px;
      font-size: 0.76rem;
      cursor: pointer;
      color: var(--text);
    }
    .talktime-row:hover { background: rgba(56, 189, 248, 0.08); }
    .talktime-row.active { background: rgba(212, 168, 83, 0.16); color: #fde68a; }
    .bm-list { display: flex; flex-direction: column; gap: 5px; }
    .bm-item {
      display: flex;
      align-items: center;
      gap: 7px;
      padding: 5px 7px;
      border-radius: 8px;
      background: rgba(15, 25, 42, 0.76);
      border: 1px solid var(--border-soft);
      font-size: 0.74rem;
      color: var(--text);
      text-align: left;
      width: 100%;
      cursor: pointer;
    }
    .bm-item:hover { border-color: var(--cyan); background: rgba(56, 189, 248, 0.12); }
    .bm-ts { font-family: var(--mono); font-size: 0.70rem; color: var(--cyan); flex-shrink: 0; }
    .bm-pill {
      font-size: 0.68rem;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 999px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .bm-pill.high { background: rgba(239, 68, 68, 0.22); color: #fecaca; border: 1px solid rgba(248, 113, 113, 0.55); }
    .bm-pill.med { background: rgba(212, 168, 83, 0.16); color: #fde68a; border: 1px solid rgba(212, 168, 83, 0.42); }
    .insp-exports-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 5px;
    }
    .insp-exports-grid .export-chip {
      justify-content: center;
      text-align: center;
      padding: 5px 6px;
      font-size: 0.71rem;
      border-radius: 7px;
      cursor: pointer;
    }
    /* Native Document Preview & Download Modal */
    dialog.doc-viewer-dialog {
      width: min(1080px, calc(100vw - 32px));
      height: min(88vh, 860px);
      max-width: none;
      max-height: none;
      padding: 0;
      border-radius: 14px;
      background: var(--card-solid);
      border: 1px solid rgba(212, 168, 83, 0.45);
      color: var(--text);
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.72);
      overflow: hidden;
      overscroll-behavior: contain;
    }
    dialog.doc-viewer-dialog[open] { display: flex; flex-direction: column; }
    dialog.doc-viewer-dialog::backdrop {
      overflow: hidden;
      overscroll-behavior: contain;
      background: rgba(4, 9, 18, 0.78);
      backdrop-filter: blur(4px);
    }
    .doc-viewer-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      padding: 12px 16px;
      border-bottom: 1px solid var(--border);
      background: rgba(7, 14, 26, 0.96);
    }
    .doc-viewer-title-wrap { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
    .doc-viewer-title { margin: 0; font-size: 0.98rem; color: #fde68a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .doc-viewer-meta { font-size: 0.73rem; color: var(--muted); }
    .doc-viewer-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .doc-viewer-tabs {
      display: flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
      padding: 8px 16px;
      border-bottom: 1px solid var(--border-soft);
      background: rgba(11, 20, 36, 0.92);
    }
    .doc-viewer-tab {
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      border: 1px solid var(--border-soft);
      background: rgba(255, 255, 255, 0.04);
      color: var(--muted);
      cursor: pointer;
    }
    .doc-viewer-tab:hover { color: var(--text); border-color: rgba(212, 168, 83, 0.5); }
    .doc-viewer-tab.active { color: #09111f; background: #fde68a; border-color: #fde68a; }
    .doc-viewer-stage {
      flex: 1;
      min-height: 0;
      position: relative;
      overflow: auto;
      background: #101722;
      display: flex;
      flex-direction: column;
    }
    .doc-viewer-frame { width: 100%; height: 100%; border: 0; flex: 1; background: #141923; }
    .doc-viewer-pre {
      margin: 0;
      padding: 20px 24px;
      flex: 1;
      overflow: auto;
      font-family: var(--mono);
      font-size: 0.82rem;
      line-height: 1.55;
      color: #e2e8f0;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .doc-viewer-md {
      max-width: 860px;
      width: 100%;
      margin: 18px auto;
      padding: 26px 32px;
      background: #fcfbf7;
      color: #0f172a;
      border-radius: 8px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
      font-family: Georgia, serif;
      line-height: 1.62;
      font-size: 0.93rem;
    }
    .doc-viewer-md h1, .doc-viewer-md h2, .doc-viewer-md h3 { margin: 14px 0 8px; color: #0b1320; }
    .doc-viewer-md pre { background: #eef2f7; padding: 10px 12px; border-radius: 6px; overflow: auto; font-size: 0.8rem; }
    .doc-viewer-md code { background: #eef2f7; padding: 1px 4px; border-radius: 4px; font-size: 0.85em; }
    .doc-viewer-md hr { border: 0; border-top: 1px solid #cbd5e1; margin: 16px 0; }
    .vq-bar {
      display: none;
      flex-direction: column;
      gap: 8px;
      padding: 10px 14px;
      background: rgba(15, 25, 42, 0.96);
      border-bottom: 1px solid rgba(212, 168, 83, 0.36);
      max-height: 240px;
      overflow: auto;
      flex-shrink: 0;
    }
    .vq-bar.open { display: flex; }
    .vq-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .vq-head strong { font-size: 0.79rem; color: #fde68a; }
    .vq-card {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 8px 10px;
      border-radius: 9px;
      background: rgba(8, 16, 28, 0.78);
      border: 1px solid var(--border-soft);
    }
    .vq-prompt { font-size: 0.79rem; font-weight: 600; color: var(--text); }
    .vq-quote { font-size: 0.74rem; color: var(--muted); font-style: italic; }
    .vq-opts { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
    .vq-opt-btn {
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.72rem;
      font-weight: 600;
      border: 1px solid rgba(212, 168, 83, 0.42);
      background: rgba(212, 168, 83, 0.12);
      color: #fde68a;
      cursor: pointer;
    }
    .vq-opt-btn:hover { background: #fde68a; color: #08101c; }
    .vq-custom-row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .vq-custom-row input { flex: 1; min-width: 170px; padding: 4px 8px; font-size: 0.75rem; }
    .insp-tags-toggle {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: transparent;
      border: 0;
      padding: 0;
      color: var(--gold);
      font-size: 0.73rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      cursor: pointer;
    }
    .insp-tags-toggle:hover { background: transparent; box-shadow: none; color: #fde68a; }
    .insp-tags-body.collapsed { display: none; }
    .status-toast-strip {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      min-height: 0;
    }
    .status-toast-strip:empty { display: none; }

    /* Left Vault Explorer */
    .explorer {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 15px;
      display: flex;
      flex-direction: column;
      min-height: 420px;
      overflow: hidden;
    }
    .explorer-head {
      padding: 14px;
      border-bottom: 1px solid var(--border-soft);
      display: flex;
      flex-direction: column;
      gap: 9px;
      background: rgba(8,16,28,0.5);
    }
    .explorer-head-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .explorer-title { font-size: 0.96rem; font-weight: 700; color: var(--gold); }
    .explorer-search { width: 100%; }
    .account-chips {
      display: flex;
      gap: 5px;
      overflow-x: auto;
      padding-bottom: 2px;
      scrollbar-width: thin;
    }
    .acct-chip {
      flex-shrink: 0;
      padding: 4px 9px;
      border-radius: 999px;
      font-size: 0.73rem;
      font-weight: 600;
      border: 1px solid var(--border-soft);
      background: rgba(8,16,28,0.7);
      color: var(--muted);
      cursor: pointer;
    }
    .acct-chip.active {
      background: var(--gold-soft);
      color: var(--gold);
      border-color: var(--gold);
    }
    .vault-list {
      overflow-y: auto;
      flex: 1;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .vault-item {
      text-align: left;
      width: 100%;
      display: flex;
      flex-direction: column;
      align-items: stretch;
      gap: 5px;
      padding: 10px 12px;
      border-radius: 11px;
      border: 1px solid var(--border-soft);
      background: rgba(8,16,28,0.62);
      color: var(--text);
      cursor: pointer;
      transition: border-color 0.14s ease, background 0.14s ease;
    }
    .vault-item:hover { border-color: rgba(212,168,83,0.45); background: rgba(15,27,48,0.85); }
    .vault-item.has-safety { box-shadow: inset 3px 0 0 rgba(248, 113, 113, 0.72); }
    .vault-item.active {
      border-color: var(--gold);
      background: rgba(212,168,83,0.14);
      box-shadow: inset 3px 0 0 var(--gold), 0 4px 16px rgba(0,0,0,0.28);
    }
    .vi-title {
      font-weight: 650;
      font-size: 0.87rem;
      color: var(--text);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .vi-meta {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-size: 0.74rem;
      color: var(--muted);
    }
    .vi-badges { display: flex; gap: 5px; flex-wrap: wrap; }
    .mini-tag {
      font-size: 0.67rem;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(148,163,184,0.14);
      color: var(--muted);
    }
    .mini-tag.court { background: rgba(212,168,83,0.18); color: var(--gold); }
    .mini-tag.draft { background: rgba(148,163,184,0.16); color: #cbd5e1; }
    .mini-tag.live { background: rgba(52,211,153,0.16); color: var(--green); }
    .mini-tag.audio { background: rgba(56,189,248,0.16); color: var(--cyan); }
    .mini-tag.deleted { background: rgba(248,113,113,0.16); color: #fca5a5; }
    .mini-tag.topic { background: rgba(56,189,248,0.14); color: #bae6fd; border: 1px solid rgba(56,189,248,0.26); }
    .mini-tag.topic-legal { background: rgba(212,168,83,0.16); color: #fde68a; border: 1px solid rgba(212,168,83,0.34); }
    .mini-tag.topic-civic { background: rgba(96,165,250,0.18); color: #bfdbfe; border: 1px solid rgba(96,165,250,0.34); }
    .mini-tag.topic-medical { background: rgba(52,211,153,0.16); color: #a7f3d0; border: 1px solid rgba(52,211,153,0.34); }
    .mini-tag.topic-consumer { background: rgba(251,146,60,0.16); color: #fed7aa; border: 1px solid rgba(251,146,60,0.34); }
    .mini-tag.topic-personal { background: rgba(244,114,182,0.16); color: #fbcfe8; border: 1px solid rgba(244,114,182,0.34); }
    .mini-tag.safety {
      background: rgba(239, 68, 68, 0.22);
      color: #fecaca;
      border: 1px solid rgba(248, 113, 113, 0.62);
    }
    .mini-tag.emotion {
      background: rgba(245, 158, 11, 0.16);
      color: #fde68a;
      border: 1px solid rgba(245, 158, 11, 0.40);
    }
    .mini-tag.audio-event { background: rgba(167,139,250,0.16); color: #ddd6fe; border: 1px solid rgba(167,139,250,0.30); }
    .mini-tag.custom { background: rgba(45,212,191,0.16); color: #99f6e4; border: 1px solid rgba(45,212,191,0.35); }
    .mini-tag.transcribing {
      background: rgba(192,132,252,0.24);
      color: #f3e8ff;
      border: 1px solid rgba(192,132,252,0.65);
      animation: tx-pulse 1.5s ease-in-out infinite;
    }

    /* Local Cached Account Avatars */
    .acct-avatar-xs {
      width: 18px; height: 18px; border-radius: 50%; object-fit: cover; flex-shrink: 0;
      border: 1px solid rgba(212,168,83,0.55); background: #0f192a;
    }
    .acct-avatar-sm {
      width: 26px; height: 26px; border-radius: 50%; object-fit: cover; flex-shrink: 0;
      border: 1.5px solid rgba(212,168,83,0.62); background: #0f192a;
    }
    .acct-avatar-md {
      width: 38px; height: 38px; border-radius: 50%; object-fit: cover; flex-shrink: 0;
      border: 1.5px solid rgba(212,168,83,0.62); background: #0f192a;
      box-shadow: 0 2px 10px rgba(0,0,0,0.35);
    }
    .vi-account-wrap {
      display: inline-flex; align-items: center; gap: 6px; min-width: 0; overflow: hidden;
    }
    .vi-account-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .vi-top-row {
      display: flex; align-items: center; justify-content: space-between; gap: 7px;
    }
    .vi-gist {
      font-size: 0.74rem; color: #9fb0c8; line-height: 1.35;
      overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
    }

    /* Per-Recording Lifecycle Status Pills */
    .lc-pill {
      display: inline-flex; align-items: center; gap: 5px;
      font-size: 0.67rem; font-weight: 700; padding: 2px 7px; border-radius: 999px;
      letter-spacing: 0.02em; flex-shrink: 0; border: 1px solid transparent;
    }
    .lc-pill.lc-downloading {
      background: rgba(56,189,248,0.22); color: #bae6fd; border-color: rgba(56,189,248,0.6);
      animation: tx-pulse 1.5s ease-in-out infinite;
    }
    .lc-pill.lc-transcribing {
      background: rgba(192,132,252,0.24); color: #f3e8ff; border-color: rgba(192,132,252,0.65);
      animation: tx-pulse 1.5s ease-in-out infinite;
    }
    .lc-pill.lc-analyzing {
      background: rgba(212,168,83,0.22); color: #fde68a; border-color: rgba(212,168,83,0.6);
      animation: tx-pulse 1.5s ease-in-out infinite;
    }
    .lc-pill.lc-complete {
      background: rgba(52,211,153,0.16); color: #a7f3d0; border-color: rgba(52,211,153,0.44);
    }
    .lc-pill.lc-draft {
      background: rgba(56,189,248,0.11); color: #cbd5e1; border-color: rgba(148,163,184,0.32);
    }
    .lc-pill.lc-pending {
      background: rgba(148,163,184,0.10); color: #94a3b8; border-color: rgba(148,163,184,0.26);
    }
    .lc-pill.lc-error {
      background: rgba(239,68,68,0.22); color: #fecaca; border-color: rgba(248,113,113,0.58);
    }

    /* Batch Smart-Title Progress Bar */
    .batch-analyze-bar {
      display: none;
      padding: 7px 9px;
      border-radius: 9px;
      background: rgba(212,168,83,0.10);
      border: 1px solid rgba(212,168,83,0.36);
      font-size: 0.74rem;
      color: #fde68a;
    }
    .batch-analyze-bar.visible { display: block; }

    /* Inline Title Rename & Smart Title Suggestion Bar */
    .studio-title-main {
      display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
      min-width: 260px; flex: 1 1 320px;
    }
    .speaker-reanalyze-bar {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      padding: 9px 18px;
      border-bottom: 1px solid rgba(56, 189, 248, 0.36);
      background: linear-gradient(90deg, rgba(56, 189, 248, 0.13), rgba(212, 168, 83, 0.12));
      font-size: 0.80rem;
      color: #e0f2fe;
    }
    .speaker-reanalyze-bar.visible { display: flex; }
    .reanalyze-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(270px, 1fr));
      gap: 12px;
    }
    .reanalyze-card {
      padding: 11px 13px;
      border-radius: 10px;
      background: rgba(8, 16, 28, 0.72);
      border: 1px solid var(--border-soft);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .reanalyze-card h4 {
      margin: 0;
      font-size: 0.84rem;
      color: var(--gold);
    }
    .inline-rename-form {
      display: none; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 4px;
    }
    .inline-rename-form.open { display: flex; }
    .inline-rename-form input { min-width: 260px; flex: 1; padding: 6px 10px; font-size: 0.90rem; }
    .smart-title-bar {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      margin-top: 9px;
      padding: 7px 11px;
      border-radius: 10px;
      background: rgba(212, 168, 83, 0.10);
      border: 1px solid rgba(212, 168, 83, 0.36);
      font-size: 0.80rem;
    }
    .smart-title-bar.visible { display: flex; }

    /* Gist, Sentiment, Vibe & Forensics Summary Card */
    .gist-card {
      border-bottom: 1px solid var(--border-soft);
      background: linear-gradient(180deg, rgba(13, 24, 41, 0.90), rgba(9, 17, 30, 0.92));
      padding: 8px 14px;
      flex-shrink: 0;
    }
    .gist-body {
      margin-top: 10px;
      max-height: 260px;
      overflow-y: auto;
      padding-right: 4px;
    }
    .gist-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      cursor: pointer;
      user-select: none;
      margin: -6px -8px;
      padding: 6px 8px;
      border-radius: 8px;
      transition: background 0.14s ease;
    }
    .gist-head:hover {
      background: rgba(56, 189, 248, 0.07);
    }
    .gist-head-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .gist-title { font-size: 0.86rem; font-weight: 700; color: var(--gold); letter-spacing: 0.02em; }
    .sentiment-pill {
      font-size: 0.72rem; font-weight: 700; padding: 2px 9px; border-radius: 999px;
      background: rgba(56,189,248,0.16); color: #bae6fd; border: 1px solid rgba(56,189,248,0.38);
    }
    .sentiment-pill.high {
      background: rgba(239,68,68,0.22); color: #fecaca; border-color: rgba(248,113,113,0.58);
    }
    .sentiment-pill.tense {
      background: rgba(245,158,11,0.18); color: #fde68a; border-color: rgba(245,158,11,0.44);
    }
    .sentiment-pill.warm {
      background: rgba(52,211,153,0.16); color: #a7f3d0; border-color: rgba(52,211,153,0.42);
    }
    .engine-pill {
      font-size: 0.69rem; padding: 2px 7px; border-radius: 999px;
      background: rgba(148,163,184,0.12); color: var(--muted); border: 1px solid var(--border-soft);
    }
    .gist-body { margin-top: 10px; display: flex; flex-direction: column; gap: 10px; }
    .gist-body.collapsed { display: none; }
    .gist-summary-text {
      margin: 0; font-size: 0.89rem; line-height: 1.54; color: #f1f5f9;
    }
    .gist-vibe-row {
      display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
      font-size: 0.81rem; color: #cbd5e1;
      padding: 7px 10px; border-radius: 9px;
      background: rgba(8,16,28,0.64); border: 1px solid var(--border-soft);
    }
    .gist-flags { display: flex; flex-direction: column; gap: 7px; }
    .flag-box {
      padding: 9px 11px; border-radius: 10px;
      background: rgba(245, 158, 11, 0.10);
      border: 1px solid rgba(245, 158, 11, 0.42);
    }
    .flag-box.high {
      background: rgba(239, 68, 68, 0.13);
      border-color: rgba(248, 113, 113, 0.58);
    }
    .flag-box-head {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      font-size: 0.79rem; font-weight: 700; color: #fde68a; margin-bottom: 5px;
    }
    .flag-box.high .flag-box-head { color: #fecaca; }
    .flag-quotes { display: flex; flex-direction: column; gap: 4px; }
    .flag-quote-btn {
      text-align: left; width: 100%; justify-content: flex-start;
      padding: 5px 8px; border-radius: 7px; font-weight: 400; font-size: 0.78rem;
      background: rgba(8,16,28,0.68); border: 1px solid var(--border-soft); color: #e2e8f0;
      line-height: 1.4;
    }
    .flag-quote-btn:hover { border-color: var(--cyan); background: rgba(56,189,248,0.12); }
    .flag-quote-ts {
      font-family: var(--mono); font-size: 0.72rem; color: var(--cyan); font-weight: 700; flex-shrink: 0;
    }
    .gist-cols {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 10px;
    }
    .gist-col-box {
      padding: 9px 11px; border-radius: 9px;
      background: rgba(8,16,28,0.62); border: 1px solid var(--border-soft);
    }
    .gist-col-title {
      font-size: 0.72rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;
      color: var(--gold); margin-bottom: 5px;
    }
    .gist-list {
      margin: 0; padding-left: 16px; font-size: 0.80rem; line-height: 1.48; color: #dbeafe;
    }
    .gist-list li { margin-bottom: 3px; }
    @keyframes tx-pulse {
      0%, 100% { box-shadow: 0 0 0 0 rgba(192,132,252,0.45); }
      50% { box-shadow: 0 0 0 4px rgba(192,132,252,0.0); }
    }
    .studio-tags-bar {
      margin-top: 8px;
      width: 100%;
      display: flex;
      align-items: center;
      gap: 5px 6px;
      flex-wrap: wrap;
    }
    .studio-tag-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 0.72rem;
      font-weight: 700;
      padding: 2px 9px;
      border-radius: 999px;
      cursor: pointer;
    }
    .studio-tag-pill button {
      border: 0; background: transparent; color: inherit; padding: 0 2px; font-size: 0.85rem; line-height: 1;
    }
    .tx-live-note {
      display: none;
      align-items: center;
      gap: 11px;
      margin-top: 10px;
      padding: 9px 12px;
      border-radius: 10px;
      background: linear-gradient(90deg, rgba(192,132,252,0.16), rgba(56,189,248,0.14));
      border: 1px solid rgba(192,132,252,0.52);
      font-size: 0.82rem;
      color: #f3e8ff;
    }
    .tx-live-note.visible { display: flex; }
    .global-tx-banner {
      display: none;
      margin-bottom: 12px;
      padding: 9px 14px;
      border-radius: 13px;
      background: linear-gradient(90deg, rgba(88,28,135,0.42), rgba(15,25,42,0.96));
      border: 1px solid rgba(192,132,252,0.52);
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    .global-tx-banner.visible { display: flex; }
    .vi-snippet {
      font-size: 0.76rem;
      color: #cbd5e1;
      background: rgba(56,189,248,0.08);
      border-left: 2px solid var(--cyan);
      padding: 4px 7px;
      border-radius: 4px;
      line-height: 1.35;
    }

    /* Right Studio Pane */
    .studio-pane {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 15px;
      display: flex;
      flex-direction: column;
      min-height: 420px;
      overflow: hidden;
    }
    .studio-empty {
      padding: 56px 28px;
      text-align: center;
      color: var(--muted);
    }
    .studio-head {
      padding: 10px 14px 9px;
      border-bottom: 1px solid var(--border-soft);
      background: rgba(8,16,28,0.62);
      flex-shrink: 0;
    }
    .studio-title-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    .studio-title { margin: 0; font-size: 1.04rem; color: var(--text); }
    .studio-meta {
      margin-top: 3px;
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      font-size: 0.74rem;
      color: var(--muted);
    }

    /* Docked Bottom DAW Audio Player + Speaker-Colored Waveform + Labeled Forensic Pins (Concept B + C) */
    .player-dock {
      flex-shrink: 0;
      z-index: 15;
      padding: 9px 14px 10px;
      background: linear-gradient(180deg, rgba(10, 19, 34, 0.98), rgba(7, 14, 26, 0.99));
      border-top: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      gap: 6px;
      box-shadow: 0 -8px 24px rgba(0, 0, 0, 0.34);
    }
    .waveform-flag-pills {
      position: relative;
      height: 22px;
      margin: 0 64px;
      display: none;
    }
    .waveform-flag-pills.visible { display: block; }
    .wf-flag-pill {
      position: absolute;
      top: 0;
      transform: translateX(-50%);
      padding: 1px 7px;
      border-radius: 999px;
      font-size: 0.67rem;
      font-weight: 700;
      white-space: nowrap;
      cursor: pointer;
      border: 1px solid rgba(245, 158, 11, 0.55);
      background: rgba(245, 158, 11, 0.16);
      color: #fde68a;
      max-width: 150px;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .wf-flag-pill.high {
      border-color: rgba(248, 113, 113, 0.68);
      background: rgba(239, 68, 68, 0.24);
      color: #fecaca;
    }
    .wf-flag-pill:hover { filter: brightness(1.16); z-index: 5; }
    /* Floating Glass Highlight-to-Listen Popover (Concept B) */
    .highlight-popover {
      display: none;
      position: fixed;
      z-index: 80;
      align-items: center;
      gap: 5px;
      padding: 5px 8px;
      border-radius: 10px;
      background: rgba(11, 22, 40, 0.96);
      border: 1px solid rgba(56, 189, 248, 0.55);
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
      backdrop-filter: blur(10px);
    }
    .highlight-popover.visible { display: inline-flex; }
    .player-controls {
      display: flex;
      align-items: center;
      gap: 7px;
      flex-wrap: wrap;
    }
    .now-speaking-pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.75rem;
      font-weight: 700;
      background: rgba(56, 189, 248, 0.13);
      border: 1px solid rgba(56, 189, 248, 0.38);
      color: #e0f2fe;
      max-width: 280px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      cursor: pointer;
    }
    .now-speaking-pill:hover { background: rgba(56, 189, 248, 0.24); border-color: var(--cyan); }
    .eq-bars {
      display: inline-flex;
      align-items: flex-end;
      gap: 2px;
      height: 11px;
      flex-shrink: 0;
    }
    .eq-bars span {
      width: 2.5px;
      height: 4px;
      border-radius: 2px;
      background: var(--cyan);
      transition: height 0.18s ease;
    }
    .now-speaking-pill.is-playing .eq-bars span {
      animation: eq-bounce 0.75s ease-in-out infinite alternate;
    }
    .now-speaking-pill.is-playing .eq-bars span:nth-child(2) { animation-delay: 0.18s; background: var(--gold); }
    .now-speaking-pill.is-playing .eq-bars span:nth-child(3) { animation-delay: 0.36s; }
    @keyframes eq-bounce {
      0% { height: 3px; }
      100% { height: 11px; }
    }
    .waveform-wrap {
      position: relative;
      flex: 1;
      height: 40px;
      border-radius: 9px;
      background: rgba(5, 11, 20, 0.84);
      border: 1px solid rgba(148, 163, 184, 0.20);
      overflow: hidden;
      cursor: pointer;
      user-select: none;
    }
    .waveform-wrap:hover { border-color: rgba(212, 168, 83, 0.48); }
    .waveform-canvas {
      width: 100%;
      height: 100%;
      display: block;
    }
    .waveform-hover-tip {
      position: absolute;
      top: 3px;
      padding: 1px 6px;
      border-radius: 5px;
      background: rgba(8, 16, 28, 0.94);
      border: 1px solid var(--border);
      color: #f8fafc;
      font-family: var(--mono);
      font-size: 0.69rem;
      pointer-events: none;
      display: none;
      white-space: nowrap;
      transform: translateX(-50%);
      z-index: 4;
    }
    .kbd-legend {
      display: none;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding: 6px 10px;
      border-radius: 8px;
      background: rgba(8, 16, 28, 0.78);
      border: 1px solid var(--border-soft);
      font-size: 0.73rem;
      color: var(--muted);
    }
    .kbd-legend.open { display: flex; }
    .kbd-key {
      display: inline-block;
      padding: 1px 6px;
      border-radius: 5px;
      font-family: var(--mono);
      font-size: 0.70rem;
      font-weight: 700;
      color: var(--gold);
      background: rgba(212, 168, 83, 0.14);
      border: 1px solid rgba(212, 168, 83, 0.36);
      margin-right: 3px;
    }
    .player-scrub-row {
      display: flex;
      align-items: center;
      gap: 10px;
      width: 100%;
    }
    .player-time {
      font-family: var(--mono);
      font-size: 0.78rem;
      color: var(--cyan);
      min-width: 54px;
    }
    .player-time.right { text-align: right; color: var(--muted); }
    input[type="range"].scrubber {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      opacity: 0;
      margin: 0;
      cursor: pointer;
      z-index: 2;
    }
    /* In-Transcript Speaker Chips & Quick Filter Bar */
    .tx-filter-bar {
      padding: 8px 18px;
      border-bottom: 1px solid var(--border-soft);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      background: rgba(8, 16, 28, 0.28);
    }
    .tx-speaker-chips {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
      flex: 1;
      min-width: 220px;
    }
    .sp-filter-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      border: 1px solid var(--border-soft);
      background: rgba(8, 16, 28, 0.74);
      color: var(--muted);
      cursor: pointer;
    }
    .sp-filter-chip:hover { color: var(--text); border-color: rgba(212, 168, 83, 0.45); }
    .sp-filter-chip.active {
      background: rgba(212, 168, 83, 0.18);
      border-color: var(--gold);
      color: #fde68a;
    }
    .sp-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
    .tx-search-box {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .tx-search-box input {
      width: 195px;
      padding: 5px 10px;
      font-size: 0.79rem;
    }
    mark.tx-hit {
      background: rgba(212, 168, 83, 0.34);
      color: #fef3c7;
      border-radius: 3px;
      padding: 0 2px;
    }
    .highlight-bar {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      padding: 8px 12px;
      border-radius: 10px;
      background: linear-gradient(90deg, rgba(56,189,248,0.16), rgba(212,168,83,0.16));
      border: 1px solid rgba(56,189,248,0.48);
    }
    .highlight-bar.active { display: flex; }
    .highlight-preview {
      font-size: 0.80rem;
      color: var(--text);
      max-width: 460px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .highlight-hint {
      font-size: 0.76rem;
      color: var(--muted);
    }

    /* Transcript Toolbar & Drawers */
    .tx-toolbar {
      padding: 10px 18px;
      border-bottom: 1px solid var(--border-soft);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      background: rgba(8,16,28,0.34);
    }
    .segmented {
      display: inline-flex;
      background: #070e18;
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 2px;
    }
    .segmented button {
      border: 0;
      background: transparent;
      color: var(--muted);
      padding: 6px 12px;
      border-radius: 7px;
      font-size: 0.80rem;
    }
    .segmented button.active {
      background: linear-gradient(135deg, #d4a853, #b98934);
      color: #08101c;
    }
    .tx-toolbar { flex-shrink: 0; padding: 7px 14px; }
    .tx-filter-bar { flex-shrink: 0; padding: 6px 14px; }
    .speaker-reanalyze-bar { flex-shrink: 0; }
    .exports-row {
      padding: 0;
      border-bottom: 0;
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 5px;
      background: transparent;
    }
    .tool-drawer {
      display: none;
      flex-shrink: 0;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border);
      background: rgba(13,24,41,0.92);
    }
    .tool-drawer.open { display: block; }
    .drawer-grid {
      display: flex;
      align-items: flex-end;
      gap: 10px;
      flex-wrap: wrap;
    }
    .field { display: flex; flex-direction: column; gap: 4px; }
    .field label { font-size: 0.73rem; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }

    /* Editorial Two-Column Gutter Follow-Along Transcript (Concept B + C) */
    .tx-body {
      padding: 8px 14px 22px;
      user-select: text;
    }
    .turn-card {
      position: relative;
      display: grid;
      grid-template-columns: 186px minmax(0, 1fr) auto;
      gap: 4px 12px;
      align-items: start;
      padding: 9px 12px;
      border-radius: 10px;
      border: 1px solid transparent;
      border-bottom-color: rgba(148, 163, 184, 0.08);
      background: transparent;
      margin-bottom: 2px;
      overflow: hidden;
      transition: border-color 0.16s ease, background 0.16s ease, box-shadow 0.16s ease;
    }
    .turn-card:hover {
      background: rgba(15, 27, 48, 0.42);
      border-color: rgba(148, 163, 184, 0.14);
    }
    .turn-card.is-editing {
      display: block;
      border-color: var(--gold);
      background: rgba(13, 24, 41, 0.85);
      margin-bottom: 8px;
    }
    @media (max-width: 740px) {
      .turn-card { display: block; padding: 10px 12px; }
      .turn-gutter { flex-direction: row; align-items: center; margin-bottom: 5px; }
    }
    .turn-gutter {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 4px;
      min-width: 0;
    }
    .turn-actions {
      opacity: 0.45;
      transition: opacity 0.14s ease;
    }
    .turn-card:hover .turn-actions,
    .turn-card.playing .turn-actions,
    .turn-card:focus-within .turn-actions {
      opacity: 1;
    }
    .turn-card.deferred-render {
      content-visibility: auto;
      contain-intrinsic-size: auto none auto 66px;
    }
    .turn-card.playing {
      border-color: rgba(56, 189, 248, 0.78);
      background: linear-gradient(90deg, rgba(56,189,248,0.16), rgba(212,168,83,0.08));
      box-shadow: inset 3.5px 0 0 var(--cyan), 0 0 0 1px rgba(56,189,248,0.22), 0 8px 24px rgba(0,0,0,0.32);
      margin: 4px 0 6px;
    }
    .turn-card.playing::after {
      content: "";
      position: absolute;
      left: 0;
      bottom: 0;
      height: 3px;
      width: var(--turn-progress, 0%);
      background: linear-gradient(90deg, var(--cyan), var(--gold));
      pointer-events: none;
    }
    .court-page.deferred-render {
      content-visibility: auto;
      contain-intrinsic-size: auto none auto 640px;
    }
    .turn-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 6px;
      flex-wrap: wrap;
    }
    .turn-head-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .speaker-pill {
      font-size: 0.76rem;
      font-weight: 700;
      padding: 2px 9px;
      border-radius: 999px;
      border: 1px solid rgba(212,168,83,0.42);
      background: rgba(212,168,83,0.14);
      color: var(--gold);
    }
    .speaker-pill.sp-1 { background: rgba(56,189,248,0.16); border-color: rgba(56,189,248,0.42); color: #7dd3fc; }
    .speaker-pill.sp-2 { background: rgba(52,211,153,0.15); border-color: rgba(52,211,153,0.40); color: #6ee7b7; }
    .speaker-pill.sp-3 { background: rgba(192,132,252,0.16); border-color: rgba(192,132,252,0.42); color: #d8b4fe; }
    .speaker-pill.sp-4 { background: rgba(251,191,36,0.16); border-color: rgba(251,191,36,0.42); color: #fcd34d; }
    .ts-btn {
      font-family: var(--mono);
      font-size: 0.74rem;
      padding: 2px 7px;
      border-radius: 6px;
      border: 1px solid rgba(56,189,248,0.3);
      background: rgba(56,189,248,0.09);
      color: var(--cyan);
      cursor: pointer;
    }
    .ts-btn:hover { background: rgba(56,189,248,0.22); }
    .edited-badge {
      font-size: 0.68rem;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(52,211,153,0.16);
      color: var(--green);
      font-weight: 700;
    }
    .turn-text {
      font-size: 0.94rem;
      line-height: 1.62;
      color: #edf2fb;
      white-space: pre-wrap;
    }
    .turn-editor {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin-top: 6px;
      padding: 10px;
      border-radius: 9px;
      background: rgba(15,25,42,0.95);
      border: 1px solid var(--gold);
    }
    .turn-editor textarea { width: 100%; min-height: 76px; line-height: 1.5; resize: vertical; }

    /* Court-Reporter Transcript Sheet (25 lines / page) */
    .court-page {
      background: #0a1322;
      border: 1px solid rgba(212,168,83,0.35);
      border-radius: 10px;
      margin-bottom: 18px;
      overflow: hidden;
      font-family: var(--mono);
    }
    .court-page-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 8px 14px;
      background: rgba(212,168,83,0.11);
      border-bottom: 1px solid rgba(212,168,83,0.28);
      font-size: 0.78rem;
      color: var(--gold);
      font-weight: 700;
    }
    .court-lines { padding: 10px 12px; }
    .court-line {
      display: grid;
      grid-template-columns: 32px 1fr auto;
      gap: 10px;
      align-items: baseline;
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 0.84rem;
      line-height: 1.58;
    }
    .court-line:hover { background: rgba(56,189,248,0.07); }
    .court-line.playing {
      background: linear-gradient(90deg, rgba(56,189,248,0.22), rgba(212,168,83,0.10));
      box-shadow: inset 3px 0 0 var(--cyan);
    }
    .court-inline-editor {
      margin: 6px 6px 10px 42px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    }
    .court-ln {
      color: var(--muted);
      text-align: right;
      user-select: none;
      font-size: 0.76rem;
    }
    .court-text { white-space: pre-wrap; color: #edf2fb; }
    .court-line-actions { user-select: none; display: inline-flex; gap: 4px; opacity: 0.75; }
    .court-line:hover .court-line-actions { opacity: 1; }
    .court-banner {
      margin-bottom: 12px;
      padding: 9px 12px;
      border-radius: 9px;
      background: rgba(212,168,83,0.09);
      border: 1px solid rgba(212,168,83,0.28);
      font-size: 0.78rem;
      color: #e2e8f0;
    }

    /* Accounts & Live Auto-Sync */
    .accounts-list { display: flex; flex-direction: column; gap: 10px; }
    .account-row {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      background: rgba(8,16,28,0.72);
      border: 1px solid var(--border-soft);
      border-radius: 12px;
      padding: 13px 15px;
    }
    .account-row.is-default { border-color: rgba(212,168,83,0.52); background: rgba(212,168,83,0.07); }
    .acct-main { min-width: 240px; flex: 1; }
    .acct-title { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
    .acct-alias { font-weight: 700; font-size: 0.98rem; color: var(--text); }
    .acct-email { font-size: 0.84rem; color: var(--cyan); margin-top: 2px; }
    .acct-meta { font-size: 0.77rem; color: var(--muted); margin-top: 5px; display: flex; gap: 12px; flex-wrap: wrap; }
    .acct-labels { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 7px; }
    .label-pill {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 2px 8px; border-radius: 999px; font-size: 0.73rem; font-weight: 600;
      background: var(--cyan-soft); border: 1px solid rgba(56,189,248,0.34); color: #cdeeff;
    }
    .label-pill button { border: 0; background: transparent; color: #cdeeff; padding: 0 2px; font-size: 0.85rem; }
    .badge-default {
      padding: 2px 7px; border-radius: 999px; font-size: 0.68rem; font-weight: 700;
      background: rgba(212,168,83,0.22); color: var(--gold); border: 1px solid rgba(212,168,83,0.45);
      text-transform: uppercase;
    }
    .badge-profile {
      padding: 2px 7px; border-radius: 999px; font-size: 0.68rem; font-weight: 600;
      background: rgba(52,211,153,0.14); color: var(--green); border: 1px solid rgba(52,211,153,0.35);
    }
    .badge-sync {
      padding: 2px 8px; border-radius: 999px; font-size: 0.68rem; font-weight: 700;
      background: rgba(56,189,248,0.18); color: var(--cyan); border: 1px solid rgba(56,189,248,0.45);
      text-transform: uppercase;
    }
    .acct-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .inline-label-form { display: inline-flex; align-items: center; gap: 6px; }
    .inline-label-form input { width: 135px; padding: 5px 8px; font-size: 0.80rem; }
    .accounts-empty {
      padding: 18px; border-radius: 12px; border: 1px dashed rgba(212,168,83,0.34);
      background: rgba(8,16,28,0.46); text-align: center;
    }

    /* Hosting & Code Boxes */
    .url-list { list-style: none; padding: 0; margin: 10px 0 0; display: flex; flex-direction: column; gap: 8px; }
    .url-item {
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      background: rgba(8,16,28,0.72); border: 1px solid var(--border-soft);
      border-radius: 10px; padding: 9px 12px; font-size: 0.86rem;
    }
    .token-box {
      display: none; margin-top: 10px; background: #050a12; border: 1px solid rgba(56,189,248,0.42);
      border-radius: 10px; padding: 10px 12px; font-size: 0.86rem; color: #e0f2fe;
      word-break: break-all; align-items: center; justify-content: space-between; gap: 10px;
    }
    .codebox {
      background: #050a12; border: 1px solid var(--border-soft); border-radius: 10px;
      padding: 11px 13px; font-family: var(--mono); font-size: 0.81rem; color: #dbeafe;
      overflow-x: auto; white-space: pre;
    }

    /* Connect Account Modal */
    .modal-backdrop {
      position: fixed; inset: 0; z-index: 9000; display: none;
      align-items: center; justify-content: center; padding: 20px;
      background: rgba(4, 9, 17, 0.78); backdrop-filter: blur(5px);
    }
    .modal-backdrop.open { display: flex; }
    .modal-card {
      width: 100%; max-width: 580px; max-height: 92vh; overflow-y: auto;
      background: linear-gradient(160deg, #0f1b2e, #091220);
      border: 1px solid rgba(212,168,83,0.46); border-radius: 18px; padding: 22px;
      box-shadow: 0 24px 64px rgba(0,0,0,0.68);
    }
    .modal-head { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
    .modal-head img { width: 42px; height: 42px; object-fit: contain; }
    .modal-head h2 { margin: 0; font-size: 1.08rem; color: var(--gold); }
    .modal-head p { margin: 3px 0 0; font-size: 0.82rem; color: var(--muted); }
    .modal-note {
      font-size: 0.81rem; line-height: 1.5; color: #cbd5e1;
      background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.26);
      border-radius: 10px; padding: 10px 12px; margin-bottom: 14px;
    }
    .visually-hidden {
      position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
      overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
    }
    .browser-picker {
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
      margin: 0 0 14px;
      background: rgba(8,16,28,0.62);
    }
    .browser-picker legend {
      padding: 0 7px;
      font-size: 0.78rem;
      font-weight: 700;
      color: var(--gold);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .browser-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 8px;
      margin-bottom: 10px;
    }
    .browser-tile {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 10px 11px;
      border-radius: 11px;
      border: 1px solid var(--border-soft);
      background: rgba(15, 25, 42, 0.78);
      cursor: pointer;
      transition: border-color 0.14s ease, background 0.14s ease, box-shadow 0.14s ease;
    }
    .browser-tile:hover { border-color: rgba(56,189,248,0.58); }
    .browser-tile.selected,
    .browser-tile:has(input:checked) {
      border-color: var(--gold);
      background: rgba(212,168,83,0.13);
      box-shadow: 0 0 0 1px rgba(212,168,83,0.4);
    }
    .browser-tile:has(input:focus-visible) { outline: 2px solid var(--cyan); outline-offset: 2px; }
    .browser-tile-top { display: flex; align-items: center; gap: 8px; }
    .browser-tile-name { font-size: 0.85rem; font-weight: 700; color: var(--text); }
    .browser-tile-badges { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; min-height: 18px; }
    .tile-check {
      display: none;
      font-size: 0.68rem;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 999px;
      background: rgba(212,168,83,0.22);
      color: var(--gold);
    }
    .browser-tile.selected .tile-check,
    .browser-tile:has(input:checked) .tile-check { display: inline-flex; }
    .tile-live {
      font-size: 0.67rem;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 999px;
      background: var(--green-soft);
      color: var(--green);
      border: 1px solid rgba(52,211,153,0.42);
    }
    .browser-callout {
      font-size: 0.79rem;
      line-height: 1.48;
      color: #cbd5e1;
      padding: 8px 10px;
      border-radius: 8px;
      background: rgba(8,16,28,0.7);
      border: 1px solid var(--border-soft);
    }
    .live-guide-card {
      margin-top: 10px;
      padding: 11px 12px;
      border-radius: 10px;
      background: rgba(212,168,83,0.09);
      border: 1px solid rgba(212,168,83,0.38);
      display: none;
    }
    .live-guide-card.visible { display: block; }
    .live-guide-title { font-size: 0.82rem; font-weight: 700; color: var(--gold); margin-bottom: 5px; }
    .live-guide-steps { margin: 0 0 9px; padding-left: 18px; font-size: 0.77rem; color: #dbeafe; line-height: 1.5; }
    .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 10px; }
    @media (max-width: 520px) { .form-grid { grid-template-columns: 1fr; } }
    .form-field { display: flex; flex-direction: column; gap: 5px; }
    .form-field label { font-size: 0.75rem; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }
    .check-row { display: flex; align-items: center; gap: 8px; margin: 10px 0 12px; font-size: 0.86rem; cursor: pointer; }
    .check-row input { width: 16px; height: 16px; accent-color: var(--gold); }
    .modal-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
  </style>
</head>
<body class="vault-workspace-mode">
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <button type="button" id="immersive-exit-pill" class="immersive-exit-pill" onclick="toggleImmersiveMode()" title="Exit Immersive Fullscreen (Esc or F)">✕ Exit Fullscreen (Esc)</button>

  <!-- Floating Glass Highlight-to-Listen Popover (Concept B) -->
  <div id="highlight-popover" class="highlight-popover" role="toolbar" aria-label="Highlighted transcript selection actions">
    <button type="button" class="primary xs" onclick="playHighlightedSelection(false)">▶ Play Selection</button>
    <button type="button" class="cyan xs" onclick="playHighlightedSelection(true)" title="Loop selection">⟳ Loop</button>
    <button type="button" class="xs" onclick="saveHighlightedClip()">✂ Clip MP3</button>
    <button type="button" class="ghost xs" onclick="clearHighlightSelection()" title="Dismiss">✕</button>
  </div>

  <div class="app-shell">
    <!-- Far-Left Vertical Icon Navigation Rail (Concept C — reclaims full vertical height) -->
    <nav class="icon-rail" aria-label="Primary studio navigation">
      <button type="button" class="rail-brand-btn" onclick="switchTab('vault')" title="__TITLE__ — Vault &amp; Transcript Studio">
        <img src="/assets/logo.png" alt="__TITLE__" onerror="this.style.display='none'">
      </button>

      <div role="tablist" aria-label="Recorder Studio sections" id="main-tablist" aria-orientation="vertical">
        <button type="button" role="tab" id="tab-btn-vault" aria-selected="true" aria-controls="panel-vault" tabindex="0" onclick="switchTab('vault')" title="Vault &amp; Transcripts">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
          <span class="sr-only">Vault &amp; Transcripts</span>
          <span class="tab-badge" id="badge-vault-count">0</span>
        </button>
        <button type="button" role="tab" id="tab-btn-accounts" aria-selected="false" aria-controls="panel-accounts" tabindex="-1" onclick="switchTab('accounts')" title="Accounts &amp; Auto-Sync">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
          <span class="sr-only">Accounts &amp; Auto-Sync</span>
          <span class="tab-badge" id="badge-acct-count">0</span>
        </button>
        <button type="button" role="tab" id="tab-btn-hosting" aria-selected="false" aria-controls="panel-hosting" tabindex="-1" onclick="switchTab('hosting')" title="Hosting &amp; LAN">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8"/><path d="M3.6 15h16.8"/><path d="M12 3a14 14 0 0 0 0 18"/><path d="M12 3a14 14 0 0 1 0 18"/></svg>
          <span class="sr-only">Hosting &amp; LAN</span>
        </button>
        <button type="button" role="tab" id="tab-btn-health" aria-selected="false" aria-controls="panel-health" tabindex="-1" onclick="switchTab('health')" title="Privacy &amp; Vault Health">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l7 4v5c0 5-3.5 8-7 9-3.5-1-7-4-7-9V7l7-4z"/></svg>
          <span class="sr-only">Privacy &amp; Vault Health</span>
        </button>
      </div>

      <div class="rail-bottom">
        <button type="button" id="autosync-top-pill" class="pill idle rail-status-btn" onclick="switchTab('accounts')" title="Auto-Sync Status (click to manage)">
          <span class="dot"></span>
          <span id="autosync-top-label" class="rail-mini-lbl">Auto-Sync: Idle</span>
        </button>
        <div id="exposure-pill" class="pill local rail-status-btn" title="Network Exposure: LOCAL ONLY">
          <span class="dot"></span>
          <span id="exposure-label" class="rail-mini-lbl">LOCAL ONLY</span>
        </div>
        <button type="button" class="primary rail-add-btn" onclick="openConnectModal()" title="+ Add Account">
          +<span class="sr-only">+ Add Account</span>
        </button>
      </div>
    </nav>

    <div class="app-main">
      <div class="wrap">
        <header class="topbar">
          <div class="brand">
            <img src="/assets/logo.png" alt="__TITLE__" onerror="this.style.display='none'">
            <div>
              <h1>__TITLE__</h1>
              <div class="sub">
                Vault &amp; Transcript Studio · v__VERSION__ ·
                <a href="__CANONICAL_URL__">__CANONICAL_URL__</a> ·
                <a href="__SERVER_MANAGER_URL__">Server Manager</a>
              </div>
            </div>
          </div>
          <div class="topbar-right">
            <button type="button" class="primary sm" onclick="openConnectModal()">+ Add Account</button>
          </div>
        </header>

        <div class="status-toast-strip"><div id="status-toast" class="toast" style="margin:0;"></div></div>

    <div id="loader" class="mokugyo-loader" aria-live="polite">
      <div class="mokugyo-stage">
        <div class="mokugyo-ripple"></div>
        <div class="mokugyo-ripple r2"></div>
        <img class="mokugyo-body" src="/assets/mokugyo.png" alt="">
        <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="">
      </div>
      <div class="muted" id="loader-text">Loading Sanctuary Vault…</div>
    </div>

    <!-- Global Live Sync Progress Banner (visible on every tab) -->
    <div id="global-sync-banner" class="sync-banner" role="status" aria-live="polite">
      <div class="sync-banner-top">
        <div class="sync-banner-left">
          <div id="global-sync-mokugyo" class="mokugyo-stage">
            <div class="mokugyo-ripple"></div>
            <div class="mokugyo-ripple r2"></div>
            <img class="mokugyo-body" src="/assets/mokugyo.png" alt="">
            <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="">
          </div>
          <div style="min-width:0; flex:1;">
            <div id="global-sync-title" class="sync-banner-title">Syncing Google Recorder Vault…</div>
            <div id="global-sync-sub" class="sync-banner-sub">Checking cloud recordings…</div>
          </div>
        </div>
        <div class="sync-pills">
          <span id="global-sync-count" class="sync-stat">0 / 0</span>
          <span id="global-sync-new" class="sync-stat new">↓ New: 0</span>
          <span id="global-sync-ok" class="sync-stat ok">✓ In Vault: 0</span>
          <span id="global-sync-err" class="sync-stat err" style="display:none;">⚠ Errors: 0</span>
          <button type="button" id="global-sync-log-toggle" class="ghost xs" onclick="toggleSyncLogDrawer()">Live Log ▾</button>
          <button type="button" id="global-sync-dismiss" class="ghost xs" style="display:none;" onclick="dismissSyncBanner()">✕ Dismiss</button>
        </div>
      </div>
      <div class="sync-bar-track">
        <div id="global-sync-bar" class="sync-bar-fill indeterminate"></div>
      </div>
      <div id="global-sync-log" class="sync-log" style="display:none;"></div>
    </div>

    <!-- Global Live Transcription Note Banner (when any recording is actively transcribing) -->
    <div id="global-tx-banner" class="global-tx-banner" role="status" aria-live="polite">
      <div class="row" style="gap:10px; min-width:0; flex:1;">
        <div class="mokugyo-stage" style="width:32px; height:32px;">
          <div class="mokugyo-ripple"></div>
          <img class="mokugyo-body" src="/assets/mokugyo.png" alt="" style="width:26px; height:26px;">
          <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="" style="width:22px; height:22px;">
        </div>
        <div style="min-width:0;">
          <div style="font-weight:700; font-size:0.86rem; color:#e9d5ff;" id="global-tx-title">Currently Transcribing on Local GPU…</div>
          <div class="muted" style="font-size:0.78rem; color:#ddd6fe;" id="global-tx-sub"></div>
        </div>
      </div>
      <button type="button" class="cyan xs" id="global-tx-jump-btn" onclick="jumpToActiveTranscription()">Open Recording</button>
    </div>

    <div id="auth-gate" class="auth-gate">
      <strong>Bearer Token Required (Intranet Mode)</strong>
      <p class="muted" style="margin:6px 0 10px;">This request arrived over LAN. Paste the Bearer token generated on the host machine to authenticate this browser session.</p>
      <div class="row">
        <input id="lan-token-input" type="password" placeholder="rsh_..." autocomplete="off" style="flex:1; min-width:220px;">
        <button type="button" class="primary" onclick="saveLanToken()">Authenticate</button>
      </div>
    </div>

    <!-- ================================================================ -->
    <!-- TAB 1: VAULT & TRANSCRIPT STUDIO (CONCEPT B + C HYBRID)          -->
    <!-- ================================================================ -->
    <section id="panel-vault" role="tabpanel" aria-labelledby="tab-btn-vault">
      <div id="studio-grid" class="studio-grid">
        <!-- Left Resizable & Minimizable Vault Explorer -->
        <aside id="vault-explorer-pane" class="explorer" aria-label="Vault recordings list">
          <div class="explorer-head">
            <div class="explorer-head-top">
              <span class="explorer-title" style="white-space:nowrap;">Vault Recordings</span>
              <div class="row" style="gap:5px; flex-wrap:nowrap;">
                <span class="muted" id="vault-filter-count" style="font-size:0.74rem; white-space:nowrap;">—</span>
                <button type="button" class="ghost xs" onclick="loadVaultList()" title="Refresh vault list">↻</button>
                <button type="button" id="btn-minimize-left" class="ghost xs" onclick="toggleLeftPane()" title="Minimize Vault panel">«</button>
              </div>
            </div>
            <button type="button" id="batch-smart-title-btn" class="sm" style="display:none; width:100%; justify-content:center; padding:5px 10px; font-size:0.75rem;" onclick="triggerBatchSmartTitle()" title="Generate concise relevant titles & gists for all timestamp-only recordings">✦ Smart-Title Generic Recordings</button>
            <div id="batch-analyze-bar" class="batch-analyze-bar" role="status" aria-live="polite">
              <div id="batch-analyze-text">Generating smart titles &amp; gists…</div>
              <div class="sync-bar-track" style="margin-top:5px;">
                <div id="batch-analyze-fill" class="sync-bar-fill" style="width:10%;"></div>
              </div>
            </div>
            <input id="vault-search-input" class="explorer-search" type="search" placeholder="Search transcripts, titles, speakers…" oninput="debouncedVaultSearch()">
            <div class="quick-filter-row" role="group" aria-label="Quick vault filters">
              <button type="button" class="qf-chip active" data-qf="all" onclick="setQuickVaultFilter('all')">All</button>
              <button type="button" class="qf-chip qf-danger" data-qf="dv_abuse" onclick="setQuickVaultFilter('dv_abuse')">⚠ Safety</button>
              <button type="button" class="qf-chip" data-qf="court_diarized" onclick="setQuickVaultFilter('court_diarized')">Court</button>
              <button type="button" class="qf-chip" data-qf="google_draft" onclick="setQuickVaultFilter('google_draft')">Draft</button>
            </div>
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:6px;">
              <select id="vault-account-select" aria-label="Filter recordings by account" onchange="onVaultAccountSelect(this.value)" style="width:100%; padding:5px 7px; font-size:0.76rem;">
                <option value="">All Accounts</option>
              </select>
              <select id="vault-tag-select" aria-label="Filter recordings by content tag or status" onchange="onVaultTagSelect(this.value)" style="width:100%; padding:5px 7px; font-size:0.76rem;">
                <option value="">All Tags</option>
              </select>
            </div>
          </div>
          <div id="vault-list" class="vault-list">
            <div class="muted" style="padding:18px; text-align:center;">Loading recordings…</div>
          </div>
        </aside>

        <!-- Left Draggable Splitter -->
        <div id="resizer-left" class="pane-resizer" role="separator" aria-orientation="vertical" aria-label="Resize Vault panel" tabindex="0" title="Drag to resize Vault panel (double-click to reset)"></div>

        <!-- Center Audio + Follow-Along Transcript Hero Stage -->
        <main id="main-content" tabindex="-1" class="studio-pane" aria-label="Recording playback and transcript editor">
          <div id="studio-empty" class="studio-empty">
            <img src="/assets/logo.png" alt="" style="width:56px; height:56px; opacity:0.6; margin-bottom:10px;" onerror="this.style.display='none'">
            <div style="font-size:1.05rem; font-weight:700; color:var(--gold); margin-bottom:6px;">Select a Recording from Your Vault</div>
            <p class="muted" style="max-width:460px; margin:0 auto;">
              Listen with instant scrubbing, <strong>highlight any phrase in the transcript</strong> to hear just that moment, switch between <strong>Speaker Diarization</strong> and <strong>Court-Reporter Style</strong>, or edit text and sync every transcript format automatically.
            </p>
          </div>

          <div id="studio-active" style="display:none;">
            <!-- Razor-Slim Single-Row Recording Header + Layout Controls -->
            <div class="studio-head">
              <div class="studio-title-row">
                <div class="studio-title-main">
                  <img id="studio-account-avatar" class="acct-avatar-sm" alt="" style="display:none;">
                  <h2 id="studio-rec-title" class="studio-title">—</h2>
                  <span id="studio-lifecycle-pill" class="lc-pill lc-draft" style="display:none;"></span>
                  <button type="button" id="studio-rename-btn" class="ghost xs" onclick="startInlineRename()" title="Rename this recording title (modified titles stay permanently)">✎ Rename</button>
                </div>
                <div class="row" style="gap:6px; align-items:center; flex-shrink:0;">
                  <select id="studio-tx-profile" aria-label="GPU transcription quality profile" style="padding:4px 7px; font-size:0.74rem;">
                    <option value="dual" selected>GPU: Dual</option>
                    <option value="court">GPU: Court Max</option>
                    <option value="fast">GPU: Fast</option>
                  </select>
                  <button type="button" id="studio-transcribe-btn" class="cyan xs" onclick="triggerStudioTranscribe()">Transcribe (GPU)</button>
                  <div class="layout-ctrl-group" role="group" aria-label="Workspace layout controls">
                    <button type="button" id="btn-layout-left" class="layout-ctrl-btn active" onclick="toggleLeftPane()" title="Toggle Vault panel">◧</button>
                    <button type="button" id="btn-layout-right" class="layout-ctrl-btn active" onclick="toggleRightPane()" title="Toggle Inspector panel">◨</button>
                    <button type="button" id="btn-layout-theater" class="layout-ctrl-btn" onclick="toggleTheaterMode()" title="Theater Mode — full-width main workspace (T)">⛶ Theater</button>
                    <button type="button" id="btn-layout-fullscreen" class="layout-ctrl-btn" onclick="toggleImmersiveMode()" title="Immersive Fullscreen Mode (F)">⤢</button>
                  </div>
                </div>
              </div>
              <form id="studio-rename-form" class="inline-rename-form" onsubmit="submitInlineRename(event)">
                <input id="studio-rename-input" type="text" placeholder="Enter a clear, descriptive title…" autocomplete="off">
                <button type="submit" class="primary xs">Save Title</button>
                <button type="button" class="ghost xs" onclick="cancelInlineRename()">Cancel</button>
              </form>
              <div id="studio-rec-meta" class="studio-meta"></div>
              <div id="smart-title-bar" class="smart-title-bar">
                <div style="min-width:0; flex:1;">
                  <strong style="color:var(--gold);">✦ Suggested Relevant Title:</strong>
                  <span id="smart-title-text" style="color:var(--text); margin-left:4px;"></span>
                </div>
                <div class="row" style="gap:6px;">
                  <button type="button" class="primary xs" onclick="applySuggestedTitle()">Apply Title</button>
                  <button type="button" class="ghost xs" onclick="refreshStudioAnalysis(true)" title="Re-analyze (uses running local LLM if available)">Re-Analyze</button>
                </div>
              </div>
              <div id="studio-transcribing-note" class="tx-live-note" role="status" aria-live="polite">
                <div class="mokugyo-stage" style="width:30px; height:30px;">
                  <div class="mokugyo-ripple"></div>
                  <img class="mokugyo-body" src="/assets/mokugyo.png" alt="" style="width:24px; height:24px;">
                  <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="" style="width:20px; height:20px;">
                </div>
                <div id="studio-transcribing-note-text">Currently being transcribed on local GPU…</div>
              </div>
            </div>

            <!-- Collapsible Full-Width Summary Accordion Strip (Collapsed by Default, Whole Row Clickable) -->
            <div id="studio-gist-card" class="gist-card" style="display:none;">
              <div id="gist-head-row" class="gist-head" role="button" tabindex="0" aria-expanded="false" title="Click anywhere on this row to expand or hide the summary" onclick="toggleGistCard()" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();toggleGistCard();}">
                <div class="gist-head-left">
                  <span class="gist-title">✦ Gist, Vibe &amp; Forensics Summary</span>
                  <span id="gist-sentiment-pill" class="sentiment-pill">Calm / Neutral</span>
                  <span id="gist-engine-pill" class="engine-pill">Local Analyzer</span>
                  <span id="gist-flags-badge" class="muted" style="font-size:0.73rem;"></span>
                </div>
                <div class="row" style="gap:6px;">
                  <button type="button" id="gist-refresh-btn" class="cyan xs" onclick="event.stopPropagation(); refreshStudioAnalysis(true)" title="Re-run analysis (automatically uses a running local LLM from Roshi Model Manager if loaded)">✦ Refresh / LLM Analyze</button>
                  <button type="button" id="gist-toggle-btn" class="ghost xs" onclick="event.stopPropagation(); toggleGistCard()">Show ▾</button>
                </div>
              </div>
              <div id="gist-body" class="gist-body collapsed"></div>
            </div>

            <!-- Compact Transcript View Switcher + Edit Tools -->
            <div class="tx-toolbar">
              <div class="segmented" role="group" aria-label="Transcript view format">
                <button type="button" id="view-diarization-btn" class="active" onclick="setTranscriptView('diarization')">Speaker Diarization</button>
                <button type="button" id="view-court-btn" onclick="setTranscriptView('court')">Court-Reporter Style</button>
              </div>
              <div class="row" style="gap:5px;">
                <button type="button" id="btn-ai-modify" class="primary xs" onclick="toggleDrawer('ai-modify-drawer')" title="Describe in plain English how to modify speakers, fix wording, or reassign turns (powered by local Qwen3.8-27B)">✦ AI Modify</button>
                <button type="button" class="cyan xs" onclick="toggleDrawer('find-replace-drawer')">Find &amp; Replace</button>
                <button type="button" class="xs" onclick="toggleDrawer('rename-speaker-drawer')">Rename Speaker</button>
                <button type="button" id="btn-reanalyze-speakers" class="xs" onclick="reanalyzeStudioSpeakers('fast')" title="Propagate speaker edits & re-infer speaker names across all turns">✦ Re-Analyze Speakers</button>
                <button type="button" id="btn-reanalyze-audio" class="ghost xs" onclick="toggleDrawer('reanalyze-audio-drawer')" title="Discard unwanted edits or run a full fresh audio re-analysis from scratch">↺ Re-Analyze Audio</button>
              </div>
            </div>

            <!-- Contextual Prompt After Speaker Changes -->
            <div id="speaker-reanalyze-bar" class="speaker-reanalyze-bar" role="status" aria-live="polite">
              <div style="min-width:0; flex:1;">
                <strong style="color:var(--gold);">Speaker updated:</strong>
                Re-analyze diarization across all turns using your updated speaker name(s)?
              </div>
              <div class="row" style="gap:6px;">
                <button type="button" class="primary xs" onclick="reanalyzeStudioSpeakers('fast')">✦ Re-Analyze Speakers (Fast)</button>
                <button type="button" id="btn-gpu-rediarize-roster" class="cyan xs" onclick="reanalyzeStudioSpeakers('gpu_rediarize')">⟳ Re-Diarize with Roster (GPU)</button>
                <button type="button" class="ghost xs" onclick="hideSpeakerReanalyzeBar()">✕</button>
              </div>
            </div>

            <!-- In-Transcript Speaker Chips + Quick Filter Bar -->
            <div id="tx-filter-bar" class="tx-filter-bar" style="display:none;">
              <div id="tx-speaker-chips" class="tx-speaker-chips" role="group" aria-label="Filter turns by speaker"></div>
              <div class="tx-search-box">
                <input id="tx-local-filter" type="search" placeholder="Filter turns… (press /)" aria-label="Filter transcript turns" oninput="onTranscriptLocalFilter(this.value)">
                <span id="tx-filter-match-count" class="muted" style="font-size:0.74rem; white-space:nowrap;"></span>
              </div>
            </div>

            <!-- Natural-Language AI Modify Transcript & Speakers Drawer (Powered by Local LLM via Model Manager) -->
            <div id="ai-modify-drawer" class="tool-drawer">
              <div class="row" style="justify-content:space-between; margin-bottom:8px;">
                <strong style="color:var(--gold); font-size:0.86rem;">✦ Describe How to Modify Transcript or Speakers</strong>
                <button type="button" class="ghost xs" onclick="toggleDrawer('ai-modify-drawer')">Close ✕</button>
              </div>
              <textarea id="ai-modify-input" rows="2" style="width:100%; resize:vertical; line-height:1.45; margin-bottom:8px;" placeholder="Describe any speaker or transcript changes in plain English — e.g., &quot;Rename Father (Client) to Brandon, change Isaac to Isaac (Visitation Supervisor), fix 'OBS reports' to 'supervised visitation reports', and reassign turn 5 to Brandon.&quot;"></textarea>
              <div class="row" style="gap:6px; justify-content:space-between; flex-wrap:wrap;">
                <div class="row" style="gap:5px; flex-wrap:wrap;">
                  <button type="button" class="ghost xs" onclick="prefillAiModify('Rename Father (Client) to Brandon and rename Isaac to Isaac (Visitation Supervisor)')">Example: Rename speakers</button>
                  <button type="button" class="ghost xs" onclick="prefillAiModify('Fix spelling of &quot;OBS reports&quot; to &quot;supervised visitation reports&quot; across the transcript')">Example: Fix phrasing</button>
                </div>
                <div class="row" style="gap:6px;">
                  <button type="button" id="btn-ai-modify-preview" class="cyan sm" onclick="runAiModify(false)">✦ Preview Changes</button>
                  <button type="button" id="btn-ai-modify-apply" class="primary sm" onclick="runAiModify(true)">✓ Apply &amp; Sync All</button>
                </div>
              </div>
              <div id="ai-modify-preview" style="display:none; margin-top:10px; padding:10px 12px; border-radius:10px; background:rgba(8,16,28,0.82); border:1px solid rgba(56,189,248,0.38); font-size:0.80rem;"></div>
              <div class="muted" style="font-size:0.73rem; margin-top:6px;">Non-destructive: every AI-directed edit is logged in <code>correction_history</code>, synced across JSON/TXT/MD/SRT/VTT + Court PDF/DOCX + SQLite FTS5, and reversible via <em>Re-Analyze Audio → Revert Edits</em>.</div>
            </div>

            <!-- Find & Replace Drawer -->
            <div id="find-replace-drawer" class="tool-drawer">
              <div class="drawer-grid">
                <div class="field" style="flex:1; min-width:170px;">
                  <label for="fr-find">Find Text</label>
                  <input id="fr-find" type="text" placeholder="Word or phrase to replace">
                </div>
                <div class="field" style="flex:1; min-width:170px;">
                  <label for="fr-replace">Replace With</label>
                  <input id="fr-replace" type="text" placeholder="Corrected text">
                </div>
                <label class="row" style="gap:5px; font-size:0.80rem; color:var(--muted); padding-bottom:8px; cursor:pointer;">
                  <input id="fr-case" type="checkbox" style="accent-color:var(--gold);"> Case sensitive
                </label>
                <button type="button" class="primary sm" onclick="submitFindReplace()">Replace &amp; Sync All Versions</button>
                <button type="button" class="ghost sm" onclick="toggleDrawer('find-replace-drawer')">Close</button>
              </div>
              <div class="muted" style="font-size:0.75rem; margin-top:6px;">Updates vault JSON/TXT/MD/SRT/VTT/Court files, SQLite FTS5 search, and re-renders linked Court PDF/DOCX/MD/TXT.</div>
            </div>

            <!-- Rename Speaker Drawer -->
            <div id="rename-speaker-drawer" class="tool-drawer">
              <div class="drawer-grid">
                <div class="field" style="min-width:190px;">
                  <label for="rs-from">Current Speaker</label>
                  <select id="rs-from"></select>
                </div>
                <div class="field" style="flex:1; min-width:200px;">
                  <label for="rs-to">New Name / Title</label>
                  <input id="rs-to" type="text" placeholder="e.g. Judge Martinez or Brandon">
                </div>
                <button type="button" class="primary sm" onclick="submitRenameSpeaker()">Rename &amp; Sync All Versions</button>
                <button type="button" class="cyan sm" onclick="reanalyzeStudioSpeakers('gpu_rediarize')" title="Re-run local GPU Nemotron diarization seeded with your current speaker names">⟳ Re-Diarize with Roster (GPU)</button>
                <button type="button" class="ghost sm" onclick="toggleDrawer('rename-speaker-drawer')">Close</button>
              </div>
              <div class="muted" style="font-size:0.75rem; margin-top:6px;">Non-destructively updates speaker labels across every transcript version and linked court deliverables.</div>
            </div>

            <!-- Full Audio Re-Analyze / Reset Unwanted Modifications Drawer -->
            <div id="reanalyze-audio-drawer" class="tool-drawer">
              <div class="row" style="justify-content:space-between; margin-bottom:10px;">
                <strong style="color:var(--gold); font-size:0.88rem;">↺ Re-Analyze Audio or Revert Modifications</strong>
                <button type="button" class="ghost xs" onclick="toggleDrawer('reanalyze-audio-drawer')">Close ✕</button>
              </div>
              <div class="reanalyze-grid">
                <div class="reanalyze-card">
                  <h4>1. Full Fresh GPU Re-Analyze (From Untouched Audio)</h4>
                  <div class="muted" style="font-size:0.76rem;">Runs brand-new local GPU diarization, multi-pass ASR, Court PDF/DOCX rendering, and Gist/Forensics analysis directly from your original SHA-256 audio file.</div>
                  <div class="row" style="gap:8px;">
                    <select id="reanalyze-gpu-profile" style="padding:5px 8px; font-size:0.78rem;">
                      <option value="dual" selected>★ Best Quality (Recommended) — Dual ASR</option>
                      <option value="court">High — Court Multi-Pass Max</option>
                      <option value="fast">Fastest — Quick Single-Pass Draft</option>
                    </select>
                    <label class="row" style="gap:5px; font-size:0.76rem; color:var(--muted); cursor:pointer;">
                      <input type="checkbox" id="reanalyze-keep-roster" style="accent-color:var(--cyan);"> Keep speaker names as roster
                    </label>
                  </div>
                  <label class="row" style="gap:5px; font-size:0.76rem; color:var(--muted); cursor:pointer;">
                    <input type="checkbox" id="reanalyze-reset-title-gpu" style="accent-color:var(--gold);"> Also reset &amp; regenerate Smart Title
                  </label>
                  <div>
                    <button type="button" id="btn-gpu-fresh-reanalyze" class="primary sm" onclick="triggerAudioReanalyze('gpu_fresh')">⟳ Start Full Fresh GPU Re-Analysis</button>
                  </div>
                </div>
                <div class="reanalyze-card">
                  <h4>2. Revert Manual Edits to Original Source (Instant)</h4>
                  <div class="muted" style="font-size:0.76rem;">Discards manual turn/speaker edits back to the untouched original source transcript, re-syncs all exports + FTS5, and refreshes the Gist &amp; tags immediately.</div>
                  <label class="row" style="gap:5px; font-size:0.76rem; color:var(--muted); cursor:pointer;">
                    <input type="checkbox" id="reanalyze-reset-title-instant" style="accent-color:var(--gold);"> Also reset &amp; regenerate Smart Title
                  </label>
                  <div>
                    <button type="button" class="danger sm" onclick="triggerAudioReanalyze('reset_original')">↺ Revert Edits &amp; Re-Analyze Now</button>
                  </div>
                </div>
              </div>
              <div class="muted" style="font-size:0.73rem; margin-top:8px;">Chain-of-custody protected: your original SHA-256 audio file and <code>google_transcript.json</code> backup are never deleted.</div>
            </div>

            <!-- Post-Transcription Verification Questions Bar -->
            <div id="rec-vq-bar" class="vq-bar" aria-label="Post-transcription speaker and identity verification"></div>

            <!-- Dedicated Scrollable Follow-Along Transcript Viewport -->
            <div id="transcript-scroll-wrap" class="transcript-scroll-wrap">
              <div id="tx-sync-toast" class="toast" style="padding:0 14px;"></div>
              <div id="transcript-body" class="tx-body"></div>
            </div>

            <!-- Docked Bottom DAW Audio Player + Speaker-Colored Waveform + Labeled Forensic Pins (Concept B + C) -->
            <div class="player-dock">
              <audio id="studio-audio" preload="none" style="display:none;"></audio>
              <div id="kbd-legend" class="kbd-legend">
                <span><span class="kbd-key">Space</span>Play / Pause</span>
                <span><span class="kbd-key">←</span><span class="kbd-key">→</span>±5s</span>
                <span><span class="kbd-key">J</span><span class="kbd-key">K</span>Prev / Next Turn</span>
                <span><span class="kbd-key">[</span><span class="kbd-key">]</span>Speed</span>
                <span><span class="kbd-key">/</span>Filter</span>
                <span><span class="kbd-key">T</span>Theater</span>
                <span><span class="kbd-key">F</span>Fullscreen</span>
              </div>
              <!-- Dynamic Highlight-to-Listen Selection Bar -->
              <div id="highlight-bar" class="highlight-bar" aria-live="polite">
                <div class="row" style="gap:8px; min-width:0; flex:1;">
                  <span class="mono" id="highlight-range-label" style="color:var(--cyan); font-weight:700; font-size:0.78rem;">00:00 → 00:00</span>
                  <span id="highlight-text-preview" class="highlight-preview"></span>
                </div>
                <div class="row" style="gap:5px;">
                  <button type="button" class="primary xs" onclick="playHighlightedSelection(false)">▶ Play Highlight</button>
                  <button type="button" class="cyan xs" onclick="playHighlightedSelection(true)">⟳ Loop</button>
                  <button type="button" class="xs" onclick="saveHighlightedClip()">✂ Save MP3 Clip</button>
                  <button type="button" class="ghost xs" onclick="clearHighlightSelection()">✕</button>
                </div>
              </div>
              <div id="clip-download-banner" class="toast" style="margin:0; display:none;"></div>

              <div class="player-controls">
                <button type="button" id="play-pause-btn" class="primary sm" onclick="togglePlayPause()" title="Play / Pause (Space)">▶ Play</button>
                <button type="button" class="ghost xs" onclick="jumpTurnDelta(-1)" title="Previous speaker turn (J)">⏮</button>
                <button type="button" class="ghost xs" onclick="seekRelative(-5)" title="Rewind 5 seconds (←)">↺ -5s</button>
                <button type="button" class="ghost xs" onclick="seekRelative(10)" title="Forward 10 seconds (→)">↻ +10s</button>
                <button type="button" class="ghost xs" onclick="jumpTurnDelta(1)" title="Next speaker turn (K)">⏭</button>
                <select id="speed-select" aria-label="Playback speed" onchange="setPlaybackSpeed(this.value)" style="padding:4px 7px; font-size:0.76rem;">
                  <option value="0.75">0.75×</option>
                  <option value="1" selected>1.0×</option>
                  <option value="1.25">1.25×</option>
                  <option value="1.5">1.5×</option>
                  <option value="2">2.0×</option>
                </select>
                <label class="row" style="gap:5px; font-size:0.76rem; color:var(--muted); cursor:pointer; margin-left:2px;">
                  <input type="checkbox" id="follow-turn-cb" checked style="accent-color:var(--cyan);"> Follow
                </label>
                <button type="button" id="now-speaking-pill" class="now-speaking-pill" style="display:none;" onclick="scrollToActiveTurn(true)" title="Click to center the currently playing turn">
                  <span class="eq-bars" aria-hidden="true"><span></span><span></span><span></span></span>
                  <span id="now-speaking-text">—</span>
                </button>
                <button type="button" id="kbd-legend-btn" class="ghost xs" style="margin-left:auto;" onclick="toggleKbdLegend()" title="Keyboard shortcuts">⌨ Keys</button>
              </div>
              <div id="waveform-flag-pills" class="waveform-flag-pills" aria-label="Forensic timeline jump pins"></div>
              <div class="player-scrub-row">
                <span id="player-cur-time" class="player-time">00:00</span>
                <div id="waveform-wrap" class="waveform-wrap" title="Click or drag anywhere on the speaker-colored timeline to jump; red/amber pins mark safety/forensics moments">
                  <canvas id="player-timeline-canvas" class="waveform-canvas"></canvas>
                  <span id="waveform-hover-tip" class="waveform-hover-tip">00:00</span>
                  <input id="player-scrubber" class="scrubber" type="range" aria-label="Audio playback timeline" min="0" max="100" step="0.05" value="0" oninput="onScrubInput(this.value)">
                </div>
                <span id="player-dur-time" class="player-time right">00:00</span>
              </div>
            </div>
          </div>
        </main>

        <!-- Right Draggable Splitter -->
        <div id="resizer-right" class="pane-resizer" role="separator" aria-orientation="vertical" aria-label="Resize Inspector panel" tabindex="0" title="Drag to resize Inspector panel (double-click to reset)"></div>

        <!-- Right Resizable & Minimizable Forensics, Talk-Time, Exports & Tags Inspector Rail (Concept C) -->
        <aside id="inspector-rail" class="inspector-rail" aria-label="Speaker talk-time, forensic bookmarks, exports, and tags">
          <div class="inspector-head">
            <span class="inspector-title">Studio Inspector</span>
            <button type="button" id="btn-minimize-right" class="ghost xs" onclick="toggleRightPane()" title="Minimize Inspector panel">»</button>
          </div>
          <div class="inspector-scroll">
            <div class="insp-card" id="inspector-talktime-card">
              <div class="insp-card-title">Speaker Talk-Time <span class="muted" id="insp-turn-total" style="font-size:0.70rem; text-transform:none;"></span></div>
              <div id="inspector-talktime-bar" class="talktime-bar"></div>
              <div id="inspector-talktime-rows"></div>
            </div>

            <div class="insp-card" id="inspector-bookmarks-card">
              <div class="insp-card-title">Forensic Bookmarks <span class="muted" id="insp-bm-count" style="font-size:0.70rem; text-transform:none;"></span></div>
              <div id="inspector-bookmarks-list" class="bm-list">
                <div class="muted" style="font-size:0.75rem;">Select a recording to view clickable forensic jump bookmarks.</div>
              </div>
            </div>

            <div class="insp-card" id="inspector-exports-card">
              <div class="insp-card-title">Synced Exports</div>
              <div id="studio-exports-row" class="exports-row insp-exports-grid" style="display:none;"></div>
            </div>

            <div class="insp-card" id="inspector-tags-card">
              <button type="button" class="insp-tags-toggle" id="insp-tags-toggle" onclick="toggleInspectorTags()" aria-expanded="false">
                <span>Tags <span id="insp-tags-count" class="muted" style="font-weight:600;">(0)</span></span>
                <span id="insp-tags-arrow">▾</span>
              </button>
              <div id="insp-tags-body" class="insp-tags-body collapsed">
                <div id="studio-tags-bar" class="studio-tags-bar" style="margin-top:8px;"></div>
              </div>
            </div>
          </div>
        </aside>
      </div>
    </section>

    <!-- ================================================================ -->
    <!-- TAB 2: ACCOUNTS & LIVE AUTO-SYNC                                 -->
    <!-- ================================================================ -->
    <section id="panel-accounts" role="tabpanel" aria-labelledby="tab-btn-accounts" hidden>
      <!-- Live Auto-Sync Control Panel -->
      <div class="card" style="margin-bottom:16px;">
        <h2>
          <span>Live Auto-Sync &amp; Recording Watcher</span>
          <div class="row" style="gap:8px;">
            <span id="watcher-status-pill" class="pill idle"><span class="dot"></span><span id="watcher-status-text">PAUSED</span></span>
            <select id="watcher-interval" aria-label="Auto-sync poll interval" onchange="onWatcherIntervalChange()" style="padding:5px 8px; font-size:0.78rem;">
              <option value="15">Poll every 15s</option>
              <option value="30" selected>Poll every 30s</option>
              <option value="60">Poll every 1 min</option>
              <option value="300">Poll every 5 min</option>
              <option value="900">Poll every 15 min</option>
              <option value="3600">Poll every 1 hour</option>
              <option value="21600">Poll every 6 hours</option>
              <option value="43200">Poll every 12 hours</option>
              <option value="86400">Poll every 24 hours</option>
            </select>
            <button type="button" id="watcher-toggle-btn" class="green sm" onclick="toggleAutoSyncWatcher()">Start Live Auto-Sync</button>
            <button type="button" id="watcher-check-btn" class="cyan sm" onclick="triggerWatcherPollOnce()">Check Now</button>
            <select id="sync-profile" aria-label="Sync resource profile" style="padding:5px 8px; font-size:0.78rem;">
              <option value="balanced" selected>Balanced CPU</option>
              <option value="gentle">Gentle CPU</option>
              <option value="max">Max Speed</option>
            </select>
            <button type="button" id="sync-all-btn" class="primary sm" onclick="triggerSyncNow('')">Sync All Accounts Now</button>
          </div>
        </h2>
        <div class="kpis" style="margin-bottom:10px;">
          <div class="kpi"><div class="k">Live Auto-Sync Accounts</div><div class="v" id="sync-kpi-live">0</div></div>
          <div class="kpi"><div class="k">Polls Completed</div><div class="v" id="sync-kpi-polls">0</div></div>
          <div class="kpi"><div class="k">Last Poll</div><div class="v" id="sync-kpi-lastpoll" style="font-size:0.84rem;">Never</div></div>
          <div class="kpi"><div class="k">Session Heartbeat</div><div class="v" id="sync-kpi-heartbeat" style="font-size:0.84rem;">Idle</div></div>
        </div>
        <div id="watcher-countdown-wrap" class="watcher-countdown-wrap">
          <div class="row" style="justify-content:space-between; font-size:0.80rem;">
            <span style="color:var(--cyan); font-weight:700;" id="watcher-countdown-label">Live Watcher Active — Next cloud check in 30s</span>
            <span class="muted" id="watcher-countdown-sub" style="font-size:0.75rem;">Auto-downloads new Google Recorder files + SHA-256 hashes as they arrive</span>
          </div>
          <div class="sync-bar-track" style="margin-top:6px;">
            <div id="watcher-countdown-bar" class="sync-bar-fill" style="width:100%;"></div>
          </div>
        </div>
        <div id="watcher-rules-strip" class="rules-strip" style="display:none;"></div>
        <div class="row" style="justify-content:space-between; margin-top:10px;">
          <p class="muted" style="margin:0;">Connected accounts below automatically download new Google Recorder files + SHA-256 hashes into your local vault as they happen when Live Auto-Sync is running.</p>
          <button type="button" id="heartbeat-check-btn" class="ghost sm" onclick="runHeartbeatCheck()">Run Session Heartbeat Check</button>
        </div>
        <div id="sync-job-loader" class="mokugyo-loader" aria-live="polite" style="margin-top:10px; margin-bottom:0;">
          <div class="mokugyo-stage">
            <div class="mokugyo-ripple"></div>
            <div class="mokugyo-ripple r2"></div>
            <img class="mokugyo-body" src="/assets/mokugyo.png" alt="">
            <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="">
          </div>
          <div class="muted" id="sync-job-text">Syncing recordings…</div>
        </div>
        <div id="watcher-toast" class="toast"></div>
      </div>

      <!-- Connected Google Recorder Accounts Card (preserves test assertions) -->
      <div class="card" style="margin-bottom:16px;">
        <h2>
          <span>Connected Google Recorder Accounts</span>
          <div class="row" style="gap:8px;">
            <button type="button" class="sm" onclick="refreshAccounts()">Refresh</button>
            <button type="button" id="add-account-btn" class="primary sm" onclick="openConnectModal()">+ Add Account</button>
          </div>
        </h2>
        <p class="muted" style="margin-top:-2px; margin-bottom:12px;">
          Manage multiple Google accounts with isolated persistent Chrome/Edge profiles and encrypted local sessions. Removing an account disconnects it without deleting your local SHA-256 vault audio.
        </p>
        <div id="accounts-job-loader" class="mokugyo-loader" aria-live="polite">
          <div class="mokugyo-stage">
            <div class="mokugyo-ripple"></div>
            <div class="mokugyo-ripple r2"></div>
            <img class="mokugyo-body" src="/assets/mokugyo.png" alt="">
            <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="">
          </div>
          <div class="muted" id="accounts-job-text">Waiting for interactive Google Recorder sign-in…</div>
        </div>
        <div id="accounts-list" class="accounts-list">
          <div class="muted">Loading connected accounts…</div>
        </div>
        <div id="accounts-toast" class="toast"></div>
      </div>

      <!-- Live Sync & Watcher Activity Timeline -->
      <div class="card" style="margin-bottom:16px;">
        <h2>
          <span>Live Sync &amp; Activity Timeline</span>
          <span class="muted" style="font-size:0.78rem; font-weight:400;">Real-time audit of downloads, cloud checks, and session heartbeats</span>
        </h2>
        <div id="activity-feed-list" class="activity-feed">
          <div class="muted">No sync activity recorded yet in this session. Click "Sync All Accounts Now" or "Start Live Auto-Sync" above.</div>
        </div>
      </div>

      <!-- Vault-Only Accounts Card -->
      <div class="card">
        <h2>
          <span>Vault-Only Sources (Not Yet Live-Synced)</span>
          <span class="muted" style="font-size:0.78rem; font-weight:400;">Recordings already in ~/RoshiRecordings/vault.db</span>
        </h2>
        <div id="vault-only-list" class="accounts-list">
          <div class="muted">Checking vault sources…</div>
        </div>
      </div>
    </section>

    <!-- ================================================================ -->
    <!-- TAB 3: HOSTING & LAN EXPOSURE                                    -->
    <!-- ================================================================ -->
    <section id="panel-hosting" role="tabpanel" aria-labelledby="tab-btn-hosting" hidden>
      <div class="grid-2">
        <div class="card">
          <h2>Exposure &amp; Access Control</h2>
          <p class="muted" id="mode-desc">Defaulting to strict <strong>Local Only</strong> mode. Only this computer can connect.</p>
          <div class="row" style="margin-top:14px;">
            <button type="button" id="toggle-mode-btn" class="primary" onclick="toggleMode()">Enable Intranet Access</button>
            <button type="button" onclick="refreshState()">Refresh</button>
          </div>
          <div id="lan-section" style="margin-top:16px; display:none;">
            <div class="muted" style="font-weight:600; color:var(--text);">LAN Access URLs (Private Network)</div>
            <ul id="lan-urls" class="url-list"></ul>
          </div>
        </div>

        <div class="card">
          <h2>Intranet Bearer Authentication</h2>
          <div class="kpis">
            <div class="kpi"><div class="k">Auth Required</div><div class="v" id="auth-req">Yes</div></div>
            <div class="kpi"><div class="k">Token Preview</div><div class="v mono" id="token-preview" style="font-size:0.95rem;">Not set</div></div>
          </div>
          <div class="row" style="margin-top:14px;">
            <button type="button" class="cyan sm" onclick="revealToken()">Reveal Token (Local Only)</button>
            <button type="button" class="sm" onclick="rotateToken()">Rotate Token</button>
          </div>
          <div id="revealed-box" class="token-box">
            <span id="revealed-token" class="mono"></span>
            <button type="button" class="sm" onclick="copyText(document.getElementById('revealed-token').textContent)">Copy</button>
          </div>
          <p class="muted" style="margin-top:10px;">Bearer authentication is enforced on all non-loopback requests whenever Intranet mode is enabled. Token reveal and mutating APIs are strictly restricted to loopback.</p>
        </div>
      </div>

      <div class="card">
        <h2>Multi-Device Connect Instructions</h2>
        <p class="muted"><strong>1. Browser from another device on your LAN:</strong> Enable Intranet Access above, open one of the LAN URLs (or <span class="mono">__CANONICAL_URL__</span> via Roshi Server Manager), and paste your Bearer token when prompted.</p>
        <p class="muted"><strong>2. API / Health check from a peer machine:</strong></p>
        <div id="curl-snippet" class="codebox">curl -H "Authorization: Bearer &lt;YOUR_TOKEN&gt;" https://__LOCAL_HOSTNAME__/api/v1/hosting</div>
        <p class="muted" style="margin-top:12px;"><strong>3. Remote Streamable HTTP MCP client (Hermes, Codex, Claude, Cursor, Antigravity):</strong></p>
        <div id="mcp-snippet" class="codebox">__CLI_NAME__ hosting serve --mcp-http --intranet</div>
      </div>
    </section>

    <!-- ================================================================ -->
    <!-- TAB 4: PRIVACY & VAULT HEALTH                                    -->
    <!-- ================================================================ -->
    <section id="panel-health" role="tabpanel" aria-labelledby="tab-btn-health" hidden>
      <div class="card" style="margin-bottom:16px;">
        <h2>Sanctuary Runtime Summary <span class="muted" style="font-size:0.76rem; font-weight:400;">Safe telemetry · zero cookies or secrets exposed</span></h2>
        <div class="kpis" id="summary-kpis">
          <div class="kpi"><div class="k">Connected Accounts</div><div class="v" id="sum-accounts">—</div></div>
          <div class="kpi"><div class="k">Vault Recordings</div><div class="v" id="sum-recordings">—</div></div>
          <div class="kpi"><div class="k">Vault Size</div><div class="v" id="sum-size">—</div></div>
          <div class="kpi"><div class="k">Privacy Lock</div><div class="v" id="sum-privacy">—</div></div>
          <div class="kpi"><div class="k">Watcher Rules</div><div class="v" id="sum-watcher">—</div></div>
          <div class="kpi"><div class="k">Transcription Bridge</div><div class="v" id="sum-bridge">—</div></div>
        </div>
      </div>
      <div class="card">
        <h2>Chain-of-Custody &amp; Multi-Version Sync Guarantee</h2>
        <p class="muted" style="margin:0;">
          Every vaulted recording preserves its original SHA-256 audio hash, raw source transcript (<code>raw_text</code> &amp; <code>google_transcript.json</code>), and a timestamped <code>correction_history</code> audit trail. Edits made in the Vault Studio synchronize cleanly to SQLite FTS5, vault exports (<code>.json</code>, <code>.txt</code>, <code>.md</code>, <code>.srt</code>, <code>.vtt</code>, <code>_COURT.txt</code>, <code>_COURT.md</code>), and linked <code>roshi-transcription-mcp</code> Court PDF/DOCX/MD/TXT deliverables.
        </p>
      </div>
    </section>
      </div>
    </div>
  </div>

  <!-- Connect Account Modal (Roshi Live-Browser Google Web-Mode Standard) -->
  <div id="connect-account-modal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="connect-modal-title">
    <div class="modal-card">
      <div class="modal-head">
        <img src="/assets/logo.png" alt="__TITLE__" onerror="this.style.display='none'">
        <div>
          <h2 id="connect-modal-title">Connect Google Recorder Account</h2>
          <p>Sign in with your already-loaded browser profile (zero password typing) or a dedicated local profile.</p>
        </div>
      </div>

      <form id="connect-account-form" onsubmit="submitConnectAccount(event)">
        <fieldset class="browser-picker" id="connect-browser-fieldset">
          <legend>1. Choose Sign-In Browser</legend>
          <div class="browser-grid" id="connect-browser-grid">
            <label class="browser-tile selected" data-browser-id="chrome">
              <input class="visually-hidden" type="radio" name="connect_browser" value="chrome" checked>
              <div class="browser-tile-top">
                <span class="browser-tile-name">Google Chrome</span>
              </div>
              <div class="browser-tile-badges">
                <span class="tile-check">&#10003; Active</span>
              </div>
            </label>
          </div>
          <div id="connect-browser-note" class="browser-callout" role="status" aria-live="polite">
            Detecting installed browsers and live signed-in profiles…
          </div>

          <div id="live-guide-card" class="live-guide-card">
            <div class="live-guide-title" id="live-guide-title">One-Time Setup for Zero-Password Live Profile Sign-In</div>
            <ol class="live-guide-steps">
              <li>Click the gold button below to open <code id="live-guide-url-code">chrome://inspect/#remote-debugging</code> in your real browser.</li>
              <li>Tick <strong>Allow remote debugging for this browser instance</strong> — this panel detects it automatically within 2 seconds.</li>
              <li>Click <strong>Sign In in Live Browser</strong> (and click <strong>Allow</strong> if prompted) to attach directly to your signed-in Google accounts.</li>
            </ol>
            <div class="row" style="gap:7px;">
              <button type="button" id="btn-open-remote-debugging" class="primary sm" onclick="openRemoteDebuggingGuide()">Open chrome://inspect/#remote-debugging in Google Chrome</button>
              <button type="button" id="btn-copy-remote-url" class="sm" onclick="copyRemoteDebuggingUrl()">Copy URL</button>
              <button type="button" class="ghost sm" onclick="loadBrowserOptions(true)">Check Again</button>
            </div>
          </div>
        </fieldset>

        <div class="form-grid">
          <div class="form-field">
            <label for="acct-alias-input">Account Alias (optional)</label>
            <input id="acct-alias-input" type="text" placeholder="e.g. personal or work" autocomplete="off">
          </div>
          <div class="form-field">
            <label for="acct-label-input">Optional Label</label>
            <input id="acct-label-input" type="text" placeholder="e.g. personal / work" autocomplete="off">
          </div>
        </div>
        <div class="form-field" style="margin-bottom:8px;">
          <label for="acct-authuser-input">Google Account Slot (<code>authuser</code>)</label>
          <input id="acct-authuser-input" type="number" min="0" max="20" value="0" style="width:120px;">
          <span class="muted" style="font-size:0.74rem;">0 = primary signed-in Google account in your browser, 1 = second account, 2 = third, etc.</span>
        </div>
        <label class="check-row">
          <input id="acct-default-checkbox" type="checkbox">
          <span>Make this the <strong>default</strong> Google Recorder account</span>
        </label>
        <div id="connect-modal-loader" class="mokugyo-loader" aria-live="polite" style="margin-top:10px; margin-bottom:0;">
          <div class="mokugyo-stage">
            <div class="mokugyo-ripple"></div>
            <div class="mokugyo-ripple r2"></div>
            <img class="mokugyo-body" src="/assets/mokugyo.png" alt="">
            <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="">
          </div>
          <div class="muted" id="connect-modal-loader-text">Waiting for Google Recorder sign-in — click Allow if Chrome prompts…</div>
        </div>
        <div id="connect-modal-status" class="toast"></div>
        <div class="modal-actions">
          <button type="button" id="connect-cancel-btn" class="ghost" onclick="closeConnectModal()">Cancel</button>
          <button type="button" id="connect-isolated-btn" class="sm" onclick="submitConnectAccount(null, false)">Use Dedicated Isolated Profile</button>
          <button type="submit" id="connect-submit-btn" class="primary">Sign In in Live Google Chrome</button>
        </div>
      </form>
    </div>
  </div>

  <!-- In-App Document Preview & Download Dialog -->
  <dialog id="dlg-doc-viewer" class="doc-viewer-dialog" closedby="any" aria-labelledby="doc-viewer-title">
    <div class="doc-viewer-head">
      <div class="doc-viewer-title-wrap">
        <h1 id="doc-viewer-title" class="doc-viewer-title">Document Preview</h1>
        <span id="doc-viewer-meta" class="doc-viewer-meta"></span>
      </div>
      <div class="doc-viewer-actions">
        <button type="button" id="doc-viewer-raw-btn" class="btn ghost xs" style="display:none;" onclick="toggleDocViewerRaw()">Raw Markdown</button>
        <button type="button" id="doc-viewer-copy" class="btn ghost xs" style="display:none;" onclick="copyDocViewerText()">Copy Text</button>
        <a id="doc-viewer-open" class="btn ghost xs" href="#" target="_blank" rel="noopener">Open Tab ↗</a>
        <a id="doc-viewer-download" class="btn primary xs" href="#" download>⬇ Download</a>
        <form method="dialog" style="margin:0;"><button type="submit" class="btn ghost xs" autofocus aria-label="Close document preview">✕ Close</button></form>
      </div>
    </div>
    <div id="doc-viewer-tabs" class="doc-viewer-tabs"></div>
    <div id="doc-viewer-stage" class="doc-viewer-stage"></div>
  </dialog>

  <script>
    // =========================================================================
    // Core State & Auth Helpers
    // =========================================================================
    function syncStudioDocumentLocale() {
      const root = document.documentElement;
      if (!root) return;
      let lang = '';
      try {
        const q = new URLSearchParams(window.location.search || '').get('lang') || '';
        if (q.trim()) lang = q.trim();
      } catch {}
      if (!lang && Array.isArray(navigator.languages) && navigator.languages.length) {
        lang = String(navigator.languages[0] || '');
      }
      if (!lang && navigator.language) lang = String(navigator.language);
      let base = 'en';
      if (lang) {
        try {
          base = (typeof Intl !== 'undefined' && Intl.Locale)
            ? (new Intl.Locale(lang).language || 'en')
            : lang.toLowerCase().split(/[-_]/)[0];
        } catch {
          base = lang.toLowerCase().split(/[-_]/)[0] || 'en';
        }
      }
      root.setAttribute('lang', base || 'en');
      root.setAttribute('dir', base === 'ar' ? 'rtl' : 'ltr');
    }
    syncStudioDocumentLocale();
    let currentState = null;
    let vaultData = null;
    let selectedAccountFilter = '';
    let selectedTagFilter = '';
    let selectedRecordingId = null;
    let currentStudio = null;
    let activeTranscriptionId = null;
    let transcribePollTimer = null;
    let batchAnalyzePollTimer = null;
    let gistCollapsed = true;
    let showStudioAddTagForm = false;
    let transcriptViewMode = 'diarization'; // 'diarization' | 'court'
    let editingTurnIndex = null;
    let searchDebounceTimer = null;
    let txSpeakerFilter = '';
    let txLocalFilterQuery = '';
    let lastActiveTurnIdx = -1;
    let rafFollowId = null;
    let waveformBins = [];
    let waveformDuration = 0;
    let waveformFlags = [];

    // Highlight-to-Listen state
    let selectionWindow = null; // { startSec, endSec, text }
    let segmentStopAt = null;
    let segmentLoopStart = null;

    // Accounts, Live Browser Discovery & Watcher polling state
    let accountPollTimer = null;
    let syncPollTimer = null;
    let watcherCountdownTimer = null;
    let watcherNextPollEpoch = null;
    let watcherIntervalSec = 30;
    let syncLogExpanded = false;
    let dismissedSyncJobId = null;
    let lastSyncDownloadedCount = 0;
    let lastAccountsData = null;
    let browserPollTimer = null;
    let modalBrowsers = [];
    let selectedBrowserId = 'chrome';
    let trackedJobId = null;
    let trackedJobStatus = null;
    let labelInputAlias = null;
    let lastWatcherData = null;

    function getStoredToken() {
      try { return sessionStorage.getItem('roshi_recorder_token') || ''; } catch { return ''; }
    }
    function setStoredToken(tok) {
      try {
        if (tok) sessionStorage.setItem('roshi_recorder_token', tok);
        else sessionStorage.removeItem('roshi_recorder_token');
      } catch {}
    }
    function authHeaders(extra) {
      const h = Object.assign({}, extra || {});
      const tok = getStoredToken();
      if (tok) h['Authorization'] = 'Bearer ' + tok;
      return h;
    }
    function withQueryToken(url) {
      const tok = getStoredToken();
      if (!tok || !url) return url;
      return url + (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(tok);
    }
    function setLoading(active, msg) {
      const el = document.getElementById('loader');
      if (msg) document.getElementById('loader-text').textContent = msg;
      el.classList.toggle('active', !!active);
    }
    function showToast(msg, isErr) {
      const el = document.getElementById('status-toast');
      el.textContent = msg || '';
      el.className = 'toast' + (isErr ? ' err' : '');
    }
    function showTxToast(msg, isErr) {
      const el = document.getElementById('tx-sync-toast');
      if (!el) return;
      el.textContent = msg || '';
      el.className = 'toast' + (isErr ? ' err' : '');
    }
    function showAccountsToast(msg, isErr) {
      const el = document.getElementById('accounts-toast');
      if (!el) return;
      el.textContent = msg || '';
      el.className = 'toast' + (isErr ? ' err' : '');
    }
    function showWatcherToast(msg, isErr) {
      const el = document.getElementById('watcher-toast');
      if (!el) return;
      el.textContent = msg || '';
      el.className = 'toast' + (isErr ? ' err' : '');
    }
    function escapeHtml(s) {
      return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }
    function fmtTime(sec) {
      const s = Math.max(0, Number(sec) || 0);
      const hrs = Math.floor(s / 3600);
      const mins = Math.floor((s % 3600) / 60);
      const secs = Math.floor(s % 60);
      if (hrs > 0) {
        return String(hrs).padStart(2, '0') + ':' + String(mins).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
      }
      return String(mins).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
    }
    function fmtTimePrecise(sec) {
      const s = Math.max(0, Number(sec) || 0);
      const mins = Math.floor(s / 60);
      const rem = (s % 60).toFixed(1).padStart(4, '0');
      return String(mins).padStart(2, '0') + ':' + rem;
    }
    function formatIntervalShort(sec) {
      const s = Math.max(1, Math.round(Number(sec) || 30));
      if (s >= 86400 && s % 86400 === 0) return (s / 86400) + 'd';
      if (s >= 3600 && s % 3600 === 0) return (s / 3600) + 'h';
      if (s >= 60 && s % 60 === 0) return (s / 60) + 'm';
      return s + 's';
    }
    function formatCountdown(sec) {
      const total = Math.max(0, Math.ceil(Number(sec) || 0));
      const h = Math.floor(total / 3600);
      const m = Math.floor((total % 3600) / 60);
      const s = total % 60;
      if (h > 0) return h + 'h ' + m + 'm ' + s + 's';
      if (m > 0) return m + 'm ' + s + 's';
      return s + 's';
    }
    function tagCssClass(tag) {
      const cat = String(tag.category || '');
      const id = String(tag.id || '');
      if (cat === 'transcribing') return 'transcribing';
      if (cat === 'safety') return 'safety';
      if (cat === 'emotion') return 'emotion';
      if (id === 'court_diarized') return 'court';
      if (id === 'google_draft') return 'draft';
      if (cat === 'custom') return 'custom';
      if (cat === 'audio_event') return 'audio-event';
      if (id === 'legal') return 'topic-legal';
      if (id === 'civic') return 'topic-civic';
      if (id === 'medical') return 'topic-medical';
      if (id === 'consumer') return 'topic-consumer';
      if (id === 'personal') return 'topic-personal';
      return 'topic';
    }
    function formatTimestamp(ts) {
      if (!ts) return 'Never';
      try {
        const d = new Date(ts);
        if (!isNaN(d.getTime())) return d.toLocaleString();
      } catch {}
      return String(ts);
    }
    async function copyText(text) {
      try {
        await navigator.clipboard.writeText(text);
        showToast('Copied to clipboard.', false);
      } catch {
        showToast('Copy failed — please select and copy manually.', true);
      }
    }
    function saveLanToken() {
      const val = document.getElementById('lan-token-input').value.trim();
      setStoredToken(val);
      bootDashboard();
    }

    // =========================================================================
    // Accessible WAI-ARIA Tablist Navigation
    // =========================================================================
    const TAB_KEYS = ['vault', 'accounts', 'hosting', 'health'];
    function switchTab(key) {
      if (!TAB_KEYS.includes(key)) return;
      TAB_KEYS.forEach((k) => {
        const btn = document.getElementById('tab-btn-' + k);
        const panel = document.getElementById('panel-' + k);
        const active = k === key;
        if (btn) {
          btn.setAttribute('aria-selected', active ? 'true' : 'false');
          btn.tabIndex = active ? 0 : -1;
        }
        if (panel) panel.hidden = !active;
      });
      document.body.classList.toggle('vault-workspace-mode', key === 'vault');
      if (key === 'accounts') {
        refreshAccounts();
        refreshWatcherOverview();
      }
    }
    document.getElementById('main-tablist').addEventListener('keydown', (ev) => {
      const idx = TAB_KEYS.findIndex((k) => document.getElementById('tab-btn-' + k) === document.activeElement);
      if (idx < 0) return;
      let next = null;
      if (ev.key === 'ArrowRight') next = (idx + 1) % TAB_KEYS.length;
      else if (ev.key === 'ArrowLeft') next = (idx - 1 + TAB_KEYS.length) % TAB_KEYS.length;
      else if (ev.key === 'Home') next = 0;
      else if (ev.key === 'End') next = TAB_KEYS.length - 1;
      if (next !== null) {
        ev.preventDefault();
        switchTab(TAB_KEYS[next]);
        document.getElementById('tab-btn-' + TAB_KEYS[next]).focus();
      }
    });

    // =========================================================================
    // Vault Explorer & Recording Studio
    // =========================================================================
    function debouncedVaultSearch() {
      clearTimeout(searchDebounceTimer);
      searchDebounceTimer = setTimeout(() => loadVaultList(), 220);
    }

    async function loadVaultList(autoSelectFirst) {
      const q = (document.getElementById('vault-search-input')?.value || '').trim();
      const params = new URLSearchParams();
      if (q) params.set('q', q);
      if (selectedAccountFilter) params.set('account', selectedAccountFilter);
      if (selectedTagFilter) params.set('tag', selectedTagFilter);
      params.set('limit', '350');
      try {
        const resp = await fetch('/api/v1/vault/recordings?' + params.toString(), { headers: authHeaders() });
        if (resp.status === 401) {
          document.getElementById('auth-gate').style.display = 'block';
          return;
        }
        const data = await resp.json();
        if (!resp.ok) {
          showToast(data.error || 'Could not load vault recordings.', true);
          return;
        }
        vaultData = data;
        renderVaultAccountChips(data.account_counts || [], data.total_vault_recordings || 0);
        renderVaultTagSelect(data.tag_counts || []);
        renderGlobalTranscriptionBanner(data.active_transcriptions || []);
        renderBatchAnalyzeStatus(data.batch_analyze_job || null, Number(data.generic_title_count || 0));
        renderVaultList(data.recordings || [], data.total_vault_recordings || 0);
        document.getElementById('badge-vault-count').textContent = String(data.total_vault_recordings ?? (data.recordings || []).length);
        if (autoSelectFirst && !selectedRecordingId && Array.isArray(data.recordings) && data.recordings.length) {
          selectRecording(data.recordings[0].recording_id);
        }
      } catch (err) {
        showToast('Vault API error: ' + err, true);
      }
    }

    function onVaultAccountSelect(val) {
      selectedAccountFilter = val || '';
      loadVaultList();
    }

    function onVaultTagSelect(val) {
      selectedTagFilter = val || '';
      loadVaultList();
    }

    function filterByTag(tagId) {
      selectedTagFilter = (selectedTagFilter === tagId) ? '' : tagId;
      const sel = document.getElementById('vault-tag-select');
      if (sel) sel.value = selectedTagFilter;
      loadVaultList();
    }

    function renderVaultTagSelect(tagCounts) {
      const sel = document.getElementById('vault-tag-select');
      if (!sel) return;
      const cur = selectedTagFilter || '';
      sel.innerHTML = '';
      const allOpt = document.createElement('option');
      allOpt.value = '';
      allOpt.textContent = 'All Tags & Statuses';
      sel.appendChild(allOpt);

      // Group tags into clean categories for instant scanning
      const groups = [
        { key: 'safety', label: 'Safety, Abuse / DV & Evidence' },
        { key: 'emotion', label: 'Sentiments & Emotions' },
        { key: 'topic', label: 'Content Topics' },
        { key: 'audio_event', label: 'Audio Events' },
        { key: 'custom', label: 'Custom Tags' },
        { key: 'other', label: 'Format & Live Status' },
      ];
      const byGroup = {};
      groups.forEach((g) => { byGroup[g.key] = []; });
      tagCounts.forEach((t) => {
        const cat = String(t.category || '');
        if (byGroup[cat]) byGroup[cat].push(t);
        else byGroup.other.push(t);
      });
      groups.forEach((g) => {
        if (!byGroup[g.key].length) return;
        const og = document.createElement('optgroup');
        og.label = g.label;
        byGroup[g.key].forEach((t) => {
          const opt = document.createElement('option');
          opt.value = t.id;
          opt.textContent = t.label + ' (' + t.count + ')';
          og.appendChild(opt);
        });
        sel.appendChild(og);
      });

      const lcGroup = document.createElement('optgroup');
      lcGroup.label = 'Lifecycle Status';
      [
        { id: 'downloading', label: 'Downloading…' },
        { id: 'transcribing', label: 'Transcribing…' },
        { id: 'analyzing', label: 'Analyzing…' },
        { id: 'complete', label: 'Complete (Court + Gist)' },
        { id: 'court_ready', label: 'Court Complete' },
        { id: 'archived_draft', label: 'Downloaded · Draft' },
        { id: 'pending_audio', label: 'Pending Audio' },
      ].forEach((lc) => {
        const opt = document.createElement('option');
        opt.value = lc.id;
        opt.textContent = lc.label;
        lcGroup.appendChild(opt);
      });
      sel.appendChild(lcGroup);

      sel.value = cur;
    }

    function renderBatchAnalyzeStatus(job, genericCount) {
      const btn = document.getElementById('batch-smart-title-btn');
      const bar = document.getElementById('batch-analyze-bar');
      const txt = document.getElementById('batch-analyze-text');
      const fill = document.getElementById('batch-analyze-fill');
      const isRunning = !!(job && job.status === 'running');
      if (btn) {
        if (isRunning) {
          btn.style.display = 'inline-flex';
          btn.disabled = true;
          btn.textContent = '✦ Titling…';
        } else if (genericCount > 0) {
          btn.style.display = 'inline-flex';
          btn.disabled = false;
          btn.textContent = '✦ Smart-Title (' + genericCount + ')';
        } else {
          btn.style.display = 'none';
        }
      }
      if (bar) {
        if (isRunning) {
          bar.classList.add('visible');
          const cur = Number(job.current || 0);
          const tot = Number(job.total || 0);
          const pct = tot > 0 ? Math.min(100, Math.max(5, Math.round((cur / tot) * 100))) : 25;
          if (txt) txt.textContent = job.message || ('Generating smart titles (' + cur + '/' + tot + ')…');
          if (fill) fill.style.width = pct + '%';
          if (!batchAnalyzePollTimer) {
            batchAnalyzePollTimer = setInterval(() => {
              loadVaultList();
              if (selectedRecordingId) selectRecording(selectedRecordingId, true);
            }, 1200);
          }
        } else {
          bar.classList.remove('visible');
          if (batchAnalyzePollTimer) {
            clearInterval(batchAnalyzePollTimer);
            batchAnalyzePollTimer = null;
            if (job && job.message) showToast(job.message, job.status === 'failed');
            if (selectedRecordingId) selectRecording(selectedRecordingId, true);
          }
        }
      }
    }

    async function triggerBatchSmartTitle() {
      const btn = document.getElementById('batch-smart-title-btn');
      if (btn) { btn.disabled = true; btn.textContent = '✦ Starting…'; }
      try {
        const resp = await fetch('/api/v1/vault/batch-analyze', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ only_generic_titles: true, apply_smart_titles: true, prefer_local_llm: false }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showToast(data.error || 'Could not start smart-title batch.', true);
          if (btn) btn.disabled = false;
          return;
        }
        renderBatchAnalyzeStatus(data.job || { status: 'running' }, 1);
        showToast('Generating relevant titles & gists for timestamp-named recordings…', false);
      } catch (err) {
        showToast('Smart-title batch failed: ' + err, true);
        if (btn) btn.disabled = false;
      }
    }

    function renderGlobalTranscriptionBanner(activeList) {
      const banner = document.getElementById('global-tx-banner');
      if (!banner) return;
      if (Array.isArray(activeList) && activeList.length) {
        const first = activeList[0];
        activeTranscriptionId = first.recording_id;
        banner.classList.add('visible');
        document.getElementById('global-tx-title').textContent =
          'Currently Transcribing on Local GPU (' + activeList.length + ' active): ' + (first.title || first.recording_id);
        document.getElementById('global-tx-sub').textContent =
          (first.stage || 'GPU diarization & ASR') + ' · profile: ' + (first.profile || 'dual') +
          (first.elapsed_seconds ? (' · ' + formatCountdown(first.elapsed_seconds) + ' elapsed') : '');
        if (!transcribePollTimer) {
          transcribePollTimer = setInterval(() => {
            loadVaultList();
            if (selectedRecordingId) selectRecording(selectedRecordingId, true);
          }, 2500);
        }
      } else {
        activeTranscriptionId = null;
        banner.classList.remove('visible');
        if (transcribePollTimer) {
          clearInterval(transcribePollTimer);
          transcribePollTimer = null;
          if (selectedRecordingId) selectRecording(selectedRecordingId, true);
        }
      }
    }

    function jumpToActiveTranscription() {
      if (!activeTranscriptionId) return;
      switchTab('vault');
      selectRecording(activeTranscriptionId);
    }

    function renderVaultAccountChips(counts, total) {
      const sel = document.getElementById('vault-account-select');
      if (!sel) return;
      const cur = selectedAccountFilter || '';
      sel.innerHTML = '';
      const allOpt = document.createElement('option');
      allOpt.value = '';
      allOpt.textContent = 'All Accounts (' + total + ' recordings)';
      sel.appendChild(allOpt);
      counts.forEach((c) => {
        const opt = document.createElement('option');
        opt.value = c.account;
        opt.textContent = c.account + ' (' + c.count + ')';
        sel.appendChild(opt);
      });
      sel.value = cur;
    }

    function renderVaultList(recordings, total) {
      const list = document.getElementById('vault-list');
      const countEl = document.getElementById('vault-filter-count');
      if (countEl) countEl.textContent = recordings.length + ' / ' + total;
      list.innerHTML = '';
      if (!recordings.length) {
        list.innerHTML = '<div class="muted" style="padding:20px; text-align:center;">No vault recordings match your filter.</div>';
        return;
      }
      recordings.forEach((rec) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'vault-item'
          + (rec.recording_id === selectedRecordingId ? ' active' : '')
          + (rec.has_safety_flags ? ' has-safety' : '');
        btn.onclick = () => selectRecording(rec.recording_id);

        const topRow = document.createElement('div');
        topRow.className = 'vi-top-row';
        const title = document.createElement('div');
        title.className = 'vi-title';
        title.textContent = rec.title || rec.recording_id;
        title.style.flex = '1';
        topRow.appendChild(title);
        if (rec.lifecycle && rec.lifecycle.label) {
          const lc = document.createElement('span');
          lc.className = 'lc-pill ' + (rec.lifecycle.css || 'lc-draft');
          lc.textContent = rec.lifecycle.label;
          if (rec.lifecycle.detail) lc.title = rec.lifecycle.detail;
          topRow.appendChild(lc);
        }
        btn.appendChild(topRow);

        const meta = document.createElement('div');
        meta.className = 'vi-meta';
        const left = document.createElement('span');
        left.className = 'vi-account-wrap';
        if (rec.account_avatar_url) {
          const av = document.createElement('img');
          av.className = 'acct-avatar-xs';
          av.src = withQueryToken(rec.account_avatar_url);
          av.alt = rec.account || '';
          av.title = 'Account: ' + (rec.account || 'local');
          av.loading = 'lazy';
          av.onerror = () => { av.style.display = 'none'; };
          left.appendChild(av);
        }
        const leftTxt = document.createElement('span');
        leftTxt.className = 'vi-account-text';
        leftTxt.textContent = (rec.created_at ? String(rec.created_at).slice(0, 10) : '—') + ' · ' + (rec.account || 'local');
        left.appendChild(leftTxt);
        const right = document.createElement('span');
        right.className = 'mono';
        right.textContent = fmtTime(rec.duration_seconds || 0);
        meta.appendChild(left);
        meta.appendChild(right);
        btn.appendChild(meta);

        const badges = document.createElement('div');
        badges.className = 'vi-badges';
        const ctags = Array.isArray(rec.content_tags) ? rec.content_tags : [];
        ctags.slice(0, 3).forEach((tg) => {
          const t = document.createElement('span');
          t.className = 'mini-tag ' + tagCssClass(tg);
          t.textContent = tg.label;
          badges.appendChild(t);
        });
        if (ctags.length > 3) {
          const more = document.createElement('span');
          more.className = 'mini-tag';
          more.textContent = '+' + (ctags.length - 3);
          more.title = ctags.slice(3).map((x) => x.label).join(', ');
          badges.appendChild(more);
        }
        if (rec.account_connected) {
          const t = document.createElement('span');
          t.className = 'mini-tag live';
          t.textContent = 'Live Sync';
          badges.appendChild(t);
        }
        if (rec.deleted_remotely_at) {
          const t = document.createElement('span');
          t.className = 'mini-tag deleted';
          t.textContent = 'Cloud Deleted';
          badges.appendChild(t);
        }
        btn.appendChild(badges);

        if (Array.isArray(rec.matches) && rec.matches.length && rec.matches[0].snippet) {
          const sn = document.createElement('div');
          sn.className = 'vi-snippet';
          sn.textContent = rec.matches[0].snippet;
          btn.appendChild(sn);
        } else if (rec.gist_preview) {
          const gp = document.createElement('div');
          gp.className = 'vi-gist';
          gp.textContent = rec.gist_preview;
          btn.appendChild(gp);
        }
        list.appendChild(btn);
      });
    }

    async function selectRecording(rid, silent) {
      selectedRecordingId = rid;
      if (!silent) {
        const sc = document.getElementById('studio-active');
        if (sc) sc.scrollTop = 0;
        editingTurnIndex = null;
        txSpeakerFilter = '';
        txLocalFilterQuery = '';
        lastActiveTurnIdx = -1;
        const lf = document.getElementById('tx-local-filter');
        if (lf) lf.value = '';
        showStudioAddTagForm = false;
        hideSpeakerReanalyzeBar();
        clearHighlightSelection();
        showToast('', false);
        showTxToast('', false);
        const clipBanner = document.getElementById('clip-download-banner');
        if (clipBanner) clipBanner.style.display = 'none';
      }

      if (!silent && vaultData && Array.isArray(vaultData.recordings)) {
        renderVaultList(vaultData.recordings, vaultData.total_vault_recordings || vaultData.recordings.length);
      }

      if (!silent) setLoading(true, 'Loading recording & multi-format transcripts…');
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(rid), { headers: authHeaders() });
        const data = await resp.json();
        if (!resp.ok) {
          if (!silent) showToast(data.error || 'Could not load recording.', true);
          return;
        }
        renderStudio(data);
      } catch (err) {
        if (!silent) showToast('Error loading recording: ' + err, true);
      } finally {
        if (!silent) setLoading(false);
      }
    }

    function renderStudioTags(studio) {
      const bar = document.getElementById('studio-tags-bar');
      if (!bar) return;
      bar.innerHTML = '';
      const ctags = Array.isArray(studio.content_tags) ? studio.content_tags : [];
      const tcEl = document.getElementById('insp-tags-count');
      if (tcEl) tcEl.textContent = '(' + ctags.length + ')';
      ctags.forEach((tg) => {
        const pill = document.createElement('span');
        pill.className = 'studio-tag-pill mini-tag ' + tagCssClass(tg);
        pill.title = 'Click to filter vault by "' + tg.label + '"';
        const txt = document.createElement('span');
        txt.textContent = tg.label;
        txt.onclick = () => filterByTag(tg.id);
        pill.appendChild(txt);
        if (tg.category === 'custom') {
          const rm = document.createElement('button');
          rm.type = 'button';
          rm.textContent = '×';
          rm.title = 'Remove custom tag';
          rm.onclick = (ev) => { ev.stopPropagation(); mutateStudioTags([], [tg.label]); };
          pill.appendChild(rm);
        }
        bar.appendChild(pill);
      });

      if (showStudioAddTagForm) {
        const form = document.createElement('form');
        form.className = 'inline-label-form';
        const inp = document.createElement('input');
        inp.type = 'text';
        inp.placeholder = 'e.g. Exhibit A, Follow-up';
        inp.autocomplete = 'off';
        const addB = document.createElement('button');
        addB.type = 'submit';
        addB.className = 'primary xs';
        addB.textContent = 'Save';
        const cancelB = document.createElement('button');
        cancelB.type = 'button';
        cancelB.className = 'ghost xs';
        cancelB.textContent = 'Cancel';
        cancelB.onclick = () => { showStudioAddTagForm = false; renderStudioTags(studio); };
        form.onsubmit = (ev) => {
          ev.preventDefault();
          const val = inp.value.trim();
          if (!val) return;
          showStudioAddTagForm = false;
          mutateStudioTags([val], []);
        };
        form.appendChild(inp);
        form.appendChild(addB);
        form.appendChild(cancelB);
        bar.appendChild(form);
        setTimeout(() => inp.focus(), 10);
      } else {
        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.className = 'ghost xs';
        addBtn.textContent = '+ Tag';
        addBtn.onclick = () => { showStudioAddTagForm = true; renderStudioTags(studio); };
        bar.appendChild(addBtn);
      }
    }

    async function mutateStudioTags(addTags, removeTags) {
      if (!selectedRecordingId) return;
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/tags', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ add_tags: addTags, remove_tags: removeTags }),
        });
        const data = await resp.json();
        if (!resp.ok) { showToast(data.error || 'Tag update failed.', true); return; }
        if (data.studio) renderStudio(data.studio);
        loadVaultList();
      } catch (err) {
        showToast('Tag update failed: ' + err, true);
      }
    }

    async function triggerStudioTranscribe() {
      if (!selectedRecordingId) return;
      const profile = document.getElementById('studio-tx-profile')?.value || 'dual';
      const btn = document.getElementById('studio-transcribe-btn');
      if (btn) { btn.disabled = true; btn.textContent = 'Starting GPU…'; }
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/transcribe', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ profile }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'Could not start GPU transcription.', true);
          if (btn) { btn.disabled = false; btn.textContent = 'Transcribe (GPU)'; }
          return;
        }
        showTxToast('Local GPU transcription started (profile: ' + profile + ') — transcript & Court PDF/DOCX will sync automatically.', false);
        loadVaultList();
        selectRecording(selectedRecordingId, true);
        refreshWatcherOverview();
      } catch (err) {
        showTxToast('Transcription request failed: ' + err, true);
        if (btn) { btn.disabled = false; btn.textContent = 'Transcribe (GPU)'; }
      }
    }

    function startInlineRename() {
      if (!currentStudio || !currentStudio.recording) return;
      const form = document.getElementById('studio-rename-form');
      const inp = document.getElementById('studio-rename-input');
      if (!form || !inp) return;
      inp.value = currentStudio.recording.title || '';
      form.classList.add('open');
      setTimeout(() => { inp.focus(); inp.select(); }, 10);
    }

    function cancelInlineRename() {
      const form = document.getElementById('studio-rename-form');
      if (form) form.classList.remove('open');
    }

    async function renameStudioTitle(newTitle) {
      if (!selectedRecordingId) return;
      const cleaned = String(newTitle || '').trim();
      if (!cleaned) { showTxToast('Title cannot be empty.', true); return; }
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/rename', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ title: cleaned }),
        });
        const data = await resp.json();
        if (!resp.ok) { showTxToast(data.error || 'Could not rename recording.', true); return; }
        cancelInlineRename();
        if (data.studio) renderStudio(data.studio);
        showTxToast('Title updated to "' + cleaned + '" (original title preserved in audit metadata).', false);
        loadVaultList();
      } catch (err) {
        showTxToast('Rename failed: ' + err, true);
      }
    }

    function submitInlineRename(ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      const inp = document.getElementById('studio-rename-input');
      renameStudioTitle(inp ? inp.value : '');
    }

    function applySuggestedTitle() {
      const sug = currentStudio && currentStudio.analysis && currentStudio.analysis.suggested_title;
      if (!sug) return;
      renameStudioTitle(sug);
    }

    async function refreshStudioAnalysis(preferLlm) {
      if (!selectedRecordingId) return;
      const btn = document.getElementById('gist-refresh-btn');
      if (btn) { btn.disabled = true; btn.textContent = 'Analyzing…'; }
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/analyze', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ prefer_local_llm: !!preferLlm, apply_smart_title_if_generic: false }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'Analysis failed.', true);
          return;
        }
        if (data.studio) renderStudio(data.studio);
        showTxToast('Gist, vibe, sentiment & safety flags refreshed (' + ((data.analysis && data.analysis.engine) || 'local') + ').', false);
        loadVaultList();
      } catch (err) {
        showTxToast('Analysis failed: ' + err, true);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '✦ Refresh / LLM Analyze'; }
      }
    }

    function toggleGistCard() {
      gistCollapsed = !gistCollapsed;
      const body = document.getElementById('gist-body');
      const btn = document.getElementById('gist-toggle-btn');
      const head = document.getElementById('gist-head-row');
      if (body) body.classList.toggle('collapsed', gistCollapsed);
      if (btn) btn.textContent = gistCollapsed ? 'Show ▾' : 'Hide ▴';
      if (head) head.setAttribute('aria-expanded', gistCollapsed ? 'false' : 'true');
    }

    function sentimentCssClass(sent) {
      const s = String(sent || '').toLowerCase();
      if (s.includes('hostile') || s.includes('high-tension') || s.includes('confrontational') || s.includes('distressed')) return 'high';
      if (s.includes('tense') || s.includes('frustrated') || s.includes('sad') || s.includes('mixed')) return 'tense';
      if (s.includes('warm') || s.includes('positive') || s.includes('cooperative')) return 'warm';
      return '';
    }

    function renderGistCard(studio) {
      const card = document.getElementById('studio-gist-card');
      const body = document.getElementById('gist-body');
      const sentPill = document.getElementById('gist-sentiment-pill');
      const engPill = document.getElementById('gist-engine-pill');
      const togBtn = document.getElementById('gist-toggle-btn');
      if (!card || !body) return;
      const an = studio && studio.analysis;
      if (!an) {
        card.style.display = 'none';
        return;
      }
      card.style.display = 'block';
      if (sentPill) {
        sentPill.textContent = an.sentiment || 'Calm / Neutral';
        sentPill.className = 'sentiment-pill ' + sentimentCssClass(an.sentiment);
      }
      if (engPill) {
        engPill.textContent = an.engine || 'Local Fast Forensic Analyzer';
      }
      const flList = Array.isArray(an.noteworthy_flags) ? an.noteworthy_flags : [];
      const flBadge = document.getElementById('gist-flags-badge');
      if (flBadge) {
        flBadge.textContent = flList.length ? ('· ' + flList.length + ' Flag' + (flList.length === 1 ? '' : 's') + ' Detected') : '';
      }
      if (togBtn) togBtn.textContent = gistCollapsed ? 'Show ▾' : 'Hide ▴';
      const head = document.getElementById('gist-head-row');
      if (head) head.setAttribute('aria-expanded', gistCollapsed ? 'false' : 'true');
      body.classList.toggle('collapsed', gistCollapsed);
      body.innerHTML = '';

      if (an.gist) {
        const p = document.createElement('p');
        p.className = 'gist-summary-text';
        p.textContent = an.gist;
        body.appendChild(p);
      }

      const vibeRow = document.createElement('div');
      vibeRow.className = 'gist-vibe-row';
      const vibeSpan = document.createElement('span');
      vibeSpan.innerHTML = '<strong style="color:var(--gold);">Vibe &amp; Feel:</strong> ' + escapeHtml(an.vibe_and_feel || '—');
      vibeRow.appendChild(vibeSpan);
      const emos = Array.isArray(an.emotions) ? an.emotions : [];
      emos.forEach((em) => {
        const chip = document.createElement('span');
        chip.className = 'mini-tag emotion';
        chip.textContent = em;
        vibeRow.appendChild(chip);
      });
      body.appendChild(vibeRow);

      // High-Visibility Forensics / DV / Violence / Police / Court / Evidence Flags
      const flags = Array.isArray(an.noteworthy_flags) ? an.noteworthy_flags : [];
      if (flags.length) {
        const flagsWrap = document.createElement('div');
        flagsWrap.className = 'gist-flags';
        flags.forEach((fl) => {
          const box = document.createElement('div');
          box.className = 'flag-box' + (fl.severity === 'high' ? ' high' : '');
          const head = document.createElement('div');
          head.className = 'flag-box-head';
          head.innerHTML =
            '<span>' + (fl.severity === 'high' ? '⚠ ' : '★ ') + escapeHtml(fl.label || 'Noteworthy') + '</span>' +
            '<span class="muted" style="font-size:0.72rem; font-weight:600;">' +
              escapeHtml((fl.terms || []).slice(0, 4).join(', ')) +
            '</span>';
          box.appendChild(head);

          const quotesDiv = document.createElement('div');
          quotesDiv.className = 'flag-quotes';
          (fl.evidence || []).forEach((ev) => {
            const qBtn = document.createElement('button');
            qBtn.type = 'button';
            qBtn.className = 'flag-quote-btn';
            qBtn.title = 'Click to jump audio directly to ' + fmtTime((ev.start_ms || 0) / 1000);
            qBtn.onclick = () => playFromSeconds((ev.start_ms || 0) / 1000);
            qBtn.innerHTML =
              '<span class="flag-quote-ts">▶ ' + fmtTime((ev.start_ms || 0) / 1000) + '</span>' +
              '<span><strong>' + escapeHtml(ev.speaker || 'Speaker') + ':</strong> “' + escapeHtml(ev.quote || '') + '”</span>';
            quotesDiv.appendChild(qBtn);
          });
          box.appendChild(quotesDiv);
          flagsWrap.appendChild(box);
        });
        body.appendChild(flagsWrap);
      }

      // Key Points + Action Items side-by-side
      const kps = Array.isArray(an.key_points) ? an.key_points : [];
      const acts = Array.isArray(an.action_items) ? an.action_items : [];
      if (kps.length || acts.length) {
        const cols = document.createElement('div');
        cols.className = 'gist-cols';
        if (kps.length) {
          const c1 = document.createElement('div');
          c1.className = 'gist-col-box';
          c1.innerHTML = '<div class="gist-col-title">Key Points</div><ul class="gist-list">' +
            kps.map((pt) => '<li>' + escapeHtml(pt) + '</li>').join('') + '</ul>';
          cols.appendChild(c1);
        }
        const c2 = document.createElement('div');
        c2.className = 'gist-col-box';
        c2.innerHTML = '<div class="gist-col-title">Action Items &amp; Follow-Ups</div>' +
          (acts.length
            ? ('<ul class="gist-list">' + acts.map((a) => '<li>' + escapeHtml(a) + '</li>').join('') + '</ul>')
            : '<div class="muted" style="font-size:0.78rem;">No explicit commitments or follow-up deadlines detected.</div>');
        cols.appendChild(c2);
        body.appendChild(cols);
      }
    }

    function renderStudio(studio) {
      currentStudio = studio;
      document.getElementById('studio-empty').style.display = 'none';
      document.getElementById('studio-active').style.display = 'flex';
      cancelInlineRename();

      const rec = studio.recording || {};
      document.getElementById('studio-rec-title').textContent = rec.title || rec.recording_id || 'Untitled';

      // Account avatar & lifecycle pill in Studio header
      const avEl = document.getElementById('studio-account-avatar');
      if (avEl) {
        if (studio.account_avatar_url) {
          avEl.src = withQueryToken(studio.account_avatar_url);
          avEl.alt = rec.account || '';
          avEl.title = 'Account: ' + (rec.account || 'local');
          avEl.style.display = 'inline-block';
          avEl.onerror = () => { avEl.style.display = 'none'; };
        } else {
          avEl.style.display = 'none';
        }
      }
      const lcEl = document.getElementById('studio-lifecycle-pill');
      if (lcEl) {
        if (studio.lifecycle && studio.lifecycle.label) {
          lcEl.textContent = studio.lifecycle.label;
          lcEl.className = 'lc-pill ' + (studio.lifecycle.css || 'lc-draft');
          lcEl.title = studio.lifecycle.detail || '';
          lcEl.style.display = 'inline-flex';
        } else {
          lcEl.style.display = 'none';
        }
      }

      const editNote = studio.edited_at
        ? ('Edited ' + formatTimestamp(studio.edited_at) + ' (' + (studio.correction_count || 0) + ' edit(s))')
        : '';
      const metaParts = [
        'Account: ' + (rec.account || 'local'),
        'Date: ' + (rec.created_at ? formatTimestamp(rec.created_at) : '—'),
        'Duration: ' + fmtTime(rec.duration_seconds || 0),
        'Turns: ' + (studio.turn_count || 0),
        rec.audio_sha256 ? ('SHA-256: ' + String(rec.audio_sha256).slice(0, 12) + '…') : '',
        editNote
      ].filter(Boolean);
      document.getElementById('studio-rec-meta').innerHTML = metaParts.map((p) => '<span>' + escapeHtml(p) + '</span>').join('');

      // Suggested Smart Title bar: hidden once applied automatically or modified by user
      const stBar = document.getElementById('smart-title-bar');
      const stTxt = document.getElementById('smart-title-text');
      const anMeta = studio.analysis || {};
      const sugTitle = anMeta.suggested_title ? String(anMeta.suggested_title).trim() : '';
      const titleLocked = !!(anMeta.user_modified_title || anMeta.title_applied);
      if (stBar && stTxt) {
        if (!titleLocked && sugTitle && sugTitle !== String(rec.title || '').trim()) {
          stTxt.textContent = sugTitle;
          stBar.classList.add('visible');
        } else {
          stBar.classList.remove('visible');
        }
      }
      if (studio.title_just_applied) {
        loadVaultList();
      }

      // Sync GPU availability on Re-Analyze / Re-Diarize buttons
      const gpuReady = !!(studio.has_audio && studio.transcription_bridge_ready && !studio.transcribing);
      const gpuFreshBtn = document.getElementById('btn-gpu-fresh-reanalyze');
      if (gpuFreshBtn) gpuFreshBtn.disabled = !gpuReady;
      const gpuRosterBtn = document.getElementById('btn-gpu-rediarize-roster');
      if (gpuRosterBtn) gpuRosterBtn.disabled = !gpuReady;

      // Gist, Sentiment, Vibe & Safety/Forensics Summary Card
      renderGistCard(studio);

      // Content tags + Live Transcribing Note + GPU Transcribe Button
      renderStudioTags(studio);
      const txNote = document.getElementById('studio-transcribing-note');
      const txNoteText = document.getElementById('studio-transcribing-note-text');
      const txBtn = document.getElementById('studio-transcribe-btn');
      const txActive = studio.transcribing;
      if (txNote) {
        if (txActive) {
          txNote.classList.add('visible');
          txNoteText.textContent =
            'Currently being transcribed on local GPU (' + (txActive.stage || txActive.profile || 'dual') + ')' +
            (txActive.elapsed_seconds ? (' · ' + formatCountdown(txActive.elapsed_seconds) + ' elapsed') : '') +
            ' — Court PDF/DOCX and speaker turns will load automatically when complete.';
        } else {
          txNote.classList.remove('visible');
        }
      }
      if (txBtn) {
        const hasCourt = !!(studio.court && studio.court.has_job_court_files);
        txBtn.disabled = !!txActive || !studio.has_audio || !studio.transcription_bridge_ready;
        txBtn.textContent = txActive
          ? 'Transcribing…'
          : (hasCourt ? 'Re-Transcribe (GPU)' : 'Transcribe to Court (GPU)');
        txBtn.title = !studio.transcription_bridge_ready
          ? 'Install roshi-transcription-mcp to enable local GPU court transcription'
          : 'Run local GPU diarization & Court PDF/DOCX generation';
      }

      // Audio source wiring
      const audioEl = document.getElementById('studio-audio');
      const playBtn = document.getElementById('play-pause-btn');
      if (studio.has_audio && studio.audio_url) {
        const targetSrc = withQueryToken(studio.audio_url);
        if (audioEl.getAttribute('data-rid') !== rec.recording_id) {
          audioEl.pause();
          audioEl.setAttribute('data-rid', rec.recording_id);
          audioEl.src = targetSrc;
          audioEl.load();
          playBtn.textContent = '▶ Play';
          document.getElementById('player-cur-time').textContent = '00:00';
          document.getElementById('player-dur-time').textContent = fmtTime(rec.duration_seconds || 0);
          document.getElementById('player-scrubber').max = String(Math.max(1, Number(rec.duration_seconds) || 1));
          document.getElementById('player-scrubber').value = '0';
        }
        playBtn.disabled = false;
      } else {
        audioEl.pause();
        audioEl.removeAttribute('src');
        audioEl.removeAttribute('data-rid');
        playBtn.disabled = true;
        playBtn.textContent = 'No Audio File';
      }

      // Export links & Verification Questions
      renderExportsRow(studio.exports || []);
      renderRecVerificationQuestions();

      // Populate Rename Speaker dropdown & interactive Speaker Filter Chips
      const spSel = document.getElementById('rs-from');
      spSel.innerHTML = '';
      const spList = Array.isArray(studio.speakers) && studio.speakers.length ? studio.speakers : ['Speaker 1'];
      spList.forEach((sp) => {
        const opt = document.createElement('option');
        opt.value = sp;
        opt.textContent = sp;
        spSel.appendChild(opt);
      });

      buildWaveformModel(studio);
      drawWaveformTimeline();
      renderWaveformFlagPills();
      renderSpeakerFilterChips(studio);
      renderInspectorTalkTime(studio);
      renderInspectorBookmarks(studio);
      renderTranscriptBody();
      updateNowSpeakingPill(lastActiveTurnIdx);
      const tCountEl = document.getElementById('insp-tags-count');
      if (tCountEl) {
        const tagCount = Array.isArray(studio.content_tags) ? studio.content_tags.length : 0;
        tCountEl.textContent = '(' + tagCount + ')';
      }
    }

    let recVqCollapsed = false;

    function playClipWindow(startSec, endSec) {
      if (!audioEl || !audioEl.src) return;
      segmentStopAt = Math.max(startSec + 0.5, endSec);
      segmentLoopStart = null;
      audioEl.currentTime = Math.max(0, Number(startSec) || 0);
      audioEl.play().catch(() => {});
    }

    function renderRecVerificationQuestions() {
      const bar = document.getElementById('rec-vq-bar');
      if (!bar) return;
      const qs = (currentStudio && currentStudio.verification_questions) || [];
      if (!qs.length || recVqCollapsed) {
        bar.classList.remove('open');
        bar.innerHTML = '';
        return;
      }
      bar.classList.add('open');
      bar.innerHTML =
        '<div class="vq-head"><strong>❓ Quick Verification Questions (' + qs.length + ') — Listen &amp; confirm speaker identities</strong>' +
        '<button type="button" class="btn ghost xs" onclick="recVqCollapsed=true;renderRecVerificationQuestions()">Hide</button></div>' +
        qs.map((q, idx) => (
          '<div class="vq-card">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">' +
              '<span class="vq-prompt">' + escapeHtml(q.prompt) + '</span>' +
              '<div style="display:flex;gap:5px">' +
                '<button type="button" class="btn ghost xs" onclick="playClipWindow(' + Number(q.clip_start_sec || 0) + ', ' + Number(q.clip_end_sec || 5) + ')">▶ Play Clip (' + escapeHtml(q.timestamp || '00:00') + ')</button>' +
                '<button type="button" class="btn ghost xs" onclick="submitRecVerificationAnswer(' + idx + ', \'\', true)">Dismiss</button>' +
              '</div>' +
            '</div>' +
            (q.quote ? '<div class="vq-quote">“' + escapeHtml(q.quote) + '”</div>' : '') +
            '<div class="vq-opts">' +
              (q.options || []).map((opt) => (
                '<button type="button" class="vq-opt-btn" onclick="submitRecVerificationAnswer(' + idx + ', ' + escapeHtml(JSON.stringify(opt)) + ', false)">' + escapeHtml(opt) + '</button>'
              )).join('') +
            '</div>' +
            '<div class="vq-custom-row">' +
              '<input type="text" id="rec-vq-inp-' + idx + '" placeholder="' + escapeHtml(q.placeholder || 'Type exact name or role…') + '" onkeydown="if(event.key===\'Enter\') submitRecVerificationAnswer(' + idx + ', this.value, false)">' +
              '<button type="button" class="btn primary xs" onclick="submitRecVerificationAnswer(' + idx + ', document.getElementById(\'rec-vq-inp-' + idx + '\').value, false)">Apply</button>' +
            '</div>' +
          '</div>'
        )).join('');
    }

    async function submitRecVerificationAnswer(idx, answerVal, dismiss) {
      const qs = (currentStudio && currentStudio.verification_questions) || [];
      const q = qs[idx];
      if (!q || !selectedRecordingId) return;
      const ans = String(answerVal || '').trim();
      if (!dismiss && !ans) { showToast('Pick an option or type a name/role first.', true); return; }
      setLoading(true, dismiss ? 'Dismissing question…' : 'Confirming identity & syncing all exports…');
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/answer-question', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            question_id: q.id,
            kind: q.kind,
            answer: ans,
            target_speaker: q.target_speaker || '',
            find_text: q.find_text || '',
            dismiss: !!dismiss
          })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || ('HTTP ' + resp.status));
        if (data.studio) {
          currentStudio = data.studio;
          applyStudioPayload(data.studio);
        }
        showToast(dismiss ? 'Question dismissed.' : ('Confirmed: ' + ans + ' (synced all formats).'));
      } catch (e) {
        showToast('Verification failed: ' + e.message, true);
      } finally {
        setLoading(false);
      }
    }

    let docViewerState = { items: [], activeIdx: 0, rawText: '', rawMode: false };

    function renderExportsRow(exportsList) {
      const row = document.getElementById('studio-exports-row');
      docViewerState.items = Array.isArray(exportsList) ? exportsList : [];
      if (!exportsList.length) {
        row.style.display = 'none';
        row.innerHTML = '';
        return;
      }
      row.style.display = 'grid';
      row.innerHTML = '';
      exportsList.forEach((exp, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn ghost xs export-chip';
        btn.textContent = exp.label;
        btn.title = 'Preview & download ' + (exp.filename || exp.label) + (exp.size_bytes ? ' (' + Math.max(1, Math.round(exp.size_bytes / 1024)) + ' KB)' : '');
        btn.addEventListener('click', () => openDocViewer(idx));
        row.appendChild(btn);
      });
    }

    function _appendDocQuery(url, key, val) {
      return url + (url.includes('?') ? '&' : '?') + encodeURIComponent(key) + '=' + encodeURIComponent(val);
    }

    function _renderSimpleMarkdown(mdText) {
      const lines = String(mdText || '').replace(/\r\n/g, '\n').split('\n');
      let html = '';
      let inCode = false;
      for (const line of lines) {
        if (line.trim().startsWith('```')) {
          html += inCode ? '</code></pre>' : '<pre><code>';
          inCode = !inCode;
          continue;
        }
        if (inCode) { html += escapeHtml(line) + '\n'; continue; }
        const trimmed = line.trim();
        if (!trimmed) { html += '<div style="height:8px"></div>'; continue; }
        if (/^---+$/.test(trimmed)) { html += '<hr>'; continue; }
        let body = escapeHtml(line)
          .replace(/`([^`]+)`/g, '<code>$1</code>')
          .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
          .replace(/\*([^*]+)\*/g, '<em>$1</em>');
        if (trimmed.startsWith('### ')) html += '<h3>' + body.replace(/^\s*###\s+/, '') + '</h3>';
        else if (trimmed.startsWith('## ')) html += '<h2>' + body.replace(/^\s*##\s+/, '') + '</h2>';
        else if (trimmed.startsWith('# ')) html += '<h1>' + body.replace(/^\s*#\s+/, '') + '</h1>';
        else html += '<p style="margin:0 0 6px">' + body + '</p>';
      }
      if (inCode) html += '</code></pre>';
      return html;
    }

    async function openDocViewer(idx) {
      const items = docViewerState.items || [];
      if (!items.length) return;
      docViewerState.activeIdx = Math.max(0, Math.min(idx || 0, items.length - 1));
      docViewerState.rawMode = false;
      const dlg = document.getElementById('dlg-doc-viewer');
      if (dlg && !dlg.open) dlg.showModal();
      await loadDocViewerItem(docViewerState.activeIdx);
    }

    function toggleDocViewerRaw() {
      docViewerState.rawMode = !docViewerState.rawMode;
      renderDocViewerText();
    }

    function renderDocViewerText() {
      const stage = document.getElementById('doc-viewer-stage');
      const ex = docViewerState.items[docViewerState.activeIdx];
      if (!stage || !ex) return;
      const fname = String(ex.filename || '').toLowerCase();
      const isMd = ex.kind === 'court_md' || ex.kind === 'timestamped_md' || ex.kind === 'md' || fname.endsWith('.md');
      const rawBtn = document.getElementById('doc-viewer-raw-btn');
      if (rawBtn) {
        rawBtn.style.display = isMd ? 'inline-flex' : 'none';
        rawBtn.textContent = docViewerState.rawMode ? 'Rendered' : 'Raw Markdown';
      }
      if (isMd && !docViewerState.rawMode) {
        stage.innerHTML = '<article class="doc-viewer-md">' + _renderSimpleMarkdown(docViewerState.rawText) + '</article>';
      } else {
        stage.innerHTML = '<pre class="doc-viewer-pre">' + escapeHtml(docViewerState.rawText) + '</pre>';
      }
    }

    async function copyDocViewerText() {
      if (!docViewerState.rawText) return;
      try {
        await navigator.clipboard.writeText(docViewerState.rawText);
        showToast('Copied document text to clipboard.');
      } catch (e) {
        showToast('Copy failed: ' + e.message, true);
      }
    }

    async function loadDocViewerItem(idx) {
      const items = docViewerState.items || [];
      const ex = items[idx];
      if (!ex) return;
      docViewerState.activeIdx = idx;
      docViewerState.rawText = '';
      const titleEl = document.getElementById('doc-viewer-title');
      const metaEl = document.getElementById('doc-viewer-meta');
      const dlLink = document.getElementById('doc-viewer-download');
      const openLink = document.getElementById('doc-viewer-open');
      const copyBtn = document.getElementById('doc-viewer-copy');
      const rawBtn = document.getElementById('doc-viewer-raw-btn');
      const tabsEl = document.getElementById('doc-viewer-tabs');
      const stage = document.getElementById('doc-viewer-stage');

      const kb = ex.size_bytes ? (Math.max(1, Math.round(ex.size_bytes / 1024)) + ' KB') : '';
      if (titleEl) titleEl.textContent = ex.label || ex.filename || 'Document Preview';
      if (metaEl) metaEl.textContent = [ex.filename || '', kb].filter(Boolean).join(' · ');

      const inlineUrl = withQueryToken(ex.url);
      const dlUrl = withQueryToken(_appendDocQuery(ex.url, 'download', '1'));
      const fname = String(ex.filename || '').toLowerCase();
      const isPdf = ex.kind === 'pdf' || fname.endsWith('.pdf');
      const isDocx = ex.kind === 'docx' || fname.endsWith('.docx');
      const previewUrl = isDocx ? withQueryToken(_appendDocQuery(ex.url, 'preview', 'html')) : inlineUrl;

      if (dlLink) { dlLink.href = dlUrl; dlLink.setAttribute('download', ex.filename || ''); }
      if (openLink) { openLink.href = previewUrl; }
      if (tabsEl) {
        tabsEl.innerHTML = items.map((it, i) => (
          '<button type="button" class="doc-viewer-tab' + (i === idx ? ' active' : '') + '" onclick="loadDocViewerItem(' + i + ')">' + escapeHtml(it.label) + '</button>'
        )).join('');
      }
      if (copyBtn) copyBtn.style.display = 'none';
      if (rawBtn) rawBtn.style.display = 'none';
      if (!stage) return;

      if (isPdf) {
        stage.innerHTML = '<iframe class="doc-viewer-frame" src="' + escapeHtml(inlineUrl) + '#view=FitH" title="' + escapeHtml(ex.label || 'PDF Preview') + '"></iframe>';
        return;
      }
      if (isDocx) {
        stage.innerHTML = '<iframe class="doc-viewer-frame" sandbox="allow-same-origin" src="' + escapeHtml(previewUrl) + '" title="' + escapeHtml(ex.label || 'DOCX Preview') + '"></iframe>';
        return;
      }
      stage.innerHTML = '<div style="padding:28px;text-align:center;color:var(--muted);">Loading document preview…</div>';
      try {
        const res = await fetch(inlineUrl, { headers: authHeaders() });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        let text = await res.text();
        if (ex.kind === 'json' || fname.endsWith('.json')) {
          try { text = JSON.stringify(JSON.parse(text), null, 2); } catch (_) {}
        }
        docViewerState.rawText = text;
        if (copyBtn) copyBtn.style.display = 'inline-flex';
        renderDocViewerText();
      } catch (e) {
        stage.innerHTML = '<div style="padding:28px;color:#fecaca;">Preview error: ' + escapeHtml(e.message) + '</div>';
      }
    }

    (function initDocViewerLightDismissFallback() {
      if (!('closedBy' in HTMLDialogElement.prototype)) {
        document.addEventListener('pointerdown', (e) => {
          document.querySelectorAll('dialog[closedby="any"][open]').forEach((dlg) => {
            const r = dlg.getBoundingClientRect();
            dlg._pressedOutside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
          });
        });
        document.addEventListener('pointerup', (e) => {
          document.querySelectorAll('dialog[closedby="any"][open]').forEach((dlg) => {
            const r = dlg.getBoundingClientRect();
            const out = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
            if (dlg._pressedOutside && out) dlg.close();
            dlg._pressedOutside = false;
          });
        });
      }
    })();

    function toggleInspectorTags() {
      const body = document.getElementById('insp-tags-body');
      const btn = document.getElementById('insp-tags-toggle');
      const arrow = document.getElementById('insp-tags-arrow');
      if (!body) return;
      const collapsed = body.classList.toggle('collapsed');
      if (btn) btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      if (arrow) arrow.textContent = collapsed ? '▾' : '▴';
    }

    function renderInspectorTalkTime(studio) {
      const bar = document.getElementById('inspector-talktime-bar');
      const rows = document.getElementById('inspector-talktime-rows');
      const totEl = document.getElementById('insp-turn-total');
      if (!bar || !rows) return;
      const turns = Array.isArray(studio && studio.turns) ? studio.turns : [];
      const speakers = Array.isArray(studio && studio.speakers) ? studio.speakers : [];
      bar.innerHTML = '';
      rows.innerHTML = '';
      if (totEl) totEl.textContent = turns.length ? (turns.length + ' turns') : '';
      if (!turns.length) {
        rows.innerHTML = '<div class="muted" style="font-size:0.74rem;">No turns yet.</div>';
        return;
      }
      const durBySp = {};
      const cntBySp = {};
      let totalDur = 0;
      turns.forEach((t) => {
        const sp = String(t.speaker || 'Speaker 1').trim() || 'Speaker 1';
        const d = Math.max(0.4, (Number(t.end_ms || t.start_ms || 0) - Number(t.start_ms || 0)) / 1000);
        durBySp[sp] = (durBySp[sp] || 0) + d;
        cntBySp[sp] = (cntBySp[sp] || 0) + 1;
        totalDur += d;
      });
      const ordered = Object.keys(durBySp).sort((a, b) => durBySp[b] - durBySp[a]);
      ordered.forEach((sp) => {
        const pct = totalDur > 0 ? Math.max(1, Math.round((durBySp[sp] / totalDur) * 100)) : 0;
        const col = speakerHexColor(sp, speakers);
        const seg = document.createElement('div');
        seg.className = 'talktime-seg';
        seg.style.width = pct + '%';
        seg.style.background = col;
        seg.title = sp + ': ' + pct + '% (' + cntBySp[sp] + ' turns) — click to filter';
        seg.onclick = () => setSpeakerFilter(txSpeakerFilter === sp ? '' : sp);
        bar.appendChild(seg);

        const r = document.createElement('div');
        r.className = 'talktime-row' + (txSpeakerFilter === sp ? ' active' : '');
        r.title = 'Click to filter turns by ' + sp;
        r.onclick = () => setSpeakerFilter(txSpeakerFilter === sp ? '' : sp);
        r.innerHTML =
          '<span style="display:inline-flex; align-items:center; gap:6px; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">' +
            '<span class="sp-dot" style="background:' + col + ';"></span>' +
            '<span style="overflow:hidden; text-overflow:ellipsis;">' + escapeHtml(sp) + '</span>' +
          '</span>' +
          '<span class="mono muted" style="font-size:0.72rem; flex-shrink:0;">' + pct + '%</span>';
        rows.appendChild(r);
      });
    }

    function renderInspectorBookmarks(studio) {
      const list = document.getElementById('inspector-bookmarks-list');
      const cnt = document.getElementById('insp-bm-count');
      if (!list) return;
      list.innerHTML = '';
      const flags = (studio && studio.analysis && Array.isArray(studio.analysis.noteworthy_flags))
        ? studio.analysis.noteworthy_flags : [];
      const items = [];
      flags.forEach((fl) => {
        const high = fl.severity === 'high';
        const shortLbl = String(fl.label || 'Flag').split('/')[0].trim();
        (fl.evidence || []).slice(0, 3).forEach((ev) => {
          const sec = ev.start_seconds !== undefined && ev.start_seconds !== null
            ? Number(ev.start_seconds)
            : (Number(ev.start_ms || 0) / 1000);
          items.push({
            sec: Number.isFinite(sec) ? Math.max(0, sec) : 0,
            ts: ev.timestamp || fmtTime(Number.isFinite(sec) ? Math.max(0, sec) : 0),
            label: shortLbl,
            fullLabel: fl.label || shortLbl,
            high,
            quote: ev.text || '',
            speaker: ev.speaker || ''
          });
        });
      });
      items.sort((a, b) => a.sec - b.sec);
      if (cnt) cnt.textContent = items.length ? (items.length + ' pins') : '';
      if (!items.length) {
        list.innerHTML = '<div class="muted" style="font-size:0.74rem;">No safety or legal flags detected in this recording.</div>';
        return;
      }
      items.slice(0, 12).forEach((it) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'bm-item';
        b.title = (it.speaker ? (it.speaker + ': ') : '') + it.quote;
        b.onclick = () => {
          playFromSeconds(it.sec);
          setTimeout(() => scrollToActiveTurn(true), 120);
        };
        b.innerHTML =
          '<span class="bm-ts">▶ ' + escapeHtml(it.ts) + '</span>' +
          '<span class="bm-pill ' + (it.high ? 'high' : 'med') + '">' + (it.high ? '⚠ ' : '★ ') + escapeHtml(it.label) + '</span>';
        list.appendChild(b);
      });
    }

    function renderWaveformFlagPills() {
      const wrap = document.getElementById('waveform-flag-pills');
      if (!wrap) return;
      wrap.innerHTML = '';
      if (!waveformFlags.length || !waveformDuration) {
        wrap.classList.remove('visible');
        return;
      }
      // Pick up to 4 well-spaced representative forensic flag pins so labels never collide
      const sorted = [...waveformFlags].sort((a, b) => (b.high ? 1 : 0) - (a.high ? 1 : 0) || a.sec - b.sec);
      const chosen = [];
      sorted.forEach((fl) => {
        const pct = Math.max(6, Math.min(94, (fl.sec / Math.max(1, waveformDuration)) * 100));
        if (chosen.every((c) => Math.abs(c.pct - pct) >= 18) && chosen.length < 4) {
          chosen.push({ ...fl, pct });
        }
      });
      if (!chosen.length) {
        wrap.classList.remove('visible');
        return;
      }
      wrap.classList.add('visible');
      chosen.sort((a, b) => a.pct - b.pct).forEach((fl) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'wf-flag-pill' + (fl.high ? ' high' : '');
        btn.style.left = fl.pct.toFixed(1) + '%';
        const shortLbl = String(fl.label || 'Flag').split('/')[0].trim();
        btn.textContent = (fl.high ? '⚠ ' : '★ ') + fmtTime(fl.sec) + ' ' + shortLbl;
        btn.title = 'Jump to ' + fmtTime(fl.sec) + ' — ' + fl.label;
        btn.onclick = () => {
          playFromSeconds(fl.sec);
          setTimeout(() => scrollToActiveTurn(true), 120);
        };
        wrap.appendChild(btn);
      });
    }

    function setQuickVaultFilter(tagKey) {
      selectedTagFilter = (tagKey === 'all') ? '' : tagKey;
      const sel = document.getElementById('vault-tag-select');
      if (sel) sel.value = selectedTagFilter;
      document.querySelectorAll('.qf-chip').forEach((ch) => {
        ch.classList.toggle('active', ch.dataset.qf === tagKey);
      });
      loadVaultList();
    }

    function setTranscriptView(mode) {
      transcriptViewMode = mode === 'court' ? 'court' : 'diarization';
      document.getElementById('view-diarization-btn').classList.toggle('active', transcriptViewMode === 'diarization');
      document.getElementById('view-court-btn').classList.toggle('active', transcriptViewMode === 'court');
      clearHighlightSelection();
      renderTranscriptBody();
    }

    let pendingAiModifyPlan = null;

    function toggleDrawer(id) {
      ['ai-modify-drawer', 'find-replace-drawer', 'rename-speaker-drawer', 'reanalyze-audio-drawer'].forEach((other) => {
        const el = document.getElementById(other);
        if (!el) return;
        if (other === id) el.classList.toggle('open');
        else el.classList.remove('open');
      });
      if (id === 'ai-modify-drawer') {
        const inp = document.getElementById('ai-modify-input');
        if (inp) setTimeout(() => inp.focus(), 20);
      }
    }

    function prefillAiModify(text) {
      const inp = document.getElementById('ai-modify-input');
      if (inp) {
        inp.value = text;
        inp.focus();
      }
      pendingAiModifyPlan = null;
      const box = document.getElementById('ai-modify-preview');
      if (box) box.style.display = 'none';
    }

    function renderAiModifyPreview(plan) {
      const box = document.getElementById('ai-modify-preview');
      if (!box) return;
      if (!plan) {
        box.style.display = 'none';
        box.innerHTML = '';
        return;
      }
      const renames = Array.isArray(plan.speaker_renames) ? plan.speaker_renames : [];
      const replaces = Array.isArray(plan.find_replaces) ? plan.find_replaces : [];
      const tedits = Array.isArray(plan.turn_edits) ? plan.turn_edits : [];
      const total = renames.length + replaces.length + tedits.length;

      let html = '<div style="display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:6px;">' +
        '<strong style="color:var(--cyan);">✦ Proposed Modification Plan</strong>' +
        '<span class="engine-pill">' + escapeHtml(plan.engine || 'Local LLM') + '</span></div>';
      if (plan.summary) {
        html += '<div style="color:var(--text); margin-bottom:8px;">' + escapeHtml(plan.summary) + '</div>';
      }
      if (!total) {
        html += '<div class="muted">No matching speaker names, text phrases, or turn indices were found for this instruction. Try naming the exact speaker or phrase to change.</div>';
      } else {
        html += '<ul style="margin:0 0 8px; padding-left:18px; display:flex; flex-direction:column; gap:4px;">';
        renames.forEach((rn) => {
          html += '<li><strong>Rename Speaker:</strong> <code>' + escapeHtml(rn.from) + '</code> → <strong style="color:var(--gold);">' + escapeHtml(rn.to) + '</strong> <span class="muted">(' + rn.affected_turns + ' turn(s))</span></li>';
        });
        replaces.forEach((fr) => {
          html += '<li><strong>Replace Text:</strong> <code>' + escapeHtml(fr.find) + '</code> → <strong style="color:var(--green);">' + escapeHtml(fr.replace) + '</strong> <span class="muted">(' + fr.matches + ' match(es))</span></li>';
        });
        tedits.forEach((te) => {
          const parts = [];
          if (te.speaker) parts.push('speaker → <strong>' + escapeHtml(te.speaker) + '</strong>');
          if (te.text) parts.push('text → "' + escapeHtml(te.text.slice(0, 90)) + (te.text.length > 90 ? '…' : '') + '"');
          html += '<li><strong>Turn #' + (Number(te.turn_index) + 1) + '</strong>' + (te.timestamp ? ' <span class="mono muted">(' + escapeHtml(te.timestamp) + ')</span>' : '') + ': ' + parts.join(', ') + '</li>';
        });
        html += '</ul>';
      }
      box.innerHTML = html;
      box.style.display = 'block';
    }

    async function runAiModify(applyNow) {
      if (!selectedRecordingId) return;
      const inp = document.getElementById('ai-modify-input');
      const instr = (inp ? inp.value : '').trim();
      if (!instr && !pendingAiModifyPlan) {
        showTxToast('Describe how you want the transcript or speakers modified first.', true);
        return;
      }
      const prevBtn = document.getElementById('btn-ai-modify-preview');
      const applyBtn = document.getElementById('btn-ai-modify-apply');
      if (prevBtn) prevBtn.disabled = true;
      if (applyBtn) applyBtn.disabled = true;
      showTxToast(applyNow ? 'Applying AI-directed modifications & syncing all versions…' : 'Planning modifications with local LLM…', false);
      try {
        const body = { instruction: instr, apply: !!applyNow, re_render_linked: true };
        if (applyNow && pendingAiModifyPlan && pendingAiModifyPlan._instruction === instr) {
          body.plan = pendingAiModifyPlan;
        }
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/ai-modify', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify(body),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'AI modify failed.', true);
          return;
        }
        if (!applyNow) {
          pendingAiModifyPlan = data.plan || null;
          if (pendingAiModifyPlan) pendingAiModifyPlan._instruction = instr;
          renderAiModifyPreview(pendingAiModifyPlan);
          const n = (pendingAiModifyPlan && pendingAiModifyPlan.total_actions) || 0;
          showTxToast(n ? ('Preview ready (' + n + ' planned action(s)). Click Apply & Sync All to commit.') : 'Preview ready — no matching edits found.', !n);
        } else {
          pendingAiModifyPlan = null;
          renderAiModifyPreview(null);
          if (data.studio) renderStudio(data.studio);
          loadVaultList();
          const applied = Number(data.edits_applied || 0);
          showTxToast(applied ? ('Applied ' + applied + ' AI-directed edit(s) across all transcript formats & Court PDF/DOCX.') : 'No matching edits were needed.', false);
          if (applied) toggleDrawer('ai-modify-drawer');
        }
      } catch (err) {
        showTxToast('AI modify error: ' + err, true);
      } finally {
        if (prevBtn) prevBtn.disabled = false;
        if (applyBtn) applyBtn.disabled = false;
      }
    }

    function showSpeakerReanalyzeBar() {
      const bar = document.getElementById('speaker-reanalyze-bar');
      if (bar) bar.classList.add('visible');
    }

    function hideSpeakerReanalyzeBar() {
      const bar = document.getElementById('speaker-reanalyze-bar');
      if (bar) bar.classList.remove('visible');
    }

    async function reanalyzeStudioSpeakers(mode) {
      if (!selectedRecordingId) return;
      const isGpu = mode === 'gpu_rediarize';
      const profile = document.getElementById('studio-tx-profile')?.value || 'dual';
      setLoading(true, isGpu ? 'Starting GPU speaker re-diarization with your updated roster…' : 'Re-analyzing speaker clusters & syncing all transcript versions…');
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/reanalyze-speakers', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ mode: isGpu ? 'gpu_rediarize' : 'fast', profile, re_render_linked: true }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'Speaker re-analysis failed.', true);
          return;
        }
        hideSpeakerReanalyzeBar();
        if (isGpu) {
          const rStr = Array.isArray(data.roster) && data.roster.length ? (' with roster: ' + data.roster.join(', ')) : '';
          showTxToast('Local GPU speaker re-diarization started' + rStr + ' — turns, Court PDF/DOCX & Gist will refresh automatically.', false);
          loadVaultList();
          selectRecording(selectedRecordingId, true);
        } else {
          if (data.studio) renderStudio(data.studio);
          const cnt = Number(data.turns_updated || 0);
          showTxToast(
            cnt > 0
              ? ('Speaker diarization re-analyzed: updated ' + cnt + ' turn(s), synced all transcript versions & refreshed Gist.')
              : 'Speaker clusters verified and Gist/exports synchronized (all turns already matched confirmed speaker labels).',
            false
          );
          loadVaultList();
        }
      } catch (err) {
        showTxToast('Speaker re-analysis error: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    async function triggerAudioReanalyze(mode) {
      if (!selectedRecordingId) return;
      const isGpu = mode === 'gpu_fresh';
      const profile = document.getElementById('reanalyze-gpu-profile')?.value || 'dual';
      const keepRoster = !!document.getElementById('reanalyze-keep-roster')?.checked;
      const resetTitle = isGpu
        ? !!document.getElementById('reanalyze-reset-title-gpu')?.checked
        : !!document.getElementById('reanalyze-reset-title-instant')?.checked;
      setLoading(
        true,
        isGpu
          ? 'Launching full fresh GPU re-analysis from original untouched audio…'
          : 'Reverting manual edits to untouched original source & re-analyzing…'
      );
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/reanalyze-audio', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            mode: isGpu ? 'gpu_fresh' : 'reset_original',
            profile,
            keep_roster: keepRoster,
            reset_title: resetTitle,
            re_render_linked: true,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'Audio re-analysis failed.', true);
          return;
        }
        toggleDrawer('reanalyze-audio-drawer');
        hideSpeakerReanalyzeBar();
        if (isGpu) {
          showTxToast('Full fresh GPU audio re-analysis started (' + profile + ') from untouched SHA-256 audio — transcripts & Gist will refresh automatically.', false);
          loadVaultList();
          selectRecording(selectedRecordingId, true);
        } else {
          if (data.studio) renderStudio(data.studio);
          showTxToast('Reverted manual edits to original source (' + (data.restored_from || 'original') + '), synced all exports & regenerated Gist.', false);
          loadVaultList();
        }
      } catch (err) {
        showTxToast('Audio re-analysis error: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    const SPEAKER_HEX = ['#d4a853', '#38bdf8', '#34d399', '#c084fc', '#fbbf24'];
    function speakerHexColor(name, speakers) {
      const idx = Math.max(0, (speakers || []).indexOf(name));
      return SPEAKER_HEX[idx % SPEAKER_HEX.length];
    }

    function speakerColorClass(name, speakers) {
      const idx = Math.max(0, (speakers || []).indexOf(name));
      return idx === 0 ? '' : ' sp-' + ((idx % 4) + 1);
    }

    function renderSpeakerFilterChips(studio) {
      const bar = document.getElementById('tx-filter-bar');
      const wrap = document.getElementById('tx-speaker-chips');
      if (!bar || !wrap) return;
      const turns = Array.isArray(studio && studio.turns) ? studio.turns : [];
      if (!turns.length) {
        bar.style.display = 'none';
        return;
      }
      bar.style.display = 'flex';
      const speakers = studio.speakers || [];
      const counts = {};
      turns.forEach((t) => {
        const s = t.speaker || 'Speaker 1';
        counts[s] = (counts[s] || 0) + 1;
      });
      wrap.innerHTML = '';

      const allBtn = document.createElement('button');
      allBtn.type = 'button';
      allBtn.className = 'sp-filter-chip' + (!txSpeakerFilter ? ' active' : '');
      allBtn.textContent = 'All (' + turns.length + ')';
      allBtn.onclick = () => setSpeakerFilter('');
      wrap.appendChild(allBtn);

      speakers.forEach((sp) => {
        const c = counts[sp] || 0;
        if (!c) return;
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'sp-filter-chip' + (txSpeakerFilter === sp ? ' active' : '');
        const dot = document.createElement('span');
        dot.className = 'sp-dot';
        dot.style.background = speakerHexColor(sp, speakers);
        b.appendChild(dot);
        const lbl = document.createElement('span');
        lbl.textContent = sp + ' (' + c + ')';
        b.appendChild(lbl);
        b.onclick = () => setSpeakerFilter(txSpeakerFilter === sp ? '' : sp);
        wrap.appendChild(b);
      });
    }

    function setSpeakerFilter(sp) {
      txSpeakerFilter = sp || '';
      if (currentStudio) {
        renderSpeakerFilterChips(currentStudio);
        renderInspectorTalkTime(currentStudio);
      }
      renderTranscriptBody();
    }

    function onTranscriptLocalFilter(val) {
      txLocalFilterQuery = String(val || '').trim();
      renderTranscriptBody();
    }

    function renderHighlightedTextHtml(text, query) {
      const raw = String(text || '');
      if (!query) return escapeHtml(raw);
      const qLow = query.toLowerCase();
      const rawLow = raw.toLowerCase();
      let out = '';
      let pos = 0;
      let idx = rawLow.indexOf(qLow, pos);
      while (idx !== -1) {
        out += escapeHtml(raw.slice(pos, idx)) + '<mark class="tx-hit">' + escapeHtml(raw.slice(idx, idx + query.length)) + '</mark>';
        pos = idx + query.length;
        idx = rawLow.indexOf(qLow, pos);
      }
      out += escapeHtml(raw.slice(pos));
      return out;
    }

    function renderTranscriptBody() {
      const body = document.getElementById('transcript-body');
      const countEl = document.getElementById('tx-filter-match-count');
      if (!currentStudio) return;
      const turns = Array.isArray(currentStudio.turns) ? currentStudio.turns : [];
      if (!turns.length) {
        body.innerHTML = '<div class="muted" style="padding:24px; text-align:center;">No transcript turns stored for this recording yet.</div>';
        if (countEl) countEl.textContent = '';
        return;
      }
      const qLow = txLocalFilterQuery.toLowerCase();
      const matchedSet = new Set();
      turns.forEach((t, i) => {
        const spOk = !txSpeakerFilter || String(t.speaker || 'Speaker 1') === txSpeakerFilter;
        const txtOk = !qLow || String(t.text || '').toLowerCase().includes(qLow) || String(t.speaker || '').toLowerCase().includes(qLow);
        if (spOk && txtOk) matchedSet.add(i);
      });
      if (countEl) {
        if (txSpeakerFilter || qLow) {
          countEl.textContent = matchedSet.size + ' / ' + turns.length + ' turns';
        } else {
          countEl.textContent = turns.length + ' turns';
        }
      }
      if (!matchedSet.size) {
        body.innerHTML = '<div class="muted" style="padding:28px; text-align:center;">No turns match your speaker/text filter. <button type="button" class="ghost xs" style="margin-left:8px;" onclick="setSpeakerFilter(\'\'); document.getElementById(\'tx-local-filter\').value=\'\'; onTranscriptLocalFilter(\'\');">Clear Filter</button></div>';
        return;
      }
      if (transcriptViewMode === 'court') {
        renderCourtTranscriptView(body, currentStudio, matchedSet);
      } else {
        renderDiarizationView(body, currentStudio, matchedSet);
      }
      if (lastActiveTurnIdx >= 0) {
        highlightActiveTurn((audioEl.currentTime || 0) * 1000, true);
      }
    }

    function buildInlineTurnEditor(t, idx, extraClass) {
      const ed = document.createElement('div');
      ed.className = 'turn-editor' + (extraClass ? (' ' + extraClass) : '');

      const spRow = document.createElement('div');
      spRow.className = 'row';
      const spLbl = document.createElement('label');
      spLbl.className = 'muted';
      spLbl.style.fontSize = '0.76rem';
      spLbl.textContent = 'Speaker:';
      const spInp = document.createElement('input');
      spInp.type = 'text';
      spInp.id = 'edit-turn-speaker-' + idx;
      spInp.value = t.speaker || '';
      spInp.style.minWidth = '200px';
      spRow.appendChild(spLbl);
      spRow.appendChild(spInp);
      const hint = document.createElement('span');
      hint.className = 'muted';
      hint.style.fontSize = '0.72rem';
      hint.style.marginLeft = 'auto';
      hint.textContent = 'Ctrl+Enter to save · Esc to cancel';
      spRow.appendChild(hint);
      ed.appendChild(spRow);

      const ta = document.createElement('textarea');
      ta.id = 'edit-turn-text-' + idx;
      ta.value = t.text || '';
      ta.onkeydown = (ev) => {
        if ((ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') {
          ev.preventDefault();
          saveSingleTurnEdit(idx);
        } else if (ev.key === 'Escape') {
          ev.preventDefault();
          editingTurnIndex = null;
          renderTranscriptBody();
        }
      };
      ed.appendChild(ta);

      const actions = document.createElement('div');
      actions.className = 'row';
      actions.style.justifyContent = 'flex-end';
      const cancelB = document.createElement('button');
      cancelB.type = 'button';
      cancelB.className = 'ghost sm';
      cancelB.textContent = 'Cancel';
      cancelB.onclick = () => { editingTurnIndex = null; renderTranscriptBody(); };
      const saveB = document.createElement('button');
      saveB.type = 'button';
      saveB.className = 'primary sm';
      saveB.textContent = 'Save & Sync All Versions';
      saveB.onclick = () => saveSingleTurnEdit(idx);
      actions.appendChild(cancelB);
      actions.appendChild(saveB);
      ed.appendChild(actions);
      setTimeout(() => ta.focus(), 10);
      return ed;
    }

    function renderDiarizationView(body, studio, matchedSet) {
      body.innerHTML = '';
      const speakers = studio.speakers || [];
      let renderedCount = 0;
      studio.turns.forEach((t, idx) => {
        if (matchedSet && !matchedSet.has(idx)) return;
        const isEditing = editingTurnIndex === idx;
        const card = document.createElement('div');
        card.className = 'turn-card' + (renderedCount >= 18 ? ' deferred-render' : '') + (isEditing ? ' is-editing' : '');
        renderedCount++;
        card.dataset.turnIdx = String(idx);
        card.dataset.startMs = String(t.start_ms || 0);
        card.dataset.endMs = String(t.end_ms || t.start_ms || 0);

        const gutter = document.createElement('div');
        gutter.className = 'turn-gutter';

        const sp = document.createElement('span');
        sp.className = 'speaker-pill' + speakerColorClass(t.speaker, speakers);
        sp.textContent = t.speaker || 'Speaker 1';
        gutter.appendChild(sp);

        const tsRow = document.createElement('div');
        tsRow.className = 'row';
        tsRow.style.gap = '5px';
        const ts = document.createElement('button');
        ts.type = 'button';
        ts.className = 'ts-btn';
        ts.textContent = '▶ ' + fmtTime((t.start_ms || 0) / 1000) + ' – ' + fmtTime((t.end_ms || 0) / 1000);
        ts.title = 'Play from this turn';
        ts.onclick = () => playFromSeconds((t.start_ms || 0) / 1000);
        tsRow.appendChild(ts);

        if (t.edited) {
          const eb = document.createElement('span');
          eb.className = 'edited-badge';
          eb.textContent = 'Edited';
          eb.title = t.raw_text ? ('Original: ' + t.raw_text) : 'Manually corrected';
          tsRow.appendChild(eb);
        }
        gutter.appendChild(tsRow);
        card.appendChild(gutter);

        if (isEditing) {
          card.appendChild(buildInlineTurnEditor(t, idx, ''));
        } else {
          const textDiv = document.createElement('div');
          textDiv.className = 'turn-text selectable-turn';
          textDiv.dataset.turnIdx = String(idx);
          textDiv.dataset.startMs = String(t.start_ms || 0);
          textDiv.dataset.endMs = String(t.end_ms || t.start_ms || 0);
          if (txLocalFilterQuery) {
            textDiv.innerHTML = renderHighlightedTextHtml(t.text || '', txLocalFilterQuery);
          } else {
            textDiv.textContent = t.text || '';
          }
          card.appendChild(textDiv);

          const actions = document.createElement('div');
          actions.className = 'turn-actions';
          const editBtn = document.createElement('button');
          editBtn.type = 'button';
          editBtn.className = 'ghost xs';
          editBtn.textContent = 'Edit';
          editBtn.onclick = () => {
            editingTurnIndex = idx;
            renderTranscriptBody();
          };
          actions.appendChild(editBtn);
          card.appendChild(actions);
        }

        body.appendChild(card);
      });
    }

    function renderCourtTranscriptView(body, studio, matchedSet) {
      body.innerHTML = '';
      const banner = document.createElement('div');
      banner.className = 'court-banner';
      banner.innerHTML =
        '<strong>UNCERTIFIED AUTOMATED TRANSCRIPT — COURT-REPORTER 25-LINE FORMAT</strong> · ' +
        'Click any line timestamp to play, highlight any text to play that exact audio span, or click <em>Edit</em> (or double-click any line) to edit right inline and sync all formats (including linked Court PDF/DOCX).';
      body.appendChild(banner);

      const pages = (studio.court && Array.isArray(studio.court.pages)) ? studio.court.pages : [];
      const totalPages = pages.length || 1;
      const recTitle = (studio.recording && studio.recording.title) || 'RECORDING';
      const turns = studio.turns || [];
      let renderedInlineEditorForTurn = false;
      const isFiltering = !!(txSpeakerFilter || txLocalFilterQuery);

      pages.forEach((pg, pgIdx) => {
        const pgLines = pg.lines || [];
        if (isFiltering && matchedSet) {
          const hasMatch = pgLines.some((ln) => ln.turn_index !== null && ln.turn_index !== undefined && matchedSet.has(ln.turn_index));
          if (!hasMatch) return;
        }
        const sheet = document.createElement('div');
        sheet.className = 'court-page' + (pgIdx >= 2 ? ' deferred-render' : '');

        const head = document.createElement('div');
        head.className = 'court-page-head';
        head.innerHTML = '<span>' + escapeHtml(recTitle) + '</span><span>Page ' + pg.page_number + ' of ' + totalPages + '</span>';
        sheet.appendChild(head);

        const linesWrap = document.createElement('div');
        linesWrap.className = 'court-lines';

        pgLines.forEach((ln) => {
          const tIdx = ln.turn_index;
          if (isFiltering && matchedSet && tIdx !== null && tIdx !== undefined && !matchedSet.has(tIdx)) {
            return;
          }
          const turn = (tIdx !== null && tIdx !== undefined) ? turns[tIdx] : null;
          const isEditingThisTurn = (turn !== null && editingTurnIndex === tIdx);

          // While editing a multi-line turn inline in Court view, collapse its continuation lines into the single inline editor
          if (isEditingThisTurn && renderedInlineEditorForTurn) {
            return;
          }

          const row = document.createElement('div');
          row.className = 'court-line';
          if (tIdx !== null && tIdx !== undefined) {
            row.dataset.turnIdx = String(tIdx);
            row.dataset.startMs = String(ln.start_ms || 0);
            row.dataset.endMs = String(ln.end_ms || 0);
          }

          const num = document.createElement('span');
          num.className = 'court-ln';
          num.textContent = String(ln.line_number);
          row.appendChild(num);

          const txt = document.createElement('span');
          txt.className = 'court-text' + (turn ? ' selectable-turn' : '');
          if (turn) {
            txt.dataset.turnIdx = String(tIdx);
            txt.dataset.startMs = String(ln.start_ms || 0);
            txt.dataset.endMs = String(ln.end_ms || 0);
            txt.dataset.courtLine = '1';
            txt.ondblclick = () => {
              editingTurnIndex = tIdx;
              renderTranscriptBody();
            };
          }
          txt.textContent = isEditingThisTurn
            ? ('Editing ' + (turn.speaker || 'Speaker 1') + ' (' + fmtTime((turn.start_ms || 0) / 1000) + ' – ' + fmtTime((turn.end_ms || 0) / 1000) + ')')
            : (ln.text || '');
          if (isEditingThisTurn) {
            txt.style.color = 'var(--gold)';
            txt.style.fontWeight = '700';
          }
          row.appendChild(txt);

          const acts = document.createElement('span');
          acts.className = 'court-line-actions';
          if (turn && (ln.is_first_line_of_turn || isEditingThisTurn)) {
            if (turn.edited) {
              const eb = document.createElement('span');
              eb.className = 'edited-badge';
              eb.textContent = 'Edited';
              acts.appendChild(eb);
            }
            const pBtn = document.createElement('button');
            pBtn.type = 'button';
            pBtn.className = 'ts-btn';
            pBtn.textContent = '▶ ' + fmtTime((ln.start_ms || 0) / 1000);
            pBtn.onclick = () => playFromSeconds((ln.start_ms || 0) / 1000);
            acts.appendChild(pBtn);

            const eBtn = document.createElement('button');
            eBtn.type = 'button';
            eBtn.className = 'ghost xs';
            eBtn.textContent = isEditingThisTurn ? 'Cancel' : 'Edit';
            eBtn.onclick = () => {
              editingTurnIndex = isEditingThisTurn ? null : tIdx;
              renderTranscriptBody();
            };
            acts.appendChild(eBtn);
          }
          row.appendChild(acts);
          linesWrap.appendChild(row);

          if (isEditingThisTurn && !renderedInlineEditorForTurn) {
            renderedInlineEditorForTurn = true;
            linesWrap.appendChild(buildInlineTurnEditor(turn, tIdx, 'court-inline-editor'));
          }
        });

        sheet.appendChild(linesWrap);
        body.appendChild(sheet);
      });
    }

    // =========================================================================
    // Audio Playback, Speaker-Colored Waveform Timeline, 60fps Follow-Along & Shortcuts
    // =========================================================================
    const audioEl = document.getElementById('studio-audio');
    const scrubberEl = document.getElementById('player-scrubber');

    function buildWaveformModel(studio) {
      const binsCount = 150;
      const rec = (studio && studio.recording) || {};
      const turns = Array.isArray(studio && studio.turns) ? studio.turns : [];
      const speakers = (studio && studio.speakers) || [];
      let durSec = Number(rec.duration_seconds || 0);
      if (turns.length) {
        const lastEnd = Number(turns[turns.length - 1].end_ms || turns[turns.length - 1].start_ms || 0) / 1000;
        if (lastEnd > durSec) durSec = lastEnd;
      }
      waveformDuration = Math.max(1, durSec || 1);
      const bins = Array.from({ length: binsCount }, () => ({ amp: 0.10, color: '#475569', speaker: '' }));
      const binDur = waveformDuration / binsCount;

      turns.forEach((t) => {
        const s = Math.max(0, Number(t.start_ms || 0) / 1000);
        const e = Math.max(s + 0.35, Number(t.end_ms || t.start_ms || 0) / 1000);
        const words = Math.max(1, String(t.text || '').trim().split(/\s+/).filter(Boolean).length);
        const density = Math.min(1.0, Math.max(0.28, (words / Math.max(0.8, e - s)) / 3.4));
        const col = speakerHexColor(t.speaker || 'Speaker 1', speakers);
        const b0 = Math.max(0, Math.min(binsCount - 1, Math.floor(s / binDur)));
        const b1 = Math.max(b0, Math.min(binsCount - 1, Math.floor(e / binDur)));
        for (let b = b0; b <= b1; b++) {
          const wave = 0.78 + 0.22 * Math.abs(Math.sin(b * 1.7 + words));
          const val = Math.min(1.0, density * wave);
          if (val >= bins[b].amp) {
            bins[b].amp = val;
            bins[b].color = col;
            bins[b].speaker = t.speaker || 'Speaker 1';
          }
        }
      });
      waveformBins = bins;

      // Collect safety/forensics flag markers along the timeline
      const flags = [];
      const nf = (studio && studio.analysis && Array.isArray(studio.analysis.noteworthy_flags)) ? studio.analysis.noteworthy_flags : [];
      nf.forEach((fl) => {
        (fl.evidence || []).forEach((ev) => {
          const sec = Math.max(0, Number(ev.start_ms || 0) / 1000);
          flags.push({
            sec,
            label: fl.label || 'Noteworthy',
            high: fl.severity === 'high',
          });
        });
      });
      waveformFlags = flags;
    }

    function drawWaveformTimeline() {
      const canvas = document.getElementById('player-timeline-canvas');
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const cw = Math.round(rect.width * dpr);
      const ch = Math.round(rect.height * dpr);
      if (canvas.width !== cw || canvas.height !== ch) {
        canvas.width = cw;
        canvas.height = ch;
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.save();
      ctx.scale(dpr, dpr);
      const w = rect.width;
      const h = rect.height;
      ctx.clearRect(0, 0, w, h);

      const dur = (Number.isFinite(audioEl.duration) && audioEl.duration > 0) ? audioEl.duration : Math.max(1, waveformDuration);
      const cur = Math.max(0, Math.min(dur, audioEl.currentTime || 0));
      const playRatio = dur > 0 ? (cur / dur) : 0;

      // Highlighted text selection window overlay
      if (selectionWindow && dur > 0) {
        const x0 = Math.max(0, (selectionWindow.startSec / dur) * w);
        const x1 = Math.min(w, (selectionWindow.endSec / dur) * w);
        ctx.fillStyle = 'rgba(56, 189, 248, 0.22)';
        ctx.fillRect(x0, 0, Math.max(3, x1 - x0), h);
      }

      // Draw speaker-colored waveform bars
      const n = waveformBins.length || 1;
      const step = w / n;
      const barW = Math.max(1.5, step - 1.5);
      const midY = h * 0.54;
      for (let i = 0; i < n; i++) {
        const bin = waveformBins[i] || { amp: 0.1, color: '#475569' };
        const x = i * step + 0.5;
        const barRatio = (i + 0.5) / n;
        const barH = Math.max(3, bin.amp * (h * 0.68));
        ctx.globalAlpha = barRatio <= playRatio ? 0.96 : 0.38;
        ctx.fillStyle = bin.color;
        ctx.fillRect(x, midY - barH / 2, barW, barH);
      }
      ctx.globalAlpha = 1.0;

      // Safety / Forensics flag markers along top edge
      waveformFlags.forEach((fl) => {
        const fx = Math.max(3, Math.min(w - 3, (fl.sec / dur) * w));
        ctx.fillStyle = fl.high ? '#f87171' : '#f59e0b';
        ctx.beginPath();
        ctx.arc(fx, 5, 3, 0, Math.PI * 2);
        ctx.fill();
      });

      // Glowing gold playhead beam
      const px = Math.max(1, Math.min(w - 1, playRatio * w));
      ctx.fillStyle = '#fde68a';
      ctx.fillRect(px - 1, 0, 2, h);
      ctx.restore();
    }

    function updateNowSpeakingPill(activeIdx) {
      const pill = document.getElementById('now-speaking-pill');
      const txt = document.getElementById('now-speaking-text');
      if (!pill || !txt) return;
      const turns = (currentStudio && Array.isArray(currentStudio.turns)) ? currentStudio.turns : [];
      if (activeIdx >= 0 && turns[activeIdx]) {
        const sp = turns[activeIdx].speaker || 'Speaker 1';
        txt.textContent = sp + ' · Turn ' + (activeIdx + 1) + ' / ' + turns.length;
        pill.style.display = 'inline-flex';
        pill.classList.toggle('is-playing', !audioEl.paused);
      } else {
        pill.style.display = 'none';
        pill.classList.remove('is-playing');
      }
    }

    function scrollToActiveTurn(forceCenter) {
      const body = document.getElementById('transcript-body');
      if (!body || lastActiveTurnIdx < 0) return;
      const el = body.querySelector('.turn-card[data-turn-idx="' + lastActiveTurnIdx + '"], .court-line[data-turn-idx="' + lastActiveTurnIdx + '"]');
      if (!el) return;
      const scrollParent = document.getElementById('transcript-scroll-wrap') || document.getElementById('studio-active') || body;
      const rect = el.getBoundingClientRect();
      const bRect = scrollParent.getBoundingClientRect();
      if (forceCenter || rect.top < bRect.top + 36 || rect.bottom > bRect.bottom - 36) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }

    function jumpTurnDelta(delta) {
      const turns = (currentStudio && Array.isArray(currentStudio.turns)) ? currentStudio.turns : [];
      if (!turns.length || !audioEl.src) return;
      let curIdx = lastActiveTurnIdx;
      if (curIdx < 0) {
        const curMs = (audioEl.currentTime || 0) * 1000;
        curIdx = turns.findIndex((t) => Number(t.end_ms || t.start_ms || 0) >= curMs);
        if (curIdx < 0) curIdx = 0;
      }
      const nextIdx = Math.max(0, Math.min(turns.length - 1, curIdx + delta));
      playFromSeconds((Number(turns[nextIdx].start_ms || 0)) / 1000);
      lastActiveTurnIdx = nextIdx;
      scrollToActiveTurn(true);
    }

    function toggleKbdLegend() {
      const el = document.getElementById('kbd-legend');
      if (el) el.classList.toggle('open');
    }

    function startFollowLoop() {
      if (rafFollowId) return;
      const tick = () => {
        if (audioEl.paused) {
          rafFollowId = null;
          return;
        }
        const cur = audioEl.currentTime || 0;
        document.getElementById('player-cur-time').textContent = fmtTime(cur);
        scrubberEl.value = String(cur);
        drawWaveformTimeline();
        highlightActiveTurn(cur * 1000, false);
        rafFollowId = requestAnimationFrame(tick);
      };
      rafFollowId = requestAnimationFrame(tick);
    }

    function togglePlayPause() {
      if (!audioEl.src) return;
      segmentStopAt = null;
      segmentLoopStart = null;
      if (audioEl.paused) {
        audioEl.play().catch(() => {});
      } else {
        audioEl.pause();
      }
    }
    function seekRelative(delta) {
      if (!audioEl.src) return;
      segmentStopAt = null;
      segmentLoopStart = null;
      const dur = Number.isFinite(audioEl.duration) ? audioEl.duration : Number(scrubberEl.max || 0);
      audioEl.currentTime = Math.max(0, Math.min(dur || 0, (audioEl.currentTime || 0) + delta));
      drawWaveformTimeline();
      highlightActiveTurn((audioEl.currentTime || 0) * 1000, false);
    }
    function setPlaybackSpeed(val) {
      const spd = Number(val) || 1.0;
      audioEl.playbackRate = spd;
      const sel = document.getElementById('speed-select');
      if (sel) sel.value = String(spd);
    }
    function onScrubInput(val) {
      segmentStopAt = null;
      segmentLoopStart = null;
      if (audioEl.src) {
        audioEl.currentTime = Number(val) || 0;
        drawWaveformTimeline();
        highlightActiveTurn((audioEl.currentTime || 0) * 1000, true);
      }
    }
    function playFromSeconds(sec) {
      if (!audioEl.src) return;
      segmentStopAt = null;
      segmentLoopStart = null;
      audioEl.currentTime = Math.max(0, Number(sec) || 0);
      audioEl.play().catch(() => {});
      drawWaveformTimeline();
    }

    // Hover tooltip on the speaker-colored waveform timeline
    const wfWrap = document.getElementById('waveform-wrap');
    const wfTip = document.getElementById('waveform-hover-tip');
    if (wfWrap && wfTip) {
      wfWrap.addEventListener('mousemove', (ev) => {
        const r = wfWrap.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (ev.clientX - r.left) / Math.max(1, r.width)));
        const dur = (Number.isFinite(audioEl.duration) && audioEl.duration > 0) ? audioEl.duration : Math.max(1, waveformDuration);
        const sec = ratio * dur;
        const binIdx = Math.min(waveformBins.length - 1, Math.floor(ratio * waveformBins.length));
        const bin = waveformBins[binIdx];
        const nearFlag = waveformFlags.find((f) => Math.abs(f.sec - sec) <= Math.max(2, dur * 0.012));
        let tip = fmtTime(sec);
        if (nearFlag) tip += ' · ' + (nearFlag.high ? '⚠ ' : '★ ') + nearFlag.label;
        else if (bin && bin.speaker) tip += ' · ' + bin.speaker;
        wfTip.textContent = tip;
        wfTip.style.left = Math.max(44, Math.min(r.width - 44, ev.clientX - r.left)) + 'px';
        wfTip.style.display = 'block';
      });
      wfWrap.addEventListener('mouseleave', () => {
        wfTip.style.display = 'none';
      });
    }
    window.addEventListener('resize', () => drawWaveformTimeline());

    // Keyboard shortcuts for Studio playback & navigation (ignored while typing)
    document.addEventListener('keydown', (ev) => {
      const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : '';
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (ev.target && ev.target.isContentEditable)) return;
      if (document.getElementById('panel-vault')?.hidden) return;
      if (document.getElementById('connect-account-modal')?.classList.contains('open')) return;
      if (!currentStudio) return;
      if (ev.code === 'Space') {
        ev.preventDefault();
        togglePlayPause();
      } else if (ev.key === 'ArrowLeft') {
        ev.preventDefault();
        seekRelative(-5);
      } else if (ev.key === 'ArrowRight') {
        ev.preventDefault();
        seekRelative(5);
      } else if (ev.key === 'j' || ev.key === 'J') {
        ev.preventDefault();
        jumpTurnDelta(-1);
      } else if (ev.key === 'k' || ev.key === 'K') {
        ev.preventDefault();
        jumpTurnDelta(1);
      } else if (ev.key === '[') {
        const speeds = [0.75, 1, 1.25, 1.5, 2];
        const idx = speeds.indexOf(Number(audioEl.playbackRate) || 1);
        if (idx > 0) setPlaybackSpeed(speeds[idx - 1]);
      } else if (ev.key === ']') {
        const speeds = [0.75, 1, 1.25, 1.5, 2];
        const idx = speeds.indexOf(Number(audioEl.playbackRate) || 1);
        if (idx >= 0 && idx < speeds.length - 1) setPlaybackSpeed(speeds[idx + 1]);
      } else if (ev.key === '/') {
        const lf = document.getElementById('tx-local-filter');
        if (lf) { ev.preventDefault(); lf.focus(); }
      } else if (ev.key === 't' || ev.key === 'T') {
        ev.preventDefault();
        toggleTheaterMode();
      } else if (ev.key === 'f' || ev.key === 'F') {
        ev.preventDefault();
        toggleImmersiveMode();
      }
    });

    // =========================================================================
    // Resizable / Minimizable Side Panels, Theater Mode & Immersive Fullscreen
    // =========================================================================
    const LAYOUT_KEYS = {
      leftW: 'roshi_recorder_left_w',
      rightW: 'roshi_recorder_right_w',
      leftCol: 'roshi_recorder_left_collapsed',
      rightCol: 'roshi_recorder_right_collapsed'
    };
    let leftPaneCollapsed = (() => { try { return localStorage.getItem(LAYOUT_KEYS.leftCol) === '1'; } catch { return false; } })();
    let rightPaneCollapsed = (() => { try { return localStorage.getItem(LAYOUT_KEYS.rightCol) === '1'; } catch { return false; } })();
    let viewMode = 'normal'; // 'normal' | 'theater' | 'immersive'
    let preTheaterSnapshot = null;

    function syncWorkspaceLayoutUI() {
      const grid = document.getElementById('studio-grid');
      if (grid) {
        grid.setAttribute('data-left-collapsed', leftPaneCollapsed ? 'true' : 'false');
        grid.setAttribute('data-right-collapsed', rightPaneCollapsed ? 'true' : 'false');
      }
      if (viewMode === 'normal') {
        document.body.removeAttribute('data-view-mode');
      } else {
        document.body.setAttribute('data-view-mode', viewMode);
      }
      const btnL = document.getElementById('btn-layout-left');
      const btnR = document.getElementById('btn-layout-right');
      const btnT = document.getElementById('btn-layout-theater');
      const btnF = document.getElementById('btn-layout-fullscreen');
      if (btnL) btnL.classList.toggle('active', !leftPaneCollapsed && viewMode === 'normal');
      if (btnR) btnR.classList.toggle('active', !rightPaneCollapsed && viewMode === 'normal');
      if (btnT) btnT.classList.toggle('active', viewMode === 'theater');
      if (btnF) btnF.classList.toggle('active', viewMode === 'immersive');
      requestAnimationFrame(() => {
        drawWaveformTimeline();
        renderWaveformFlagPills();
      });
    }

    function toggleLeftPane() {
      if (viewMode !== 'normal') {
        exitSpecialViewMode();
        leftPaneCollapsed = false;
      } else {
        leftPaneCollapsed = !leftPaneCollapsed;
      }
      try { localStorage.setItem(LAYOUT_KEYS.leftCol, leftPaneCollapsed ? '1' : '0'); } catch {}
      syncWorkspaceLayoutUI();
    }

    function toggleRightPane() {
      if (viewMode !== 'normal') {
        exitSpecialViewMode();
        rightPaneCollapsed = false;
      } else {
        rightPaneCollapsed = !rightPaneCollapsed;
      }
      try { localStorage.setItem(LAYOUT_KEYS.rightCol, rightPaneCollapsed ? '1' : '0'); } catch {}
      syncWorkspaceLayoutUI();
    }

    function exitSpecialViewMode() {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
      viewMode = 'normal';
      if (preTheaterSnapshot) {
        leftPaneCollapsed = preTheaterSnapshot.left;
        rightPaneCollapsed = preTheaterSnapshot.right;
        preTheaterSnapshot = null;
      }
      syncWorkspaceLayoutUI();
    }

    function toggleTheaterMode() {
      if (viewMode === 'theater') {
        exitSpecialViewMode();
        return;
      }
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
      if (!preTheaterSnapshot) {
        preTheaterSnapshot = { left: leftPaneCollapsed, right: rightPaneCollapsed };
      }
      viewMode = 'theater';
      syncWorkspaceLayoutUI();
    }

    function toggleImmersiveMode() {
      if (viewMode === 'immersive' || document.fullscreenElement) {
        exitSpecialViewMode();
        return;
      }
      if (!preTheaterSnapshot) {
        preTheaterSnapshot = { left: leftPaneCollapsed, right: rightPaneCollapsed };
      }
      viewMode = 'immersive';
      syncWorkspaceLayoutUI();
      if (document.documentElement && document.documentElement.requestFullscreen) {
        document.documentElement.requestFullscreen().catch(() => {
          // Graceful fallback: stay in immersive full-viewport mode even if browser blocks Fullscreen API
        });
      }
    }

    document.addEventListener('fullscreenchange', () => {
      if (!document.fullscreenElement && viewMode === 'immersive') {
        exitSpecialViewMode();
      }
    });

    function initPaneResizers() {
      const grid = document.getElementById('studio-grid');
      const leftHandle = document.getElementById('resizer-left');
      const rightHandle = document.getElementById('resizer-right');
      if (!grid) return;

      try {
        const lw = Number(localStorage.getItem(LAYOUT_KEYS.leftW));
        const rw = Number(localStorage.getItem(LAYOUT_KEYS.rightW));
        if (lw >= 220 && lw <= 460) grid.style.setProperty('--left-pane-w', lw + 'px');
        if (rw >= 210 && rw <= 440) grid.style.setProperty('--right-pane-w', rw + 'px');
      } catch {}

      function bindResizer(handle, side) {
        if (!handle) return;
        const cssVar = side === 'left' ? '--left-pane-w' : '--right-pane-w';
        const storeKey = side === 'left' ? LAYOUT_KEYS.leftW : LAYOUT_KEYS.rightW;
        const minW = side === 'left' ? 220 : 210;
        const maxW = side === 'left' ? 460 : 440;
        const defW = side === 'left' ? 292 : 274;

        handle.addEventListener('dblclick', () => {
          grid.style.setProperty(cssVar, defW + 'px');
          try { localStorage.setItem(storeKey, String(defW)); } catch {}
          drawWaveformTimeline();
          renderWaveformFlagPills();
        });

        handle.addEventListener('keydown', (ev) => {
          if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
          ev.preventDefault();
          const cur = parseFloat(getComputedStyle(grid).getPropertyValue(cssVar)) || defW;
          const step = ev.shiftKey ? 32 : 16;
          const delta = (ev.key === 'ArrowRight' ? 1 : -1) * (side === 'left' ? 1 : -1) * step;
          const next = Math.max(minW, Math.min(maxW, Math.round(cur + delta)));
          grid.style.setProperty(cssVar, next + 'px');
          try { localStorage.setItem(storeKey, String(next)); } catch {}
          drawWaveformTimeline();
          renderWaveformFlagPills();
        });

        handle.addEventListener('pointerdown', (ev) => {
          ev.preventDefault();
          const startX = ev.clientX;
          const startW = parseFloat(getComputedStyle(grid).getPropertyValue(cssVar)) || defW;
          handle.classList.add('dragging');
          document.body.classList.add('is-resizing');
          try { handle.setPointerCapture(ev.pointerId); } catch {}

          const onMove = (me) => {
            const dx = me.clientX - startX;
            const rawW = side === 'left' ? (startW + dx) : (startW - dx);
            const nextW = Math.max(minW, Math.min(maxW, Math.round(rawW)));
            grid.style.setProperty(cssVar, nextW + 'px');
            drawWaveformTimeline();
          };
          const onUp = () => {
            handle.classList.remove('dragging');
            document.body.classList.remove('is-resizing');
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            const finalW = parseFloat(getComputedStyle(grid).getPropertyValue(cssVar)) || defW;
            try { localStorage.setItem(storeKey, String(Math.round(finalW))); } catch {}
            drawWaveformTimeline();
            renderWaveformFlagPills();
          };
          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
        });
      }

      bindResizer(leftHandle, 'left');
      bindResizer(rightHandle, 'right');
      syncWorkspaceLayoutUI();
    }
    initPaneResizers();

    audioEl.addEventListener('play', () => {
      document.getElementById('play-pause-btn').textContent = '⏸ Pause';
      updateNowSpeakingPill(lastActiveTurnIdx);
      startFollowLoop();
    });
    audioEl.addEventListener('pause', () => {
      document.getElementById('play-pause-btn').textContent = '▶ Play';
      updateNowSpeakingPill(lastActiveTurnIdx);
      if (rafFollowId) { cancelAnimationFrame(rafFollowId); rafFollowId = null; }
      drawWaveformTimeline();
    });
    audioEl.addEventListener('loadedmetadata', () => {
      if (Number.isFinite(audioEl.duration) && audioEl.duration > 0) {
        scrubberEl.max = String(audioEl.duration);
        waveformDuration = audioEl.duration;
        document.getElementById('player-dur-time').textContent = fmtTime(audioEl.duration);
        drawWaveformTimeline();
      }
    });
    audioEl.addEventListener('timeupdate', () => {
      const cur = audioEl.currentTime || 0;
      document.getElementById('player-cur-time').textContent = fmtTime(cur);
      scrubberEl.value = String(cur);

      // Honor Highlight-to-Listen end boundary
      if (segmentStopAt !== null && cur >= segmentStopAt) {
        if (segmentLoopStart !== null) {
          audioEl.currentTime = segmentLoopStart;
        } else {
          audioEl.pause();
          segmentStopAt = null;
        }
      }
      drawWaveformTimeline();
      highlightActiveTurn(cur * 1000, false);
    });

    function highlightActiveTurn(curMs, skipScroll) {
      if (!currentStudio || !Array.isArray(currentStudio.turns)) return;
      const turns = currentStudio.turns;
      let activeIdx = -1;
      for (let i = 0; i < turns.length; i++) {
        const s = Number(turns[i].start_ms || 0);
        const e = Number(turns[i].end_ms || s);
        if (curMs >= s && curMs <= Math.max(e, s + 250)) {
          activeIdx = i;
          break;
        }
      }
      const turnChanged = activeIdx !== lastActiveTurnIdx;
      lastActiveTurnIdx = activeIdx;
      updateNowSpeakingPill(activeIdx);

      const body = document.getElementById('transcript-body');
      if (!body) return;
      const prev = body.querySelectorAll('.playing');
      prev.forEach((el) => {
        if (Number(el.dataset.turnIdx) !== activeIdx) {
          el.classList.remove('playing');
          el.style.removeProperty('--turn-progress');
        }
      });
      if (activeIdx >= 0) {
        const t = turns[activeIdx];
        const s = Number(t.start_ms || 0);
        const e = Math.max(s + 250, Number(t.end_ms || s + 250));
        const pct = Math.max(0, Math.min(100, ((curMs - s) / (e - s)) * 100));
        const els = body.querySelectorAll('.turn-card[data-turn-idx="' + activeIdx + '"], .court-line[data-turn-idx="' + activeIdx + '"]');
        els.forEach((el) => {
          el.classList.add('playing');
          el.style.setProperty('--turn-progress', pct.toFixed(1) + '%');
        });
        if (!skipScroll && turnChanged && document.getElementById('follow-turn-cb')?.checked && els.length && !audioEl.paused) {
          scrollToActiveTurn(false);
        }
      }
    }

    // Highlight-to-Listen: compute exact start/end seconds from DOM selection
    function findSelectableAncestor(node) {
      let cur = node && node.nodeType === 3 ? node.parentElement : node;
      while (cur && cur !== document.body) {
        if (cur.classList && cur.classList.contains('selectable-turn')) return cur;
        cur = cur.parentElement;
      }
      return null;
    }

    function charOffsetWithinElement(rootEl, targetNode, targetOffset) {
      try {
        const r = document.createRange();
        r.setStart(rootEl, 0);
        r.setEnd(targetNode, targetOffset);
        return r.toString().length;
      } catch {
        return 0;
      }
    }

    function mapCharOffsetToMs(turn, charOffset, totalLen) {
      const startMs = Number(turn.start_ms || 0);
      const endMs = Math.max(startMs + 200, Number(turn.end_ms || startMs + 500));
      const words = Array.isArray(turn.words) ? turn.words : [];
      if (words.length) {
        const txt = String(turn.text || '');
        let cursor = 0;
        for (let i = 0; i < words.length; i++) {
          const wText = String(words[i].text || '').trim();
          const pos = wText ? txt.indexOf(wText, cursor) : cursor;
          const wStart = pos >= 0 ? pos : cursor;
          const wEnd = wStart + wText.length;
          cursor = Math.max(cursor, wEnd);
          if (charOffset <= wEnd || i === words.length - 1) {
            return Number(words[i].start_ms ?? startMs);
          }
        }
      }
      const ratio = totalLen > 0 ? Math.max(0, Math.min(1, charOffset / totalLen)) : 0;
      return startMs + ratio * (endMs - startMs);
    }

    function evaluateTranscriptSelection() {
      if (!currentStudio || !Array.isArray(currentStudio.turns)) return;
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
      const selectedText = sel.toString().trim();
      if (!selectedText) return;

      const body = document.getElementById('transcript-body');
      const range = sel.getRangeAt(0);
      if (!body.contains(range.commonAncestorContainer)) return;

      let startEl = findSelectableAncestor(range.startContainer);
      let endEl = findSelectableAncestor(range.endContainer);

      // Handle dragging across turn containers or court lines
      if (!startEl || !endEl) {
        const all = Array.from(body.querySelectorAll('.selectable-turn')).filter((el) => sel.containsNode(el, true));
        if (!all.length) return;
        startEl = startEl || all[0];
        endEl = endEl || all[all.length - 1];
      }

      const startTurnIdx = Number(startEl.dataset.turnIdx);
      const endTurnIdx = Number(endEl.dataset.turnIdx);
      const tStart = currentStudio.turns[startTurnIdx];
      const tEnd = currentStudio.turns[endTurnIdx];
      if (!tStart || !tEnd) return;

      let startMs;
      let endMs;

      if (startEl.dataset.courtLine === '1' || endEl.dataset.courtLine === '1') {
        // Map selected substring inside the turn text for precise court-line highlight timing
        const fullStart = String(tStart.text || '');
        const fullEnd = String(tEnd.text || '');
        const snippetStart = selectedText.slice(0, 40).trim().toLowerCase();
        const snippetEnd = selectedText.slice(-40).trim().toLowerCase();
        const idxS = fullStart.toLowerCase().indexOf(snippetStart);
        const idxE = fullEnd.toLowerCase().lastIndexOf(snippetEnd);
        startMs = idxS >= 0
          ? mapCharOffsetToMs(tStart, idxS, fullStart.length)
          : Number(tStart.start_ms || 0);
        endMs = idxE >= 0
          ? mapCharOffsetToMs(tEnd, idxE + snippetEnd.length, fullEnd.length)
          : Number(tEnd.end_ms || tEnd.start_ms || 0);
      } else {
        const sLen = (startEl.textContent || '').length;
        const eLen = (endEl.textContent || '').length;
        const sOff = startEl.contains(range.startContainer)
          ? charOffsetWithinElement(startEl, range.startContainer, range.startOffset)
          : 0;
        const eOff = endEl.contains(range.endContainer)
          ? charOffsetWithinElement(endEl, range.endContainer, range.endOffset)
          : eLen;
        startMs = mapCharOffsetToMs(tStart, sOff, sLen);
        endMs = mapCharOffsetToMs(tEnd, eOff, eLen);
      }

      if (endMs <= startMs + 150) {
        endMs = Math.max(startMs + 600, Number(tEnd.end_ms || startMs + 1000));
      }

      selectionWindow = {
        startSec: Math.max(0, startMs / 1000),
        endSec: Math.max((startMs / 1000) + 0.3, endMs / 1000),
        text: selectedText,
      };
      const dur = (selectionWindow.endSec - selectionWindow.startSec).toFixed(1);
      document.getElementById('highlight-range-label').textContent =
        fmtTimePrecise(selectionWindow.startSec) + ' → ' + fmtTimePrecise(selectionWindow.endSec) + ' (' + dur + 's)';
      document.getElementById('highlight-text-preview').textContent = '“' + selectedText.replace(/\s+/g, ' ') + '”';
      document.getElementById('highlight-bar').classList.add('active');
      const pop = document.getElementById('highlight-popover');
      if (pop) {
        const rRect = range.getBoundingClientRect();
        if (rRect && (rRect.width || rRect.height)) {
          const topY = Math.max(12, rRect.top - 42);
          const leftX = Math.max(16, Math.min(window.innerWidth - 290, rRect.left + rRect.width / 2 - 130));
          pop.style.top = topY + 'px';
          pop.style.left = leftX + 'px';
          pop.classList.add('visible');
        }
      }
      drawWaveformTimeline();
    }

    document.getElementById('transcript-body').addEventListener('mouseup', () => {
      setTimeout(evaluateTranscriptSelection, 10);
    });
    document.getElementById('transcript-body').addEventListener('keyup', () => {
      setTimeout(evaluateTranscriptSelection, 10);
    });

    function clearHighlightSelection() {
      selectionWindow = null;
      segmentStopAt = null;
      segmentLoopStart = null;
      const bar = document.getElementById('highlight-bar');
      if (bar) bar.classList.remove('active');
      const pop = document.getElementById('highlight-popover');
      if (pop) pop.classList.remove('visible');
      drawWaveformTimeline();
    }

    function playHighlightedSelection(loop) {
      if (!selectionWindow || !audioEl.src) return;
      segmentStopAt = selectionWindow.endSec;
      segmentLoopStart = loop ? selectionWindow.startSec : null;
      audioEl.currentTime = selectionWindow.startSec;
      audioEl.play().catch(() => {});
    }

    async function saveHighlightedClip() {
      if (!selectionWindow || !selectedRecordingId) return;
      setLoading(true, 'Extracting MP3 clip from highlighted segment…');
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/clip', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            start_seconds: selectionWindow.startSec,
            end_seconds: selectionWindow.endSec,
            output_format: 'mp3',
          }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showToast(data.error || 'Could not extract clip.', true);
          return;
        }
        const banner = document.getElementById('clip-download-banner');
        banner.style.display = 'block';
        banner.className = 'toast';
        banner.innerHTML = 'Saved clip <strong>' + escapeHtml(data.clip_filename) + '</strong> · <a href="' +
          escapeHtml(withQueryToken(data.download_url)) + '" download>Download MP3</a>';
      } catch (err) {
        showToast('Clip error: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    // =========================================================================
    // Multi-Version Transcript Editing & Sync
    // =========================================================================
    async function postTranscriptEdit(payload) {
      if (!selectedRecordingId) return;
      setLoading(true, 'Saving transcript & syncing all versions (JSON/TXT/MD/SRT/VTT/Court PDF/DOCX)…');
      try {
        const resp = await fetch('/api/v1/vault/recordings/' + encodeURIComponent(selectedRecordingId) + '/edit', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify(payload),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showTxToast(data.error || 'Transcript update failed.', true);
          return false;
        }
        editingTurnIndex = null;
        if (data.studio) renderStudio(data.studio);
        const syncedCount = (data.updated_files || []).length;
        const jobInfo = data.linked_job && data.linked_job.rerendered
          ? ' + linked Court PDF/DOCX re-rendered'
          : (data.linked_job && data.linked_job.updated ? ' + linked transcription job synced' : '');
        showTxToast(
          'Synced ' + (data.changes_applied || 0) + ' change(s) across ' + syncedCount + ' vault file(s), SQLite FTS5' + jobInfo + '.',
          false
        );
        loadVaultList();
        return true;
      } catch (err) {
        showTxToast('Sync failed: ' + err, true);
        return false;
      } finally {
        setLoading(false);
      }
    }

    async function saveSingleTurnEdit(turnIdx) {
      const spInp = document.getElementById('edit-turn-speaker-' + turnIdx);
      const ta = document.getElementById('edit-turn-text-' + turnIdx);
      if (!ta) return;
      const oldSp = currentStudio && currentStudio.turns && currentStudio.turns[turnIdx]
        ? String(currentStudio.turns[turnIdx].speaker || '').trim()
        : '';
      const newSp = spInp ? spInp.value.trim() : oldSp;
      const ok = await postTranscriptEdit({
        turn_edits: [{ turn_index: turnIdx, speaker: spInp ? newSp : undefined, text: ta.value }],
        re_render_linked: true,
      });
      if (ok && newSp && newSp !== oldSp) {
        showSpeakerReanalyzeBar();
      }
    }

    async function submitFindReplace() {
      const findText = document.getElementById('fr-find').value;
      const replaceText = document.getElementById('fr-replace').value;
      const caseSensitive = document.getElementById('fr-case').checked;
      if (!findText) {
        showTxToast('Enter text to find first.', true);
        return;
      }
      const ok = await postTranscriptEdit({
        find_text: findText,
        replace_text: replaceText,
        case_sensitive: caseSensitive,
        re_render_linked: true,
      });
      if (ok) toggleDrawer('find-replace-drawer');
    }

    async function submitRenameSpeaker() {
      const fromSp = document.getElementById('rs-from').value;
      const toSp = document.getElementById('rs-to').value.trim();
      if (!fromSp || !toSp) {
        showTxToast('Select a speaker and enter a new name.', true);
        return;
      }
      const ok = await postTranscriptEdit({
        rename_speaker_from: fromSp,
        rename_speaker_to: toSp,
        re_render_linked: true,
      });
      if (ok) {
        document.getElementById('rs-to').value = '';
        toggleDrawer('rename-speaker-drawer');
        showSpeakerReanalyzeBar();
      }
    }

    // =========================================================================
    // Accounts, Live Browser Card Picker & Live Auto-Sync Watcher
    // =========================================================================
    function browserIconSvg(bid) {
      const id = String(bid || '').toLowerCase();
      if (id === 'msedge') {
        return '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#0ea5e9"/><path d="M5 14c1.5-5 7-7 12-5-2 1-4 3-3 6 1 2 4 2 6 1-2 4-7 6-11 4-3-1.5-4.5-4-4-6z" fill="#34d399"/></svg>';
      }
      if (id === 'brave') {
        return '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l7 4-1.5 11L12 22l-5.5-5L5 6l7-4z" fill="#f97316"/><path d="M12 6l4 2.5-1 7L12 18l-3-2.5-1-7L12 6z" fill="#fff3e0"/></svg>';
      }
      return '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#22c55e"/><path d="M12 2a10 10 0 0 1 8.66 5H12a5 5 0 0 0-4.33 2.5L4.5 4.2A9.96 9.96 0 0 1 12 2z" fill="#ef4444"/><path d="M20.66 7A10 10 0 0 1 12 22l3.8-6.6A5 5 0 0 0 12 7h8.66z" fill="#facc15"/><circle cx="12" cy="12" r="4" fill="#38bdf8" stroke="#08101c" stroke-width="1.5"/></svg>';
    }

    function getSelectedBrowserObj() {
      const found = modalBrowsers.find((b) => b.id === selectedBrowserId);
      if (found) return found;
      return modalBrowsers[0] || {
        id: 'chrome',
        name: 'Google Chrome',
        live_attach_ready: false,
        remote_debugging_url: 'chrome://inspect/#remote-debugging',
      };
    }

    function stopBrowserPolling() {
      if (browserPollTimer) {
        clearInterval(browserPollTimer);
        browserPollTimer = null;
      }
    }

    function syncModalBrowserUI(saveMsg) {
      const chosen = getSelectedBrowserObj();
      selectedBrowserId = chosen.id;
      const inspectUrl = chosen.remote_debugging_url || (chosen.id === 'msedge' ? 'edge://inspect/#remote-debugging' : 'chrome://inspect/#remote-debugging');
      const liveReady = !!chosen.live_attach_ready;

      document.querySelectorAll('#connect-browser-grid .browser-tile').forEach((tile) => {
        const isSel = tile.dataset.browserId === chosen.id;
        tile.classList.toggle('selected', isSel);
        const radio = tile.querySelector('input[type="radio"]');
        if (radio) radio.checked = isSel;
      });

      const note = document.getElementById('connect-browser-note');
      if (note) {
        const suffix = saveMsg ? (' · ' + saveMsg.replace(/[.!]+$/, '')) : '';
        note.textContent = liveReady
          ? ('Live ' + chosen.name + ' profile ready — opens recorder.google.com directly inside your signed-in window with zero password typing (click Allow if prompted)' + suffix + '.')
          : ('Remote debugging is not enabled in ' + chosen.name + ' yet. Use the 1-click button below to connect your already-signed-in profile, or launch a dedicated isolated profile' + suffix + '.');
      }

      const guideCard = document.getElementById('live-guide-card');
      const urlCode = document.getElementById('live-guide-url-code');
      const openBtn = document.getElementById('btn-open-remote-debugging');
      if (urlCode) urlCode.textContent = inspectUrl;
      if (openBtn) openBtn.textContent = 'Open ' + inspectUrl + ' in ' + chosen.name;
      if (guideCard) guideCard.classList.toggle('visible', !liveReady);

      const submitBtn = document.getElementById('connect-submit-btn');
      const isoBtn = document.getElementById('connect-isolated-btn');
      if (submitBtn && !submitBtn.disabled) {
        if (liveReady) {
          submitBtn.textContent = 'Sign In in Live ' + chosen.name;
          submitBtn.className = 'primary';
          submitBtn.style.display = '';
        } else {
          submitBtn.textContent = 'Sign In in Live ' + chosen.name;
          submitBtn.className = 'cyan';
          submitBtn.style.display = 'none';
        }
      }
      if (isoBtn) {
        isoBtn.textContent = liveReady
          ? 'Use Dedicated Isolated Profile'
          : ('Launch Dedicated Profile in ' + chosen.name);
        isoBtn.className = liveReady ? 'ghost sm' : 'sm';
      }

      const modalOpen = document.getElementById('connect-account-modal')?.classList.contains('open');
      if (modalOpen && !liveReady) {
        if (!browserPollTimer) {
          browserPollTimer = setInterval(() => loadBrowserOptions(true), 2000);
        }
      } else {
        stopBrowserPolling();
      }
    }

    function onBrowserCardSelect(browserId) {
      // Synchronous 0ms UI update first — never wait on network round-trip
      selectedBrowserId = browserId;
      syncModalBrowserUI('Saving preference…');
      fetch('/api/v1/auth/browser', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ browser: browserId }),
      })
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          if (data && Array.isArray(data.browsers)) {
            modalBrowsers = data.browsers.filter((b) => b.supports_web_session);
            renderBrowserCards();
            syncModalBrowserUI('Saved');
          } else {
            syncModalBrowserUI('');
          }
        })
        .catch(() => syncModalBrowserUI(''));
    }

    function renderBrowserCards() {
      const grid = document.getElementById('connect-browser-grid');
      if (!grid || !modalBrowsers.length) return;
      grid.innerHTML = modalBrowsers.map((b) => {
        const sel = b.id === selectedBrowserId;
        const liveTag = b.live_attach_ready ? '<span class="tile-live">Live Profile Ready</span>' : '';
        return (
          '<label class="browser-tile' + (sel ? ' selected' : '') + '" data-browser-id="' + escapeHtml(b.id) + '">' +
            '<input class="visually-hidden" type="radio" name="connect_browser" value="' + escapeHtml(b.id) + '"' + (sel ? ' checked' : '') + ' onchange="onBrowserCardSelect(\'' + escapeHtml(b.id) + '\')">' +
            '<div class="browser-tile-top">' + browserIconSvg(b.id) + '<span class="browser-tile-name">' + escapeHtml(b.name) + '</span></div>' +
            '<div class="browser-tile-badges"><span class="tile-check">&#10003; Active</span>' + liveTag + '</div>' +
          '</label>'
        );
      }).join('');
    }

    async function loadBrowserOptions(silent) {
      try {
        const resp = await fetch('/api/v1/auth/browsers', { headers: authHeaders() });
        if (!resp.ok) return;
        const data = await resp.json();
        const browsers = (data.browsers || []).filter((b) => b.supports_web_session);
        if (!browsers.length) return;
        const prevReady = !!(modalBrowsers.find((b) => b.id === selectedBrowserId)?.live_attach_ready);
        modalBrowsers = browsers;
        if (!silent || !browsers.some((b) => b.id === selectedBrowserId)) {
          selectedBrowserId = data.preferred_browser || (data.effective_browser && data.effective_browser.id) || browsers[0].id;
        }
        renderBrowserCards();
        const nowReady = !!(modalBrowsers.find((b) => b.id === selectedBrowserId)?.live_attach_ready);
        syncModalBrowserUI(!prevReady && nowReady ? 'Live profile detected!' : '');
      } catch {}
    }

    async function openRemoteDebuggingGuide() {
      const chosen = getSelectedBrowserObj();
      setModalStatus('Opening ' + (chosen.remote_debugging_url || 'remote debugging settings') + ' in ' + chosen.name + '…', false);
      try {
        const resp = await fetch('/api/v1/auth/open-remote-debugging', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ browser: chosen.id }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          setModalStatus(data.error || 'Could not open browser settings.', true);
          return;
        }
        if (data.live_attach_ready) {
          setModalStatus('Live ' + chosen.name + ' profile is already ready! Click Sign In below.', false);
          loadBrowserOptions(true);
        } else {
          setModalStatus('Opened ' + data.inspect_url + ' in ' + data.browser_name + '. Check "Allow remote debugging for this browser instance" — checking every 2s…', false);
          if (!browserPollTimer) {
            browserPollTimer = setInterval(() => loadBrowserOptions(true), 2000);
          }
        }
      } catch (err) {
        setModalStatus('Could not launch browser settings: ' + err, true);
      }
    }

    function copyRemoteDebuggingUrl() {
      const chosen = getSelectedBrowserObj();
      const url = chosen.remote_debugging_url || (chosen.id === 'msedge' ? 'edge://inspect/#remote-debugging' : 'chrome://inspect/#remote-debugging');
      copyText(url);
      setModalStatus('Copied ' + url + ' — paste it into your ' + chosen.name + ' address bar.', false);
    }

    function openConnectModal(prefillAlias) {
      document.getElementById('acct-alias-input').value = prefillAlias || '';
      document.getElementById('acct-label-input').value = '';
      document.getElementById('acct-authuser-input').value = '0';
      document.getElementById('acct-default-checkbox').checked = false;
      setModalStatus('', false);
      document.getElementById('connect-account-modal').classList.add('open');
      loadBrowserOptions(false);
      document.getElementById('acct-alias-input').focus();
    }
    function closeConnectModal() {
      stopBrowserPolling();
      document.getElementById('connect-account-modal').classList.remove('open');
      const modalLoader = document.getElementById('connect-modal-loader');
      if (modalLoader) modalLoader.classList.remove('active');
    }
    function setModalStatus(msg, isErr) {
      const el = document.getElementById('connect-modal-status');
      if (!el) return;
      el.textContent = msg || '';
      el.className = 'toast' + (isErr ? ' err' : '');
    }
    function setAccountJobLoading(active, msg) {
      const cardLoader = document.getElementById('accounts-job-loader');
      const cardText = document.getElementById('accounts-job-text');
      const modalLoader = document.getElementById('connect-modal-loader');
      const modalText = document.getElementById('connect-modal-loader-text');
      if (msg) {
        if (cardText) cardText.textContent = msg;
        if (modalText) modalText.textContent = msg;
      }
      if (cardLoader) cardLoader.classList.toggle('active', !!active);
      const modalOpen = document.getElementById('connect-account-modal')?.classList.contains('open');
      if (modalLoader) modalLoader.classList.toggle('active', !!active && !!modalOpen);
      const submitBtn = document.getElementById('connect-submit-btn');
      if (submitBtn) submitBtn.disabled = !!active;
    }

    function renderAccounts(data) {
      lastAccountsData = data;
      const list = document.getElementById('accounts-list');
      if (!list) return;
      const accounts = Array.isArray(data.accounts) ? data.accounts : [];
      list.innerHTML = '';

      document.getElementById('badge-acct-count').textContent = String(accounts.length);
      if (document.getElementById('sum-accounts')) {
        document.getElementById('sum-accounts').textContent =
          String(accounts.length) + (data.default_account ? ' (' + data.default_account + ')' : '');
      }

      const watcherMap = {};
      if (lastWatcherData && Array.isArray(lastWatcherData.connected_accounts)) {
        lastWatcherData.connected_accounts.forEach((c) => { watcherMap[c.alias] = c; });
      }
      const activeSyncJob = lastWatcherData && lastWatcherData.sync_job && lastWatcherData.sync_job.status === 'running'
        ? lastWatcherData.sync_job
        : null;
      const activeSyncProg = activeSyncJob ? (activeSyncJob.progress || {}) : null;

      if (!accounts.length) {
        const empty = document.createElement('div');
        empty.className = 'accounts-empty';
        empty.innerHTML = '<p class="muted" style="margin:0 0 10px;">No Google Recorder accounts connected yet. Click "+ Add Account" to sign in once and enable live auto-sync.</p>';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'primary sm';
        btn.textContent = '+ Add Account';
        btn.onclick = () => openConnectModal();
        empty.appendChild(btn);
        list.appendChild(empty);
        return;
      }

      accounts.forEach((acct) => {
        const wInfo = watcherMap[acct.alias] || {};
        const row = document.createElement('div');
        row.className = 'account-row' + (acct.is_default ? ' is-default' : '');

        const main = document.createElement('div');
        main.className = 'acct-main';

        const titleRow = document.createElement('div');
        titleRow.className = 'acct-title';
        const avUrl = acct.avatar_url || ('/api/v1/accounts/avatar/' + encodeURIComponent(acct.alias || ''));
        const avImg = document.createElement('img');
        avImg.className = 'acct-avatar-md';
        avImg.src = withQueryToken(avUrl);
        avImg.alt = acct.alias || '';
        avImg.loading = 'lazy';
        avImg.onerror = () => { avImg.style.display = 'none'; };
        titleRow.appendChild(avImg);
        const aliasSpan = document.createElement('span');
        aliasSpan.className = 'acct-alias';
        aliasSpan.textContent = acct.alias || 'default';
        titleRow.appendChild(aliasSpan);

        if (acct.is_default) {
          const defBadge = document.createElement('span');
          defBadge.className = 'badge-default';
          defBadge.textContent = 'DEFAULT';
          titleRow.appendChild(defBadge);
        }
        const isThisSyncing = !!(activeSyncProg && (
          String(activeSyncProg.account || '').toLowerCase() === String(acct.alias || '').toLowerCase()
          || (activeSyncJob && activeSyncJob.account === acct.alias)
        ));
        if (isThisSyncing) {
          const sb = document.createElement('span');
          sb.className = 'badge-sync';
          sb.textContent = 'SYNCING NOW';
          titleRow.appendChild(sb);
        } else if (wInfo.auto_sync_live) {
          const syncBadge = document.createElement('span');
          syncBadge.className = 'badge-sync';
          syncBadge.textContent = 'LIVE AUTO-SYNC';
          titleRow.appendChild(syncBadge);
        }
        const sh = wInfo.session_health || {};
        if (sh.status === 'healthy') {
          const hbB = document.createElement('span');
          hbB.className = 'badge-profile';
          hbB.textContent = 'Session Healthy';
          titleRow.appendChild(hbB);
        } else if (sh.reauth_required) {
          const hbB = document.createElement('span');
          hbB.className = 'mini-tag deleted';
          hbB.textContent = 'Re-Sign-In Needed';
          titleRow.appendChild(hbB);
        } else if (acct.has_browser_profile) {
          const profBadge = document.createElement('span');
          profBadge.className = 'badge-profile';
          profBadge.textContent = 'Isolated Profile';
          titleRow.appendChild(profBadge);
        }
        main.appendChild(titleRow);

        const emailDiv = document.createElement('div');
        emailDiv.className = 'acct-email';
        emailDiv.textContent = acct.email || '(email pending verification)';
        main.appendChild(emailDiv);

        const vaultCnt = Number(wInfo.vault_recording_count || 0);
        const cloudCnt = Number(wInfo.tracked_remote_count || 0);
        const metaDiv = document.createElement('div');
        metaDiv.className = 'acct-meta';
        metaDiv.innerHTML =
          '<span>Vault files: <strong>' + vaultCnt + '</strong>' + (cloudCnt > 0 ? (' / ' + cloudCnt + ' cloud') : '') + '</span>' +
          '<span>Last verified: ' + escapeHtml(formatTimestamp(acct.last_verified_at)) + '</span>' +
          '<span>Last sync: ' + escapeHtml(acct.last_sync_at ? formatTimestamp(acct.last_sync_at) : 'Not synced yet') + '</span>';
        main.appendChild(metaDiv);

        // Per-Account Live Sync or Cloud-vs-Vault Progress Bar
        const pWrap = document.createElement('div');
        pWrap.className = 'acct-progress-wrap';
        if (isThisSyncing && activeSyncProg) {
          const cur = Number(activeSyncProg.current || 0);
          const tot = Number(activeSyncProg.total || 0);
          const pct = Number(activeSyncProg.pct || 0);
          pWrap.innerHTML =
            '<div class="acct-progress-head"><span style="color:var(--cyan);">' +
              escapeHtml(activeSyncProg.current_title ? ('Syncing: ' + activeSyncProg.current_title) : 'Syncing cloud recordings…') +
            '</span><span class="mono">' + (tot > 0 ? (cur + '/' + tot + ' (' + pct + '%)') : '…') + '</span></div>' +
            '<div class="acct-progress-track"><div class="acct-progress-fill syncing" style="width:' + Math.max(6, pct) + '%;"></div></div>';
          main.appendChild(pWrap);
        } else if (cloudCnt > 0 || vaultCnt > 0) {
          const denom = Math.max(cloudCnt, vaultCnt, 1);
          const pct = Math.min(100, Math.round((vaultCnt / denom) * 100));
          pWrap.innerHTML =
            '<div class="acct-progress-head"><span>' +
              (vaultCnt >= cloudCnt && cloudCnt > 0 ? 'All cloud recordings archived in SHA-256 vault' : 'Vault sync coverage') +
            '</span><span class="mono">' + pct + '%</span></div>' +
            '<div class="acct-progress-track"><div class="acct-progress-fill" style="width:' + pct + '%;"></div></div>';
          main.appendChild(pWrap);
        }

        if (Array.isArray(acct.labels) && acct.labels.length) {
          const labelsDiv = document.createElement('div');
          labelsDiv.className = 'acct-labels';
          acct.labels.forEach((lbl) => {
            const pill = document.createElement('span');
            pill.className = 'label-pill';
            const txt = document.createElement('span');
            txt.textContent = lbl;
            const rmBtn = document.createElement('button');
            rmBtn.type = 'button';
            rmBtn.title = 'Remove label ' + lbl;
            rmBtn.textContent = '×';
            rmBtn.onclick = () => accountAction('remove_label', acct.alias, lbl);
            pill.appendChild(txt);
            pill.appendChild(rmBtn);
            labelsDiv.appendChild(pill);
          });
          main.appendChild(labelsDiv);
        }

        const actions = document.createElement('div');
        actions.className = 'acct-actions';

        const syncBtn = document.createElement('button');
        syncBtn.type = 'button';
        syncBtn.className = 'green sm';
        syncBtn.disabled = !!activeSyncJob;
        syncBtn.textContent = isThisSyncing ? 'Syncing…' : 'Sync Now';
        syncBtn.onclick = () => triggerSyncNow(acct.alias);
        actions.appendChild(syncBtn);

        if (!acct.is_default) {
          const defBtn = document.createElement('button');
          defBtn.type = 'button';
          defBtn.className = 'sm';
          defBtn.textContent = 'Make Default';
          defBtn.onclick = () => accountAction('set_default', acct.alias);
          actions.appendChild(defBtn);
        }

        if (labelInputAlias === acct.alias) {
          const form = document.createElement('form');
          form.className = 'inline-label-form';
          const inp = document.createElement('input');
          inp.type = 'text';
          inp.placeholder = 'personal / work';
          inp.autocomplete = 'off';
          const saveBtn = document.createElement('button');
          saveBtn.type = 'submit';
          saveBtn.className = 'primary sm';
          saveBtn.textContent = 'Add';
          const cancelBtn = document.createElement('button');
          cancelBtn.type = 'button';
          cancelBtn.className = 'sm';
          cancelBtn.textContent = 'Cancel';
          cancelBtn.onclick = () => { labelInputAlias = null; refreshAccounts(); };
          form.onsubmit = (ev) => {
            ev.preventDefault();
            const val = inp.value.trim();
            if (!val) return;
            labelInputAlias = null;
            accountAction('add_label', acct.alias, val);
          };
          form.appendChild(inp);
          form.appendChild(saveBtn);
          form.appendChild(cancelBtn);
          actions.appendChild(form);
          setTimeout(() => inp.focus(), 10);
        } else {
          const lblBtn = document.createElement('button');
          lblBtn.type = 'button';
          lblBtn.className = 'sm';
          lblBtn.textContent = '+ Label';
          lblBtn.onclick = () => { labelInputAlias = acct.alias; renderAccounts(data); };
          actions.appendChild(lblBtn);
        }

        const refBtn = document.createElement('button');
        refBtn.type = 'button';
        refBtn.className = 'cyan sm';
        refBtn.textContent = 'Silent Refresh';
        refBtn.onclick = () => triggerSilentRefresh(acct.alias);
        actions.appendChild(refBtn);

        const rmBtn = document.createElement('button');
        rmBtn.type = 'button';
        rmBtn.className = 'danger sm';
        rmBtn.textContent = 'Remove';
        rmBtn.onclick = () => {
          if (window.confirm('Disconnect Google Recorder account "' + acct.alias + '"? Your local SHA-256 audio vault will NOT be deleted.')) {
            accountAction('remove', acct.alias);
          }
        };
        actions.appendChild(rmBtn);

        row.appendChild(main);
        row.appendChild(actions);
        list.appendChild(row);
      });
    }

    function renderWatcherOverview(data) {
      lastWatcherData = data;
      const w = data.watcher || {};
      const running = !!w.running;
      const connected = Array.isArray(data.connected_accounts) ? data.connected_accounts : [];
      const liveCount = connected.filter((a) => a.auto_sync_live).length;

      // Top bar pill
      const topPill = document.getElementById('autosync-top-pill');
      const topLabel = document.getElementById('autosync-top-label');
      topPill.className = 'pill rail-status-btn ' + (running ? 'live' : 'idle');
      topLabel.textContent = running
        ? ('Auto-Sync: LIVE (' + connected.length + ' acct)')
        : ('Auto-Sync: Idle (' + connected.length + ' acct)');
      topPill.title = topLabel.textContent + ' (click to manage)';

      // Watcher panel
      const stPill = document.getElementById('watcher-status-pill');
      const stText = document.getElementById('watcher-status-text');
      const togBtn = document.getElementById('watcher-toggle-btn');
      const ivSel = document.getElementById('watcher-interval');
      const ivVal = Math.round(Number(w.poll_interval_seconds || 30));
      if (ivSel && Array.from(ivSel.options).some((o) => Number(o.value) === ivVal)) {
        ivSel.value = String(ivVal);
      }
      stPill.className = 'pill ' + (running ? 'live' : 'idle');
      stText.textContent = running ? ('LIVE · ' + formatIntervalShort(ivVal)) : 'PAUSED';
      togBtn.textContent = running ? 'Stop Auto-Sync' : 'Start Live Auto-Sync';
      togBtn.className = running ? 'danger sm' : 'green sm';

      document.getElementById('sync-kpi-live').textContent = liveCount + ' / ' + connected.length;
      document.getElementById('sync-kpi-polls').textContent = String(w.polls_completed || 0);
      document.getElementById('sync-kpi-lastpoll').textContent = formatTimestamp(w.last_poll_at);

      const hb = data.heartbeat || {};
      const hbEl = document.getElementById('sync-kpi-heartbeat');
      hbEl.textContent = hb.running
        ? ('Active' + (hb.last_run_at ? ' · ' + formatTimestamp(hb.last_run_at) : ''))
        : 'Stopped';

      // Live Ticking Watcher Countdown Bar
      const cdWrap = document.getElementById('watcher-countdown-wrap');
      watcherIntervalSec = Math.max(5, Number(w.poll_interval_seconds || 30));
      if (running) {
        const rem = typeof w.next_poll_in_seconds === 'number' ? w.next_poll_in_seconds : watcherIntervalSec;
        watcherNextPollEpoch = Date.now() + (Math.max(0, rem) * 1000);
        if (cdWrap) cdWrap.classList.add('visible');
        updateWatcherCountdownTick();
        if (!watcherCountdownTimer) {
          watcherCountdownTimer = setInterval(updateWatcherCountdownTick, 1000);
        }
      } else {
        watcherNextPollEpoch = null;
        if (cdWrap) cdWrap.classList.remove('visible');
        if (watcherCountdownTimer) {
          clearInterval(watcherCountdownTimer);
          watcherCountdownTimer = null;
        }
      }

      // Active Auto-Sync Rules Strip
      const rulesStrip = document.getElementById('watcher-rules-strip');
      const rules = Array.isArray(data.rules) ? data.rules.filter((r) => r.enabled !== false) : [];
      if (rulesStrip) {
        if (rules.length) {
          rulesStrip.style.display = 'flex';
          rulesStrip.innerHTML = '<span class="muted" style="font-size:0.74rem; font-weight:700;">ACTIVE WATCH RULES:</span>' +
            rules.map((r) => '<span class="rule-chip">' + escapeHtml(r.name || 'Auto-Sync') + ' (' + escapeHtml((r.event_types || []).join(', ')) + ' → ' + escapeHtml(r.action || 'sync') + ')</span>').join('');
        } else {
          rulesStrip.style.display = 'none';
          rulesStrip.innerHTML = '';
        }
      }

      // Structured Live Activity Timeline
      const feedEl = document.getElementById('activity-feed-list');
      const feed = Array.isArray(data.activity_feed) ? data.activity_feed : [];
      if (feedEl) {
        if (!feed.length) {
          feedEl.innerHTML = '<div class="muted">No sync activity recorded yet in this session. Click "Sync All Accounts Now" or "Start Live Auto-Sync" above.</div>';
        } else {
          feedEl.innerHTML = feed.map((ev) => {
            const tStr = ev.at ? new Date(ev.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—';
            const badgeCls = ev.status === 'error' ? 'error' : (ev.status === 'new' ? 'new' : (ev.status === 'ok' || ev.status === 'live' ? 'ok' : ''));
            const badgeTxt = ev.kind === 'download' ? '↓ NEW' : (ev.kind === 'poll' ? 'POLL' : (ev.kind === 'heartbeat' ? 'HEALTH' : (ev.kind === 'watcher' ? 'WATCHER' : (ev.kind === 'error' ? 'ERROR' : 'SYNC'))));
            return (
              '<div class="activity-row">' +
                '<span class="activity-time">' + escapeHtml(tStr) + '</span>' +
                '<span class="activity-badge ' + badgeCls + '">' + badgeTxt + '</span>' +
                '<div class="activity-body">' +
                  '<div class="activity-title">' + escapeHtml(ev.title || '') + (ev.account ? (' <span class="muted" style="font-weight:400;">· ' + escapeHtml(ev.account) + '</span>') : '') + '</div>' +
                  (ev.detail ? '<div class="activity-detail">' + escapeHtml(ev.detail) + '</div>' : '') +
                '</div>' +
              '</div>'
            );
          }).join('');
        }
      }

      // Global + Accounts Compact Live Sync Strip
      const job = data.sync_job;
      const syncAllBtn = document.getElementById('sync-all-btn');
      if (syncAllBtn) {
        const isJobRun = !!(job && job.status === 'running');
        syncAllBtn.disabled = isJobRun;
        syncAllBtn.textContent = isJobRun ? 'Syncing All…' : 'Sync All Accounts Now';
      }
      const jobLoader = document.getElementById('sync-job-loader');
      const jobText = document.getElementById('sync-job-text');
      const banner = document.getElementById('global-sync-banner');
      const bTitle = document.getElementById('global-sync-title');
      const bSub = document.getElementById('global-sync-sub');
      const bCount = document.getElementById('global-sync-count');
      const bNew = document.getElementById('global-sync-new');
      const bOk = document.getElementById('global-sync-ok');
      const bErr = document.getElementById('global-sync-err');
      const bBar = document.getElementById('global-sync-bar');
      const bLog = document.getElementById('global-sync-log');
      const bLogBtn = document.getElementById('global-sync-log-toggle');
      const bDismiss = document.getElementById('global-sync-dismiss');
      const bMoku = document.getElementById('global-sync-mokugyo');

      if (job && job.job_id && job.job_id !== dismissedSyncJobId) {
        const prog = job.progress || {};
        const cur = Number(prog.current || 0);
        const tot = Number(prog.total || 0);
        const pct = Number(prog.pct || 0);
        const dl = Number(prog.downloaded_count || 0);
        const okc = Number(prog.updated_count || 0);
        const errc = Number(prog.error_count || 0);
        const isRunning = job.status === 'running';

        if (banner) {
          banner.className = 'sync-banner visible' + (isRunning ? '' : (' ' + (job.status || 'completed')));
        }
        if (bMoku) bMoku.style.display = isRunning ? 'block' : 'none';
        if (bDismiss) bDismiss.style.display = isRunning ? 'none' : 'inline-flex';
        if (bTitle) {
          const acctTag = prog.account_email || prog.account || job.account || 'all accounts';
          bTitle.textContent = isRunning
            ? ('Live Vault Sync — ' + acctTag + (tot > 0 ? (' (' + pct + '%)') : ''))
            : (job.status === 'failed' ? 'Vault Sync Failed' : 'Vault Sync Complete');
        }
        if (bSub) {
          if (isRunning && prog.current_title) {
            const verb = prog.current_action === 'downloading' ? 'Downloading: ' : (prog.current_action === 'in_vault' ? 'Verified: ' : '');
            bSub.textContent = verb + prog.current_title;
          } else {
            bSub.textContent = job.message || 'Working…';
          }
        }
        if (bCount) bCount.textContent = tot > 0 ? (cur + ' / ' + tot) : (isRunning ? 'Listing…' : 'Done');
        if (bNew) bNew.textContent = '↓ New: ' + dl;
        if (bOk) bOk.textContent = '✓ In Vault: ' + okc;
        if (bErr) {
          bErr.style.display = errc > 0 ? 'inline-flex' : 'none';
          bErr.textContent = '⚠ Errors: ' + errc;
        }
        if (bBar) {
          if (isRunning && tot === 0) {
            bBar.className = 'sync-bar-fill indeterminate';
            bBar.style.width = '';
          } else {
            bBar.className = 'sync-bar-fill';
            bBar.style.width = (isRunning ? Math.max(3, pct) : 100) + '%';
          }
        }
        if (bLog) {
          const logs = Array.isArray(prog.recent_log) ? prog.recent_log : [];
          if (bLogBtn) {
            bLogBtn.style.display = logs.length ? 'inline-flex' : 'none';
            bLogBtn.textContent = syncLogExpanded ? 'Hide Log ▴' : ('Live Log (' + logs.length + ') ▾');
          }
          if (logs.length && syncLogExpanded) {
            bLog.style.display = 'block';
            bLog.textContent = logs.slice(-20).join('\n');
            bLog.scrollTop = bLog.scrollHeight;
          } else {
            bLog.style.display = 'none';
          }
        }

        if (isRunning) {
          if (jobText) jobText.textContent = job.message || 'Syncing recordings…';
          if (jobLoader) jobLoader.classList.add('active');
          if (dl > lastSyncDownloadedCount) {
            lastSyncDownloadedCount = dl;
            loadVaultList();
          }
          if (!syncPollTimer) {
            syncPollTimer = setInterval(refreshWatcherOverview, 900);
          }
        } else {
          if (jobLoader) jobLoader.classList.remove('active');
          if (syncPollTimer) {
            clearInterval(syncPollTimer);
            syncPollTimer = null;
            loadVaultList();
            refreshAccounts(true);
            if (job.status === 'completed') showWatcherToast(job.message || 'Sync complete.', errc > 0);
            else if (job.status === 'failed') showWatcherToast(job.message || job.error || 'Sync failed.', true);
          }
        }
      } else {
        if (banner) banner.classList.remove('visible');
        if (jobLoader) jobLoader.classList.remove('active');
        if (syncPollTimer) {
          clearInterval(syncPollTimer);
          syncPollTimer = null;
        }
      }

      // Re-render Connected Accounts cards with fresh watcher/sync/heartbeat state
      if (lastAccountsData) {
        renderAccounts(lastAccountsData);
      }

      // Vault-only sources list
      const voList = document.getElementById('vault-only-list');
      const vaultOnly = Array.isArray(data.vault_only_accounts) ? data.vault_only_accounts : [];
      voList.innerHTML = '';
      if (!vaultOnly.length) {
        voList.innerHTML = '<div class="muted">All vaulted account sources are connected or local-only.</div>';
      } else {
        vaultOnly.forEach((src) => {
          const row = document.createElement('div');
          row.className = 'account-row';
          const fCnt = Number(src.count || 0);
          const avUrl = withQueryToken('/api/v1/accounts/avatar/' + encodeURIComponent(src.account || ''));
          row.innerHTML =
            '<div class="acct-main">' +
              '<div class="acct-title">' +
                '<img class="acct-avatar-md" src="' + escapeHtml(avUrl) + '" alt="' + escapeHtml(src.account) + '" loading="lazy" onerror="this.style.display=\'none\'">' +
                '<span class="acct-alias">' + escapeHtml(src.account) + '</span>' +
                '<span class="mini-tag">' + fCnt + ' vaulted ' + (fCnt === 1 ? 'file' : 'files') + '</span></div>' +
              '<div class="acct-meta"><span>Sources: ' + escapeHtml((src.sources || []).join(', ') || 'vault') + '</span>' +
              '<span>Not connected for live auto-sync</span></div>' +
            '</div>';
          const acts = document.createElement('div');
          acts.className = 'acct-actions';
          const viewBtn = document.createElement('button');
          viewBtn.type = 'button';
          viewBtn.className = 'sm';
          viewBtn.textContent = 'View in Vault';
          viewBtn.onclick = () => {
            selectedAccountFilter = src.account;
            switchTab('vault');
            loadVaultList();
          };
          const connBtn = document.createElement('button');
          connBtn.type = 'button';
          connBtn.className = 'cyan sm';
          connBtn.textContent = 'Connect Live';
          connBtn.onclick = () => openConnectModal(src.account.replace(/_drive$/, ''));
          acts.appendChild(viewBtn);
          acts.appendChild(connBtn);
          row.appendChild(acts);
          voList.appendChild(row);
        });
      }
    }

    async function refreshWatcherOverview() {
      try {
        const resp = await fetch('/api/v1/watcher', { headers: authHeaders() });
        if (!resp.ok) return;
        const data = await resp.json();
        renderWatcherOverview(data);
      } catch {}
    }

    async function toggleAutoSyncWatcher() {
      const running = !!(lastWatcherData && lastWatcherData.watcher && lastWatcherData.watcher.running);
      const interval = Number(document.getElementById('watcher-interval')?.value || 30);
      try {
        const resp = await fetch('/api/v1/watcher', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            action: running ? 'stop' : 'start',
            poll_interval_seconds: interval,
            ensure_auto_sync_rule: true,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showWatcherToast(data.error || 'Watcher toggle failed.', true);
          return;
        }
        renderWatcherOverview(data);
        refreshAccounts();
        showWatcherToast(data.message || (running ? 'Auto-Sync paused.' : 'Live Auto-Sync started.'), false);
      } catch (err) {
        showWatcherToast('Watcher error: ' + err, true);
      }
    }

    async function onWatcherIntervalChange() {
      const running = !!(lastWatcherData && lastWatcherData.watcher && lastWatcherData.watcher.running);
      if (!running) return;
      const interval = Number(document.getElementById('watcher-interval')?.value || 30);
      try {
        const resp = await fetch('/api/v1/watcher', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'start', poll_interval_seconds: interval, ensure_auto_sync_rule: true }),
        });
        const data = await resp.json();
        if (resp.ok) {
          renderWatcherOverview(data);
          showWatcherToast(data.message || ('Updated poll interval to every ' + formatIntervalShort(interval) + '.'), false);
        }
      } catch {}
    }

    function updateWatcherCountdownTick() {
      if (!watcherNextPollEpoch) return;
      const remMs = Math.max(0, watcherNextPollEpoch - Date.now());
      const remSec = Math.ceil(remMs / 1000);
      const lbl = document.getElementById('watcher-countdown-label');
      const bar = document.getElementById('watcher-countdown-bar');
      if (lbl) {
        lbl.textContent = remSec > 0
          ? ('Live Auto-Sync Active — Next cloud check in ' + formatCountdown(remSec))
          : 'Live Auto-Sync Active — Checking Google Recorder now…';
      }
      if (bar) {
        const pct = Math.min(100, Math.max(4, Math.round((remSec / Math.max(1, watcherIntervalSec)) * 100)));
        bar.style.width = pct + '%';
      }
      if (remSec <= 0) {
        watcherNextPollEpoch = Date.now() + (watcherIntervalSec * 1000);
        refreshWatcherOverview();
      }
    }

    function toggleSyncLogDrawer() {
      syncLogExpanded = !syncLogExpanded;
      if (lastWatcherData) renderWatcherOverview(lastWatcherData);
    }

    function dismissSyncBanner() {
      if (lastWatcherData && lastWatcherData.sync_job && lastWatcherData.sync_job.job_id) {
        dismissedSyncJobId = lastWatcherData.sync_job.job_id;
      }
      syncLogExpanded = false;
      const banner = document.getElementById('global-sync-banner');
      if (banner) banner.classList.remove('visible');
    }

    async function triggerWatcherPollOnce() {
      const btn = document.getElementById('watcher-check-btn');
      if (btn) { btn.disabled = true; btn.textContent = 'Checking…'; }
      showWatcherToast('Checking connected accounts for new recordings…', false);
      try {
        const resp = await fetch('/api/v1/watcher', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'run_once' }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showWatcherToast(data.error || 'Poll failed.', true);
          return;
        }
        renderWatcherOverview(data);
        loadVaultList();
        showWatcherToast(data.message || 'Poll complete.', false);
      } catch (err) {
        showWatcherToast('Poll failed: ' + err, true);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Check Now'; }
      }
    }

    async function triggerSyncNow(accountAlias) {
      dismissedSyncJobId = null;
      syncLogExpanded = true;
      lastSyncDownloadedCount = 0;
      const profile = document.getElementById('sync-profile')?.value || 'balanced';
      const banner = document.getElementById('global-sync-banner');
      if (banner) {
        banner.className = 'sync-banner visible';
        document.getElementById('global-sync-title').textContent = 'Starting Vault Sync…';
        document.getElementById('global-sync-sub').textContent = accountAlias ? ('Connecting to ' + accountAlias + '…') : 'Connecting to all accounts…';
        document.getElementById('global-sync-bar').className = 'sync-bar-fill indeterminate';
      }
      try {
        const resp = await fetch('/api/v1/watcher', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'sync_now', account: accountAlias || '', resource_profile: profile }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showWatcherToast(data.error || 'Could not start sync.', true);
          return;
        }
        renderWatcherOverview(data);
        showWatcherToast(data.message || 'Sync started…', false);
      } catch (err) {
        showWatcherToast('Sync request failed: ' + err, true);
      }
    }

    async function runHeartbeatCheck() {
      const btn = document.getElementById('heartbeat-check-btn');
      if (btn) { btn.disabled = true; btn.textContent = 'Checking Heartbeat…'; }
      showWatcherToast('Checking account session health…', false);
      try {
        const resp = await fetch('/api/v1/heartbeat', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ allow_headless_refresh: true }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showWatcherToast(data.error || 'Heartbeat failed.', true);
          return;
        }
        await refreshWatcherOverview();
        await refreshAccounts(true);
        showWatcherToast('Heartbeat check complete (' + (data.status || 'ok') + ').', false);
      } catch (err) {
        showWatcherToast('Heartbeat failed: ' + err, true);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Run Session Heartbeat Check'; }
      }
    }

    function stopAccountPolling() {
      if (accountPollTimer) { clearInterval(accountPollTimer); accountPollTimer = null; }
    }
    function startAccountPolling() {
      if (accountPollTimer) return;
      accountPollTimer = setInterval(() => refreshAccounts(true), 1200);
    }
    function handleActiveJob(job) {
      if (!job) {
        setAccountJobLoading(false);
        stopAccountPolling();
        return;
      }
      const isNewOrChanged = (job.job_id !== trackedJobId) || (job.status !== trackedJobStatus);
      trackedJobId = job.job_id;
      trackedJobStatus = job.status;
      if (job.status === 'running') {
        setAccountJobLoading(true, job.message || 'Working on Google Recorder account…');
        startAccountPolling();
      } else {
        setAccountJobLoading(false);
        stopAccountPolling();
        if (isNewOrChanged) {
          if (job.status === 'completed') {
            showAccountsToast(job.message || 'Account updated successfully.', false);
            setModalStatus(job.message || 'Account connected!', false);
            refreshWatcherOverview();
            if (job.kind === 'connect') setTimeout(closeConnectModal, 700);
          } else if (job.status === 'needs_remote_debugging_toggle') {
            const msg = job.message || 'Enable remote debugging in your browser, then click Sign In again.';
            setModalStatus(msg, false);
            loadBrowserOptions(true);
          } else if (job.status === 'failed') {
            const errMsg = job.message || job.error || 'Account operation failed.';
            showAccountsToast(errMsg, true);
            setModalStatus(errMsg, true);
          }
        }
      }
    }
    async function refreshAccounts(silent) {
      try {
        const resp = await fetch('/api/v1/accounts', { headers: authHeaders() });
        if (!resp.ok) return;
        const data = await resp.json();
        renderAccounts(data);
        handleActiveJob(data.active_job || null);
      } catch (err) {
        if (!silent) showAccountsToast('Could not load accounts: ' + err, true);
      }
    }
    async function submitConnectAccount(ev, forceLiveMode) {
      if (ev && ev.preventDefault) ev.preventDefault();
      const chosen = getSelectedBrowserObj();
      const useLive = (forceLiveMode === false) ? false : !!chosen.live_attach_ready;
      const alias = document.getElementById('acct-alias-input').value.trim();
      const label = document.getElementById('acct-label-input').value.trim();
      const authuser = Math.max(0, parseInt(document.getElementById('acct-authuser-input')?.value || '0', 10) || 0);
      const makeDefault = document.getElementById('acct-default-checkbox').checked;
      setModalStatus('', false);
      setAccountJobLoading(
        true,
        useLive
          ? ('Connecting inside your live ' + chosen.name + ' profile — click Allow if Chrome prompts…')
          : ('Launching dedicated ' + chosen.name + ' sign-in profile…')
      );
      try {
        const resp = await fetch('/api/v1/accounts/connect', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            alias,
            label,
            make_default: makeDefault,
            authuser,
            browser: chosen.id,
            use_live_browser: useLive,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          setAccountJobLoading(false);
          setModalStatus(data.error || 'Could not launch sign-in.', true);
          return;
        }
        trackedJobId = data.job_id;
        trackedJobStatus = 'running';
        startAccountPolling();
      } catch (err) {
        setAccountJobLoading(false);
        setModalStatus('Connect request failed: ' + err, true);
      }
    }
    async function triggerSilentRefresh(alias) {
      showAccountsToast('', false);
      setAccountJobLoading(true, 'Silently refreshing session for "' + alias + '"…');
      try {
        const resp = await fetch('/api/v1/accounts/refresh', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ account: alias }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          setAccountJobLoading(false);
          showAccountsToast(data.error || 'Silent refresh failed.', true);
          return;
        }
        trackedJobId = data.job_id;
        trackedJobStatus = 'running';
        startAccountPolling();
      } catch (err) {
        setAccountJobLoading(false);
        showAccountsToast('Silent refresh failed: ' + err, true);
      }
    }
    async function accountAction(action, account, label) {
      showAccountsToast('', false);
      try {
        const resp = await fetch('/api/v1/accounts/action', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action, account, label: label || '' }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          showAccountsToast(data.error || 'Account action failed.', true);
          return;
        }
        renderAccounts(data);
        refreshWatcherOverview();
        if (action === 'set_default') showAccountsToast('Default account set to "' + account + '".', false);
        else if (action === 'add_label') showAccountsToast('Added label "' + label + '" to "' + account + '".', false);
        else if (action === 'remove_label') showAccountsToast('Removed label "' + label + '" from "' + account + '".', false);
        else if (action === 'remove') showAccountsToast('Disconnected "' + account + '" (local vault audio preserved).', false);
      } catch (err) {
        showAccountsToast('Account action failed: ' + err, true);
      }
    }

    // =========================================================================
    // Hosting & LAN Controls (Preserved Contract)
    // =========================================================================
    function renderState(data) {
      currentState = data;
      const isLan = data.mode === 'intranet';
      const pill = document.getElementById('exposure-pill');
      pill.className = 'pill rail-status-btn ' + (isLan ? 'intranet' : 'local');
      document.getElementById('exposure-label').textContent = isLan ? 'INTRANET (LAN)' : 'LOCAL ONLY';
      pill.title = 'Network Exposure: ' + (isLan ? 'INTRANET (LAN)' : 'LOCAL ONLY');
      document.getElementById('mode-desc').innerHTML = isLan
        ? 'Serving on your <strong>private LAN (Intranet)</strong> with Bearer authentication enforced for non-loopback clients.'
        : 'Defaulting to strict <strong>Local Only</strong> mode. Only this computer can connect.';
      const btn = document.getElementById('toggle-mode-btn');
      btn.textContent = isLan ? 'Switch to Local Only' : 'Enable Intranet Access';
      btn.className = isLan ? 'cyan' : 'primary';

      document.getElementById('auth-req').textContent = data.require_auth ? 'Required' : 'Optional';
      document.getElementById('token-preview').textContent = data.token_preview || 'Not generated';

      const lanSec = document.getElementById('lan-section');
      const ul = document.getElementById('lan-urls');
      ul.innerHTML = '';
      if (isLan && Array.isArray(data.lan_urls) && data.lan_urls.length) {
        lanSec.style.display = 'block';
        data.lan_urls.forEach((u) => {
          const li = document.createElement('li');
          li.className = 'url-item';
          const a = document.createElement('a');
          a.href = u; a.className = 'mono'; a.textContent = u;
          const b = document.createElement('button');
          b.type = 'button'; b.className = 'sm'; b.textContent = 'Copy';
          b.onclick = () => copyText(u);
          li.appendChild(a); li.appendChild(b); ul.appendChild(li);
        });
        document.getElementById('curl-snippet').textContent =
          'curl -H "Authorization: Bearer <YOUR_TOKEN>" ' + data.lan_urls[0] + 'api/v1/hosting';
      } else {
        lanSec.style.display = isLan ? 'block' : 'none';
        if (isLan) {
          const li = document.createElement('li');
          li.className = 'muted';
          li.textContent = 'No RFC 1918 LAN IPv4 address detected on this host.';
          ul.appendChild(li);
        }
        document.getElementById('curl-snippet').textContent =
          'curl -H "Authorization: Bearer <YOUR_TOKEN>" https://__LOCAL_HOSTNAME__/api/v1/hosting';
      }

      const s = data.summary || {};
      document.getElementById('sum-accounts').textContent = String(s.accounts_count ?? 0) + (s.default_account ? ' (' + s.default_account + ')' : '');
      document.getElementById('sum-recordings').textContent = String(s.vault_recordings ?? 0);
      document.getElementById('sum-size').textContent = (s.vault_size_mb ?? 0) + ' MB';
      document.getElementById('sum-privacy').textContent = s.privacy_locked ? 'Locked' : (s.redaction_enabled ? 'Redacting' : 'Standard');
      document.getElementById('sum-watcher').textContent = String(s.watcher_rules ?? 0) + (s.watcher_running ? ' (active)' : '');
      document.getElementById('sum-bridge').textContent = s.transcription_bridge_ready ? 'Ready' : 'Not installed';
    }

    async function refreshState() {
      try {
        const resp = await fetch('/api/v1/hosting', { headers: authHeaders() });
        if (resp.status === 401) {
          document.getElementById('auth-gate').style.display = 'block';
          showToast('Bearer token required for LAN access.', true);
          return;
        }
        const data = await resp.json();
        document.getElementById('auth-gate').style.display = 'none';
        renderState(data);
      } catch (err) {
        showToast('Could not reach hosting API: ' + err, true);
      }
    }

    async function toggleMode() {
      if (!currentState) return;
      const targetAction = currentState.mode === 'intranet' ? 'disable_intranet' : 'enable_intranet';
      setLoading(true, targetAction === 'enable_intranet' ? 'Enabling Intranet (LAN) access…' : 'Switching to Local Only…');
      try {
        const resp = await fetch('/api/v1/hosting', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: targetAction, require_auth: true }),
        });
        const data = await resp.json();
        if (!resp.ok) { showToast(data.error || 'Mode change failed.', true); return; }
        renderState(data);
        showToast(targetAction === 'enable_intranet'
          ? 'Intranet (LAN) access enabled with Bearer auth.'
          : 'Switched back to strict Local Only mode.', false);
      } catch (err) {
        showToast('Mode switch failed: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    async function revealToken() {
      setLoading(true, 'Requesting local loopback token reveal…');
      try {
        const resp = await fetch('/api/v1/hosting', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'reveal_token' }),
        });
        const data = await resp.json();
        if (!resp.ok) { showToast(data.error || 'Reveal denied.', true); return; }
        if (!data.bearer_token) {
          showToast('No token generated yet — enable Intranet Access or rotate token first.', false);
          return;
        }
        document.getElementById('revealed-token').textContent = data.bearer_token;
        document.getElementById('revealed-box').style.display = 'flex';
        showToast('Token revealed locally (never exposed to remote LAN clients).', false);
      } catch (err) {
        showToast('Reveal failed: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    async function rotateToken() {
      setLoading(true, 'Rotating Bearer token…');
      try {
        const resp = await fetch('/api/v1/hosting', {
          method: 'POST',
          headers: authHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'rotate_token' }),
        });
        const data = await resp.json();
        if (!resp.ok) { showToast(data.error || 'Rotate failed.', true); return; }
        document.getElementById('revealed-box').style.display = 'none';
        renderState(data);
        showToast('Bearer token rotated. Click Reveal Token locally to view the new token.', false);
      } catch (err) {
        showToast('Rotate failed: ' + err, true);
      } finally {
        setLoading(false);
      }
    }

    async function bootDashboard() {
      setLoading(true, 'Loading Sanctuary Vault & Studio…');
      try {
        await Promise.all([refreshState(), refreshWatcherOverview(), refreshAccounts(), loadVaultList(true)]);
        if (window.location.pathname === '/setup') {
          const qs = new URLSearchParams(window.location.search);
          switchTab('accounts');
          openConnectModal(qs.get('account') || '');
        }
      } finally {
        setLoading(false);
      }
    }

    bootDashboard();
  </script>
  __INSTALL_WIDGET__
</body>
</html>
"""

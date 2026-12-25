/* Auto-locale, WAI-ARIA navigation, keyboard tabs, copy buttons & tool filter for Roshi's Recorder MCP docs */
(function (rootScope) {
  "use strict";

  const STORAGE_KEY = "roshi-recorder-site-lang";
  const SUPPORTED_LOCALES = [
    { code: "en", name: "English", rtl: false },
    { code: "es", name: "Español", rtl: false },
    { code: "fr", name: "Français", rtl: false },
    { code: "de", name: "Deutsch", rtl: false },
    { code: "pt", name: "Português", rtl: false },
    { code: "ar", name: "العربية", rtl: true },
    { code: "zh", name: "中文", rtl: false },
    { code: "ja", name: "日本語", rtl: false },
    { code: "hi", name: "हिन्दी", rtl: false },
    { code: "vi", name: "Tiếng Việt", rtl: false },
  ];

  const LOCALE_MAP = Object.create(null);
  SUPPORTED_LOCALES.forEach((entry) => {
    LOCALE_MAP[entry.code] = entry;
  });

  const TRANSLATIONS = {
    en: {
      skip_to_content: "Skip to content",
      nav_overview: "Overview",
      nav_capabilities: "Capabilities",
      nav_workflows: "Watch & Workflows",
      nav_transcription: "GPU Transcription",
      nav_privacy: "Privacy & Vault",
      nav_tools: "30 Tools",
      nav_cli: "CLI & Setup",
      lang_label: "Language",
    },
    es: {
      skip_to_content: "Saltar al contenido",
      nav_overview: "Resumen",
      nav_capabilities: "Capacidades",
      nav_workflows: "Monitoreo y flujos",
      nav_transcription: "Transcripción GPU",
      nav_privacy: "Privacidad y bóveda",
      nav_tools: "30 herramientas",
      nav_cli: "CLI y configuración",
      lang_label: "Idioma",
    },
    fr: {
      skip_to_content: "Aller au contenu",
      nav_overview: "Aperçu",
      nav_capabilities: "Capacités",
      nav_workflows: "Veille et flux",
      nav_transcription: "Transcription GPU",
      nav_privacy: "Confidentialité",
      nav_tools: "30 outils",
      nav_cli: "CLI et installation",
      lang_label: "Langue",
    },
    de: {
      skip_to_content: "Direkt zum Inhalt",
      nav_overview: "Übersicht",
      nav_capabilities: "Funktionen",
      nav_workflows: "Überwachung & Abläufe",
      nav_transcription: "GPU-Transkription",
      nav_privacy: "Datenschutz & Tresor",
      nav_tools: "30 Werkzeuge",
      nav_cli: "CLI & Einrichtung",
      lang_label: "Sprache",
    },
    pt: {
      skip_to_content: "Pular para o conteúdo",
      nav_overview: "Visão geral",
      nav_capabilities: "Capacidades",
      nav_workflows: "Monitoramento",
      nav_transcription: "Transcrição GPU",
      nav_privacy: "Privacidade e cofre",
      nav_tools: "30 ferramentas",
      nav_cli: "CLI e configuração",
      lang_label: "Idioma",
    },
    ar: {
      skip_to_content: "انتقل إلى المحتوى",
      nav_overview: "نظرة عامة",
      nav_capabilities: "القدرات",
      nav_workflows: "المراقبة وسير العمل",
      nav_transcription: "نسخ GPU",
      nav_privacy: "الخصوصية والخزنة",
      nav_tools: "30 أداة",
      nav_cli: "CLI والإعداد",
      lang_label: "اللغة",
    },
    zh: {
      skip_to_content: "跳至主要内容",
      nav_overview: "概览",
      nav_capabilities: "核心功能",
      nav_workflows: "监控与工作流",
      nav_transcription: "GPU 转录",
      nav_privacy: "隐私与保险库",
      nav_tools: "30 项工具",
      nav_cli: "CLI 与安装",
      lang_label: "语言",
    },
    ja: {
      skip_to_content: "コンテンツへ移動",
      nav_overview: "概要",
      nav_capabilities: "機能一覧",
      nav_workflows: "監視とワークフロー",
      nav_transcription: "GPU 文字起こし",
      nav_privacy: "プライバシーと保管庫",
      nav_tools: "30 ツール",
      nav_cli: "CLI と設定",
      lang_label: "言語",
    },
    hi: {
      skip_to_content: "सामग्री पर जाएं",
      nav_overview: "अवलोकन",
      nav_capabilities: "क्षमताएं",
      nav_workflows: "निगरानी और कार्यप्रवाह",
      nav_transcription: "GPU प्रतिलेखन",
      nav_privacy: "गोपनीयता और वॉल्ट",
      nav_tools: "30 टूल्स",
      nav_cli: "CLI और सेटअप",
      lang_label: "भाषा",
    },
    vi: {
      skip_to_content: "Chuyển tới nội dung",
      nav_overview: "Tổng quan",
      nav_capabilities: "Tính năng",
      nav_workflows: "Theo dõi & quy trình",
      nav_transcription: "Phiên âm GPU",
      nav_privacy: "Quyền riêng tư",
      nav_tools: "30 công cụ",
      nav_cli: "CLI & Cài đặt",
      lang_label: "Ngôn ngữ",
    },
  };

  function normalizeLocaleTag(tag) {
    if (!tag || typeof tag !== "string") return "";
    const trimmed = tag.trim();
    if (!trimmed) return "";
    if (typeof Intl !== "undefined" && typeof Intl.Locale === "function") {
      try {
        const parsed = new Intl.Locale(trimmed);
        if (parsed.language && LOCALE_MAP[parsed.language]) {
          return parsed.language;
        }
      } catch (_) {}
    }
    const base = trimmed.toLowerCase().split(/[-_]/)[0];
    return LOCALE_MAP[base] ? base : "";
  }

  function resolveInitialLocale(opts) {
    const options = opts || {};
    const search = typeof options.search === "string"
      ? options.search
      : (typeof window !== "undefined" && window.location ? window.location.search : "");
    if (search) {
      try {
        const params = new URLSearchParams(search);
        const queryLang = normalizeLocaleTag(params.get("lang") || "");
        if (queryLang) return queryLang;
      } catch (_) {}
    }

    let storageLang = typeof options.storageLang === "string" ? options.storageLang : "";
    if (!storageLang && typeof options.storageLang !== "string" && typeof window !== "undefined") {
      try {
        storageLang = window.localStorage ? (window.localStorage.getItem(STORAGE_KEY) || "") : "";
      } catch (_) {
        storageLang = "";
      }
    }
    const saved = normalizeLocaleTag(storageLang);
    if (saved) return saved;

    let navLanguages = Array.isArray(options.navigatorLanguages) ? options.navigatorLanguages : null;
    if (!navLanguages && typeof navigator !== "undefined") {
      navLanguages = Array.isArray(navigator.languages) && navigator.languages.length
        ? navigator.languages
        : (navigator.language ? [navigator.language] : []);
    }
    if (Array.isArray(navLanguages)) {
      for (const candidate of navLanguages) {
        const matched = normalizeLocaleTag(candidate);
        if (matched) return matched;
      }
    }
    return "en";
  }

  rootScope.RoshiRecorderSiteI18n = {
    STORAGE_KEY,
    SUPPORTED_LOCALES,
    normalizeLocaleTag,
    resolveInitialLocale,
  };

  if (typeof document === "undefined") return;

  function applyLocale(localeCode, announceEl) {
    const code = normalizeLocaleTag(localeCode) || "en";
    const meta = LOCALE_MAP[code] || LOCALE_MAP.en;
    const dict = TRANSLATIONS[code] || TRANSLATIONS.en;

    document.documentElement.setAttribute("lang", meta.code);
    document.documentElement.setAttribute("dir", meta.rtl ? "rtl" : "ltr");

    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (key && dict[key]) {
        el.textContent = dict[key];
      }
    });

    const selectEl = document.getElementById("roshi-rec-locale-select");
    if (selectEl && selectEl.value !== meta.code) {
      selectEl.value = meta.code;
    }
    const labelEl = document.getElementById("roshi-rec-locale-label");
    if (labelEl && dict.lang_label) {
      labelEl.textContent = dict.lang_label;
    }
    if (announceEl) {
      announceEl.textContent = (dict.lang_label || "Language") + ": " + meta.name;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const statusRegion = document.createElement("div");
    statusRegion.id = "roshi-rec-a11y-status";
    statusRegion.className = "sr-only";
    statusRegion.setAttribute("role", "status");
    statusRegion.setAttribute("aria-live", "polite");
    document.body.appendChild(statusRegion);

    const nav = document.querySelector(".site-nav");
    if (nav && !document.getElementById("roshi-rec-locale-select")) {
      const lbl = document.createElement("label");
      lbl.id = "roshi-rec-locale-label";
      lbl.className = "sr-only";
      lbl.setAttribute("for", "roshi-rec-locale-select");
      lbl.textContent = "Language";

      const sel = document.createElement("select");
      sel.id = "roshi-rec-locale-select";
      sel.className = "site-lang-select";
      sel.setAttribute("aria-label", "Language");

      SUPPORTED_LOCALES.forEach((entry) => {
        const opt = document.createElement("option");
        opt.value = entry.code;
        opt.textContent = entry.name;
        sel.appendChild(opt);
      });

      sel.addEventListener("change", () => {
        const next = normalizeLocaleTag(sel.value) || "en";
        try {
          if (window.localStorage) window.localStorage.setItem(STORAGE_KEY, next);
        } catch (_) {}
        applyLocale(next, statusRegion);
      });

      nav.appendChild(lbl);
      nav.appendChild(sel);
    }

    applyLocale(resolveInitialLocale(), null);

    const filterInput = document.getElementById("tool-filter");
    if (filterInput) {
      const rows = Array.from(document.querySelectorAll("[data-tool-row]"));
      filterInput.addEventListener("input", () => {
        const q = filterInput.value.trim().toLowerCase();
        let visible = 0;
        rows.forEach((row) => {
          const hay = row.textContent.toLowerCase();
          const hide = q.length > 0 && !hay.includes(q);
          row.hidden = hide;
          if (!hide) visible += 1;
        });
        statusRegion.textContent = visible + " matching MCP tools";
      });
    }

    const tabButtons = Array.from(document.querySelectorAll("[data-install-tab]"));
    const tabPanels = Array.from(document.querySelectorAll("[data-install-panel]"));
    if (tabButtons.length && tabPanels.length) {
      const activateTab = (btn, shouldFocus) => {
        const target = btn.getAttribute("data-install-tab");
        tabButtons.forEach((b) => {
          const selected = b === btn;
          b.setAttribute("aria-selected", selected ? "true" : "false");
          b.setAttribute("tabindex", selected ? "0" : "-1");
        });
        tabPanels.forEach((panel) => {
          const active = panel.getAttribute("data-install-panel") === target;
          panel.hidden = !active;
          panel.setAttribute("tabindex", active ? "0" : "-1");
        });
        if (shouldFocus) btn.focus();
      };

      tabButtons.forEach((btn, index) => {
        btn.addEventListener("click", () => activateTab(btn, false));
        btn.addEventListener("keydown", (ev) => {
          let nextIdx = -1;
          if (ev.key === "ArrowRight") nextIdx = (index + 1) % tabButtons.length;
          else if (ev.key === "ArrowLeft") nextIdx = (index - 1 + tabButtons.length) % tabButtons.length;
          else if (ev.key === "Home") nextIdx = 0;
          else if (ev.key === "End") nextIdx = tabButtons.length - 1;
          if (nextIdx >= 0) {
            ev.preventDefault();
            activateTab(tabButtons[nextIdx], true);
          }
        });
      });
    }

    document.querySelectorAll("[data-copy-target]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sel = btn.getAttribute("data-copy-target");
        const target = sel ? document.querySelector(sel) : null;
        if (!target) return;
        const text = target.textContent.trim();
        let copied = false;
        try {
          if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            copied = true;
          }
        } catch (_) {}
        if (!copied) {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          try {
            copied = document.execCommand("copy");
          } catch (_) {
            copied = false;
          }
          ta.remove();
        }
        const orig = btn.getAttribute("data-orig-label") || btn.textContent;
        btn.setAttribute("data-orig-label", orig);
        btn.textContent = copied ? "Copied!" : "Select & Copy";
        statusRegion.textContent = copied ? "Copied snippet to clipboard." : "Select and copy snippet manually.";
        setTimeout(() => {
          btn.textContent = orig;
        }, 1400);
      });
    });
  });
})(typeof globalThis !== "undefined" ? globalThis : window);

/**
 * CollegeHub - Unified Theme Controller
 * Provides flash-free initial theme detection, GPU-composited Light/Dark
 * transitions (View Transitions API with scoped CSS fallback), OS & cross-tab
 * synchronization, and consistent toggle icon updates across all pages.
 */
(function (global) {
  'use strict';

  const STORAGE_KEY = 'collegehub-theme';
  const ICON_SELECTORS = '#theme-toggle-icon, #themeToggleIcon, .theme-toggle-icon';
  const BTN_SELECTORS = '#theme-toggle-btn, #themeToggleBtn, [aria-label*="Theme" i], [title*="Light/Dark" i], .theme-toggle-btn';

  let activeTransition = null;
  let fallbackTimer = null;

  function safeGetStoredTheme() {
    try {
      const val = global.localStorage && global.localStorage.getItem(STORAGE_KEY);
      return val === 'dark' || val === 'light' ? val : null;
    } catch (_) {
      return null;
    }
  }

  function safeStoreTheme(theme) {
    try {
      if (global.localStorage) {
        global.localStorage.setItem(STORAGE_KEY, theme);
      }
    } catch (_) {}
  }

  function getSystemTheme() {
    return global.matchMedia && global.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  function getPreferredTheme() {
    return safeGetStoredTheme() || getSystemTheme();
  }

  function getCurrentTheme() {
    return document.documentElement.classList.contains('dark') ? 'dark' : 'light';
  }

  function prefersReducedMotion() {
    return !!(global.matchMedia && global.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function syncToggleUI(isDark) {
    const iconName = isDark ? 'light_mode' : 'dark_mode';
    const nextLabel = isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode';

    document.querySelectorAll(ICON_SELECTORS).forEach(function (icon) {
      icon.textContent = iconName;
      icon.classList.toggle('text-amber-300', isDark);
      icon.classList.remove('text-tertiary-fixed');
    });

    document.querySelectorAll(BTN_SELECTORS).forEach(function (btn) {
      btn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
      btn.setAttribute('title', nextLabel);
      const matIcon = btn.querySelector('.material-symbols-outlined');
      if (matIcon && !matIcon.classList.contains('dark:hidden') && !matIcon.classList.contains('dark:inline')) {
        matIcon.textContent = iconName;
      }
    });
  }

  function applyTheme(theme) {
    const resolved = theme === 'dark' ? 'dark' : 'light';
    const isDark = resolved === 'dark';
    const root = document.documentElement;

    root.classList.toggle('dark', isDark);
    root.style.colorScheme = resolved;
    syncToggleUI(isDark);
    return resolved;
  }

  function emitThemeChange(theme) {
    try {
      global.dispatchEvent(new CustomEvent('themechange', { detail: { theme: theme } }));
    } catch (_) {}
  }

  function applyWithCssFallback(nextTheme) {
    const root = document.documentElement;
    if (fallbackTimer) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    root.classList.add('theme-switching');
    void root.offsetWidth;
    applyTheme(nextTheme);
    fallbackTimer = setTimeout(function () {
      root.classList.remove('theme-switching');
      fallbackTimer = null;
    }, 200);
  }

  function setTheme(nextTheme, options) {
    const resolved = nextTheme === 'dark' ? 'dark' : 'light';
    const animate = !options || options.animate !== false;
    if (!options || options.persist !== false) {
      safeStoreTheme(resolved);
    }

    if (resolved === getCurrentTheme()) {
      applyTheme(resolved);
      return resolved;
    }

    if (!animate || prefersReducedMotion() || document.hidden) {
      applyTheme(resolved);
      emitThemeChange(resolved);
      return resolved;
    }

    if (typeof document.startViewTransition === 'function') {
      try {
        if (activeTransition && typeof activeTransition.skipTransition === 'function') {
          activeTransition.skipTransition();
        }
        const transition = document.startViewTransition(function () {
          applyTheme(resolved);
        });
        activeTransition = transition;
        transition.finished.then(
          function () { if (activeTransition === transition) activeTransition = null; },
          function () { if (activeTransition === transition) activeTransition = null; }
        );
        emitThemeChange(resolved);
        return resolved;
      } catch (_) {
        activeTransition = null;
      }
    }

    applyWithCssFallback(resolved);
    emitThemeChange(resolved);
    return resolved;
  }

  function toggleTheme() {
    const current = safeGetStoredTheme() || getCurrentTheme();
    const next = current === 'dark' ? 'light' : 'dark';
    return setTheme(next, { animate: true, persist: true });
  }

  function bindButtons() {
    document.querySelectorAll(BTN_SELECTORS).forEach(function (btn) {
      if (btn.dataset.themeBound === 'true') return;
      btn.dataset.themeBound = 'true';
      const inlineHandler = btn.getAttribute('onclick') || '';
      if (!inlineHandler.includes('toggleTheme')) {
        btn.addEventListener('click', function (e) {
          e.preventDefault();
          toggleTheme();
        });
      }
    });
  }

  function handleReady() {
    syncToggleUI(getCurrentTheme() === 'dark');
    bindButtons();
  }

  applyTheme(getPreferredTheme());

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', handleReady);
  } else {
    handleReady();
  }

  global.addEventListener('storage', function (e) {
    if (e.key === STORAGE_KEY) {
      setTheme(e.newValue || getSystemTheme(), { animate: true, persist: false });
    }
  });

  if (global.matchMedia) {
    const mediaQuery = global.matchMedia('(prefers-color-scheme: dark)');
    const onSystemChange = function (e) {
      if (!safeGetStoredTheme()) {
        setTheme(e.matches ? 'dark' : 'light', { animate: true, persist: false });
      }
    };
    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', onSystemChange);
    } else if (typeof mediaQuery.addListener === 'function') {
      mediaQuery.addListener(onSystemChange);
    }
  }

  global.CollegeHubTheme = {
    getTheme: getCurrentTheme,
    getPreferredTheme: getPreferredTheme,
    setTheme: setTheme,
    applyTheme: applyTheme,
    toggleTheme: toggleTheme,
    bindButtons: bindButtons
  };
  global.applyTheme = applyTheme;
  global.toggleTheme = toggleTheme;
})(window);

import { useCallback, useEffect, useState } from 'react';

export type ThemeMode = 'light' | 'dark';

const STORAGE_KEY = 'autoresume.theme';
const EVENT_NAME = 'autoresume:theme-change';

function readInitial(): ThemeMode {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'dark' ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

function applyDom(mode: ThemeMode) {
  document.documentElement.classList.toggle('dark', mode === 'dark');
}

export function useTheme() {
  const [theme, setThemeState] = useState<ThemeMode>(readInitial);

  useEffect(() => {
    applyDom(theme);
    const handler = (e: Event) => {
      const next = (e as CustomEvent<ThemeMode>).detail;
      if (next === 'light' || next === 'dark') setThemeState(next);
    };
    window.addEventListener(EVENT_NAME, handler);
    return () => window.removeEventListener(EVENT_NAME, handler);
  }, [theme]);

  const setTheme = useCallback((mode: ThemeMode) => {
    try {
      localStorage.setItem(STORAGE_KEY, mode);
    } catch {
      /* ignore */
    }
    applyDom(mode);
    window.dispatchEvent(new CustomEvent(EVENT_NAME, { detail: mode }));
    setThemeState(mode);
  }, []);

  const toggleTheme = useCallback(() => {
    const current = document.documentElement.classList.contains('dark') ? 'dark' : 'light';
    setTheme(current === 'dark' ? 'light' : 'dark');
  }, [setTheme]);

  return { theme, isDark: theme === 'dark', setTheme, toggleTheme };
}

import { Moon, Sun } from 'lucide-react';
import { useTheme } from '../../hooks/useTheme';

export function ThemeToggleButton({ floating = false }: { floating?: boolean }) {
  const { isDark, toggleTheme } = useTheme();

  if (floating) {
    return (
      <button
        onClick={toggleTheme}
        title={isDark ? '切换到浅色模式' : '切换到深色模式'}
        className="fixed top-4 right-4 z-50 flex items-center gap-2 px-3.5 py-2 rounded-full bg-white/80 dark:bg-blacksection/80 backdrop-blur-md border border-stroke dark:border-white/10 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-solid-3 hover:shadow-solid-5 transition-all"
      >
        {isDark ? <Sun size={14} className="text-amber-400" /> : <Moon size={14} className="text-indigo-500" />}
        {isDark ? '浅色模式' : '深色模式'}
      </button>
    );
  }

  return (
    <button
      onClick={toggleTheme}
      className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl bg-white/10 hover:bg-white/20 text-white/90 text-xs font-medium transition-all"
    >
      {isDark ? <Sun size={14} className="text-amber-300" /> : <Moon size={14} className="text-cyan-200" />}
      {isDark ? '切换到浅色' : '切换到深色'}
    </button>
  );
}

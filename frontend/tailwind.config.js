/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        brand: {
          50: '#eef9ff',
          400: '#38bdf8',
          500: '#0ea5e9',
          600: '#0284c7',
          700: '#0369a1',
        },
        accent: {
          blue: '#0ea5e9',
          purple: '#8b5cf6',
          cyan: '#22d3ee',
          green: '#10b981',
          amber: '#f59e0b',
        },
        // Solid / get_jobs 模板色板（通过 CSS 变量支持浅深色切换）
        stroke: 'rgb(var(--color-stroke) / <alpha-value>)',
        strokedark: 'rgb(var(--color-strokedark) / <alpha-value>)',
        hoverdark: 'rgb(var(--color-hoverdark) / <alpha-value>)',
        black: 'rgb(var(--color-black) / <alpha-value>)',
        blackho: 'rgb(var(--color-blackho) / <alpha-value>)',
        blacksection: 'rgb(var(--color-blacksection) / <alpha-value>)',
        meta: 'var(--color-meta)',
        waterloo: 'var(--color-waterloo)',
        manatee: 'var(--color-manatee)',
        alabaster: 'var(--color-alabaster)',
        zumthor: 'var(--color-zumthor)',
        // slate 与 surface 映射为 CSS 变量，让全站已有类自动适配浅色/深色主题
        slate: {
          50: 'rgb(var(--slate-50) / <alpha-value>)',
          100: 'rgb(var(--slate-100) / <alpha-value>)',
          200: 'rgb(var(--slate-200) / <alpha-value>)',
          300: 'rgb(var(--slate-300) / <alpha-value>)',
          400: 'rgb(var(--slate-400) / <alpha-value>)',
          500: 'rgb(var(--slate-500) / <alpha-value>)',
          600: 'rgb(var(--slate-600) / <alpha-value>)',
          700: 'rgb(var(--slate-700) / <alpha-value>)',
          800: 'rgb(var(--slate-800) / <alpha-value>)',
          900: 'rgb(var(--slate-900) / <alpha-value>)',
          950: 'rgb(var(--slate-950) / <alpha-value>)',
        },
        surface: {
          600: 'rgb(var(--surface-600) / <alpha-value>)',
          700: 'rgb(var(--surface-700) / <alpha-value>)',
          800: 'rgb(var(--surface-800) / <alpha-value>)',
          850: 'rgb(var(--surface-850) / <alpha-value>)',
          900: 'rgb(var(--surface-900) / <alpha-value>)',
        },
      },
      backgroundImage: {
        'gradient-brand': 'linear-gradient(135deg, #0ea5e9 0%, #8b5cf6 100%)',
        'gradient-card': 'linear-gradient(180deg, rgba(28,33,54,0.85) 0%, rgba(24,28,49,0.95) 100%)',
      },
      boxShadow: {
        'solid-l': '0px 10px 120px 0px rgba(45, 74, 170, 0.1)',
        'solid-2': '0px 2px 10px rgba(122, 135, 167, 0.05)',
        'solid-3': '0px 6px 90px rgba(8, 14, 40, 0.05)',
        'solid-4': '0px 6px 90px rgba(8, 14, 40, 0.12)',
        'solid-5': '0px 8px 24px rgba(45, 74, 170, 0.08)',
        'solid-6': '0px 8px 24px rgba(10, 16, 35, 0.08)',
        'solid-9': '0px 12px 30px rgba(45, 74, 170, 0.06)',
        'solid-11': '0px 6px 20px rgba(45, 74, 170, 0.05)',
      },
      animation: {
        'fade-in': 'fadeIn 0.4s ease-out',
        'slide-up': 'slideUp 0.4s ease-out',
        'pulse-slow': 'pulse 3s ease-in-out infinite',
      },
      keyframes: {
        fadeIn: {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        slideUp: {
          '0%': { opacity: '0', transform: 'translateY(12px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
      },
    },
  },
  plugins: [],
};

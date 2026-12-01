/** @type {import('tailwindcss').Config} */
// 设计 token 与 theme-jinx.css（柔和暖橙体系）对齐
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: '#2b2622',
        'ink-2': '#57534e',
        muted: '#726c64',
        line: '#eae5dd',
        'line-strong': '#d9d2c6',
        bg: '#faf8f4',
        surface: '#ffffff',
        'surface-2': '#f6f3ee',
        accent: '#d97706',
        'accent-ink': '#b45309',
        'accent-bg': '#fdf1e0',
        'accent-deep': '#92400e',
        success: '#1a7f4e',
        'success-bg': '#e8f6ee',
        warning: '#b45309',
        'warning-bg': '#fdf3e2',
        danger: '#d92d20',
        'danger-bg': '#feeceb',
        'danger-ink': '#b42318'
      },
      borderRadius: { sm: '10px', md: '14px', lg: '20px', xl: '22px' },
      boxShadow: {
        soft: '0 1px 2px rgba(93,64,28,.05), 0 8px 24px rgba(93,64,28,.07)',
        hover: '0 2px 4px rgba(93,64,28,.06), 0 14px 34px rgba(93,64,28,.12)',
        primary: '0 1px 2px rgba(146,64,14,.2), 0 4px 14px rgba(146,64,14,.32)'
      },
      fontFamily: {
        sans: ['system-ui', '-apple-system', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', 'sans-serif']
      }
    }
  },
  plugins: []
}

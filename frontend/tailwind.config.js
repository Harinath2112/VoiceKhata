/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        vk: {
          deep: '#064E3B',
          primary: '#059669',
          mint: '#D1FAE5',
          bg: '#F8FAF9',
          ink: '#0F172A',
          muted: '#64748B',
          amber: '#F59E0B',
        },
      },
      boxShadow: {
        'vk-card': '0 1px 3px 0 rgba(15, 23, 42, 0.06), 0 1px 2px -1px rgba(15, 23, 42, 0.04)',
        'vk-elevated': '0 10px 25px -5px rgba(6, 78, 59, 0.08), 0 4px 10px -4px rgba(15, 23, 42, 0.05)',
      },
    },
  },
  plugins: [],
};

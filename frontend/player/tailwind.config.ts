import type { Config } from 'tailwindcss';
import { themePreset } from '../shared/theme/tailwind-preset';

export default {
  presets: [themePreset({ strict: true })],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'Helvetica', 'Arial', 'sans-serif'],
      },
    },
  },
  plugins: [],
} satisfies Config;

import type { Config } from "tailwindcss";

// One cool, blue-tinted neutral scale replaces Tailwind's greys, so every
// page that says gray-, zinc-, slate-, neutral- or stone- sits on the same
// deep-space surfaces without being rewritten.
const ink = {
	50: "#f5f7fb",
	100: "#ebeff6",
	200: "#dce2ee",
	300: "#c2cadb",
	400: "#99a3bb",
	500: "#6e7994",
	600: "#4c5670",
	700: "#2c3449",
	800: "#171d2e",
	900: "#0e1220",
	950: "#080b14",
};

// The fill colour of the brand: violet, dark enough for white text on it.
const brand = {
	50: "#f4f1ff",
	100: "#eae5ff",
	200: "#d7ceff",
	300: "#b9a9ff",
	400: "#9a84fb",
	500: "#7054f0",
	600: "#5f41e0",
	700: "#4e33c0",
	800: "#402b9b",
	900: "#352779",
	950: "#1e1547",
};

// Brand-coloured lines and text use the "glow" colour instead: electric cyan
// on dark, a deep teal on light, so both stay readable on their background.
const glowLine = {
	primary: { DEFAULT: "hsl(var(--glow) / <alpha-value>)" },
	brand: {
		400: "hsl(var(--glow) / <alpha-value>)",
		500: "hsl(var(--glow) / <alpha-value>)",
		600: "hsl(var(--glow-strong) / <alpha-value>)",
	},
};

// Inside the app shell --app-h is the height left under the status bar (and
// above the phone tab bar), so pages that ask for a full screen fit exactly.
const appHeight = "var(--app-h, 100dvh)";

const config: Config = {
	darkMode: ["class"],
	content: [
		"./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
		"./src/components/**/*.{js,ts,jsx,tsx,mdx}",
		"./src/app/**/*.{js,ts,jsx,tsx,mdx}",
	],
	theme: {
		extend: {
			fontFamily: {
				sans: ["var(--font-sans)", "ui-sans-serif", "system-ui", "Segoe UI", "sans-serif"],
				mono: ["var(--font-mono)", "ui-monospace", "SFMono-Regular", "Consolas", "monospace"],
			},
			height: {
				screen: appHeight,
			},
			minHeight: {
				screen: appHeight,
			},
			maxHeight: {
				screen: appHeight,
				'90vh': '90vh'
			},
			maxWidth: {
				'90vw': '90vw'
			},
			boxShadow: {
				glow: "0 0 0 1px hsl(var(--glow) / 0.35), 0 0 24px -4px hsl(var(--glow) / 0.45)",
				"glow-sm": "0 0 14px -4px hsl(var(--glow) / 0.5)",
				panel: "0 1px 0 0 hsl(var(--sheen) / 0.06) inset, 0 24px 60px -30px hsl(var(--shade) / 0.9)",
			},
			backgroundImage: {
				"lum": "linear-gradient(135deg, hsl(var(--lum-from)), hsl(var(--lum-to)))",
			},
			animation: {
				'spin-slow': 'spin 3s linear infinite',
				'bounce-slow': 'bounce 3s infinite',
				gradient: 'gradient 8s linear infinite',
				shake: 'shake 0.5s linear',
				'rise-in': 'rise-in 0.28s cubic-bezier(0.2, 0.8, 0.2, 1) both',
				'fade-up': 'rise-in 0.5s cubic-bezier(0.2, 0.8, 0.2, 1) both',
				'pulse-soft': 'pulse-soft 2.4s ease-in-out infinite',
				'sweep': 'sweep 2.2s linear infinite',
			},
			keyframes: {
				gradient: {
					'0%, 100%': {
						'background-size': '200% 200%',
						'background-position': 'left center'
					},
					'50%': {
						'background-size': '200% 200%',
						'background-position': 'right center'
					}
				},
				shake: {
					'0%, 100%': {
						transform: 'translateX(0)'
					},
					'25%': {
						transform: 'translateX(5px)'
					},
					'75%': {
						transform: 'translateX(-5px)'
					}
				},
				'rise-in': {
					from: { opacity: '0', transform: 'translateY(8px)' },
					to: { opacity: '1', transform: 'translateY(0)' }
				},
				'pulse-soft': {
					'0%, 100%': { opacity: '0.55' },
					'50%': { opacity: '1' }
				},
				sweep: {
					from: { transform: 'translateX(-100%)' },
					to: { transform: 'translateX(100%)' }
				}
			},
			typography: {
				DEFAULT: {
					css: {
						maxWidth: 'none',
						color: 'null',
						pre: {
							padding: '0',
							margin: '0',
							backgroundColor: 'transparent',
							color: 'null'
						},
						code: {
							padding: '0.2em 0.4em',
							borderRadius: '6px',
							backgroundColor: 'hsl(var(--foreground) / 0.08)',
							color: 'null',
							'&::before': {
								content: ''
							},
							'&::after': {
								content: ''
							}
						},
						'code::before': {
							content: ''
						},
						'code::after': {
							content: ''
						},
						'blockquote p:first-of-type::before': {
							content: 'none'
						},
						'blockquote p:last-of-type::after': {
							content: 'none'
						}
					}
				},
				xs: {
					css: {
						fontSize: '13px',
						lineHeight: '1.4',
						p: {
							marginTop: '0.5em',
							marginBottom: '0.5em'
						},
						h1: {
							fontSize: '18px',
							marginTop: '1.5em',
							marginBottom: '0.5em'
						},
						h2: {
							fontSize: '16px',
							marginTop: '1.2em',
							marginBottom: '0.5em'
						},
						h3: {
							fontSize: '14px',
							marginTop: '1em',
							marginBottom: '0.5em'
						},
						li: {
							marginTop: '0.25em',
							marginBottom: '0.25em'
						},
						pre: {
							fontSize: '11px'
						},
						code: {
							fontSize: '11px'
						}
					}
				}
			},
			borderRadius: {
				lg: 'var(--radius)',
				md: 'calc(var(--radius) - 2px)',
				sm: 'calc(var(--radius) - 4px)'
			},
			colors: {
				gray: ink,
				zinc: ink,
				slate: ink,
				neutral: ink,
				stone: ink,
				brand,
				glow: {
					DEFAULT: 'hsl(var(--glow) / <alpha-value>)',
					strong: 'hsl(var(--glow-strong) / <alpha-value>)',
					violet: 'hsl(var(--glow-violet) / <alpha-value>)',
				},
				surface: {
					DEFAULT: 'hsl(var(--surface) / <alpha-value>)',
					raised: 'hsl(var(--surface-raised) / <alpha-value>)',
				},
				hairline: 'hsl(var(--hairline) / <alpha-value>)',
				background: 'hsl(var(--background))',
				foreground: 'hsl(var(--foreground))',
				card: {
					DEFAULT: 'hsl(var(--card))',
					foreground: 'hsl(var(--card-foreground))'
				},
				popover: {
					DEFAULT: 'hsl(var(--popover))',
					foreground: 'hsl(var(--popover-foreground))'
				},
				primary: {
					DEFAULT: 'hsl(var(--primary))',
					foreground: 'hsl(var(--primary-foreground))'
				},
				secondary: {
					DEFAULT: 'hsl(var(--secondary))',
					foreground: 'hsl(var(--secondary-foreground))'
				},
				muted: {
					DEFAULT: 'hsl(var(--muted))',
					foreground: 'hsl(var(--muted-foreground))'
				},
				accent: {
					DEFAULT: 'hsl(var(--accent))',
					foreground: 'hsl(var(--accent-foreground))'
				},
				destructive: {
					DEFAULT: 'hsl(var(--destructive))',
					foreground: 'hsl(var(--destructive-foreground))'
				},
				border: 'hsl(var(--border))',
				input: 'hsl(var(--input))',
				ring: 'hsl(var(--ring))',
				chart: {
					'1': 'hsl(var(--chart-1))',
					'2': 'hsl(var(--chart-2))',
					'3': 'hsl(var(--chart-3))',
					'4': 'hsl(var(--chart-4))',
					'5': 'hsl(var(--chart-5))'
				},
				sidebar: {
					DEFAULT: 'hsl(var(--sidebar-background))',
					foreground: 'hsl(var(--sidebar-foreground))',
					primary: 'hsl(var(--sidebar-primary))',
					'primary-foreground': 'hsl(var(--sidebar-primary-foreground))',
					accent: 'hsl(var(--sidebar-accent))',
					'accent-foreground': 'hsl(var(--sidebar-accent-foreground))',
					border: 'hsl(var(--sidebar-border))',
					ring: 'hsl(var(--sidebar-ring))'
				}
			},
			textColor: glowLine,
			borderColor: glowLine,
			ringColor: glowLine,
			outlineColor: glowLine,
			textDecorationColor: glowLine,
			caretColor: glowLine,
		}
	},
	plugins: [require("tailwindcss-animate"), require("@tailwindcss/typography")],
};

export default config;

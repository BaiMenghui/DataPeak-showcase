/**
 * DataPeak 应用图标
 * 设计：源自 Gemini 稿（gemini-svg.svg）的方形适配版（方案 B）。
 * 白色上升折线（升-降-升-降-升）配右上箭头，四根垂线勾勒山峰立体切面；
 * 纯黑底 + 白色圆润线条，缩放填满方形，小尺寸下依旧清晰。
 * 与 frontend/public/favicon.svg 保持同一图形。
 */
export default function Logo({ size = 36 }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      xmlns="http://www.w3.org/2000/svg"
      aria-label="DataPeak"
      role="img"
    >
      <title>DataPeak</title>
      <rect x="0" y="0" width="100" height="100" rx="22" fill="#000000" />
      <g
        transform="translate(0,0)"
        fill="none"
        stroke="var(--logo-ink, #ffffff)"
        strokeWidth="3"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M16 68 L30 54 L43 62 L58 40 L70 48 L84 24 M76 24 H84 V32" />
        <path d="M30 54 L30 72" />
        <path d="M43 62 L43 78" />
        <path d="M58 40 L58 64" />
        <path d="M16 68 L24 74" />
      </g>
    </svg>
  )
}

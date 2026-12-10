import React from 'react';
import type { CatalogWritingItem } from '@/domain/catalog-data';

export type MimiPose =
  | 'welcome'
  | 'speaking'
  | 'writing'
  | 'thinking'
  | 'processing'
  | 'celebration'
  | 'encouragement'
  | 'empty'
  | 'error';

export const LUMIBAND_ORIGINAL_ASSETS = {
  logo: '/lumiband/assets/icons/mimi-brand.webp',
  heroAtelier: '/lumiband/assets/illustrations/hero-atelier.jpg',
  speakingStudio: '/lumiband/assets/illustrations/speaking-studio.jpg',
  writingStudio: '/lumiband/assets/illustrations/writing-studio.jpg',
  mimi: {
    welcome: '/lumiband/assets/mascot/mimi-welcome.svg',
    speaking: '/lumiband/assets/mascot/mimi-speaking.svg',
    writing: '/lumiband/assets/mascot/mimi-writing.svg',
    thinking: '/lumiband/assets/mascot/mimi-thinking.svg',
    processing: '/lumiband/assets/mascot/mimi-processing.svg',
    celebration: '/lumiband/assets/mascot/mimi-celebration.svg',
    encouragement: '/lumiband/assets/mascot/mimi-encouragement.svg',
    empty: '/lumiband/assets/mascot/mimi-empty.svg',
    error: '/lumiband/assets/mascot/mimi-error.svg',
  },
} as const;

const MIMI_DEFAULT_ALT: Record<MimiPose, string> = {
  welcome: 'Cáo nhỏ Mimi chào đón bạn đến với bàn học LumiBand',
  speaking: 'Mimi đeo tai nghe đồng hành trong phòng thu Speaking',
  writing: 'Mimi cầm bút đồng hành trên bàn viết Writing',
  thinking: 'Mimi đang suy nghĩ gợi ý dàn ý bài làm',
  processing: 'Mimi đang phân tích bài nộp theo 4 tiêu chí chấm',
  celebration: 'Mimi chúc mừng bạn hoàn thành bài luyện tập',
  encouragement: 'Mimi khích lệ bạn tiếp tục giữ nhịp học',
  empty: 'Mimi thông báo danh sách hiện đang trống',
  error: 'Mimi hỗ trợ khôi phục khi gặp sự cố kỹ thuật',
};

export interface MimiMascotProps {
  readonly pose: MimiPose;
  readonly size?: 'md' | 'lg';
  readonly animated?: boolean;
  readonly decorative?: boolean;
  readonly alt?: string;
  readonly className?: string;
}

export function MimiMascot({
  pose,
  size = 'md',
  animated = true,
  decorative = false,
  alt,
  className,
}: MimiMascotProps) {
  const baseClass = size === 'lg' ? 'mimi-figure-lg' : 'mimi-figure';
  const animClass = animated ? ' mimi-anim-gentle' : '';
  const extra = className ? ` ${className}` : '';
  const resolvedAlt = decorative ? '' : (alt ?? MIMI_DEFAULT_ALT[pose]);

  return (
    <div
      className={`${baseClass}${animClass}${extra}`}
      aria-hidden={decorative ? 'true' : undefined}
      data-mimi-pose={pose}
    >
      <img
        src={LUMIBAND_ORIGINAL_ASSETS.mimi[pose]}
        alt={resolvedAlt}
        width={240}
        height={240}
        decoding="async"
      />
    </div>
  );
}

/**
 * Renders catalog Academic Task 1 bar chart or numeric table using strictly zero-green
 * sapphire cobalt (#2249C8), iris (#6C5CE7), and coral (#C43B22) series colors.
 */
export function CatalogTask1VisualStimulus({
  chartData,
}: {
  readonly chartData: NonNullable<CatalogWritingItem['chartData']>;
}) {
  if (chartData.kind === 'table') {
    return (
      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Nhóm ngành / Sector</th>
              {chartData.seriesLabels.map((lbl) => (
                <th key={lbl} scope="col">
                  {lbl} ({chartData.unitLabel})
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {chartData.rows.map((row) => (
              <tr key={row.category}>
                <td>
                  <strong>{row.category}</strong>
                </td>
                {row.values.map((v, idx) => (
                  <td key={`${row.category}-${chartData.seriesLabels[idx]}`} className="mono">
                    {v}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  const maxVal = Math.max(
    40,
    ...chartData.rows.flatMap((r) => r.values),
  );
  const seriesPalette = ['#6C5CE7', '#2249C8', '#C43B22'] as const;

  return (
    <svg
      viewBox="0 0 520 260"
      role="img"
      aria-label={`${chartData.unitLabel}. ${chartData.seriesLabels.join(', ')}. ${chartData.rows.map(
        (row) => row.category + ': ' + row.values.join(', '),
      ).join('. ')}.`}
      style={{ width: '100%', height: 'auto', display: 'block' }}
    >
      <rect x="0" y="0" width="520" height="260" rx="12" fill="#FFFDF9" />
      <text x="20" y="26" fill="#16152A" fontSize="12" fontWeight="700">
        {chartData.unitLabel}
      </text>
      {chartData.seriesLabels.map((lbl, idx) => (
        <g key={lbl} transform={`translate(${500 - (chartData.seriesLabels.length - idx) * 80}, 14)`}>
          <rect
            x="0"
            y="0"
            width="12"
            height="12"
            rx="3"
            fill={seriesPalette[idx % seriesPalette.length]}
          />
          <text x="18" y="10" fill="#43405F" fontSize="11" fontWeight="700">
            {lbl}
          </text>
        </g>
      ))}
      <line x1="48" y1="214" x2="494" y2="214" stroke="#C9C2DC" strokeWidth="1.5" />
      <line x1="48" y1="46" x2="48" y2="214" stroke="#C9C2DC" strokeWidth="1.5" />
      {chartData.rows.map((row, rowIdx) => {
        const groupX = 76 + rowIdx * 104;
        return (
          <g key={row.category}>
            {row.values.map((val, sIdx) => {
              const barH = Math.round((val / maxVal) * 148);
              const barY = 214 - barH;
              const barX = groupX + sIdx * 30;
              return (
                <g key={`${row.category}-${sIdx}`}>
                  <rect
                    x={barX}
                    y={barY}
                    width="24"
                    height={barH}
                    rx="5"
                    fill={seriesPalette[sIdx % seriesPalette.length]}
                  />
                  <text
                    x={barX + 12}
                    y={barY - 6}
                    textAnchor="middle"
                    fill="#16152A"
                    fontSize="10.5"
                    fontWeight="700"
                  >
                    {val}
                  </text>
                </g>
              );
            })}
            <text
              x={groupX + (row.values.length * 30 - 6) / 2}
              y="236"
              textAnchor="middle"
              fill="#43405F"
              fontSize="11.5"
              fontWeight="700"
            >
              {row.category}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

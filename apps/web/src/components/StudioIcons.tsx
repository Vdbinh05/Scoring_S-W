import React from 'react';

export interface StudioIconProps extends React.SVGProps<SVGSVGElement> {
  size?: number;
}

function StudioSvg({
  size = 18,
  children,
  ...rest
}: StudioIconProps & { children: React.ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {children}
    </svg>
  );
}

export function IconOverview(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <rect x="3.5" y="3.5" width="7.5" height="8.5" rx="1.75" />
      <rect x="13" y="3.5" width="7.5" height="5" rx="1.75" />
      <rect x="13" y="10.5" width="7.5" height="10" rx="1.75" />
      <rect x="3.5" y="14" width="7.5" height="6.5" rx="1.75" />
    </StudioSvg>
  );
}

export function IconWritingTask2(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M12 20h8.5" />
      <path d="M16.25 3.75a2.12 2.12 0 0 1 3 3L7.5 18.5 3.5 19.5l1-4L16.25 3.75Z" />
    </StudioSvg>
  );
}

export function IconWritingFull(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M7 3.5h8.5L19.5 7.5v13a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 20.5V5A1.5 1.5 0 0 1 7 3.5Z" />
      <path d="M15 3.5V8h4.5" />
      <path d="M9 12.5h7" />
      <path d="M9 16.25h5" />
      <path d="M3.5 7.5v11" />
    </StudioSvg>
  );
}

export function IconSpeaking(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <rect x="9" y="3" width="6" height="10.5" rx="3" />
      <path d="M5.5 10.5a6.5 6.5 0 0 0 13 0" />
      <path d="M12 17v4" />
      <path d="M8.5 21h7" />
    </StudioSvg>
  );
}

export function IconBank(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H12v17H6.5A2.5 2.5 0 0 0 4 22.5V5.5Z" />
      <path d="M20 5.5A2.5 2.5 0 0 0 17.5 3H12v17h5.5a2.5 2.5 0 0 1 2.5 2.5V5.5Z" />
    </StudioSvg>
  );
}

export function IconMock(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <circle cx="12" cy="13" r="7.5" />
      <path d="M12 9.25V13l2.5 1.75" />
      <path d="M9.5 2.75h5" />
      <path d="M12 2.75V5.5" />
    </StudioSvg>
  );
}

export function IconSettings(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M4 6.5h9" />
      <path d="M17 6.5h3" />
      <circle cx="15" cy="6.5" r="2" />
      <path d="M4 12h3" />
      <path d="M11 12h9" />
      <circle cx="9" cy="12" r="2" />
      <path d="M4 17.5h10" />
      <path d="M18 17.5h2" />
      <circle cx="16" cy="17.5" r="2" />
    </StudioSvg>
  );
}

export function IconAdmin(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M12 3.25 19 6v5.75c0 4.55-2.95 7.95-7 9.25-4.05-1.3-7-4.7-7-9.25V6l7-2.75Z" />
      <path d="m9.25 12 2 2 3.75-3.75" />
    </StudioSvg>
  );
}

export function IconRailToggle(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <rect x="3.5" y="4" width="17" height="16" rx="2" />
      <path d="M9 4v16" />
      <path d="m14.5 9.5-2.5 2.5 2.5 2.5" />
    </StudioSvg>
  );
}

export function IconMenu(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M4 7h16" />
      <path d="M4 12h16" />
      <path d="M4 17h16" />
    </StudioSvg>
  );
}

export function IconClose(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </StudioSvg>
  );
}

export function IconSun(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.75v2" />
      <path d="M12 19.25v2" />
      <path d="m5.46 5.46 1.41 1.41" />
      <path d="m17.13 17.13 1.41 1.41" />
      <path d="M2.75 12h2" />
      <path d="M19.25 12h2" />
      <path d="m5.46 18.54 1.41-1.41" />
      <path d="m17.13 6.87 1.41-1.41" />
    </StudioSvg>
  );
}

export function IconMoon(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M20.25 14.5A8.25 8.25 0 0 1 9.5 3.75a8.25 8.25 0 1 0 10.75 10.75Z" />
    </StudioSvg>
  );
}

export function IconCheck(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M20 6.5 9.25 17.25 4.5 12.5" />
    </StudioSvg>
  );
}

export function IconSpark(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M12 3.25 14.2 9.8 20.75 12 14.2 14.2 12 20.75 9.8 14.2 3.25 12 9.8 9.8 12 3.25Z" />
    </StudioSvg>
  );
}

export function IconAlert(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M10.3 4.25 2.9 17.2a2 2 0 0 0 1.73 3h14.74a2 2 0 0 0 1.73-3L13.7 4.25a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9.5v4.25" />
      <path d="M12 17h.01" />
    </StudioSvg>
  );
}

export function IconInfo(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <circle cx="12" cy="12" r="8.75" />
      <path d="M12 11.25v5" />
      <path d="M12 8h.01" />
    </StudioSvg>
  );
}

export function IconClock(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <circle cx="12" cy="12" r="8.75" />
      <path d="M12 7.5V12l3 1.75" />
    </StudioSvg>
  );
}

export function IconMic(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <rect x="9" y="3" width="6" height="10.5" rx="3" />
      <path d="M5.5 10.5a6.5 6.5 0 0 0 13 0" />
      <path d="M12 17v4" />
      <path d="M8.5 21h7" />
    </StudioSvg>
  );
}

export function IconMicOff(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="m3.5 3.5 17 17" />
      <path d="M9 9v1.5a3 3 0 0 0 5.12 2.12" />
      <path d="M15 9.5V6a3 3 0 0 0-5.65-1.4" />
      <path d="M5.5 10.5a6.5 6.5 0 0 0 11.25 4.42" />
      <path d="M18.5 10.5a6.47 6.47 0 0 1-.48 2.45" />
      <path d="M12 17v4" />
      <path d="M8.5 21h7" />
    </StudioSvg>
  );
}

export function IconUpload(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M12 15V4.5" />
      <path d="m7.75 8.75 4.25-4.25 4.25 4.25" />
      <path d="M4 15.5v3A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5v-3" />
    </StudioSvg>
  );
}

export function IconBookmark(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M6.5 4h11A1.5 1.5 0 0 1 19 5.5v15l-7-4.25L5 20.5v-15A1.5 1.5 0 0 1 6.5 4Z" />
    </StudioSvg>
  );
}

export function IconQuote(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M10 8.5H6.5A1.5 1.5 0 0 0 5 10v2.5A1.5 1.5 0 0 0 6.5 14H9c0 2-1.25 3.25-3 3.75" />
      <path d="M19 8.5h-3.5A1.5 1.5 0 0 0 14 10v2.5a1.5 1.5 0 0 0 1.5 1.5H18c0 2-1.25 3.25-3 3.75" />
    </StudioSvg>
  );
}

export function IconEye(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12Z" />
      <circle cx="12" cy="12" r="2.75" />
    </StudioSvg>
  );
}

export function IconEyeOff(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="m3.5 3.5 17 17" />
      <path d="M10.58 10.58a2 2 0 0 0 2.84 2.84" />
      <path d="M9.36 5.8A9.7 9.7 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17.2 17.2 0 0 1-3.15 4.18" />
      <path d="M6.25 6.25C3.97 7.9 2.5 12 2.5 12s3.5 6.5 9.5 6.5c1.77 0 3.35-.47 4.7-1.2" />
    </StudioSvg>
  );
}

export function IconChevron(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="m6 9 6 6 6-6" />
    </StudioSvg>
  );
}

export function IconFileText(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M7 3.5h7.5L19 8v12a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 20V5A1.5 1.5 0 0 1 7 3.5Z" />
      <path d="M14.5 3.5V8H19" />
      <path d="M8.5 12.25h7" />
      <path d="M8.5 16h5" />
    </StudioSvg>
  );
}

export function IconRefresh(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M20 11a8 8 0 0 0-14.2-4.95L4 8" />
      <path d="M4 4v4h4" />
      <path d="M4 13a8 8 0 0 0 14.2 4.95L20 16" />
      <path d="M20 20v-4h-4" />
    </StudioSvg>
  );
}

export function IconLogOut(props: StudioIconProps) {
  return (
    <StudioSvg {...props}>
      <path d="M9.5 20H5.75A1.75 1.75 0 0 1 4 18.25V5.75A1.75 1.75 0 0 1 5.75 4H9.5" />
      <path d="M16 16.5 20.5 12 16 7.5" />
      <path d="M20.5 12H9.5" />
    </StudioSvg>
  );
}

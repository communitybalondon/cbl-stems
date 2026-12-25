// The app's icons, drawn here so nothing is loaded from the internet.
const PATHS = {
  sun: "M16 12a4 4 0 1 1-8 0a4 4 0 1 1 8 0M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
  moon: "M20.5 14.2A8.5 8.5 0 0 1 9.8 3.5a8.5 8.5 0 1 0 10.7 10.7z",
};

export function ThemeIcon({ name }: { name: "sun" | "moon" }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={PATHS[name]} />
    </svg>
  );
}

export const RollIcon = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="currentColor">
    <path d="M1 2h6v3H1zM6 6.5h5v3H6zM9 11h6v3H9z" />
  </svg>
);

export const ScoreIcon = () => (
  <svg width="14" height="18" viewBox="0 0 14 18" aria-hidden="true" fill="currentColor">
    <path d="M5 14V2l7-1.5v3L6.6 4.7V14" />
    <ellipse cx="4" cy="14.4" rx="3.2" ry="2.4" />
  </svg>
);

export const CogIcon = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" fillRule="evenodd" aria-hidden="true">
    <path d="M10.1 4.9L10.2 1.8L13.8 1.8L13.9 4.9L15.7 5.6L18.0 3.5L20.5 6.0L18.4 8.3L19.1 10.1L22.2 10.2L22.2 13.8L19.1 13.9L18.4 15.7L20.5 18.0L18.0 20.5L15.7 18.4L13.9 19.1L13.8 22.2L10.2 22.2L10.1 19.1L8.3 18.4L6.0 20.5L3.5 18.0L5.6 15.7L4.9 13.9L1.8 13.8L1.8 10.2L4.9 10.1L5.6 8.3L3.5 6.0L6.0 3.5L8.3 5.6ZM15.2 12a3.2 3.2 0 1 0-6.4 0a3.2 3.2 0 1 0 6.4 0Z" />
  </svg>
);

export const AcrossIcon = () => (
  <svg width="20" height="16" viewBox="0 0 20 16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6">
    <path d="M1 8h18M5 4L1 8l4 4M15 4l4 4-4 4" />
  </svg>
);

export const UpDownIcon = () => (
  <svg width="16" height="20" viewBox="0 0 16 20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6">
    <path d="M8 1v18M4 5l4-4 4 4M4 15l4 4 4-4" />
  </svg>
);

export const StartIcon = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
    <path d="M2 2h2v12H2zM14 2v12L5 8z" fill="currentColor" />
  </svg>
);

export const PlayIcon = ({ playing }: { playing: boolean }) => (
  <svg width="20" height="20" viewBox="0 0 22 22" aria-hidden="true">
    <path d={playing ? "M4 3h5v16H4zM13 3h5v16h-5z" : "M5 2l14 9-14 9z"} fill="currentColor" />
  </svg>
);

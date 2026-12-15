const paths = {
  plus: 'M12 5v14M5 12h14',
  refresh: 'M20 7v5h-5M4 17v-5h5M6.5 7a7 7 0 0 1 11.8-1L20 8M4 16l1.7 2A7 7 0 0 0 17.5 17',
  arrow: 'M5 12h14m-5-5 5 5-5 5',
  terminal: 'm5 7 5 5-5 5m8 0h6',
  external: 'M14 4h6v6m0-6L10 14M11 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-6'
};

export function Icon({ name }: { name: keyof typeof paths }) {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"
      aria-hidden="true" focusable="false">
      <path d={paths[name]} />
    </svg>
  );
}

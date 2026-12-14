// Decorative curves for the red hero bands. Soft arcs in the corner and a
// swooping edge that flows into the page below. Purely visual, hidden from
// assistive technology. These are generic curves, not a reproduction of any logo.
export default function HeroArt({ swoop = true }: { swoop?: boolean }) {
  return (
    <>
      <svg className="hero-art" viewBox="0 0 1440 520" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">
        <path d="M1440 0 C1170 70 980 270 1050 520 L1440 520 Z" fill="rgba(255,255,255,0.09)" />
        <path d="M1440 110 C1270 150 1160 290 1200 520 L1440 520 Z" fill="rgba(255,255,255,0.12)" />
      </svg>
      {swoop && (
        <svg className="hero-swoop" viewBox="0 0 1440 96" preserveAspectRatio="none" aria-hidden="true">
          <path d="M0 58 C240 118 520 8 860 40 C1100 62 1280 104 1440 28 L1440 96 L0 96 Z" fill="var(--page)" />
        </svg>
      )}
    </>
  );
}

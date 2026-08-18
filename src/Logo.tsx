import logoImg from "./assets/strelza-logo.jpg";

export function BoomerangLogo({ className }: { className?: string }) {
  return (
    <img
      src={logoImg}
      alt="Strelza"
      className={className}
      style={{ objectFit: "contain" }}
    />
  );
}

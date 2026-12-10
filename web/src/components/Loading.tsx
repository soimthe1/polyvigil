import { loaderUrl, logoUrl } from "../brand";
import { useI18n } from "../i18n/I18nContext";
import { useTheme } from "../theme/ThemeContext";

// Page-level loading state. With a brand loader it shows that animation (the brand's symbol when
// reduced motion is on); otherwise plain text. Announced once via role=status; never a progress value.
export function Loading({ label }: { label?: string }) {
  const { t } = useI18n();
  const { theme } = useTheme();
  const text = label ?? t("common.loading");
  const src = loaderUrl(theme);
  if (!src) return <p role="status" className="text-muted">{text}</p>;
  return (
    <div role="status" className="flex flex-col items-center justify-center gap-3 py-16 text-sm text-muted">
      <img src={src} alt="" width={72} height={72} className="motion-reduce:hidden" />
      <img src={logoUrl(theme)} alt="" width={56} height={56} className="hidden opacity-70 motion-reduce:block" />
      <span>{text}</span>
    </div>
  );
}

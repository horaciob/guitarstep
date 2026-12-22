// Where you left off, in words: the song, the bars and the speed.
import { t, tc } from "./i18n.js";
import { esc } from "./ui.js";

export const resumeHtml = r => t("resume.text_html", {
  title: esc(r.chart ? tc(`charts.${r.chart}.title`, r.title) : r.title),
  where: esc([r.start_bar || r.end_bar ? t("resume.bars", { from: r.start_bar || 1, to: r.end_bar || t("practice.end") }) : t("resume.whole"),
    r.mode === "tempo" ? t("resume.at", { pct: Math.round(r.speed * 100) }) : t("practice.wait")].join(" · ")),
  interpolation: { escapeValue: false },
});

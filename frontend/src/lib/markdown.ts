import DOMPurify from "dompurify";
import { marked } from "marked";

marked.setOptions({
  breaks: true,
  gfm: true,
});

export function renderMarkdown(value: string) {
  const raw = String(value || "").trim();
  if (!raw) {
    return "";
  }

  const rendered = marked.parse(raw) as string;
  return DOMPurify.sanitize(rendered);
}
